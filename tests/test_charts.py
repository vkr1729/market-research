"""Offline tests for `charts.py`: `line_keys`, `dynamic`, `rotation`, `decomp_10y`, and JSON escaping."""

from __future__ import annotations

import json
import math

import pandas as pd

from market_research import charts


def test_line_keys_and_dynamic_validation():
    idx = pd.date_range("2025-01-03", periods=10, freq="W-FRI")
    weekly = pd.DataFrame({"ust10": [4.0 + i * 0.05 for i in range(10)],
                           "hy_oas": [3.5 + i * 0.02 for i in range(10)],
                           "spx": [5000 + i * 10 for i in range(10)]}, index=idx)
    snap = {"instruments": [
        {"key": "ust10", "label": "10y", "unit": "yield"},
        {"key": "hy_oas", "label": "HY OAS", "unit": "spread"},
        {"key": "spx", "label": "S&P 500", "unit": "price"},
    ]}

    fig = charts.dynamic("line:hy_oas:5", snap, weekly)
    assert fig is not None and fig.layout.yaxis.title.text == "bp"
    assert len(fig.data[0].x) == 5 and fig.data[0].y[0] == 360.0

    # Zero, negative, or non-numeric week counts and mixed units are rejected
    assert charts.dynamic("line:hy_oas:0", snap, weekly) is None
    assert charts.dynamic("line:hy_oas:abc", snap, weekly) is None
    assert charts.dynamic("line:ust10,hy_oas:5", snap, weekly) is None
    assert charts.dynamic("rebased:spx:0", snap, weekly) is None


def test_rotation_decomp_and_to_json_escaping():
    rows = [{"key": "xlk", "label": "Tech", "symbol": "XLK", "setup": "Uptrend", "rs_4w": 2.0, "rs_13w": 4.0, "range_pctile": None}]
    fig = charts.rotation(rows, ["xlk", "missing_key"])
    assert len(fig.data) == 1

    dfig = charts.decomp_10y({"nominal_bp": 10.0, "real_bp": math.nan, "breakeven_bp": None})
    assert list(dfig.data[0].text) == ["+10 bp", "n/a", "n/a"]

    dfig.update_layout(title='</script><!--<script>&"')
    encoded = charts.to_json(dfig)
    assert "</script>" not in encoded and "<!--" not in encoded and "<" not in encoded and ">" not in encoded
    assert "&" not in encoded
    parsed = json.loads(encoded)
    assert parsed["layout"]["title"]["text"] == '</script><!--<script>&"'


def test_funding_and_reserves_gdp_v4_labels_legends_and_triggers():
    liq = {
        "signals": [
            {"name": "Reserves / GDP", "slope_pp_wk": -0.0221},
        ],
        "series": {
            "sofr_iorb": {
                "dates": ["2026-06-12", "2026-06-19", "2026-06-26", "2026-06-29", "2026-06-30"],
                "values": [1.0, 2.0, 3.0, 4.0, 8.0],
                "turns": [None, None, None, None, "quarter-end turn"],
            },
            "srf": {
                "dates": ["2026-06-29", "2026-06-30"],
                "accepted_b": [1.0, 12.0],
                "turns": [None, "quarter-end turn"],
            },
            "reserves_gdp": {
                "dates": ["2026-12-09", "2026-12-16"],
                "values": [9.05, 9.06],
            },
        },
        "sofr_rates": {
            "series": {
                "dates": ["2026-06-29", "2026-06-30"],
                "sofr_disp_bp": [12.0, 15.0],
                "sofr_tgcr_bp": [4.0, 2.0],
            }
        },
    }
    f_fig = charts.funding(liq)
    assert f_fig is not None
    f_json = charts.to_json(charts.apply_editorial_theme(f_fig))
    f_payload = json.loads(f_json)
    trace_names = {t.get("name") for t in f_payload["data"]}
    ann_texts = {a.get("text") for a in f_payload["layout"].get("annotations", [])}
    assert "SRF regular ($B)" in trace_names and "SRF turn date ($B)" in trace_names
    assert "$1B ex-turn trigger" in ann_texts and "$10B turn watch" in ann_texts
    assert "SOFR − IORB (bp)" in ann_texts and "SRF Accepted ($B)" in ann_texts
    assert "Daily window →" in ann_texts
    assert f_payload["layout"]["legend"]["yanchor"] == "top"
    assert f_payload["layout"]["legend"]["y"] < 0
    assert f_payload["layout"]["margin"]["b"] >= 110
    assert f_payload["layout"]["margin"]["r"] >= 58

    r_fig = charts.reserves_gdp(liq)
    assert r_fig is not None
    r_json = charts.to_json(charts.apply_editorial_theme(r_fig))
    r_payload = json.loads(r_json)
    r_ann = {a.get("text") for a in r_payload["layout"].get("annotations", [])}
    assert "9.06%" in r_ann and "26w pace" in r_ann
    assert r_payload["layout"]["margin"]["r"] >= 58


def test_multi_series_dash_diversity_and_bottom_legends():
    idx = pd.date_range("2025-01-03", periods=6, freq="W-FRI")
    weekly = pd.DataFrame({"a": [100 + i for i in range(6)], "b": [100 + 2 * i for i in range(6)], "c": [100 - i for i in range(6)]}, index=idx)
    fig = charts.rebased(weekly, ["a", "b", "c"], {"a": "A", "b": "B", "c": "C"})
    dashes = [t.line.dash for t in fig.data]
    assert len(set(dashes)) == 3
    themed = json.loads(charts.to_json(charts.apply_editorial_theme(fig)))
    assert themed["layout"]["legend"]["yanchor"] == "top"
    assert themed["layout"]["legend"]["y"] < 0
    assert [t["line"]["dash"] for t in themed["data"]] == dashes


def test_cot_phase_and_rotation_label_separation_and_wow_note():
    from market_research import analytics

    pts = [
        {"key": "copper_mm", "label": "Copper", "chg_4w_pct_oi": 1.0, "price_chg_4w": 2.0, "price_unit": "price", "quadrant": "Fresh longs"},
        {"key": "jpy_lev", "label": "JPY", "chg_4w_pct_oi": 1.05, "price_chg_4w": -2.02, "price_unit": "price", "quadrant": "Fresh longs", "inverse_price": True},
        {"key": "es_lev", "label": "ES", "chg_4w_pct_oi": -2.0, "price_chg_4w": 3.0, "price_unit": "price", "quadrant": "Long liquidation"},
        {"key": "dxy_lev", "label": "DXY", "chg_4w_pct_oi": 5.0, "price_chg_4w": 3.0, "price_unit": "price", "quadrant": "Fresh longs"},
    ]
    cfig = charts.cot_phase(pts)
    assert cfig is not None
    positions = [pos for tr in cfig.data for pos in (tr.textposition if isinstance(tr.textposition, (list, tuple)) else [tr.textposition])]
    assert len(set(positions)) >= 2
    assert cfig.layout.xaxis.range is not None and cfig.layout.yaxis.range is not None

    rrows = [
        {"key": "xlf", "label": "Financials", "symbol": "XLF", "setup": "Uptrend", "rs_4w": 1.0, "rs_13w": 2.0},
        {"key": "iyt", "label": "Transports", "symbol": "IYT", "setup": "Uptrend", "rs_4w": 1.02, "rs_13w": 2.03},
        {"key": "xme", "label": "Metals", "symbol": "XME", "setup": "Lagging", "rs_4w": -1.0, "rs_13w": -2.0},
        {"key": "gdx", "label": "Miners", "symbol": "GDX", "setup": "Lagging", "rs_4w": -1.01, "rs_13w": -2.02},
    ]
    rfig = charts.rotation(rrows, ["xlf", "iyt", "xme", "gdx"])
    rpos = [pos for tr in rfig.data for pos in (tr.textposition if isinstance(tr.textposition, (list, tuple)) else [tr.textposition])]
    assert len(set(rpos)) >= 2

    # wow_ledger 10Y row flags matched-close offset when Fri-to-Fri delta differs from decomp_10y sum.
    snap = {
        "instruments": [{"key": "ust10", "last": 5.04, "chg_1w": 6.0, "unit": "yield"}],
        "decomp_10y": {"real_bp": 1.0, "breakeven_bp": 4.0},
    }
    prev_snap = {"instruments": [{"key": "ust10", "last": 4.98, "unit": "yield"}]}
    led = analytics.wow_ledger(snap, prev_snap)
    row_10y = next(r for r in led if r["metric"] == "10Y nominal")
    assert "(matched-close +5bp)" in row_10y["note"]
