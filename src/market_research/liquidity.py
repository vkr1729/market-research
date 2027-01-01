"""US liquidity & funding plumbing, yield-curve regime, turn-spike calendar,
and deflated Pre-2022 Gold Macro Benchmark (+ stationary Δ26w check).

Pure, deterministic calculations over already-fetched series. Kept separate from
the 8-signal Market Regime so historical regime scores stay directly comparable.
"""

from __future__ import annotations

import math
import re
from datetime import date, timedelta

import numpy as np
import pandas as pd

from .metrics import change, to_jsonable, value_on_or_before

TRAIN_START = pd.Timestamp("2010-01-01")
TRAIN_END = pd.Timestamp("2021-12-31")
GDP_LAG_DAYS = 125
CPI_LAG_DAYS = 45
RESERVES_AMPLE_PCT = 10.0
RESERVES_SCARCE_PCT = 8.0
CURVE_FLAT_BP = 5.0
NET_LIQ_GDP_BAND = 0.005  # ±0.5% of latest lagged GDP
NET_LIQ_FALLBACK_BAND_B = 150.0


# ---------------- calendar & release-lag gates ----------------
def _observed(d: date) -> date:
    if d.weekday() == 5:
        return d - timedelta(days=1)
    if d.weekday() == 6:
        return d + timedelta(days=1)
    return d


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    offset = (weekday - first.weekday()) % 7
    return first + timedelta(days=offset + 7 * (n - 1))


def _easter_sunday(year: int) -> date:
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    ell = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * ell) // 451
    month, day = divmod(h + ell - 7 * m + 114, 31)
    return date(year, month, day + 1)


def is_bond_market_holiday(ts: pd.Timestamp) -> bool:
    """US Treasury/repo desk closures (US equity holidays + Columbus & Veterans Day)."""
    d = ts.date() if isinstance(ts, pd.Timestamp) else ts
    y = d.year
    last_may = _nth_weekday(y, 5, 0, 5)
    memorial = last_may if last_may.month == 5 else _nth_weekday(y, 5, 0, 4)
    holidays = {
        _observed(date(y, 1, 1)),
        _nth_weekday(y, 1, 0, 3),  # MLK Day
        _nth_weekday(y, 2, 0, 3),  # Presidents' Day
        _easter_sunday(y) - timedelta(days=2),  # Good Friday
        memorial,
        _observed(date(y, 6, 19)) if y >= 2021 else date(y, 12, 25),
        _observed(date(y, 7, 4)),
        _nth_weekday(y, 9, 0, 1),  # Labor Day
        _nth_weekday(y, 10, 0, 2),  # Columbus Day (bond desk closed)
        _observed(date(y, 11, 11)),  # Veterans Day (bond desk closed)
        _nth_weekday(y, 11, 3, 4),  # Thanksgiving
        _observed(date(y, 12, 25)),
    }
    return d in holidays


def _is_bond_bday(d: date) -> bool:
    return d.weekday() < 5 and not is_bond_market_holiday(pd.Timestamp(d))


def _month_turn_bdays(year: int, month: int) -> tuple[date, date]:
    start = date(year, month, 1)
    if month == 12:
        end = date(year, 12, 31)
    else:
        end = date(year, month + 1, 1) - timedelta(days=1)
    first = start
    while not _is_bond_bday(first):
        first += timedelta(days=1)
    last = end
    while not _is_bond_bday(last):
        last -= timedelta(days=1)
    return first, last


def _tax_bday(year: int, month: int) -> date:
    d = date(year, month, 15)
    while not _is_bond_bday(d):
        d += timedelta(days=1)
    return d


def turn_tag(ts: pd.Timestamp | date) -> str | None:
    """Tag routine funding-turn dates: last/first bond business day (T+1 spillover) + corporate tax dates."""
    d = ts.date() if isinstance(ts, pd.Timestamp) else ts
    first, last = _month_turn_bdays(d.year, d.month)
    if (d.month == 12 and d == last) or (d.month == 1 and d == first):
        return "year-end turn"
    if (d.month in (3, 6, 9) and d == last) or (d.month in (4, 7, 10) and d == first):
        return "quarter-end turn"
    if d == last or d == first:
        return "month-end turn"
    if d.month in (3, 4, 6, 9, 12) and d == _tax_bday(d.year, d.month):
        return "tax/settlement"
    return None


def last_h41_wednesday(asof: pd.Timestamp, h41_released_today: bool = True) -> pd.Timestamp:
    """Latest H.4.1 Wednesday observation published on/before `asof` (released Thu 16:30 ET; Fri if Thu is a holiday).

    Pass `h41_released_today=False` when evaluating an intraday Thursday before 16:30 ET.
    """
    asof = pd.Timestamp(asof).normalize()
    days_since_thu = (asof.weekday() - 3) % 7
    last_thu = asof - pd.Timedelta(days=days_since_thu)
    if days_since_thu == 0 and (not h41_released_today or is_bond_market_holiday(last_thu)):
        last_thu -= pd.Timedelta(days=7)
    return last_thu - pd.Timedelta(days=1)


def gdp_cutoff(asof: pd.Timestamp) -> pd.Timestamp:
    """BEA Advance GDP is released ~120d after the YYYY-MM-01 quarter stamp."""
    return pd.Timestamp(asof).normalize() - pd.Timedelta(days=GDP_LAG_DAYS)


def cpi_cutoff(asof: pd.Timestamp) -> pd.Timestamp:
    """BLS CPI is released ~40–45d after the YYYY-MM-01 month stamp."""
    return pd.Timestamp(asof).normalize() - pd.Timedelta(days=CPI_LAG_DAYS)


# ---------------- curve regime (descriptive, not scored) ----------------
def curve_regime(daily: pd.DataFrame, asof: pd.Timestamp) -> dict | None:
    """Classify the 2s10s curve over a 3-month window with strict inversion precedence."""
    if not {"ust10", "ust2"} <= set(daily):
        return None
    pair = daily[["ust10", "ust2"]].dropna()
    pair = pair[pair.index <= asof]
    if pair.empty:
        return None
    spread = (pair["ust10"] - pair["ust2"]) * 100.0  # bp
    last_dt = pair.index[-1]
    sp_now = float(spread.iloc[-1])
    u10_now = float(pair["ust10"].iloc[-1])
    u2_now = float(pair["ust2"].iloc[-1])
    ref_dt = last_dt - pd.DateOffset(months=3)
    sp_base, _ = value_on_or_before(spread, ref_dt)
    u10_base, _ = value_on_or_before(pair["ust10"], ref_dt)
    u2_base, _ = value_on_or_before(pair["ust2"], ref_dt)
    if any(pd.isna(x) for x in (sp_base, u10_base, u2_base)):
        d3m = d10 = d2 = math.nan
        shape = "Insufficient history"
    else:
        d3m = sp_now - sp_base
        d10 = (u10_now - u10_base) * 100.0
        d2 = (u2_now - u2_base) * 100.0
        if abs(d3m) <= CURVE_FLAT_BP:
            shape = "Flat / sideways"
        elif d2 * d10 < 0:
            shape = "Twist steepening" if d3m > 0 else "Twist flattening"
        elif d3m < -CURVE_FLAT_BP:
            shape = "Bear flattening" if d2 > 0 else "Bull flattening"
        else:
            shape = "Bull steepening" if d2 < 0 else "Bear steepening"
    inverted = sp_now < 0
    label = f"Inverted · {shape}" if inverted else shape
    wk = spread.resample("W-FRI").last().dropna().tail(105)
    return {
        "label": label,
        "shape": shape,
        "inverted": inverted,
        "spread_bp": sp_now,
        "d3m_bp": d3m,
        "d2y_bp": d2,
        "d10y_bp": d10,
        "asof": last_dt.strftime("%Y-%m-%d"),
        "history": {
            "dates": [d.strftime("%Y-%m-%d") for d in wk.index],
            "values": [round(float(v), 1) for v in wk.values],
        },
    }


LIQUIDITY_SIGNALS = ("SOFR − IORB", "SRF usage", "Reserves / GDP", "Fed Net Liquidity")
FRED_LIQ_H41_COLS = ("walcl", "wdtgal", "wlrral", "wresbal")
FRED_LIQ_EXPORT_COLS = (*FRED_LIQ_H41_COLS, "iorb")


def _export_fred_liq(fred_liq: pd.DataFrame, asof: pd.Timestamp) -> dict:
    """Export latest levels, observation dates, and 1w/13w deltas for core FRED liquidity series.

    Missing or empty columns fail softly with `None` so callers never fabricate values.
    Native units are preserved (`*_latest`: $M for H.4.1 balance-sheet items, % for IORB);
    scaled convenience keys (`*_latest_t`, `*_latest_b`, `*_d1w_b`, `*_d13w_b`, `*_d*_bp`)
    are included alongside `units` for unambiguous schematic binding.
    """
    h41_cap = last_h41_wednesday(asof)
    out: dict = {}
    for col in FRED_LIQ_EXPORT_COLS:
        cap = h41_cap if col in FRED_LIQ_H41_COLS else asof
        s = fred_liq[col].dropna() if col in fred_liq else pd.Series(dtype="float64")
        if not s.empty:
            s = s[s.index <= cap].sort_index()
        if col == "iorb":
            if s.empty:
                out |= {
                    f"{col}_latest": None,
                    f"{col}_date": None,
                    f"{col}_d1w_bp": None,
                    f"{col}_d13w_bp": None,
                }
                continue
            last_dt = s.index[-1]
            cur = float(s.iloc[-1])
            b1, _ = value_on_or_before(s, last_dt - pd.Timedelta(days=7))
            b13, _ = value_on_or_before(s, last_dt - pd.Timedelta(days=91))
            out |= {
                f"{col}_latest": round(cur, 4),
                f"{col}_date": last_dt.strftime("%Y-%m-%d"),
                f"{col}_d1w_bp": round((cur - float(b1)) * 100.0, 1) if not pd.isna(b1) else None,
                f"{col}_d13w_bp": round((cur - float(b13)) * 100.0, 1) if not pd.isna(b13) else None,
            }
        else:
            is_t = col in ("walcl", "wresbal")
            scale_key = f"{col}_latest_t" if is_t else f"{col}_latest_b"
            if s.empty:
                out |= {
                    f"{col}_latest": None,
                    scale_key: None,
                    f"{col}_date": None,
                    f"{col}_d1w_b": None,
                    f"{col}_d13w_b": None,
                }
                continue
            last_dt = s.index[-1]
            cur = float(s.iloc[-1])
            b1, _ = value_on_or_before(s, last_dt - pd.Timedelta(days=7))
            b13, _ = value_on_or_before(s, last_dt - pd.Timedelta(days=91))
            out |= {
                f"{col}_latest": round(cur, 1),
                scale_key: round(cur / (1e6 if is_t else 1e3), 4 if is_t else 2),
                f"{col}_date": last_dt.strftime("%Y-%m-%d"),
                f"{col}_d1w_b": round((cur - float(b1)) / 1e3, 1) if not pd.isna(b1) else None,
                f"{col}_d13w_b": round((cur - float(b13)) / 1e3, 1) if not pd.isna(b13) else None,
            }
    out["units"] = {
        "walcl": "USD millions (FRED native); _t = USD trillions; _d1w_b/_d13w_b = USD billions",
        "wdtgal": "USD millions (FRED native); _b = USD billions; _d1w_b/_d13w_b = USD billions",
        "wlrral": "USD millions (FRED native); _b = USD billions; _d1w_b/_d13w_b = USD billions",
        "wresbal": "USD millions (FRED native); _t = USD trillions; _d1w_b/_d13w_b = USD billions",
        "iorb": "percent; _d1w_bp/_d13w_bp = basis points",
    }
    return out


_GDP_QUARTER_MAP = {"01": "Q1", "04": "Q2", "07": "Q3", "10": "Q4"}
_GDP_STAMP_RE = re.compile(r"^(\d{4})-(01|04|07|10)-01$")


def format_gdp_quarter(date_str: str) -> str:
    """Convert BEA quarter-start stamps (`2026-07-01`) into clean labels (`Q3 2026`)."""
    m = _GDP_STAMP_RE.match(str(date_str).strip())
    if not m:
        return str(date_str)
    return f"{_GDP_QUARTER_MAP[m.group(2)]} {m.group(1)}"


# ---------------- helpers for liquidity signals ----------------
def _sig(name: str, reading: str, status: str, flip: str, why: str, **extra) -> dict:
    return {"name": name, "reading": reading, "status": status, "flip": flip, "why": why} | extra


def _exact_sofr_iorb(fred_liq: pd.DataFrame, asof: pd.Timestamp) -> pd.DataFrame:
    if not {"sofr", "iorb"} <= set(fred_liq):
        return pd.DataFrame(columns=["sofr", "iorb", "spread_bp", "turn"])
    df = fred_liq[["sofr", "iorb"]].dropna()
    df = df[df.index <= asof].copy()
    if df.empty:
        return pd.DataFrame(columns=["sofr", "iorb", "spread_bp", "turn"])
    df["spread_bp"] = (df["sofr"] - df["iorb"]) * 100.0
    df["turn"] = [turn_tag(d) for d in df.index]
    return df


def _reserves_gdp_frame(fred_liq: pd.DataFrame, asof: pd.Timestamp) -> tuple[pd.DataFrame, str | None, str | None]:
    if not {"wresbal", "gdp"} <= set(fred_liq):
        return pd.DataFrame(columns=["wresbal", "gdp", "pct"]), None, None
    h41_cap = last_h41_wednesday(asof)
    res = fred_liq["wresbal"].dropna()
    res = res[res.index <= h41_cap]
    gdp = fred_liq["gdp"].dropna()
    gdp = gdp[gdp.index <= gdp_cutoff(asof)]
    if res.empty or gdp.empty:
        return pd.DataFrame(columns=["wresbal", "gdp", "pct"]), None, None
    res_df = pd.DataFrame({"date": res.index, "wresbal": res.values}).sort_values("date")
    gdp_df = pd.DataFrame({"gdp_avail": gdp.index + pd.Timedelta(days=GDP_LAG_DAYS), "gdp": gdp.values}).sort_values("gdp_avail")
    merged = pd.merge_asof(res_df, gdp_df, left_on="date", right_on="gdp_avail", direction="backward").dropna(subset=["gdp"])
    if merged.empty:
        return pd.DataFrame(columns=["wresbal", "gdp", "pct"]), None, None
    merged["pct"] = merged["wresbal"] / (merged["gdp"] * 10.0)
    merged = merged.set_index("date")[["wresbal", "gdp", "pct"]]
    return merged, res.index[-1].strftime("%Y-%m-%d"), gdp.index[-1].strftime("%Y-%m-%d")


def _coarse_pace(pct_series: pd.Series) -> tuple[str | None, float]:
    """Coarse illustrative linear pace to 8% over trailing 26 weeks (never decimal months)."""
    s = pct_series.dropna().tail(26)
    if len(s) < 18:
        return None, math.nan
    cur = float(s.iloc[-1])
    x = np.arange(len(s), dtype=float)
    slope = float(np.polyfit(x, s.values, 1)[0])  # pp per week
    if cur <= RESERVES_SCARCE_PCT or slope >= 0:
        return None, slope
    weeks = (cur - RESERVES_SCARCE_PCT) / abs(slope)
    if weeks < 26:
        bucket = "< 6 mo"
    elif weeks < 52:
        bucket = "6–12 mo"
    else:
        bucket = "> 12 mo"
    return bucket, slope


def _net_liquidity_series(fred_liq: pd.DataFrame, asof: pd.Timestamp) -> pd.Series:
    need = {"walcl", "wdtgal", "wlrral"}
    if not need <= set(fred_liq):
        return pd.Series(dtype="float64", index=pd.DatetimeIndex([]))
    h41_cap = last_h41_wednesday(asof)
    df = fred_liq[list(need)].dropna()
    df = df[df.index <= h41_cap]
    if df.empty:
        return pd.Series(dtype="float64", index=pd.DatetimeIndex([]))
    return (df["walcl"] - df["wdtgal"] - df["wlrral"]) / 1e6  # $T (all $M, Wed level)


def _score_at(
    fred_liq: pd.DataFrame,
    srf_df: pd.DataFrame | None,
    asof: pd.Timestamp,
    srf_source: str,
) -> tuple[list[dict], int | None, int, str, dict]:
    """Evaluate the 4 liquidity signals at date `asof`. Returns (signals, score, max_n, label, meta)."""
    sigs: list[dict] = []
    meta: dict = {"known_pcts": []}

    # 1. SOFR - IORB (trailing 5d median ex-turns; exact date match only)
    si = _exact_sofr_iorb(fred_liq, asof)
    if not si.empty:
        raw_bp = float(si["spread_bp"].iloc[-1])
        raw_dt = si.index[-1]
        raw_turn = turn_tag(raw_dt)
        ex = si[si["turn"].isna()].tail(5)
        scored_bp = float(ex["spread_bp"].median()) if not ex.empty else raw_bp
        status = "supportive" if scored_bp <= 0 else ("neutral" if scored_bp <= 5 else "caution")
        sigs.append(_sig(
            "SOFR − IORB",
            f"5d ex-turn median {scored_bp:+.1f} bp · latest {raw_bp:+.1f} bp on {raw_dt:%b %d}",
            status,
            "5d ex-turn median > +5 bp (stress) or ≤ 0 bp (ample)" if status == "neutral"
            else ("5d ex-turn median rising above 0 bp" if status == "supportive" else "5d ex-turn median easing back ≤ +5 bp"),
            "Repo spread over IORB floor; persistent positive ex-turn readings signal scarce reserves.",
            raw_bp=raw_bp, scored_bp=scored_bp, raw_date=raw_dt.strftime("%Y-%m-%d"), turn=raw_turn,
        ))
        meta["sofr_iorb_latest"] = {"date": raw_dt.strftime("%Y-%m-%d"), "bp": raw_bp, "median_5d_bp": scored_bp, "turn": raw_turn}

    # 2. SRF usage ($B, no ffill, $0 preserved)
    if srf_df is not None and not srf_df.empty and "accepted_b" in srf_df:
        srf = srf_df[srf_df.index <= asof].dropna(subset=["accepted_b"]).copy()
        if not srf.empty:
            srf["turn"] = [turn_tag(d) for d in srf.index]
            raw_b = float(srf["accepted_b"].iloc[-1])
            raw_dt = srf.index[-1]
            raw_turn = turn_tag(raw_dt)
            ex = srf[srf["turn"].isna()]
            # Prefer latest non-turn session inside the trailing 5 sessions so quarter-end spikes don't mask calm days.
            recent_ex = ex.tail(1) if (not ex.empty and len(srf.loc[ex.index[-1]:]) <= 5) else pd.DataFrame()
            scored_b = float(recent_ex["accepted_b"].iloc[-1]) if not recent_ex.empty else raw_b
            status = "supportive" if scored_b < 1.0 else ("neutral" if scored_b <= 10.0 else "caution")
            proxy = " [broad repo proxy]" if srf_source == "rponttld" else ""
            sigs.append(_sig(
                "SRF usage",
                f"${scored_b:.2f}B ex-turn · latest ${raw_b:.2f}B on {raw_dt:%b %d}{proxy}",
                status,
                "Ex-turn take-up > $10B (stress) or < $1B (routine)" if status == "neutral"
                else ("Ex-turn take-up ≥ $1B" if status == "supportive" else "Ex-turn take-up falling back ≤ $10B"),
                "Standing Repo Facility take-up; heavy ex-turn borrowing signals dealer balance-sheet friction or scarce reserves.",
                raw_b=raw_b, scored_b=scored_b, raw_date=raw_dt.strftime("%Y-%m-%d"), turn=raw_turn,
            ))
            meta["srf_latest"] = {"date": raw_dt.strftime("%Y-%m-%d"), "accepted_b": raw_b, "scored_b": scored_b, "turn": raw_turn}

    # 3. Reserves / GDP (H.4.1 weekly avg vs lagged quarterly GDP)
    rg, res_dt, gdp_dt = _reserves_gdp_frame(fred_liq, asof)
    latest_gdp = float(rg["gdp"].iloc[-1]) if not rg.empty else math.nan
    if pd.isna(latest_gdp) and "gdp" in fred_liq:
        g_lag = fred_liq["gdp"].dropna()
        g_lag = g_lag[g_lag.index <= gdp_cutoff(asof)]
        if not g_lag.empty:
            latest_gdp = float(g_lag.iloc[-1])
    if not rg.empty:
        cur_pct = float(rg["pct"].iloc[-1])
        pace_bucket, slope = _coarse_pace(rg["pct"])
        status = "supportive" if cur_pct >= RESERVES_AMPLE_PCT else ("neutral" if cur_pct >= RESERVES_SCARCE_PCT else "caution")
        pace_txt = f" · {pace_bucket} to 8% at trailing 26w pace (illustrative, not a forecast)" if pace_bucket else ""
        sigs.append(_sig(
            "Reserves / GDP",
            f"{cur_pct:.2f}% (reserves {res_dt}, GDP {format_gdp_quarter(gdp_dt)}){pace_txt}",
            status,
            "Below 8% (scarce) or ≥ 10% (ample)" if status == "neutral"
            else ("Slipping below 10%" if status == "supportive" else "Rebuilding above 8%"),
            "Bank reserves / nominal GDP relative to the LCLoR regime (shifts with bank assets and deposits).",
            pct=cur_pct, reserves_date=res_dt, gdp_date=gdp_dt, pace_bucket=pace_bucket, slope_pp_wk=slope,
        ))
        meta["reserves_gdp_latest"] = {"pct": cur_pct, "reserves_date": res_dt, "gdp_date": gdp_dt, "pace_bucket": pace_bucket}

    # 4. Fed Net Liquidity (WALCL - WDTGAL - WLRRAL, Wed level $M -> $T, 13w Δ vs ±0.5% GDP)
    nl = _net_liquidity_series(fred_liq, asof)
    if len(nl) >= 2:
        last_dt = nl.index[-1]
        cur_t = float(nl.iloc[-1])
        base_t, _ = value_on_or_before(nl, last_dt - pd.Timedelta(days=91))
        if not pd.isna(base_t) and base_t != 0:
            d13_b = (cur_t - base_t) * 1000.0
            d13_pct = (cur_t / base_t - 1.0) * 100.0
            band_b = latest_gdp * NET_LIQ_GDP_BAND if not pd.isna(latest_gdp) else NET_LIQ_FALLBACK_BAND_B
            status = "supportive" if d13_b > band_b else ("caution" if d13_b < -band_b else "neutral")
            sigs.append(_sig(
                "Fed Net Liquidity",
                f"${cur_t:.2f}T (13w {d13_b:+.0f}B / {d13_pct:+.2f}%, as of {last_dt:%b %d}; band ±${band_b:.0f}B)",
                status,
                f"13w change beyond ±${band_b:.0f}B (±0.5% GDP)" if status == "neutral"
                else (f"13w change below +${band_b:.0f}B" if status == "supportive" else f"13w change back above −${band_b:.0f}B"),
                "WALCL − WDTGAL − WLRRAL (Fed assets less TGA and ON RRP); emergency credit expands WALCL and lifts this in stress.",
                level_t=cur_t, d13_b=d13_b, d13_pct=d13_pct, band_b=band_b, date=last_dt.strftime("%Y-%m-%d"),
            ))
            meta["net_liquidity_latest"] = {"level_t": cur_t, "d13_b": d13_b, "d13_pct": d13_pct, "band_b": band_b, "date": last_dt.strftime("%Y-%m-%d")}
            meta["known_pcts"].append(f"{d13_pct:+.2f}")

    n = len(sigs)
    if n < 3:
        return sigs, None, n, "Incomplete", meta
    score = sum({"supportive": 1, "neutral": 0, "caution": -1}[s["status"]] for s in sigs)
    cutoff = max(1, round(n * 2 / 4))
    label = "Ample / easy" if score >= cutoff else ("Tight / stressed" if score <= -cutoff else "Mixed / transitional")
    return sigs, score, n, label, meta


def _downsample_weekly_or_daily(df: pd.DataFrame, asof: pd.Timestamp, daily_tail_days: int = 180) -> pd.DataFrame:
    """Keep weekly points for older history and daily points over the recent tail to keep HTML compact."""
    cutoff = asof - pd.Timedelta(days=daily_tail_days)
    old = df[df.index < cutoff].resample("W-FRI").last().dropna(how="all")
    recent = df[df.index >= cutoff]
    return pd.concat([old, recent]).sort_index()


def build_liquidity(
    fred_liq: pd.DataFrame | None,
    srf_df: pd.DataFrame | None,
    daily: pd.DataFrame,
    asof: pd.Timestamp,
    srf_source: str = "nyfed",
) -> dict:
    """Build the full Liquidity & Funding snapshot block (compact columnar arrays)."""
    fred_liq = fred_liq if fred_liq is not None else pd.DataFrame()
    asof = pd.Timestamp(asof).normalize()
    sigs, score, max_n, label, meta = _score_at(fred_liq, srf_df, asof, srf_source)

    # 8-week score path (last 8 Fridays ending at/before asof week)
    wk_end = asof + pd.Timedelta(days=(4 - asof.weekday()) % 7)
    fridays = pd.date_range(end=wk_end, periods=8, freq="W-FRI")
    hist_8w = []
    for f in fridays:
        t = min(f, asof)
        _, sc, mn, lbl, _ = _score_at(fred_liq, srf_df, t, srf_source)
        hist_8w.append({"week_end": f.strftime("%Y-%m-%d"), "score": sc, "max": mn, "label": lbl})

    # Compact chart series
    series: dict = {}
    si = _exact_sofr_iorb(fred_liq, asof)
    if not si.empty:
        si_cut = si[si.index >= asof - pd.DateOffset(years=2)]
        si_s = _downsample_weekly_or_daily(si_cut[["spread_bp"]], asof, daily_tail_days=180)
        si_turns = [turn_tag(d) for d in si_s.index]
        # Preserve any turn dates in the tail accurately; older weekly samples don't need turn markers
        series["sofr_iorb"] = {
            "dates": [d.strftime("%Y-%m-%d") for d in si_s.index],
            "values": [round(float(v), 1) for v in si_s["spread_bp"].values],
            "turns": [t if d >= asof - pd.Timedelta(days=180) else None for d, t in zip(si_s.index, si_turns)],
        }
    if srf_df is not None and not srf_df.empty and "accepted_b" in srf_df:
        srf_cut = srf_df[(srf_df.index <= asof) & (srf_df.index >= asof - pd.DateOffset(years=2))].dropna(subset=["accepted_b"])
        if not srf_cut.empty:
            srf_turns = [turn_tag(d) for d in srf_cut.index]
            entry = {
                "dates": [d.strftime("%Y-%m-%d") for d in srf_cut.index],
                "accepted_b": [round(float(v), 2) for v in srf_cut["accepted_b"].values],
                "turns": srf_turns,
            }
            if "offering_rate" in srf_cut:
                rates = srf_cut["offering_rate"].dropna()
                if not rates.empty:
                    entry["latest_offering_rate"] = round(float(rates.iloc[-1]), 2)
            series["srf"] = entry
    rg, res_dt, gdp_dt = _reserves_gdp_frame(fred_liq, asof)
    if not rg.empty:
        rg_cut = rg[rg.index >= asof - pd.DateOffset(years=4)]
        series["reserves_gdp"] = {
            "dates": [d.strftime("%Y-%m-%d") for d in rg_cut.index],
            "values": [round(float(v), 2) for v in rg_cut["pct"].values],
            "reserves_date": res_dt,
            "gdp_date": gdp_dt,
        }
    nl = _net_liquidity_series(fred_liq, asof)
    if not nl.empty:
        nl_cut = nl[nl.index >= asof - pd.DateOffset(years=4)]
        series["net_liquidity"] = {
            "dates": [d.strftime("%Y-%m-%d") for d in nl_cut.index],
            "values": [round(float(v), 3) for v in nl_cut.values],
        }

    cr = curve_regime(daily, asof)
    present = {s["name"] for s in sigs}
    missing = [name for name in LIQUIDITY_SIGNALS if name not in present]
    out = {
        "label": label,
        "score": score,
        "max": max_n,
        "available": max_n,
        "unavailable": len(missing),
        "missing": missing,
        "signals": sigs,
        "history_8w": hist_8w,
        "curve_regime": cr,
        "srf_source": srf_source if (srf_df is not None and not srf_df.empty) else "unavailable",
        "srf_note": (
            "NY Fed SRF overnight ops (AM + PM summed; SVEs and term loans excluded)."
            if srf_source == "nyfed" and srf_df is not None and not srf_df.empty
            else (
                "Fallback FRED RPONTTLD ($B daily): includes SVEs & non-SRF repo ops, with no collateral or rate split."
                if srf_source == "rponttld" and srf_df is not None and not srf_df.empty
                else "SRF usage unavailable."
            )
        ),
        "series": series,
        "fred_liq": _export_fred_liq(fred_liq, asof),
        "meta": meta,
        "known_pcts": meta.get("known_pcts", []),
    }
    return to_jsonable(out)


# ---------------- Pre-2022 Gold Macro Benchmark ----------------
def _gold_inr_returns(gold_daily: pd.Series, usdinr_daily: pd.Series | None, asof: pd.Timestamp) -> dict | None:
    if usdinr_daily is None or usdinr_daily.dropna().empty or gold_daily.dropna().empty:
        return None
    g_last, g_date = value_on_or_before(gold_daily, asof)
    fx_last, _ = value_on_or_before(usdinr_daily, asof)
    if pd.isna(g_last) or pd.isna(fx_last):
        return None
    holiday_fy = g_date is not None and asof.month == 1 and asof.day == 1 and g_date.year < asof.year
    ytd_base_year = g_date.year - 1 if holiday_fy else asof.year - 1
    ytd_end = pd.Timestamp(year=g_date.year, month=12, day=31) if holiday_fy else asof
    out: dict = {}
    for name, end_dt, ref in (
        ("1w", asof, asof - pd.Timedelta(days=7)),
        ("ytd", ytd_end, pd.Timestamp(year=ytd_base_year, month=12, day=31)),
    ):
        g_e, _ = value_on_or_before(gold_daily, end_dt)
        fx_e, _ = value_on_or_before(usdinr_daily, end_dt)
        g_b, _ = value_on_or_before(gold_daily, ref)
        fx_b, _ = value_on_or_before(usdinr_daily, ref)
        r_usd = change(g_e, g_b, "price")
        r_fx = change(fx_e, fx_b, "price")
        if pd.isna(r_usd) or pd.isna(r_fx):
            out[f"usd_{name}"] = None
            out[f"inr_{name}"] = None
        else:
            r_inr = ((1.0 + r_usd / 100.0) * (1.0 + r_fx / 100.0) - 1.0) * 100.0
            out[f"usd_{name}"] = r_usd
            out[f"inr_{name}"] = r_inr
    return out


def _ols(X: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray, float]:
    beta, _, _, _ = np.linalg.lstsq(X, y, rcond=None)
    pred = X @ beta
    resid = y - pred
    ss_tot = float(np.sum((y - y.mean()) ** 2))
    r2 = 1.0 - float(np.sum(resid ** 2)) / ss_tot if ss_tot > 0 else math.nan
    return beta, resid, r2


def build_gold_benchmark(
    gold_daily: pd.Series,
    dxy_daily: pd.Series,
    real10_daily: pd.Series,
    cpi_monthly: pd.Series,
    asof: pd.Timestamp,
    usdinr_daily: pd.Series | None = None,
) -> dict | None:
    """Fit 2010–2021 inflation-anchored real-gold OLS + Δ26w stationary cross-check (zero post-2021 look-ahead)."""
    asof = pd.Timestamp(asof).normalize()
    if any(s is None or s.dropna().empty or not isinstance(s.index, pd.DatetimeIndex)
           for s in (gold_daily, dxy_daily, real10_daily, cpi_monthly)):
        return None
    g_w = gold_daily.dropna().loc[:asof].resample("W-FRI").last()
    d_w = dxy_daily.dropna().loc[:asof].resample("W-FRI").last()
    r_w = real10_daily.dropna().loc[:asof].resample("W-FRI").last()
    cpi = cpi_monthly.dropna().loc[:cpi_cutoff(asof)]
    if g_w.empty or d_w.empty or r_w.empty or cpi.empty:
        return None
    df = pd.DataFrame({"gold": g_w, "dxy": d_w, "real10": r_w}).dropna()
    df = df[(df.index >= TRAIN_START) & (df.index <= asof) & (df["gold"] > 0) & (df["dxy"] > 0)]
    if df.empty:
        return None

    cpi_df = pd.DataFrame({"cpi_avail": cpi.index + pd.Timedelta(days=CPI_LAG_DAYS), "cpi": cpi.values}).sort_values("cpi_avail")
    merged = pd.merge_asof(df.reset_index(names="date"), cpi_df, left_on="date", right_on="cpi_avail", direction="backward")
    merged = merged.dropna(subset=["cpi"]).set_index("date")
    if merged.empty:
        return None

    cpi_ref = float(merged["cpi"].iloc[-1])
    merged["gold_real"] = merged["gold"] * (cpi_ref / merged["cpi"])
    merged["log_g"] = np.log(merged["gold_real"])
    merged["log_dxy"] = np.log(merged["dxy"])

    train = merged[(merged.index >= TRAIN_START) & (merged.index <= TRAIN_END)]
    if len(train) < 100:
        return None

    # 1. Level fit (inflation-anchored real gold in today's $/oz)
    X_tr = np.column_stack([np.ones(len(train)), train["log_dxy"].values, train["real10"].values])
    y_tr = train["log_g"].values
    beta, resid_tr, r2_lvl = _ols(X_tr, y_tr)
    X_all = np.column_stack([np.ones(len(merged)), merged["log_dxy"].values, merged["real10"].values])
    pred_all = X_all @ beta
    merged["benchmark"] = np.exp(pred_all)

    rho1 = float(np.corrcoef(resid_tr[1:], resid_tr[:-1])[0, 1]) if len(resid_tr) > 2 else math.nan
    resid_sd = float(np.std(resid_tr, ddof=3)) if len(resid_tr) > 3 else math.nan
    resid_sd_pct = resid_sd * 100.0 if not pd.isna(resid_sd) else math.nan

    oos_mask = merged.index > TRAIN_END
    oos_err_pct = (merged.loc[oos_mask, "gold_real"].values / merged.loc[oos_mask, "benchmark"].values - 1.0) * 100.0
    oos_rmse_pct = float(np.sqrt(np.mean(oos_err_pct ** 2))) if oos_mask.any() else math.nan

    cur_actual = float(merged["gold"].iloc[-1])
    cur_actual_real = float(merged["gold_real"].iloc[-1])
    cur_bench = float(merged["benchmark"].iloc[-1])
    # Express benchmark residual relative to constant-dollar actual (identical % when latest CPI matches cpi_ref)
    residual_pct = (cur_actual_real / cur_bench - 1.0) * 100.0
    residual_sd_mult = (math.log(cur_actual_real) - math.log(cur_bench)) / resid_sd if (resid_sd and resid_sd > 0) else math.nan

    # 2. Stationary Δ26w change cross-check (2010–2021 only; reindexed to W-FRI so missing weeks don't widen the span)
    m_w = merged.asfreq("W-FRI")
    chg = pd.DataFrame({
        "dg": m_w["log_g"].diff(26),
        "dd": m_w["log_dxy"].diff(26),
        "dr": m_w["real10"].diff(26),
    }).dropna()
    chg_tr = chg[chg.index <= TRAIN_END]
    chg26: dict | None = None
    if len(chg_tr) >= 80:
        Xc_tr = np.column_stack([np.ones(len(chg_tr)), chg_tr["dd"].values, chg_tr["dr"].values])
        bc, _, r2_26 = _ols(Xc_tr, chg_tr["dg"].values)
        Xc_all = np.column_stack([np.ones(len(chg)), chg["dd"].values, chg["dr"].values])
        pred_chg_all = Xc_all @ bc
        act_chg_all = chg["dg"].values
        act_pct_all = (np.exp(act_chg_all) - 1.0) * 100.0
        pred_pct_all = (np.exp(pred_chg_all) - 1.0) * 100.0
        # Pure OOS starts 26w after TRAIN_END so diff(26) bases do not overlap 2021 training data.
        oos_c_mask = chg.index > TRAIN_END + pd.Timedelta(weeks=26)
        oos_rmse_26 = (
            float(np.sqrt(np.mean((act_pct_all[oos_c_mask] - pred_pct_all[oos_c_mask]) ** 2)))
            if oos_c_mask.any() else math.nan
        )
        pred_26 = float(pred_chg_all[-1])
        act_26 = float(act_chg_all[-1])
        dd_last = float(chg["dd"].iloc[-1])
        dr_last = float(chg["dr"].iloc[-1])
        scale_26 = (math.expm1(act_26) / act_26) * 100.0 if abs(act_26) > 1e-9 else 100.0
        chg_plot = pd.DataFrame({
            "actual_pct": act_pct_all,
            "pred_pct": pred_pct_all,
        }, index=chg.index)
        chg_s = pd.concat([chg_plot[chg_plot.index <= TRAIN_END].iloc[::2], chg_plot[chg_plot.index > TRAIN_END]])
        if chg_s.index[-1] != chg_plot.index[-1]:
            chg_s = pd.concat([chg_s, chg_plot.iloc[[-1]]])
        chg26 = {
            "r2": r2_26,
            "oos_rmse_pct": oos_rmse_26,
            "n_train": int(len(chg_tr)),
            "coefs": {"intercept": float(bc[0]), "d_log_dxy": float(bc[1]), "d_real10": float(bc[2])},
            "actual_26w_pct": float(act_pct_all[-1]),
            "pred_26w_pct": float(pred_pct_all[-1]),
            "residual_26w_pct": (math.exp(act_26 - pred_26) - 1.0) * 100.0,
            "attribution": {
                "intercept_pct": float(bc[0] * scale_26),
                "dxy_pct": float(bc[1] * dd_last * scale_26),
                "real10_pct": float(bc[2] * dr_last * scale_26),
                "residual_pct": float((act_26 - pred_26) * scale_26),
                "actual_pct": float(act_pct_all[-1]),
            },
            "series": {
                "dates": [d.strftime("%Y-%m-%d") for d in chg_s.index],
                "actual_pct": [round(float(v), 2) for v in chg_s["actual_pct"].values],
                "pred_pct": [round(float(v), 2) for v in chg_s["pred_pct"].values],
            },
        }

    ginr = _gold_inr_returns(gold_daily, usdinr_daily, asof)
    cur_real10 = float(merged["real10"].iloc[-1])
    tr_r10_min, tr_r10_max = float(train["real10"].min()), float(train["real10"].max())
    out_of_domain = cur_real10 < tr_r10_min or cur_real10 > tr_r10_max

    # Sample series weekly (already W-FRI); round for compact HTML
    out = {
        "model": "Pre-2022 Macro Benchmark (DXY + real 10Y, 2010–2021 fit)",
        "asof": merged.index[-1].strftime("%Y-%m-%d"),
        "cpi_date": cpi.index[-1].strftime("%Y-%m-%d"),
        "train_start": train.index[0].strftime("%Y-%m-%d"),
        "train_end": train.index[-1].strftime("%Y-%m-%d"),
        "n_train": int(len(train)),
        "level_fit": {
            "r2": r2_lvl,
            "rho1": rho1,
            "resid_sd_pct": resid_sd_pct,
            "oos_rmse_pct": oos_rmse_pct,
            "coefs": {"intercept": float(beta[0]), "log_dxy": float(beta[1]), "real10": float(beta[2])},
            "current_actual": cur_actual,
            "current_actual_real": cur_actual_real,
            "current_benchmark": cur_bench,
            "residual_pct": residual_pct,
            "residual_sd_mult": residual_sd_mult,
            "current_real10": cur_real10,
            "train_real10_min": tr_r10_min,
            "train_real10_max": tr_r10_max,
            "out_of_domain": out_of_domain,
        },
        "chg26w_fit": chg26,
        "gold_inr": ginr,
        "caveat": (
            "In-sample 2010–2021 inflation-adjusted real-price OLS (constant latest-$); "
            "high ρ₁ means residuals drift for years, so gaps are not z-scores or price targets and autocorr. SD understates drift risk. "
            "GC=F futures rolls and DXY's 57.6% EUR weight add noise. "
            "Post-2022 gaps may reflect central-bank buying and fiscal shifts that this two-input model omits."
        ),
        "series": {
            "dates": [d.strftime("%Y-%m-%d") for d in merged.index],
            "actual": [round(float(v), 1) for v in merged["gold_real"].values],
            "benchmark": [round(float(v), 1) for v in merged["benchmark"].values],
            "dxy": [round(float(v), 2) for v in merged["dxy"].values],
            "real10": [round(float(v), 2) for v in merged["real10"].values],
        },
    }
    out = to_jsonable(out)
    # Format known_pcts after to_jsonable rounding so .xx5 boundaries match displayed percentages.
    known_pcts: list[str] = []
    if out["level_fit"]["residual_pct"] is not None:
        known_pcts.append(f"{out['level_fit']['residual_pct']:+.2f}")
    if out["chg26w_fit"]:
        for k in ("actual_26w_pct", "pred_26w_pct", "residual_26w_pct"):
            if out["chg26w_fit"].get(k) is not None:
                known_pcts.append(f"{out['chg26w_fit'][k]:+.2f}")
    if out["gold_inr"]:
        for k in ("inr_1w", "usd_1w", "inr_ytd", "usd_ytd"):
            if out["gold_inr"].get(k) is not None:
                known_pcts.append(f"{out['gold_inr'][k]:+.2f}")
    out["known_pcts"] = known_pcts
    return out
