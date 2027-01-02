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

import fcntl
import fnmatch
import json
import os
import re
import selectors
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Iterable
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from . import metrics

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"
JOBS = REPORTS / ".jobs"
PROMPT = ROOT / "prompts" / "weekly_refresh.md"
PULSE_PROMPT = ROOT / "prompts" / "pulse.md"
STORY_FILES = ("narrative.md", "watch.json", "threads.json", "map.json", "overview.json", "desks/*.json")
DATA_FILES = ("snapshot.json", "weekly_closes.csv")
GUARDED_DIRS = ("src", "prompts", "config", "content", "scripts", "tests", "benchmarks", "forecasts", ".agents", ".claude",
                "docs", "video", ".github", "deploy", ".git/hooks", ".cache/verify", ".cache/liquidity")
GUARD_SKIP_DIRS = {"__pycache__", "node_modules", "out", "public"}
GUARDED_TOP = ("pyproject.toml", "uv.lock", "README.md", ".gitignore", ".env.example", ".python-version")
GUARDED_STATE = (".cache/publish.json", ".cache/video_assets/usage_ledger.jsonl",
                 ".cache/video_assets/youtube_playlists.json", ".git/config")
ROOT_SKIP_ENTRIES = {".git", ".venv", ".cache", ".pytest_cache", ".ruff_cache", "reports", *GUARDED_DIRS}
HOME = Path.home()

SETTINGS = ROOT / "config" / "refresh.toml"
ALLOWED_CLAUDE_EFFORT = ("xhigh", "max")
FORBIDDEN_AGY_ACCOUNTS = ("agy3",)  # retired account; refused even if listed
AGY_ACCOUNT_RE = re.compile(r"^agy[1-9]\d*$")


def load_settings(path: Path | None = None) -> dict:
    import tomllib
    p = SETTINGS if path is None else path
    cfg = tomllib.loads(p.read_text()) if p.exists() else {}
    claude = {"enabled": True, "model": "opus", "effort": "max", "editor_pass": False} | cfg.get("claude", {})
    agy = {"model": "gemini-helium-high", "accounts": ["agy1"], "editor_pass": True} | cfg.get("agy", {})
    agy.setdefault("editor_model", agy["model"])
    if claude["effort"] not in ALLOWED_CLAUDE_EFFORT:
        raise ValueError(f"claude.effort must be one of {ALLOWED_CLAUDE_EFFORT}, got {claude['effort']!r}")
    if claude["model"] != "opus":
        raise ValueError("claude.model must be 'opus' for the weekly refresh")
    accounts = [a for a in agy["accounts"] if a not in FORBIDDEN_AGY_ACCOUNTS]
    if not accounts or any(not isinstance(a, str) or not AGY_ACCOUNT_RE.match(a) for a in accounts):
        raise ValueError(f"agy.accounts must list agyN accounts (e.g. agy1), got {agy['accounts']!r}")
    return {"claude": claude, "agy": agy | {"accounts": accounts}}


def enabled_agents(cfg: dict | None = None) -> dict[str, bool]:
    cfg = cfg or load_settings()
    return {"claude": bool(cfg["claude"]["enabled"]), "agy": bool(cfg["agy"].get("enabled", True))}


EDITOR_PROMPT = ROOT / "prompts" / "editor_review.md"
AGENT_TIMEOUT_S = 150 * 60
PULSE_TIMEOUT_S = 45 * 60
MAX_FIX_ROUNDS = 2

# Shell access is limited to read, check, render, and resolve commands; agents read files and web with built-in tools.
_SAFE_MR_SUBCOMMANDS = (
    "facts", "lookup", "check", "desk-check", "video-check", "render",
    "pulse-facts", "pulse-check", "pulse-render",
    "resolve",
)
BLOCKED_MR_SUBCOMMANDS: tuple[str, ...] = (
    "publish", "email", "auto-weekly", "autopilot", "weekly", "doctor", "youtube-login",
    "fetch", "pulse-fetch",
    "serve", "open",
    "video-assets", "video-build", "video-publish", "video-flip", "video-weekly-playlist",
)
_BLOCKED_MR_SUBCOMMANDS = BLOCKED_MR_SUBCOMMANDS
CLAUDE_ALLOWED = [*(f"Bash(uv run mr {sub}:*)" for sub in _SAFE_MR_SUBCOMMANDS),
                  "Edit(./reports/**)", "WebSearch", "WebFetch", "TodoWrite"]
CLAUDE_DENIED = [
    "Read(./.env)", "Read(./.env.*)", "Read(.env)", "Read(.env.*)",
    "Read(**/.env)", "Read(**/.env.*)", "Read(./.env (Copy).example)",
    "Read(~/.config/**)", "Read(~/.ssh/**)", "Read(~/.aws/**)", "Read(~/.gnupg/**)",
    "Read(~/.claude/.credentials.json)", "Read(~/.agy_account_*/**)", "Read(//proc/**)",
    "Edit(./.env)", "Edit(./.env.*)", "Write(./.env)", "Write(./.env.*)",
    "Edit(~/.*)", "Edit(~/.config/**)",
    *(f"Bash(uv run mr {sub}:*)" for sub in _BLOCKED_MR_SUBCOMMANDS),
]


def agy_settings(writable: Iterable[Path]) -> dict:
    """Absolute paths only: documented rules are paths, folders or '*', never '**' patterns."""
    secrets = [HOME / d for d in (".config", ".ssh", ".aws", ".gnupg", ".claude", ".local/state/market_research")]
    secrets += [p for p in HOME.glob(".agy_account_*")]
    secrets += [p for p in ROOT.glob(".env*") if p.name != ".env.example"]
    locked = [ROOT / d for d in (".git", ".venv", ".cache", "src", "prompts", "config", "content", "benchmarks",
                                 "forecasts", "tests", "scripts", "video", "docs", ".agents", ".claude", ".github", "deploy")]
    return {"allowNonWorkspaceAccess": False, "permissions": {
        "allow": [f"command(uv run mr {s})" for s in _SAFE_MR_SUBCOMMANDS]
                 + [f"write_file({p})" for p in writable] + ["read_url(*)"],
        "deny": [f"read_file({p})" for p in secrets] + [f"write_file({p})" for p in (*secrets, *locked)]
                + [f"command(uv run mr {s})" for s in BLOCKED_MR_SUBCOMMANDS]}}


# ---------------- status helpers ----------------
def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def job_dir(job_id: str) -> Path:
    return JOBS / job_id


def read_status(job_id: str) -> dict | None:
    try:
        return json.loads((job_dir(job_id) / "status.json").read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return None


def write_status(job_id: str, **updates) -> dict:
    jdir = job_dir(job_id)
    jdir.mkdir(parents=True, exist_ok=True)
    lock_path = jdir / ".status.lock"
    with open(lock_path, "a+", encoding="utf-8") as lock_f:
        fcntl.flock(lock_f.fileno(), fcntl.LOCK_EX)
        try:
            st = read_status(job_id) or {}
            st.update(updates, updated=now())
            path = jdir / "status.json"
            with tempfile.NamedTemporaryFile("w", dir=jdir, prefix=".status-", suffix=".tmp",
                                             encoding="utf-8", delete=False) as tmp:
                tmp.write(json.dumps(st, indent=1))
                tmp_path = Path(tmp.name)
            tmp_path.replace(path)
            return st
        finally:
            fcntl.flock(lock_f.fileno(), fcntl.LOCK_UN)


def pid_alive(pid: int | None) -> bool:
    if not pid or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except PermissionError:
        pass
    except OSError:
        return False
    stat_path = Path(f"/proc/{pid}/stat")
    if stat_path.exists():
        try:
            raw = stat_path.read_text(encoding="utf-8")
            rparen = raw.rfind(")")
            if rparen == -1 or raw[rparen + 2:].split()[0] == "Z":
                return False
            cmdline = Path(f"/proc/{pid}/cmdline").read_bytes()
            parts = cmdline.split(b"\0")
            is_mod = any(a == b"-m" and b == b"market_research.jobs" for a, b in zip(parts, parts[1:]))
            if not is_mod and b"auto-weekly" not in parts and b"autopilot" not in parts:
                return False
        except (OSError, IndexError):
            return False
    return True


def list_jobs() -> list[dict]:
    if not JOBS.exists():
        return []
    out = [s for d in sorted(JOBS.iterdir()) if d.is_dir() and (s := read_status(d.name))]
    return out


def _reconcile_job(job: dict) -> dict:
    if job.get("state") in ("queued", "running") and not pid_alive(job.get("pid")):
        if job.get("kind") == "autopilot" and job.get("state") == "running":
            pass  # autopilot jobs resume on the next timer tick instead of failing
        elif job.get("state") == "running" or time.time() - job.get("created_ts", 0) > 60:
            job = write_status(job["id"], state="failed", error="runner process exited unexpectedly")
    started = job.get("started_ts")
    end = job.get("finished_ts") or time.time()
    job["elapsed"] = (end - started) if started else 0
    return job


def current() -> dict | None:
    """Most recent job, with a liveness check so a crashed runner doesn't look 'running' forever."""
    jobs = list_jobs()
    if not jobs:
        return None
    return _reconcile_job(jobs[-1])


def is_busy(kind: str | None = None) -> bool:
    for raw in list_jobs():
        job = _reconcile_job(raw)
        if job.get("shadow") or str(job.get("id") or "").endswith("-shadow"):
            continue
        state = job.get("state")
        if state in ("queued", "running"):
            return True
        # A waiting weekly/autopilot job blocks another weekly run, but not a mid-week pulse.
        if state == "waiting" and kind != "pulse":
            return True
    return False


# ---------------- start ----------------
def target_asof() -> pd.Timestamp:
    return metrics.default_asof()


def _create_weekly_job_unlocked(asof: pd.Timestamp | None = None, agent: str = "agy",
                               confirm_rebuild: bool = False, cfg: dict | None = None) -> dict:
    if agent not in ("claude", "agy"):
        raise ValueError("agent must be 'claude' or 'agy'")
    if not enabled_agents(cfg).get(agent, False):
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


def create_weekly_job(asof: pd.Timestamp | None = None, agent: str = "agy", confirm_rebuild: bool = False) -> dict:
    """Create a queued weekly job directory + initial status.json without spawning a subprocess."""
    JOBS.mkdir(parents=True, exist_ok=True)
    with open(JOBS / ".start.lock", "a+", encoding="utf-8") as lock_f:
        fcntl.flock(lock_f.fileno(), fcntl.LOCK_EX)
        try:
            return _create_weekly_job_unlocked(asof=asof, agent=agent, confirm_rebuild=confirm_rebuild)
        finally:
            fcntl.flock(lock_f.fileno(), fcntl.LOCK_UN)


def start(agent: str, asof: pd.Timestamp | None = None, kind: str = "weekly", confirm_rebuild: bool = False) -> dict:
    if agent not in ("claude", "agy"):
        raise ValueError("agent must be 'claude' or 'agy'")
    if kind not in ("weekly", "pulse"):
        raise ValueError("kind must be 'weekly' or 'pulse'")
    cfg = load_settings()
    if not enabled_agents(cfg).get(agent, False):
        raise ValueError(f"the {agent} refresh is parked (enable it in config/refresh.toml)")
    JOBS.mkdir(parents=True, exist_ok=True)
    with open(JOBS / ".start.lock", "a+", encoding="utf-8") as lock_f:
        fcntl.flock(lock_f.fileno(), fcntl.LOCK_EX)
        try:
            if is_busy(kind=kind):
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
                job_id = _create_weekly_job_unlocked(asof=asof, agent=agent, confirm_rebuild=confirm_rebuild, cfg=cfg)["id"]
            with open(job_dir(job_id) / "runner.log", "ab") as log:
                proc = subprocess.Popen([sys.executable, "-m", "market_research.jobs", "run", job_id], cwd=ROOT,
                                        stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                        start_new_session=True)
            threading.Thread(target=proc.wait, daemon=True).start()
            return write_status(job_id, pid=proc.pid)
        finally:
            fcntl.flock(lock_f.fileno(), fcntl.LOCK_UN)


# ---------------- lock: agents write only their own story files ----------------
def _is_secret_env_name(name: str) -> bool:
    return name == ".env" or (name.startswith(".env") and name != ".env.example")


def _rel_to_guard_root(p: Path) -> Path:
    if ROOT in p.parents:
        return p.relative_to(ROOT)
    if REPORTS in p.parents:
        return Path("reports") / p.relative_to(REPORTS)
    return Path(p.name)


def guarded_files() -> set[Path]:
    files: set[Path] = set()
    for d in GUARDED_DIRS:
        base = ROOT / d
        if base.is_symlink():
            files.add(base)
            continue
        if not base.exists():
            continue
        for cur_root, dirs, fnames in os.walk(base, followlinks=False):
            cur = Path(cur_root)
            kept_dirs = []
            for sub in dirs:
                if sub in GUARD_SKIP_DIRS:
                    continue
                sp = cur / sub
                if sp.is_symlink():
                    files.add(sp)
                else:
                    kept_dirs.append(sub)
            dirs[:] = kept_dirs
            for fn in fnames:
                if fn.endswith(".pyc"):
                    continue
                fp = cur / fn
                if not _is_secret_env_name(fn):
                    files.add(fp)
    for f in (*GUARDED_TOP, *GUARDED_STATE):
        tp = ROOT / f
        if tp.exists() or tp.is_symlink():
            files.add(tp)
    if ROOT.exists():
        for entry in ROOT.iterdir():
            if entry.name in ROOT_SKIP_ENTRIES or _is_secret_env_name(entry.name):
                continue
            if entry.is_symlink() or entry.is_file():
                files.add(entry)
    if REPORTS.exists():
        week_guarded = (*STORY_FILES, "pulse.md", "snapshot.json", "weekly_closes.csv", "facts.txt",
                        "edition_notes.json", "evidence/*.json",
                        "video/*.json", "video/desks/*/*.json", "video/desks/*/svgs/*.svg")
        pulse_guarded = ("pulse.md", "map.json", "snapshot.json")
        for w in REPORTS.iterdir():
            if w.is_symlink():
                files.add(w)
            elif w.is_dir() and not w.name.startswith("."):
                for f in week_guarded:
                    if "*" in f:
                        for p in w.glob(f):
                            if p.is_file() or p.is_symlink():
                                files.add(p)
                    else:
                        p = w / f
                        if p.exists() or p.is_symlink():
                            files.add(p)
                if w.name == "pulse":
                    for pdir in w.iterdir():
                        if pdir.is_symlink():
                            files.add(pdir)
                        elif pdir.is_dir():
                            for f in pulse_guarded:
                                p = pdir / f
                                if p.exists() or p.is_symlink():
                                    files.add(p)
    return files


class Guard:
    """Snapshot of every project file an agent must not change, enforced after each agent call."""

    def __init__(self, job_id: str, allowed: set[Path]):
        self.job_id = job_id
        self.allowed_patterns = {os.path.abspath(p) for p in allowed if "*" in str(p)}
        concrete = {p for p in allowed if "*" not in str(p)}
        self.allowed = {p.resolve() for p in concrete}
        self.allowed_abs = {Path(os.path.abspath(p)) for p in concrete}
        self.snap: dict[Path, tuple[str, bytes | str, int]] = {}
        for p in guarded_files():
            if not p.is_symlink() and self._is_allowed(p):
                continue
            self.snap[p] = self._capture(p)
        self.reverted: list[str] = []

    def _is_allowed(self, p: Path) -> bool:
        abs_p = os.path.abspath(p)
        real_p = os.path.realpath(p)
        if real_p != abs_p:
            return False
        if p.resolve() in self.allowed or Path(abs_p) in self.allowed_abs:
            return True
        return any(fnmatch.fnmatch(real_p, pat) for pat in self.allowed_patterns)

    @staticmethod
    def _capture(p: Path) -> tuple[str, bytes | str, int]:
        st = os.lstat(p)
        mode = stat.S_IMODE(st.st_mode)
        if stat.S_ISLNK(st.st_mode):
            return ("symlink", os.readlink(p), mode)
        return ("file", p.read_bytes(), mode)

    @staticmethod
    def _archive_entry(dest: Path, cur: tuple[str, bytes | str, int] | None) -> None:
        if cur is None:
            return
        dest.parent.mkdir(parents=True, exist_ok=True)
        kind, payload, _ = cur
        if kind == "symlink":
            dest.write_text(f"SYMLINK -> {payload}\n", encoding="utf-8")
        else:
            dest.write_bytes(payload)  # type: ignore[arg-type]

    @staticmethod
    def _restore_entry(p: Path, entry: tuple[str, bytes | str, int]) -> None:
        if p.is_symlink() or p.is_file():
            p.unlink()
        elif p.is_dir():
            shutil.rmtree(p)
        p.parent.mkdir(parents=True, exist_ok=True)
        kind, payload, mode = entry
        if kind == "symlink":
            os.symlink(str(payload), p)
        else:
            p.write_bytes(payload)  # type: ignore[arg-type]
            os.chmod(p, mode)

    def enforce(self) -> list[str]:
        keep = job_dir(self.job_id) / "guard"
        changed = []
        for p, saved in self.snap.items():
            try:
                cur = self._capture(p)
            except FileNotFoundError:
                cur = None
            if cur != saved:
                rel = _rel_to_guard_root(p)
                self._archive_entry(keep / rel, cur)
                self._restore_entry(p, saved)
                changed.append(str(rel))
        for p in guarded_files() - set(self.snap):
            if not p.is_symlink() and self._is_allowed(p):
                continue
            rel = _rel_to_guard_root(p)
            try:
                cur = self._capture(p)
            except FileNotFoundError:
                continue
            self._archive_entry(keep / rel, cur)
            if p.is_symlink() or p.is_file():
                p.unlink()
            elif p.is_dir():
                shutil.rmtree(p)
            changed.append(f"{rel} (new)")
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


def agent_command(agent: str, prompt: str, account: str | None, model: str | None = None,
                  *, settings: dict | None = None, writable: Iterable[Path] = (),
                  conversation: str | None = None, json_schema: dict | None = None) -> tuple[list[str], dict]:
    cfg = load_settings()
    env = dict(os.environ)
    env["MR_AGENT_RUN"] = "1"
    if agent == "claude":
        cmd = ["claude", "-p", prompt, "--model", cfg["claude"]["model"], "--effort", cfg["claude"]["effort"],
               "--permission-mode", "default", "--output-format", "stream-json", "--verbose",
               "--allowedTools", *CLAUDE_ALLOWED, "--disallowedTools", *CLAUDE_DENIED]
        return cmd, env
    if account in FORBIDDEN_AGY_ACCOUNTS:
        raise ValueError(f"{account} is reserved for personal use")
    if not isinstance(account, str) or not AGY_ACCOUNT_RE.match(account):
        raise ValueError(f"agy account must match agyN (e.g. agy1), got {account!r}")
    n = account[3:]
    env.update(HOME=str(HOME / f".agy_account_{n}"), DBUS_SESSION_BUS_ADDRESS="/nonexistent",
               UV_CACHE_DIR=str(HOME / ".cache" / "uv"), UV_PYTHON_INSTALL_DIR=str(HOME / ".local/share/uv/python"))
    agy = shutil.which("agy") or str(HOME / ".local/bin/agy")
    effective_settings = agy_settings(writable) if settings is None else settings
    cmd = [agy, "-p", prompt, "--model", model or cfg["agy"]["model"], "--mode", "accept-edits",
           "--settings", json.dumps(effective_settings), "--output-format", "stream-json"]
    if conversation:
        cmd += ["--conversation", conversation]
    if json_schema is not None:
        cmd += ["--json-schema", json.dumps(json_schema)]
    return cmd, env


def _is_tool_event(agent: str, line: str) -> bool:
    compact = line.replace(" ", "")
    if agent == "claude":
        return '"type":"tool_use"' in compact
    return '"step_type":"tool"' in compact and '"state":"DONE"' in compact


def _is_result(line: str) -> bool:
    compact = line.replace(" ", "")
    return compact.startswith('{"type":"result"') or compact.startswith('{"event":"result"')


def _kill_pg(proc: subprocess.Popen, grace_s: float = 3.0) -> None:
    if proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        proc.wait(timeout=grace_s)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass


def run_agent_full(job_id: str, agent: str, prompt: str, account: str | None, label: str,
                   model: str | None = None, timeout_s: int = AGENT_TIMEOUT_S,
                   *, settings: dict | None = None, writable: Iterable[Path] = (),
                   conversation: str | None = None, json_schema: dict | None = None):
    """Run one agent invocation, streaming its output to agent.log. Returns AgentResult."""
    from .agent_io import AgentResult, parse_agy_stream

    if settings is not None or writable or conversation is not None or json_schema is not None:
        extra: dict = {}
        if settings is not None:
            extra["settings"] = settings
        if writable:
            extra["writable"] = writable
        if conversation is not None:
            extra["conversation"] = conversation
        if json_schema is not None:
            extra["json_schema"] = json_schema
        cmd, env = agent_command(agent, prompt, account, model, **extra)
    else:
        cmd, env = agent_command(agent, prompt, account, model) if model else agent_command(agent, prompt, account)
    log_path = job_dir(job_id) / "agent.log"
    _log(job_id, f"agent start: {agent} {account or ''} ({label})")
    deadline = time.monotonic() + timeout_s
    tools, last_write, result_line, timed_out = 0, 0.0, "", False
    lines: list[str] = []
    with open(log_path, "a", encoding="utf-8") as log:
        log.write(f"\n===== {now()} {agent} {account or ''} {label} =====\n")
        with subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              stdin=subprocess.DEVNULL, start_new_session=True) as proc:
            write_status(job_id, agent_pid=proc.pid)
            assert proc.stdout is not None
            fd = proc.stdout.fileno()
            os.set_blocking(fd, False)
            buf = b""
            sel = selectors.DefaultSelector()
            sel.register(fd, selectors.EVENT_READ)
            try:
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        timed_out = True
                        _kill_pg(proc)
                        break
                    events = sel.select(timeout=min(1.0, remaining))
                    if not events:
                        if time.monotonic() - last_write > 10:
                            log.flush()
                            write_status(job_id, phase=f"{label} · {tools} tool calls", tool_calls=tools)
                            last_write = time.monotonic()
                        if proc.poll() is not None:
                            # Drain any trailing stdout bytes before exiting so result event is never dropped.
                            while True:
                                try:
                                    extra = os.read(fd, 65536)
                                except BlockingIOError:
                                    break
                                if not extra:
                                    break
                                buf += extra
                                while b"\n" in buf:
                                    raw_line, buf = buf.split(b"\n", 1)
                                    line = raw_line.decode("utf-8", errors="replace") + "\n"
                                    log.write(line)
                                    lines.append(line)
                                    if _is_tool_event(agent, line):
                                        tools += 1
                                    if _is_result(line):
                                        result_line = line
                            break
                        continue
                    try:
                        chunk = os.read(fd, 65536)
                    except BlockingIOError:
                        continue
                    if not chunk:
                        break
                    buf += chunk
                    while b"\n" in buf:
                        raw_line, buf = buf.split(b"\n", 1)
                        line = raw_line.decode("utf-8", errors="replace") + "\n"
                        log.write(line)
                        lines.append(line)
                        if _is_tool_event(agent, line):
                            tools += 1
                        if _is_result(line):
                            result_line = line
                    if time.monotonic() - last_write > 10:
                        log.flush()
                        write_status(job_id, phase=f"{label} · {tools} tool calls", tool_calls=tools)
                        last_write = time.monotonic()
                if buf:
                    tail = buf.decode("utf-8", errors="replace")
                    log.write(tail)
                    lines.append(tail)
                    if _is_tool_event(agent, tail):
                        tools += 1
                    if _is_result(tail):
                        result_line = tail
                if not timed_out:
                    rem = max(0.0, deadline - time.monotonic())
                    try:
                        proc.wait(timeout=rem)
                    except subprocess.TimeoutExpired:
                        timed_out = True
                        _kill_pg(proc)
            finally:
                sel.close()
                if proc.poll() is None:
                    _kill_pg(proc)
    write_status(job_id, tool_calls=tools)
    if agent == "agy":
        return parse_agy_stream(lines, None if timed_out else proc.returncode)
    if timed_out:
        return AgentResult(ok=False, reason=f"timed out after {timeout_s // 60} min", tools=tools)
    if proc.returncode != 0:
        return AgentResult(ok=False, reason=f"exit code {proc.returncode}", tools=tools)
    try:
        res = json.loads(result_line) if result_line else {}
    except json.JSONDecodeError:
        res = {}
    if not isinstance(res, dict):
        res = {}
    if res.get("is_error"):
        return AgentResult(ok=False, reason=f"agent error: {str(res.get('result'))[:200]}", tools=tools)
    return AgentResult(ok=True, reason="ok", tools=tools, conversation_id=res.get("session_id"))


def run_agent(job_id: str, agent: str, prompt: str, account: str | None, label: str,
              model: str | None = None, timeout_s: int = AGENT_TIMEOUT_S,
              *, settings: dict | None = None, writable: Iterable[Path] = ()) -> tuple[bool, str]:
    """Run one agent invocation, streaming its output to agent.log. Returns (ok, reason)."""
    res = run_agent_full(job_id, agent, prompt, account, label, model, timeout_s,
                         settings=settings, writable=writable)
    return res.ok, res.reason


def _expand_story_rels(base_dir: Path, files: tuple[str, ...]) -> list[str]:
    rels: list[str] = []
    for f in files:
        if "*" in f:
            for p in sorted(base_dir.glob(f)):
                if p.is_file() or p.is_symlink():
                    rels.append(str(p.relative_to(base_dir)))
        else:
            rels.append(f)
    return rels


def _restore_or_cleanup(target_dir: Path, backup_dir: Path, files: tuple[str, ...], archive_dir: Path,
                        suffix: str = ".failed") -> list[str]:
    restored = []
    seen = dict.fromkeys([*_expand_story_rels(target_dir, files), *_expand_story_rels(backup_dir, files)])
    for f in seen:
        src_bak = backup_dir / f
        dst_tgt = target_dir / f
        if src_bak.exists():
            dst_tgt.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_bak, dst_tgt)
            restored.append(f)
        elif dst_tgt.is_symlink():
            dst_tgt.unlink()
        elif dst_tgt.exists():
            arc = archive_dir / f"{f}{suffix}"
            arc.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(dst_tgt, arc)
            dst_tgt.unlink()
    return restored


def _check_error_lines(res: subprocess.CompletedProcess) -> list[str]:
    errors = [ln for ln in res.stdout.splitlines() if ln.startswith("ERROR")]
    if errors:
        return errors
    combined = (res.stdout + "\n" + res.stderr).strip()
    return [combined[-1500:]] if combined else [f"check exited with code {res.returncode}"]


def run(job_id: str) -> None:
    def _on_sigterm(signum, _frame):
        raise JobFailed(f"terminated by signal {signum}")

    prev_handler = signal.getsignal(signal.SIGTERM)
    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, _on_sigterm)
    try:
        st = write_status(job_id, state="running", phase="starting", started=now(), started_ts=time.time(), pid=os.getpid())
        if st.get("kind") == "pulse":
            return run_pulse(job_id, st)
        agent, week, asof = st["agent"], st["week"], st["asof"]
        cfg = load_settings()
        wdir = REPORTS / week
        prev_week = metrics.iso_week_label(pd.Timestamp(asof) - pd.Timedelta(days=7))
        backup = job_dir(job_id) / "backup"
        try:
            backup.mkdir(exist_ok=True)
            for rel in _expand_story_rels(wdir, (*STORY_FILES, ".agent_notes.md", *DATA_FILES)):
                src_p = wdir / rel
                if src_p.exists():
                    bak_p = backup / rel
                    bak_p.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src_p, bak_p)
            write_status(job_id, phase="fetching data")
            _mr(job_id, "fetch", "--asof", asof)
            snap_file = wdir / "snapshot.json"
            if snap_file.exists():
                from . import check as check_mod

                snap_data = json.loads(snap_file.read_text(encoding="utf-8"))
                blockers = check_mod.data_blockers(snap_data)
                if blockers:
                    raise JobFailed("incomplete data after fetch: " + "; ".join(blockers))
            prompt = build_prompt(week, asof, prev_week, (REPORTS / prev_week / "narrative.md").exists())
            guard = Guard(job_id, {wdir / f for f in (*STORY_FILES, ".agent_notes.md")})
            writable = [*(wdir / f for f in ("narrative.md", "watch.json", "threads.json", "map.json", "overview.json", ".agent_notes.md")), wdir / "desks"]

            accounts = list(cfg["agy"]["accounts"]) if agent == "agy" else [None]
            used, reason = None, ""
            for acct in accounts:
                write_status(job_id, account=acct, phase="researching & writing")
                t0 = time.time()
                try:
                    ok, reason = run_agent(job_id, agent, prompt, acct, "researching & writing", writable=writable)
                finally:
                    guard.enforce()
                wrote = (wdir / "narrative.md").exists() and (wdir / "narrative.md").stat().st_mtime > t0
                if ok and wrote:
                    used = acct
                    break
                _log(job_id, f"agent attempt failed ({acct or agent}): {reason}; narrative written: {wrote}")
                _restore_or_cleanup(wdir, backup, (*STORY_FILES, ".agent_notes.md"),
                                    job_dir(job_id), suffix=f".failed-{acct or agent}")
            else:
                raise JobFailed(f"agent did not produce the story ({reason})")

            if cfg[agent].get("editor_pass"):
                write_status(job_id, phase="editor review")
                edit = (EDITOR_PROMPT.read_text().replace("{WEEK}", week).replace("{ASOF}", asof))
                try:
                    ok, why = run_agent(job_id, agent, edit, used, "editor review",
                                        cfg["agy"]["editor_model"] if agent == "agy" else None, writable=writable)
                finally:
                    guard.enforce()
                if not ok:
                    _log(job_id, f"editor pass failed ({why}); continuing with the draft")

            for round_ in range(1, MAX_FIX_ROUNDS + 1):
                write_status(job_id, phase="validating")
                res = _mr(job_id, "check", "--asof", asof, check=False)
                if res.returncode == 0:
                    break
                errors = _check_error_lines(res)
                fix = (f"The story files for {week} in reports/{week}/ fail validation. Fix every error below by editing "
                       f"only narrative.md, watch.json, threads.json and map.json, following prompts/weekly_refresh.md. Then run "
                       f"`uv run mr check --asof {asof}` until it reports 0 errors.\n\n" + "\n".join(errors))
                try:
                    ok, why = run_agent(job_id, agent, fix, used, f"fixing validation errors (round {round_})", writable=writable)
                finally:
                    guard.enforce()
                if not ok:
                    raise JobFailed(f"validation fix round {round_} failed ({why})")
            else:
                res = _mr(job_id, "check", "--asof", asof, check=False)
                if res.returncode != 0:
                    raise JobFailed("story still fails validation after fixes:\n" + (res.stdout + res.stderr)[-1500:])

            write_status(job_id, phase="rendering")
            _mr(job_id, "render", "--asof", asof)
            write_status(job_id, state="done", phase="done", finished=now(), finished_ts=time.time(),
                         url=f"/{week}/dashboard.html")
        except Exception as exc:  # noqa: BLE001
            _log(job_id, f"FAILED: {exc}")
            restored = _restore_or_cleanup(wdir, backup, (*STORY_FILES, ".agent_notes.md", *DATA_FILES), job_dir(job_id))
            if restored:
                try:
                    _mr(job_id, "render", "--asof", asof, check=False)
                except Exception as render_exc:  # noqa: BLE001
                    _log(job_id, f"restore render error: {render_exc}")
            write_status(job_id, state="failed", phase="failed", error=str(exc)[:2000], finished=now(),
                         finished_ts=time.time(), restored=restored)
    finally:
        if threading.current_thread() is threading.main_thread():
            signal.signal(signal.SIGTERM, prev_handler)


def build_pulse_prompt(snap: dict) -> str:
    b = (snap.get("baseline") or {}).get("week") or "(none — say so and judge against the regime instead)"
    return (PULSE_PROMPT.read_text().replace("{DATE}", snap["date"]).replace("{DOW}", snap["dow"])
            .replace("{SESSIONS}", str(snap["sessions"])).replace("{SINCE}", snap["since"]).replace("{BASELINE}", b))


def run_pulse(job_id: str, st: dict) -> None:
    agent, date = st["agent"], st["date"]
    cfg = load_settings()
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
        writable = [story, pdir / "map.json"]
        accounts = list(cfg["agy"]["accounts"]) if agent == "agy" else [None]
        used, reason = None, ""
        for acct in accounts:
            write_status(job_id, account=acct, phase="researching & writing")
            t0 = time.time()
            try:
                ok, reason = run_agent(job_id, agent, prompt, acct, "researching & writing", timeout_s=PULSE_TIMEOUT_S, writable=writable)
            finally:
                guard.enforce()
            if ok and story.exists() and story.stat().st_mtime > t0:
                used = acct
                break
            _log(job_id, f"agent attempt failed ({acct or agent}): {reason}")
            _restore_or_cleanup(pdir, backup, ("pulse.md", "map.json"),
                                job_dir(job_id), suffix=f".failed-{acct or agent}")
        else:
            raise JobFailed(f"agent did not produce the pulse ({reason})")
        for round_ in range(1, MAX_FIX_ROUNDS + 1):
            write_status(job_id, phase="validating")
            res = _mr(job_id, "pulse-check", "--asof", date, check=False)
            if res.returncode == 0:
                break
            errors = _check_error_lines(res)
            fix = (f"The mid-week pulse in reports/pulse/{date}/pulse.md fails validation. Fix every error below by "
                   f"editing only pulse.md and map.json in that folder, following prompts/pulse.md and the numbers in `uv run mr pulse-facts "
                   f"--asof {date}`. Then run `uv run mr pulse-check --asof {date}` until it reports 0 errors.\n\n"
                   + "\n".join(errors))
            try:
                ok, why = run_agent(job_id, agent, fix, used, f"fixing validation errors (round {round_})",
                                    timeout_s=PULSE_TIMEOUT_S, writable=writable)
            finally:
                guard.enforce()
            if not ok:
                raise JobFailed(f"pulse fix round {round_} failed ({why})")
        else:
            res = _mr(job_id, "pulse-check", "--asof", date, check=False)
            if res.returncode != 0:
                raise JobFailed("pulse still fails validation after fixes:\n" + (res.stdout + res.stderr)[-1500:])
        write_status(job_id, phase="rendering")
        _mr(job_id, "pulse-render", "--asof", date)
        write_status(job_id, state="done", phase="done", finished=now(), finished_ts=time.time(),
                     url=f"/pulse/{date}/pulse.html")
    except Exception as exc:  # noqa: BLE001
        _log(job_id, f"FAILED: {exc}")
        restored = _restore_or_cleanup(pdir, backup, ("pulse.md", "map.json"), job_dir(job_id))
        if restored:
            try:
                _mr(job_id, "pulse-render", "--asof", date, check=False)
            except Exception as render_exc:  # noqa: BLE001
                _log(job_id, f"restore render error: {render_exc}")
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
