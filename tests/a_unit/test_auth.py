from __future__ import annotations

import base64

import pytest
from flask import Flask

from flask_coverage.auth import require_auth


@pytest.fixture
def app(monkeypatch):
    monkeypatch.delenv("FLASK_COVERAGE_PASSWORD", raising=False)
    monkeypatch.delenv("FLASK_COVERAGE_USERNAME", raising=False)
    return Flask(__name__)


def _basic(user: str, password: str) -> str:
    raw = f"{user}:{password}".encode()
    return "Basic " + base64.b64encode(raw).decode()


class FakeExt:
    def __init__(self, auth=None):
        self.auth = auth


def test_require_auth_passes_in_debug(app):
    app.debug = True
    app.extensions["coverage"] = FakeExt()
    with app.test_request_context("/"):
        assert require_auth() is None


def test_require_auth_uses_custom_callback_pass(app):
    app.debug = False
    app.extensions["coverage"] = FakeExt(auth=lambda: True)
    with app.test_request_context("/"):
        assert require_auth() is None


def test_require_auth_uses_custom_callback_fail(app):
    app.debug = False
    app.extensions["coverage"] = FakeExt(auth=lambda: False)
    with app.test_request_context("/"):
        resp = require_auth()
        assert resp.status_code == 401


def test_require_auth_basic_auth_pass(app, monkeypatch):
    monkeypatch.setenv("FLASK_COVERAGE_PASSWORD", "s3cret")
    app.debug = False
    app.extensions["coverage"] = FakeExt()
    headers = {"Authorization": _basic("admin", "s3cret")}
    with app.test_request_context("/", headers=headers):
        assert require_auth() is None


def test_require_auth_basic_auth_fail(app, monkeypatch):
    monkeypatch.setenv("FLASK_COVERAGE_PASSWORD", "s3cret")
    app.debug = False
    app.extensions["coverage"] = FakeExt()
    headers = {"Authorization": _basic("admin", "wrong")}
    with app.test_request_context("/", headers=headers):
        resp = require_auth()
        assert resp.status_code == 401
        assert resp.headers["WWW-Authenticate"].startswith("Basic")


def test_require_auth_basic_auth_missing_header(app, monkeypatch):
    monkeypatch.setenv("FLASK_COVERAGE_PASSWORD", "s3cret")
    app.debug = False
    app.extensions["coverage"] = FakeExt()
    with app.test_request_context("/"):
        resp = require_auth()
        assert resp.status_code == 401


def test_require_auth_no_password_no_debug_denies(app):
    app.debug = False
    app.extensions["coverage"] = FakeExt()
    with app.test_request_context("/"):
        resp = require_auth()
        assert resp.status_code == 401
