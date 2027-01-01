"""Pure calculations on daily series: weekly closes, changes, z-scores, derived series, curve."""

from __future__ import annotations

import math
from datetime import datetime, time
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from .sources import Instrument

WEEK_RULE = "W-FRI"
Z_LOOKBACK_WEEKS = 52
NOTABLE_Z = 2.0
CORR_WEEKS = 26
STALE_DAYS = 3  # a series whose last print is >3 days before as-of is flagged stale

DERIVED = [
    Instrument("gold_silver", "Gold / silver ratio", "GC=F / SI=F", "derived", "precious", "price"),
    Instrument("copper_gold", "Copper / gold ratio (x1000)", "HG=F / GC=F", "derived", "industrial", "price"),
    Instrument("us2s10s", "2s10s curve", "DGS10 - DGS2", "derived", "rates", "spread"),
    Instrument("us3m10y", "3m10y curve", "DGS10 - DGS3MO", "derived", "rates", "spread"),
    Instrument("bfly_2s5s10s", "2s5s10s belly butterfly", "2*DGS5 - DGS2 - DGS10", "derived", "rates", "spread"),
    Instrument("sofr_effr", "SOFR − EFFR spread", "SOFR - EFFR", "derived", "rates", "spread"),
    Instrument("ust2_effr", "2y − EFFR policy gap", "DGS2 - EFFR", "derived", "rates", "spread"),
    Instrument("hy_ig_ratio", "HY / IG OAS ratio", "BAMLH0A0HYM2 / BAMLC0A0CM", "derived", "credit", "price"),
    Instrument("ccc_bb", "CCC − BB OAS decompression", "BAMLH0A3HYC - BAMLH0A1HYBB", "derived", "credit", "spread"),
    Instrument("nifty_usd", "Nifty 50 in USD", "^NSEI / INR=X", "derived", "equities_global", "price"),
    Instrument("gdx_gold", "GDX / gold ratio (x1000)", "GDX / GC=F", "derived", "gold_miners", "price"),
    Instrument("rsp_spy", "Equal-weight vs cap-weight S&P (RSP/SPY x100)", "RSP / SPY", "derived", "breadth", "price"),
]

# Derived diagnostic spreads/ratios kept out of notable/surprises so coverage checks stay focused.
DIAGNOSTIC_KEYS = frozenset({"bfly_2s5s10s", "sofr_effr", "ust2_effr", "hy_ig_ratio", "ccc_bb", "nifty_usd"})

CORR_KEYS = ["spx", "ndx", "rut", "sx5e", "gold", "gdx", "silver", "copper", "ust10", "real10", "dxy", "wti", "hyg"]

# Setups screen: sector + industry ETFs and miners, judged on a 50-trading-day range.
SCREEN_GROUPS = ("sectors", "industries", "gold_miners")
SCREEN_WINDOW = 50
SCREEN_HISTORY = 504  # ~2 years of rolling-range history for the tightness percentile
TIGHT_PCTILE = 35.0
CURVE_SNAPSHOTS = {"Now": None, "1W ago": pd.DateOffset(weeks=1), "1M ago": pd.DateOffset(months=1), "1Y ago": pd.DateOffset(years=1)}


DERIVED_DEPS = {
    "gold_silver": ("gold", "silver"),
    "copper_gold": ("copper", "gold"),
    "us2s10s": ("ust10", "ust2"),
    "us3m10y": ("ust10", "ust3m"),
    "bfly_2s5s10s": ("ust2", "ust5", "ust10"),
    "sofr_effr": ("sofr", "effr"),
    "ust2_effr": ("ust2", "effr"),
    "hy_ig_ratio": ("hy_oas", "ig_oas"),
    "ccc_bb": ("ccc_oas", "bb_oas"),
    "nifty_usd": ("nifty", "usdinr"),
    "gdx_gold": ("gdx", "gold"),
    "rsp_spy": ("rsp", "spy"),
}
US_EQUITY_GROUPS = {
    "equities_us", "sectors", "industries", "megacap_tech", "gold_miners",
    "pharma", "bond_etfs", "breadth", "regime_inputs",
}
NY_TZ = ZoneInfo("America/New_York")


def default_asof(now: datetime | None = None) -> pd.Timestamp:
    """Most recent completed trading week's Friday (US close = 16:30 New York)."""
    if now is None:
        now = datetime.now(NY_TZ)
    else:
        now = now.astimezone(NY_TZ) if now.tzinfo else now.replace(tzinfo=NY_TZ)
    today = pd.Timestamp(now.date())
    days_back = (today.weekday() - 4) % 7  # Friday = 4
    friday = today - pd.Timedelta(days=days_back)
    if days_back == 0 and now.time() < time(16, 30):
        friday -= pd.Timedelta(days=7)
    return friday


def week_end(date: pd.Timestamp) -> pd.Timestamp:
    """The Friday label of the W-FRI bin containing `date`."""
    return date + pd.Timedelta(days=(4 - date.weekday()) % 7)


def iso_week_label(asof: pd.Timestamp) -> str:
    y, w, _ = asof.isocalendar()
    return f"{y}-W{w:02d}"


def change(cur: float, base: float, unit: str) -> float:
    """% change for prices, bp change for yields/spreads (inputs in percent points)."""
    if cur is None or base is None or pd.isna(cur) or pd.isna(base):
        return math.nan
    if unit == "price":
        return (cur / base - 1.0) * 100.0 if base else math.nan
    return (cur - base) * 100.0


def value_on_or_before(s: pd.Series, date: pd.Timestamp) -> tuple[float, pd.Timestamp | None]:
    s = s.dropna()
    s = s[s.index <= date]
    if s.empty:
        return math.nan, None
    return float(s.iloc[-1]), s.index[-1]


def weekly_closes(daily: pd.DataFrame) -> pd.DataFrame:
    """Last available print in each Mon–Fri week, labelled by that week's Friday."""
    return daily.resample(WEEK_RULE).last()


def weekly_changes(weekly: pd.Series, unit: str) -> pd.Series:
    if unit == "price":
        return weekly.pct_change(fill_method=None) * 100.0
    return weekly.diff() * 100.0


def zscore_last(changes: pd.Series, asof_week: pd.Timestamp, lookback: int = Z_LOOKBACK_WEEKS) -> float:
    """z-score of the as-of week's change against the `lookback` weeks before it."""
    changes = changes.dropna()
    if asof_week not in changes.index:
        return math.nan
    hist = changes[changes.index < asof_week].tail(lookback)
    if len(hist) < 20:
        return math.nan
    sd = hist.std()
    if not sd or pd.isna(sd):
        return math.nan
    return float((changes.loc[asof_week] - hist.mean()) / sd)


def add_derived(daily: pd.DataFrame) -> pd.DataFrame:
    daily = daily.copy()

    def ratio(a: str, b: str, scale: float = 1.0) -> pd.Series:
        pair = daily[[a, b]].dropna()
        denom = pair[b].where(pair[b] != 0)
        return (pair[a] / denom * scale).reindex(daily.index)

    def spread(a: str, b: str) -> pd.Series:
        pair = daily[[a, b]].dropna()
        return (pair[a] - pair[b]).reindex(daily.index)

    if {"gold", "silver"} <= set(daily):
        daily["gold_silver"] = ratio("gold", "silver")
    if {"copper", "gold"} <= set(daily):
        daily["copper_gold"] = ratio("copper", "gold", 1000.0)
    if {"ust10", "ust2"} <= set(daily):
        daily["us2s10s"] = spread("ust10", "ust2")
    if {"ust10", "ust3m"} <= set(daily):
        daily["us3m10y"] = spread("ust10", "ust3m")
    if {"ust2", "ust5", "ust10"} <= set(daily):
        tri = daily[["ust2", "ust5", "ust10"]].dropna()
        daily["bfly_2s5s10s"] = (2.0 * tri["ust5"] - tri["ust2"] - tri["ust10"]).reindex(daily.index)
    if {"sofr", "effr"} <= set(daily):
        daily["sofr_effr"] = spread("sofr", "effr")
    if {"ust2", "effr"} <= set(daily):
        daily["ust2_effr"] = spread("ust2", "effr")
    if {"hy_oas", "ig_oas"} <= set(daily):
        daily["hy_ig_ratio"] = ratio("hy_oas", "ig_oas")
    if {"ccc_oas", "bb_oas"} <= set(daily):
        daily["ccc_bb"] = spread("ccc_oas", "bb_oas")
    if {"nifty", "usdinr"} <= set(daily):
        daily["nifty_usd"] = ratio("nifty", "usdinr")
    if {"gdx", "gold"} <= set(daily):
        daily["gdx_gold"] = ratio("gdx", "gold", 1000.0)
    if {"rsp", "spy"} <= set(daily):
        daily["rsp_spy"] = ratio("rsp", "spy", 100.0)
    return daily


def rsi(s: pd.Series, period: int = 14) -> float:
    """Wilder's RSI of the last observation."""
    s = s.dropna()
    if len(s) <= period:
        return math.nan
    delta = s.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / period, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / period, adjust=False).mean()
    avg_gain, avg_loss = float(gain.iloc[-1]), float(loss.iloc[-1])
    if avg_gain == 0 and avg_loss == 0:
        return 50.0
    if avg_loss == 0:
        return 100.0
    return float(100 - 100 / (1 + avg_gain / avg_loss))


def technicals(daily: pd.Series, asof: pd.Timestamp) -> dict:
    """Moving averages, slope of the 200-day and RSI for a price series."""
    s = daily.dropna()
    s = s[s.index <= asof]
    out = {k: math.nan for k in ("sma50", "sma200", "vs_50d", "vs_200d", "sma200_slope", "rsi14")}
    if len(s) < 50:
        return out
    last = float(s.iloc[-1])
    out["sma50"] = float(s.tail(50).mean())
    out["vs_50d"] = (last / out["sma50"] - 1) * 100
    if len(s) >= 200:
        out["sma200"] = float(s.tail(200).mean())
        out["vs_200d"] = (last / out["sma200"] - 1) * 100
        if len(s) >= 220:
            prev = float(s.iloc[:-20].tail(200).mean())
            out["sma200_slope"] = (out["sma200"] / prev - 1) * 100  # % change over ~1 month
    out["rsi14"] = rsi(s)
    return out


def _ret(s: pd.Series, asof: pd.Timestamp, offset: pd.DateOffset) -> float:
    last, _ = value_on_or_before(s, asof)
    base, _ = value_on_or_before(s, asof - offset)
    return change(last, base, "price")


def setup_metrics(s: pd.Series, spx: pd.Series, asof: pd.Timestamp, window: int = SCREEN_WINDOW) -> dict:
    """Consolidation / relative-strength read for one ETF on daily closes."""
    s = s.dropna()
    s = s[s.index <= asof]
    spx_clean = spx.dropna()
    spx_clean = spx_clean[spx_clean.index <= asof]
    if len(s) < window + 60 or spx_clean.empty:
        return {}
    hi_roll, lo_roll = s.rolling(window).max(), s.rolling(window).min()
    width = ((hi_roll - lo_roll) / ((hi_roll + lo_roll) / 2) * 100).dropna().tail(SCREEN_HISTORY)
    coil = width.iloc[:-1] if len(width) >= 2 else width
    coil_width = float(coil.iloc[-1])
    hi, lo, last = float(hi_roll.iloc[-1]), float(lo_roll.iloc[-1]), float(s.iloc[-1])
    common_end = min(s.index[-1], spx_clean.index[-1])
    rs_13w = _ret(s, common_end, pd.DateOffset(weeks=13)) - _ret(spx_clean, common_end, pd.DateOffset(weeks=13))
    rs_4w = _ret(s, common_end, pd.DateOffset(weeks=4)) - _ret(spx_clean, common_end, pd.DateOffset(weeks=4))
    if pd.isna(rs_13w) or pd.isna(rs_4w):
        quad = "n/a"
    elif rs_13w >= 0:
        quad = "Leading" if rs_4w >= 0 else "Weakening"
    else:
        quad = "Improving" if rs_4w >= 0 else "Lagging"
    return {
        "range_pct": coil_width,
        "range_pctile": float((coil <= coil_width).mean() * 100),
        "range_pos": (last - lo) / (hi - lo) if hi > lo else math.nan,
        "range_hi": hi,
        "range_lo": lo,
        "rs_13w": rs_13w,
        "rs_4w": rs_4w,
        "quadrant": quad,
    }


def classify_setup(m: dict) -> str:
    """Rules (first match wins); documented on the dashboard's Method section."""
    vs200, pct, pos = m.get("vs_200d", math.nan), m.get("range_pctile", math.nan), m.get("range_pos", math.nan)
    rs4, rs13 = m.get("rs_4w", math.nan), m.get("rs_13w", math.nan)
    if any(pd.isna(v) for v in (pct, pos)):
        return "n/a"
    above200 = not pd.isna(vs200) and vs200 > 0
    below200 = not pd.isna(vs200) and vs200 <= 0
    if pos >= 0.97 and pct <= 50 and above200:
        return "Breaking out"
    if pct <= TIGHT_PCTILE and pos >= 0.6 and above200:
        return "Coiled near highs"
    if not pd.isna(vs200) and -8 <= vs200 <= 3 and not pd.isna(rs4) and not pd.isna(rs13) and rs4 > 0 and rs13 < 0:
        return "Basing, RS turning up"
    if pct <= TIGHT_PCTILE and pos <= 0.4:
        return "Coiled near lows"
    if pos <= 0.03 and below200:
        return "Breaking down"
    if above200 and not pd.isna(rs13) and rs13 > 0:
        return "Uptrend"
    return "No setup"


SETUP_ORDER = ["Breaking out", "Coiled near highs", "Basing, RS turning up", "Coiled near lows",
               "Uptrend", "No setup", "Breaking down", "n/a"]


def beta(y: pd.Series, x: pd.Series, asof: pd.Timestamp, weeks: int = 52) -> float:
    """OLS beta of weekly % changes of y on x."""
    df = pd.DataFrame({"y": weekly_changes(y, "price"), "x": weekly_changes(x, "price")}).dropna()
    df = df[df.index <= week_end(asof)].tail(weeks)
    if len(df) < 20 or df["x"].var() == 0:
        return math.nan
    return float(df["y"].cov(df["x"]) / df["x"].var())


def _sig(name: str, reading: str, status: str, flip: str, why: str) -> dict:
    return {"name": name, "reading": reading, "status": status, "flip": flip, "why": why}


def regime_signals(daily: pd.DataFrame, by_key: dict, asof: pd.Timestamp) -> dict:
    """Eight rules-based market-state signals. Thresholds are conventional, not optimised."""
    sigs = []
    spx = by_key.get("spx", {})
    if spx.get("sma200") is not None and not pd.isna(spx.get("sma200")):
        v = spx["vs_200d"]
        slope = spx.get("sma200_slope")
        has_slope = slope is not None and not pd.isna(slope)
        slope_txt = f"; 200-day slope {slope:+.1f}%/mo" if has_slope else ""
        status = "supportive" if v > 0 and has_slope and slope > 0 else ("caution" if v < 0 else "neutral")
        sigs.append(_sig("Long-term trend", f"S&P 500 {v:+.1f}% vs 200-day ({spx['sma200']:,.0f}){slope_txt}",
                         status,
                         f"Close below {spx['sma200']:,.0f} (200-day) turns this to caution" if v > 0 else f"Reclaiming {spx['sma200']:,.0f}",
                         "Most major drawdowns unfold below a falling 200-day average; above a rising one, dips have tended to be bought."))
    if spx.get("sma50") is not None and not pd.isna(spx.get("sma50")):
        v = spx["vs_50d"]
        sigs.append(_sig("Short-term trend", f"S&P 500 {v:+.1f}% vs 50-day ({spx['sma50']:,.0f})",
                         "supportive" if v > 1 else ("caution" if v < -1 else "neutral"),
                         f"Sustained close above {spx['sma50']:,.0f}" if v <= 1 else f"Close back below {spx['sma50']:,.0f}",
                         "Reclaiming the 50-day after a correction is the first sign a bounce is becoming a trend; failing there marks a bear-market rally."))
    if spx.get("from_hi") is not None and not pd.isna(spx["from_hi"]):
        v = spx["from_hi"]
        sigs.append(_sig("Drawdown", f"S&P 500 {v:+.1f}% from 52-week high",
                         "supportive" if v > -5 else ("neutral" if v > -10 else "caution"),
                         "Back within 5% of the high" if v <= -5 else "A drop beyond -10% (correction)",
                         "Depth of drawdown sets the asymmetry: deeper drawdowns raise forward returns on average but also the odds of further downside."))
    sec = [by_key[k] for k in ("xlk", "xlc", "xly", "xlf", "xli", "xlv", "xlp", "xle", "xlb", "xlu", "xlre") if k in by_key]
    sec_ok = [r for r in sec if r.get("vs_200d") is not None and not pd.isna(r["vs_200d"])]
    if sec_ok:
        share = sum(r["vs_200d"] > 0 for r in sec_ok) / len(sec_ok) * 100
        sigs.append(_sig("Breadth", f"{share:.0f}% of the {len(sec_ok)} sectors above their 200-day",
                         "supportive" if share >= 70 else ("neutral" if share >= 40 else "caution"),
                         "≥70% of sectors above 200-day" if share < 70 else "Falling below 40%",
                         "Rallies led by a few names are fragile; broad participation is what durable advances are made of."))
    vix, vix3m = by_key.get("vix", {}).get("last"), by_key.get("vix3m", {}).get("last")
    vix = None if vix is None or pd.isna(vix) else vix
    vix3m = None if vix3m is None or pd.isna(vix3m) else vix3m
    if vix is not None:
        sigs.append(_sig("Volatility", f"VIX {vix:.1f}",
                         "supportive" if vix < 18 else ("neutral" if vix <= 25 else "caution"),
                         "VIX below 18" if vix >= 18 else "VIX above 25",
                         "Implied volatility measures how much protection costs; sustained readings above ~25 accompany disorderly markets."))
    if vix is not None and vix3m:
        ratio_v = vix / vix3m
        sigs.append(_sig("Vol term structure", f"VIX / VIX3M = {ratio_v:.2f}",
                         "supportive" if ratio_v < 0.9 else ("neutral" if ratio_v <= 1.0 else "caution"),
                         "Ratio below 0.90 (normal contango)" if ratio_v >= 0.9 else "Ratio above 1.0 (backwardation = acute stress)",
                         "When near-term fear exceeds 3-month fear the market is in acute stress; normal upward slope signals calm."))
    hy = by_key.get("hy_oas", {})
    if hy.get("last") is not None and not pd.isna(hy["last"]) and "hy_oas" in daily:
        lvl = hy["last"] * 100
        base = value_on_or_before(daily["hy_oas"], asof - pd.DateOffset(weeks=4))[0] * 100
        if not pd.isna(base):
            d4 = lvl - base
            sigs.append(_sig("Credit", f"HY OAS {lvl:.0f} bp ({d4:+.0f} bp over 4 weeks)",
                             "supportive" if d4 < -15 else ("neutral" if d4 <= 25 else "caution"),
                             f"Spreads tightening below {base - 15:.0f} bp" if d4 >= -15
                             else f"Widening >25 bp over 4 weeks (above {base + 25:.0f} bp)",
                             "Credit investors are senior to equity holders and often reprice risk first; equity rallies without credit confirmation are suspect."))
    two = by_key.get("ust2", {})
    if two.get("chg_3m") is not None and not pd.isna(two["chg_3m"]):
        d = two["chg_3m"]
        r10 = by_key.get("real10", {}).get("last")
        r10_txt = f"; 10y real {r10:.2f}%" if r10 is not None and not pd.isna(r10) else ""
        sigs.append(_sig("Monetary policy", f"2-year yield {two['last']:.2f}% ({d:+.0f} bp over 3 months){r10_txt}",
                         "supportive" if d < -25 else ("neutral" if d <= 25 else "caution"),
                         "2-year falling >25 bp in 3 months (easing priced)" if d >= -25 else "2-year rising >25 bp in 3 months",
                         "The 2-year tracks expected Fed policy; a rising 2-year means tightening is still being priced, which compresses valuations."))
    score = sum({"supportive": 1, "neutral": 0, "caution": -1}[s["status"]] for s in sigs)
    cutoff = max(1, round(len(sigs) * 3 / 8)) if sigs else 3
    label = "Risk-on" if score >= cutoff else ("Risk-off" if score <= -cutoff else "Mixed / transitional")
    return {"signals": sigs, "score": score, "max": len(sigs), "label": label}


def instrument_metrics(
    daily: pd.Series,
    weekly: pd.Series,
    unit: str,
    asof: pd.Timestamp,
    fy_end_year: int | None = None,
) -> dict:
    last, last_date = value_on_or_before(daily, asof)
    out: dict = {"last": last, "last_date": last_date.strftime("%Y-%m-%d") if last_date is not None else None}
    if last_date is None:
        return out | {k: math.nan for k in ("chg_1w", "chg_1m", "chg_3m", "chg_ytd", "chg_1y", "z_1w")}

    if fy_end_year is not None:
        ytd_cur, _ = value_on_or_before(daily, pd.Timestamp(year=fy_end_year, month=12, day=31))
        ytd_base_date = pd.Timestamp(year=fy_end_year - 1, month=12, day=31)
    else:
        ytd_cur = last
        ytd_base_year = (
            last_date.year - 1
            if (asof.month == 1 and asof.day == 1 and last_date.year < asof.year)
            else asof.year - 1
        )
        ytd_base_date = pd.Timestamp(year=ytd_base_year, month=12, day=31)
    prev_week_end = asof - pd.Timedelta(days=7)
    bases = {
        "chg_1w": prev_week_end,
        "chg_1m": asof - pd.DateOffset(months=1),
        "chg_3m": asof - pd.DateOffset(months=3),
        "chg_1y": asof - pd.DateOffset(years=1),
    }
    for name, date in bases.items():
        base, _ = value_on_or_before(daily, date)
        out[name] = change(last, base, unit)
    ytd_base, _ = value_on_or_before(daily, ytd_base_date)
    out["chg_ytd"] = change(ytd_cur, ytd_base, unit)

    window = daily.dropna()
    window = window[(window.index > asof - pd.DateOffset(years=1)) & (window.index <= asof)]
    out["hi_52w"] = float(window.max()) if len(window) else math.nan
    out["lo_52w"] = float(window.min()) if len(window) else math.nan
    out["from_hi"] = change(last, out["hi_52w"], unit)
    out["from_lo"] = change(last, out["lo_52w"], unit)

    out["z_1w"] = zscore_last(weekly_changes(weekly, unit), week_end(asof))
    out["notable"] = bool(not pd.isna(out["z_1w"]) and abs(out["z_1w"]) >= NOTABLE_Z)
    out["stale"] = bool((asof - last_date).days > STALE_DAYS)
    return out


def curve_snapshots(daily: pd.DataFrame, instruments: list[Instrument], asof: pd.Timestamp) -> dict:
    tenors = sorted((i for i in instruments if i.tenor is not None), key=lambda i: i.tenor)
    out = {"tenors": [i.tenor for i in tenors], "labels": [i.label for i in tenors], "series": {}}
    for name, offset in CURVE_SNAPSHOTS.items():
        date = asof if offset is None else asof - offset
        out["series"][name] = [value_on_or_before(daily[i.key], date)[0] if i.key in daily else math.nan for i in tenors]
    return out


def correlation(weekly: pd.DataFrame, units: dict[str, str], asof: pd.Timestamp, weeks: int = CORR_WEEKS) -> dict:
    keys = [k for k in CORR_KEYS if k in weekly]
    chg = pd.DataFrame({k: weekly_changes(weekly[k], units[k]) for k in keys})
    chg = chg[chg.index <= week_end(asof)].tail(weeks)
    corr = chg.corr()
    return {"keys": keys, "weeks": weeks, "matrix": corr.round(2).values.tolist()}


RECENT_KEYS = ("spx", "ndx", "rut", "nifty", "gold", "gdx", "ust10", "ust2", "dxy", "vix", "hy_oas")


def recent_daily(daily: pd.DataFrame, asof: pd.Timestamp, days: int = 30) -> dict:
    """Last ~6 weeks of daily closes for the annotated 'this week in context' chart."""
    cols = [k for k in RECENT_KEYS if k in daily]
    d = daily.loc[daily.index <= asof, cols].dropna(how="all").tail(days)
    return {"dates": [x.strftime("%Y-%m-%d") for x in d.index],
            **{k: [None if pd.isna(v) else round(float(v), 4) for v in d[k]] for k in cols}}


def to_jsonable(obj):
    """Non-finite floats (NaN/Inf) -> None recursively so json.dump writes valid JSON null."""
    if isinstance(obj, (bool, np.bool_)):
        return bool(obj)
    if isinstance(obj, np.integer):
        return int(obj)
    if isinstance(obj, (float, np.floating)):
        v = float(obj)
        return None if not math.isfinite(v) else round(v, 4)
    if isinstance(obj, dict):
        return {k: to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [to_jsonable(v) for v in obj]
    return obj


def build_snapshot(
    daily: pd.DataFrame,
    instruments: list[Instrument],
    groups: dict,
    asof: pd.Timestamp,
    patched: dict[str, list[str]] | None = None,
    cfg: dict | None = None,
    prev_snapshot: dict | None = None,
) -> tuple[dict, pd.DataFrame]:
    """Compute the full weekly snapshot. Returns (snapshot dict, weekly closes frame)."""
    from . import analytics  # local import: analytics depends on this module

    patched = patched or {}
    cfg = cfg or {}
    daily = add_derived(daily[daily.index <= asof])
    weekly = weekly_closes(daily)
    universe = instruments + [d for d in DERIVED if d.key in daily]
    units = {i.key: i.unit for i in universe}

    asof_str = asof.strftime("%Y-%m-%d")
    from .us_calendar import last_us_session

    expected = last_us_session(asof)
    expected_str = f"{expected:%Y-%m-%d}"
    spx_last_date = value_on_or_before(daily["spx"], asof)[1] if "spx" in daily else None
    fy_end_year = (
        spx_last_date.year
        if (asof.month == 1 and asof.day == 1 and spx_last_date is not None and spx_last_date.year < asof.year)
        else None
    )
    rows, warnings = [], []
    for inst in universe:
        if inst.key not in daily or daily[inst.key].dropna().empty:
            warnings.append(f"No data for {inst.label} ({inst.symbol}).")
            continue
        m = instrument_metrics(daily[inst.key], weekly[inst.key], inst.unit, asof, fy_end_year=fy_end_year)
        m["prelim"] = inst.key in patched or any(dep in patched for dep in DERIVED_DEPS.get(inst.key, ()))
        if inst.unit == "price" and inst.source != "derived":
            m |= technicals(daily[inst.key], asof)
        if inst.group in SCREEN_GROUPS and inst.source != "derived" and "spx" in daily:
            m |= setup_metrics(daily[inst.key], daily["spx"], asof)
            m["setup"] = classify_setup(m)
        if m.get("stale"):
            warnings.append(f"{inst.label} ({inst.symbol}) last printed {m['last_date']} — stale vs as-of {asof_str}.")
        elif (inst.source == "yf"
              and (inst.group in US_EQUITY_GROUPS or inst.key == "gld")
              and m.get("last_date") is not None and m["last_date"] < expected_str):
            warnings.append(f"{inst.label} ({inst.symbol}) last printed {m['last_date']} — lagged vs open US session {expected_str}.")
        rows.append({"key": inst.key, "label": inst.label, "symbol": inst.symbol, "source": inst.source,
                     "group": inst.group, "unit": inst.unit} | m)

    by_key = {r["key"]: r for r in rows}
    sectors = [r for r in rows if r["group"] == "sectors" and not pd.isna(r["chg_1w"])]
    if all(k in daily and not daily[k].dropna().loc[:asof].empty for k in ("ust10", "real10", "be10")):
        common_10y = min(daily[k].dropna().loc[:asof].index[-1] for k in ("ust10", "real10", "be10"))
        decomp = {
            k: change(
                value_on_or_before(daily[k], common_10y)[0],
                value_on_or_before(daily[k], common_10y - pd.Timedelta(days=7))[0],
                "yield",
            )
            for k in ("ust10", "real10", "be10")
        }
    else:
        decomp = {k: by_key.get(k, {}).get("chg_1w", math.nan) for k in ("ust10", "real10", "be10")}
    screen = sorted((r for r in rows if r.get("setup")),
                    key=lambda r: (SETUP_ORDER.index(r["setup"]),
                                   r.get("range_pctile") if r.get("range_pctile") is not None else 100))
    miners = {k: beta(weekly[k], weekly["gold"], asof) for k in ("gdx", "gdxj") if {k, "gold"} <= set(weekly)}
    history = analytics.regime_history(daily, asof)

    screen_keys = [r["key"] for r in screen]
    snapshot = {
        "week": iso_week_label(asof),
        "asof": asof.strftime("%Y-%m-%d"),
        "generated_at": datetime.now(ZoneInfo("UTC")).strftime("%Y-%m-%d %H:%M UTC"),
        "groups": groups,
        "instruments": rows,
        "notable": [r["key"] for r in sorted(
            (r for r in rows if r.get("notable") and r["group"] not in ("regime_inputs", "breadth")
             and r["key"] not in DIAGNOSTIC_KEYS), key=lambda r: -abs(r["z_1w"]))],
        "breadth": {"sectors_up": sum(r["chg_1w"] > 0 for r in sectors), "sectors_total": len(sectors)},
        "decomp_10y": {"nominal_bp": decomp["ust10"], "real_bp": decomp["real10"], "breakeven_bp": decomp["be10"]},
        "curve": curve_snapshots(daily, instruments, asof),
        "correlation": correlation(weekly, units, asof),
        "corr_breaks": analytics.corr_breaks(weekly, units, asof),
        "vol": analytics.vol_context(daily, asof),
        "breadth_internals": analytics.breadth_internals(daily, weekly, asof),
        "rotation_trails": analytics.rotation_trails(daily, daily["spx"], screen_keys, asof) if "spx" in daily else {},
        "z_dist": analytics.z_distribution(rows),
        "regime": regime_signals(daily, by_key, asof),
        "regime_history": history,
        "regime_flips": analytics.regime_flips(history),
        "surprises": analytics.surprises(rows),
        "week_days": analytics.week_days(daily, asof),
        "recent_daily": recent_daily(daily, asof),
        "diversification": analytics.diversification(
            daily, weekly, cfg.get("diversification", {}).get("base", []),
            cfg.get("diversification", {}).get("candidates", []), asof, {r["key"]: r["label"] for r in rows}),
        "watchlist": cfg.get("watchlist", {}),
        "screen": screen_keys,
        "miners_beta": miners,
        "prelim": patched,
        "warnings": warnings,
    }
    snapshot["contradictions"] = analytics.contradictions(snapshot)
    snapshot["wow_ledger"] = analytics.wow_ledger(snapshot, prev_snapshot)
    return to_jsonable(snapshot), weekly
