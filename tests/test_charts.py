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
