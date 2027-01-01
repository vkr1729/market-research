"""Offline unit tests for Phase 1+2 analytics upgrades, Round-3 fixes, and storymap extensions."""

from __future__ import annotations

import copy
import math

import numpy as np
import pandas as pd
import pytest

from market_research import analytics, check, facts, liquidity, metrics, storymap
from market_research.sources import Instrument


def _make_daily(n_start: str = "2024-01-01", n_end: str = "2026-12-18", seed: int = 17) -> tuple[pd.DataFrame, list[Instrument]]:
    idx = pd.bdate_range(n_start, n_end)
    n = len(idx)
    rng = np.random.default_rng(seed)
    data = {
        "spx": 5000 * np.exp(np.cumsum(rng.normal(0.0003, 0.01, n))),
        "ndx": 18000 * np.exp(np.cumsum(rng.normal(0.0004, 0.012, n))),
        "rut": 2100 * np.exp(np.cumsum(rng.normal(0.0002, 0.013, n))),
        "sx5e": 4900 * np.exp(np.cumsum(rng.normal(0.0002, 0.01, n))),
        "nifty": 23000 * np.exp(np.cumsum(rng.normal(0.0003, 0.01, n))),
        "usdinr": 84.0 + np.cumsum(rng.normal(0, 0.04, n)),
        "usdjpy": 150.0 + np.cumsum(rng.normal(0, 0.25, n)),
        "gold": 2400 * np.exp(np.cumsum(rng.normal(0.0004, 0.01, n))),
        "silver": 30 * np.exp(np.cumsum(rng.normal(0.0003, 0.018, n))),
        "copper": 4.2 * np.exp(np.cumsum(rng.normal(0.0001, 0.014, n))),
        "gdx": 38 * np.exp(np.cumsum(rng.normal(0.0005, 0.02, n))),
        "ust2": 4.0 + np.cumsum(rng.normal(0, 0.02, n)),
        "ust5": 4.15 + np.cumsum(rng.normal(0, 0.02, n)),
        "ust10": 4.45 + np.cumsum(rng.normal(0, 0.02, n)),
        "ust30": 4.70 + np.cumsum(rng.normal(0, 0.02, n)),
        "real10": 1.9 + np.cumsum(rng.normal(0, 0.015, n)),
        "be10": 2.3 + np.cumsum(rng.normal(0, 0.01, n)),
        "sofr": 4.30 + rng.normal(0, 0.02, n),
        "effr": 4.28 + rng.normal(0, 0.01, n),
        "hy_oas": 3.2 + np.cumsum(rng.normal(0, 0.02, n)),
        "ig_oas": 0.9 + np.cumsum(rng.normal(0, 0.005, n)),
        "ccc_oas": 8.0 + np.cumsum(rng.normal(0, 0.04, n)),
        "bb_oas": 1.9 + np.cumsum(rng.normal(0, 0.01, n)),
        "dxy": 103 + np.cumsum(rng.normal(0, 0.2, n)),
        "wti": 72 * np.exp(np.cumsum(rng.normal(0, 0.02, n))),
        "hyg": 78 * np.exp(np.cumsum(rng.normal(0.0001, 0.004, n))),
        "vix": np.clip(16 + np.cumsum(rng.normal(0, 0.5, n)), 10, 45),
        "vix3m": np.clip(18 + np.cumsum(rng.normal(0, 0.3, n)), 12, 40),
        "move": np.clip(95 + np.cumsum(rng.normal(0, 1.5, n)), 60, 160),
        "xlk": 210 * np.exp(np.cumsum(rng.normal(0.0004, 0.013, n))),
        "xlf": 45 * np.exp(np.cumsum(rng.normal(0.0003, 0.01, n))),
        "smh": 240 * np.exp(np.cumsum(rng.normal(0.0005, 0.016, n))),
        "kre": 55 * np.exp(np.cumsum(rng.normal(0.0001, 0.018, n))),
        "itb": 105 * np.exp(np.cumsum(rng.normal(0.0001, 0.016, n))),
        "aapl": 220 * np.exp(np.cumsum(rng.normal(0.0004, 0.014, n))),
    }
    insts = [
        Instrument("spx", "S&P 500", "^GSPC", "yf", "equities_us", "price"),
        Instrument("ndx", "Nasdaq 100", "^NDX", "yf", "equities_us", "price"),
        Instrument("rut", "Russell 2000", "^RUT", "yf", "equities_us", "price"),
        Instrument("sx5e", "Euro Stoxx 50", "^STOXX50E", "yf", "equities_global", "price"),
        Instrument("nifty", "Nifty 50", "^NSEI", "yf", "equities_global", "price"),
        Instrument("usdinr", "USD/INR", "INR=X", "yf", "context", "price"),
        Instrument("usdjpy", "USD/JPY", "JPY=X", "yf", "context", "price"),
        Instrument("gold", "Gold", "GC=F", "yf", "precious", "price"),
        Instrument("silver", "Silver", "SI=F", "yf", "precious", "price"),
        Instrument("copper", "Copper", "HG=F", "yf", "industrial", "price"),
        Instrument("gdx", "GDX", "GDX", "yf", "gold_miners", "price"),
        Instrument("ust2", "2y", "DGS2", "fred", "rates", "yield", 2),
        Instrument("ust5", "5y", "DGS5", "fred", "rates", "yield", 5),
        Instrument("ust10", "10y", "DGS10", "fred", "rates", "yield", 10),
        Instrument("ust30", "30y", "DGS30", "fred", "rates", "yield", 30),
        Instrument("real10", "real10", "DFII10", "fred", "rates", "yield"),
        Instrument("be10", "be10", "T10YIE", "fred", "rates", "yield"),
        Instrument("sofr", "SOFR", "SOFR", "fred", "rates", "yield"),
        Instrument("effr", "EFFR", "EFFR", "fred", "rates", "yield"),
        Instrument("hy_oas", "HY OAS", "BAMLH0A0HYM2", "fred", "credit", "spread"),
        Instrument("ig_oas", "IG OAS", "BAMLC0A0CM", "fred", "credit", "spread"),
        Instrument("ccc_oas", "CCC OAS", "BAMLH0A3HYC", "fred", "credit", "spread"),
        Instrument("bb_oas", "BB OAS", "BAMLH0A1HYBB", "fred", "credit", "spread"),
        Instrument("dxy", "DXY", "DX-Y.NYB", "yf", "context", "price"),
        Instrument("wti", "WTI", "CL=F", "yf", "context", "price"),
        Instrument("hyg", "HYG", "HYG", "yf", "bond_etfs", "price"),
        Instrument("vix", "VIX", "^VIX", "yf", "equities_us", "price"),
        Instrument("vix3m", "VIX3M", "^VIX3M", "yf", "regime_inputs", "price"),
        Instrument("move", "MOVE", "^MOVE", "yf", "regime_inputs", "price"),
        Instrument("xlk", "XLK", "XLK", "yf", "sectors", "price"),
        Instrument("xlf", "XLF", "XLF", "yf", "sectors", "price"),
        Instrument("smh", "SMH", "SMH", "yf", "industries", "price"),
        Instrument("kre", "KRE", "KRE", "yf", "industries", "price"),
        Instrument("itb", "ITB", "ITB", "yf", "industries", "price"),
        Instrument("aapl", "AAPL", "AAPL", "yf", "megacap_tech", "price"),
    ]
    return pd.DataFrame(data, index=idx), insts


def test_derived_diagnostic_series_math_prelim_and_exclusions():
    daily, insts = _make_daily()
    asof = daily.index[-1]
    # Spike bfly to force huge |z_1w| and confirm it stays out of notable/surprises/z_dist.
    daily.loc[asof, "ust5"] = daily.loc[asof, "ust5"] + 1.5
    snap, _ = metrics.build_snapshot(daily, insts, {"order": [], "labels": {}}, asof, patched={"ust5": [asof.strftime("%Y-%m-%d")]})
    bk = {r["key"]: r for r in snap["instruments"]}

    assert bk["bfly_2s5s10s"]["last"] == pytest.approx(2 * daily.loc[asof, "ust5"] - daily.loc[asof, "ust2"] - daily.loc[asof, "ust10"], abs=1e-4)
    assert bk["bfly_2s5s10s"]["unit"] == "spread" and bk["bfly_2s5s10s"]["prelim"] is True
    assert bk["sofr_effr"]["last"] == pytest.approx(daily.loc[asof, "sofr"] - daily.loc[asof, "effr"], abs=1e-4)
    assert bk["ust2_effr"]["last"] == pytest.approx(daily.loc[asof, "ust2"] - daily.loc[asof, "effr"], abs=1e-4)
    assert bk["hy_ig_ratio"]["last"] == pytest.approx(daily.loc[asof, "hy_oas"] / daily.loc[asof, "ig_oas"], abs=1e-4)
    assert bk["ccc_bb"]["last"] == pytest.approx(daily.loc[asof, "ccc_oas"] - daily.loc[asof, "bb_oas"], abs=1e-4)
    assert bk["nifty_usd"]["last"] == pytest.approx(daily.loc[asof, "nifty"] / daily.loc[asof, "usdinr"], abs=1e-3)

    zd_keys = {x["key"] for x in snap["z_dist"]["top"] + snap["z_dist"]["bottom"]}
    for dk in metrics.DIAGNOSTIC_KEYS:
        assert dk not in snap["notable"]
        assert dk not in snap["surprises"]
        assert dk not in zd_keys

    # Zero-denominator guard on ratio series.
    z_df = pd.DataFrame({"hy_oas": [3.0], "ig_oas": [0.0], "nifty": [23000.0], "usdinr": [0.0]}, index=[asof])
    der = metrics.add_derived(z_df)
    assert math.isnan(der["hy_ig_ratio"].iloc[0]) and math.isnan(der["nifty_usd"].iloc[0])


def test_vol_context_stale_gauge_and_vrp():
    daily, _ = _make_daily()
    asof = daily.index[-1]
    # Make MOVE stale by 20 business days with a sharp move on its last available day.
    move_last = daily.index[-21]
    daily.loc[daily.index > move_last, "move"] = np.nan
    daily.loc[move_last, "move"] = daily.loc[daily.index[-26], "move"] + 12.5

    vc = analytics.vol_context(daily, asof)
    assert vc["vrp"] == pytest.approx(vc["vix"] - vc["rv20"], abs=1e-4)
    assert len(vc["vix_vix3m"]["dates"]) == 52
    assert vc["gauges"]["move"]["date"] == move_last.strftime("%Y-%m-%d")
    assert vc["gauges"]["move"]["chg_1w_pts"] == pytest.approx(12.5, abs=0.05)


def test_corr_breaks_non_overlap_fisher_z_breadth_trails_and_z_dist():
    daily, insts = _make_daily()
    asof = daily.index[-1]
    weekly = metrics.weekly_closes(daily)
    units = {i.key: i.unit for i in insts}

    # Inject a sharp regime flip in last 13w without a boundary jump.
    rng = np.random.default_rng(9)
    prior_idx = weekly.index[-65:-13]
    p_shock = rng.normal(0, 0.02, len(prior_idx))
    weekly.loc[prior_idx, "spx"] = 4000 * np.exp(np.cumsum(p_shock))
    weekly.loc[prior_idx, "ust10"] = 4.0 + np.cumsum(p_shock * 15)
    wk_idx = weekly.index[-13:]
    shock = rng.normal(0, 0.02, len(wk_idx))
    weekly.loc[wk_idx, "spx"] = weekly.loc[prior_idx[-1], "spx"] * np.exp(np.cumsum(shock))
    weekly.loc[wk_idx, "ust10"] = weekly.loc[prior_idx[-1], "ust10"] - np.cumsum(shock * 15)

    cb = analytics.corr_breaks(weekly, units, asof)
    su = next(p for p in cb["pairs"] if {p["a"], p["b"]} == {"spx", "ust10"})
    assert su["n_13w"] == 13 and su["n_52w"] == 52
    assert su["flagged"] is True and abs(su["fisher_z"]) >= 2.0
    assert "gdx_gold_beta_52w" in cb["rolling"] and "gdx_gold_r2_52w" in cb["rolling"]
    assert math.isfinite(analytics._fisher_z(1.0, 13, -1.0, 52))

    bi = analytics.breadth_internals(daily, weekly, asof)
    assert set(bi["buckets"]) == {"sectors", "industries", "megacaps"}
    assert len(bi["history_12w"]["dates"]) == 12
    assert bi["etf_universe_n"] >= 5

    trails = analytics.rotation_trails(daily, daily["spx"], ["xlk", "smh"], asof)
    sm = metrics.setup_metrics(daily["xlk"], daily["spx"], asof)
    assert [pt["label"] for pt in trails["xlk"]] == ["-4w", "-2w", "now"]
    assert trails["xlk"][-1]["rs_13w"] == pytest.approx(sm["rs_13w"], abs=0.02)

    assert analytics.z_distribution([])["n"] == 0
    zd = analytics.z_distribution([
        {"key": "a", "label": "A", "group": "equities_us", "z_1w": 2.5, "chg_1w": 3.0, "unit": "price"},
        {"key": "b", "label": "B", "group": "equities_us", "z_1w": -2.2, "chg_1w": -2.0, "unit": "price"},
    ])
    assert zd["n"] == 2 and zd["n_pos2"] == 1 and zd["n_neg2"] == 1


def test_positioning_inverse_price_and_backward_compat():
    daily, _ = _make_daily()
    asof = daily.index[-1]
    cidx = pd.date_range("2022-01-04", "2026-12-15", freq="W-TUE")
    # Falling net position driven by fresh shorts (longs flat, shorts rising) with constant OI.
    cot_fall = pd.DataFrame({
        "net": np.linspace(10000, -5000, len(cidx)),
        "oi": np.full(len(cidx), 100000.0),
        "long": np.full(len(cidx), 50000.0),
        "short": np.linspace(40000, 55000, len(cidx)),
        "net_pct_oi": np.linspace(20, -10, len(cidx)),
    }, index=cidx)
    cot_fall.iloc[-5:, cot_fall.columns.get_loc("net_pct_oi")] = [5.0, 3.0, 1.0, -0.5, -1.0]
    cot_fall.iloc[-5:, cot_fall.columns.get_loc("net")] = [5000.0, 3000.0, 1000.0, -500.0, -1000.0]
    cot_fall.iloc[-5:, cot_fall.columns.get_loc("long")] = [50000.0, 50000.0, 50000.0, 50000.0, 50000.0]
    cot_fall.iloc[-5:, cot_fall.columns.get_loc("short")] = [45000.0, 47000.0, 49000.0, 50500.0, 51000.0]
    # Rising USD/JPY (+2%) => falling JPY futures => net↓ & futures price↓ => "Fresh shorts"
    span = daily.index[(daily.index >= cidx[-5]) & (daily.index <= cidx[-1])]
    daily.loc[span, "usdjpy"] = np.linspace(150.0, 153.0, len(span))
    # Rising 2Y/30Y yields (+20bp) => falling bond futures => net↓ & bond price↓ => "Fresh shorts"
    daily.loc[span, "ust2"] = np.linspace(4.0, 4.2, len(span))
    daily.loc[span, "ust30"] = np.linspace(4.5, 4.7, len(span))

    specs = [
        {"key": "jpy_lev", "label": "JPY lev"},
        {"key": "ust2_lev", "label": "2Y lev"},
        {"key": "ust30_lev", "label": "30Y lev"},
        {"key": "es_lev", "label": "ES lev"},
    ]
    rows = {r["key"]: r for r in analytics.positioning({k["key"]: cot_fall for k in specs}, specs, asof, daily=daily)}
    assert rows["jpy_lev"]["inverse_price"] is True
    assert rows["jpy_lev"]["price_unit"] == "price"
    assert rows["jpy_lev"]["quadrant"] == "Fresh shorts"
    assert rows["ust2_lev"]["inverse_price"] is True and rows["ust2_lev"]["price_unit"] == "yield"
    assert rows["ust2_lev"]["quadrant"] == "Fresh shorts"
    assert rows["ust30_lev"]["inverse_price"] is True and rows["ust30_lev"]["price_unit"] == "yield"
    assert rows["ust30_lev"]["quadrant"] == "Fresh shorts"
    assert rows["es_lev"]["inverse_price"] is False
    assert len(rows["jpy_lev"]["trail_52w"]) >= 12

    # daily=None remains backward compatible and still includes inverse_price + z_3y.
    no_d = analytics.positioning({"jpy_lev": cot_fall}, [specs[0]], asof)[0]
    assert no_d["inverse_price"] is True and "quadrant" not in no_d and math.isfinite(no_d["z_3y"])


def test_contradictions_risk_on_and_sofr_turn_guard():
    base = {
        "regime": {"score": 3, "label": "Mixed / transitional"},
        "instruments": [
            {"key": "ust10", "last": 5.05},
            {"key": "hy_oas", "chg_1m": -15.0, "chg_1w": -6.0},
            {"key": "kre", "rsi14": 28.0, "setup": "No setup"},
        ],
        "sofr_rates": {"latest": {"sofr_disp_bp": 20.0, "is_turn": True}},
    }
    labels = {f["label"] for f in analytics.contradictions(base)}
    assert "Risk-on regime vs high 10Y" not in labels  # label isn't Risk-on
    assert "SOFR tail dispersion wide" not in labels  # suppressed on turn day
    assert "Credit calm vs domestic cyclicals" in labels

    base["regime"]["label"] = "Risk-on"
    base["sofr_rates"]["latest"]["is_turn"] = False
    labels2 = {f["label"] for f in analytics.contradictions(base)}
    assert "Risk-on regime vs high 10Y" in labels2
    assert "SOFR tail dispersion wide" in labels2


def test_wow_ledger_lag_parity_rollover_and_null_safety():
    cur = {
        "regime": {"score": 0.0, "max": 8, "label": "Mixed"},
        "liquidity": {"score": 1, "max": 4, "label": "Mixed"},
        "instruments": [
            {"key": "hy_oas", "last": 3.65, "chg_1w": -15.0, "last_date": "2026-12-18"},
            {"key": "ust10", "last": 4.20, "chg_1w": 10.0, "last_date": "2026-12-18"},
        ],
        "decomp_10y": {"real_bp": 6.0, "breakeven_bp": 4.0},
        "fed_path": {"labels": ["Jan 27", "Sep 27"], "series": {"now": [4.1, 3.6]}},
        "positioning": [{"key": "es_am", "net_pct_oi": float("nan")}],
    }
    prev = {
        "regime": {"score": -1, "max": 8},
        "instruments": [{"key": "hy_oas", "last": 3.76, "last_date": "2026-12-10"}],
        "fed_path": {"labels": ["Dec 26", "Aug 27"], "series": {"now": [4.2, 3.8]}},
        "positioning": None,
    }
    rows = {r["metric"]: r for r in analytics.wow_ledger(cur, prev)}
    assert rows["Regime"]["cur"] == "0/8"
    assert rows["HY OAS"]["prev"] == "380 bp" and rows["HY OAS"]["delta"] == "-15 bp"
    assert "2026-12-10" in rows["HY OAS"]["note"]
    assert rows["10Y nominal"]["note"] == "real +6bp / BE +4bp"
    assert rows["Fed path (Sep 27)"]["prev"] == "–" and rows["Fed path (Sep 27)"]["delta"] == "–"
    assert "ES asset mgr net" not in rows

    # "instruments": null must not crash
    assert analytics.wow_ledger({"instruments": None}, {"instruments": None}) == []


def test_gold_attribution_exact_sum():
    idx = pd.bdate_range("2010-01-01", "2026-12-18")
    rng = np.random.default_rng(7)
    dxy = pd.Series(90 * np.exp(np.cumsum(rng.normal(0.0, 0.003, len(idx)))), index=idx)
    r10 = pd.Series(0.5 + np.cumsum(rng.normal(0.0, 0.015, len(idx))), index=idx)
    cpi = pd.Series(215 * (1.002 ** np.arange(206)), index=pd.date_range("2009-10-01", periods=206, freq="MS"))
    gold = pd.Series(1500 * (dxy / 90) ** -1.1 * np.exp(-0.15 * r10 + rng.normal(0, 0.02, len(idx))), index=idx)
    gfv = liquidity.build_gold_benchmark(gold, dxy, r10, cpi, pd.Timestamp("2026-12-18"))
    attr = gfv["chg26w_fit"]["attribution"]
    assert attr["intercept_pct"] + attr["dxy_pct"] + attr["real10_pct"] + attr["residual_pct"] == pytest.approx(attr["actual_pct"], abs=0.01)


def test_storymap_extensions_validation_and_escaping():
    by_key = {"gold": {"last": 2500, "chg_1w": 1.2, "unit": "price"}, "spx": {"last": 6000, "chg_1w": 0.5, "unit": "price"}, "ust10": {"last": 4.2, "chg_1w": 5, "unit": "yield"}}
    base_map = {
        "mindmap": {"center": "Rates drive week", "branches": [
            {"label": "Rates", "items": ["Yields rose"]},
            {"label": "Metals", "items": ["Gold held up"]},
            {"label": "Your holdings", "items": ["Mixed"]},
        ]},
        "causal": {
            "nodes": [
                {"id": "e1", "type": "event", "label": "CPI hot", "date": "2026-11-24", "source": "https://example.com/a", "mechanism": "policy"},
                {"id": "e2", "type": "event", "label": "Auction weak", "date": "2026-11-25", "source": "https://example.com/b"},
                {"id": "e3", "type": "event", "label": "PMI firm", "date": "2026-11-26", "source": "https://example.com/c"},
                {"id": "c1", "type": "channel", "label": "Term premium", "mechanism": "positioning"},
                {"id": "a1", "type": "asset", "key": "ust10", "label": "10Y yield"},
                {"id": "a2", "type": "asset", "key": "gold", "label": "Gold"},
                {"id": "a3", "type": "asset", "key": "spx", "label": "S&P 500"},
            ],
            "edges": [
                {"from": "e1", "to": "c1", "label": "sticky|core", "polarity": "+", "weight": 3},
                {"from": "missing", "to": "c1"},  # skipped in causal_source -> must not skew linkStyle index!
                {"from": "e2", "to": "c1"},
                {"from": "e3", "to": "a3", "feedback": True, "polarity": "-", "weight": 2},
                {"from": "c1", "to": "a1"},
                {"from": "a1", "to": "a2"},
                {"from": "a1", "to": "a3"},
            ],
        },
    }
    bad = copy.deepcopy(base_map)
    bad["causal"]["edges"].pop(1)
    bad["causal"]["nodes"].append("not-a-dict")
    bad["causal"]["nodes"][0]["mechanism"] = "vibes"
    bad["causal"]["edges"][0]["weight"] = 2.0  # float must be rejected
    bad["causal"]["edges"][0]["polarity"] = "up"
    bad["causal"]["edges"][1]["feedback"] = "yes"
    errs, _ = storymap.validate(bad, by_key, pd.Timestamp("2026-11-23"), pd.Timestamp("2026-11-27"), "weekly", ["gold", "spx"])
    joined = " | ".join(errs)
    assert "mechanism must be" in joined and "weight must be 1, 2, or 3" in joined
    assert "polarity must be" in joined and "feedback must be" in joined

    raw_c = copy.deepcopy(base_map["causal"])
    raw_c["nodes"][0]["date"] = 'bad"<b>|date</b>'
    src = storymap.causal_source(raw_c, by_key)
    assert "stickycore" in src and "|" not in src.split('|"')[1].split('"|')[0]
    e1_line = next(ln for ln in src.splitlines() if ln.strip().startswith("e1("))
    assert "<b>" not in e1_line and 'bad"' not in e1_line and "|" not in e1_line
    assert '-.->|"(−)"|' in src
    assert "linkStyle 0 stroke-width:4px" in src
    assert "linkStyle 2 stroke-width:3px" in src  # skipped edge didn't shift index!


def test_check_abbrev_split_and_facts_labels():
    text = "## Macro & the Fed\nThe U.S. economy grew solidly in Dec. 2026 vs. consensus, while Nov. payrolls beat. SOFR stayed firm.\n"
    assert check.readability_warnings(text) == []

    snap = {
        "week": "2026-W51", "asof": "2026-12-18", "groups": {"order": [], "labels": {}},
        "instruments": [], "regime": {}, "decomp_10y": {}, "curve": {}, "breadth": {}, "week_days": [],
        "liquidity": {"label": "Mixed", "score": 0, "max": 4, "signals": []},
        "sofr_rates": {"latest_date": "2026-12-18", "latest": {"sofr_disp_bp": 12.0, "disp_pctile_1y": 78.0, "sofr_tgcr_bp": 4.0, "sofr_vol_b": 2300.0}},
        "gold_fv": {
            "cpi_date": "2026-11-01",
            "level_fit": {"current_actual_real": 2600, "current_benchmark": 2100, "residual_pct": 23.8, "r2": 0.7, "oos_rmse_pct": 12.0, "rho1": 0.9, "resid_sd_pct": 7.0},
            "chg26w_fit": {"r2": 0.5, "oos_rmse_pct": 8.0, "actual_26w_pct": -14.2, "pred_26w_pct": -13.6, "residual_26w_pct": -0.65,
                           "attribution": {"intercept_pct": 1.0, "dxy_pct": -10.0, "real10_pct": -4.6, "residual_pct": -0.6}},
        },
    }
    ft = facts.facts_text(snap)
    assert "attr resid -0.60%" in ft
    assert "residual -0.65%" in ft
    assert "SOFR/TGCR (2026-12-18): p99−p1 12bp (P78), SOFR−TGCR +4bp, vol $2,300B" in ft
