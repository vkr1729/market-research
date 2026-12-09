"""Experimental forecasts: calibrated direction calls, frozen when issued and scored when they mature.

Purpose: measure how good the agent's thinking is, not to signal trades. Each week the agent makes one call per
asset and horizon: direction, probability (50–95%), a volatility-scaled magnitude bucket and a driver tag.
Code then:
  - records the issue close and the asset's volatility, so the call can't drift (forecasts/<asof>.json);
  - scores matured calls against two code baselines: the historical base rate and a momentum rule;
  - reports hit rate, Brier score, skill vs the baselines, calibration and a breakdown by driver.

Files: reports/<week>/forecast_inputs.json (numbers for the agent), reports/<week>/forecast.json (the agent's
draft), forecasts/<asof>.json (issued, frozen), forecasts/scores.json (derived), reports/forecasts.html (scorecard).
"""

from __future__ import annotations

import json
import math
import re
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from . import metrics, sources

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"
FORECASTS = ROOT / "forecasts"
UNIVERSE = ROOT / "config" / "universe.toml"

HORIZONS = {"1W": 5, "1M": 21, "3M": 63, "1Y": 252}          # trading days ahead
LOOKBACK = {"1W": 21, "1M": 63, "3M": 126, "1Y": 252}        # momentum signal: the trend over this many days
HISTORY_START = pd.Timestamp("2008-01-01")
VOL_DAYS = 504                                                  # volatility estimated from ~2 years of daily moves
SMALL, LARGE = 0.5, 1.5                                         # magnitude buckets in sigmas of the horizon move
DRIVERS = ("momentum", "mean_reversion", "macro", "news", "positioning", "valuation")
P_MIN, P_MAX = 0.5, 0.95
ISSUE_WINDOW_DAYS = 3                                           # forecasts are issued at most 3 days after as-of
CAL_BINS = [(0.5, 0.6), (0.6, 0.7), (0.7, 0.8), (0.8, 0.96)]


def week_dir(asof: pd.Timestamp) -> Path:
    return REPORTS / metrics.iso_week_label(asof)


def _read(path: Path, default=None):
    try:
        return json.loads(path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def confidence(p: float) -> str:
    return "high" if p > 0.7 else "medium" if p > 0.6 else "low"


# ---------------- moves, volatility, buckets ----------------
def move(cur: float, base: float, unit: str) -> float:
    """% change for prices, bp change for yields/spreads."""
    return metrics.change(cur, base, unit)


def sigma(s: pd.Series, h: int, unit: str) -> float:
    """Typical size of an h-day move (1 sd), in % for prices and bp for yields."""
    s = s.dropna().tail(VOL_DAYS + 1)
    d = s.pct_change(fill_method=None) * 100 if unit == "price" else s.diff() * 100
    sd = d.dropna().std()
    return float(sd * math.sqrt(h)) if sd and not pd.isna(sd) else math.nan


def bucket(chg: float, sig: float) -> str:
    if chg is None or sig is None or not math.isfinite(chg) or not math.isfinite(sig):
        return "n/a"
    if sig <= 0:
        a = 0.0 if chg == 0 else math.inf
    else:
        a = abs(chg) / sig
    return "small" if a < SMALL else "medium" if a < LARGE else "large"


def bucket_ranges(sig: float, unit: str) -> dict:
    u = "%" if unit == "price" else " bp"
    f = (lambda v: f"{v:.1f}") if unit == "price" else (lambda v: f"{v:.0f}")
    return {"small": f"under {f(SMALL * sig)}{u}", "medium": f"{f(SMALL * sig)}–{f(LARGE * sig)}{u}",
            "large": f"over {f(LARGE * sig)}{u}"}


# ---------------- baselines (no look-ahead: only outcomes known by the as-of date) ----------------
def _windows(s: pd.Series, h: int, lb: int, unit: str) -> pd.DataFrame:
    """Per start day i: past trend sign over lb days, and whether the next h days went up."""
    s = s.dropna()
    v = s.to_numpy(dtype=float)
    n = len(v)
    idx = np.arange(lb, n - h)
    if not len(idx):
        return pd.DataFrame(columns=["past_up", "fut_up", "resolved"])
    if unit == "price":
        past, fut = v[idx] / v[idx - lb] - 1, v[idx + h] / v[idx] - 1
    else:
        past, fut = v[idx] - v[idx - lb], v[idx + h] - v[idx]
    return pd.DataFrame({"past_up": past > 0, "fut_up": fut > 0, "resolved": s.index[idx + h]}, index=s.index[idx])


def baselines(s: pd.Series, h: int, lb: int, unit: str, asof: pd.Timestamp) -> dict:
    """Base rate P(up over h) and momentum-rule P(up | current trend), from history resolved by `asof`."""
    s = s.dropna()
    s = s[s.index <= asof]
    w = _windows(s, h, lb, unit)
    w = w[w["resolved"] <= asof]
    if len(s) <= lb or len(w) < 50:
        return {"base_up": math.nan, "mom_signal": None, "mom_up": math.nan, "past": math.nan, "n": len(w)}
    base_up = (w["fut_up"].sum() + 1) / (len(w) + 2)
    past = move(float(s.iloc[-1]), float(s.iloc[-1 - lb]), unit)
    sig_up = past > 0
    same = w[w["past_up"] == sig_up]
    mom_up = (same["fut_up"].sum() + 1) / (len(same) + 2)
    return {"base_up": float(base_up), "mom_signal": "up" if sig_up else "down", "mom_up": float(mom_up),
            "past": past, "n": int(len(w))}


def backtest(s: pd.Series, h: int, lb: int, unit: str, asof: pd.Timestamp, years: int = 10) -> dict:
    """How the momentum rule would have scored vs the base rate, weekly over the last `years`, using only
    outcomes known at each date (expanding window)."""
    s = s.dropna()
    s = s[s.index <= asof]
    w = _windows(s, h, lb, unit)
    if len(w) < 300:
        return {}
    w = w[w["resolved"] <= asof]
    res = w.sort_values("resolved")
    r_dates = res["resolved"].to_numpy()
    r_past, r_fut = res["past_up"].to_numpy(), res["fut_up"].to_numpy()
    c_all = np.cumsum(r_fut)
    c_pu = np.cumsum(r_past & r_fut)
    c_p = np.cumsum(r_past)
    c_du = np.cumsum(~r_past & r_fut)
    c_d = np.cumsum(~r_past)
    start = asof - pd.DateOffset(years=years)
    samples = w[(w.index >= start)].iloc[::5]
    bb, bm, hits = [], [], []
    for t, row in samples.iterrows():
        k = np.searchsorted(r_dates, np.datetime64(t), side="right")
        if k < 50:
            continue
        base = (c_all[k - 1] + 1) / (k + 2)
        if row["past_up"]:
            mom = (c_pu[k - 1] + 1) / (c_p[k - 1] + 2)
        else:
            mom = (c_du[k - 1] + 1) / (c_d[k - 1] + 2)
        y = 1.0 if row["fut_up"] else 0.0
        bb.append((base - y) ** 2)
        bm.append((mom - y) ** 2)
        hits.append((mom > 0.5) == bool(row["fut_up"]))
    if len(bb) < 30:
        return {}
    b, m = float(np.mean(bb)), float(np.mean(bm))
    return {"n": len(bb), "brier_base": b, "brier_mom": m, "skill_mom": 1 - m / b if b else math.nan,
            "hit_mom": float(np.mean(hits))}


# ---------------- data ----------------
def forecast_keys(cfg: dict) -> list[str]:
    return list((cfg.get("forecast") or {}).get("keys", []))


def fetch_history(keys: list[str], start: pd.Timestamp, end: pd.Timestamp) -> tuple[pd.DataFrame, dict]:
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
    instruments, _ = sources.load_universe(UNIVERSE)
    inst = {i.key: i for i in instruments if i.key in keys}
    yf = [i for i in inst.values() if i.source == "yf"]
    frames = [sources.fetch_yahoo(yf, start, end)] if yf else []
    fred = [i for i in inst.values() if i.source == "fred"]
    if fred:
        fred_df = sources.fetch_fred(fred, start)
        fred_df, _ = sources.treasury_topup(fred_df, fred, end)
        frames.append(fred_df)
    daily = pd.concat(frames, axis=1, sort=True) if frames else pd.DataFrame(index=pd.DatetimeIndex([]))
    return daily[daily.index <= end], inst


def build_inputs(daily: pd.DataFrame, inst: dict, keys: list[str], asof: pd.Timestamp, snapshot: dict | None) -> dict:
    by_key = {r["key"]: r for r in (snapshot or {}).get("instruments", [])}
    assets, bt = [], {}
    for k in keys:
        if k not in daily or k not in inst:
            continue
        s = daily[k].dropna()
        s = s[s.index <= asof]
        if len(s) < 300:
            continue
        unit = inst[k].unit
        r = by_key.get(k, {})
        hz = {}
        for name, h in HORIZONS.items():
            sig = sigma(s, h, unit)
            b = baselines(s, h, LOOKBACK[name], unit, asof)
            hz[name] = {"days": h, "sigma": sig, "ranges": bucket_ranges(sig, unit)} | b
            bt.setdefault(k, {})[name] = backtest(s, h, LOOKBACK[name], unit, asof)
        assets.append({"key": k, "label": inst[k].label, "unit": unit, "last": float(s.iloc[-1]),
                       "last_date": s.index[-1].strftime("%Y-%m-%d"),
                       "tech": {f: r.get(f) for f in ("chg_1w", "chg_1m", "chg_3m", "chg_1y", "z_1w", "vs_50d",
                                                     "vs_200d", "rsi14", "from_hi")},
                       "horizons": hz})
    return metrics.to_jsonable({"asof": asof.strftime("%Y-%m-%d"), "week": metrics.iso_week_label(asof),
                                "generated_at": datetime.now(ZoneInfo("UTC")).strftime("%Y-%m-%d %H:%M UTC"),
                                "assets": assets, "backtest": bt})


def fetch(asof: pd.Timestamp) -> Path:
    cfg = sources.load_config(UNIVERSE)
    keys = forecast_keys(cfg)
    if not keys:
        raise SystemExit("No [forecast] keys in config/universe.toml.")
    print(f"Forecast inputs {metrics.iso_week_label(asof)}: {len(keys)} assets since {HISTORY_START:%Y} …")
    daily, inst = fetch_history(keys, HISTORY_START, asof)
    wd = week_dir(asof)
    wd.mkdir(parents=True, exist_ok=True)
    snap = _read(wd / "snapshot.json")
    out = build_inputs(daily, inst, keys, asof, snap)
    if isinstance(snap, dict):
        snap_dates = {r.get("key"): r.get("last_date") for r in snap.get("instruments", []) if isinstance(r, dict)}
        for a in out["assets"]:
            if snap_dates.get(a["key"]) and a["last_date"] != snap_dates[a["key"]]:
                print(f"WARNING: forecast_inputs {a['key']} last_date ({a['last_date']}) != snapshot ({snap_dates[a['key']]})")
    (wd / "forecast_inputs.json").write_text(json.dumps(out, indent=1))
    print(f"Wrote {(wd / 'forecast_inputs.json').relative_to(ROOT)} · {len(out['assets'])} assets")
    return wd / "forecast_inputs.json"


# ---------------- facts for the forecaster ----------------
def _pct(v, unit="price") -> str:
    if v is None:
        return "–"
    return f"{v:+.2f}%" if unit == "price" else f"{v:+.0f}bp"


def facts_text(inputs: dict, scores: dict | None) -> str:
    out = [f"# FORECAST FACTS {inputs['week']} (as of {inputs['asof']} close)",
           "Per asset and horizon: the typical move (1 sd), what small/medium/large means, the historical base rate "
           "P(up), and the momentum rule's P(up) given the current trend. Up = price up, or yield up.",
           "Base rates and momentum use only outcomes known by the as-of date (history since 2008).", ""]
    for a in inputs["assets"]:
        t, u = a["tech"], a["unit"]
        lvl = f"{a['last']:.2f}%" if u == "yield" else f"{a['last']:,.2f}"
        out.append(f"## {a['label']} [{a['key']}] last {lvl} ({a['last_date']})")
        z = f"{t['z_1w']:+.1f}" if t.get("z_1w") is not None else "–"
        rsi = f"{t['rsi14']:.0f}" if t.get("rsi14") is not None else "–"
        out.append(f"- now: 1W {_pct(t.get('chg_1w'), u)} (z {z}), 1M {_pct(t.get('chg_1m'), u)}, "
                   f"3M {_pct(t.get('chg_3m'), u)}, 1Y {_pct(t.get('chg_1y'), u)}, vs 50d {_pct(t.get('vs_50d'))}, "
                   f"vs 200d {_pct(t.get('vs_200d'))}, RSI {rsi}")
        for name, hz in a["horizons"].items():
            if hz.get("base_up") is None:
                continue
            rg = hz["ranges"]
            out.append(f"- {name}: 1sd {_pct(hz['sigma'], u).lstrip('+')} | small {rg['small']}, medium {rg['medium']}, "
                       f"large {rg['large']} | base rate P(up) {hz['base_up']:.0%} | trend over last "
                       f"{LOOKBACK[name]}d {_pct(hz['past'], u)} → momentum rule P(up) {hz['mom_up']:.0%}")
        out.append("")
    if scores and scores.get("summary", {}).get("n"):
        sm = scores["summary"]
        out.append(f"## Your track record so far ({sm['n']} resolved calls; small samples are noisy)")
        out.append(f"- hit rate {sm['hit']:.0%}; Brier {sm['brier']:.3f} vs base rate {sm['brier_base']:.3f} and "
                   f"momentum {sm['brier_mom']:.3f} (lower is better)")
        for b in scores.get("calibration", []):
            if b["n"]:
                out.append(f"- said {b['label']}: right {b['hit']:.0%} of {b['n']} calls")
        for d, v in scores.get("by_driver", {}).items():
            out.append(f"- driver {d}: hit {v['hit']:.0%} over {v['n']}, Brier {v['brier']:.3f}")
    return "\n".join(out)


# ---------------- validation ----------------
def check(wd: Path) -> tuple[list[str], list[str]]:
    errors, warnings = [], []
    inputs = _read(wd / "forecast_inputs.json")
    if not isinstance(inputs, dict):
        return [f"No forecast inputs in {wd.name}; run `mr forecast-fetch` first."], []
    draft = _read(wd / "forecast.json")
    if not isinstance(draft, dict):
        return [f"{wd.name}/forecast.json missing or not a JSON object."], []
    keys = [a["key"] for a in inputs.get("assets", []) if isinstance(a, dict) and "key" in a]
    expected = {
        (a["key"], h)
        for a in inputs.get("assets", [])
        if isinstance(a, dict) and "key" in a
        for h, hz in (a.get("horizons") or {}).items()
        if isinstance(hz, dict) and hz.get("base_up") is not None
    }
    calls = draft.get("calls")
    if not isinstance(calls, list):
        return ["forecast.json 'calls' must be a list"], []
    seen = set()
    for c in calls:
        if not isinstance(c, dict):
            errors.append("each call in forecast.json must be an object")
            continue
        tag = f"{c.get('key')} {c.get('horizon')}"
        if c.get("key") not in keys:
            errors.append(f"{tag}: key must be one of {', '.join(keys)}")
        if c.get("horizon") not in HORIZONS:
            errors.append(f"{tag}: horizon must be one of {', '.join(HORIZONS)}")
        elif c.get("key") in keys and (c.get("key"), c.get("horizon")) not in expected:
            errors.append(f"{tag}: horizon {c.get('horizon')} has insufficient history (null baseline)")
        if (c.get("key"), c.get("horizon")) in seen:
            errors.append(f"{tag}: duplicate call")
        seen.add((c.get("key"), c.get("horizon")))
        if c.get("direction") not in ("up", "down"):
            errors.append(f"{tag}: direction must be 'up' or 'down'")
        p = c.get("p")
        if not isinstance(p, (int, float)) or isinstance(p, bool) or not math.isfinite(p) or not P_MIN <= p <= P_MAX:
            errors.append(f"{tag}: p must be a number from {P_MIN} to {P_MAX} (the chance your direction is right)")
        if c.get("magnitude") not in ("small", "medium", "large"):
            errors.append(f"{tag}: magnitude must be small, medium or large (see the ranges in the facts)")
        if c.get("driver") not in DRIVERS:
            errors.append(f"{tag}: driver must be one of {', '.join(DRIVERS)}")
        why = c.get("why")
        if not isinstance(why, str) or not 10 <= len(why) <= 220:
            errors.append(f"{tag}: 'why' must be 10–220 characters")
        inv = c.get("invalidation")
        if not isinstance(inv, str) or not 5 <= len(inv) <= 140:
            errors.append(f"{tag}: 'invalidation' must be 5–140 characters")
        if "vertexaisearch" in json.dumps(c):
            errors.append(f"{tag}: no grounding-redirect links")
    missing = [f"{k} {h}" for k in keys for h in HORIZONS if (k, h) in expected and (k, h) not in seen]
    if missing:
        errors.append(f"missing calls ({len(missing)}): " + ", ".join(missing[:12]))
    ps = [c["p"] for c in calls if isinstance(c, dict) and isinstance(c.get("p"), (int, float)) and not isinstance(c.get("p"), bool)]
    if ps and sum(p >= 0.8 for p in ps) > 0.25 * len(ps):
        warnings.append(f"{sum(p >= 0.8 for p in ps)} of {len(ps)} calls at 80%+ — that is rarely calibrated for markets")
    if len(set(ps)) == 1 and len(ps) > 4:
        warnings.append("every call has the same probability; differentiate by evidence")
    return errors, warnings


# ---------------- issue (freeze) ----------------
def issue(wd: Path, now: datetime | None = None, force: bool = False, forecasts: Path | None = None) -> Path:
    forecasts = forecasts or FORECASTS
    errors, _ = check(wd)
    if errors:
        raise SystemExit("forecast.json fails validation; run `mr forecast-check` first.")
    inputs, draft = _read(wd / "forecast_inputs.json"), _read(wd / "forecast.json")
    asof = pd.Timestamp(inputs["asof"])
    ny = ZoneInfo("America/New_York")
    if now is None:
        now = datetime.now(ny)
    else:
        now = now.astimezone(ny) if now.tzinfo else now.replace(tzinfo=ny)
    late = pd.Timestamp(now.date()) > asof + pd.Timedelta(days=ISSUE_WINDOW_DAYS)
    out = forecasts / f"{inputs['asof']}.json"
    if out.exists() and not force:
        print(f"{out.name} was issued earlier and is frozen; keeping it.")
        return out
    if late and not force:
        raise SystemExit(f"Too late to issue forecasts for {inputs['asof']} (more than {ISSUE_WINDOW_DAYS} days after "
                         "the as-of close; later news would leak in).")
    assets = {a["key"]: a for a in inputs["assets"]}
    calls = []
    for c in draft["calls"]:
        a, hz = assets[c["key"]], assets[c["key"]]["horizons"][c["horizon"]]
        calls.append({"key": c["key"], "label": a["label"], "unit": a["unit"], "horizon": c["horizon"],
                      "days": HORIZONS[c["horizon"]], "base_date": a["last_date"], "base_level": a["last"],
                      "sigma": hz["sigma"], "direction": c["direction"], "p": float(c["p"]),
                      "magnitude": c["magnitude"], "driver": c["driver"], "why": c["why"],
                      "invalidation": c["invalidation"], "base_up": hz["base_up"], "mom_up": hz["mom_up"],
                      "mom_signal": hz["mom_signal"]})
    forecasts.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"asof": inputs["asof"], "week": inputs["week"], "issued_at": now.isoformat(timespec="seconds"),
                               "calls": calls}, indent=1))
    print(f"Issued {len(calls)} forecasts → {out.relative_to(ROOT) if ROOT in out.parents else out}")
    return out


# ---------------- scoring ----------------
def resolve(call: dict, s: pd.Series) -> dict | None:
    s = s.dropna()
    after = s[s.index > pd.Timestamp(call["base_date"])]
    if len(after) < call["days"]:
        return None
    t_date, t_level = after.index[call["days"] - 1], float(after.iloc[call["days"] - 1])
    chg = move(t_level, call["base_level"], call["unit"])
    if pd.isna(chg):
        return None
    up = chg > 0
    p_up = call["p"] if call["direction"] == "up" else 1 - call["p"]
    y = 1.0 if up else 0.0
    mag = bucket(chg, call.get("sigma"))
    base_up = call.get("base_up")
    mom_up = call.get("mom_up")
    return {"target_date": t_date.strftime("%Y-%m-%d"), "target_level": t_level, "change": chg,
            "outcome": "up" if up else "down", "outcome_mag": mag,
            "hit": (call["direction"] == "up") == up,
            "mag_hit": (mag == call["magnitude"]) if mag != "n/a" else None,
            "brier": (p_up - y) ** 2,
            "brier_base": (base_up - y) ** 2 if base_up is not None else math.nan,
            "brier_mom": (mom_up - y) ** 2 if mom_up is not None else math.nan}


def _agg(rows: list[dict]) -> dict:
    if not rows:
        return {"n": 0}
    b = float(np.mean([r["brier"] for r in rows]))
    bb_vals = [r["brier_base"] for r in rows if r.get("brier_base") is not None and not pd.isna(r.get("brier_base"))]
    bm_vals = [r["brier_mom"] for r in rows if r.get("brier_mom") is not None and not pd.isna(r.get("brier_mom"))]
    bb = float(np.mean(bb_vals)) if bb_vals else math.nan
    bm = float(np.mean(bm_vals)) if bm_vals else math.nan
    hits = [r for r in rows if r["hit"]]
    mag_hits = [r["mag_hit"] for r in hits if r.get("mag_hit") is not None]
    return {"n": len(rows), "hit": len(hits) / len(rows), "brier": b, "brier_base": bb, "brier_mom": bm,
            "skill_base": 1 - b / bb if (not pd.isna(bb) and bb) else math.nan,
            "skill_mom": 1 - b / bm if (not pd.isna(bm) and bm) else math.nan,
            "mag_hit": (sum(mag_hits) / len(mag_hits)) if mag_hits else math.nan}


def summarize(resolved: list[dict]) -> dict:
    by = lambda f: {k: _agg([r for r in resolved if r[f] == k]) for k in sorted({r[f] for r in resolved})}  # noqa: E731
    cal = []
    for lo, hi in CAL_BINS:
        rs = [r for r in resolved if lo <= r["p"] < hi]
        cal.append({"label": f"{lo:.0%}–{min(hi, 0.95):.0%}", "n": len(rs),
                    "said": float(np.mean([r["p"] for r in rs])) if rs else math.nan,
                    "hit": (sum(r["hit"] for r in rs) / len(rs)) if rs else math.nan})
    return {"summary": _agg(resolved), "by_horizon": by("horizon"), "by_driver": by("driver"),
            "by_asset": by("label"), "calibration": cal}


def score(asof: pd.Timestamp, forecasts: Path | None = None, daily: pd.DataFrame | None = None) -> dict:
    forecasts = forecasts or FORECASTS
    issued = sorted(p for p in forecasts.glob("*.json") if re.match(r"^\d{4}-\d{2}-\d{2}\.json$", p.name))
    files = [_read(p) for p in issued]
    calls = [c | {"issued": f["asof"], "week": f["week"]} for f in files if f for c in f["calls"]]
    if daily is None and calls:
        start = min(pd.Timestamp(c["base_date"]) for c in calls) - pd.Timedelta(days=10)
        daily, _ = fetch_history(sorted({c["key"] for c in calls}), start, asof)
    resolved, pending = [], []
    for c in calls:
        r = resolve(c, daily[c["key"]][daily.index <= asof]) if daily is not None and c["key"] in daily else None
        (resolved.append(c | r) if r else pending.append(c))
    out = metrics.to_jsonable({"asof": asof.strftime("%Y-%m-%d"), "issued_weeks": [f["week"] for f in files if f],
                               "resolved": sorted(resolved, key=lambda r: r["target_date"], reverse=True),
                               "pending": len(pending), **summarize(resolved)})
    forecasts.mkdir(parents=True, exist_ok=True)
    (forecasts / "scores.json").write_text(json.dumps(out, indent=1))
    return out


def render_scorecard(scores: dict | None, inputs: dict | None, template_dir: Path, out: Path) -> Path:
    from jinja2 import Environment, FileSystemLoader, select_autoescape
    env = Environment(loader=FileSystemLoader(template_dir), autoescape=select_autoescape(["html", "j2"]))
    env.filters.update(mv=_pct)
    out.write_text(env.get_template("forecasts.html.j2").render(sc=scores or {}, bt=(inputs or {}).get("backtest", {}),
                                                                bt_asof=(inputs or {}).get("asof"), horizons=list(HORIZONS),
                                                                labels={a["key"]: a["label"] for a in (inputs or {}).get("assets", [])},
                                                                conf=confidence))
    return out


def load_week(asof: str, forecasts: Path | None = None) -> dict | None:
    return _read((forecasts or FORECASTS) / f"{asof}.json")


def load_scores(forecasts: Path | None = None) -> dict | None:
    return _read((forecasts or FORECASTS) / "scores.json")
