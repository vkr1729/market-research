"""Tests for `mr open`: reuse a running server, start one when none, restart a stale one, refuse a foreign port."""

import os
import socket
import threading
import time
from http.server import HTTPServer, SimpleHTTPRequestHandler

import pytest

from market_research import launcher


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture()
def state(tmp_path, monkeypatch):
    watched = tmp_path / "watched.py"
    watched.write_text("x = 1\n")
    os.utime(watched, (time.time() - 3600,) * 2)
    monkeypatch.setattr(launcher, "STATE", tmp_path)
    monkeypatch.setattr(launcher, "watched_files", lambda: [watched])
    ports: list[int] = []
    yield watched, ports
    for p in ports:
        pid = launcher._own_pid(p)
        if pid:
            launcher._stop_pid(pid, p)


def test_starts_reuses_and_restarts_when_stale(state):
    watched, ports = state
    port = free_port()
    ports.append(port)
    assert launcher.probe(port) is None
    assert launcher.open_dashboard(port, browser=False) == f"http://127.0.0.1:{port}/"
    first = launcher._own_pid(port)
    assert first and launcher.probe(port) == "mr-serve"
    assert launcher._pidfile(port).exists()

    launcher.open_dashboard(port, browser=False)  # nothing changed -> same server
    assert launcher._own_pid(port) == first

    # Bump watched file mtime explicitly past pidfile mtime without relying on sleep.
    pf_mtime = launcher._pidfile(port).stat().st_mtime
    os.utime(watched, (pf_mtime + 5, pf_mtime + 5))
    launcher.open_dashboard(port, browser=False)
    second = launcher._own_pid(port)
    assert second and second != first and launcher.probe(port) == "mr-serve"


def test_refuses_port_held_by_another_program(state):
    _, _ = state
    port = free_port()
    httpd = HTTPServer(("127.0.0.1", port), SimpleHTTPRequestHandler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        assert launcher.probe(port) == "other"
        with pytest.raises(SystemExit, match="another program"):
            launcher.open_dashboard(port, browser=False)
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_watched_files_excludes_pycache():
    files = launcher.watched_files()
    assert files and all("__pycache__" not in f.parts and f.suffix != ".pyc" for f in files)


def test_port_specific_pidfiles(tmp_path, monkeypatch):
    monkeypatch.setattr(launcher, "STATE", tmp_path)
    assert launcher._pidfile(8777) != launcher._pidfile(8778)
