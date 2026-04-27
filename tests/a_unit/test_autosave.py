"""Auto-save background thread."""

from __future__ import annotations

import time
from unittest import mock

import pytest
from flask import Flask

from flask_coverage import FlaskCoverage


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv("FLASK_COVERAGE_PASSWORD", raising=False)
    monkeypatch.delenv("FLASK_COVERAGE_DISABLED", raising=False)


def _build_app(*, autosave_interval: float, adopting: bool = False) -> FlaskCoverage:
    app = Flask(__name__)
    app.debug = True
    with mock.patch("flask_coverage.extension.Coverage") as cov_class:
        if adopting:
            cov_class.current.return_value = mock.Mock()  # already running
        else:
            cov_class.current.return_value = None
        return FlaskCoverage(app, autosave_interval=autosave_interval)


def test_autosave_thread_starts_when_we_own_tracer():
    ext = _build_app(autosave_interval=10.0)
    assert ext._autosave_thread is not None
    assert ext._autosave_thread.is_alive()
    assert ext._autosave_thread.daemon is True
    ext._stop_autosave()


def test_autosave_thread_skipped_when_disabled():
    ext = _build_app(autosave_interval=0)
    assert ext._autosave_thread is None
    assert ext._autosave_stop is None


def test_autosave_thread_skipped_when_adopting():
    """If we adopt an existing Coverage, we don't run our own autosave."""
    ext = _build_app(autosave_interval=10.0, adopting=True)
    assert ext._autosave_thread is None


def test_autosave_actually_calls_save_periodically():
    """With a tiny interval, save() should be called multiple times in <1s."""
    ext = _build_app(autosave_interval=0.05)
    try:
        time.sleep(0.25)  # ~5 ticks
        # Mock Coverage's save was called several times.
        assert ext._cov.save.call_count >= 3
    finally:
        ext._stop_autosave()
        # Wait for thread to actually exit so it doesn't keep firing.
        ext._autosave_thread.join(timeout=1.0)


def test_stop_autosave_terminates_loop():
    ext = _build_app(autosave_interval=0.05)
    ext._stop_autosave()
    ext._autosave_thread.join(timeout=1.0)
    assert not ext._autosave_thread.is_alive()


def test_autosave_swallows_save_exceptions(monkeypatch):
    """A failure in save() must not kill the thread."""
    # Replace the module logger with a no-op so the test output stays clean.
    from flask_coverage import extension as ext_mod

    monkeypatch.setattr(ext_mod, "log", mock.Mock())
    ext = _build_app(autosave_interval=0.05)
    ext._cov.save.side_effect = RuntimeError("disk full")
    try:
        time.sleep(0.2)
        # Thread should still be alive despite repeated exceptions.
        assert ext._autosave_thread.is_alive()
        assert ext._cov.save.call_count >= 2
        assert ext_mod.log.exception.call_count >= 2
    finally:
        ext._stop_autosave()
        ext._autosave_thread.join(timeout=1.0)
