"""Offline tests for liquidity plumbing, NY Fed SRF parsing, Gold Macro Benchmark, pulse flags, and rendering."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from market_research import charts, check, liquidity, pulse, render, sources


def test_nyfed_srf_parsing_filters_schema_shift_and_html():
    payload = {
        "repo": {
            "operations": [
                # Valid 2026 AM + PM Full Allotment ops (percentOfferingRate) -> sum to $34.01B
                {
                    "operationDate": "2026-12-01", "operationType": "Repo", "term": "Overnight",
                    "releaseTime": "08:15", "operationLimit": None, "note": "<p>Morning <b>SRF</b></p>",
                    "totalAmtAccepted": 10_010_000_000,
                    "details": [{"securityType": "Treasury", "amtAccepted": 10_010_000_000, "percentOfferingRate": 4.25}],
                },
                {
                    "operationDate": "2026-12-01", "operationType": "Repo", "term": "Overnight",
                    "releaseTime": "13:29", "operationLimit": None, "note": "",
                    "totalAmtAccepted": 24_000_000_000,
                    "details": [
                        {"securityType": "Treasury", "amtAccepted": 20_000_000_000, "percentOfferingRate": 4.25},
                        {"securityType": "Mortgage-Backed", "amtAccepted": 4_000_000_000, "percentOfferingRate": 4.25},
                    ],
                },
                # Valid $0 day (must be preserved as 0.0, not dropped)
                {
                    "operationDate": "2026-12-02", "operationType": "Repo", "term": "Overnight",
                    "releaseTime": "13:30", "operationLimit": None, "note": "",
                    "totalAmtAccepted": 0,
                    "details": [{"securityType": "Treasury", "amtAccepted": 0, "percentOfferingRate": 4.25}],
                },
                # Pre-2025-12-11 schema uses minimumBidRate only
                {
                    "operationDate": "2025-11-28", "operationType": "Repo", "term": "Overnight",
                    "releaseTime": "13:30", "operationLimit": 500_000_000_000, "note": "",
                    "totalAmtAccepted": 2_500_000_000,
                    "details": [{"securityType": "Agency", "amtAccepted": 2_500_000_000, "minimumBidRate": 4.0}],
                },
                # Early 2021 SRF omitted releaseTime & operationLimit
                {
                    "operationDate": "2021-08-10", "operationType": "Repo", "term": "Overnight",
                    "releaseTime": None, "operationLimit": None, "note": "",
                    "totalAmtAccepted": 0, "details": [],
                },
                # Excluded: Reverse Repo, Term, SVE HTML note, SVE small limit w/ empty note, bad hour
                {
                    "operationDate": "2026-12-03", "operationType": "Reverse Repo", "term": "Overnight",
                    "releaseTime": "13:15", "operationLimit": None, "note": "", "totalAmtAccepted": 50_000_000_000,
                },
                {
                    "operationDate": "2026-10-20", "operationType": "Repo", "term": "Term",
                    "releaseTime": "13:30", "operationLimit": 100_000_000, "note": "", "totalAmtAccepted": 100_000_000,
                },
                {
                    "operationDate": "2026-05-27", "operationType": "Repo", "term": "Overnight",
                    "releaseTime": "08:15", "operationLimit": None, "note": "<p>Small value exercise</p>", "totalAmtAccepted": 56_000_000,
                },
                {
                    "operationDate": "2023-05-23", "operationType": "Repo", "term": "Overnight",
                    "releaseTime": "13:30", "operationLimit": 100_000_000, "note": "", "totalAmtAccepted": 100_000_000,
                },
                {
                    "operationDate": "2026-12-04", "operationType": "Repo", "term": "Overnight",
                    "releaseTime": "11:00", "operationLimit": None, "note": "", "totalAmtAccepted": 9_000_000_000,
                },
            ]
        }
    }
    df = sources.parse_nyfed_srf(payload)
    assert list(df.index.strftime("%Y-%m-%d")) == ["2021-08-10", "2025-11-28", "2026-12-01", "2026-12-02"]
    assert df.loc[pd.Timestamp("2026-12-01"), "accepted_b"] == pytest.approx(34.01)
    assert df.loc[pd.Timestamp("2026-12-01"), "treasury_b"] == pytest.approx(30.01)
    assert df.loc[pd.Timestamp("2026-12-01"), "mbs_b"] == pytest.approx(4.0)
    assert df.loc[pd.Timestamp("2026-12-02"), "accepted_b"] == 0.0
    assert df.loc[pd.Timestamp("2025-11-28"), "offering_rate"] == 4.0
    assert df.loc[pd.Timestamp("2025-11-28"), "agency_b"] == pytest.approx(2.5)


def test_stream_json_blocks_redirects_and_oversize(monkeypatch):
    captured = {}

    class _Resp:
        def __init__(self, code, chunks):
            self.status_code = code
            self._chunks = chunks
            self.closed = False

        def raise_for_status(self):
            pass

        def iter_content(self, chunk_size=65536):
            yield from self._chunks

        def close(self):
            self.closed = True

    class _Sess:
        def __init__(self, resp):
            self._resp = resp

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url, params=None, timeout=None, allow_redirects=None, stream=None):
            captured["allow_redirects"] = allow_redirects
            return self._resp

    monkeypatch.setattr(sources, "_session", lambda **kw: _Sess(_Resp(302, [])))
    with pytest.raises(RuntimeError, match="redirect"):
        sources._stream_json("https://markets.newyorkfed.org/api/test")
    assert captured["allow_redirects"] is False

    monkeypatch.setattr(sources, "_session", lambda **kw: _Sess(_Resp(200, [b"x" * 200])))
    with pytest.raises(RuntimeError, match="exceeded"):
        sources._stream_json("https://markets.newyorkfed.org/api/test", max_bytes=100)


def test_missing_key_in_optional_fred_helpers_raises_runtime_error(monkeypatch):
    monkeypatch.delenv("FRED_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="FRED_API_KEY"):
        sources.fetch_fred_liquidity(pd.Timestamp("2024-01-01"), pd.Timestamp("2026-12-18"))
    with pytest.raises(RuntimeError, match="FRED_API_KEY"):
        sources.fetch_iorb_optional(pd.Timestamp("2026-11-01"), pd.Timestamp("2026-12-18"))
    with pytest.raises(RuntimeError, match="FRED_API_KEY"):
        sources.fetch_rponttld_fallback(pd.Timestamp("2026-11-01"), pd.Timestamp("2026-12-18"))


def test_turn_tag_and_release_lag_gates():
    assert liquidity.turn_tag(pd.Timestamp("2026-12-31")) == "year-end turn"
    assert liquidity.turn_tag(pd.Timestamp("2021-12-31")) == "year-end turn"
    assert liquidity.turn_tag(pd.Timestamp("2027-12-31")) == "year-end turn"
    assert liquidity.turn_tag(pd.Timestamp("2026-01-02")) == "year-end turn"
    assert liquidity.turn_tag(pd.Timestamp("2026-11-30")) == "month-end turn"
    assert liquidity.turn_tag(pd.Timestamp("2026-12-01")) == "month-end turn"
    assert liquidity.turn_tag(pd.Timestamp("2026-03-31")) == "quarter-end turn"
    assert liquidity.turn_tag(pd.Timestamp("2026-04-01")) == "quarter-end turn"
    assert liquidity.turn_tag(pd.Timestamp("2026-06-15")) == "tax/settlement"
    assert liquidity.turn_tag(pd.Timestamp("2026-12-09")) is None

    assert liquidity.last_h41_wednesday(pd.Timestamp("2026-12-23")) == pd.Timestamp("2026-12-16")
    assert liquidity.last_h41_wednesday(pd.Timestamp("2026-12-24"), h41_released_today=True) == pd.Timestamp("2026-12-23")
    assert liquidity.last_h41_wednesday(pd.Timestamp("2026-12-24"), h41_released_today=False) == pd.Timestamp("2026-12-16")
    assert liquidity.last_h41_wednesday(pd.Timestamp("2026-11-26")) == pd.Timestamp("2026-11-18")  # Thanksgiving Thu
    assert liquidity.last_h41_wednesday(pd.Timestamp("2026-11-27")) == pd.Timestamp("2026-11-25")  # Fri release
    assert liquidity.last_h41_wednesday(pd.Timestamp("2025-06-19")) == pd.Timestamp("2025-06-11")  # Juneteenth Thu
    assert liquidity.last_h41_wednesday(pd.Timestamp("2026-12-18")) == pd.Timestamp("2026-12-16")
    assert liquidity.gdp_cutoff(pd.Timestamp("2026-12-18")) == pd.Timestamp("2026-08-15")
    assert liquidity.cpi_cutoff(pd.Timestamp("2026-12-18")) == pd.Timestamp("2026-11-03")


def test_liquidity_units_quorum_pace_and_curve_precedence():
    asof = pd.Timestamp("2026-12-18")
    weds = pd.date_range("2025-12-03", "2026-12-16", freq="W-WED")
    n = len(weds)
    fred_liq = pd.DataFrame(
        {
            "wresbal": np.linspace(3_100_000, 2_700_000, n),  # $M declining -> 10.33% to 9.00%
            "walcl": 6_800_000.0,
            "wdtgal": 800_000.0,
            "wlrral": 200_000.0,
        },
        index=weds,
    )
    gdp_idx = pd.to_datetime(["2025-07-01", "2025-10-01", "2026-01-01", "2026-04-01", "2026-07-01", "2026-10-01"])
    gdp_s = pd.Series([29500.0, 29700.0, 29800.0, 29900.0, 30000.0, 99999.0], index=gdp_idx)  # Q4 unreleased -> gated out
    fred_liq = fred_liq.join(gdp_s.rename("gdp"), how="outer")

    bdays = pd.bdate_range("2026-12-01", "2026-12-18")
    sofr = pd.Series(4.15, index=bdays)
    iorb = pd.Series(4.14, index=bdays)
    # Add mismatched IORB-only date simulating FOMC move before SOFR T+1 prints -> must be ignored
    iorb.loc[pd.Timestamp("2026-12-21")] = 4.40
    fred_liq = fred_liq.join(pd.DataFrame({"sofr": sofr, "iorb": iorb}), how="outer")

    srf = pd.DataFrame({"accepted_b": [0.0] * len(bdays)}, index=bdays)
    srf.loc[pd.Timestamp("2026-12-01"), "accepted_b"] = 34.0  # month-end turn spike

    daily = pd.DataFrame({"ust10": 4.20, "ust2": 4.35}, index=pd.bdate_range("2026-08-01", "2026-12-18"))
    # Inverted AND bull steepening (2y fell more than 10y over 3M)
    daily.loc[daily.index < "2026-10-01", "ust2"] = 4.70
    daily.loc[daily.index < "2026-10-01", "ust10"] = 4.30

    liq = liquidity.build_liquidity(fred_liq, srf, daily, asof, srf_source="nyfed")
    assert liq["available"] == 4
    by_n = {s["name"]: s for s in liq["signals"]}
    # Reserves/GDP uses 30,000B (Q3), NOT unreleased 99,999B (Q4)
    assert by_n["Reserves / GDP"]["pct"] == pytest.approx(9.0, abs=0.02)
    assert by_n["Reserves / GDP"]["pace_bucket"] in ("< 6 mo", "6–12 mo", "> 12 mo")
    # Net Liquidity = (6.8 - 0.8 - 0.2) = $5.80T
    assert by_n["Fed Net Liquidity"]["level_t"] == pytest.approx(5.80, abs=0.001)
    # Dec 1 turn spike excluded from SRF scoring
    assert by_n["SRF usage"]["status"] == "supportive"
    # SOFR - IORB = +1 bp (ignores Dec 21 mismatch)
    assert by_n["SOFR − IORB"]["scored_bp"] == pytest.approx(1.0)
    # Inverted precedence enforced
    assert liq["curve_regime"]["inverted"] is True
    assert liq["curve_regime"]["label"].startswith("Inverted · ")
    assert "Bull steepening" in liq["curve_regime"]["label"]

    # Quorum n < 3 -> Incomplete (never Mixed 0)
    liq_sparse = liquidity.build_liquidity(fred_liq[["sofr", "iorb"]], None, daily, asof, srf_source="unavailable")
    assert liq_sparse["score"] is None and liq_sparse["label"] == "Incomplete" and liq_sparse["available"] == 1


def test_gold_benchmark_zero_lookahead_and_inr():
    idx = pd.bdate_range("2010-01-01", "2026-12-18")
    rng = np.random.default_rng(7)
    dxy = pd.Series(90 * np.exp(np.cumsum(rng.normal(0.0, 0.003, len(idx)))), index=idx)
    real10 = pd.Series(0.5 + np.cumsum(rng.normal(0.0, 0.015, len(idx))), index=idx)
    cpi_idx = pd.date_range("2009-10-01", "2026-11-01", freq="MS")
    cpi = pd.Series(215 * (1.002 ** np.arange(len(cpi_idx))), index=cpi_idx)
    gold = pd.Series(1500 * (dxy / 90) ** -1.1 * np.exp(-0.15 * real10 + rng.normal(0, 0.02, len(idx))), index=idx)
    fx = pd.Series(80.0, index=idx)
    fx.iloc[-1] = 84.0  # +5% USD/INR move
    gold_alt = gold.copy()
    gold_alt.loc[gold_alt.index > "2021-12-31"] *= 2.0

    r1 = liquidity.build_gold_benchmark(gold, dxy, real10, cpi, pd.Timestamp("2026-12-18"), usdinr_daily=fx)
    r2 = liquidity.build_gold_benchmark(gold_alt, dxy, real10, cpi, pd.Timestamp("2026-12-18"), usdinr_daily=fx)
    assert r1 is not None and r2 is not None
    assert r1["level_fit"]["coefs"] == r2["level_fit"]["coefs"]
    assert r1["chg26w_fit"]["coefs"] == r2["chg26w_fit"]["coefs"]
    assert r1["chg26w_fit"]["oos_rmse_pct"] is not None and r1["chg26w_fit"]["oos_rmse_pct"] >= 0
    cser = r1["chg26w_fit"]["series"]
    assert cser["dates"][-1] == r1["asof"]
    assert cser["actual_pct"][-1] == pytest.approx(r1["chg26w_fit"]["actual_26w_pct"], abs=0.01)
    assert cser["pred_pct"][-1] == pytest.approx(r1["chg26w_fit"]["pred_26w_pct"], abs=0.01)
    f_chg = charts.gold_fv(r1)
    f_lvl = charts.gold_fv_level(r1)
    assert f_chg is not None and f_chg.layout.yaxis.title.text == "6-month real-gold move, %"
    assert f_lvl is not None and f_lvl.layout.yaxis.title.text == "Constant latest-$ per oz"
    assert r1["gold_inr"]["inr_1w"] > r1["gold_inr"]["usd_1w"]
    assert "Pre-2022 Macro Benchmark" in r1["model"]


def test_pulse_cash_crunch_dxy_named_and_check_guards(tmp_path):
    rows = {
        "gold": {"chg_wtd": -3.5, "z_wtd": -2.2},
        "spx": {"chg_wtd": -2.8},
        "hy_oas": {"chg_wtd": 12.0},
        "vix": {"last": 28.0},
        "vix3m": {"last": 25.0},
        "real10": {"chg_wtd": 14.0},
        "dxy": {"chg_wtd": 1.2},
    }
    lc = {"sofr_iorb_median_bp": 8.0, "srf_ex_turn_b": 15.0}
    divs = pulse.divergences(rows, lc)
    cc = [d for d in divs if d["rule"] == "cash_crunch"]
    assert len(cc) == 1
    assert "rate shock overlap" in cc[0]["evidence"]
    assert pulse.prio(cc[0], {"spx"})[0] == -1

    # Merged real10 + DXY when gold jumps strongly
    rows_up = {"gold": {"chg_wtd": 3.0, "z_wtd": 2.0}, "real10": {"chg_wtd": 10.0}, "dxy": {"chg_wtd": 1.5}}
    divs_up = pulse.divergences(rows_up)
    assert any(d["label"] == "Gold vs real yields & DXY" for d in divs_up)

    # Pulse template dark-mode yaxis2 fix
    tpl = (Path(__file__).resolve().parents[1] / "src/market_research/templates/pulse.html.j2").read_text()
    assert "/^[xy]axis\\d*$/" in tpl

    # XSS escaping via charts.to_json
    import plotly.graph_objects as go
    fig = go.Figure(go.Scatter(x=["2026-12-01"], y=[1], text=["<script>alert(1)</script>&x"]))
    raw = charts.to_json(fig)
    assert "<script>" not in raw and "\\u003cscript\\u003e" in raw


def test_check_backing_field_and_legacy_render(tmp_path, sample_w48, sample_bench):
    wdir = tmp_path / "2026-W48"
    shutil.copytree(sample_w48, wdir)
    for f in ("narrative.md", "watch.json", "threads.json", "map.json"):
        shutil.copyfile(sample_bench / f, wdir / f)

    # Legacy snapshot renders cleanly without liquidity/gold_fv
    tpl_dir = Path(__file__).resolve().parents[1] / "src/market_research/templates"
    outs = render.render_week(wdir, tpl_dir)
    html_txt = outs[0].read_text()
    assert "Liquidity &amp; funding plumbing" not in html_txt

    # Shortcode referencing missing liquidity or gold_fv fails mr check
    nar = wdir / "narrative.md"
    orig_nar = nar.read_text()
    nar.write_text(orig_nar + "\n{{chart:funding}}\n{{chart:gold_fv_level}}\n")
    errs, _ = check.check_week(wdir)
    assert any("funding" in e and "missing" in e for e in errs)
    assert any("gold_fv_level" in e and "missing" in e for e in errs)

    # _known_numbers picks up liquidity/gold_fv percentages, and gold_fv requires chg26w_fit.series
    snap = json.loads((wdir / "snapshot.json").read_text())
    snap["liquidity"] = {"known_pcts": ["+3.45"]}
    snap["gold_fv"] = {"known_pcts": ["-12.34"]}
    known = check._known_numbers(snap)
    assert "+3.45" in known and "-12.34" in known
    (wdir / "snapshot.json").write_text(json.dumps(snap))
    nar.write_text(orig_nar + "\n{{chart:gold_fv}}\n")
    errs, _ = check.check_week(wdir)
    assert any("chg26w_fit.series" in e for e in errs)


def test_populated_render_all_6_charts_and_public_isolation(tmp_path, sample_w48, sample_bench):
    wdir = tmp_path / "2026-W48"
    shutil.copytree(sample_w48, wdir)
    for f in ("narrative.md", "watch.json", "threads.json", "map.json"):
        shutil.copyfile(sample_bench / f, wdir / f)

    idx = pd.bdate_range("2010-01-01", "2026-11-27")
    weds = pd.date_range("2022-01-05", "2026-11-25", freq="W-WED")
    fred_liq = pd.DataFrame(
        {"wresbal": 3_000_000.0, "walcl": 6_800_000.0, "wdtgal": 700_000.0, "wlrral": 200_000.0},
        index=weds,
    ).join(
        pd.Series(np.linspace(24000, 30000, 20), index=pd.date_range("2021-10-01", periods=20, freq="QS")).rename("gdp"),
        how="outer",
    ).join(
        pd.DataFrame({"sofr": 4.15, "iorb": 4.14}, index=idx[-100:]),
        how="outer",
    )
    srf = pd.DataFrame({"accepted_b": [0.0] * 30, "offering_rate": [4.25] * 30}, index=idx[-30:])
    daily = pd.DataFrame({"ust10": 4.20, "ust2": 4.00}, index=idx[-200:])
    rng = np.random.default_rng(1)
    dxy = pd.Series(95 * np.exp(np.cumsum(rng.normal(0, 0.002, len(idx)))), index=idx)
    r10 = pd.Series(0.5 + np.cumsum(rng.normal(0, 0.01, len(idx))), index=idx)
    cpi = pd.Series(220 * (1.002 ** np.arange(204)), index=pd.date_range("2009-10-01", periods=204, freq="MS"))
    gold = pd.Series(1600 * (dxy / 95) ** -1.0 * np.exp(-0.12 * r10), index=idx)

    snap = json.loads((wdir / "snapshot.json").read_text())
    snap["liquidity"] = liquidity.build_liquidity(fred_liq, srf, daily, pd.Timestamp("2026-11-27"))
    snap["gold_fv"] = liquidity.build_gold_benchmark(gold, dxy, r10, cpi, pd.Timestamp("2026-11-27"), usdinr_daily=pd.Series(84.0, index=idx))
    (wdir / "snapshot.json").write_text(json.dumps(snap))

    tpl_dir = Path(__file__).resolve().parents[1] / "src/market_research/templates"
    outs = render.render_week(wdir, tpl_dir)
    dash_html = outs[0].read_text()
    for cid in ("funding", "reserves_gdp", "net_liquidity", "curve_2s10s", "gold_fv", "gold_fv_level", "gold_dxy"):
        assert f'id="fig-{cid}"' in dash_html
    pack_tag = '<details class="chart-pack" id="chart-pack">'
    assert pack_tag in dash_html
    pack_html = dash_html.split(pack_tag, 1)[1].split("</details>", 1)[0]
    for cid in ("gold_fv", "gold_fv_level", "gold_dxy"):
        assert f'data-fig="{cid}"' in pack_html
    assert pack_html.index('data-fig="gold_fv_level"') < pack_html.index('data-fig="gold_dxy"')
    assert "Liquidity &amp; Funding" in pack_html
    assert "Pre-2022" in pack_html
    assert "Mid-week pulse" not in outs[1].read_text()


def test_readability_warnings_soft_and_targeted():
    prose = (
        "## Thesis\n"
        "A short thesis keeps the takeaway crystal clear.\n\n"
        "## Macro & the Fed\n"
        "SOFR moved up sharply alongside OAS and CDS without any explanation anywhere in the opening sentence, "
        "and furthermore the entire discussion stretched far beyond thirty-two words with extra clauses piled on top of one another.\n"
        "- Dense aside bullet (a) (b) (c).\n"
        "This paragraph packs $1,000 and $2,000 and $3,000 and $4,000 and $5,000 and $6,000 and $7,000 and "
        "$8,000 and $9,000 and $10,000 and $11,000 and $12,000 and $13,000.\n"
    )
    warns = check.readability_warnings(prose)
    joined = " | ".join(warns)
    assert "Average sentence" in joined
    assert "exceed 32 words" in joined
    assert "parenthetical" in joined
    assert "12 figures" in joined
    assert "Define unusual term" not in joined

    clean = (
        "## Macro & the Fed\n"
        "Stocks rose while bond yields climbed. "
        "High-yield OAS (extra yield corporate bonds pay over Treasuries) tightened slightly. "
        "Overnight banks stayed calm.\n"
    )
    assert check.readability_warnings(clean) == []


def test_twist_curve_and_gdp_band_without_wresbal():
    asof = pd.Timestamp("2026-12-18")
    idx = pd.bdate_range("2026-08-01", "2026-12-18")
    twist_steep = pd.DataFrame({"ust10": 4.45, "ust2": 3.90}, index=idx)
    twist_steep.loc[twist_steep.index < "2026-10-01", ["ust10", "ust2"]] = [4.30, 4.00]
    cr_s = liquidity.curve_regime(twist_steep, asof)
    assert cr_s is not None and cr_s["shape"] == "Twist steepening"

    twist_flat = pd.DataFrame({"ust10": 4.15, "ust2": 4.10}, index=idx)
    twist_flat.loc[twist_flat.index < "2026-10-01", ["ust10", "ust2"]] = [4.30, 4.00]
    cr_f = liquidity.curve_regime(twist_flat, asof)
    assert cr_f is not None and cr_f["shape"] == "Twist flattening"

    # Drop wresbal: Net Liquidity must still derive its ±0.5% band from lagged GDP (not $150B fallback)
    weds = pd.date_range("2025-12-03", "2026-12-16", freq="W-WED")
    fred_liq = pd.DataFrame({"walcl": 6_800_000.0, "wdtgal": 800_000.0, "wlrral": 200_000.0}, index=weds)
    gdp = pd.Series([28000.0, 29000.0, 32000.0], index=pd.to_datetime(["2026-01-01", "2026-04-01", "2026-07-01"]))
    fred_liq = fred_liq.join(gdp.rename("gdp"), how="outer")
    liq = liquidity.build_liquidity(fred_liq, None, twist_steep, asof, srf_source="unavailable")
    by_n = {s["name"]: s for s in liq["signals"]}
    assert by_n["Fed Net Liquidity"]["band_b"] == pytest.approx(32000.0 * 0.005)
    assert liq["missing"] == ["SOFR − IORB", "SRF usage", "Reserves / GDP"]


def test_gold_date_index_simple_rmse_pure_oos_and_gap_safety():
    idx = pd.bdate_range("2010-01-01", "2026-12-18", name="Date")
    rng = np.random.default_rng(11)
    dxy = pd.Series(92 * np.exp(np.cumsum(rng.normal(0.0, 0.002, len(idx)))), index=idx, name="dxy")
    r10 = pd.Series(0.4 + np.cumsum(rng.normal(0.0, 0.012, len(idx))), index=idx, name="real10")
    cpi = pd.Series(220 * (1.002 ** np.arange(205)), index=pd.date_range("2009-10-01", periods=205, freq="MS"))
    gold = pd.Series(1500 * (dxy / 92) ** -1.0 * np.exp(-0.14 * r10 + rng.normal(0, 0.015, len(idx))), index=idx, name="gold")
    fx = pd.Series(83.0, index=idx)
    fx.iloc[-1] = 85.0

    # All 3 inputs have index.name == "Date" -> must not raise KeyError
    base = liquidity.build_gold_benchmark(gold, dxy, r10, cpi, pd.Timestamp("2026-12-18"), usdinr_daily=fx)
    assert base is not None
    # latest CPI aligned with merged row -> real == nominal
    assert base["level_fit"]["current_actual_real"] == pytest.approx(base["level_fit"]["current_actual"], rel=1e-9)
    assert "central-bank buying" in base["caveat"]
    assert f"{base['gold_inr']['usd_1w']:+.2f}" in base["known_pcts"]
    assert f"{base['gold_inr']['usd_ytd']:+.2f}" in base["known_pcts"]

    # Pure OOS gate: oos_rmse_pct must match manual simple-% RMSE on dates > TRAIN_END + 26w (2022-07-01), NOT > 2021-12-31
    gold_early = gold.copy()
    gold_early.loc[(gold_early.index > "2022-01-01") & (gold_early.index <= "2022-06-24")] *= 1.5
    shocked = liquidity.build_gold_benchmark(gold_early, dxy, r10, cpi, pd.Timestamp("2026-12-18"))
    assert shocked is not None
    cs = shocked["chg26w_fit"]["series"]
    cutoff_oos = (liquidity.TRAIN_END + pd.Timedelta(weeks=26)).strftime("%Y-%m-%d")
    pure_errs = [a - p for dt, a, p in zip(cs["dates"], cs["actual_pct"], cs["pred_pct"]) if dt > cutoff_oos]
    incl_early_errs = [a - p for dt, a, p in zip(cs["dates"], cs["actual_pct"], cs["pred_pct"]) if dt > "2021-12-31"]
    assert shocked["chg26w_fit"]["oos_rmse_pct"] == pytest.approx(float(np.sqrt(np.mean(np.square(pure_errs)))), abs=0.05)
    assert abs(shocked["chg26w_fit"]["oos_rmse_pct"] - float(np.sqrt(np.mean(np.square(incl_early_errs))))) > 2.0

    # Simple-% RMSE check on level_fit
    s = base["series"]
    post = [(a / b - 1.0) * 100.0 for dt, a, b in zip(s["dates"], s["actual"], s["benchmark"]) if dt > "2021-12-31"]
    assert base["level_fit"]["oos_rmse_pct"] == pytest.approx(float(np.sqrt(np.mean(np.square(post)))), abs=0.2)

    # Gap safety: dropping the Friday 26w prior excludes the final week instead of widening the span
    gold_gap = gold.drop(gold.loc["2026-06-15":"2026-06-19"].index)
    gapped = liquidity.build_gold_benchmark(gold_gap, dxy, r10, cpi, pd.Timestamp("2026-12-18"))
    assert gapped is not None
    assert gapped["chg26w_fit"]["series"]["dates"][-1] != "2026-12-18"


def test_single_series_funding_check_dates_none_render_and_public_site(tmp_path, sample_w48, sample_bench):
    from market_research import facts

    # Single-series funding() returns single-row figure (no yaxis2)
    f_si = charts.funding({"series": {"sofr_iorb": {"dates": ["2026-12-01"], "values": [1.5], "turns": ["month-end turn"]}}})
    f_srf = charts.funding({"series": {"srf": {"dates": ["2026-12-01"], "accepted_b": [2.0], "turns": [None]}}})
    assert f_si is not None and "yaxis2" not in f_si.to_plotly_json()["layout"]
    assert f_srf is not None and "yaxis2" not in f_srf.to_plotly_json()["layout"]
    assert charts.gold_dxy({"series": {"dates": ["2026-12-01"], "actual": [2000], "dxy": [100]}}).layout.yaxis.title.text == "Constant latest-$ per oz"

    # Set up temp reports tree for check / render / public_site checks
    reports = tmp_path / "reports"
    wdir = reports / "2026-W48"
    shutil.copytree(sample_w48, wdir)
    for f in ("narrative.md", "watch.json", "threads.json", "map.json"):
        shutil.copyfile(sample_bench / f, wdir / f)

    # Empty {"dates": []} fails mr check for all 7 liquidity/gold charts
    snap = json.loads((wdir / "snapshot.json").read_text())
    snap["liquidity"] = {
        "label": "Incomplete", "score": None, "max": 0, "available": 0, "unavailable": 4,
        "missing": list(liquidity.LIQUIDITY_SIGNALS), "signals": [],
        "history_8w": [{"week_end": "2026-11-27", "score": None, "max": 0, "label": "Incomplete"}],
        "curve_regime": {"label": "Flat / sideways", "inverted": False, "spread_bp": 10.0, "d3m_bp": 0.0, "history": {"dates": [], "values": []}},
        "srf_note": "SRF usage unavailable.",
        "series": {"sofr_iorb": {"dates": []}, "srf": {"dates": []}, "reserves_gdp": {"dates": []}, "net_liquidity": {"dates": []}},
    }
    snap["gold_fv"] = {
        "model": "Pre-2022 Macro Benchmark", "cpi_date": "2026-10-01", "caveat": "test",
        "level_fit": {
            "r2": 0.5, "rho1": 0.9, "resid_sd_pct": 7.0, "oos_rmse_pct": None,
            "current_actual_real": None, "current_benchmark": None, "residual_pct": None,
            "current_real10": 2.0, "train_real10_min": -1.0, "train_real10_max": 1.5, "out_of_domain": True,
        },
        "chg26w_fit": {
            "n_train": 100, "r2": 0.5, "oos_rmse_pct": None,
            "actual_26w_pct": None, "pred_26w_pct": None, "residual_26w_pct": None,
            "series": {"dates": [], "actual_pct": [], "pred_pct": []},
        },
        "series": {"dates": []},
    }
    (wdir / "snapshot.json").write_text(json.dumps(snap))
    nar = wdir / "narrative.md"
    orig_nar = nar.read_text()
    nar.write_text(orig_nar + "\n" + "\n".join(
        f"{{{{chart:{c}}}}}" for c in ("funding", "reserves_gdp", "net_liquidity", "curve_2s10s", "gold_fv", "gold_fv_level", "gold_dxy")
    ) + "\n")
    errs, _ = check.check_week(wdir)
    for c in ("funding", "reserves_gdp", "net_liquidity", "curve_2s10s", "gold_fv", "gold_fv_level", "gold_dxy"):
        assert any(c in e for e in errs), f"Expected check error for empty {c}, got {errs}"

    # Missing gold_fv.series key fails for gold_fv_level & gold_dxy
    snap["gold_fv"].pop("series")
    (wdir / "snapshot.json").write_text(json.dumps(snap))
    errs2, _ = check.check_week(wdir)
    assert any("gold_fv_level" in e for e in errs2)
    assert any("gold_dxy" in e for e in errs2)

    # Render with None fields + empty liquidity: no TypeError, ood-badge rendered, 8w n/a hidden, empty-state shown
    nar.write_text(orig_nar)
    tpl_dir = Path(__file__).resolve().parents[1] / "src/market_research/templates"
    outs = render.render_week(wdir, tpl_dir)
    dh = outs[0].read_text()
    rh = (wdir / "regime.html").read_text()
    assert 'class="ood-badge"' in rh
    assert "No liquidity feeds available for this week." in rh
    assert "8-week score path:" not in dh and "8-week score path:" not in rh
    assert "Missing: SOFR − IORB, SRF usage, Reserves / GDP, Fed Net Liquidity." in dh
    assert 'href="regime.html#liquidity-status">liquidity</a>' in dh
    assert "typeof layout[k].title === \"string\"" in dh

    # Turn-badge not duplicated in dashboard.html/regime.html, preserved in facts.py
    snap["liquidity"].update({
        "label": "Mixed / transitional", "score": 0, "max": 3, "available": 3, "unavailable": 1,
        "missing": ["Fed Net Liquidity"],
        "signals": [{"name": "SOFR − IORB", "reading": "5d ex-turn median +1.0 bp · latest +8.0 bp on Dec 31",
                     "status": "neutral", "flip": "x", "why": "y", "turn": "year-end turn"}],
    })
    (wdir / "snapshot.json").write_text(json.dumps(snap))
    dh2 = render.render_week(wdir, tpl_dir)[0].read_text()
    assert dh2.count("year-end turn") == 0
    ftxt = facts.facts_text(snap)
    assert "1 unavailable (Fed Net Liquidity)" in ftxt
    assert "latest +8.0 bp on Dec 31 (year-end turn)" in ftxt
    assert "8w score path:" not in ftxt

    # Public site smoke test with populated liquidity + gold_fv
    site_dir = tmp_path / "site"
    files, latest = render.render_public_site(reports, tpl_dir, site_dir)
    assert latest == "2026-W48"
    assert (site_dir / "2026-W48" / "dashboard.html").exists()
    assert (site_dir / "index.html").exists()
    assert (site_dir / "robots.txt").exists()
    assert (site_dir / "vercel.json").exists()
    assert "window.MR_LOCAL" not in (site_dir / "2026-W48" / "dashboard.html").read_text()
    assert len(files) >= 4

