"""End-to-end tests for /files and /html/ endpoints (real coverage)."""

from __future__ import annotations

import contextlib
import json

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
        n = 0
        for i in range(3):
            n += i
        return str(n)

    ext = FlaskCoverage(app)
    yield app, ext

    if ext._we_started_it and ext._cov is not None:
        with contextlib.suppress(Exception):
            ext._cov.stop()
    if pre_existing is not None:
        pre_existing.start()


def test_files_endpoint_returns_per_file_stats(app):
    flask_app, _ext = app
    client = flask_app.test_client()
    client.get("/work")
    resp = client.get("/debug/coverage/files")
    assert resp.status_code == 200
    payload = json.loads(resp.data)
    assert isinstance(payload, list)
    if payload:
        sample = payload[0]
        assert {"file", "statements", "missing", "covered", "percent"} <= sample.keys()
        assert sample["covered"] + sample["missing"] == sample["statements"]


def test_html_index_generates_and_serves(app):
    flask_app, _ext = app
    client = flask_app.test_client()
    client.get("/work")
    resp = client.get("/debug/coverage/html/")
    assert resp.status_code == 200
    assert resp.mimetype in {"text/html", "application/xhtml+xml"}
    # coverage.py's HTML index always contains the report title.
    assert b"coverage" in resp.data.lower()


def test_html_assets_served_from_cached_dir(app):
    flask_app, ext = app
    client = flask_app.test_client()
    client.get("/work")
    # Generate the report.
    assert client.get("/debug/coverage/html/").status_code == 200
    directory = ext.cached_html_dir()
    assert directory is not None
    assets = [
        p.name for p in directory.iterdir() if p.is_file() and p.name != "index.html"
    ]
    assert assets, "coverage.html_report() produced no auxiliary files"
    sample = assets[0]
    resp = client.get(f"/debug/coverage/html/{sample}")
    assert resp.status_code == 200


def test_html_asset_404_when_report_not_generated(app):
    flask_app, _ext = app
    client = flask_app.test_client()
    # Ask for an asset that doesn't exist (cache may be auto-built but the
    # specific file should not be there).
    resp = client.get("/debug/coverage/html/does-not-exist.css")
    assert resp.status_code == 404
