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
import threading
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STATE = ROOT / ".cache"
_DEFAULT_PIDFILE = STATE / "mr-serve.pid"
_DEFAULT_LOG = STATE / "mr-serve.log"
PIDFILE = _DEFAULT_PIDFILE
LOG = _DEFAULT_LOG


def _pidfile(port: int) -> Path:
    if PIDFILE != _DEFAULT_PIDFILE:
        return PIDFILE
    return STATE / f"mr-serve-{port}.pid"


def _logfile(port: int) -> Path:
    if LOG != _DEFAULT_LOG:
        return LOG
    return STATE / f"mr-serve-{port}.log"


def watched_files() -> list[Path]:
    src = [
        p for p in (ROOT / "src").rglob("*")
        if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc"
    ]
    return src + [ROOT / "config" / "refresh.toml"]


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


def _proc_stat(pid: int) -> tuple[str, str] | None:
    """Return (state_char, starttime_ticks) from /proc/<pid>/stat, or None if unavailable."""
    try:
        raw = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
        rparen = raw.rfind(")")
        if rparen == -1:
            return None
        fields = raw[rparen + 2:].split()
        return fields[0], fields[19]
    except (OSError, IndexError, ValueError):
        return None


def _own_pid(port: int = 8777) -> int | None:
    """PID of the `mr serve` this launcher started on `port`, if it is still running."""
    pf = _pidfile(port)
    try:
        lines = pf.read_text(encoding="utf-8").splitlines()
        pid = int(lines[0])
        expected_start = lines[1] if len(lines) > 1 else None
        cmdline = Path(f"/proc/{pid}/cmdline").read_bytes()
    except (OSError, ValueError, IndexError):
        return None
    stat = _proc_stat(pid)
    if stat is None or stat[0] == "Z":
        return None
    if expected_start and stat[1] != expected_start:
        return None
    args = [arg.decode("utf-8", errors="replace") for arg in cmdline.split(b"\x00") if arg]
    if "serve" not in args or "market_research.cli" not in args:
        return None
    if "--port" in args:
        idx = args.index("--port")
        if idx + 1 >= len(args) or args[idx + 1] != str(port):
            return None
    return pid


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


def _stop_pid(pid: int, port: int) -> None:
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    if _wait(port, None, 5):
        return
    try:
        os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        return
    if not _wait(port, None, 5):
        raise SystemExit(f"Could not stop the old dashboard server (pid {pid}).")


def _start(port: int) -> int:
    STATE.mkdir(exist_ok=True)
    log_path = _logfile(port)
    pid_path = _pidfile(port)
    with log_path.open("wb") as log:
        proc = subprocess.Popen([sys.executable, "-u", "-m", "market_research.cli", "serve", "--port", str(port)],
                                cwd=ROOT, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                start_new_session=True)
    stat = _proc_stat(proc.pid)
    pid_payload = f"{proc.pid}\n{stat[1]}\n" if stat else f"{proc.pid}\n"
    pid_path.write_text(pid_payload, encoding="utf-8")
    if not _wait(port, "mr-serve", 30, proc):
        proc.kill()
        proc.wait()
        tail = log_path.read_text(errors="replace")[-600:]
        raise SystemExit(f"mr serve did not start on port {port}. Log ({log_path}):\n{tail}")
    # Reap detached child in this process if stopped while this process is still alive (no zombies / ResourceWarnings).
    threading.Thread(target=proc.wait, daemon=True).start()
    return proc.pid


def open_dashboard(port: int = 8777, browser: bool = True) -> str:
    url = f"http://127.0.0.1:{port}/"
    state = probe(port)
    pid = _own_pid(port)
    pf = _pidfile(port)
    if state == "mr-serve" and pid and _stale(pf.stat().st_mtime):
        _stop_pid(pid, port)
        state = None
    if state == "other":
        raise SystemExit(f"Port {port} is used by another program; start the dashboard with `mr open --port N`.")
    if state is None:
        _start(port)
    if browser:
        webbrowser.open(url)
    return url
