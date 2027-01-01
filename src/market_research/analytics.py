"""Second-layer analytics: macro pulse, Fed path, positioning, diversification, regime history,
watch-list scorecard and the Mon–Fri strip. Pure functions over already-fetched data."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

from .metrics import (
    CORR_KEYS, DIAGNOSTIC_KEYS, SETUP_ORDER, _ret, change, regime_signals, technicals,
    value_on_or_before, week_end, weekly_changes,
)

SECTOR_KEYS = ("xlk", "xlc", "xly", "xlf", "xli", "xlv", "xlp", "xle", "xlb", "xlu", "xlre")
INDUSTRY_KEYS = ("smh", "igv", "xbi", "kre", "itb", "xme", "ura", "tan", "kweb", "iyt", "xop", "xar", "pave")
MEGACAP_KEYS = ("aapl", "msft", "nvda", "googl", "amzn", "meta", "avgo", "tsla", "orcl", "amd", "tsm")
SURPRISE_EXCLUDE = {"sectors", "industries", "regime_inputs", "breadth"}
COT_PRICE_MAP = {
    "gold_mm": "gold",
    "silver_mm": "silver",
    "copper_mm": "copper",
    "wti_mm": "wti",
    "ust2_lev": "ust2",
    "ust10_lev": "ust10",
    "ust30_lev": "ust30",
    "es_lev": "spx",
    "es_am": "spx",
    "ndx_lev": "ndx",
    "dxy_lev": "dxy",
    "jpy_lev": "usdjpy",
    "vix_lev": "vix",
}
# Yields and JPY-quoted futures move inversely to underlying futures price.
INVERSE_PRICE_COT = frozenset({"ust2_lev", "ust10_lev", "ust30_lev", "jpy_lev"})
YIELD_KEYS = frozenset({"ust2", "ust10", "ust30"})
VOL_GAUGE_KEYS = ("vix", "vix9d", "vix3m", "vix6m", "move", "vvix")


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
def _cot_flow(d_long: float, d_short: float) -> str | None:
    """Name the side that drove the change in net position."""
    if not (math.isfinite(d_long) and math.isfinite(d_short)):
        return None
    if d_long - d_short >= 0:
        return "Fresh longs" if d_long >= -d_short else "Short covering"
    return "Fresh shorts" if d_short >= -d_long else "Long liquidation"


def positioning(
    cot: dict[str, pd.DataFrame],
    specs: list[dict],
    asof: pd.Timestamp,
    years: int = 3,
    daily: pd.DataFrame | None = None,
) -> list[dict]:
    cutoff = asof - pd.Timedelta(days=3) if asof.weekday() < 4 else asof
    rows = []
    for spec in specs:
        key = spec["key"]
        df = cot.get(key)
        if df is None or df.empty:
            continue
        df = df[df.index <= cutoff].dropna(subset=["net_pct_oi"])
        df = df[np.isfinite(df["net_pct_oi"])]
        if len(df) < 10:
            continue
        hist = df[df.index > df.index[-1] - pd.DateOffset(years=years)]
        cur = float(df["net_pct_oi"].iloc[-1])
        sd = float(hist["net_pct_oi"].std(ddof=1)) if len(hist) > 1 else math.nan
        z_3y = (cur - float(hist["net_pct_oi"].mean())) / sd if (math.isfinite(sd) and sd > 0) else math.nan
        idx_1w = int(df.index.get_indexer([df.index[-1] - pd.Timedelta(days=7)], method="nearest")[0])
        idx_4w = int(df.index.get_indexer([df.index[-1] - pd.Timedelta(days=28)], method="nearest")[0])
        last = len(df) - 1
        oi_now = float(df["oi"].iloc[-1]) if "oi" in df else math.nan

        def _delta(col: str, i: int, frame=df, last_idx=last) -> float:
            return float(frame[col].iloc[-1] - frame[col].iloc[i]) if col in frame and i < last_idx else math.nan

        def _net_chg(i: int, frame=df, last_idx=last, oi_val=oi_now) -> float:
            return _delta("net", i, frame, last_idx) / oi_val * 100 if oi_val > 0 else math.nan

        chg_4w = _net_chg(idx_4w)
        is_inverse = key in INVERSE_PRICE_COT
        row = {
            "key": key, "label": spec["label"], "date": df.index[-1].strftime("%Y-%m-%d"),
            "net": float(df["net"].iloc[-1]), "net_pct_oi": cur,
            "chg_1w_pct_oi": _net_chg(idx_1w),
            "chg_4w_pct_oi": chg_4w,
            "z_3y": z_3y,
            "pctile_3y": float((hist["net_pct_oi"] <= cur).mean() * 100),
            "inverse_price": is_inverse,
            "series": {"dates": [d.strftime("%Y-%m-%d") for d in hist.index],
                       "values": [round(float(x), 2) for x in hist["net_pct_oi"]]},
        }
        price_key = COT_PRICE_MAP.get(key)
        if daily is not None and price_key and price_key in daily:
            px = daily[price_key].dropna()
            px = px[px.index <= asof]
            if not px.empty:
                unit = "yield" if price_key in YIELD_KEYS else "price"
                dt_now = df.index[-1]
                p_now, _ = value_on_or_before(px, dt_now)
                p_4w, _ = value_on_or_before(px, df.index[idx_4w])
                dp_4w = change(p_now, p_4w, unit)
                row["price_key"] = price_key
                row["price_unit"] = unit
                row["price_chg_4w"] = dp_4w
                row["quadrant"] = _cot_flow(_delta("long", idx_4w), _delta("short", idx_4w))
                tail_dates = list(df.index[df.index > dt_now - pd.DateOffset(weeks=52)])
                sampled = tail_dates[::4]
                if tail_dates and (not sampled or sampled[-1] != tail_dates[-1]):
                    sampled.append(tail_dates[-1])
                trail = []
                for td in sampled:
                    win = df[(df.index <= td) & (df.index > td - pd.DateOffset(years=years))]
                    if len(win) < 10:
                        continue
                    v_td = float(df.loc[td, "net_pct_oi"])
                    pct_td = float((win["net_pct_oi"] <= v_td).mean() * 100)
                    pt_now, _ = value_on_or_before(px, td)
                    pt_13, _ = value_on_or_before(px, td - pd.Timedelta(weeks=13))
                    dp_13 = change(pt_now, pt_13, unit)
                    if math.isfinite(dp_13):
                        trail.append({
                            "date": td.strftime("%Y-%m-%d"),
                            "pctile_3y": round(pct_td, 1),
                            "price_chg_13w": round(dp_13, 2),
                        })
                row["trail_52w"] = trail
        rows.append(row)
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
    cand = [r for r in rows if r["group"] not in SURPRISE_EXCLUDE and r["key"] not in DIAGNOSTIC_KEYS
            and r.get("z_1w") is not None and not pd.isna(r.get("z_1w"))]
    cand.sort(key=lambda r: -abs(r["z_1w"]))
    return [r["key"] for r in cand[:n]]


def sector_view(rows: list[dict]) -> list[dict]:
    """Sectors + industries merged, ranked by setup then tightness (the single rotation table)."""
    rs = [r for r in rows if r.get("setup")]
    return sorted(rs, key=lambda r: (SETUP_ORDER.index(r["setup"]) if r["setup"] in SETUP_ORDER else 99,
                                     r.get("range_pctile") or 100))


# ---------------- Vol & options structure ----------------
def vol_context(daily: pd.DataFrame, asof: pd.Timestamp) -> dict:
    """Realized vol (20d), variance risk premium (VIX - RV20), term structure and vol-gauge percentiles."""
    d = daily[daily.index <= asof]
    if d.empty or not ({"spx", "vix"} & set(d)):
        return {}
    rv20_s = pd.Series(dtype="float64")
    if "spx" in d:
        spx = d["spx"].dropna()
        spx = spx[spx > 0]
        if len(spx) >= 21:
            rv20_s = np.log(spx).diff().rolling(20).std() * math.sqrt(252) * 100.0
    vix_s = d["vix"].dropna() if "vix" in d else pd.Series(dtype="float64")
    vrp_s = pd.Series(dtype="float64")
    if not vix_s.empty and not rv20_s.empty:
        pair = pd.DataFrame({"vix": vix_s, "rv20": rv20_s}).dropna()
        if not pair.empty:
            vrp_s = pair["vix"] - pair["rv20"]

    cols: dict[str, pd.Series] = {}
    if not vix_s.empty:
        cols["vix"] = vix_s
    if not rv20_s.dropna().empty:
        cols["rv20"] = rv20_s.dropna()
    if not vrp_s.empty:
        cols["vrp"] = vrp_s
    if "move" in d and not d["move"].dropna().empty:
        cols["move"] = d["move"].dropna()
    wk_df = pd.DataFrame(cols).resample("W-FRI").last().dropna(how="all").tail(52) if cols else pd.DataFrame()
    series = {"dates": [dt.strftime("%Y-%m-%d") for dt in wk_df.index]} if not wk_df.empty else {"dates": []}
    for col in ("vix", "rv20", "vrp", "move"):
        if col in wk_df:
            series[col] = [None if pd.isna(v) else round(float(v), 2) for v in wk_df[col]]

    vix_vix3m = {"dates": [], "values": []}
    ratio_last = math.nan
    if {"vix", "vix3m"} <= set(d):
        vp = d[["vix", "vix3m"]].dropna()
        vp = vp[vp["vix3m"] > 0]
        if not vp.empty:
            rat = (vp["vix"] / vp["vix3m"]).resample("W-FRI").last().dropna().tail(52)
            vix_vix3m = {
                "dates": [dt.strftime("%Y-%m-%d") for dt in rat.index],
                "values": [round(float(v), 3) for v in rat.values],
            }
            ratio_last = float(vp["vix"].iloc[-1] / vp["vix3m"].iloc[-1])

    gauges: dict[str, dict] = {}
    for k in VOL_GAUGE_KEYS:
        if k not in d:
            continue
        s = d[k].dropna()
        if s.empty:
            continue
        cur = float(s.iloc[-1])
        last_dt = s.index[-1]
        b1w, _ = value_on_or_before(s, last_dt - pd.Timedelta(days=7))
        b1m, _ = value_on_or_before(s, last_dt - pd.DateOffset(months=1))
        win = s[s.index > last_dt - pd.DateOffset(years=1)]
        gauges[k] = {
            "last": cur,
            "date": last_dt.strftime("%Y-%m-%d"),
            "chg_1w_pts": (cur - b1w) if math.isfinite(b1w) else math.nan,
            "chg_1m_pts": (cur - b1m) if math.isfinite(b1m) else math.nan,
            "chg_1w_pct": change(cur, b1w, "price"),
            "pctile_52w": float((win <= cur).mean() * 100.0) if not win.empty else math.nan,
        }

    return {
        "asof": asof.strftime("%Y-%m-%d"),
        "vix": float(vix_s.iloc[-1]) if not vix_s.empty else math.nan,
        "rv20": float(rv20_s.dropna().iloc[-1]) if not rv20_s.dropna().empty else math.nan,
        "vrp": float(vrp_s.iloc[-1]) if not vrp_s.empty else math.nan,
        "vix_vix3m_last": ratio_last,
        "vix_vix3m": vix_vix3m,
        "series": series,
        "gauges": gauges,
    }


# ---------------- Correlation-regime breaks ----------------
def _fisher_z(r1: float, n1: int, r2: float, n2: int) -> float:
    if n1 <= 3 or n2 <= 3 or not (math.isfinite(r1) and math.isfinite(r2)):
        return math.nan
    c1 = max(-0.999, min(0.999, r1))
    c2 = max(-0.999, min(0.999, r2))
    return float((math.atanh(c1) - math.atanh(c2)) / math.sqrt(1.0 / (n1 - 3) + 1.0 / (n2 - 3)))


def corr_breaks(weekly: pd.DataFrame, units: dict[str, str], asof: pd.Timestamp) -> dict:
    """Fisher-z comparison of trailing 13w vs prior 52w weekly correlations + rolling regime series."""
    keys = [k for k in CORR_KEYS if k in weekly and k in units]
    if len(keys) < 2:
        return {"recent_weeks": 13, "prior_weeks": 52, "pairs": [], "breaks": [], "rolling": {}}
    chg = pd.DataFrame({k: weekly_changes(weekly[k], units[k]) for k in keys})
    chg = chg[chg.index <= week_end(asof)]
    recent = chg.tail(13)
    prior = chg.iloc[:-13].tail(52) if len(chg) > 13 else pd.DataFrame(columns=keys)

    pairs = []
    for i, a in enumerate(keys):
        for b in keys[i + 1:]:
            p1 = recent[[a, b]].dropna()
            p2 = prior[[a, b]].dropna()
            if len(p1) < 8 or len(p2) < 20:
                continue
            if p1[a].var() == 0 or p1[b].var() == 0 or p2[a].var() == 0 or p2[b].var() == 0:
                continue
            r1 = float(p1[a].corr(p1[b]))
            r2 = float(p2[a].corr(p2[b]))
            fz = _fisher_z(r1, len(p1), r2, len(p2))
            if not math.isfinite(fz):
                continue
            pairs.append({
                "a": a, "b": b,
                "corr_13w": round(r1, 2), "corr_52w": round(r2, 2), "delta": round(r1 - r2, 2),
                "fisher_z": round(fz, 2), "n_13w": int(len(p1)), "n_52w": int(len(p2)),
                "flagged": abs(fz) >= 2.0,
            })
    pairs.sort(key=lambda x: -abs(x["fisher_z"]))

    tail_idx = chg.index[-104:]
    rolling: dict = {"dates": [dt.strftime("%Y-%m-%d") for dt in tail_idx]}
    if {"spx", "ust10"} <= set(chg):
        s = chg["spx"].rolling(26).corr(chg["ust10"]).reindex(tail_idx)
        rolling["spx_ust10_26w"] = [None if pd.isna(v) else round(float(v), 3) for v in s]
    if {"gold", "real10"} <= set(chg):
        s = chg["gold"].rolling(26).corr(chg["real10"]).reindex(tail_idx)
        rolling["gold_real10_26w"] = [None if pd.isna(v) else round(float(v), 3) for v in s]
    if {"gdx", "gold"} <= set(chg):
        var_g = chg["gold"].rolling(52).var().replace(0, np.nan)
        cov_mg = chg["gdx"].rolling(52).cov(chg["gold"])
        corr_mg = chg["gdx"].rolling(52).corr(chg["gold"])
        beta_s = (cov_mg / var_g).reindex(tail_idx)
        r2_s = (corr_mg ** 2).reindex(tail_idx)
        rolling["gdx_gold_beta_52w"] = [None if pd.isna(v) else round(float(v), 3) for v in beta_s]
        rolling["gdx_gold_r2_52w"] = [None if pd.isna(v) else round(float(v), 3) for v in r2_s]

    return {
        "recent_weeks": 13,
        "prior_weeks": 52,
        "pairs": pairs,
        "breaks": [p for p in pairs if p["flagged"]],
        "rolling": rolling,
    }


# ---------------- Breadth internals & dispersion ----------------
def _pct_above_ma(daily: pd.DataFrame, keys: tuple[str, ...], t: pd.Timestamp, window: int) -> tuple[float, int]:
    above = total = 0
    for k in keys:
        if k not in daily:
            continue
        s = daily[k].dropna()
        s = s[s.index <= t]
        if len(s) < window:
            continue
        ma = float(s.tail(window).mean())
        total += 1
        if float(s.iloc[-1]) > ma:
            above += 1
    if total == 0:
        return math.nan, 0
    return above / total * 100.0, total


def breadth_internals(daily: pd.DataFrame, weekly: pd.DataFrame, asof: pd.Timestamp) -> dict:
    """% > 50d/200d (+4w Δ) across sectors/industries/megacaps, sector dispersion, avg corr & 52w Hi−Lo."""
    d = daily[daily.index <= asof]
    t4w = asof - pd.DateOffset(weeks=4)
    buckets = {}
    for name, keys in (("sectors", SECTOR_KEYS), ("industries", INDUSTRY_KEYS), ("megacaps", MEGACAP_KEYS)):
        p50, n50 = _pct_above_ma(d, keys, asof, 50)
        p200, n200 = _pct_above_ma(d, keys, asof, 200)
        p50_4w, _ = _pct_above_ma(d, keys, t4w, 50)
        p200_4w, _ = _pct_above_ma(d, keys, t4w, 200)
        if n50 == 0 and n200 == 0:
            continue
        buckets[name] = {
            "pct_50d": p50,
            "pct_200d": p200,
            "pct_50d_4w_chg": (p50 - p50_4w) if (math.isfinite(p50) and math.isfinite(p50_4w)) else math.nan,
            "pct_200d_4w_chg": (p200 - p200_4w) if (math.isfinite(p200) and math.isfinite(p200_4w)) else math.nan,
            "n_50d": n50,
            "n_200d": n200,
        }

    # 1W cross-sectional sector return dispersion
    sec_rets = []
    for k in SECTOR_KEYS:
        if k not in d:
            continue
        cur, _ = value_on_or_before(d[k], asof)
        base, _ = value_on_or_before(d[k], asof - pd.Timedelta(days=7))
        r = change(cur, base, "price")
        if math.isfinite(r):
            sec_rets.append(r)
    sec_arr = np.array(sec_rets, dtype=float)
    disp_sd = float(np.std(sec_arr, ddof=1)) if len(sec_arr) >= 2 else math.nan
    disp_mad = float(np.median(np.abs(sec_arr - np.median(sec_arr)))) if len(sec_arr) >= 1 else math.nan

    # Avg 13w pairwise sector correlation
    sec_cols = [k for k in SECTOR_KEYS if k in weekly]
    avg_corr = math.nan
    if len(sec_cols) >= 2:
        sw = weekly[sec_cols].pct_change(fill_method=None) * 100.0
        sw = sw[sw.index <= week_end(asof)].tail(13)
        if len(sw.dropna(how="all")) >= 6:
            cm = sw.corr().values
            iu = np.triu_indices(len(sec_cols), k=1)
            vals = cm[iu]
            vals = vals[np.isfinite(vals)]
            if len(vals):
                avg_corr = float(vals.mean())

    # ETF 52w Hi - Lo count (closing-price proxy over sectors + industries)
    hi_n = lo_n = etf_n = 0
    for k in SECTOR_KEYS + INDUSTRY_KEYS:
        if k not in d:
            continue
        win = d[k].dropna()
        win = win[win.index > asof - pd.DateOffset(years=1)]
        if len(win) < 120:
            continue
        last = float(win.iloc[-1])
        hi, lo = float(win.max()), float(win.min())
        etf_n += 1
        if hi > 0 and last >= hi * (1.0 - 1e-6):
            hi_n += 1
        if lo > 0 and last <= lo * (1.0 + 1e-6):
            lo_n += 1

    # 12w sector % > 200d & 50d history
    fridays = pd.date_range(end=week_end(asof), periods=12, freq="W-FRI")
    hist_dates, hist_200, hist_50 = [], [], []
    if any(k in d for k in SECTOR_KEYS):
        for f in fridays:
            t = min(f, asof)
            p200_t, n200_t = _pct_above_ma(d, SECTOR_KEYS, t, 200)
            p50_t, n50_t = _pct_above_ma(d, SECTOR_KEYS, t, 50)
            if n200_t or n50_t:
                hist_dates.append(f.strftime("%Y-%m-%d"))
                hist_200.append(None if not math.isfinite(p200_t) else round(p200_t, 1))
                hist_50.append(None if not math.isfinite(p50_t) else round(p50_t, 1))

    return {
        "buckets": buckets,
        "sector_disp_sd": disp_sd,
        "sector_disp_mad": disp_mad,
        "avg_sector_corr_13w": avg_corr,
        "etf_hi_52w": hi_n,
        "etf_lo_52w": lo_n,
        "etf_net_hilo": hi_n - lo_n,
        "etf_universe_n": etf_n,
        "history_12w": {"dates": hist_dates, "pct_200d": hist_200, "pct_50d": hist_50},
    }


# ---------------- Rotation 4-week trails ----------------
def rotation_trails(daily: pd.DataFrame, spx: pd.Series, keys: list[str], asof: pd.Timestamp) -> dict[str, list[dict]]:
    """Compute (rs_13w, rs_4w) breadcrumbs at asof-4w, asof-2w, and asof for RRG trails."""
    spx_all = spx.dropna()
    spx_all = spx_all[spx_all.index <= asof]
    if spx_all.empty:
        return {}
    points = (("-4w", pd.DateOffset(weeks=4)), ("-2w", pd.DateOffset(weeks=2)), ("now", pd.DateOffset(weeks=0)))
    out: dict[str, list[dict]] = {}
    for k in keys:
        if k not in daily:
            continue
        s_all = daily[k].dropna()
        s_all = s_all[s_all.index <= asof]
        if len(s_all) < 70:
            continue
        trail = []
        for lbl, off in points:
            t = asof - off
            s_t = s_all[s_all.index <= t]
            sx_t = spx_all[spx_all.index <= t]
            if s_t.empty or sx_t.empty:
                continue
            ce = min(s_t.index[-1], sx_t.index[-1])
            rs13 = _ret(s_t, ce, pd.DateOffset(weeks=13)) - _ret(sx_t, ce, pd.DateOffset(weeks=13))
            rs4 = _ret(s_t, ce, pd.DateOffset(weeks=4)) - _ret(sx_t, ce, pd.DateOffset(weeks=4))
            if math.isfinite(rs13) and math.isfinite(rs4):
                trail.append({"label": lbl, "date": ce.strftime("%Y-%m-%d"),
                              "rs_13w": round(rs13, 2), "rs_4w": round(rs4, 2)})
        if trail:
            out[k] = trail
    return out


# ---------------- Universe 1W z-score distribution ----------------
def z_distribution(rows: list[dict], limit: int = 12) -> dict:
    """Distribution summary + top/bottom extremes of 1W z-scores across the tradeable universe."""
    items = [
        {"key": r["key"], "label": r["label"], "z_1w": float(r["z_1w"]),
         "chg_1w": r.get("chg_1w"), "unit": r.get("unit", "price")}
        for r in rows
        if r.get("group") not in ("regime_inputs", "breadth")
        and r.get("key") not in DIAGNOSTIC_KEYS
        and r.get("z_1w") is not None and math.isfinite(float(r["z_1w"]))
    ]
    items.sort(key=lambda x: -x["z_1w"])
    if not items:
        return {"n": 0, "median": math.nan, "iqr": math.nan, "n_pos2": 0, "n_neg2": 0, "top": [], "bottom": []}
    zs = np.array([x["z_1w"] for x in items], dtype=float)
    if len(items) < limit * 2:
        top = [x for x in items[:limit] if x["z_1w"] >= 0]
        bottom = [x for x in items[-limit:] if x["z_1w"] < 0]
    else:
        top, bottom = items[:limit], items[-limit:]
    return {
        "n": int(len(items)),
        "median": float(np.median(zs)),
        "iqr": float(np.percentile(zs, 75) - np.percentile(zs, 25)),
        "n_pos2": int(np.sum(zs >= 2.0)),
        "n_neg2": int(np.sum(zs <= -2.0)),
        "top": top,
        "bottom": bottom,
    }


def _safe_float(v) -> float | None:
    if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v)):
        return float(v)
    return None


def _safe_int(v) -> int | None:
    f = _safe_float(v)
    return int(round(f)) if f is not None else None


def _score_str(sc: int | None, mx: int | None, default_max: int) -> str:
    if sc is None:
        return "–"
    m = mx if mx is not None else default_max
    return f"0/{m}" if sc == 0 else f"{sc:+d}/{m}"


# ---------------- Cross-asset contradictions ----------------
def contradictions(snapshot: dict) -> list[dict]:
    """Deterministic cross-asset divergence / stress flags."""
    flags: list[dict] = []
    by_key = {r["key"]: r for r in (snapshot.get("instruments") or []) if isinstance(r, dict) and "key" in r}
    reg = snapshot.get("regime") or {}
    score = _safe_int(reg.get("score"))
    ust10 = _safe_float((by_key.get("ust10") or {}).get("last"))
    if reg.get("label") == "Risk-on" and ust10 is not None and ust10 >= 4.95:
        sc_txt = f"score {score:+d}" if (score is not None and score != 0) else f"score {score or 0}"
        flags.append({
            "label": "Risk-on regime vs high 10Y",
            "detail": f"Risk-on ({sc_txt}) while 10Y yield sits at {ust10:.2f}% (≥4.95%).",
            "severity": "high",
        })

    hy_1m = _safe_float((by_key.get("hy_oas") or {}).get("chg_1m"))
    hy_1w = _safe_float((by_key.get("hy_oas") or {}).get("chg_1w"))
    hy_tight = (hy_1m is not None and hy_1m <= -10) or (hy_1w is not None and hy_1w <= -5)
    kre = by_key.get("kre") or {}
    itb = by_key.get("itb") or {}
    kre_rsi = _safe_float(kre.get("rsi14"))
    kre_stress = (kre_rsi is not None and kre_rsi <= 30) or kre.get("setup") == "Breaking down"
    itb_stress = itb.get("setup") == "Breaking down"
    if hy_tight and (kre_stress or itb_stress):
        kre_lbl = f"KRE RSI {kre_rsi:.0f}" if (kre_rsi is not None and kre_rsi <= 30) else f"KRE {kre.get('setup')}"
        who = " & ".join(p for p, ok in ((kre_lbl, kre_stress), ("ITB Breaking down", itb_stress)) if ok)
        hy_txt = f"HY OAS {hy_1m:+.0f}bp/1M" if (hy_1m is not None and hy_1m <= -10) else f"HY OAS {hy_1w:+.0f}bp/1W"
        flags.append({
            "label": "Credit calm vs domestic cyclicals",
            "detail": f"{hy_txt} tightening alongside {who}.",
            "severity": "high",
        })

    wti_1w = _safe_float((by_key.get("wti") or {}).get("chg_1w"))
    nifty_1w = _safe_float((by_key.get("nifty") or {}).get("chg_1w"))
    if wti_1w is not None and nifty_1w is not None and wti_1w >= 4.0 and nifty_1w <= -1.0:
        flags.append({
            "label": "Crude spike vs Nifty stress",
            "detail": f"WTI {wti_1w:+.2f}% w/w while Nifty 50 slipped {nifty_1w:+.2f}%.",
            "severity": "medium",
        })

    c26 = ((snapshot.get("gold_fv") or {}).get("chg26w_fit") or {})
    r26, rmse26 = _safe_float(c26.get("residual_26w_pct")), _safe_float(c26.get("oos_rmse_pct"))
    if r26 is not None and rmse26 is not None and rmse26 > 0 and abs(r26) > 1.5 * rmse26:
        flags.append({
            "label": "Gold Δ26w residual break",
            "detail": f"Δ26w residual {r26:+.2f}% exceeds 1.5× OOS RMSE ({rmse26:.1f}%).",
            "severity": "medium",
        })

    gauges = ((snapshot.get("vol") or {}).get("gauges") or {})
    mv_chg = _safe_float((gauges.get("move") or {}).get("chg_1w_pts"))
    vx_chg = _safe_float((gauges.get("vix") or {}).get("chg_1w_pts"))
    if mv_chg is not None and vx_chg is not None and mv_chg >= 3.0 and vx_chg <= -0.5:
        flags.append({
            "label": "MOVE rising vs VIX falling",
            "detail": f"Rate vol +{mv_chg:.1f} pts while equity VIX {vx_chg:+.1f} pts w/w.",
            "severity": "medium",
        })

    sr = snapshot.get("sofr_rates") or {}
    sr_latest = sr.get("latest") if isinstance(sr.get("latest"), dict) else sr
    disp = _safe_float(sr_latest.get("sofr_disp_bp")) if isinstance(sr_latest, dict) else None
    is_turn = bool(sr_latest.get("is_turn")) if isinstance(sr_latest, dict) else False
    if disp is not None and disp >= 15.0 and not is_turn:
        flags.append({
            "label": "SOFR tail dispersion wide",
            "detail": f"SOFR p99−p1 dispersion at {disp:.1f} bp (≥15 bp, ex-turn).",
            "severity": "high" if disp >= 25.0 else "medium",
        })
    return flags


# ---------------- WoW State-Change Ledger ----------------
def _led_row(metric: str, prev: str, cur: str, delta: str, note: str = "") -> dict:
    return {"metric": metric, "prev": prev, "cur": cur, "delta": delta, "note": note}


def _snap_by_key(snap: dict) -> dict[str, dict]:
    return {r["key"]: r for r in (snap.get("instruments") or []) if isinstance(r, dict) and "key" in r}


def _val(bk: dict, key: str) -> float | None:
    return _safe_float((bk.get(key) or {}).get("last"))


def _delta_str(p: float | None, c: float | None, mode: str) -> str:
    if p is None or c is None:
        return "–"
    if mode == "pct":
        return f"{(c / p - 1.0) * 100.0:+.2f}%" if p != 0 else "–"
    if mode == "bp":
        return f"{(c - p) * 100.0:+.0f} bp"
    if mode == "pts":
        return f"{c - p:+.1f} pts"
    return f"{c - p:+.1f}"


def _inst_wow(bk_c: dict, bk_p: dict, key: str, mode: str) -> tuple[float | None, float | None, str, str]:
    """Return (prev_val, cur_val, delta_str, note), preferring current snapshot's last/chg_1w for 1W parity."""
    rc, rp = bk_c.get(key) or {}, bk_p.get(key) or {}
    pc, pp_raw = _safe_float(rc.get("last")), _safe_float(rp.get("last"))
    chg1 = _safe_float(rc.get("chg_1w"))
    note = ""
    if pc is not None and chg1 is not None:
        if mode == "bp":
            pp_eff = pc - chg1 / 100.0
            d_txt = f"{chg1:+.0f} bp"
            if pp_raw is not None and abs(pp_raw - pp_eff) > 0.005 and rp.get("last_date"):
                note = f"W−1 snap {rp['last_date']}"
            return pp_eff, pc, d_txt, note
        denom = 1.0 + chg1 / 100.0
        if denom > 0:
            pp_eff = pc / denom
            d_txt = _delta_str(pp_eff, pc, mode)
            return pp_eff, pc, d_txt, note
    return pp_raw, pc, _delta_str(pp_raw, pc, mode), note


def wow_ledger(snapshot: dict, prev_snapshot: dict | None) -> list[dict]:
    """Compare W(t-1) vs W(t) across headline macro, rates, credit, FX, metals, equities & COT."""
    if not isinstance(prev_snapshot, dict):
        return []
    rows: list[dict] = []
    bk_c, bk_p = _snap_by_key(snapshot), _snap_by_key(prev_snapshot)

    # Regime
    rc, rp = snapshot.get("regime") or {}, prev_snapshot.get("regime") or {}
    sc_c, sc_p = _safe_int(rc.get("score")), _safe_int(rp.get("score"))
    if sc_c is not None or sc_p is not None:
        flips = snapshot.get("regime_flips") or []
        note = f"{len(flips)} flip(s)" if flips else (rc.get("label") or "")
        rows.append(_led_row(
            "Regime",
            _score_str(sc_p, _safe_int(rp.get("max")), 8),
            _score_str(sc_c, _safe_int(rc.get("max")), 8),
            f"{sc_c - sc_p:+d}" if (sc_c is not None and sc_p is not None) else "–",
            note,
        ))

    # Liquidity
    lc, lp = snapshot.get("liquidity") or {}, prev_snapshot.get("liquidity") or {}
    ls_c, ls_p = _safe_int(lc.get("score")), _safe_int(lp.get("score"))
    if ls_c is not None or ls_p is not None:
        rows.append(_led_row(
            "Liquidity",
            _score_str(ls_p, _safe_int(lp.get("max")), 4),
            _score_str(ls_c, _safe_int(lc.get("max")), 4),
            f"{ls_c - ls_p:+d}" if (ls_c is not None and ls_p is not None) else "–",
            lc.get("label") or "",
        ))

    # 2s10s curve shape
    s2_p, s2_c, s2_d, s2_note = _inst_wow(bk_c, bk_p, "us2s10s", "bp")
    if s2_c is not None or s2_p is not None:
        shape = ((lc.get("curve_regime") or {}).get("shape") or "")
        note = " · ".join(p for p in (shape, s2_note) if p)
        rows.append(_led_row(
            "Curve (2s10s)",
            f"{s2_p * 100:.0f} bp" if s2_p is not None else "–",
            f"{s2_c * 100:.0f} bp" if s2_c is not None else "–",
            s2_d,
            note,
        ))

    # 10Y = real + BE
    u_p, u_c, u_d, u_note = _inst_wow(bk_c, bk_p, "ust10", "bp")
    d10 = snapshot.get("decomp_10y") or {}
    dr_bp = _safe_float(d10.get("real_bp"))
    db_bp = _safe_float(d10.get("breakeven_bp"))
    if dr_bp is None:
        r_c, r_p = _val(bk_c, "real10"), _val(bk_p, "real10")
        dr_bp = (r_c - r_p) * 100.0 if (r_c is not None and r_p is not None) else None
    if db_bp is None:
        b_c, b_p = _val(bk_c, "be10"), _val(bk_p, "be10")
        db_bp = (b_c - b_p) * 100.0 if (b_c is not None and b_p is not None) else None
    if u_c is not None or u_p is not None:
        parts = []
        if dr_bp is not None:
            parts.append(f"real {dr_bp:+.0f}bp")
        if db_bp is not None:
            parts.append(f"BE {db_bp:+.0f}bp")
        matched_note = ""
        if dr_bp is not None and db_bp is not None and u_c is not None and u_p is not None:
            ust_bp = round((u_c - u_p) * 100.0)
            matched_bp = round(dr_bp + db_bp)
            if abs(matched_bp - ust_bp) >= 1:
                matched_note = f" (matched-close {matched_bp:+.0f}bp)"
        if u_note:
            parts.append(u_note)
        note_str = " / ".join(parts)
        if matched_note:
            note_str = f"{note_str}{matched_note}" if note_str else matched_note.strip()
        rows.append(_led_row(
            "10Y nominal",
            f"{u_p:.2f}%" if u_p is not None else "–",
            f"{u_c:.2f}%" if u_c is not None else "–",
            u_d,
            note_str,
        ))

    # Fed path terminal month (match identical contract month only; avoid rollover slope drift)
    fp_c, fp_p = snapshot.get("fed_path") or {}, prev_snapshot.get("fed_path") or {}
    now_c = (fp_c.get("series") or {}).get("now") or []
    now_p = (fp_p.get("series") or {}).get("now") or []
    lbl_c = fp_c.get("labels") or []
    tc = _safe_float(now_c[-1]) if now_c else None
    if tc is not None:
        lbl_p = fp_p.get("labels") or []
        tp: float | None = None
        if lbl_c and lbl_c[-1] in lbl_p:
            idx_p = lbl_p.index(lbl_c[-1])
            if idx_p < len(now_p):
                tp = _safe_float(now_p[idx_p])
        rows.append(_led_row(
            f"Fed path ({lbl_c[-1] if lbl_c else 'term'})",
            f"{tp:.2f}%" if tp is not None else "–",
            f"{tc:.2f}%",
            _delta_str(tp, tc, "bp"),
            "implied avg rate" if tp is not None else "new contract month",
        ))

    # Standard market rows
    for key, name, fmt_s, mode in (
        ("hy_oas", "HY OAS", lambda v: f"{v * 100:.0f} bp", "bp"),
        ("vix", "VIX", lambda v: f"{v:.1f}", "pts"),
        ("dxy", "DXY", lambda v: f"{v:.2f}", "pct"),
        ("gold", "Gold", lambda v: f"${v:,.0f}", "pct"),
        ("gdx", "GDX", lambda v: f"${v:.2f}", "pct"),
        ("spx", "S&P 500", lambda v: f"{v:,.0f}", "pct"),
        ("nifty", "Nifty 50", lambda v: f"{v:,.0f}", "pct"),
        ("wti", "WTI", lambda v: f"${v:.2f}", "pct"),
    ):
        pp, pc, d_txt, note = _inst_wow(bk_c, bk_p, key, mode)
        if pc is not None or pp is not None:
            rows.append(_led_row(name, fmt_s(pp) if pp is not None else "–", fmt_s(pc) if pc is not None else "–", d_txt, note))

    # CFTC ES asset managers / leveraged funds
    cot_c = {x["key"]: x for x in (snapshot.get("positioning") or []) if isinstance(x, dict) and "key" in x}
    cot_p = {x["key"]: x for x in (prev_snapshot.get("positioning") or []) if isinstance(x, dict) and "key" in x}
    for ck, cname in (("es_am", "ES asset mgr net"), ("es_lev", "ES lev funds net")):
        cc, cp = cot_c.get(ck) or {}, cot_p.get(ck) or {}
        vc, vp = _safe_float(cc.get("net_pct_oi")), _safe_float(cp.get("net_pct_oi"))
        if vc is not None or vp is not None:
            rows.append(_led_row(
                cname,
                f"{vp:+.1f}% OI" if vp is not None else "–",
                f"{vc:+.1f}% OI" if vc is not None else "–",
                f"{cc['chg_1w_pct_oi']:+.1f} pts (const. OI)" if _safe_float(cc.get("chg_1w_pct_oi")) is not None else "–",
                cc.get("quadrant") or "",
            ))
    return rows

