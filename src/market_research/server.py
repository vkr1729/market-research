"""`mr serve`: local reading server for the dashboard, with "Refresh with Claude / Agy" buttons.

Security model (the API can start an agent on this machine):
- binds to 127.0.0.1 only;
- rejects requests whose Host header isn't this server (blocks DNS-rebinding pages);
- every API call needs a random per-process token that is injected only into pages this server serves,
  sent in a custom header (so cross-site pages can neither read it nor send it without a CORS preflight,
  which this server never approves);
- POST additionally requires a same-origin Origin header when one is present.
"""

from __future__ import annotations

import json
import mimetypes
import secrets
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

from . import jobs, metrics, pulse, render

REPORTS = jobs.REPORTS


class DashboardServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port: int):
        super().__init__(("127.0.0.1", port), Handler)
        self.port = port
        self.token = secrets.token_urlsafe(24)
        self.allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}


class Handler(BaseHTTPRequestHandler):
    server: DashboardServer
    server_version = "mr-serve"

    def log_message(self, fmt, *args):  # quieter console: only API calls and errors
        if self.path.startswith("/api/") or (args and str(args[1])[:1] in "45"):
            super().log_message(fmt, *args)

    # ---------- helpers ----------
    def _send(self, status: int, body: bytes, ctype: str, extra: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status: int, obj) -> None:
        self._send(status, json.dumps(obj).encode(), "application/json")

    def _host_ok(self) -> bool:
        return self.headers.get("Host", "") in self.server.allowed_hosts

    def _token_ok(self) -> bool:
        return secrets.compare_digest(self.headers.get("X-MR-Token", ""), self.server.token)

    def _origin_ok(self) -> bool:
        origin = self.headers.get("Origin")
        return origin is None or urlparse(origin).netloc in self.server.allowed_hosts

    def _inject(self, html: str) -> str:
        asof = jobs.target_asof()
        week = metrics.iso_week_label(asof)
        exists = (REPORTS / week / "narrative.md").exists()
        target = f"{'rebuild' if exists else 'build'} {week} (week ending {asof:%Y-%m-%d})"
        pa = pulse.pulse_asof()
        why = pulse.unavailable(pa)
        base = pulse.baseline_dir(pa, REPORTS) if not why else None
        info = {"token": self.server.token, "target": target, "week": week, "rebuild": exists, "enabled": jobs.ENABLED,
                "pulse": {"ok": why is None, "reason": why, "date": pa.strftime("%Y-%m-%d"),
                          "target": f"through {pa:%a %d %b}" + (f", checks {base.name}" if base else ""),
                          "latest": pulse.latest(REPORTS / "pulse")}}
        snippet = f"<script>window.MR_LOCAL={json.dumps(info)};</script>"
        if "</head>" in html:
            return html.replace("</head>", snippet + "</head>", 1)
        return snippet + html

    # ---------- routes ----------
    def do_GET(self):  # noqa: N802
        if not self._host_ok():
            return self._send(HTTPStatus.FORBIDDEN, b"forbidden host", "text/plain")
        path = urlparse(self.path).path
        if path == "/":
            weeks = render.list_weeks(REPORTS)
            loc = f"/{weeks[-1]}/dashboard.html" if weeks else "/index.html"
            return self._send(HTTPStatus.FOUND, b"", "text/plain", {"Location": loc})
        if path in ("/pulse", "/pulse/"):
            lp = pulse.latest(REPORTS / "pulse")
            return self._send(HTTPStatus.FOUND, b"", "text/plain", {"Location": lp["url"] if lp else "/"})
        if path.startswith("/api/"):
            if not self._token_ok():
                return self._json(HTTPStatus.FORBIDDEN, {"error": "bad token"})
            if path == "/api/jobs/current":
                return self._json(HTTPStatus.OK, {"job": jobs.current()})
            if path == "/api/jobs":
                return self._json(HTTPStatus.OK, {"jobs": jobs.list_jobs()[-20:]})
            if path.startswith("/api/jobs/") and path.endswith("/log"):
                job_id = path.split("/")[3]
                if "/" in job_id or ".." in job_id or not jobs.read_status(job_id):
                    return self._json(HTTPStatus.NOT_FOUND, {"error": "no such job"})
                log = (jobs.job_dir(job_id) / "runner.log").read_text(errors="replace")[-20000:]
                return self._send(HTTPStatus.OK, log.encode(), "text/plain; charset=utf-8")
            return self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})
        return self._static(path)

    do_HEAD = do_GET

    def do_POST(self):  # noqa: N802
        if not (self._host_ok() and self._origin_ok()):
            return self._json(HTTPStatus.FORBIDDEN, {"error": "forbidden"})
        if not self._token_ok():
            return self._json(HTTPStatus.FORBIDDEN, {"error": "bad token"})
        if urlparse(self.path).path != "/api/refresh":
            return self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})
        try:
            length = min(int(self.headers.get("Content-Length", "0")), 10_000)
            body = json.loads(self.rfile.read(length) or b"{}")
            job = jobs.start(str(body.get("agent", "")), kind=str(body.get("kind", "weekly")),
                             confirm_rebuild=body.get("confirm") is True)
        except ValueError as exc:
            return self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
        except RuntimeError as exc:
            return self._json(HTTPStatus.CONFLICT, {"error": str(exc)})
        return self._json(HTTPStatus.ACCEPTED, {"job": job})

    def do_OPTIONS(self):  # noqa: N802 — never approve cross-origin preflights
        self._send(HTTPStatus.FORBIDDEN, b"", "text/plain")

    def _static(self, path: str):
        rel = unquote(path).lstrip("/")
        parts = Path(rel).parts
        if not rel or any(p.startswith(".") for p in parts):
            return self._send(HTTPStatus.NOT_FOUND, b"not found", "text/plain")
        target = (REPORTS / rel).resolve()
        if REPORTS.resolve() not in target.parents or not target.is_file():
            return self._send(HTTPStatus.NOT_FOUND, b"not found", "text/plain")
        ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if target.suffix == ".html":
            body = self._inject(target.read_text()).encode()
            return self._send(HTTPStatus.OK, body, "text/html; charset=utf-8")
        return self._send(HTTPStatus.OK, target.read_bytes(), ctype)


def serve(port: int = 8777) -> None:
    httpd = DashboardServer(port)
    print(f"Dashboard: http://127.0.0.1:{port}/   (Ctrl+C to stop)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
