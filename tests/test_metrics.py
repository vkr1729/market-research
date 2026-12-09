import math
from datetime import datetime
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

from market_research import metrics as m
from market_research.sources import Instrument

NY = ZoneInfo("America/New_York")


def bdays(start, end, drop=()):
    idx = pd.bdate_range(start, end)
    return idx[~idx.isin(pd.to_datetime(list(drop)))]


def test_default_asof_weekend_and_midweek():
    assert m.default_asof(datetime(2026, 11, 28, 10, tzinfo=NY)) == pd.Timestamp("2026-11-27")  # Sat
    assert m.default_asof(datetime(2026, 12, 2, 10, tzinfo=NY)) == pd.Timestamp("2026-11-27")   # Wed
    assert m.default_asof(datetime(2026, 12, 4, 12, tzinfo=NY)) == pd.Timestamp("2026-11-27")   # Fri, pre-close
    assert m.default_asof(datetime(2026, 12, 4, 17, tzinfo=NY)) == pd.Timestamp("2026-12-04")   # Fri, post-close


def test_iso_week_label():
    assert m.iso_week_label(pd.Timestamp("2026-11-27")) == "2026-W48"
    assert m.iso_week_label(pd.Timestamp("2027-01-01")) == "2026-W53"


def test_change_units():
    assert m.change(110, 100, "price") == pytest.approx(10.0)
    assert m.change(4.25, 4.10, "yield") == pytest.approx(15.0)
    assert m.change(0.80, 0.95, "spread") == pytest.approx(-15.0)
    assert math.isnan(m.change(1.0, math.nan, "price"))


def test_weekly_closes_thanksgiving_and_good_friday():
    # Thanksgiving 2026-11-26 (Thu) closed; Good Friday 2026-04-03 closed.
    idx = bdays("2026-03-30", "2026-11-27", drop=["2026-11-26", "2026-04-03"])
    s = pd.Series(np.arange(len(idx), dtype=float), index=idx)
    w = m.weekly_closes(s.to_frame("x"))["x"]
    assert w.loc["2026-11-27"] == s.loc["2026-11-27"]
    assert w.loc["2026-04-03"] == s.loc["2026-04-02"]  # week labelled Fri, value from Thu


def test_one_week_change_over_holiday_friday():
    idx = bdays("2026-03-23", "2026-04-10", drop=["2026-04-03"])
    s = pd.Series(range(len(idx)), index=idx, dtype=float) + 100
    w = m.weekly_closes(s.to_frame("x"))["x"]
    out = m.instrument_metrics(s, w, "price", pd.Timestamp("2026-04-10"))
    expected = (s.loc["2026-04-10"] / s.loc["2026-04-02"] - 1) * 100
    assert out["chg_1w"] == pytest.approx(expected)


def test_ytd_uses_last_print_of_prior_year():
    idx = bdays("2025-12-01", "2026-01-09")  # 2025-12-31 is Wed, so it is the base
    s = pd.Series(4.0, index=idx)
    s.loc["2025-12-31"] = 4.50
    s.loc["2026-01-09"] = 4.20
    w = m.weekly_closes(s.to_frame("x"))["x"]
    out = m.instrument_metrics(s, w, "yield", pd.Timestamp("2026-01-09"))
    assert out["chg_ytd"] == pytest.approx(-30.0)


def test_zscore_flags_outlier():
    weeks = pd.date_range("2025-01-03", periods=60, freq="W-FRI")
    rng = np.random.default_rng(0)
    chg = pd.Series(rng.normal(0, 1, len(weeks)), index=weeks)
    chg.iloc[-1] = 5.0
    z = m.zscore_last(chg, weeks[-1])
    assert z > 3
    assert math.isnan(m.zscore_last(chg, pd.Timestamp("2030-01-04")))


def test_week_end():
    assert m.week_end(pd.Timestamp("2026-11-25")) == pd.Timestamp("2026-11-27")
    assert m.week_end(pd.Timestamp("2026-11-27")) == pd.Timestamp("2026-11-27")


def test_build_snapshot_end_to_end():
    idx = bdays("2024-10-01", "2026-11-27", drop=["2026-11-26"])
    n = len(idx)
    rng = np.random.default_rng(1)
    daily = pd.DataFrame({
        "gold": 2000 * np.exp(np.cumsum(rng.normal(0, 0.01, n))),
        "silver": 25 * np.exp(np.cumsum(rng.normal(0, 0.015, n))),
        "ust2": 4 + np.cumsum(rng.normal(0, 0.03, n)),
        "ust10": 4.3 + np.cumsum(rng.normal(0, 0.03, n)),
    }, index=idx)
    insts = [
        Instrument("gold", "Gold", "GC=F", "yf", "precious", "price"),
        Instrument("silver", "Silver", "SI=F", "yf", "precious", "price"),
        Instrument("ust2", "2-year", "DGS2", "fred", "rates", "yield", 2),
        Instrument("ust10", "10-year", "DGS10", "fred", "rates", "yield", 10),
    ]
    snap, weekly = m.build_snapshot(daily, insts, {"order": [], "labels": {}}, pd.Timestamp("2026-11-27"))
    keys = {r["key"] for r in snap["instruments"]}
    assert {"gold", "silver", "ust2", "ust10", "gold_silver", "us2s10s"} <= keys
    s2s10 = next(r for r in snap["instruments"] if r["key"] == "us2s10s")
    assert s2s10["last"] == pytest.approx(daily["ust10"].iloc[-1] - daily["ust2"].iloc[-1], abs=1e-4)
    assert snap["week"] == "2026-W48"
    assert snap["curve"]["tenors"] == [2, 10]
    assert all(r["chg_1w"] is not None for r in snap["instruments"])


def test_rsi_extremes():
    up = pd.Series(np.arange(1, 60, dtype=float))
    assert m.rsi(up) == pytest.approx(100.0)
    down = pd.Series(np.arange(60, 1, -1, dtype=float))
    assert m.rsi(down) == pytest.approx(0.0, abs=1e-9)


def test_technicals_moving_averages():
    idx = bdays("2025-01-01", "2026-11-27")
    s = pd.Series(np.linspace(100, 200, len(idx)), index=idx)
    t = m.technicals(s, idx[-1])
    assert t["sma50"] == pytest.approx(s.tail(50).mean())
    assert t["vs_200d"] > 0 and t["sma200_slope"] > 0


def test_setup_coiled_near_highs():
    idx = bdays("2025-01-01", "2026-11-27")
    n = len(idx)
    rng = np.random.default_rng(3)
    trend = np.linspace(100, 150, n - 60)
    coil = 150 + rng.uniform(-0.6, 0.6, 60)  # tight range at the highs
    s = pd.Series(np.concatenate([trend, coil]), index=idx)
    s.iloc[-1] = 150.3  # upper part of the range, not a new high
    spx = pd.Series(np.linspace(100, 120, n), index=idx)
    metrics_ = m.setup_metrics(s, spx, idx[-1]) | m.technicals(s, idx[-1])
    assert metrics_["range_pctile"] <= m.TIGHT_PCTILE
    assert m.classify_setup(metrics_) == "Coiled near highs"


def test_beta_of_levered_series():
    weeks = pd.date_range("2025-01-03", periods=60, freq="W-FRI")
    rng = np.random.default_rng(4)
    r = rng.normal(0, 0.02, len(weeks))
    x = pd.Series(100 * np.cumprod(1 + r), index=weeks)
    y = pd.Series(50 * np.cumprod(1 + 2 * r), index=weeks)
    assert m.beta(y, x, weeks[-1]) == pytest.approx(2.0, rel=1e-6)


def test_regime_signals_risk_on():
    idx = bdays("2025-06-02", "2026-11-27")
    daily = pd.DataFrame({"hy_oas": 3.0}, index=idx)
    daily.loc[idx[-1], "hy_oas"] = 2.7  # -30 bp over 4 weeks
    sector = {"vs_200d": 5.0}
    by_key = {
        "spx": {"sma200": 6000.0, "vs_200d": 8.0, "sma200_slope": 1.0, "sma50": 6400.0, "vs_50d": 3.0, "from_hi": -2.0},
        "vix": {"last": 14.0}, "vix3m": {"last": 17.0},
        "hy_oas": {"last": 2.7},
        "ust2": {"last": 3.5, "chg_3m": -40.0}, "real10": {"last": 1.5},
    } | {k: sector for k in ("xlk", "xlc", "xly", "xlf", "xli", "xlv", "xlp", "xle", "xlb", "xlu", "xlre")}
    reg = m.regime_signals(daily, by_key, idx[-1])
    assert reg["max"] == 8
    assert all(s["status"] == "supportive" for s in reg["signals"])
    assert reg["label"] == "Risk-on"


def test_narrative_nested_lists_render():
    from market_research.render import split_narrative
    md = "## Gold miners (GDX)\n\n**Read.**\n- *Top:* one\n  - nested\n- two\n"
    html = split_narrative(md)["metals"]
    assert html.count("<ul>") == 2 and "<li>nested</li>" in html.replace("\n", "")


def test_treasury_topup_failure_is_a_warning(monkeypatch):
    import requests

    from market_research import sources

    def boom(kind, years):
        r = requests.Response()
        r.status_code = 404
        raise requests.HTTPError("404", response=r)

    monkeypatch.setattr(sources, "fetch_treasury_curve", boom)
    inst = [sources.Instrument("ust10", "10-year", "DGS10", "fred", "rates", "yield")]
    fred = pd.DataFrame({"ust10": [4.1, 4.2]}, index=pd.to_datetime(["2026-12-01", "2026-12-02"]))
    problems = []
    out, patched = sources.treasury_topup(fred, inst, pd.Timestamp("2026-12-03"), problems)
    assert patched == {} and out["ust10"].iloc[-1] == 4.2
    assert problems and "HTTP 404" in problems[0]
