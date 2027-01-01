"""`mr verify`: the lock for interactive runs (e.g. the Antigravity app), where no job runner guards the files.

Lists uncommitted changes (git) plus SHA-256 diffs across gitignored output/profile paths and sorts them into:
  - errors: anything outside the story outputs (code, config, prompts, content, tests, workflows…), cross-mode edits
    between weekly and pulse runs, symlinks, and any change to an already-frozen forecast file;
  - warnings: story-file edits in weeks or pulses other than the one being built;
  - ok: the expected outputs.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Literal

ROOT = Path(__file__).resolve().parents[2]
DESK_IDS = ("equities", "rates", "credit-vol", "liquidity", "gold-metals", "global-macro")
_DESK_ALT = "|".join(re.escape(d) for d in DESK_IDS)
DESK_HTML_FILES = {f"{d}.html" for d in DESK_IDS}
WEEK_STORY = {"narrative.md", "watch.json", "threads.json", "map.json", "forecast.json",
              "overview.json", "edition_notes.json", ".agent_notes.md"}
WEEK_GENERATED = {"snapshot.json", "weekly_closes.csv", "forecast_inputs.json", "dashboard.html", "regime.html",
                  "artifact.html", "artifact_week.html"} | DESK_HTML_FILES
PULSE_FILES = {"pulse.md", "map.json", "snapshot.json", "pulse.html"}
REPORT_PAGES = {"reports/index.html", "reports/archive_artifact.html", "reports/forecasts.html"}
WEEK_RE = re.compile(r"^reports/(\d{4}-W\d{2})/([^/]+)$")
DESK_JSON_RE = re.compile(rf"^reports/(\d{{4}}-W\d{{2}})/desks/({_DESK_ALT})\.json$")
EVIDENCE_JSON_RE = re.compile(rf"^reports/(\d{{4}}-W\d{{2}})/evidence/({_DESK_ALT})(?:\.(?:links|review))?\.json$")
VIDEO_DESK_RE = re.compile(rf"^reports/(\d{{4}}-W\d{{2}})/video/desks/({_DESK_ALT})/(.+)$")
VIDEO_WEEKLY_RE = re.compile(r"^reports/(\d{4}-W\d{2})/video/weekly_playlist\.json$")
FONTS_RE = re.compile(r"^reports/fonts/[A-Za-z0-9._-]+\.(?:woff2|ttf)$")
PULSE_RE = re.compile(r"^reports/pulse/(\d{4}-\d{2}-\d{2})/([^/]+)$")
FORECAST_RE = re.compile(r"^forecasts/(\d{4}-\d{2}-\d{2}\.json|scores\.json)$")
IGNORED_DIRS = ("reports", "forecasts", "benchmarks")
IGNORED_FILES = ("content/reader_profile.md",)
HEAVY_VIDEO_EXTS = {".mp4", ".wav"}

VerifyMode = Literal["weekly", "pulse"]


def _file_fingerprint(fp: Path, rel: str) -> str:
    """Hash file bytes, skipping SHA-256 reads for heavy video/audio files under `video/`."""
    if fp.suffix.lower() in HEAVY_VIDEO_EXTS and "/video/" in f"/{rel}":
        return f"stat:{fp.stat().st_size}"
    return "sha256:" + hashlib.sha256(fp.read_bytes()).hexdigest()


def baseline_path(mode: VerifyMode, target: str, root: Path = ROOT) -> Path:
    return root / ".cache" / "verify" / f"{mode}-{target}.json"


def snapshot_ignored(root: Path = ROOT) -> dict[str, str]:
    """Hash gitignored reports/forecasts/benchmarks/reader_profile without following symlinks."""
    snap: dict[str, str] = {}
    for rel_dir in IGNORED_DIRS:
        base = root / rel_dir
        if base.is_symlink():
            snap[rel_dir] = f"symlink:{os.readlink(base)}"
            continue
        if not base.exists():
            continue
        for cur_root, dirs, files in os.walk(base, followlinks=False):
            cur_path = Path(cur_root)
            rel_cur = cur_path.relative_to(root).as_posix()
            if rel_cur == "reports":
                dirs[:] = [d for d in dirs if d != ".jobs"]
            kept_dirs = []
            for d in sorted(dirs):
                dp = cur_path / d
                rel = dp.relative_to(root).as_posix()
                if dp.is_symlink():
                    snap[rel] = f"symlink:{os.readlink(dp)}"
                else:
                    kept_dirs.append(d)
            dirs[:] = kept_dirs
            for fname in sorted(files):
                fp = cur_path / fname
                rel = fp.relative_to(root).as_posix()
                if fp.is_symlink():
                    snap[rel] = f"symlink:{os.readlink(fp)}"
                else:
                    snap[rel] = _file_fingerprint(fp, rel)
    for rel_file in IGNORED_FILES:
        fp = root / rel_file
        if fp.is_symlink():
            snap[rel_file] = f"symlink:{os.readlink(fp)}"
        elif fp.is_file():
            snap[rel_file] = "sha256:" + hashlib.sha256(fp.read_bytes()).hexdigest()
    return snap


def save_baseline(mode: VerifyMode, target: str, root: Path = ROOT, *, force: bool = False) -> Path:
    """Save pre-run SHA-256 baseline of ignored paths under .cache/verify/.

    Does not overwrite an existing baseline written on the same UTC date unless `force=True`.
    """
    from datetime import datetime, timezone

    path = baseline_path(mode, target, root)
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if not force and path.exists():
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
            saved_day = existing.get("saved_date") or datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).strftime("%Y-%m-%d")
            if saved_day == today:
                return path
        except (OSError, json.JSONDecodeError):
            pass
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({"mode": mode, "target": target, "saved_date": today, "files": snapshot_ignored(root)}, indent=1)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, prefix=f".{path.stem}-", suffix=".tmp",
                                     encoding="utf-8", delete=False) as tmp:
        tmp.write(payload)
        tmp_path = Path(tmp.name)
    tmp_path.replace(path)
    return path


def ignored_changes(mode: VerifyMode, target: str | None, root: Path = ROOT) -> list[tuple[str, str]]:
    """Return git-like (status, path) changes inside ignored folders relative to the pre-run baseline."""
    cur = snapshot_ignored(root)
    changes: list[tuple[str, str]] = []
    bpath = baseline_path(mode, target, root) if target else None
    base_files: dict[str, str] | None = None
    if bpath is not None and bpath.exists():
        try:
            loaded = json.loads(bpath.read_text(encoding="utf-8"))
            if isinstance(loaded, dict) and isinstance(loaded.get("files"), dict):
                base_files = loaded["files"]
        except (OSError, json.JSONDecodeError):
            base_files = None
    if base_files is None:
        return [("L", p) for p, v in sorted(cur.items()) if v.startswith("symlink:")]
    for path in sorted(set(base_files) | set(cur)):
        cur_val = cur.get(path)
        base_val = base_files.get(path)
        if cur_val is not None and cur_val.startswith("symlink:"):
            changes.append(("L", path))
        elif base_val is None:
            changes.append(("??", path))
        elif cur_val is None:
            changes.append(("D", path))
        elif cur_val != base_val:
            changes.append(("M", path))
    return changes


def git_changes(root: Path = ROOT) -> list[tuple[str, str]]:
    out = subprocess.run(["git", "status", "--porcelain=v1", "-z", "--untracked-files=all"], cwd=root,
                         capture_output=True, text=True, check=True).stdout
    changes: list[tuple[str, str]] = []
    tokens = out.split("\0")
    i = 0
    while i < len(tokens):
        rec = tokens[i]
        if not rec:
            i += 1
            continue
        raw_status = rec[:2]
        status = raw_status.strip()
        path = rec[3:]
        if raw_status[0] in ("R", "C") or raw_status[1] in ("R", "C"):
            i += 2
        else:
            i += 1
        if (root / path).is_symlink():
            status = "L"
        changes.append((status, path))
    return changes


def classify(changes: list[tuple[str, str]], week: str | None, pulse: str | None = None,
             mode: VerifyMode | None = None) -> dict[str, list[str]]:
    if mode is None:
        mode = "pulse" if pulse is not None else "weekly"
    res: dict[str, list[str]] = {"errors": [], "warnings": [], "ok": []}
    for status, path in changes:
        tag = f"{status} {path}"
        if status == "L":
            res["errors"].append(f"{tag} — symlink not allowed")
            continue
        if path in REPORT_PAGES:
            if mode == "weekly":
                res["ok"].append(tag)
            else:
                res["errors"].append(f"{tag} — weekly report page changed during pulse mode")
            continue
        if FONTS_RE.match(path) and ".." not in path.split("/"):
            if mode == "weekly":
                res["ok"].append(tag)
            else:
                res["errors"].append(f"{tag} — font asset changed during pulse mode")
            continue
        if m := DESK_JSON_RE.match(path):
            w = m.group(1)
            if mode != "weekly":
                res["errors"].append(f"{tag} — desk story changed during pulse mode")
            elif week is None or w == week:
                res["ok"].append(tag)
            else:
                res["warnings"].append(f"{tag} — story file of another week")
            continue
        if m := EVIDENCE_JSON_RE.match(path):
            w = m.group(1)
            if mode != "weekly":
                res["errors"].append(f"{tag} — desk evidence changed during pulse mode")
            elif week is None or w == week:
                res["ok"].append(tag)
            else:
                res["warnings"].append(f"{tag} — evidence file of another week")
            continue
        if m := VIDEO_WEEKLY_RE.match(path):
            w = m.group(1)
            if mode != "weekly":
                res["errors"].append(f"{tag} — weekly playlist manifest changed during pulse mode")
            elif week is None or w == week:
                res["ok"].append(tag)
            else:
                res["warnings"].append(f"{tag} — video file of another week")
            continue
        if m := VIDEO_DESK_RE.match(path):
            w, _desk, sub = m.groups()
            if ".." in sub.split("/"):
                res["errors"].append(f"{tag} — invalid path traversal in video desk output")
            elif mode != "weekly":
                res["errors"].append(f"{tag} — desk video asset changed during pulse mode")
            elif week is None or w == week:
                res["ok"].append(tag)
            else:
                res["warnings"].append(f"{tag} — video file of another week")
            continue
        if m := WEEK_RE.match(path):
            w, f = m.groups()
            if mode != "weekly":
                res["errors"].append(f"{tag} — weekly file changed during pulse mode")
            elif f in WEEK_GENERATED:
                if week is None or w == week:
                    res["ok"].append(tag)
                else:
                    res["warnings"].append(f"{tag} — generated file of another week")
            elif f in WEEK_STORY:
                (res["ok"] if w == week else res["warnings"]).append(
                    tag if w == week else f"{tag} — story file of another week")
            else:
                res["errors"].append(f"{tag} — unexpected file in a week folder")
            continue
        if m := PULSE_RE.match(path):
            d, f = m.groups()
            if mode != "pulse":
                res["errors"].append(f"{tag} — pulse file changed during weekly mode")
            elif f not in PULSE_FILES:
                res["errors"].append(f"{tag} — unexpected file in a pulse folder")
            elif f in ("pulse.md", "map.json") and pulse and d != pulse:
                res["warnings"].append(f"{tag} — story file of another pulse")
            elif pulse and d != pulse:
                res["warnings"].append(f"{tag} — pulse file of another date")
            else:
                res["ok"].append(tag)
            continue
        if m := FORECAST_RE.match(path):
            if mode != "weekly":
                res["errors"].append(f"{tag} — forecast file changed during pulse mode")
            else:
                frozen = m.group(1) != "scores.json" and status not in ("??", "A")
                (res["errors"] if frozen else res["ok"]).append(
                    f"{tag} — frozen forecast changed; restore it with git" if frozen else tag)
            continue
        res["errors"].append(f"{tag} — outside the story files (code, config, prompts or docs)")
    return res


def report(week: str | None, pulse: str | None = None, root: Path = ROOT, mode: VerifyMode | None = None) -> int:
    if mode is None:
        mode = "pulse" if pulse is not None else "weekly"
    target = pulse if mode == "pulse" else week
    combined: dict[str, str] = {}
    for status, path in git_changes(root) + ignored_changes(mode, target, root):
        if path not in combined or status == "L":
            combined[path] = status
    changes = [(status, path) for path, status in sorted(combined.items())]
    res = classify(changes, week, pulse, mode=mode)
    for e in res["errors"]:
        print(f"ERROR {e}")
    for w in res["warnings"]:
        print(f"WARN  {w}")
    print(f"verify: {len(res['ok'])} expected change(s), {len(res['warnings'])} warning(s), {len(res['errors'])} error(s)"
          + ("" if not res["errors"] else " — undo the changes listed above (git restore <file>, or delete new files)"))
    return 1 if res["errors"] else 0
