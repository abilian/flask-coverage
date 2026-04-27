from __future__ import annotations

import atexit
import contextlib
import io
import json
import logging
import os
import shutil
import tempfile
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from coverage import Coverage
from coverage.exceptions import CoverageException

from .auth import PASSWORD_ENV
from .blueprint import make_blueprint

log = logging.getLogger("flask_coverage")

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from flask import Flask


class FlaskCoverage:  # noqa: PLR0904
    """Live coverage measurement for a running Flask application.

    Wraps a `Coverage` instance and registers a debug blueprint at
    `url_prefix` (default `/debug/coverage`) that exposes routes to inspect,
    snapshot, export, and reset the coverage data.

    On `init_app`, the extension adopts an already-running `Coverage` instance
    if one exists (e.g. started via `start_early()`, the `flask-coverage` CLI,
    the `COVERAGE_PROCESS_START` env var, or pytest-cov). Otherwise it creates
    and starts one itself.
    """

    def __init__(  # noqa: PLR0913
        self,
        app: Flask | None = None,
        *,
        url_prefix: str = "/debug/coverage",
        auth: Callable[[], bool] | None = None,
        config_file: str | None = None,
        snapshot_dir: str | Path | None = None,
        cache_dir: str | Path | None = None,
        autosave_interval: float = 30.0,
    ) -> None:
        self.url_prefix = url_prefix
        self.auth = auth
        self.config_file = config_file
        self.autosave_interval = autosave_interval
        self._snapshot_dir = Path(snapshot_dir) if snapshot_dir else None
        self._cache_dir = Path(cache_dir) if cache_dir else None
        self._cov: Coverage | None = None
        self._we_started_it = False
        self._html_dir: str | None = None
        self._autosave_stop: threading.Event | None = None
        self._autosave_thread: threading.Thread | None = None
        if app is not None:
            self.init_app(app)

    def init_app(self, app: Flask) -> None:
        if _is_disabled():
            return
        self._check_auth_or_raise(app)

        existing = Coverage.current()
        if existing is not None:
            self._cov = existing
            self._we_started_it = False
        else:
            self._cov = self._make_coverage(app)
            self._cov.start()
            self._we_started_it = True
            atexit.register(self._on_shutdown)
            self._start_autosave()

        app.register_blueprint(make_blueprint(self), url_prefix=self.url_prefix)
        app.extensions.setdefault("coverage", self)

    def _check_auth_or_raise(self, app: Flask) -> None:
        if self.auth is not None or app.debug or os.environ.get(PASSWORD_ENV):
            return
        msg = (
            "FlaskCoverage refusing to register: app is not in debug mode and "
            f"no auth method is configured. Set the {PASSWORD_ENV} env var or "
            "pass an `auth` callback to FlaskCoverage(...)."
        )
        raise RuntimeError(msg)

    # ------------------------------------------------------------------ #
    # Public ops API used by the blueprint
    # ------------------------------------------------------------------ #

    @property
    def coverage(self) -> Coverage:
        if self._cov is None:
            msg = "FlaskCoverage has not been initialized with an app yet."
            raise RuntimeError(msg)
        return self._cov

    def text_report(self) -> str:
        """Return a `coverage report`-style text summary.

        Merges sibling parallel-mode files (`.coverage.<host>.<pid>.*`) so the
        report covers all gunicorn/uwsgi workers, not just the one serving
        this request.
        """
        buf = io.StringIO()
        with self._combined_coverage() as cov:
            try:
                cov.report(file=buf)
            except CoverageException as exc:
                return f"# no coverage data: {exc}\n"
        return buf.getvalue()

    def export_combined_bytes(self) -> bytes | None:
        """Return the merged `.coverage` data file as bytes, or None if absent."""
        with self._combined_coverage() as merged:
            try:
                path = Path(merged.get_data().data_filename())
            except (AttributeError, TypeError):
                return None
            if not path.exists():
                return None
            return path.read_bytes()

    def file_stats(self) -> list[dict[str, object]]:
        """Per-file coverage stats, computed live — bypasses the cache.

        Use `cached_files()` to read the cached version that the `/files`
        endpoint serves.
        """
        with self._combined_coverage() as cov:
            return _compute_file_stats(cov)

    def cached_text_report(self) -> str:
        self.ensure_cache()
        path = self.cache_dir_path() / "report.txt"
        if not path.exists():
            return "# no coverage data yet\n"
        return path.read_text()

    def cached_files(self) -> list[dict[str, object]]:
        self.ensure_cache()
        path = self.cache_dir_path() / "files.json"
        if not path.exists():
            return []
        try:
            return json.loads(path.read_text())
        except (OSError, json.JSONDecodeError):
            return []

    def cached_html_dir(self) -> Path | None:
        """Directory containing the cached HTML report, or None if not built."""
        self.ensure_cache()
        d = self.cache_dir_path() / "html"
        return d if d.is_dir() else None

    def cached_export_bytes(self) -> bytes | None:
        self.ensure_cache()
        path = self.cache_dir_path() / "merged.coverage"
        if not path.exists():
            return None
        return path.read_bytes()

    def html_report_dir_or_none(self) -> str | None:
        """Return the cached HTML report directory without regenerating."""
        return self._html_dir

    def html_report_dir(self) -> str:
        """Generate an HTML coverage report and return the output directory.

        The directory is stable for the lifetime of the process (created on
        first call, cleaned up at exit). The report is regenerated on every
        call so it reflects current data — sub-asset requests should NOT call
        this; they should serve from the cached dir directly.
        """
        if self._html_dir is None:
            self._html_dir = tempfile.mkdtemp(prefix="flask-coverage-html-")
            atexit.register(self._cleanup_html_dir)
        with self._combined_coverage() as cov, contextlib.suppress(CoverageException):
            cov.html_report(directory=self._html_dir)
        return self._html_dir

    def _cleanup_html_dir(self) -> None:
        if self._html_dir is not None:
            shutil.rmtree(self._html_dir, ignore_errors=True)
            self._html_dir = None

    # ------------------------------------------------------------------ #
    # Snapshots — timestamped saved copies of merged coverage data
    # ------------------------------------------------------------------ #

    def take_snapshot(self, label: str | None = None) -> dict[str, object]:
        """Save a timestamped copy of the current merged coverage data.

        Returns metadata `{id, label, size, taken_at}`. The snapshot file
        is a regular `.coverage` data file and can be loaded by
        `coverage combine` or `coverage report --data-file=...`.
        """
        with self._combined_coverage() as merged:
            src = Path(merged.get_data().data_filename())
            if not src.exists():
                msg = "no coverage data on disk yet — nothing to snapshot"
                raise RuntimeError(msg)
            ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
            slug = _slugify(label) if label else None
            name = f"{ts}-{slug}.coverage" if slug else f"{ts}.coverage"
            dst_dir = self._resolve_snapshot_dir()
            dst_dir.mkdir(parents=True, exist_ok=True)
            dst = dst_dir / name
            shutil.copy(src, dst)
        return _snapshot_info(dst, label_hint=label)

    def list_snapshots(self) -> list[dict[str, object]]:
        """Return all snapshots, newest first, with metadata."""
        d = self._resolve_snapshot_dir()
        if not d.exists():
            return []
        return [
            _snapshot_info(f)
            for f in sorted(d.glob("*.coverage"), reverse=True)
            if f.is_file()
        ]

    def snapshot_path(self, snap_id: str) -> Path | None:
        """Return the absolute path of a snapshot, or None if missing or unsafe.

        Validates that the resolved path stays within the snapshot directory
        (rejects path-traversal attempts).
        """
        d = self._resolve_snapshot_dir().resolve()
        try:
            candidate = (d / snap_id).resolve()
        except OSError:
            return None
        try:
            candidate.relative_to(d)
        except ValueError:
            return None
        if not candidate.is_file():
            return None
        return candidate

    def _resolve_snapshot_dir(self) -> Path:
        if self._snapshot_dir is not None:
            return self._snapshot_dir
        return self.data_file_path().parent / ".flask-coverage-snapshots"

    # ------------------------------------------------------------------ #
    # Cached reporting — all read endpoints serve from the cache, which is
    # only regenerated on explicit POST /refresh (or on the very first read).
    # File-locked so concurrent workers don't stampede.
    # ------------------------------------------------------------------ #

    def cache_dir_path(self) -> Path:
        if self._cache_dir is not None:
            return self._cache_dir
        return self.data_file_path().parent / ".flask-coverage-cache"

    def cache_metadata(self) -> dict[str, object] | None:
        meta_path = self.cache_dir_path() / "meta.json"
        if not meta_path.exists():
            return None
        try:
            return json.loads(meta_path.read_text())
        except (OSError, json.JSONDecodeError):
            return None

    def ensure_cache(self) -> dict[str, object]:
        """Refresh the cache only if it doesn't exist yet. Used as a soft init."""
        meta = self.cache_metadata()
        if meta is not None:
            return meta
        return self.refresh_cache()

    def refresh_cache(self) -> dict[str, object]:
        """Regenerate every cached artifact. Holds an exclusive file lock."""
        cache_dir = self.cache_dir_path()
        cache_dir.mkdir(parents=True, exist_ok=True)
        with _file_lock(cache_dir / "regenerate.lock"):
            start = time.monotonic()
            self._regenerate_cache(cache_dir)
            duration = time.monotonic() - start
            meta: dict[str, object] = {
                "refreshed_at": datetime.now(UTC).isoformat(),
                "duration_seconds": round(duration, 3),
                "autosave_interval_seconds": self.autosave_interval,
            }
            (cache_dir / "meta.json").write_text(json.dumps(meta, indent=2))
        return meta

    def _regenerate_cache(self, cache_dir: Path) -> None:
        with self._combined_coverage() as cov:
            buf = io.StringIO()
            try:
                cov.report(file=buf)
            except CoverageException as exc:
                buf.write(f"# no coverage data: {exc}\n")
            (cache_dir / "report.txt").write_text(buf.getvalue())

            stats = _compute_file_stats(cov)
            (cache_dir / "files.json").write_text(json.dumps(stats, indent=2))

            html_dir = cache_dir / "html"
            shutil.rmtree(html_dir, ignore_errors=True)
            html_dir.mkdir(parents=True, exist_ok=True)
            with contextlib.suppress(CoverageException):
                cov.html_report(directory=str(html_dir))

            try:
                src = Path(cov.get_data().data_filename())
                if src.exists():
                    shutil.copy(src, cache_dir / "merged.coverage")
            except (AttributeError, TypeError):
                pass

    def reset(self) -> None:
        """Erase all collected coverage data and start fresh."""
        cov = self.coverage
        cov.erase()
        # `erase()` stops collection; restart so the app keeps being measured.
        if self._we_started_it:
            cov.start()

    def data_file_path(self) -> Path:
        """Path to the on-disk `.coverage` data file (after a snapshot/save)."""
        try:
            return Path(self.coverage.get_data().data_filename())
        except (AttributeError, TypeError):
            p = Path(self.coverage.config.data_file)
            return p if p.is_absolute() else p.resolve()

    # ------------------------------------------------------------------ #
    # Internals
    # ------------------------------------------------------------------ #

    @contextlib.contextmanager
    def _combined_coverage(self) -> Iterator[Coverage]:
        """Yield a Coverage instance whose data merges all sibling parallel files.

        If no parallel-mode siblings exist, yields the running Coverage as-is
        (zero-cost path). Otherwise, copies the running data file and all
        siblings to a temp dir, runs `combine()` there (non-destructive on the
        originals), and yields a fresh Coverage pointed at the merged file.
        """
        self.coverage.save()
        data_path = self.data_file_path()
        siblings = _find_parallel_siblings(data_path)
        if not siblings:
            yield self.coverage
            return
        with tempfile.TemporaryDirectory(prefix="flask-coverage-") as tmp:
            tmp_path = Path(tmp)
            if data_path.exists():
                shutil.copy(data_path, tmp_path / data_path.name)
            for f in siblings:
                shutil.copy(f, tmp_path / f.name)
            target = tmp_path / data_path.name
            cfg = self.config_file
            merged = (
                Coverage(data_file=str(target), config_file=cfg)
                if cfg
                else Coverage(data_file=str(target))
            )
            merged.combine([str(tmp_path)], keep=False)
            merged.load()
            yield merged

    def _make_coverage(self, app: Flask) -> Coverage:
        cfg = self.config_file or _find_pyproject(app)
        if cfg is not None:
            return Coverage(config_file=cfg)
        return Coverage()

    def _on_shutdown(self) -> None:
        self._stop_autosave()
        cov = self._cov
        if cov is None or not self._we_started_it:
            return
        # Best-effort: never let interpreter shutdown trip on a noisy traceback.
        with contextlib.suppress(Exception):
            cov.stop()
            cov.save()

    # ------------------------------------------------------------------ #
    # Auto-save thread — keeps each worker's on-disk data fresh so a
    # report served by any single worker reflects all workers within
    # ~autosave_interval seconds.
    # ------------------------------------------------------------------ #

    def _start_autosave(self) -> None:
        if self.autosave_interval <= 0:
            return
        stop = threading.Event()
        thread = threading.Thread(
            target=self._autosave_loop,
            args=(stop,),
            name="flask-coverage-autosave",
            daemon=True,
        )
        self._autosave_stop = stop
        self._autosave_thread = thread
        thread.start()

    def _autosave_loop(self, stop: threading.Event) -> None:
        while not stop.wait(self.autosave_interval):
            cov = self._cov
            if cov is None:
                return
            try:
                cov.save()
            except Exception:
                log.exception("flask-coverage autosave failed")

    def _stop_autosave(self) -> None:
        stop = self._autosave_stop
        if stop is not None:
            stop.set()
        # No join — the thread is a daemon and we don't want to block exit.


def start_early(config_file: str | None = None) -> Coverage | None:
    """Start coverage measurement before application modules are imported.

    Intended to be the very first call in `wsgi.py` / `app.py`. Returns `None`
    (no-op) when:
      - `FLASK_COVERAGE_DISABLED` is set to a truthy value, or
      - a `Coverage` instance is already running (e.g. `COVERAGE_PROCESS_START`,
        or pytest-cov).
    """
    if _is_disabled():
        return None
    if Coverage.current() is not None:
        return None
    cov = Coverage(config_file=config_file) if config_file else Coverage()
    cov.start()
    return cov


DISABLED_ENV = "FLASK_COVERAGE_DISABLED"
_FALSY = {"", "0", "false", "no", "off"}


def _is_disabled() -> bool:
    return os.environ.get(DISABLED_ENV, "").strip().lower() not in _FALSY


def _find_pyproject(app: Flask) -> str | None:
    path = Path(app.root_path).resolve()
    for parent in (path, *path.parents):
        candidate = parent / "pyproject.toml"
        if candidate.exists():
            return str(candidate)
    return None


@contextlib.contextmanager
def _file_lock(lock_path: Path) -> Iterator[None]:
    """Acquire an exclusive lock on `lock_path`. No-op on Windows."""
    try:
        import fcntl  # noqa: PLC0415
    except ImportError:
        yield
        return
    fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _compute_file_stats(cov: Coverage) -> list[dict[str, object]]:
    """Per-file stats from a (loaded) Coverage instance."""
    out: list[dict[str, object]] = []
    data = cov.get_data()
    for f in sorted(data.measured_files()):
        try:
            _, executable, _excluded, missing, _ = cov.analysis2(f)
        except CoverageException:
            continue
        n_exec = len(executable)
        n_miss = len(missing)
        n_run = n_exec - n_miss
        pct = (n_run / n_exec * 100.0) if n_exec else 100.0
        out.append({
            "file": f,
            "statements": n_exec,
            "missing": n_miss,
            "covered": n_run,
            "percent": round(pct, 2),
        })
    return out


_TIMESTAMP_LEN = 16  # length of "20260426T161200Z"


def _slugify(s: str) -> str:
    """Conservative slug for filenames: lowercase alnum + hyphens, max 50 chars."""
    out = "".join(c if c.isalnum() else "-" for c in s.lower())
    cleaned = "-".join(p for p in out.split("-") if p)[:50]
    return cleaned or "label"


def _snapshot_info(path: Path, label_hint: str | None = None) -> dict[str, object]:
    """Build a metadata dict from a snapshot file path."""
    stat = path.stat()
    label: str | None = label_hint
    if label is None:
        # Filename layout: "<16-char ts>[-<slug>].coverage"
        stem = path.stem
        if len(stem) > _TIMESTAMP_LEN and stem[_TIMESTAMP_LEN] == "-":
            label = stem[_TIMESTAMP_LEN + 1 :] or None
    return {
        "id": path.name,
        "label": label,
        "size": stat.st_size,
        "taken_at": datetime.fromtimestamp(stat.st_mtime, tz=UTC).isoformat(),
    }


def _find_parallel_siblings(data_path: Path) -> list[Path]:
    """Return parallel-mode coverage files that share the same base name.

    coverage.py's parallel mode writes files like `.coverage.<host>.<pid>.<rand>`.
    Only siblings with at least one extra suffix are considered (the "live"
    file itself is excluded).
    """
    parent = data_path.parent if data_path.parent != Path() else Path()
    if not parent.exists():
        return []
    base = data_path.name
    candidates = parent.glob(f"{base}.*")
    return [p for p in candidates if p.is_file() and p != data_path]
