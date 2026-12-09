"""`mr open`: one-click open of the dashboard.

Reuses a running `mr serve` on the port, otherwise starts one in the background, then opens the browser.
A server this launcher started is restarted when the code or config/refresh.toml changed since it started
(a long-lived server keeps the settings and code it loaded at startup). Refresh jobs run in their own
process group, so a restart never interrupts a running refresh.
"""

from __future__ import annotations

import http.client
import os
import signal
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STATE = ROOT / ".cache"
PIDFILE = STATE / "mr-serve.pid"
LOG = STATE / "mr-serve.log"


def watched_files() -> list[Path]:
    return [p for p in (ROOT / "src").rglob("*") if p.is_file()] + [ROOT / "config" / "refresh.toml"]


def probe(port: int, timeout: float = 1.0) -> str | None:
    """'mr-serve' if our server answers on the port, 'other' if something else does, None if nothing listens."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        conn.request("GET", "/")
        resp = conn.getresponse()
        return "mr-serve" if resp.getheader("Server", "").startswith("mr-serve") else "other"
    except ConnectionRefusedError:
        return None
    except OSError:
        return "other"
    finally:
        conn.close()


def _own_pid() -> int | None:
    """PID of the `mr serve` this launcher started, if it is still running."""
    try:
        pid = int(PIDFILE.read_text())
        cmdline = Path(f"/proc/{pid}/cmdline").read_bytes()
    except (OSError, ValueError):
        return None
    return pid if b"serve" in cmdline and b"market_research" in cmdline else None


def _stale(since: float) -> bool:
    return any(f.exists() and f.stat().st_mtime > since for f in watched_files())


def _wait(port: int, want: str | None, seconds: float, proc: subprocess.Popen | None = None) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if probe(port, timeout=0.5) == want:
            return True
        if proc is not None and proc.poll() is not None:
            return False
        time.sleep(0.2)
    return False


def _start(port: int) -> int:
    STATE.mkdir(exist_ok=True)
    with LOG.open("wb") as log:
        proc = subprocess.Popen([sys.executable, "-u", "-m", "market_research.cli", "serve", "--port", str(port)],
                                cwd=ROOT, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                start_new_session=True)
    PIDFILE.write_text(str(proc.pid))
    if not _wait(port, "mr-serve", 30, proc):
        proc.kill()
        tail = LOG.read_text(errors="replace")[-600:]
        raise SystemExit(f"mr serve did not start on port {port}. Log ({LOG}):\n{tail}")
    return proc.pid


def open_dashboard(port: int = 8777, browser: bool = True) -> str:
    url = f"http://127.0.0.1:{port}/"
    state = probe(port)
    pid = _own_pid()
    if state == "mr-serve" and pid and _stale(PIDFILE.stat().st_mtime):
        os.kill(pid, signal.SIGTERM)
        if not _wait(port, None, 10):
            raise SystemExit(f"Could not stop the old dashboard server (pid {pid}).")
        state = None
    if state == "other":
        raise SystemExit(f"Port {port} is used by another program; start the dashboard with `mr open --port N`.")
    if state is None:
        _start(port)
    if browser:
        webbrowser.open(url)
    return url
