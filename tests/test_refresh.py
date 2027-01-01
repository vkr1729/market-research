"""Tests for the refresh server (security + routes) and the job runner (orchestration with a fake agent)."""

import http.client
import json
import os
import shutil
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from market_research import cli, jobs, server

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def reports(tmp_path, monkeypatch, sample_w48, sample_bench):
    rep = tmp_path / "reports"
    shutil.copytree(sample_w48, rep / "2026-W48")
    for f in ("narrative.md", "watch.json", "threads.json", "map.json"):
        shutil.copyfile(sample_bench / f, rep / "2026-W48" / f)
    cfg = tmp_path / "refresh.toml"
    cfg.write_text('[claude]\nenabled = true\nmodel = "opus"\neffort = "max"\neditor_pass = false\n'
                   '[agy]\naccounts = ["agy1"]\neditor_pass = true\n',
                   encoding="utf-8")
    monkeypatch.setattr(jobs, "SETTINGS", cfg)
    monkeypatch.setattr(jobs, "REPORTS", rep)
    monkeypatch.setattr(jobs, "JOBS", rep / ".jobs")
    monkeypatch.setattr(server, "REPORTS", rep)
    (rep / ".jobs").mkdir()
    return rep


@pytest.fixture()
def srv(reports):
    s = server.DashboardServer(0)
    t = threading.Thread(target=s.serve_forever, daemon=True)
    t.start()
    yield s
    s.shutdown()
    s.server_close()


def req(s, method, path, headers=None, body=None):
    c = http.client.HTTPConnection("127.0.0.1", s.port, timeout=10)
    try:
        h = {"Host": f"127.0.0.1:{s.port}"} | (headers or {})
        c.request(method, path, body=body, headers=h)
        r = c.getresponse()
        return r.status, dict(r.getheaders()), r.read()
    finally:
        c.close()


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
    assert req(srv, "GET", "/%00")[0] == 404


def test_server_security_headers_and_edge_routes(srv, reports):
    status, headers, _ = req(srv, "GET", "/")
    assert status == 302
    assert headers.get("X-Frame-Options") == "DENY"
    assert headers.get("Content-Security-Policy") == "frame-ancestors 'none'"

    assert req(srv, "HEAD", "/2026-W48/dashboard.html")[0] == 200
    assert req(srv, "GET", "/pulse")[0] == 302

    h = {"X-MR-Token": srv.token, "Content-Type": "application/json"}
    assert req(srv, "GET", "/api/jobs", h)[0] == 200
    assert req(srv, "GET", "/api/jobs/missing/log", h)[0] == 404
    assert req(srv, "GET", "/api/jobs/current", {"X-MR-Token": "bad-\xff"})[0] == 403
    assert req(srv, "POST", "/api/refresh", h | {"Origin": "https://127.0.0.1:" + str(srv.port)}, b'{"agent":"claude"}')[0] == 403
    assert req(srv, "POST", "/api/refresh", h, b"[]")[0] == 400
    assert req(srv, "POST", "/api/refresh", h, b"{bad")[0] == 400

    c = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=10)
    c.putrequest("POST", "/api/refresh")
    c.putheader("Host", f"127.0.0.1:{srv.port}")
    c.putheader("X-MR-Token", srv.token)
    c.putheader("Content-Length", "-1")
    c.endheaders()
    assert c.getresponse().status == 400
    c.close()

    jid = "no-log-job"
    jobs.job_dir(jid).mkdir(parents=True)
    jobs.write_status(jid, id=jid, state="done")
    assert req(srv, "GET", f"/api/jobs/{jid}/log", h)[0] == 404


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
print(json.dumps({"event": "result", "result": {"status": "SUCCESS"}}))
"""


@pytest.fixture()
def fake_runner(reports, monkeypatch, tmp_path, sample_bench):
    script = tmp_path / "fake_agent.py"
    script.write_text(FAKE_AGENT)
    calls = {"mr": [], "agents": []}

    def fake_mr(job_id, *args, check=True):
        calls["mr"].append(args[0])
        return subprocess.CompletedProcess(args, 0, stdout="0 error(s)", stderr="")

    def fake_cmd(agent, prompt, account, model=None, **_kw):
        calls["agents"].append(account or agent)
        mode = "fail" if account == "agy4" and calls.get("fail_first") else "ok"
        if calls.get("fail_all"):
            mode = "fail"
        return [sys.executable, str(script), mode, str(sample_bench), str(reports / "2026-W48")], {}

    monkeypatch.setattr(jobs, "_mr", fake_mr)
    monkeypatch.setattr(jobs, "agent_command", fake_cmd)
    calls["settings"] = reports.parent / "refresh.toml"
    calls["settings"].write_text(
        '[claude]\nenabled = true\nmodel = "opus"\neffort = "max"\neditor_pass = false\n'
        '[agy]\naccounts = ["agy1"]\neditor_pass = true\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(jobs, "SETTINGS", calls["settings"])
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


def test_job_agy_falls_back_to_second_account(fake_runner):
    fake_runner["settings"].write_text(
        '[claude]\nenabled = true\nmodel = "opus"\neffort = "max"\neditor_pass = false\n'
        '[agy]\naccounts = ["agy4", "agy1"]\neditor_pass = true\n',
        encoding="utf-8",
    )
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
    assert set(st["restored"]) == {"narrative.md", "watch.json", "threads.json", "map.json", "snapshot.json", "weekly_closes.csv"}
    assert nar.read_text() == original


def test_busy_lock_and_stale_runner(reports):
    jid = _new_job("claude")
    jobs.write_status(jid, state="running", pid=999999, started_ts=0)
    assert jobs.current()["state"] == "failed"      # dead pid → marked failed, lock released
    assert not jobs.is_busy()


def test_agent_commands_are_scoped(tmp_path, monkeypatch):
    cfg = tmp_path / "refresh.toml"
    cfg.write_text('[claude]\nmodel = "opus"\neffort = "max"\n[agy]\naccounts = ["agy1"]\n', encoding="utf-8")
    monkeypatch.setattr(jobs, "SETTINGS", cfg)
    cmd, env = jobs.agent_command("claude", "PROMPT", None)
    assert env["MR_AGENT_RUN"] == "1"
    assert "--dangerously-skip-permissions" not in cmd
    assert cmd[cmd.index("--permission-mode") + 1] == "default"
    assert "Edit(./reports/**)" in cmd
    for bare in ("Read", "Write", "Edit"):
        assert bare not in cmd
    assert "Bash(uv run mr facts:*)" in cmd and "Bash(uv run mr:*)" not in cmd
    assert "Read(./.env)" in cmd and "Read(~/.config/**)" in cmd and "Edit(~/.config/**)" in cmd
    assert "Bash(uv run mr publish:*)" in cmd
    assert cmd[cmd.index("--effort") + 1] == "max"
    fake_root = tmp_path / "repo"
    fake_root.mkdir()
    (fake_root / ".env").write_text("DUMMY=1\n", encoding="utf-8")
    (fake_root / ".env.example").write_text("DUMMY=\n", encoding="utf-8")
    monkeypatch.setattr(jobs, "ROOT", fake_root)
    writable = fake_root / "reports" / "2026-W53" / "narrative.md"
    cmd, env = jobs.agent_command("agy", "PROMPT", "agy1", writable=[writable])
    assert env["MR_AGENT_RUN"] == "1" and env["HOME"].endswith(".agy_account_1")
    assert "--dangerously-skip-permissions" not in cmd
    agy_cfg = json.loads(cmd[cmd.index("--settings") + 1])
    assert agy_cfg["allowNonWorkspaceAccess"] is False
    allow, deny = agy_cfg["permissions"]["allow"], agy_cfg["permissions"]["deny"]
    assert "command(uv run mr facts)" in allow
    assert "command(uv run mr)" not in allow
    assert f"write_file({writable})" in allow
    assert "read_url(*)" in allow
    assert f"read_file({jobs.HOME / '.config'})" in deny
    assert f"write_file({jobs.HOME / '.config'})" in deny
    assert f"write_file({fake_root / 'src'})" in deny
    assert f"read_file({fake_root / '.env'})" in deny
    assert f"read_file({fake_root / '.env.example'})" not in deny
    assert all("**" not in r for r in (*allow, *deny))
    for sub in ("weekly", "autopilot", "doctor", "youtube-login"):
        assert sub in jobs.BLOCKED_MR_SUBCOMMANDS
        assert sub in cli.AGENT_BLOCKED_COMMANDS
        assert f"command(uv run mr {sub})" in deny
        assert f"Bash(uv run mr {sub}:*)" in jobs.CLAUDE_DENIED
    assert jobs.load_settings(cfg)["agy"]["accounts"] == ["agy1"]
    with pytest.raises(ValueError, match="agy account"):
        jobs.agent_command("agy", "PROMPT", None)


def test_agent_run_blocks_privileged_cli_commands(monkeypatch):
    monkeypatch.setenv("MR_AGENT_RUN", "1")
    for blocked in ("publish", "email", "auto-weekly", "fetch", "weekly", "serve", "open"):
        with pytest.raises(SystemExit, match="MR_AGENT_RUN=1"):
            cli.main([blocked])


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
    import requests
    calls = []
    closed = []

    class _FakeResp:
        status_code = 302
        headers = {"Location": "https://publisher.example/story"}

        def close(self):
            closed.append(True)

    from market_research import links
    monkeypatch.setattr(links, "_resolve", lambda host: ["93.184.216.34"] if host == "publisher.example" else [])
    monkeypatch.setattr(requests, "get", lambda u, **k: calls.append((u, k.get("stream"))) or _FakeResp())
    cli.cmd_resolve([
        "https://vertexaisearch.cloud.google.com/grounding-api-redirect/ABC",
        "https://vertexaisearch.cloud.google.com/grounding-api-redirect/../other",
        "https://user@vertexaisearch.cloud.google.com/grounding-api-redirect/ABC",
        "https://evil.example/grounding-api-redirect/ABC",
        "http://vertexaisearch.cloud.google.com/x",
        "https://vertexaisearch.cloud.google.com/grounding-api-redirect/ABC\nInjected",
    ])
    out = capsys.readouterr().out
    assert calls == [("https://vertexaisearch.cloud.google.com/grounding-api-redirect/ABC", True)]
    assert closed == [True]
    assert "-> https://publisher.example/story" in out and out.count("SKIPPED") == 5

    monkeypatch.setattr(requests, "get", lambda u, **k: type("R", (), {
        "status_code": 302, "headers": {"Location": "http://127.0.0.1:8777/secret"}})())
    cli.cmd_resolve(["https://vertexaisearch.cloud.google.com/grounding-api-redirect/PRIV"])
    assert "-> UNRESOLVED" in capsys.readouterr().out


def test_guard_blocks_symlinks_restores_mode_bits_and_covers_data_files(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    (root / "scripts").mkdir(parents=True)
    (root / ".claude").mkdir()
    (root / "reports" / "2026-W48").mkdir(parents=True)
    (root / "reports" / ".jobs").mkdir(parents=True)
    (root / ".env").write_text("TOP_SECRET=1\n", encoding="utf-8")
    sh = root / "scripts" / "run.sh"
    sh.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
    sh.chmod(0o755)
    snap = root / "reports" / "2026-W48" / "snapshot.json"
    snap.write_text('{"ok": true}', encoding="utf-8")
    readme = root / "README.md"
    readme.write_text("# readme\n", encoding="utf-8")
    launch = root / ".claude" / "launch.json"
    launch.write_text("{}", encoding="utf-8")

    monkeypatch.setattr(jobs, "ROOT", root)
    monkeypatch.setattr(jobs, "REPORTS", root / "reports")
    monkeypatch.setattr(jobs, "JOBS", root / "reports" / ".jobs")
    jid = "g1"
    jobs.job_dir(jid).mkdir(parents=True)
    guard = jobs.Guard(jid, {root / "reports" / "2026-W48" / "narrative.md"})

    # Agent replaces executable script with a symlink to .env and tampers with snapshot.json & README.md
    sh.unlink()
    os.symlink(root / ".env", sh)
    snap.write_text("pwned", encoding="utf-8")
    readme.write_text("pwned", encoding="utf-8")
    launch.write_text("pwned", encoding="utf-8")
    os.symlink(root / ".env", root / "reports" / "2026-W48" / "narrative.md")

    reverted = guard.enforce()
    assert not sh.is_symlink() and sh.read_text() == "#!/bin/sh\necho ok\n"
    assert stat.S_IMODE(sh.stat().st_mode) == 0o755
    assert snap.read_text() == '{"ok": true}' and readme.read_text() == "# readme\n" and launch.read_text() == "{}"
    assert not (root / "reports" / "2026-W48" / "narrative.md").is_symlink()
    assert "TOP_SECRET" not in (jobs.job_dir(jid) / "guard" / "scripts" / "run.sh").read_text()
    assert len(reverted) == 5


def test_run_agent_timeout_kills_hanging_process_and_parses_non_dict_result(tmp_path, monkeypatch, reports):
    sleeper = tmp_path / "hang.py"
    sleeper.write_text("import time; time.sleep(30)\n", encoding="utf-8")
    monkeypatch.setattr(jobs, "agent_command", lambda a, p, acct, m=None, **_kw: ([sys.executable, str(sleeper)], {}))
    jid = _new_job("agy")
    t0 = time.monotonic()
    ok, reason = jobs.run_agent(jid, "agy", "PROMPT", "agy1", "hang", timeout_s=1)
    assert not ok and "timed out" in reason and time.monotonic() - t0 < 10

    bad_res = tmp_path / "bad_res.py"
    bad_res.write_text('import json; print(json.dumps({"event": "result", "result": "string-not-dict"}))\n', encoding="utf-8")
    monkeypatch.setattr(jobs, "agent_command", lambda a, p, acct, m=None, **_kw: ([sys.executable, str(bad_res)], {}))
    ok, reason = jobs.run_agent(jid, "agy", "PROMPT", "agy1", "ok")
    assert not ok and reason


def test_initial_weekly_failure_cleans_partial_drafts_and_fallback_restores_backup(fake_runner, reports, monkeypatch):
    w48 = reports / "2026-W48"
    for f in ("narrative.md", "watch.json", "threads.json", "map.json"):
        (w48 / f).unlink()
    fake_runner["fail_all"] = True
    jid = _new_job("agy")
    # Simulate an agent writing narrative.md before exiting non-zero
    partial = reports.parent / "partial.py"
    partial.write_text(
        f'import pathlib, sys\n(pathlib.Path({str(w48)!r}) / "narrative.md").write_text("half")\nsys.exit(2)\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(jobs, "agent_command", lambda a, p, acct, m=None, **_kw: ([sys.executable, str(partial)], {}))
    jobs.run(jid)
    st = jobs.read_status(jid)
    assert st["state"] == "failed"
    assert not (w48 / "narrative.md").exists()
    assert (jobs.job_dir(jid) / "narrative.md.failed-agy1").exists()


def test_pid_alive_rejects_non_runner_pid():
    assert not jobs.pid_alive(os.getpid())  # current pytest process is not market_research.jobs


def _spawn_ready_sleep(arg: str) -> subprocess.Popen:
    proc = subprocess.Popen(
        [sys.executable, "-c", "import sys, time; print('ready', flush=True); time.sleep(30)", arg],
        stdout=subprocess.PIPE,
        text=True,
    )
    assert proc.stdout is not None and proc.stdout.readline().strip() == "ready"
    return proc


@pytest.mark.parametrize("arg", ["auto-weekly", "autopilot"])
def test_pid_alive_accepts_scheduled_commands(arg):
    proc = _spawn_ready_sleep(arg)
    try:
        assert jobs.pid_alive(proc.pid)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)


def test_pid_alive_rejects_partial_command_match():
    proc = _spawn_ready_sleep("auto-weekly-other")
    try:
        assert not jobs.pid_alive(proc.pid)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)


def test_fallback_restores_backup_between_accounts(reports, monkeypatch, tmp_path, sample_bench):
    (reports.parent / "refresh.toml").write_text(
        '[claude]\nenabled = true\n[agy]\naccounts = ["agy4", "agy1"]\neditor_pass = false\n',
        encoding="utf-8",
    )
    w48 = reports / "2026-W48"
    orig_watch = (w48 / "watch.json").read_text()

    dirty = tmp_path / "dirty_agent.py"
    dirty.write_text(
        f"""import json, pathlib, shutil, sys
acct, bench, dst = sys.argv[1], pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3])
if acct == "agy4":
    (dst / "watch.json").write_text('{{"dirty": true}}')
    sys.exit(2)
assert (dst / "watch.json").read_text() == {orig_watch!r}
for f in ("narrative.md", "watch.json", "threads.json", "map.json"):
    shutil.copyfile(bench / f, dst / f)
print(json.dumps({{"event": "result", "result": {{"status": "SUCCESS"}}}}))
""",
        encoding="utf-8",
    )
    monkeypatch.setattr(jobs, "_mr", lambda jid, *a, check=True: subprocess.CompletedProcess(a, 0, stdout="0 error(s)", stderr=""))
    monkeypatch.setattr(jobs, "agent_command", lambda a, p, acct, m=None, **_kw: (
        [sys.executable, str(dirty), acct, str(sample_bench), str(w48)], {}))
    jid = _new_job("agy")
    jobs.run(jid)
    assert jobs.read_status(jid)["state"] == "done"
    assert (w48 / "watch.json").read_text() != '{"dirty": true}'


def test_jobs_mr_and_main_entrypoint(reports, monkeypatch):
    calls = []
    monkeypatch.setattr(
        jobs.subprocess,
        "run",
        lambda cmd, **kw: calls.append(cmd) or subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr=""),
    )
    jid = _new_job("agy")
    res = jobs._mr(jid, "facts", "--asof", "2026-11-27")
    assert res.returncode == 0 and calls == [["uv", "run", "mr", "facts", "--asof", "2026-11-27"]]

    monkeypatch.setattr(
        jobs.subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 2, stdout="", stderr="boom"),
    )
    with pytest.raises(jobs.JobFailed, match="exit 2"):
        jobs._mr(jid, "check")

    ran = []
    monkeypatch.setattr(jobs, "run", lambda j: ran.append(j))
    jobs.main(["run", "job-123"])
    assert ran == ["job-123"]
    with pytest.raises(SystemExit, match="usage"):
        jobs.main(["bad"])


def test_serve_stops_on_keyboard_interrupt(reports, monkeypatch):
    closed = []

    class _FakeServer:
        def __init__(self, port):
            self.port = port

        def serve_forever(self):
            raise KeyboardInterrupt

        def server_close(self):
            closed.append(self.port)

    monkeypatch.setattr(server, "DashboardServer", _FakeServer)
    server.serve(8788)
    assert closed == [8788]


def test_parked_agent_is_refused(reports):
    (reports.parent / "refresh.toml").write_text('[claude]\nenabled = false\n[agy]\naccounts = ["agy1"]\n', encoding="utf-8")
    with pytest.raises(ValueError, match="parked"):
        jobs.start("claude")


def test_parked_flag_reaches_the_page(srv, reports):
    (reports.parent / "refresh.toml").write_text('[claude]\nenabled = false\n[agy]\naccounts = ["agy1"]\n', encoding="utf-8")
    _, _, body = req(srv, "GET", "/2026-W48/dashboard.html")
    assert '"enabled": {"claude": false, "agy": true}' in body.decode()
