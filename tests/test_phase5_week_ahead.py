"""Phase 5 tests: outage resilience, FOMC config diff warning, overview validation, facts/packs/pages."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pandas as pd
import pytest
import requests

from market_research import autopilot_runner as ar
from market_research import cli, facts, render, week_ahead
from market_research.video import context_pack

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "src" / "market_research" / "templates"


def test_fetch_week_ahead_survives_all_sources_down(monkeypatch: pytest.MonkeyPatch) -> None:
    def _boom(self, url, **_kw):
        raise requests.ConnectionError(f"down: {url}")

    monkeypatch.setattr(requests.Session, "get", _boom)
    monkeypatch.setenv("FRED_API_KEY", "dummy-never-logged")
    warnings: list[str] = []
    wa, results = cli._fetch_week_ahead(pd.Timestamp("2026-12-25"), warnings)
    assert wa["start"] == "2026-12-28"
    assert wa["end"] == "2027-01-01"
    # Fixed dates still populate even when every remote source is down.
    assert any(ev["kind"] in ("holiday", "turn") for ev in wa["events"])
    assert results == []
    assert any("treasury unavailable" in p for p in wa["problems"])
    assert any("fed unavailable" in p for p in wa["problems"])
    assert any("bea unavailable" in p for p in wa["problems"])
    assert any("fred_dates unavailable" in p for p in wa["problems"])
    assert all("dummy-never-logged" not in w for w in warnings)


def test_fomc_calendar_mismatch_warns(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Resp:
        def __init__(self, text: str = "", data: Any = None, content: bytes = b"") -> None:
            self.text = text
            self._data = data
            self.content = content

        def raise_for_status(self) -> None:
            pass

        def json(self) -> Any:
            return self._data

    fomc_html = """
    <h2>2027 FOMC Meetings</h2>
    <div class="fomc-meeting__month"><strong>January</strong></div>
    <div class="fomc-meeting__date">26-27</div>
    <div class="fomc-meeting__month"><strong>March</strong></div>
    <div class="fomc-meeting__date">17-18*</div>
    """

    def _fake_get(self, url, **_kw):
        if "fomccalendars" in url:
            return _Resp(text=fomc_html)
        raise requests.ConnectionError("unused")

    monkeypatch.setattr(requests.Session, "get", _fake_get)
    monkeypatch.delenv("FRED_API_KEY", raising=False)
    warnings: list[str] = []
    wa, _ = cli._fetch_week_ahead(pd.Timestamp("2027-01-01"), warnings)
    assert any("FOMC calendar mismatch for 2027" in w for w in warnings)
    assert any(ev["kind"] == "fomc" and ev["date_et"] == "2027-01-27" for ev in wa["events"])


def test_validate_overview_refuses_unknown_event_id_and_bad_level(tmp_path: Path) -> None:
    ov_path = tmp_path / "overview.json"
    watch_path = tmp_path / "watch.json"
    watch_path.write_text(json.dumps({"items": [{"key": "spx", "level": 7391.0}]}), encoding="utf-8")
    snap = {
        "instruments": [{"key": "spx", "last": 7431.0, "sma200": 7391.0}],
        "week_ahead": {
            "start": "2026-12-28",
            "end": "2027-01-01",
            "events": [week_ahead.event("data", "Jobs report", pd.Timestamp("2026-12-30").date(), None,
                                        desk="rates", importance=3, source="BLS", url="https://www.bls.gov")],
        },
    }
    valid_id = snap["week_ahead"]["events"][0]["id"]
    base = {
        "week": "2026-W52", "asof": "2026-12-25", "headline": "H", "lede": "L",
        "bullets": ["a", "b", "c"], "why_it_matters": "W",
        "event_owners": {"rates": "rates"}, "desk_angles": {"rates": "angle"},
        "week_ahead": [{"event_id": valid_id, "key": "spx", "level": 7391.0}],
    }
    ov_path.write_text(json.dumps(base), encoding="utf-8")
    assert ar._validate_overview(ov_path, "2026-W52", "2026-12-25", snap, watch_path) == []

    bad = dict(base, week_ahead=[{"event_id": "nonexistent-id"}])
    ov_path.write_text(json.dumps(bad), encoding="utf-8")
    errs = ar._validate_overview(ov_path, "2026-W52", "2026-12-25", snap, watch_path)
    assert any("unknown event_id" in e for e in errs)

    bad_lvl = dict(base, week_ahead=[{"event_id": valid_id, "key": "spx", "level": 5000.0}])
    ov_path.write_text(json.dumps(bad_lvl), encoding="utf-8")
    errs_lvl = ar._validate_overview(ov_path, "2026-W52", "2026-12-25", snap, watch_path)
    assert any("does not match watch.json or snapshot" in e for e in errs_lvl)


def test_week_ahead_in_facts_context_pack_and_templates(tmp_path: Path) -> None:
    ev = week_ahead.event(
        "auction", "10-Year Note auction", pd.Timestamp("2026-12-29").date(), week_ahead.clock("1:00 PM"),
        desk="rates", importance=3, source="TreasuryDirect", url="https://www.treasurydirect.gov/auctions/upcoming/",
    )
    snap = {
        "week": "2026-W52",
        "asof": "2026-12-25",
        "generated_at": "2026-12-26T00:00:00Z",
        "groups": {"order": ["Rates"], "labels": {"Rates": "Rates"}},
        "regime": {"score": 5, "max": 8, "label": "Constructive", "pillars": []},
        "instruments": [
            {"key": "us10y", "label": "10Y Treasury", "group": "Rates", "unit": "yield",
             "last": 5.04, "chg_1w": -6.0, "last_date": "2026-12-24"}
        ],
        "positioning": [],
        "breadth": {},
        "liquidity": {},
        "week_ahead": {"start": "2026-12-28", "end": "2027-01-01", "events": [ev], "problems": []},
        "auction_results": [
            {"date": "2026-12-22", "security": "5-Year Note", "high_yield_pct": 4.52,
             "bid_to_cover": 2.41, "size_bn": 70.0, "indirect_pct": 65.2, "dealer_pct": 12.1}
        ],
    }
    ftxt = facts.facts_text(snap)
    assert "## Week ahead" in ftxt and "10-Year Note auction" in ftxt
    assert "## Last week's Treasury auctions" in ftxt and "5-Year Note" in ftxt

    pack = context_pack.build_context_pack(snap, "rates")
    assert pack["week_ahead"]["events"][0]["id"] == ev["id"]
    assert pack["auction_results"][0]["security"] == "5-Year Note"
    liq_pack = context_pack.build_context_pack(snap, "liquidity")
    assert any("week_ahead" in c for c in liq_pack["caveats"])
    assert not any("No external auction" in c for c in liq_pack["caveats"])

    days = render._group_week_ahead_by_day(snap["week_ahead"])
    assert len(days) == 1 and days[0]["events"][0]["sgt_time"] == "02:00 SGT"

    wdir = tmp_path / "2026-W52"
    (wdir / "desks").mkdir(parents=True)
    desk = {
        "schema_version": "1.0", "desk_id": "rates", "week": "2026-W52", "mode": "active",
        "thesis_headline": "Rates steadied", "deck": "Yields eased.",
        "essay_paragraphs": [{"id": "p1", "text": "Yields drifted lower."}],
        "sources": [{"name": "Treasury", "url": "https://www.treasurydirect.gov"}],
    }
    base_ctx = {
        "by_key": {"us10y": snap["instruments"][0]}, "groups": {}, "positioning": {},
        "available_desks": {"rates"}, "prev_week": None, "next_week": None,
        "liquidity": {}, "ytd_label": "YTD", "ytd_note": "", "sofr_rates": {},
    }
    dctx = render._build_desk_context(wdir, "rates", desk, snap, {}, base_ctx, mode="public", embed_unlisted=False)
    html = render._make_template_env(TEMPLATES).get_template("desk.html.j2").render(**dctx)
    assert "Week Ahead (SGT first)" in html
    assert "02:00 SGT" in html
    assert "https://www.treasurydirect.gov/auctions/upcoming/" in html
    assert "5-Year Note" in html
