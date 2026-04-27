# Changelog

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.2.0] - 2026-04-27

`flask-coverage` now behaves predictably under `gunicorn -w N`, with a clear story for freshness, performance, and operator control.

### Multi-worker reporting under gunicorn

Each worker runs an auto-save thread that calls `cov.save()` every `autosave_interval` seconds (default `30`, set to `0` to disable). This bounds inter-worker staleness — when the worker handling `/refresh` merges sibling `.coverage.<host>.<pid>.*` files, those files are at most ~30s out of date. The merge is non-destructive: per-worker files on disk are never deleted, so workers keep accumulating data normally.

### Cached reporting with explicit refresh

`/report`, `/files`, `/html/`, and `/export` now serve from a file-based cache (`cache_dir`, default `.flask-coverage-cache/`). Only `POST /refresh` regenerates it — refreshing the browser never does. This keeps dashboard cost predictable and prevents accidental thundering herds. Cache regeneration is file-locked (`fcntl.flock`) across workers.

The dashboard surfaces both freshness signals: the cache's `Last refreshed` timestamp and the worker auto-save interval.

### Real snapshots

`POST /snapshot` now does what the name suggests: it copies the merged data to `<snapshot_dir>/<UTC-timestamp>[-<slug>].coverage`. List with `GET /snapshots`, download with `GET /snapshots/<id>` (with path-traversal protection). The dashboard has a labelled snapshot form and a panel of saved snapshots with download links.

### Content negotiation on POST endpoints

`POST /snapshot`, `/refresh`, and `/reset` now content-negotiate: HTML clients get a `303` redirect to the dashboard with a flash message; clients that send `Accept: application/json` get JSON.

### Breaking changes

- `POST /snapshot` no longer returns `{files_measured, lines_executed, data_file}`. For per-file stats, use `GET /files`. For the new snapshot metadata, send `Accept: application/json`.
- POST endpoints redirect by default. JSON consumers must opt in via `Accept: application/json`.

### New configuration

```python
FlaskCoverage(
    app,
    snapshot_dir=...,        # default: .flask-coverage-snapshots/
    cache_dir=...,           # default: .flask-coverage-cache/
    autosave_interval=30.0,  # seconds; 0 disables
)
```

## [0.1.0] - 2026-04-26

First release. A Flask extension that wraps [coverage.py](https://coverage.readthedocs.io/) so you can read live coverage from a running app — useful for browser tests (Playwright, Selenium) and for measuring what a production canary actually exercises.

### What you get

`FlaskCoverage(app)` mounts a debug blueprint at `/debug/coverage` with:

- a dashboard,
- a text report (same format as `coverage report`),
- coverage.py's native HTML report (per-file source views with line highlighting),
- a JSON list of measured files with stats,
- a `.coverage` data-file export,
- a reset action.

Configuration comes from `[tool.coverage.*]` in `pyproject.toml` automatically.

### Coverage adoption

When a `Coverage` instance is already running — started by `start_early()`, the `COVERAGE_PROCESS_START` env var, the `flask-coverage` CLI shim, or `pytest-cov` — the extension picks it up instead of creating a duplicate tracer.

### Security

The blueprint exposes filesystem paths, so registration is fail-closed unless one of: `app.debug` is `True`, `FLASK_COVERAGE_PASSWORD` is set (HTTP basic auth, constant-time compare), or a custom `auth=` callback is provided. Otherwise `FlaskCoverage(app)` raises.

### Operational kill switch

`FLASK_COVERAGE_DISABLED=1` makes `FlaskCoverage(app)` and `start_early()` no-ops. Use it to pull tracing in production without redeploying.

### Caveats

Coverage measurement carries some overhead — under 15% on Python 3.12+ thanks to `sys.monitoring`. Lines that executed before `Coverage.start()` are not measurable. For accurate real-world results, start coverage from outside the process (`COVERAGE_PROCESS_START`) or via a tiny bootstrap module that calls `start_early()` first.
