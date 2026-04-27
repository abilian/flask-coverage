from __future__ import annotations

from unittest import mock

import pytest
from flask import Flask

from flask_coverage import FlaskCoverage


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv("FLASK_COVERAGE_PASSWORD", raising=False)
    monkeypatch.delenv("FLASK_COVERAGE_USERNAME", raising=False)


def test_init_refuses_when_no_auth_and_not_debug():
    app = Flask(__name__)
    app.debug = False
    with mock.patch("flask_coverage.extension.Coverage") as Cov:
        Cov.current.return_value = mock.Mock()  # pretend something is running
        with pytest.raises(RuntimeError, match="refusing to register"):
            FlaskCoverage(app)


def test_init_allows_when_debug():
    app = Flask(__name__)
    app.debug = True
    with mock.patch("flask_coverage.extension.Coverage") as Cov:
        running = mock.Mock()
        Cov.current.return_value = running
        ext = FlaskCoverage(app)
    assert ext._cov is running
    assert ext._we_started_it is False


def test_init_allows_when_password_set(monkeypatch):
    monkeypatch.setenv("FLASK_COVERAGE_PASSWORD", "s3cret")
    app = Flask(__name__)
    app.debug = False
    with mock.patch("flask_coverage.extension.Coverage") as Cov:
        Cov.current.return_value = mock.Mock()
        FlaskCoverage(app)
    assert "coverage" in app.extensions


def test_init_allows_with_custom_auth_callback():
    app = Flask(__name__)
    app.debug = False
    with mock.patch("flask_coverage.extension.Coverage") as Cov:
        Cov.current.return_value = mock.Mock()
        FlaskCoverage(app, auth=lambda: True)
    assert "coverage" in app.extensions


def test_init_starts_new_coverage_when_none_running():
    app = Flask(__name__)
    app.debug = True
    with mock.patch("flask_coverage.extension.Coverage") as Cov:
        Cov.current.return_value = None
        instance = Cov.return_value
        ext = FlaskCoverage(app)
    instance.start.assert_called_once()
    assert ext._we_started_it is True


def test_init_adopts_existing_coverage_without_starting():
    app = Flask(__name__)
    app.debug = True
    with mock.patch("flask_coverage.extension.Coverage") as Cov:
        running = mock.Mock()
        Cov.current.return_value = running
        ext = FlaskCoverage(app)
    running.start.assert_not_called()
    assert ext._cov is running
    assert ext._we_started_it is False


def test_blueprint_registered_at_default_prefix():
    app = Flask(__name__)
    app.debug = True
    with mock.patch("flask_coverage.extension.Coverage") as Cov:
        Cov.current.return_value = mock.Mock()
        FlaskCoverage(app)
    rules = {r.rule for r in app.url_map.iter_rules()}
    assert "/debug/coverage/" in rules
    assert "/debug/coverage/report" in rules


def test_blueprint_registered_at_custom_prefix():
    app = Flask(__name__)
    app.debug = True
    with mock.patch("flask_coverage.extension.Coverage") as Cov:
        Cov.current.return_value = mock.Mock()
        FlaskCoverage(app, url_prefix="/_cov")
    rules = {r.rule for r in app.url_map.iter_rules()}
    assert "/_cov/" in rules
