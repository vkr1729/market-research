"""Second-layer analytics: macro pulse, Fed path, positioning, diversification, regime history,
watch-list scorecard and the Mon–Fri strip. Pure functions over already-fetched data."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

from .metrics import (
    SETUP_ORDER, change, regime_signals, technicals, value_on_or_before, week_end, weekly_changes,
)

SECTOR_KEYS = ("xlk", "xlc", "xly", "xlf", "xli", "xlv", "xlp", "xle", "xlb", "xlu", "xlre")
SURPRISE_EXCLUDE = {"sectors", "industries", "regime_inputs", "breadth"}


# ---------------- Macro pulse ----------------
def macro_pulse(df: pd.DataFrame, specs: list[dict], asof: pd.Timestamp) -> list[dict]:
    rows = []
    for m in specs:
        if m["key"] not in df:
            continue
        s = df[m["key"]].dropna()
        s = s[s.index <= asof]
        if len(s) < 3:
            continue
        monthly = s.index.to_series().diff().dt.days.median() > 20
        if m["transform"] == "yoy":
            tol = pd.Timedelta(days=10 if monthly else 4)
            prior_idx = s.index.get_indexer(s.index - pd.DateOffset(years=1), method="nearest", tolerance=tol)
            vals = {}
            for cur_i, prev_i in enumerate(prior_idx):
                if prev_i >= 0:
                    base_val = float(s.iloc[prev_i])
                    if base_val != 0:
                        vals[s.index[cur_i]] = (float(s.iloc[cur_i]) / base_val - 1.0) * 100.0
            v = pd.Series(vals, dtype="float64").sort_index()
        elif m["transform"] == "diff":
            v = s.diff() * m.get("scale", 1)
        else:
            v = s * m.get("scale", 1)
        v = v.dropna()
        if len(v) < 2:
            continue
        last_date = v.index[-1]
        period = last_date.strftime("%b %Y") if monthly else f"w/e {last_date:%b %d}"
        rows.append({
            "key": m["key"], "label": m["label"], "digits": m.get("digits", 1),
            "last": float(v.iloc[-1]), "prev": float(v.iloc[-2]), "chg": float(v.iloc[-1] - v.iloc[-2]),
            "avg_12": float(v.tail(12).mean()), "period": period, "date": last_date.strftime("%Y-%m-%d"),
            "series": {"dates": [d.strftime("%Y-%m-%d") for d in v.tail(36).index],
                       "values": [round(float(x), 4) for x in v.tail(36)]},
        })
    return rows


# ---------------- Fed path ----------------
def fed_path(fut: pd.DataFrame, effr: float, asof: pd.Timestamp) -> dict:
    """Implied average policy rate per contract month: now, 1 week ago, 4 weeks ago."""
    months = list(fut.columns)
    snap = {}
    for name, back in (("now", 0), ("1W ago", 7), ("4W ago", 28)):
        snap[name] = [value_on_or_before(fut[m], asof - pd.Timedelta(days=back))[0] for m in months]
    now = snap["now"]
    return {
        "months": months,
        "labels": [pd.Timestamp(m + "-01").strftime("%b %y") for m in months],
        "series": snap,
        "effr": effr,
        "hikes_priced": [(r - effr) / 0.25 if not (pd.isna(r) or pd.isna(effr)) else math.nan for r in now],
        "chg_1w_bp": [(a - b) * 100 if not (pd.isna(a) or pd.isna(b)) else math.nan
                      for a, b in zip(now, snap["1W ago"])],
    }


# ---------------- Positioning ----------------
def positioning(cot: dict[str, pd.DataFrame], specs: list[dict], asof: pd.Timestamp, years: int = 3) -> list[dict]:
    cutoff = asof - pd.Timedelta(days=3) if asof.weekday() < 4 else asof
    rows = []
    for spec in specs:
        df = cot.get(spec["key"])
        if df is None or df.empty:
            continue
        df = df[df.index <= cutoff].dropna(subset=["net_pct_oi"])
        df = df[np.isfinite(df["net_pct_oi"])]
        if len(df) < 10:
            continue
        hist = df[df.index > df.index[-1] - pd.DateOffset(years=years)]
        cur = float(df["net_pct_oi"].iloc[-1])
        rows.append({
            "key": spec["key"], "label": spec["label"], "date": df.index[-1].strftime("%Y-%m-%d"),
            "net": float(df["net"].iloc[-1]), "net_pct_oi": cur,
            "chg_1w_pct_oi": float(cur - df["net_pct_oi"].iloc[-2]),
            "pctile_3y": float((hist["net_pct_oi"] <= cur).mean() * 100),
            "series": {"dates": [d.strftime("%Y-%m-%d") for d in hist.index],
                       "values": [round(float(x), 2) for x in hist["net_pct_oi"]]},
        })
    return rows


# ---------------- Diversification lens ----------------
def max_drawdown(s: pd.Series) -> float:
    s = s.dropna()
    s = s[s > 0]
    if s.empty:
        return math.nan
    return float((s / s.cummax() - 1).min() * 100)


def diversification(daily: pd.DataFrame, weekly: pd.DataFrame, base: list[str], candidates: list[str],
                    asof: pd.Timestamp, labels: dict[str, str]) -> dict:
    keys = [k for k in candidates if k in weekly]
    if not keys:
        return {"base": base, "base_labels": [labels.get(b, b) for b in base], "rows": [], "weeks": 0}
    all_keys = list(dict.fromkeys([k for k in (candidates + base) if k in weekly]))
    rets = pd.DataFrame({k: weekly_changes(weekly[k], "price") for k in all_keys})
    rets = rets[rets.index <= week_end(asof)].tail(52)
    corr = rets.corr()
    rows = []
    for k in keys:
        d = daily[k].dropna()
        d2y = d[d.index > asof - pd.DateOffset(years=2)]
        last, _ = value_on_or_before(d, asof)
        d2y_max = float(d2y.max()) if len(d2y) else math.nan
        rows.append({
            "key": k, "label": labels.get(k, k),
            "corr": {b: (float(corr.loc[k, b]) if b in corr and k in corr else math.nan) for b in base},
            "vol_ann": float(rets[k].std() * np.sqrt(52)) if k in rets else math.nan,
            "ret_1y": change(last, value_on_or_before(d, asof - pd.DateOffset(years=1))[0], "price"),
            "max_dd_2y": max_drawdown(d2y),
            "from_peak_2y": (last / d2y_max - 1) * 100 if (len(d2y) and d2y_max > 0) else math.nan,
        })
    return {"base": base, "base_labels": [labels.get(b, b) for b in base], "rows": rows, "weeks": len(rets)}


# ---------------- Regime history ----------------
def regime_inputs_at(daily: pd.DataFrame, t: pd.Timestamp) -> dict:
    """Minimal by_key dict that regime_signals() needs, computed as of date t."""
    bk: dict[str, dict] = {}
    if "spx" in daily:
        s = daily["spx"].dropna()
        s = s[s.index <= t]
        tech = technicals(s, t)
        win = s[s.index > t - pd.DateOffset(years=1)]
        last = float(s.iloc[-1]) if len(s) else math.nan
        bk["spx"] = tech | {"last": last, "from_hi": change(last, float(win.max()), "price") if len(win) else math.nan}
    for k in SECTOR_KEYS:
        if k in daily:
            bk[k] = technicals(daily[k], t)
    for k in ("vix", "vix3m", "hy_oas", "real10"):
        if k in daily:
            bk[k] = {"last": value_on_or_before(daily[k], t)[0]}
    if "ust2" in daily:
        last = value_on_or_before(daily["ust2"], t)[0]
        base = value_on_or_before(daily["ust2"], t - pd.DateOffset(months=3))[0]
        bk["ust2"] = {"last": last, "chg_3m": change(last, base, "yield")}
    return bk


def regime_history(daily: pd.DataFrame, asof: pd.Timestamp, weeks: int = 52) -> list[dict]:
    out = []
    fridays = pd.date_range(end=week_end(asof), periods=weeks, freq="W-FRI")
    for f in fridays:
        t = min(f, asof)
        reg = regime_signals(daily[daily.index <= t], regime_inputs_at(daily, t), t)
        out.append({"week_end": f.strftime("%Y-%m-%d"), "score": reg["score"], "label": reg["label"],
                    "max": reg["max"], "statuses": {s["name"]: s["status"] for s in reg["signals"]},
                    "spx": value_on_or_before(daily["spx"], t)[0] if "spx" in daily else math.nan})
    return out


def regime_flips(history: list[dict]) -> list[dict]:
    if len(history) < 2:
        return []
    prev, cur = history[-2]["statuses"], history[-1]["statuses"]
    return [{"name": n, "from": prev[n], "to": s} for n, s in cur.items() if n in prev and prev[n] != s]


# ---------------- Watch-list scorecard ----------------
WATCH_OPS = {"close_above", "close_below", "trade_above", "trade_below"}


def to_raw_level(level: float, unit: str) -> float:
    """Watch levels are written in display units; spreads are displayed in bp but stored in % points."""
    return level / 100.0 if unit == "spread" else level


def evaluate_watch(items: list[dict], daily: pd.DataFrame, units: dict[str, str],
                   start: pd.Timestamp, asof: pd.Timestamp) -> list[dict]:
    """Check last week's watch items against closes in (start, asof]."""
    out = []
    for it in items:
        key, op = it.get("key"), it.get("op")
        row = {"label": it.get("label", ""), "key": key, "op": op, "level": it.get("level"),
               "why": it.get("why", ""), "result": "n/a", "close": None, "extreme": None}
        if key not in daily or op not in WATCH_OPS or it.get("level") is None:
            out.append(row)
            continue
        unit = units.get(key, "price")
        lvl = to_raw_level(float(it["level"]), unit)
        s = daily[key].dropna()
        s = s[(s.index > start) & (s.index <= asof)]
        if s.empty:
            out.append(row)
            continue
        disp = (lambda v: v * 100) if unit == "spread" else (lambda v: v)
        close = float(s.iloc[-1])
        if op == "close_above":
            hit, ext = close > lvl, float(s.max())
        elif op == "close_below":
            hit, ext = close < lvl, float(s.min())
        elif op == "trade_above":
            hit, ext = bool((s > lvl).any()), float(s.max())
        else:
            hit, ext = bool((s < lvl).any()), float(s.min())
        row.update(result="hit" if hit else "miss", close=disp(close), extreme=disp(ext), unit=unit)
        out.append(row)
    return out


def watch_distance(items: list[dict], by_key: dict, units: dict[str, str]) -> list[dict]:
    """This week's watch items with the current level and distance to trigger."""
    out = []
    for it in items:
        key = it.get("key")
        r = by_key.get(key, {})
        unit = units.get(key, "price")
        cur = r.get("last")
        cur_disp = cur * 100 if (cur is not None and unit == "spread") else cur
        dist = None
        if cur_disp is not None and it.get("level") is not None and not pd.isna(cur_disp):
            lvl = float(it["level"])
            if unit == "price":
                dist = (lvl / cur_disp - 1) * 100 if cur_disp != 0 else None
            else:
                dist = (lvl - cur_disp) * (100 if unit == "yield" else 1)
        out.append(it | {"current": cur_disp, "distance": dist, "unit": unit})
    return out


# ---------------- Week strip & surprises ----------------
def week_days(daily: pd.DataFrame, asof: pd.Timestamp) -> list[dict]:
    """Day-by-day moves for the as-of week (Mon–Fri)."""
    start = asof - pd.Timedelta(days=asof.weekday())  # Monday
    cols = {"spx": "price", "ndx": "price", "gold": "price", "ust10": "yield", "dxy": "price", "vix": "level"}
    days = [d for d in pd.bdate_range(start, asof)]
    out = []
    anchor = daily["spx"].dropna() if "spx" in daily else pd.Series(dtype=float)
    for d in days:
        row = {"date": d.strftime("%Y-%m-%d"), "dow": d.strftime("%a"), "open": d in anchor.index}
        if not row["open"]:  # US equity holiday: other series may still print, but the day is closed
            out.append(row)
            continue
        open_before = anchor.index[anchor.index < d]
        prev_cutoff = open_before[-1] if len(open_before) else d - pd.Timedelta(days=1)
        for k, unit in cols.items():
            if k not in daily:
                continue
            s = daily[k].dropna()
            if d not in s.index:
                continue
            prev = s[s.index <= prev_cutoff]
            if unit == "level":
                row[k] = float(s.loc[d])
            elif len(prev):
                row[k] = change(float(s.loc[d]), float(prev.iloc[-1]), unit)
        out.append(row)
    return out


def surprises(rows: list[dict], n: int = 5) -> list[str]:
    cand = [r for r in rows if r["group"] not in SURPRISE_EXCLUDE and r.get("z_1w") is not None
            and not pd.isna(r.get("z_1w"))]
    cand.sort(key=lambda r: -abs(r["z_1w"]))
    return [r["key"] for r in cand[:n]]


def sector_view(rows: list[dict]) -> list[dict]:
    """Sectors + industries merged, ranked by setup then tightness (the single rotation table)."""
    rs = [r for r in rows if r.get("setup")]
    return sorted(rs, key=lambda r: (SETUP_ORDER.index(r["setup"]) if r["setup"] in SETUP_ORDER else 99,
                                     r.get("range_pctile") or 100))

