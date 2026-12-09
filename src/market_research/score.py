"""`mr score`: measurable quality proxies for a week's story, side by side with a benchmark story.

Proxies, not a verdict: they catch thin research (few sources, few numbers), missing structure and weak
coverage. Judging insight still needs a human read.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import urlparse

from .check import check_week
from .render import parse_chains, parse_timeline, split_sections, word_count

LINK = re.compile(r"\]\((https?://[^)\s]+)\)")
BOLD_NUM = re.compile(r"\*\*[^*]*\d[^*]*\*\*")


def story_metrics(text: str, snapshot: dict, week_dir: Path | None = None) -> dict:
    secs = split_sections(text)
    sec = lambda sid: secs.get(sid, {}).get("raw", "")  # noqa: E731
    links = [u for u in LINK.findall(text) if "vertexaisearch" not in u]
    days = {d["date"] for d in snapshot.get("week_days", [])}
    events = parse_timeline(sec("timeline"))
    tech_bullets = len(re.findall(r"(?m)^\s*[-*]\s+\*\*", sec("tech")))
    dd_links = [u for u in LINK.findall(sec("deepdive")) if "vertexaisearch" not in u]
    m = {
        "Words (total)": word_count(text),
        "Source links": len(links),
        "Distinct source sites": len({urlparse(u).netloc for u in links}),
        "Bolded figures": len(BOLD_NUM.findall(text)),
        "'Read.' interpretations": text.count("Read."),
        "Timeline events (in week)": sum(e["date"] in days for e in events),
        "Transmission chains": len(parse_chains(sec("transmission"))),
        "Tech names with full notes": tech_bullets,
        "Deep dive words": word_count(sec("deepdive")),
        "Deep dive charts": sec("deepdive").count("{{chart:"),
        "Deep dive links": len(dd_links),
        "If/then scenarios": len(re.findall(r"(?im)^\s*[-*]?\s*\**\s*if\b", sec("calendar"))),
        "Charts embedded in story": text.count("{{chart:"),
    }
    if week_dir is not None:
        errors, warnings = check_week(week_dir)
        m["Validator errors"] = len(errors)
        m["Validator warnings"] = len(warnings)
        try:
            watch_data = json.loads((week_dir / "watch.json").read_text(encoding="utf-8"))
            threads_data = json.loads((week_dir / "threads.json").read_text(encoding="utf-8"))
            m["Watch levels"] = len((watch_data.get("items") if isinstance(watch_data, dict) else None) or [])
            m["Threads"] = len((threads_data.get("threads") if isinstance(threads_data, dict) else None) or [])
        except (FileNotFoundError, json.JSONDecodeError):
            pass
    return m


def _benchmark_snapshot(bench_dir: Path, week_dir: Path) -> dict:
    direct = bench_dir / "snapshot.json"
    if direct.exists():
        try:
            return json.loads(direct.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {}
    if match := re.match(r"^(\d{4}-W\d{2})", bench_dir.name):
        sibling = week_dir.parent / match.group(1) / "snapshot.json"
        if sibling.exists():
            try:
                return json.loads(sibling.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                return {}
    return {}


def score_text(week_dir: Path, bench_dir: Path | None) -> str:
    snap_path, nar_path = week_dir / "snapshot.json", week_dir / "narrative.md"
    if not snap_path.exists() or not nar_path.exists():
        raise SystemExit(f"Missing snapshot.json or narrative.md in {week_dir}")
    snap = json.loads(snap_path.read_text(encoding="utf-8"))
    cand = story_metrics(nar_path.read_text(encoding="utf-8"), snap, week_dir)
    rows = [f"Story quality — {week_dir.name}" + (f" vs benchmark {bench_dir.name}" if bench_dir else "")]
    bench = {}
    if bench_dir and (bench_dir / "narrative.md").exists():
        bench_snap = _benchmark_snapshot(bench_dir, week_dir)
        bench = story_metrics((bench_dir / "narrative.md").read_text(encoding="utf-8"), bench_snap)
        for f in ("watch.json", "threads.json"):
            try:
                key = "Watch levels" if f == "watch.json" else "Threads"
                field = "items" if f == "watch.json" else "threads"
                data = json.loads((bench_dir / f).read_text(encoding="utf-8"))
                bench[key] = len((data.get(field) if isinstance(data, dict) else None) or [])
            except (FileNotFoundError, json.JSONDecodeError):
                pass
    width = max(len(k) for k in cand)
    rows.append(f"{'':{width}}  {'this week':>10}  {'benchmark':>10}")
    for k, v in cand.items():
        b = bench.get(k, "")
        flag = ""
        if isinstance(b, int) and b and k not in ("Validator errors", "Validator warnings", "Words (total)"):
            flag = "  ◀ below 70% of benchmark" if v < 0.7 * b else ""
        rows.append(f"{k:{width}}  {v:>10}  {b:>10}{flag}")
    return "\n".join(rows)
