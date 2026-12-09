"""`mr verify`: the lock for interactive runs (e.g. the Antigravity app), where no job runner guards the files.

Lists uncommitted changes (git) and sorts them into:
  - errors: anything outside the story outputs (code, config, prompts, content, tests, workflows…) and any change
    to an already-frozen forecast file;
  - warnings: story-file edits in weeks or pulses other than the one being built;
  - ok: the expected outputs.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WEEK_STORY = {"narrative.md", "watch.json", "threads.json", "map.json", "forecast.json", ".agent_notes.md"}
WEEK_GENERATED = {"snapshot.json", "weekly_closes.csv", "forecast_inputs.json", "dashboard.html", "artifact.html",
                  "artifact_week.html"}
PULSE_FILES = {"pulse.md", "map.json", "snapshot.json", "pulse.html"}
REPORT_PAGES = {"reports/index.html", "reports/archive_artifact.html", "reports/forecasts.html"}
WEEK_RE = re.compile(r"^reports/(\d{4}-W\d{2})/([^/]+)$")
PULSE_RE = re.compile(r"^reports/pulse/(\d{4}-\d{2}-\d{2})/([^/]+)$")
FORECAST_RE = re.compile(r"^forecasts/(\d{4}-\d{2}-\d{2}\.json|scores\.json)$")


def git_changes(root: Path = ROOT) -> list[tuple[str, str]]:
    out = subprocess.run(["git", "status", "--porcelain", "--untracked-files=all"], cwd=root,
                         capture_output=True, text=True, check=True).stdout
    changes = []
    for line in out.splitlines():
        status, path = line[:2].strip(), line[3:].strip().strip('"')
        if " -> " in path:
            path = path.split(" -> ", 1)[1]
        changes.append((status, path))
    return changes


def classify(changes: list[tuple[str, str]], week: str | None, pulse: str | None = None) -> dict[str, list[str]]:
    res: dict[str, list[str]] = {"errors": [], "warnings": [], "ok": []}
    for status, path in changes:
        tag = f"{status} {path}"
        if path in REPORT_PAGES:
            res["ok"].append(tag)
            continue
        if m := WEEK_RE.match(path):
            w, f = m.groups()
            if f in WEEK_GENERATED:
                res["ok"].append(tag)
            elif f in WEEK_STORY:
                (res["ok"] if w == week else res["warnings"]).append(
                    tag if w == week else f"{tag} — story file of another week")
            else:
                res["errors"].append(f"{tag} — unexpected file in a week folder")
            continue
        if m := PULSE_RE.match(path):
            d, f = m.groups()
            if f not in PULSE_FILES:
                res["errors"].append(f"{tag} — unexpected file in a pulse folder")
            elif f in ("pulse.md", "map.json") and pulse and d != pulse:
                res["warnings"].append(f"{tag} — story file of another pulse")
            else:
                res["ok"].append(tag)
            continue
        if m := FORECAST_RE.match(path):
            frozen = m.group(1) != "scores.json" and status not in ("??", "A")
            (res["errors"] if frozen else res["ok"]).append(
                f"{tag} — frozen forecast changed; restore it with git" if frozen else tag)
            continue
        res["errors"].append(f"{tag} — outside the story files (code, config, prompts or docs)")
    return res


def report(week: str | None, pulse: str | None = None, root: Path = ROOT) -> int:
    res = classify(git_changes(root), week, pulse)
    for e in res["errors"]:
        print(f"ERROR {e}")
    for w in res["warnings"]:
        print(f"WARN  {w}")
    print(f"verify: {len(res['ok'])} expected change(s), {len(res['warnings'])} warning(s), {len(res['errors'])} error(s)"
          + ("" if not res["errors"] else " — undo the changes listed above (git restore <file>, or delete new files)"))
    return 1 if res["errors"] else 0
