"""Refresh jobs: build a week's dashboard end-to-end with an agent (Claude Code or Antigravity).

A job runs detached from the server (`python -m market_research.jobs run <id>`) and records its progress in
reports/.jobs/<id>/status.json, so the dashboard can poll it and the job survives a server restart.

Weekly job: fetch data → agent researches and writes the story files → editor pass (agy) → `mr check` (agent
fixes errors, up to 2 rounds) → `mr render`. If the agent fails, story files that existed before are restored.
Pulse job (mid-week): `mr pulse-fetch` → agent writes reports/pulse/<date>/pulse.md → `mr pulse-check` (fix
rounds) → `mr pulse-render`. It never touches weekly files.

Lock: agents may write only their job's story files. Every other project file (code, config, prompts, content,
tests, other weeks' stories, other pulses) is snapshotted before the agent runs and checked after each agent
call; anything changed, deleted or added is reverted, with the agent's version kept in the job's guard/ folder.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from . import metrics

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"
JOBS = REPORTS / ".jobs"
PROMPT = ROOT / "prompts" / "weekly_refresh.md"
PULSE_PROMPT = ROOT / "prompts" / "pulse.md"
FORECAST_PROMPT = ROOT / "prompts" / "forecast.md"
STORY_FILES = ("narrative.md", "watch.json", "threads.json", "map.json")
GUARDED_DIRS = ("src", "prompts", "config", "content", "scripts", "tests", "benchmarks", "forecasts", ".agents")
GUARDED_TOP = ("pyproject.toml", "uv.lock", "CLAUDE.md", ".gitignore", ".env.example")
HOME = Path.home()

SETTINGS = ROOT / "config" / "refresh.toml"
ALLOWED_CLAUDE_EFFORT = ("xhigh", "max")
FORBIDDEN_AGY_ACCOUNTS = ("agy3",)  # retired account; refused even if listed


def load_settings(path: Path = SETTINGS) -> dict:
    import tomllib
    cfg = tomllib.loads(path.read_text()) if path.exists() else {}
    claude = {"enabled": True, "model": "opus", "effort": "max", "editor_pass": False} | cfg.get("claude", {})
    agy = {"model": "gemini-4-hydrogen-xhigh", "accounts": ["agy1"], "editor_pass": True} | cfg.get("agy", {})
    agy.setdefault("editor_model", agy["model"])
    if claude["effort"] not in ALLOWED_CLAUDE_EFFORT:
        raise ValueError(f"claude.effort must be one of {ALLOWED_CLAUDE_EFFORT}, got {claude['effort']!r}")
    if claude["model"] != "opus":
        raise ValueError("claude.model must be 'opus' for the weekly refresh")
    accounts = [a for a in agy["accounts"] if a not in FORBIDDEN_AGY_ACCOUNTS]
    if not accounts or any(not (a.startswith("agy") and a[3:].isdigit()) for a in accounts):
        raise ValueError(f"agy.accounts must list agyN accounts (e.g. agy1), got {agy['accounts']!r}")
    fc = {"enabled": True} | cfg.get("forecast", {})
    return {"claude": claude, "agy": agy | {"accounts": accounts}, "forecast": fc}


_S = load_settings()
AGY_ACCOUNTS = tuple(_S["agy"]["accounts"])
AGY_MODEL = _S["agy"]["model"]
CLAUDE_MODEL = _S["claude"]["model"]
CLAUDE_EFFORT = _S["claude"]["effort"]
EDITOR_PASS = {"claude": bool(_S["claude"]["editor_pass"]), "agy": bool(_S["agy"]["editor_pass"])}
ENABLED = {"claude": bool(_S["claude"]["enabled"]), "agy": bool(_S["agy"].get("enabled", True))}
AGY_EDITOR_MODEL = _S["agy"]["editor_model"]
FORECAST_ENABLED = bool(_S["forecast"]["enabled"])
EDITOR_PROMPT = ROOT / "prompts" / "editor_review.md"
AGENT_TIMEOUT_S = 150 * 60
PULSE_TIMEOUT_S = 45 * 60
MAX_FIX_ROUNDS = 2

# Shell access is limited to the project's own CLI; agents read files and the web with built-in tools.
CLAUDE_ALLOWED = ["Bash(uv run mr:*)", "Read", "Write", "Edit", "Glob", "Grep", "WebSearch", "WebFetch", "TodoWrite"]
CLAUDE_DENIED = ["Read(./.env)", "Read(./.env.*)"]
AGY_SETTINGS = {"permissions": {"allow": ["command(uv run mr)"]}}


# ---------------- status helpers ----------------
def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def job_dir(job_id: str) -> Path:
    return JOBS / job_id


def read_status(job_id: str) -> dict | None:
    try:
        return json.loads((job_dir(job_id) / "status.json").read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return None


def write_status(job_id: str, **updates) -> dict:
    st = read_status(job_id) or {}
    st.update(updates, updated=now())
    path = job_dir(job_id) / "status.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, indent=1))
    tmp.replace(path)
    return st


def pid_alive(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def list_jobs() -> list[dict]:
    if not JOBS.exists():
        return []
    out = [s for d in sorted(JOBS.iterdir()) if d.is_dir() and (s := read_status(d.name))]
    return out


def current() -> dict | None:
    """Most recent job, with a liveness check so a crashed runner doesn't look 'running' forever."""
    jobs = list_jobs()
    if not jobs:
        return None
    job = jobs[-1]
    if job.get("state") in ("queued", "running") and not pid_alive(job.get("pid")):
        if job.get("state") == "running" or time.time() - job.get("created_ts", 0) > 60:
            job = write_status(job["id"], state="failed", error="runner process exited unexpectedly")
    started = job.get("started_ts")
    end = job.get("finished_ts") or time.time()
    job["elapsed"] = (end - started) if started else 0
    return job


def is_busy() -> bool:
    job = current()
    return bool(job and job.get("state") in ("queued", "running"))


# ---------------- start ----------------
def target_asof() -> pd.Timestamp:
    return metrics.default_asof()


def create_weekly_job(asof: pd.Timestamp | None = None, agent: str = "agy", confirm_rebuild: bool = False) -> dict:
    """Create a queued weekly job directory + initial status.json without spawning a subprocess."""
    if agent not in ("claude", "agy"):
        raise ValueError("agent must be 'claude' or 'agy'")
    if not ENABLED.get(agent, False):
        raise ValueError(f"the {agent} refresh is parked (enable it in config/refresh.toml)")
    if is_busy():
        raise RuntimeError("a refresh is already running")
    asof = asof or target_asof()
    week = metrics.iso_week_label(asof)
    rebuild = (REPORTS / week / "narrative.md").exists()
    if rebuild and not confirm_rebuild:
        raise ValueError(f"{week} is already built; confirm to rebuild it")
    job_id = f"{datetime.now():%Y%m%d-%H%M%S}-{agent}-{week}"
    job_dir(job_id).mkdir(parents=True)
    return write_status(job_id, id=job_id, agent=agent, kind="weekly", week=week, asof=asof.strftime("%Y-%m-%d"),
                        state="queued", phase="queued", created=now(), created_ts=time.time(), rebuild=rebuild)


def start(agent: str, asof: pd.Timestamp | None = None, kind: str = "weekly", confirm_rebuild: bool = False) -> dict:
    if agent not in ("claude", "agy"):
        raise ValueError("agent must be 'claude' or 'agy'")
    if kind not in ("weekly", "pulse"):
        raise ValueError("kind must be 'weekly' or 'pulse'")
    if not ENABLED.get(agent, False):
        raise ValueError(f"the {agent} refresh is parked (enable it in config/refresh.toml)")
    if is_busy():
        raise RuntimeError("a refresh is already running")
    if kind == "pulse":
        from . import pulse
        asof = asof or pulse.pulse_asof()
        if why := pulse.unavailable(asof):
            raise ValueError(f"no mid-week pulse for {asof:%a %Y-%m-%d}: {why}")
        date = asof.strftime("%Y-%m-%d")
        job_id = f"{datetime.now():%Y%m%d-%H%M%S}-{agent}-pulse-{date}"
        job_dir(job_id).mkdir(parents=True)
        write_status(job_id, id=job_id, agent=agent, kind="pulse", week=f"pulse {date}", date=date, asof=date,
                     state="queued", phase="queued", created=now(), created_ts=time.time())
    else:
        job_id = create_weekly_job(asof=asof, agent=agent, confirm_rebuild=confirm_rebuild)["id"]
    with open(job_dir(job_id) / "runner.log", "ab") as log:
        proc = subprocess.Popen([sys.executable, "-m", "market_research.jobs", "run", job_id], cwd=ROOT,
                                stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                start_new_session=True)
    return write_status(job_id, pid=proc.pid)


# ---------------- lock: agents write only their own story files ----------------
def guarded_files() -> set[Path]:
    files: set[Path] = set()
    for d in GUARDED_DIRS:
        base = ROOT / d
        if base.exists():
            files |= {p for p in base.rglob("*") if p.is_file() and "__pycache__" not in p.parts
                      and not p.name.endswith(".pyc")}
    files |= {ROOT / f for f in GUARDED_TOP if (ROOT / f).exists()}
    if REPORTS.exists():
        for w in REPORTS.iterdir():
            if w.is_dir() and not w.name.startswith("."):
                files |= {w / f for f in (*STORY_FILES, "pulse.md") if (w / f).exists()}
                if w.name == "pulse":
                    files |= set(w.glob("*/pulse.md")) | set(w.glob("*/map.json"))
    return files


class Guard:
    """Snapshot of every project file an agent must not change, enforced after each agent call."""

    def __init__(self, job_id: str, allowed: set[Path]):
        self.job_id, self.allowed = job_id, {p.resolve() for p in allowed}
        self.snap = {p: p.read_bytes() for p in guarded_files() if p.resolve() not in self.allowed}
        self.reverted: list[str] = []

    def enforce(self) -> list[str]:
        keep = job_dir(self.job_id) / "guard"
        changed = []
        for p, data in self.snap.items():
            cur = p.read_bytes() if p.exists() else None
            if cur != data:
                if cur is not None:
                    (keep / p.relative_to(ROOT)).parent.mkdir(parents=True, exist_ok=True)
                    (keep / p.relative_to(ROOT)).write_bytes(cur)
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(data)
                changed.append(str(p.relative_to(ROOT)))
        for p in guarded_files() - set(self.snap):
            if p.resolve() in self.allowed:
                continue
            (keep / p.relative_to(ROOT)).parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(p), keep / p.relative_to(ROOT))
            changed.append(f"{p.relative_to(ROOT)} (new)")
        if changed:
            self.reverted += changed
            _log(self.job_id, "LOCK: reverted changes outside the allowed files: " + ", ".join(changed))
            write_status(self.job_id, guard_reverted=self.reverted)
        return changed


# ---------------- run ----------------
class JobFailed(Exception):
    pass


def _log(job_id: str, msg: str) -> None:
    with open(job_dir(job_id) / "runner.log", "a") as f:
        f.write(f"[{now()}] {msg}\n")


def _mr(job_id: str, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    cmd = ["uv", "run", "mr", *args]
    _log(job_id, "$ " + " ".join(cmd))
    res = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=900)
    _log(job_id, (res.stdout + res.stderr).strip()[-6000:])
    if check and res.returncode != 0:
        raise JobFailed(f"`mr {' '.join(args)}` failed (exit {res.returncode})")
    return res


def build_prompt(week: str, asof: str, prev_week: str, has_prev: bool) -> str:
    note = (f" Last week's report is in `reports/{prev_week}/`; continue its threads." if has_prev
            else " There is no previous week's report, so start the threads fresh.")
    return (PROMPT.read_text().replace("{WEEK}", week).replace("{ASOF}", asof)
            .replace("{PREV_WEEK}", prev_week).replace("{PREV_NOTE}", note))


def agent_command(agent: str, prompt: str, account: str | None, model: str | None = None) -> tuple[list[str], dict]:
    env = dict(os.environ)
    if agent == "claude":
        cmd = ["claude", "-p", prompt, "--model", CLAUDE_MODEL, "--effort", CLAUDE_EFFORT,
               "--permission-mode", "acceptEdits", "--output-format", "stream-json", "--verbose",
               "--allowedTools", *CLAUDE_ALLOWED, "--disallowedTools", *CLAUDE_DENIED]
        return cmd, env
    if account in FORBIDDEN_AGY_ACCOUNTS:
        raise ValueError(f"{account} is reserved for personal use")
    n = account[3:]
    env.update(HOME=str(HOME / f".agy_account_{n}"), DBUS_SESSION_BUS_ADDRESS="/nonexistent",
               UV_CACHE_DIR=str(HOME / ".cache" / "uv"), UV_PYTHON_INSTALL_DIR=str(HOME / ".local/share/uv/python"))
    agy = shutil.which("agy") or str(HOME / ".local/bin/agy")
    cmd = [agy, "-p", prompt, "--model", model or AGY_MODEL, "--mode", "accept-edits",
           "--settings", json.dumps(AGY_SETTINGS), "--output-format", "stream-json"]
    return cmd, env


def _is_tool_event(agent: str, line: str) -> bool:
    compact = line.replace(" ", "")
    if agent == "claude":
        return '"type":"tool_use"' in compact
    return '"step_type":"tool"' in compact and '"state":"DONE"' in compact


def _is_result(line: str) -> bool:
    compact = line.replace(" ", "")
    return compact.startswith('{"type":"result"') or compact.startswith('{"event":"result"')


def run_agent(job_id: str, agent: str, prompt: str, account: str | None, label: str,
              model: str | None = None, timeout_s: int = AGENT_TIMEOUT_S) -> tuple[bool, str]:
    """Run one agent invocation, streaming its output to agent.log. Returns (ok, reason)."""
    cmd, env = agent_command(agent, prompt, account, model) if model else agent_command(agent, prompt, account)
    log_path = job_dir(job_id) / "agent.log"
    _log(job_id, f"agent start: {agent} {account or ''} ({label})")
    t0, tools, last_write, result_line = time.time(), 0, 0.0, ""
    with open(log_path, "a") as log:
        log.write(f"\n===== {now()} {agent} {account or ''} {label} =====\n")
        proc = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, text=True, start_new_session=True)
        write_status(job_id, agent_pid=proc.pid)
        try:
            for line in proc.stdout:
                log.write(line)
                if _is_tool_event(agent, line):
                    tools += 1
                if _is_result(line):
                    result_line = line
                if time.time() - last_write > 10:
                    log.flush()
                    write_status(job_id, phase=f"{label} · {tools} tool calls", tool_calls=tools)
                    last_write = time.time()
                if time.time() - t0 > timeout_s:
                    os.killpg(proc.pid, signal.SIGTERM)
                    return False, f"timed out after {timeout_s // 60} min"
            proc.wait()
        finally:
            if proc.poll() is None:
                os.killpg(proc.pid, signal.SIGTERM)
    write_status(job_id, tool_calls=tools)
    if proc.returncode != 0:
        return False, f"exit code {proc.returncode}"
    try:
        res = json.loads(result_line) if result_line else {}
    except json.JSONDecodeError:
        res = {}
    if agent == "claude" and res.get("is_error"):
        return False, f"agent error: {str(res.get('result'))[:200]}"
    if agent == "agy" and res.get("result", {}).get("status") not in (None, "SUCCESS"):
        return False, f"agent status {res['result'].get('status')}"
    return True, "ok"


def run(job_id: str) -> None:
    st = write_status(job_id, state="running", phase="starting", started=now(), started_ts=time.time(), pid=os.getpid())
    if st.get("kind") == "pulse":
        return run_pulse(job_id, st)
    agent, week, asof = st["agent"], st["week"], st["asof"]
    wdir = REPORTS / week
    prev_week = metrics.iso_week_label(pd.Timestamp(asof) - pd.Timedelta(days=7))
    backup = job_dir(job_id) / "backup"
    try:
        write_status(job_id, phase="fetching data")
        _mr(job_id, "fetch", "--asof", asof)
        backup.mkdir(exist_ok=True)
        for f in STORY_FILES:
            if (wdir / f).exists():
                shutil.copy2(wdir / f, backup / f)
        prompt = build_prompt(week, asof, prev_week, (REPORTS / prev_week / "narrative.md").exists())
        guard = Guard(job_id, {wdir / f for f in (*STORY_FILES, ".agent_notes.md")})

        accounts = list(AGY_ACCOUNTS) if agent == "agy" else [None]
        used, reason = None, ""
        for acct in accounts:
            write_status(job_id, account=acct, phase="researching & writing")
            t0 = time.time()
            ok, reason = run_agent(job_id, agent, prompt, acct, "researching & writing")
            guard.enforce()
            wrote = (wdir / "narrative.md").exists() and (wdir / "narrative.md").stat().st_mtime > t0
            if ok and wrote:
                used = acct
                break
            _log(job_id, f"agent attempt failed ({acct or agent}): {reason}; narrative written: {wrote}")
        else:
            raise JobFailed(f"agent did not produce the story ({reason})")

        if EDITOR_PASS.get(agent):
            write_status(job_id, phase="editor review")
            edit = (EDITOR_PROMPT.read_text().replace("{WEEK}", week).replace("{ASOF}", asof))
            ok, why = run_agent(job_id, agent, edit, used, "editor review",
                                AGY_EDITOR_MODEL if agent == "agy" else None)
            guard.enforce()
            if not ok:
                _log(job_id, f"editor pass failed ({why}); continuing with the draft")

        for round_ in range(1, MAX_FIX_ROUNDS + 1):
            write_status(job_id, phase="validating")
            res = _mr(job_id, "check", "--asof", asof, check=False)
            if res.returncode == 0:
                break
            errors = [ln for ln in res.stdout.splitlines() if ln.startswith("ERROR")]
            fix = (f"The story files for {week} in reports/{week}/ fail validation. Fix every error below by editing "
                   f"only narrative.md, watch.json, threads.json and map.json, following prompts/weekly_refresh.md. Then run "
                   f"`uv run mr check --asof {asof}` until it reports 0 errors.\n\n" + "\n".join(errors))
            run_agent(job_id, agent, fix, used, f"fixing validation errors (round {round_})")
            guard.enforce()
        else:
            res = _mr(job_id, "check", "--asof", asof, check=False)
            if res.returncode != 0:
                raise JobFailed("story still fails validation after fixes:\n" + res.stdout[-1500:])

        write_status(job_id, phase="rendering")
        _mr(job_id, "render", "--asof", asof)
        if FORECAST_ENABLED:
            run_forecast_stage(job_id, agent, used, week, asof)
        write_status(job_id, state="done", phase="done", finished=now(), finished_ts=time.time(),
                     url=f"/{week}/dashboard.html")
    except Exception as exc:  # noqa: BLE001
        _log(job_id, f"FAILED: {exc}")
        restored = []
        for f in STORY_FILES:
            if (backup / f).exists():
                shutil.copy2(backup / f, wdir / f)
                restored.append(f)
        if restored:
            _mr(job_id, "render", "--asof", asof, check=False)
        write_status(job_id, state="failed", phase="failed", error=str(exc)[:2000], finished=now(),
                     finished_ts=time.time(), restored=restored)


def run_forecast_stage(job_id: str, agent: str, account: str | None, week: str, asof: str) -> None:
    """Experimental forecasts after the story is done. A failure here never fails the weekly job."""
    wdir = REPORTS / week
    draft = wdir / "forecast.json"
    try:
        write_status(job_id, phase="forecasting")
        _mr(job_id, "forecast-fetch", "--asof", asof)
        prompt = FORECAST_PROMPT.read_text().replace("{WEEK}", week).replace("{ASOF}", asof)
        guard = Guard(job_id, {draft})
        t0 = time.time()
        ok, why = run_agent(job_id, agent, prompt, account, "forecasting", timeout_s=PULSE_TIMEOUT_S)
        guard.enforce()
        if not (draft.exists() and draft.stat().st_mtime > t0):
            raise JobFailed(f"no forecast.json written ({why})")
        res = _mr(job_id, "forecast-check", "--asof", asof, check=False)
        if res.returncode != 0:
            errors = [ln for ln in res.stdout.splitlines() if ln.startswith("ERROR")]
            fix = (f"reports/{week}/forecast.json fails validation. Fix every error below, editing only that file and "
                   f"following prompts/forecast.md. Then run `uv run mr forecast-check --asof {asof}` until it reports "
                   "0 errors.\n\n" + "\n".join(errors))
            run_agent(job_id, agent, fix, account, "fixing forecasts", timeout_s=PULSE_TIMEOUT_S)
            guard.enforce()
            _mr(job_id, "forecast-check", "--asof", asof)
        _mr(job_id, "forecast-issue", "--asof", asof)
        write_status(job_id, forecast="issued")
    except Exception as exc:  # noqa: BLE001
        _log(job_id, f"forecast stage skipped: {exc}")
        write_status(job_id, forecast=f"skipped: {str(exc)[:300]}")
    finally:
        _mr(job_id, "forecast-score", "--asof", asof, check=False)
        _mr(job_id, "render", "--asof", asof, check=False)


def build_pulse_prompt(snap: dict) -> str:
    b = (snap.get("baseline") or {}).get("week") or "(none — say so and judge against the regime instead)"
    return (PULSE_PROMPT.read_text().replace("{DATE}", snap["date"]).replace("{DOW}", snap["dow"])
            .replace("{SESSIONS}", str(snap["sessions"])).replace("{SINCE}", snap["since"]).replace("{BASELINE}", b))


def run_pulse(job_id: str, st: dict) -> None:
    agent, date = st["agent"], st["date"]
    pdir = REPORTS / "pulse" / date
    story = pdir / "pulse.md"
    backup = job_dir(job_id) / "backup"
    try:
        write_status(job_id, phase="fetching data")
        _mr(job_id, "pulse-fetch", "--asof", date)
        backup.mkdir(exist_ok=True)
        for f in ("pulse.md", "map.json"):
            if (pdir / f).exists():
                shutil.copy2(pdir / f, backup / f)
        snap = json.loads((pdir / "snapshot.json").read_text())
        prompt = build_pulse_prompt(snap)
        guard = Guard(job_id, {story, pdir / "map.json"})
        accounts = list(AGY_ACCOUNTS) if agent == "agy" else [None]
        used, reason = None, ""
        for acct in accounts:
            write_status(job_id, account=acct, phase="researching & writing")
            t0 = time.time()
            ok, reason = run_agent(job_id, agent, prompt, acct, "researching & writing", timeout_s=PULSE_TIMEOUT_S)
            guard.enforce()
            if ok and story.exists() and story.stat().st_mtime > t0:
                used = acct
                break
            _log(job_id, f"agent attempt failed ({acct or agent}): {reason}")
        else:
            raise JobFailed(f"agent did not produce the pulse ({reason})")
        for round_ in range(1, MAX_FIX_ROUNDS + 1):
            write_status(job_id, phase="validating")
            res = _mr(job_id, "pulse-check", "--asof", date, check=False)
            if res.returncode == 0:
                break
            errors = [ln for ln in res.stdout.splitlines() if ln.startswith("ERROR")]
            fix = (f"The mid-week pulse in reports/pulse/{date}/pulse.md fails validation. Fix every error below by "
                   f"editing only pulse.md and map.json in that folder, following prompts/pulse.md and the numbers in `uv run mr pulse-facts "
                   f"--asof {date}`. Then run `uv run mr pulse-check --asof {date}` until it reports 0 errors.\n\n"
                   + "\n".join(errors))
            run_agent(job_id, agent, fix, used, f"fixing validation errors (round {round_})", timeout_s=PULSE_TIMEOUT_S)
            guard.enforce()
        else:
            res = _mr(job_id, "pulse-check", "--asof", date, check=False)
            if res.returncode != 0:
                raise JobFailed("pulse still fails validation after fixes:\n" + res.stdout[-1500:])
        write_status(job_id, phase="rendering")
        _mr(job_id, "pulse-render", "--asof", date)
        write_status(job_id, state="done", phase="done", finished=now(), finished_ts=time.time(),
                     url=f"/pulse/{date}/pulse.html")
    except Exception as exc:  # noqa: BLE001
        _log(job_id, f"FAILED: {exc}")
        restored = []
        for f in ("pulse.md", "map.json"):
            if (backup / f).exists():
                shutil.copy2(backup / f, pdir / f)
                restored.append(f)
            elif (pdir / f).exists():
                shutil.copy2(pdir / f, job_dir(job_id) / f"{f}.failed")
                (pdir / f).unlink()  # never leave a half-written pulse behind; the draft is kept in the job folder
        if restored:
            _mr(job_id, "pulse-render", "--asof", date, check=False)
        write_status(job_id, state="failed", phase="failed", error=str(exc)[:2000], finished=now(),
                     finished_ts=time.time(), restored=restored)


def main(argv: list[str] | None = None) -> None:
    argv = argv if argv is not None else sys.argv[1:]
    if len(argv) == 2 and argv[0] == "run":
        run(argv[1])
    else:
        raise SystemExit("usage: python -m market_research.jobs run <job_id>")


if __name__ == "__main__":
    main()
