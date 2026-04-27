from __future__ import annotations

import json
from unittest import mock

import pytest
from flask import Flask

from flask_coverage import FlaskCoverage


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.delenv("FLASK_COVERAGE_PASSWORD", raising=False)
    monkeypatch.delenv("FLASK_COVERAGE_USERNAME", raising=False)
    app = Flask(__name__)
    app.debug = True

    fake_cov = mock.Mock()
    data_file = tmp_path / "live.coverage"
    fake_cov.config.data_file = str(data_file)
    fake_data = mock.Mock()
    fake_data.measured_files.return_value = []
    fake_data.lines.return_value = []
    fake_data.data_filename.return_value = str(data_file)
    fake_cov.get_data.return_value = fake_data

    def fake_report(file=None, **_kw):
        if file is not None:
            file.write("Name    Stmts   Miss  Cover\nfoo.py     10      2    80%\n")
        return 80.0

    fake_cov.report.side_effect = fake_report
    # Make analysis2 fail so file_stats returns []; tests don't depend on it.
    from coverage.exceptions import CoverageException

    fake_cov.analysis2.side_effect = CoverageException("no data")

    with mock.patch("flask_coverage.extension.Coverage") as cov_class:
        cov_class.current.return_value = fake_cov
        FlaskCoverage(
            app,
            autosave_interval=0,
            cache_dir=tmp_path / "cache",
            snapshot_dir=tmp_path / "snapshots",
        )

    app._fake_cov = fake_cov
    app._tmp_path = tmp_path
    return app


def test_index_renders_html(app):
    client = app.test_client()
    resp = client.get("/debug/coverage/")
    assert resp.status_code == 200
    assert resp.mimetype == "text/html"
    assert b"flask-coverage" in resp.data
    assert b"Stmts" in resp.data  # the report is embedded


def test_report_returns_text(app):
    client = app.test_client()
    resp = client.get("/debug/coverage/report")
    assert resp.status_code == 200
    assert resp.mimetype == "text/plain"
    assert b"Stmts" in resp.data


def test_snapshot_form_submit_redirects(app, tmp_path):
    """An HTML form submit takes a snapshot, then 303-redirects to dashboard."""
    ext = app.extensions["coverage"]
    ext._snapshot_dir = tmp_path / "snapshots"
    # Make the merged data file real so take_snapshot can copy it.
    fake_path = tmp_path / "live.coverage"
    fake_path.write_bytes(b"x")
    app._fake_cov.get_data.return_value.data_filename.return_value = str(fake_path)

    client = app.test_client()
    resp = client.post("/debug/coverage/snapshot", data={"label": "before-checkout"})
    assert resp.status_code == 303
    assert resp.headers["Location"].startswith("/debug/coverage/?msg=snapshot-saved")
    # The snapshot file was created.
    files = list(ext._snapshot_dir.glob("*.coverage"))
    assert len(files) == 1
    assert "before-checkout" in files[0].name


def test_snapshot_json_client_gets_json(app, tmp_path):
    ext = app.extensions["coverage"]
    ext._snapshot_dir = tmp_path / "snapshots"
    fake_path = tmp_path / "live.coverage"
    fake_path.write_bytes(b"x")
    app._fake_cov.get_data.return_value.data_filename.return_value = str(fake_path)

    client = app.test_client()
    resp = client.post(
        "/debug/coverage/snapshot",
        data={"label": "for-ci"},
        headers={"Accept": "application/json"},
    )
    assert resp.status_code == 200
    payload = json.loads(resp.data)
    assert payload["label"] == "for-ci"
    assert payload["id"].endswith(".coverage")


def test_snapshots_list_endpoint(app, tmp_path):
    ext = app.extensions["coverage"]
    ext._snapshot_dir = tmp_path / "snapshots"
    ext._snapshot_dir.mkdir()
    (ext._snapshot_dir / "20260101T000000Z-alpha.coverage").write_bytes(b"a")
    (ext._snapshot_dir / "20260101T000001Z-beta.coverage").write_bytes(b"bb")

    client = app.test_client()
    resp = client.get("/debug/coverage/snapshots")
    assert resp.status_code == 200
    payload = json.loads(resp.data)
    assert len(payload) == 2
    # Newest first.
    assert payload[0]["id"] == "20260101T000001Z-beta.coverage"
    assert payload[0]["label"] == "beta"
    assert payload[1]["label"] == "alpha"


def test_snapshot_download(app, tmp_path):
    ext = app.extensions["coverage"]
    ext._snapshot_dir = tmp_path / "snapshots"
    ext._snapshot_dir.mkdir()
    snap = ext._snapshot_dir / "20260101T000000Z.coverage"
    snap.write_bytes(b"snapshot-bytes")

    client = app.test_client()
    resp = client.get("/debug/coverage/snapshots/20260101T000000Z.coverage")
    assert resp.status_code == 200
    assert resp.data == b"snapshot-bytes"
    assert "attachment" in resp.headers.get("Content-Disposition", "")


def test_snapshot_download_path_traversal_rejected(app, tmp_path):
    ext = app.extensions["coverage"]
    ext._snapshot_dir = tmp_path / "snapshots"
    ext._snapshot_dir.mkdir()
    # Create a file outside the snapshot dir we shouldn't be able to reach.
    secret = tmp_path / "secret.txt"
    secret.write_bytes(b"not-yours")

    client = app.test_client()
    resp = client.get("/debug/coverage/snapshots/..%2Fsecret.txt")
    assert resp.status_code == 404


def test_reset_form_submit_redirects(app):
    """Reset via form post gets a 303 redirect; JSON client gets JSON."""
    client = app.test_client()
    app.extensions["coverage"]._we_started_it = True

    resp = client.post("/debug/coverage/reset")
    assert resp.status_code == 303
    assert resp.headers["Location"].startswith("/debug/coverage/?msg=reset")
    app._fake_cov.erase.assert_called_once()


def test_reset_json_client_gets_json(app):
    client = app.test_client()
    resp = client.post("/debug/coverage/reset", headers={"Accept": "application/json"})
    assert resp.status_code == 200
    assert json.loads(resp.data) == {"status": "reset"}


def test_export_404_when_data_file_missing(app):
    missing = "/tmp/definitely-not-here-12345.coverage"
    app._fake_cov.get_data.return_value.data_filename.return_value = missing
    client = app.test_client()
    resp = client.get("/debug/coverage/export")
    assert resp.status_code == 404


def test_export_streams_data_file(tmp_path, app):
    data_file = tmp_path / ".coverage"
    data_file.write_bytes(b"fake-coverage-binary-blob")
    app._fake_cov.get_data.return_value.data_filename.return_value = str(data_file)
    client = app.test_client()
    resp = client.get("/debug/coverage/export")
    assert resp.status_code == 200
    assert resp.data == b"fake-coverage-binary-blob"
    cd = resp.headers.get("Content-Disposition", "")
    assert "attachment" in cd
    assert ".coverage" in cd


def test_routes_require_auth_when_not_debug(monkeypatch):
    monkeypatch.setenv("FLASK_COVERAGE_PASSWORD", "s3cret")
    app = Flask(__name__)
    app.debug = False
    with mock.patch("flask_coverage.extension.Coverage") as Cov:
        Cov.current.return_value = mock.Mock(config=mock.Mock(data_file="/tmp/x"))
        FlaskCoverage(app)
    client = app.test_client()
    resp = client.get("/debug/coverage/report")
    assert resp.status_code == 401


def test_routes_accept_correct_basic_auth(tmp_path, monkeypatch):
    import base64

    monkeypatch.setenv("FLASK_COVERAGE_PASSWORD", "s3cret")
    app = Flask(__name__)
    app.debug = False
    fake_cov = mock.Mock()
    fake_cov.config.data_file = str(tmp_path / "live.coverage")
    fake_cov.get_data.return_value.measured_files.return_value = []
    fake_cov.get_data.return_value.data_filename.return_value = str(
        tmp_path / "live.coverage"
    )
    fake_cov.report.side_effect = lambda file=None, **_k: file.write("ok") or 100.0
    with mock.patch("flask_coverage.extension.Coverage") as cov_class:
        cov_class.current.return_value = fake_cov
        FlaskCoverage(app, cache_dir=tmp_path / "cache", autosave_interval=0)
    auth = "Basic " + base64.b64encode(b"admin:s3cret").decode()
    client = app.test_client()
    resp = client.get("/debug/coverage/report", headers={"Authorization": auth})
    assert resp.status_code == 200
    assert resp.data == b"ok"
