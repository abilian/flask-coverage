"""Bootstrap module. Starts coverage *before* any application code is imported.

Run:
    uv run flask --app examples/demo run --debug

Then visit http://127.0.0.1:5000/debug/coverage/ and exercise the routes.

Everything interesting lives in `demo_app.py`; this file's only job is to
start coverage as early as possible. The trade-off — by design — is that
this tiny bootstrap module itself shows poor coverage in the report (its
top lines necessarily run before tracing starts). That's a feature, not a
bug: it means *all* of `demo_app.py` is measurable.
"""

from __future__ import annotations

from flask_coverage import start_early

start_early()

from demo_app import create_app  # noqa: E402

app = create_app()
