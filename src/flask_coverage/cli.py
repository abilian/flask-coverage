from __future__ import annotations

import sys

from flask.cli import main as flask_main

from .extension import start_early

HELP = """\
Usage: flask-coverage <flask args...>

Starts coverage measurement, then runs the Flask CLI with the given
arguments. Equivalent to:

    coverage run -m flask <flask args...>

Example:
    flask-coverage --app myapp run --debug

For long-lived servers (gunicorn, uwsgi), prefer setting the
COVERAGE_PROCESS_START env var instead, and add `FlaskCoverage(app)`
to your app factory.
"""


def main() -> None:
    args = sys.argv[1:]
    if not args or args[0] in {"-h", "--help"}:
        sys.stdout.write(HELP)
        return

    start_early()

    sys.argv = ["flask", *args]
    flask_main()
