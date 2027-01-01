"""Phase 6 tests: monthly full cache replacement, history panel rendering, compliance bans, facts/packs."""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from market_research import cli, facts, render
from market_research.video import context_pack, script_check

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "src" / "market_research" / "templates"


def test_monthly_full_download_replaces_cache(tmp_path: Path) -> None:
    from market_research import history_setups

    calls: list[tuple[str, str]] = []
    all_syms = tuple(history_setups.SYMBOLS)

    def _fake_fetch(_insts, start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
        calls.append((start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d")))
        if start.year == 1985:
            idx = pd.to_datetime(["2026-11-20", "2026-12-18"])
            return pd.DataFrame({k: [100.0, 110.0] for k in all_syms}, index=idx)
        idx = pd.to_datetime(["2026-12-24"])
        return pd.DataFrame({k: [112.0] for k in all_syms}, index=idx)

    cache = tmp_path / "history"
    # First run (Dec 2026): full download from 1985.
    df1 = cli._load_history_daily(pd.Timestamp("2026-12-18"), cache, fetcher=_fake_fetch)
    assert calls[-1] == ("1985-01-01", "2026-12-18")
    assert list(df1["spx"]) == [100.0, 110.0]

    # Same month (Dec 2026): incremental 45-day refresh merges onto cache.
    df2 = cli._load_history_daily(pd.Timestamp("2026-12-25"), cache, fetcher=_fake_fetch)
    assert calls[-1][0] != "1985-01-01"
    assert list(df2["spx"]) == [100.0, 110.0, 112.0]

    # Seed stale row to verify monthly full download REPLACES cache completely.
    stale = pd.DataFrame({"spx": [999.0]}, index=pd.to_datetime(["1999-01-01"]))
    stale.to_csv(cache / "yahoo_daily.csv", index_label="date")
    meta = json.loads((cache / "meta.json").read_text(encoding="utf-8"))
    meta["last_full_month"] = "2026-12"
    (cache / "meta.json").write_text(json.dumps(meta), encoding="utf-8")

    # Next month (Jan 2027): full download replaces cached file (1999-01-01 gone!).
    df3 = cli._load_history_daily(pd.Timestamp("2027-01-01"), cache, fetcher=_fake_fetch)
    assert calls[-1] == ("1985-01-01", "2027-01-01")
    assert pd.Timestamp("1999-01-01") not in df3.index
    assert list(df3["spx"]) == [100.0, 110.0]


def test_history_panel_on_desk_page_and_in_facts_pack(tmp_path: Path) -> None:
    item = {
        "id": "state-equities",
        "title": "The S&P 500 is above its 40-week average and VIX is below its 5-year median",
        "outcome": "The S&P 500",
        "state": True,
        "enough": True,
        "n": 10,
        "since": "2010",
        "horizon_weeks": 13,
        "unit": "pct",
        "up": 7,
        "median": 3.2,
        "q1": 1.0,
        "q3": 5.0,
        "worst": -4.1,
        "best": 9.8,
        "base_up_pct": 70,
        "base_median": 2.9,
        "p_value": 1.0,
        "distinct": False,
        "cases": [{"week": f"202{i}-01-03", "move": float(i - 2)} for i in range(10)],
        "text": "Since 2010, 10 earlier points 13 weeks apart looked like this. The S&P 500 was higher 13 weeks later in 7 of them (median +3.2%). Across all weeks it was higher 70% of the time (median +2.9%). That is not clearly different from any other week.",
    }
    snap = {
        "week": "2026-W52",
        "asof": "2026-12-25",
        "generated_at": "2026-12-26T00:00:00Z",
        "groups": {"order": ["Equities"], "labels": {"Equities": "Equities"}},
        "regime": {"score": 5, "max": 8, "label": "Constructive", "pillars": []},
        "instruments": [
            {"key": "spx", "label": "S&P 500", "group": "Equities", "unit": "price",
             "last": 7431.0, "chg_1w": 1.77, "last_date": "2026-12-24"}
        ],
        "positioning": [],
        "breadth": {},
        "liquidity": {},
        "history": {"equities": [item]},
    }
    assert "## Historical context" in facts.facts_text(snap)
    assert context_pack.build_context_pack(snap, "equities")["history"][0]["id"] == "state-equities"

    wdir = tmp_path / "2026-W52"
    (wdir / "desks").mkdir(parents=True)
    desk = {
        "schema_version": "1.0", "desk_id": "equities", "week": "2026-W52", "mode": "active",
        "thesis_headline": "Steady tape", "deck": "Calm week.",
        "essay_paragraphs": [{"id": "p1", "text": "Stocks edged up."}],
        "sources": [{"name": "Yahoo", "url": "https://finance.yahoo.com"}],
    }
    base_ctx = {
        "by_key": {"spx": snap["instruments"][0]}, "groups": {}, "positioning": {},
        "available_desks": {"equities"}, "prev_week": None, "next_week": None,
        "liquidity": {}, "ytd_label": "YTD", "ytd_note": "", "sofr_rates": {},
    }
    ctx = render._build_desk_context(wdir, "equities", desk, snap, {}, base_ctx, mode="public", embed_unlisted=False)
    html = render._make_template_env(TEMPLATES).get_template("desk.html.j2").render(**ctx)
    assert "Has This Happened Before?" in html
    assert "Normal base rate: higher 70% of all weeks" in html
    assert "<svg " in html and "Med +3.2%" in html


def test_history_compliance_bans() -> None:
    bad_desk = {
        "desk_id": "equities",
        "essay_paragraphs": [
            {"id": "p1", "text": "History suggests the S&P 500 will rally into spring."},
            {"id": "p2", "text": "This cycle is on track to repeat 2019."},
        ],
    }
    errs = script_check.check_desk_json_compliance(bad_desk)
    assert any("history predictive phrasing" in e for e in errs)
    assert any("repeat forecast phrasing" in e for e in errs)
