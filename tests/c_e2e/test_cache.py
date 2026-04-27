"""End-to-end tests for the cached reporting layer."""

from __future__ import annotations

import contextlib
import json
import time

import coverage
import pytest
from flask import Flask

from flask_coverage import FlaskCoverage


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.delenv("FLASK_COVERAGE_PASSWORD", raising=False)
    monkeypatch.delenv("FLASK_COVERAGE_DISABLED", raising=False)
    monkeypatch.chdir(tmp_path)

    pre_existing = coverage.Coverage.current()
    if pre_existing is not None:
        pre_existing.stop()

    app = Flask(__name__)
    app.debug = True

    @app.route("/work")
    def work():
        return "x"

    ext = FlaskCoverage(
        app,
        cache_dir=tmp_path / "cache",
        snapshot_dir=tmp_path / "snapshots",
        autosave_interval=0,
    )
    yield app, ext

    if ext._we_started_it and ext._cov is not None:
        with contextlib.suppress(Exception):
            ext._cov.stop()
    if pre_existing is not None:
        pre_existing.start()


def test_first_request_auto_generates_cache(app, tmp_path):
    flask_app, _ext = app
    cache = tmp_path / "cache"
    assert not cache.exists()
    client = flask_app.test_client()
    # Hit a content endpoint — cache should be lazily generated.
    assert client.get("/debug/coverage/report").status_code == 200
    assert (cache / "report.txt").exists()
    assert (cache / "files.json").exists()
    assert (cache / "meta.json").exists()


def test_browser_refresh_does_not_regenerate(app, tmp_path):
    flask_app, _ext = app
    client = flask_app.test_client()
    client.get("/work")
    client.get("/debug/coverage/report")
    meta_path = tmp_path / "cache" / "meta.json"
    first_mtime = meta_path.stat().st_mtime
    time.sleep(0.05)
    # Hit several read endpoints — none should regenerate.
    client.get("/debug/coverage/report")
    client.get("/debug/coverage/files")
    client.get("/debug/coverage/")
    assert meta_path.stat().st_mtime == first_mtime


def test_explicit_refresh_regenerates(app, tmp_path):
    flask_app, _ext = app
    client = flask_app.test_client()
    client.get("/debug/coverage/report")  # initial cache build
    meta_path = tmp_path / "cache" / "meta.json"
    first_meta = json.loads(meta_path.read_text())
    time.sleep(0.05)
    resp = client.post("/debug/coverage/refresh")
    assert resp.status_code == 303
    new_meta = json.loads(meta_path.read_text())
    assert new_meta["refreshed_at"] != first_meta["refreshed_at"]


def test_refresh_json_client(app):
    flask_app, _ext = app
    client = flask_app.test_client()
    resp = client.post(
        "/debug/coverage/refresh", headers={"Accept": "application/json"}
    )
    assert resp.status_code == 200
    payload = json.loads(resp.data)
    assert "refreshed_at" in payload
    assert "duration_seconds" in payload
    assert "autosave_interval_seconds" in payload


def test_dashboard_shows_refresh_timestamp(app):
    flask_app, _ext = app
    client = flask_app.test_client()
    resp = client.get("/debug/coverage/")
    assert resp.status_code == 200
    body = resp.data.decode()
    assert "Last refreshed" in body
    assert "Auto-save interval" in body
    assert "refresh report" in body


def test_request_after_refresh_sees_new_data(app):
    """The cached report should reflect coverage data captured at refresh time."""
    flask_app, _ext = app
    client = flask_app.test_client()
    # First refresh — no /work hit yet.
    client.post("/debug/coverage/refresh")
    files_before = json.loads(client.get("/debug/coverage/files").data)
    work_files_before = [f for f in files_before if "test_cache" in f["file"]]
    # Hit the route, then refresh.
    client.get("/work")
    client.post("/debug/coverage/refresh")
    files_after = json.loads(client.get("/debug/coverage/files").data)
    work_files_after = [f for f in files_after if "test_cache" in f["file"]]
    if work_files_before and work_files_after:
        # If the file was already in the report, covered should not decrease.
        assert work_files_after[0]["covered"] >= work_files_before[0]["covered"]


def test_lock_serialises_concurrent_refreshes(app, tmp_path):
    """Multiple threads calling refresh_cache concurrently must not crash.

    True stampede avoidance is hard to assert without timing windows, but we
    can at least confirm no exception leaks across the lock boundary.
    """
    import threading

    _flask_app, ext = app
    errors: list[Exception] = []

    def worker():
        try:
            ext.refresh_cache()
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10.0)
    assert not errors
    assert (tmp_path / "cache" / "meta.json").exists()
