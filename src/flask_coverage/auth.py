from __future__ import annotations

import base64
import hmac
import os

from flask import Response, current_app, request

PASSWORD_ENV = "FLASK_COVERAGE_PASSWORD"  # noqa: S105
USERNAME_ENV = "FLASK_COVERAGE_USERNAME"
DEFAULT_USERNAME = "admin"


class AuthConfigError(RuntimeError):
    """Raised at blueprint registration when no auth method is configured."""


def auth_is_configured() -> bool:
    """True if a password env var is set or the app is in debug mode."""
    return bool(os.environ.get(PASSWORD_ENV)) or bool(current_app and current_app.debug)


def require_auth() -> Response | None:
    """Flask `before_request` callback. Returns a 401 response if auth fails.

    Order:
      1. If a custom `auth` callback is configured on the extension, use it.
      2. Else, if `app.debug` is True, allow.
      3. Else, if `FLASK_COVERAGE_PASSWORD` is set, require HTTP Basic auth.
      4. Else, deny (the blueprint should not have been registered, but be safe).
    """
    ext = current_app.extensions.get("coverage")
    if ext is not None and ext.auth is not None:
        return None if ext.auth() else _unauthorized()

    if current_app.debug:
        return None

    password = os.environ.get(PASSWORD_ENV)
    if not password:
        return _unauthorized()

    username = os.environ.get(USERNAME_ENV, DEFAULT_USERNAME)
    if _check_basic_auth(username, password):
        return None
    return _unauthorized()


def _check_basic_auth(expected_user: str, expected_password: str) -> bool:
    header = request.headers.get("Authorization", "")
    if not header.startswith("Basic "):
        return False
    try:
        decoded = base64.b64decode(header[6:].strip()).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return False
    user, _, password = decoded.partition(":")
    user_ok = hmac.compare_digest(user.encode(), expected_user.encode())
    pw_ok = hmac.compare_digest(password.encode(), expected_password.encode())
    return user_ok and pw_ok


def _unauthorized() -> Response:
    resp = Response("Authentication required.\n", status=401, mimetype="text/plain")
    resp.headers["WWW-Authenticate"] = 'Basic realm="flask-coverage"'
    return resp
