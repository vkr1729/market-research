"""Tests for phase 1–3 additions: analytics, story parsing, validator, facts, and full render."""

import json
import re
import shutil
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from market_research import analytics as a
from market_research import render
from market_research.check import check_week
from market_research.facts import facts_text

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "src" / "market_research" / "templates"


# ---------------- analytics ----------------
def test_macro_pulse_yoy_and_diff():
    idx = pd.date_range("2023-01-01", periods=36, freq="MS")
    df = pd.DataFrame({"cpi": 100 * 1.003 ** np.arange(36), "pay": np.arange(36) * 100.0 + 1000}, index=idx)
    specs = [{"key": "cpi", "label": "CPI", "transform": "yoy", "digits": 1},
             {"key": "pay", "label": "Payrolls", "transform": "diff", "scale": 1, "digits": 0}]
    rows = {r["key"]: r for r in a.macro_pulse(df, specs, idx[-1])}
    assert rows["cpi"]["last"] == pytest.approx((1.003 ** 12 - 1) * 100, rel=1e-6)
    assert rows["pay"]["last"] == pytest.approx(100.0)
    assert rows["cpi"]["period"] == idx[-1].strftime("%b %Y")


def test_fed_path_hikes_and_weekly_change():
    days = pd.bdate_range("2026-10-01", "2026-11-27")
    fut = pd.DataFrame({"2026-12": 4.00, "2027-03": 4.25}, index=days)
    fut.loc[days > pd.Timestamp("2026-11-20"), "2027-03"] = 4.38
    fp = a.fed_path(fut, 3.875, pd.Timestamp("2026-11-27"))
    assert fp["hikes_priced"] == pytest.approx([0.5, 2.02])
    assert fp["chg_1w_bp"][1] == pytest.approx(13.0)
    assert fp["labels"] == ["Dec 26", "Mar 27"]


def test_evaluate_watch_units_and_ops():
    days = pd.bdate_range("2026-11-16", "2026-11-27")
    daily = pd.DataFrame({"spx": np.linspace(7000, 7600, len(days)), "hy_oas": 3.80}, index=days)
    daily.loc[days[-1], "hy_oas"] = 3.40
    items = [
        {"label": "S&P above 7,500", "key": "spx", "op": "close_above", "level": 7500},
        {"label": "S&P traded below 7,320", "key": "spx", "op": "trade_below", "level": 7320},
        {"label": "HY below 344 bp", "key": "hy_oas", "op": "close_below", "level": 344},
        {"label": "bad op", "key": "spx", "op": "sideways", "level": 1},
    ]
    res = a.evaluate_watch(items, daily, {"spx": "price", "hy_oas": "spread"},
                           pd.Timestamp("2026-11-20"), pd.Timestamp("2026-11-27"))
    assert [r["result"] for r in res] == ["hit", "miss", "hit", "n/a"]
    assert res[2]["close"] == pytest.approx(340.0)  # reported back in bp


def test_watch_distance_display_units():
    by_key = {"spx": {"last": 7300.0}, "ust2": {"last": 4.69}, "hy_oas": {"last": 3.77}}
    units = {"spx": "price", "ust2": "yield", "hy_oas": "spread"}
    out = a.watch_distance([{"key": "spx", "level": 7592}, {"key": "ust2", "level": 4.75},
                            {"key": "hy_oas", "level": 344}], by_key, units)
    assert out[0]["distance"] == pytest.approx(4.0, abs=0.01)
    assert out[1]["distance"] == pytest.approx(6.0)
    assert out[2]["current"] == pytest.approx(377.0) and out[2]["distance"] == pytest.approx(-33.0)


def test_regime_flips():
    hist = [{"statuses": {"A": "caution", "B": "neutral"}}, {"statuses": {"A": "neutral", "B": "neutral"}}]
    assert a.regime_flips(hist) == [{"name": "A", "from": "caution", "to": "neutral"}]
    assert a.regime_flips(hist[:1]) == []


def test_week_days_marks_holiday_closed():
    days = pd.bdate_range("2026-11-16", "2026-11-27").drop(pd.Timestamp("2026-11-26"))
    daily = pd.DataFrame({"spx": np.arange(len(days)) + 100.0}, index=days)
    daily.loc[pd.Timestamp("2026-11-26"), "vix"] = 20.0  # a series that printed on the holiday
    out = {d["dow"]: d for d in a.week_days(daily.sort_index(), pd.Timestamp("2026-11-27"))}
    assert out["Thu"]["open"] is False and "spx" not in out["Thu"]
    assert out["Fri"]["spx"] == pytest.approx((108 / 107 - 1) * 100)


def test_diversification_correlations():
    days = pd.bdate_range("2025-01-01", "2026-11-27")
    rng = np.random.default_rng(7)
    x = 100 * np.cumprod(1 + rng.normal(0, 0.01, len(days)))
    daily = pd.DataFrame({"spx": x, "twin": x * 2, "other": 100 * np.cumprod(1 + rng.normal(0, 0.01, len(days)))},
                         index=days)
    weekly = daily.resample("W-FRI").last()
    dv = a.diversification(daily, weekly, ["spx"], ["spx", "twin", "other"], days[-1], {})
    rows = {r["key"]: r for r in dv["rows"]}
    assert rows["twin"]["corr"]["spx"] == pytest.approx(1.0)
    assert abs(rows["other"]["corr"]["spx"]) < 0.5
    assert rows["spx"]["max_dd_2y"] <= 0


# ---------------- story parsing ----------------
def test_parse_timeline_and_chains():
    tl = "- **2026-11-23** — Huang reinstated: board reverses\n- not dated\n- **2026-11-25** · Hot PCE: 3.3%"
    ev = render.parse_timeline(tl)
    assert [e["date"] for e in ev] == ["2026-11-23", "2026-11-25"]
    assert ev[0]["short"] == "Huang reinstated"
    chains = render.parse_chains("- A → **B** → C\n- no arrow here")
    assert len(chains) == 1 and chains[0][1] == "<strong>B</strong>"


def test_story_expands_shortcodes_and_flags_unknown(sample_w48):
    snap = json.loads((sample_w48 / "snapshot.json").read_text())
    weekly = pd.read_csv(sample_w48 / "weekly_closes.csv", index_col=0, parse_dates=True)
    text = ("## Deep dive: test\n\nIntro.\n\n{{chart:curve|My curve}}\n\n{{chart:rebased:orcl,googl:26}}\n\n"
            "{{chart:nonsense}}\n")
    figs = {"curve": object()}
    story = render.Story(text, snap, weekly, figs)
    html = story.html["deepdive"]
    assert 'data-fig="curve"' in html and "My curve" in html
    assert 'data-fig="sc_rebased_orcl_googl_26"' in html
    assert story.unknown_shortcodes == ["nonsense"]
    assert {"curve", "sc_rebased_orcl_googl_26"} <= story.used


# ---------------- validator, facts, full render ----------------
@pytest.fixture()
def week_copy(tmp_path, sample_w48, sample_bench):
    dst = tmp_path / "2026-W48"
    shutil.copytree(sample_w48, dst, ignore=shutil.ignore_patterns("*.html"))
    for f in ("narrative.md", "watch.json", "threads.json", "map.json"):  # fixed benchmark story, not the live week
        shutil.copyfile(sample_bench / f, dst / f)
    return dst


def test_check_passes_on_w48(week_copy):
    errors, _ = check_week(week_copy)
    assert errors == []


def test_check_catches_common_mistakes(week_copy):
    w = json.loads((week_copy / "watch.json").read_text())
    w["items"][2]["level"] = 3.44            # spread written in % points instead of bp
    w["items"][0]["key"] = "sp500"           # unknown key
    (week_copy / "watch.json").write_text(json.dumps(w))
    t = json.loads((week_copy / "threads.json").read_text())
    t["threads"][0]["status"] = "hot"
    (week_copy / "threads.json").write_text(json.dumps(t))
    nar = (week_copy / "narrative.md").read_text().replace("## Thesis", "## Opening")
    (week_copy / "narrative.md").write_text(nar + "\n{{chart:bogus}}\n")
    errors, _ = check_week(week_copy)
    joined = "\n".join(errors)
    for needle in ("spreads are written in bp", "unknown key 'sp500'", "status 'hot'", "'thesis'", "chart:bogus"):
        assert needle in joined, needle


def test_facts_text_has_key_sections(sample_w48):
    txt = facts_text(json.loads((sample_w48 / "snapshot.json").read_text()))
    for needle in ("[spx]", "[nifty]", "## Regime", "## Fed path", "## Macro pulse", "## Positioning",
                   "## Diversification lens", "## Day by day"):
        assert needle in txt


def test_render_week_and_index(week_copy):
    out = render.render_week(week_copy, TEMPLATES, ROOT / "content" / "playbook.md")
    names = {p.name for p in out}
    assert names == {"dashboard.html", "artifact.html", "artifact_week.html"}
    dash = (week_copy / "dashboard.html").read_text()
    art = (week_copy / "artifact.html").read_text()
    assert dash.startswith("<!doctype html>") and not art.lstrip().startswith("<!doctype")
    assert "Equities advanced on semiconductor strength" in dash and 'href="../index.html"' in dash
    assert 'href="archive.html"' in art and "<body" not in art
    assert "Capital-deployment playbook" in dash and "window.MR_LOCAL" in dash
    idx = render.render_index(week_copy.parent, TEMPLATES)
    assert (week_copy.parent / "index.html").read_text().count("2026-W48") >= 1
    assert {p.name for p in idx} == {"index.html", "archive_artifact.html"}


def test_timeline_folds_nested_points():
    tl = "- **2026-11-23** — Huang reinstated: board reverses. The same day:\n  - Nvidia +31%.\n  - TSMC best day since 2008.\n- **2026-11-24** — Quiet"
    ev = render.parse_timeline(tl)
    assert len(ev) == 2 and "Nvidia +31%" in ev[0]["html"] and "TSMC" in ev[0]["html"]


def test_check_requires_publisher_links(week_copy):
    nar = week_copy / "narrative.md"
    text = re.sub(r"\]\(https?://[^)]+\)", "](https://vertexaisearch.cloud.google.com/grounding-api-redirect/X)",
                  nar.read_text())
    nar.write_text(text)
    errors, _ = check_week(week_copy)
    assert any("grounding redirects" in e for e in errors) and any("source links" in e for e in errors)


def test_coverage_flags_missing_big_mover(week_copy):
    nar = week_copy / "narrative.md"
    text = nar.read_text()
    tech_start = text.index("## Top tech stocks")
    tech_end = text.index("## Sectors at an inflection")
    nar.write_text(text[:tech_start] + text[tech_start:tech_end].replace("Nvidia", "A chipmaker")
                   .replace("NVDA", "chips") + text[tech_end:])
    errors, _ = check_week(week_copy)
    assert any("big movers" in e and "Nvidia" in e for e in errors)


def test_html_sanitization_sri_and_dom_xss_guards(week_copy):
    dirty = '## Thesis\n\n<script>alert(1)</script><img src=x onerror=alert(2)> [bad](javascript:alert(3)) [good](https://example.org/ok)\n'
    assert "<script>" not in render.md_html(dirty)
    assert "onerror" not in render.md_html(dirty)
    assert "javascript:" not in render.md_inline(dirty)
    assert "https://example.org/ok" in render.md_inline(dirty)

    render.render_week(week_copy, TEMPLATES, ROOT / "content" / "playbook.md")
    dash = (week_copy / "dashboard.html").read_text()
    assert 'integrity="sha384-' in dash and 'crossorigin="anonymous"' in dash
    assert "banner.innerHTML" not in dash and "status.innerHTML" not in dash
    assert "Math.nan" not in render.fmt_level({"last": float("nan"), "unit": "price"})
    assert render.fmt_level({"last": float("nan"), "unit": "price"}) == "–"
    assert render.trend_tag({"vs_50d": float("nan"), "vs_200d": 1.0}) == "–"
