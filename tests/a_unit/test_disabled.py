"""FLASK_COVERAGE_DISABLED kill switch."""

from __future__ import annotations

from unittest import mock

import pytest
from flask import Flask

from flask_coverage import FlaskCoverage, start_early


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv("FLASK_COVERAGE_PASSWORD", raising=False)
    monkeypatch.delenv("FLASK_COVERAGE_DISABLED", raising=False)


@pytest.mark.parametrize("value", ["1", "true", "yes", "on", "TRUE", "Yes"])
def test_disabled_skips_init(monkeypatch, value):
    monkeypatch.setenv("FLASK_COVERAGE_DISABLED", value)
    app = Flask(__name__)
    app.debug = False
    with mock.patch("flask_coverage.extension.Coverage") as cov_class:
        FlaskCoverage(app)
    cov_class.current.assert_not_called()
    cov_class.assert_not_called()
    assert "coverage" not in app.extensions
    rules = {r.rule for r in app.url_map.iter_rules()}
    assert "/debug/coverage/" not in rules


@pytest.mark.parametrize("value", ["", "0", "false", "no", "off"])
def test_falsy_values_do_not_disable(monkeypatch, value):
    monkeypatch.setenv("FLASK_COVERAGE_DISABLED", value)
    app = Flask(__name__)
    app.debug = True
    with mock.patch("flask_coverage.extension.Coverage") as cov_class:
        cov_class.current.return_value = mock.Mock()
        FlaskCoverage(app)
    assert "coverage" in app.extensions


def test_disabled_makes_start_early_a_noop(monkeypatch):
    monkeypatch.setenv("FLASK_COVERAGE_DISABLED", "1")
    with mock.patch("flask_coverage.extension.Coverage") as cov_class:
        result = start_early()
    assert result is None
    cov_class.current.assert_not_called()
    cov_class.assert_not_called()


def test_disabled_does_not_require_auth(monkeypatch):
    """When disabled, the auth check is skipped — no surprise RuntimeError."""
    monkeypatch.setenv("FLASK_COVERAGE_DISABLED", "1")
    app = Flask(__name__)
    app.debug = False
    # No password set, no auth callback, not debug — would normally raise.
    FlaskCoverage(app)
    assert "coverage" not in app.extensions
