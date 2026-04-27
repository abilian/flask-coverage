from __future__ import annotations

from html import escape
from typing import TYPE_CHECKING

from flask import (
    Blueprint,
    Response,
    current_app,
    jsonify,
    redirect,
    request,
    send_from_directory,
)

from .auth import require_auth

if TYPE_CHECKING:
    from flask.typing import ResponseReturnValue

    from .extension import FlaskCoverage


INDEX_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>flask-coverage</title>
  <style>
    body {{ font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
            margin: 2rem; max-width: 960px; }}
    h1 {{ font-size: 1.2rem; }}
    h2 {{ font-size: 1.0rem; margin-top: 2rem; }}
    pre {{ background: #f5f5f5; padding: 1rem; overflow-x: auto;
           border-radius: 4px; font-size: 0.85rem; }}
    nav a {{ margin-right: 1rem; }}
    form {{ display: inline-block; margin-right: 1rem; }}
    button, input {{ font: inherit; }}
    table {{ border-collapse: collapse; font-size: 0.85rem; }}
    td, th {{ padding: 0.25rem 0.75rem; text-align: left;
              border-bottom: 1px solid #eee; }}
    .flash {{ background: #efe; padding: 0.5rem 1rem; border-radius: 4px;
              border: 1px solid #cdc; margin-bottom: 1rem; }}
    .empty {{ color: #888; font-style: italic; }}
  </style>
</head>
<body>
  <h1>flask-coverage</h1>
  {flash}
  <p>
    <strong>Last refreshed:</strong> {refreshed_at}
    &nbsp;<em>(report is cached; refreshing this page does not regenerate it)</em>
    <br>
    <strong>Auto-save interval:</strong> {autosave}s
    &nbsp;<em>(bound on inter-worker staleness under gunicorn)</em>
  </p>
  <nav>
    <form method="post" action="{prefix}/refresh">
      <button type="submit">refresh report</button>
    </form>
    <a href="{prefix}/report">report (text)</a>
    <a href="{prefix}/html/">html report</a>
    <a href="{prefix}/files">files (json)</a>
    <a href="{prefix}/export">export (.coverage)</a>
    <form method="post" action="{prefix}/reset"
          onsubmit="return confirm('Erase coverage data?');">
      <button type="submit">reset</button>
    </form>
  </nav>

  <h2>Take a snapshot</h2>
  <form method="post" action="{prefix}/snapshot">
    <input type="text" name="label" placeholder="optional label"
           pattern="[A-Za-z0-9 _-]*" maxlength="50">
    <button type="submit">snapshot</button>
  </form>

  <h2>Snapshots</h2>
  {snapshots}

  <h2>Current report</h2>
  <pre>{report}</pre>
</body>
</html>
"""


def _render_snapshots_panel(snapshots: list[dict[str, object]], prefix: str) -> str:
    if not snapshots:
        return '<p class="empty">No snapshots yet.</p>'
    rows = []
    for s in snapshots:
        sid = escape(str(s["id"]))
        label = escape(str(s["label"])) if s["label"] else ""
        taken_at = escape(str(s["taken_at"]))
        size = s["size"]
        rows.append(
            f"<tr><td><code>{sid}</code></td><td>{label}</td>"
            f"<td>{taken_at}</td><td>{size}</td>"
            f'<td><a href="{prefix}/snapshots/{sid}">download</a></td></tr>'
        )
    body = "".join(rows)
    return (
        "<table><thead><tr>"
        "<th>id</th><th>label</th><th>taken_at (UTC)</th>"
        "<th>size</th><th></th>"
        "</tr></thead><tbody>" + body + "</tbody></table>"
    )


def make_blueprint(ext: FlaskCoverage) -> Blueprint:  # noqa: C901
    bp = Blueprint("flask_coverage", __name__)
    bp.before_request(require_auth)

    @bp.get("/")
    def index() -> Response:
        prefix = _prefix()
        flash = _flash_for(request.args.get("msg", ""), request.args.get("id", ""))
        meta = ext.cache_metadata() or ext.refresh_cache()
        body = INDEX_HTML.format(
            prefix=prefix,
            report=escape(ext.cached_text_report()),
            snapshots=_render_snapshots_panel(ext.list_snapshots(), prefix),
            flash=flash,
            refreshed_at=escape(str(meta.get("refreshed_at", "—"))),
            autosave=escape(str(meta.get("autosave_interval_seconds", "—"))),
        )
        return Response(body, mimetype="text/html")

    @bp.get("/report")
    def report() -> Response:
        return Response(ext.cached_text_report(), mimetype="text/plain")

    @bp.post("/refresh")
    def refresh() -> ResponseReturnValue:
        meta = ext.refresh_cache()
        if _wants_json():
            return jsonify(meta)
        return redirect(f"{_prefix()}/?msg=refreshed", code=303)

    @bp.post("/snapshot")
    def snapshot() -> ResponseReturnValue:
        label = (request.form.get("label") or request.args.get("label") or "").strip()
        info = ext.take_snapshot(label or None)
        if _wants_json():
            return jsonify(info)
        return redirect(f"{_prefix()}/?msg=snapshot-saved&id={info['id']}", code=303)

    @bp.get("/snapshots")
    def snapshots_list() -> Response:
        return jsonify(ext.list_snapshots())

    @bp.get("/snapshots/<snap_id>")
    def snapshot_download(snap_id: str) -> Response:
        path = ext.snapshot_path(snap_id)
        if path is None:
            return Response("snapshot not found\n", status=404, mimetype="text/plain")
        return send_from_directory(
            path.parent,
            path.name,
            as_attachment=True,
            mimetype="application/octet-stream",
        )

    @bp.get("/export")
    def export() -> Response:
        data = ext.cached_export_bytes()
        if data is None:
            return Response(
                "no coverage data file yet\n", status=404, mimetype="text/plain"
            )
        download_name = ext.data_file_path().name or ".coverage"
        resp = Response(data, mimetype="application/octet-stream")
        resp.headers["Content-Disposition"] = f'attachment; filename="{download_name}"'
        return resp

    @bp.post("/reset")
    def reset() -> ResponseReturnValue:
        ext.reset()
        if _wants_json():
            return jsonify({"status": "reset"})
        return redirect(f"{_prefix()}/?msg=reset", code=303)

    @bp.get("/files")
    def files() -> Response:
        return jsonify(ext.cached_files())

    @bp.get("/html/")
    def html_index() -> Response:
        directory = ext.cached_html_dir()
        if directory is None or not (directory / "index.html").exists():
            return Response(
                "html report not generated yet — POST to /refresh\n",
                status=404,
                mimetype="text/plain",
            )
        return send_from_directory(directory, "index.html")

    @bp.get("/html/<path:filename>")
    def html_asset(filename: str) -> Response:
        directory = ext.cached_html_dir()
        if directory is None:
            return Response(
                "html report not generated yet\n", status=404, mimetype="text/plain"
            )
        return send_from_directory(directory, filename)

    return bp


def _prefix() -> str:
    """Best-effort: return the blueprint's mounted url_prefix."""
    ext = current_app.extensions.get("coverage")
    return ext.url_prefix if ext else "/debug/coverage"


def _flash_for(msg: str, snap_id: str) -> str:
    if msg == "snapshot-saved":
        return (
            f'<div class="flash">Snapshot saved: <code>{escape(snap_id)}</code></div>'
        )
    if msg == "refreshed":
        return '<div class="flash">Report refreshed.</div>'
    if msg == "reset":
        return '<div class="flash">Coverage data erased.</div>'
    return ""


def _wants_json() -> bool:
    """True if the client clearly prefers JSON (XHR / explicit Accept)."""
    accept = request.accept_mimetypes
    if accept.best == "application/json":
        return True
    return accept["application/json"] > accept["text/html"]
