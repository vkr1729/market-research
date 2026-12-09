"""Offline tests for `score.py`: story metrics, benchmark snapshot isolation, and missing-file handling."""

from __future__ import annotations

import json
import shutil

import pytest

from market_research import score


def test_score_text_uses_benchmark_snapshot_and_filters_redirects(tmp_path, sample_w48, sample_bench):
    reports = tmp_path / "reports"
    w49 = reports / "2026-W49"
    shutil.copytree(sample_w48, w49)
    for f in ("narrative.md", "watch.json", "threads.json", "map.json"):
        shutil.copyfile(sample_bench / f, w49 / f)

    # Candidate snapshot has week_days in 2026-W49 (distinct from benchmark 2026-W48 events!)
    snap49 = json.loads((w49 / "snapshot.json").read_text())
    snap49["week_days"] = [{"date": f"2026-12-0{d}", "dow": "Mon", "open": True} for d in range(1, 6)]
    (w49 / "snapshot.json").write_text(json.dumps(snap49))

    # Give benchmark its own snapshot with 2026-11-23..27 week_days and ensure redirect links aren't counted
    bench = tmp_path / "benchmarks" / "2026-W48-opus"
    shutil.copytree(sample_bench, bench)
    shutil.copyfile(sample_w48 / "snapshot.json", bench / "snapshot.json")
    nar_b = (bench / "narrative.md").read_text()
    nar_b = nar_b.replace(
        "([FRED](https://example.org/site15/fred))",
        "([FRED](https://vertexaisearch.cloud.google.com/grounding-api-redirect/XYZ))",
    )
    (bench / "narrative.md").write_text(nar_b)

    txt = score.score_text(w49, bench)
    assert "Story quality — 2026-W49 vs benchmark 2026-W48-opus" in txt

    bm = score.story_metrics(nar_b, json.loads((bench / "snapshot.json").read_text()))
    assert bm["Timeline events (in week)"] == 4
    assert bm["Deep dive links"] == 1  # redirect excluded from deep dive links


def test_score_handles_null_json_fields_and_missing_files(tmp_path, sample_w48, sample_bench):
    w48 = tmp_path / "2026-W48"
    shutil.copytree(sample_w48, w48)
    for f in ("narrative.md", "watch.json", "threads.json", "map.json"):
        shutil.copyfile(sample_bench / f, w48 / f)
    (w48 / "threads.json").write_text('{"week": "2026-W48", "threads": null}')
    (w48 / "watch.json").write_text('{"week": "2026-W48", "items": null}')

    m = score.story_metrics((w48 / "narrative.md").read_text(), json.loads((w48 / "snapshot.json").read_text()), w48)
    assert m["Watch levels"] == 0 and m["Threads"] == 0

    with pytest.raises(SystemExit, match="Missing snapshot.json"):
        score.score_text(tmp_path / "missing", None)
