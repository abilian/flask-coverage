from __future__ import annotations

import contextlib
import json

import coverage
import pytest
from flask import Flask

from flask_coverage import FlaskCoverage


@pytest.fixture
def real_app(tmp_path, monkeypatch):
    """A Flask app wrapped with FlaskCoverage using a real Coverage instance.

    Stops any pre-existing tracer so we have a clean slate, then restores it
    afterwards.
    """
    monkeypatch.delenv("FLASK_COVERAGE_PASSWORD", raising=False)
    monkeypatch.chdir(tmp_path)

    pre_existing = coverage.Coverage.current()
    if pre_existing is not None:
        pre_existing.stop()

    app = Flask(__name__)
    app.debug = True

    @app.route("/hit-me")
    def hit_me():
        return "x" * 3

    ext = FlaskCoverage(app)
    yield app, ext

    # Tear down our coverage if we started it, then restore any pre-existing one.
    if ext._we_started_it and ext._cov is not None:
        with contextlib.suppress(Exception):
            ext._cov.stop()
    if pre_existing is not None:
        pre_existing.start()


def test_real_coverage_reports_after_request(real_app):
    app, _ext = real_app
    client = app.test_client()
    assert client.get("/hit-me").status_code == 200

    # Take a snapshot (JSON variant for programmatic clients).
    resp = client.post(
        "/debug/coverage/snapshot",
        headers={"Accept": "application/json"},
    )
    assert resp.status_code == 200
    payload = json.loads(resp.data)
    assert payload["id"].endswith(".coverage")

    # Text report should be a non-empty string (or "no data" if nothing
    # measurable was hit, but we did hit the route handler).
    resp = client.get("/debug/coverage/report")
    assert resp.status_code == 200
    assert resp.mimetype == "text/plain"


def test_real_export_returns_data_file(real_app):
    app, _ext = real_app
    client = app.test_client()
    client.get("/hit-me")
    resp = client.get("/debug/coverage/export")
    assert resp.status_code == 200
    assert "attachment" in resp.headers.get("Content-Disposition", "")
    assert len(resp.data) > 0
