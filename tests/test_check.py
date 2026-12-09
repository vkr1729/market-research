"""Comprehensive unit tests for every error and warning branch in `check.py`."""

from __future__ import annotations

import json
import shutil

import pytest

from market_research.check import check_week


@pytest.fixture()
def wk(tmp_path, sample_w48, sample_bench):
    dst = tmp_path / "2026-W48"
    shutil.copytree(sample_w48, dst, ignore=shutil.ignore_patterns("*.html"))
    for f in ("narrative.md", "watch.json", "threads.json", "map.json"):
        shutil.copyfile(sample_bench / f, dst / f)
    return dst


def test_read_markers_not_double_counted_and_diversification_required(wk):
    nar = wk / "narrative.md"
    text = nar.read_text()
    # Leave only 2 Read. markers -> warning must fire (H-15)
    parts = text.split("**Read.**")
    two_reads = "**Read.**".join(parts[:3]) + "".join(parts[3:])
    two_reads = two_reads.replace("Read.", "Note.")
    two_reads = two_reads.replace("Note.", "Read.", 2)
    nar.write_text(two_reads)
    _, warns = check_week(wk)
    assert any("**Read.**" in w for w in warns)

    # Removing ## Diversification lens must be an ERROR (M-11)
    nar.write_text(text.replace("## Diversification lens", "## Portfolio lens"))
    errs, _ = check_week(wk)
    assert any("missing section for 'diversification'" in e for e in errs)


def test_check_catches_invalid_json_types_bool_levels_and_shortcode_errors(wk):
    nar = wk / "narrative.md"
    base = nar.read_text()
    nar.write_text(
        base.replace("## Timeline\n", "## Timeline\n- **2026-02-31** — Impossible date\n", 1)
        + "\n{{chart:line:ust10,spx:5}}\n{{chart:line:ust10:0}}\n"
    )
    w = json.loads((wk / "watch.json").read_text())
    w["items"][0]["level"] = True  # bool must be rejected!
    w["items"][1]["op"] = "invalid_op"
    (wk / "watch.json").write_text(json.dumps(w))

    t = json.loads((wk / "threads.json").read_text())
    t["threads"][0]["updates"] = "not-a-list"
    (wk / "threads.json").write_text(json.dumps(t))

    errs, _ = check_week(wk)
    joined = "\n".join(errs)
    assert "incompatible units" in joined
    assert "invalid week count" in joined
    assert "invalid ISO date" in joined
    assert "finite number" in joined
    assert "op 'invalid_op'" in joined
    assert "'updates' must be a list" in joined


def test_check_missing_files_word_limits_bold_and_backticks(wk):
    # Word limit > 3100, backticks, > 6% bolded figures, and > 8 numbers in a bullet
    nar = wk / "narrative.md"
    nar.write_text(
        nar.read_text()
        + "\n`ust2`\n"
        + ("- " + " ".join(f"+{i}.1%" for i in range(1, 11)) + "\n")
        + ("**10%** " * 250)
        + ("word " * 2800)
    )
    errs, _ = check_week(wk)
    joined = "\n".join(errs)
    assert "max 3,100" in joined
    assert "code formatting" in joined
    assert "bolded figures" in joined
    assert "more than 8 figures" in joined

    # Missing narrative / watch / map / threads
    for f in ("narrative.md", "watch.json", "map.json", "threads.json"):
        (wk / f).unlink()
    errs, _ = check_week(wk)
    assert len(errs) >= 4
