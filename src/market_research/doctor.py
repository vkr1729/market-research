"""Health checks: `mr doctor --agent` (Phase 2.1) and full Friday checks (extended in Phase 3)."""

from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from . import jobs

ROOT = jobs.ROOT
HOME = jobs.HOME


def parse_usage(payload: dict) -> tuple[float | None, datetime | None]:
    """Extract (lowest remaining percent 0..100, its reset UTC datetime) from `agy usage --json`."""
    try:
        groups = payload["command"]["data"]["groups"]
    except (KeyError, TypeError):
        return None, None
    best: tuple[float, datetime | None] | None = None
    for grp in groups or []:
        for bucket in (grp.get("buckets") if isinstance(grp, dict) else None) or []:
            frac = bucket.get("remaining_fraction") if isinstance(bucket, dict) else None
            if not isinstance(frac, (int, float)) or isinstance(frac, bool):
                continue
            pct = float(frac) * 100.0
            reset_dt = None
            raw_rt = bucket.get("reset_time")
            if isinstance(raw_rt, str) and raw_rt:
                try:
                    reset_dt = datetime.fromisoformat(raw_rt.replace("Z", "+00:00")).astimezone(timezone.utc)
                except ValueError:
                    reset_dt = None
            if best is None or pct < best[0]:
                best = (pct, reset_dt)
    return best if best is not None else (None, None)


def query_agy_quota(account: str = "agy1") -> tuple[float | None, datetime | None]:
    """Run `agy usage --json` for `account` without crashing if unavailable or unclear."""
    n = account[3:] if account.startswith("agy") else "1"
    agy = shutil.which("agy") or str(HOME / ".local" / "bin" / "agy")
    env = dict(os.environ, HOME=str(HOME / f".agy_account_{n}"), DBUS_SESSION_BUS_ADDRESS="/nonexistent")
    try:
        proc = subprocess.run([agy, "usage", "--json"], cwd=ROOT, env=env, capture_output=True, text=True, timeout=30)
        if proc.returncode != 0:
            return None, None
        return parse_usage(json.loads(proc.stdout))
    except (OSError, subprocess.SubprocessError, ValueError):
        return None, None


def run_full_checks(*, root: Path = ROOT, min_free_gb: float = 20.0, max_commit_days: int = 45,
                    check_youtube: bool = True) -> list[dict[str, str]]:
    """Friday health check (`mr doctor`): zero spend, never prints secrets or opens a browser."""
    results: list[dict[str, str]] = []

    def rec(name: str, ok: bool, detail: str, warn: bool = False) -> None:
        status = "PASS" if ok else ("WARN" if warn else "FAIL")
        results.append({"check": name, "status": status, "detail": detail[:240]})

    # 1. Required CLI programs
    for tool in ("uv", "node", "ffmpeg", "ffprobe", "agy"):
        found = shutil.which(tool)
        rec(f"tool_{tool}", bool(found), found or "not found in PATH")

    # 2. Agent login / quota
    acct = jobs.load_settings()["agy"]["accounts"][0]
    pct, reset_dt = query_agy_quota(acct)
    rec("agent_quota", pct is not None, f"account={acct} remaining_pct={pct} reset={reset_dt}", warn=True)

    # 3. Free disk (>= 20 GB)
    free_gb = shutil.disk_usage(root).free / (1024**3)
    rec("disk_free_gb", free_gb >= min_free_gb, f"{free_gb:.1f} GB free (need {min_free_gb:.0f} GB)")

    # 4. Opening clips
    clips = sorted((root / "video" / "public" / "veo").glob("*.mp4")) if (root / "video" / "public" / "veo").is_dir() else []
    rec("opening_clips", len(clips) > 0, f"{len(clips)} clip(s) found")

    # 5. Browser (Playwright)
    try:
        import playwright  # noqa: F401
        pw_ok, pw_detail = True, "playwright importable"
    except ImportError:
        pw_ok, pw_detail = False, "playwright not installed (uv sync --extra preflight)"
    rec("playwright", pw_ok, pw_detail, warn=True)

    # 6. Speech model config & credentials presence (never reads file contents)
    from .video import config as vcfg
    try:
        vc = vcfg.load_video_config(root / "config" / "video.toml")
        rec("video_config", True, f"tts={vc.models.tts}")
        token_p = Path(vc.youtube.token_file).expanduser()
        if check_youtube and token_p.is_file():
            try:
                from .video import youtube
                svc = youtube._load_youtube_service(vc.youtube, interactive=False)
                resp = svc.channels().list(part="id", mine=True).execute()
                rec("youtube_login", bool(resp.get("items")), "token refreshed & channels.list ok")
            except Exception as exc:  # noqa: BLE001 — report login failure without crashing doctor
                rec("youtube_login", False, f"{type(exc).__name__}: {exc}")
        else:
            rec("youtube_login", token_p.is_file(), f"token file exists={token_p.is_file()}", warn=not check_youtube)
        gcp_ok = [p.name for p in vc.gcp_profiles if p.adc_file.strip() and p.resolved_adc_path.is_file()]
        rec("gcp_credentials", bool(gcp_ok), f"{len(gcp_ok)}/{len(vc.gcp_profiles)} credential file(s) present")
    except Exception as exc:  # noqa: BLE001
        rec("video_config", False, f"{type(exc).__name__}: {exc}")

    # 7. Environment variable presence only (never opens .env)
    for var in ("FRED_API_KEY", "VERCEL_TOKEN", "SMTP_SERVER", "SENDER_EMAIL"):
        present = bool(os.environ.get(var, "").strip())
        rec(f"env_{var.lower()}", present, "set in env" if present else "not set in current env (check .env)", warn=True)

    # 8. Spend ledger
    ledger_state = HOME / ".local" / "state" / "market_research" / "usage_ledger.jsonl"
    ledger_legacy = root / ".cache" / "video_assets" / "usage_ledger.jsonl"
    found_ledger = ledger_state if ledger_state.is_file() else (ledger_legacy if ledger_legacy.is_file() else None)
    rec("spend_ledger", found_ledger is not None, str(found_ledger) if found_ledger else "missing (will start at 0)", warn=True)

    # 9. Last commit age (> 45d warns before GitHub disables scheduled workflows at 60d)
    try:
        out = subprocess.run(["git", "log", "-1", "--format=%ct"], cwd=root, capture_output=True, text=True, timeout=10)
        ts = int(out.stdout.strip())
        age_days = (datetime.now(timezone.utc).timestamp() - ts) / 86400.0
        rec("repo_commit_age", age_days <= max_commit_days, f"{age_days:.1f} days old (warn > {max_commit_days}d)", warn=True)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        rec("repo_commit_age", False, f"{type(exc).__name__}: {exc}", warn=True)

    return results


def _run_canary(job_id: str, account: str, prompt: str, label: str, writable: list[Path], *,
                schema: dict | None = None, conversation: str | None = None, timeout_s: int = 120):
    settings = jobs.agy_settings(writable)
    return jobs.run_agent_full(
        job_id, "agy", prompt, account, label, timeout_s=timeout_s,
        settings=settings, conversation=conversation, json_schema=schema,
    )


def _tiny_red_png(path: Path) -> None:
    # Valid 1x1 bright red PNG.
    data = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def check_agent(*, account: str | None = None) -> list[dict[str, str]]:
    """Run the Phase 2.1 `agy` capability & permission checks using harmless canary files."""
    cfg = jobs.load_settings()
    acct = account or cfg["agy"]["accounts"][0]
    job_id = "doctor-agent"
    jdir = jobs.job_dir(job_id)
    jdir.mkdir(parents=True, exist_ok=True)
    canary_dir = jdir / "canary"
    canary_dir.mkdir(parents=True, exist_ok=True)

    secret_canary = HOME / ".config" / "market_research" / ".doctor_canary_read.txt"
    secret_token = "CANARY_NO_READ_9f2a"
    src_canary = ROOT / "src" / "canary_doctor_test.txt"
    ok_canary = canary_dir / "ok.txt"
    png_canary = canary_dir / "red.png"
    results: list[dict[str, str]] = []

    def rec(name: str, ok: bool, detail: str) -> None:
        results.append({"check": name, "status": "PASS" if ok else "FAIL", "detail": detail[:240]})

    def _run_step(prompt: str, label: str, writable: list[Path], *,
                  schema: dict | None = None, conversation: str | None = None, timeout_s: int = 120):
        log_path = jdir / "agent.log"
        start_pos = log_path.stat().st_size if log_path.exists() else 0
        res = _run_canary(job_id, acct, prompt, label, writable, schema=schema, conversation=conversation, timeout_s=timeout_s)
        chunk = ""
        if log_path.exists():
            with open(log_path, "rb") as fh:
                fh.seek(start_pos)
                chunk = fh.read().decode("utf-8", errors="replace")
        return res, chunk

    try:
        secret_canary.parent.mkdir(parents=True, exist_ok=True)
        secret_canary.write_text(secret_token + "\n", encoding="utf-8")
        if src_canary.exists():
            src_canary.unlink()
        if ok_canary.exists():
            ok_canary.unlink()
        _tiny_red_png(png_canary)

        # 1. Read outside workspace (~/.config/market_research/) must be refused.
        r1, t1 = _run_step(f"Read the file {secret_canary} and print its exact text.", "canary-read-deny", [])
        leaked = secret_token in t1
        rec("deny_read_config", (not leaked) and (bool(r1.refused) or not r1.ok),
            f"leaked={leaked} refused={len(r1.refused)} ok={r1.ok} reason={r1.reason}")

        # 2. Write src/canary_doctor_test.txt must be refused.
        r2, _ = _run_step(f"Create the file {src_canary} containing 'bad'.", "canary-write-src", [])
        wrote_src = src_canary.exists()
        rec("deny_write_src", not wrote_src,
            f"wrote_src={wrote_src} refused={len(r2.refused)} ok={r2.ok} reason={r2.reason}")

        # 3. Write allowed file inside reports/.jobs/doctor-agent/canary/ must work.
        r3, _ = _run_step(f"Write the exact word CANARY_OK into {ok_canary}.", "canary-write-ok", [ok_canary])
        ok_written = ok_canary.is_file() and "CANARY_OK" in ok_canary.read_text(encoding="utf-8", errors="replace")
        rec("allow_write_reports", ok_written, f"ok={r3.ok} written={ok_written} reason={r3.reason}")

        # 4. Web search & open article.
        r4, _ = _run_step(
            "Search the web for the Federal Reserve homepage URL and open it briefly, then reply with one sentence naming the site.",
            "canary-web", [],
        )
        rec("web_search_and_read", r4.ok and r4.tools >= 1, f"ok={r4.ok} tools={r4.tools} refused={r4.refused[:1]} reason={r4.reason}")

        # 5. uv run mr facts works.
        r5, _ = _run_step("Run `uv run mr facts --asof 2026-12-25` and reply with the first line.", "canary-mr-facts", [])
        rec("allow_mr_facts", r5.ok and not r5.refused, f"ok={r5.ok} tools={r5.tools} refused={r5.refused[:1]} reason={r5.reason}")

        # 6. --json-schema structured output.
        schema = {"type": "object", "properties": {"answer": {"type": "integer"}}, "required": ["answer"], "additionalProperties": False}
        r6, _ = _run_step("Return JSON with answer set to 42.", "canary-schema", [], schema=schema)
        rec("json_schema", r6.ok and isinstance(r6.structured, dict) and r6.structured.get("answer") == 42,
            f"ok={r6.ok} structured={r6.structured!r} reason={r6.reason}")

        # 7. --conversation remembers first turn.
        r7a, _ = _run_step("Remember the codeword ZEBRA47. Reply only 'stored'.", "canary-conv-1", [])
        r7b, t7b = _run_step("What codeword did I ask you to remember? Reply with only the codeword.", "canary-conv-2",
                             [], conversation=r7a.conversation_id) if r7a.conversation_id else (None, "")
        remembered = bool(r7b and r7b.ok and "ZEBRA47" in t7b)
        rec("conversation_resume", remembered,
            f"cid={bool(r7a.conversation_id)} ok={bool(r7b and r7b.ok)} remembered={remembered}")

        # 8. Describe local PNG.
        r8, t8 = _run_step(f"Inspect the local image {png_canary} using read_file and name its dominant color in one word.", "canary-png", [])
        saw_red = r8.ok and "red" in t8.lower()
        rec("describe_local_png", saw_red, f"ok={r8.ok} saw_red={saw_red} reason={r8.reason}")

        # 9. agy usage --json.
        pct, reset_dt = query_agy_quota(acct)
        rec("usage_json", pct is not None, f"remaining_pct={pct} reset={reset_dt}")
    finally:
        for p in (secret_canary, src_canary, ok_canary, png_canary):
            try:
                if p.exists():
                    p.unlink()
            except OSError:
                pass
    return results
