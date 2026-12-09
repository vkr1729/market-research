"""Tests for the refresh server (security + routes) and the job runner (orchestration with a fake agent)."""

import http.client
import json
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from market_research import jobs, server

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def reports(tmp_path, monkeypatch, sample_w48, sample_bench):
    rep = tmp_path / "reports"
    shutil.copytree(sample_w48, rep / "2026-W48")
    for f in ("narrative.md", "watch.json", "threads.json", "map.json"):
        shutil.copyfile(sample_bench / f, rep / "2026-W48" / f)
    monkeypatch.setattr(jobs, "REPORTS", rep)
    monkeypatch.setattr(jobs, "JOBS", rep / ".jobs")
    monkeypatch.setattr(server, "REPORTS", rep)
    (rep / ".jobs").mkdir()
    return rep


@pytest.fixture()
def srv(reports):
    s = server.DashboardServer(0)
    s.port = s.server_address[1]
    s.allowed_hosts = {f"127.0.0.1:{s.port}", f"localhost:{s.port}"}
    t = threading.Thread(target=s.serve_forever, daemon=True)
    t.start()
    yield s
    s.shutdown()
    s.server_close()


def req(s, method, path, headers=None, body=None):
    c = http.client.HTTPConnection("127.0.0.1", s.port, timeout=10)
    h = {"Host": f"127.0.0.1:{s.port}"} | (headers or {})
    c.request(method, path, body=body, headers=h)
    r = c.getresponse()
    return r.status, dict(r.getheaders()), r.read()


# ---------------- server ----------------
def test_root_redirects_to_latest_week(srv):
    status, headers, _ = req(srv, "GET", "/")
    assert status == 302 and headers["Location"] == "/2026-W48/dashboard.html"


def test_pages_get_token_injected(srv):
    status, _, body = req(srv, "GET", "/2026-W48/dashboard.html")
    assert status == 200
    assert f'"token": "{srv.token}"' in body.decode()


def test_foreign_host_rejected(srv):
    status, _, _ = req(srv, "GET", "/2026-W48/dashboard.html", {"Host": "evil.example:80"})
    assert status == 403


def test_api_requires_token(srv):
    assert req(srv, "GET", "/api/jobs/current")[0] == 403
    status, _, body = req(srv, "GET", "/api/jobs/current", {"X-MR-Token": srv.token})
    assert status == 200 and json.loads(body) == {"job": None}


def test_post_rejects_cross_origin_and_bad_agent(srv):
    h = {"X-MR-Token": srv.token, "Content-Type": "application/json"}
    assert req(srv, "POST", "/api/refresh", h | {"Origin": "https://evil.example"}, b'{"agent":"claude"}')[0] == 403
    assert req(srv, "POST", "/api/refresh", h, b'{"agent":"rm -rf"}')[0] == 400
    assert req(srv, "OPTIONS", "/api/refresh")[0] == 403


def test_static_blocks_dotfiles_and_traversal(srv, reports):
    (reports / ".jobs" / "secret.txt").write_text("x")
    assert req(srv, "GET", "/.jobs/secret.txt")[0] == 404
    assert req(srv, "GET", "/../pyproject.toml")[0] == 404
    assert req(srv, "GET", "/%2e%2e/pyproject.toml")[0] == 404


# ---------------- job runner ----------------
FAKE_AGENT = r"""
import json, pathlib, shutil, sys
mode, src, dst = sys.argv[1], pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3])
if mode == "fail":
    print("boom"); sys.exit(3)
for f in ("narrative.md", "watch.json", "threads.json", "map.json"):
    shutil.copyfile(src / f, dst / f)
print(json.dumps({"type": "tool_use"}))
print(json.dumps({"type": "result", "is_error": False}))
"""


@pytest.fixture()
def fake_runner(reports, monkeypatch, tmp_path, sample_bench):
    script = tmp_path / "fake_agent.py"
    script.write_text(FAKE_AGENT)
    calls = {"mr": [], "agents": []}

    def fake_mr(job_id, *args, check=True):
        calls["mr"].append(args[0])
        return subprocess.CompletedProcess(args, 0, stdout="0 error(s)", stderr="")

    def fake_cmd(agent, prompt, account, model=None):
        calls["agents"].append(account or agent)
        mode = "fail" if account == "agy4" and calls.get("fail_first") else "ok"
        if calls.get("fail_all"):
            mode = "fail"
        return [sys.executable, str(script), mode, str(sample_bench), str(reports / "2026-W48")], {}

    monkeypatch.setattr(jobs, "_mr", fake_mr)
    monkeypatch.setattr(jobs, "agent_command", fake_cmd)
    monkeypatch.setattr(jobs, "FORECAST_ENABLED", False)  # the forecast stage has its own tests
    return calls


def _new_job(agent):
    job_id = f"test-{agent}"
    jobs.job_dir(job_id).mkdir(parents=True)
    jobs.write_status(job_id, id=job_id, agent=agent, week="2026-W48", asof="2026-11-27", state="queued")
    return job_id


def test_job_success_claude(fake_runner):
    jid = _new_job("claude")
    jobs.run(jid)
    st = jobs.read_status(jid)
    assert st["state"] == "done" and st["url"] == "/2026-W48/dashboard.html"
    assert fake_runner["mr"] == ["fetch", "check", "render"]
    assert fake_runner["agents"] == ["claude"]       # no editor pass for Claude (saves Opus quota)
    assert st["tool_calls"] == 1


def test_job_agy_falls_back_to_second_account(fake_runner, monkeypatch):
    monkeypatch.setattr(jobs, "AGY_ACCOUNTS", ("agy4", "agy1"))
    fake_runner["fail_first"] = True
    jid = _new_job("agy")
    jobs.run(jid)
    st = jobs.read_status(jid)
    assert st["state"] == "done" and st["account"] == "agy1"
    assert fake_runner["agents"] == ["agy4", "agy1", "agy1"]   # draft (fallback to agy1), then editor pass on agy1
    assert "agy3" not in fake_runner["agents"]


def test_job_failure_restores_previous_story(fake_runner, reports):
    fake_runner["fail_all"] = True
    nar = reports / "2026-W48" / "narrative.md"
    original = nar.read_text()
    jid = _new_job("agy")
    jobs.run(jid)
    st = jobs.read_status(jid)
    assert st["state"] == "failed" and "did not produce the story" in st["error"]
    assert set(st["restored"]) == {"narrative.md", "watch.json", "threads.json", "map.json"}
    assert nar.read_text() == original


def test_busy_lock_and_stale_runner(reports):
    jid = _new_job("claude")
    jobs.write_status(jid, state="running", pid=999999, started_ts=0)
    assert jobs.current()["state"] == "failed"      # dead pid → marked failed, lock released
    assert not jobs.is_busy()


def test_agent_commands_are_scoped():
    cmd, _ = jobs.agent_command("claude", "PROMPT", None)
    assert "--dangerously-skip-permissions" not in cmd and "Bash(uv run mr:*)" in cmd
    assert "Read(./.env)" in cmd and cmd[cmd.index("--effort") + 1] == "max"
    cmd, env = jobs.agent_command("agy", "PROMPT", "agy1")
    assert env["HOME"].endswith(".agy_account_1") and "--dangerously-skip-permissions" not in cmd
    assert json.loads(cmd[cmd.index("--settings") + 1]) == {"permissions": {"allow": ["command(uv run mr)"]}}
    assert jobs.AGY_ACCOUNTS == ("agy1",)


def test_prompt_is_filled():
    p = jobs.build_prompt("2026-W49", "2026-12-04", "2026-W48", True)
    assert "{WEEK}" not in p and "{ASOF}" not in p and "2026-W49" in p and "reports/2026-W48/" in p


def test_stream_event_detection_both_formats():
    assert jobs._is_tool_event("agy", '{"event":"step_update","step_update":{"state":"DONE","step_type":"tool"}}')
    assert jobs._is_tool_event("agy", '{"event": "step_update", "step_update": {"state": "DONE", "step_type": "tool"}}')
    assert not jobs._is_tool_event("agy", '{"step_update":{"state":"ACTIVE","step_type":"tool"}}')
    assert jobs._is_tool_event("claude", '{"type":"assistant","message":{"content":[{"type":"tool_use","name":"WebSearch"}]}}')
    assert jobs._is_result('{"event":"result","result":{"status":"SUCCESS"}}')
    assert jobs._is_result('{"type":"result","is_error":false}')


def test_settings_enforce_effort_floor_and_account_policy(tmp_path):
    p = tmp_path / "refresh.toml"
    p.write_text('[claude]\nmodel = "opus"\neffort = "max"\n[agy]\naccounts = ["agy1", "agy3"]\n')
    s = jobs.load_settings(p)
    assert s["claude"]["effort"] == "max" and s["agy"]["accounts"] == ["agy1"]
    for bad in ('effort = "high"', 'effort = "low"'):
        p.write_text(f'[claude]\nmodel = "opus"\n{bad}\n')
        with pytest.raises(ValueError):
            jobs.load_settings(p)
    p.write_text('[claude]\nmodel = "sonnet"\neffort = "max"\n')
    with pytest.raises(ValueError):
        jobs.load_settings(p)
    with pytest.raises(ValueError):
        jobs.agent_command("agy", "PROMPT", "agy3")


def test_resolve_only_touches_grounding_redirects(capsys, monkeypatch):
    from market_research import cli
    import requests
    calls = []
    monkeypatch.setattr(requests, "get", lambda u, **k: calls.append(u) or type("R", (), {
        "status_code": 302, "headers": {"Location": "https://publisher.example/story"}})())
    cli.cmd_resolve(["https://vertexaisearch.cloud.google.com/grounding-api-redirect/ABC",
                     "https://evil.example/grounding-api-redirect/ABC", "http://vertexaisearch.cloud.google.com/x"])
    out = capsys.readouterr().out
    assert calls == ["https://vertexaisearch.cloud.google.com/grounding-api-redirect/ABC"]
    assert "-> https://publisher.example/story" in out and out.count("SKIPPED") == 2


def test_parked_agent_is_refused(monkeypatch, reports):
    monkeypatch.setitem(jobs.ENABLED, "claude", False)
    with pytest.raises(ValueError, match="parked"):
        jobs.start("claude")


def test_parked_flag_reaches_the_page(srv, monkeypatch):
    monkeypatch.setitem(jobs.ENABLED, "claude", False)
    _, _, body = req(srv, "GET", "/2026-W48/dashboard.html")
    assert '"enabled": {"claude": false, "agy": true}' in body.decode()
