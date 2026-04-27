"""The actual demo Flask app — everything here is fully measurable.

This module is imported *after* `start_early()` runs in `demo.py`, so every
line below is in scope for coverage from line 1.
"""

from __future__ import annotations

from flask import Flask, request

from flask_coverage import FlaskCoverage


def home() -> str:
    return "hello, flask-coverage"


def maybe() -> str:
    if request.args.get("fail"):
        return "branch B"
    return "branch A"


def never_called() -> str:
    return "this line stays missing in /report until you hit /never-called"


def create_app() -> Flask:
    app = Flask(__name__)
    app.add_url_rule("/", view_func=home)
    app.add_url_rule("/maybe", view_func=maybe)
    app.add_url_rule("/never-called", view_func=never_called)
    FlaskCoverage(app)
    return app
