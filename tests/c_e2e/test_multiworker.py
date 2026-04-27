"""End-to-end tests for sibling-file (multi-worker) combine support."""

from __future__ import annotations

import contextlib
from pathlib import Path

import coverage
import pytest
from flask import Flask

from flask_coverage import FlaskCoverage


@pytest.fixture
def app_in_tmp(tmp_path, monkeypatch):
    """Flask + FlaskCoverage running with cwd=tmp_path so .coverage lives there."""
    monkeypatch.delenv("FLASK_COVERAGE_PASSWORD", raising=False)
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
    yield app, ext, tmp_path

    if ext._we_started_it and ext._cov is not None:
        with contextlib.suppress(Exception):
            ext._cov.stop()
    if pre_existing is not None:
        pre_existing.start()


def _make_sibling_file(
    running_cov: coverage.Coverage, tmp_path: Path, suffix: str
) -> Path:
    """Write a parallel-mode coverage data file beside the running one.

    We piggyback on the running tracer's data so the sibling file actually
    parses as valid coverage data when combine() merges it.
    """
    running_cov.save()
    src = Path(running_cov.get_data().data_filename())
    if not src.exists():
        msg = "running coverage has no on-disk data yet"
        raise RuntimeError(msg)
    dst = tmp_path / f"{src.name}.fakehost.{suffix}"
    dst.write_bytes(src.read_bytes())
    return dst


def test_combine_merges_sibling_files(app_in_tmp):
    app, ext, tmp_path = app_in_tmp
    client = app.test_client()
    # Hit the route so there's some real coverage data.
    assert client.get("/work").status_code == 200

    # Create two fake sibling files in the same dir as the running data file.
    sibling1 = _make_sibling_file(ext.coverage, tmp_path, "1234.000001")
    sibling2 = _make_sibling_file(ext.coverage, tmp_path, "5678.000002")
    assert sibling1.exists()
    assert sibling2.exists()

    # Snapshot/report should now combine them — and crucially the originals
    # must NOT be deleted (combine ran on copies in a temp dir).
    resp = client.get("/debug/coverage/report")
    assert resp.status_code == 200
    assert sibling1.exists(), "sibling file was destructively consumed"
    assert sibling2.exists(), "sibling file was destructively consumed"


def test_export_returns_combined_bytes(app_in_tmp):
    app, ext, tmp_path = app_in_tmp
    client = app.test_client()
    client.get("/work")
    _make_sibling_file(ext.coverage, tmp_path, "1234.000001")

    resp = client.get("/debug/coverage/export")
    assert resp.status_code == 200
    assert len(resp.data) > 0
    assert "attachment" in resp.headers.get("Content-Disposition", "")


def test_no_siblings_yields_running_coverage(app_in_tmp):
    """When no parallel files exist, the report still works (zero-cost path)."""
    app, _ext, _tmp = app_in_tmp
    client = app.test_client()
    client.get("/work")
    resp = client.get("/debug/coverage/report")
    assert resp.status_code == 200
