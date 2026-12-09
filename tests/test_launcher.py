"""Tests for `mr open`: reuse a running server, start one when none, restart a stale one, refuse a foreign port."""

import os
import signal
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
    monkeypatch.setattr(launcher, "PIDFILE", tmp_path / "mr-serve.pid")
    monkeypatch.setattr(launcher, "LOG", tmp_path / "mr-serve.log")
    monkeypatch.setattr(launcher, "watched_files", lambda: [watched])
    yield watched
    pid = launcher._own_pid()
    if pid:
        os.kill(pid, signal.SIGTERM)


def test_starts_reuses_and_restarts_when_stale(state):
    port = free_port()
    assert launcher.probe(port) is None
    assert launcher.open_dashboard(port, browser=False) == f"http://127.0.0.1:{port}/"
    first = launcher._own_pid()
    assert first and launcher.probe(port) == "mr-serve"

    launcher.open_dashboard(port, browser=False)  # nothing changed -> same server
    assert launcher._own_pid() == first

    os.utime(state, None)  # code edited after the server started -> restart
    time.sleep(0.05)
    launcher.open_dashboard(port, browser=False)
    second = launcher._own_pid()
    assert second and second != first and launcher.probe(port) == "mr-serve"


def test_refuses_port_held_by_another_program(state):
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
