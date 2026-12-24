"""Mid-week pulse: a short check of last week's story against the week so far.

Separate from the weekly analysis by design. A pulse lives in reports/pulse/<YYYY-MM-DD>/ (snapshot.json,
pulse.md, pulse.html), is never read by the weekly renderer, check, archive or published page, and only
*reads* the latest weekly story (thesis, scenarios, watch levels, threads) as its baseline.

It answers four questions on closing prices through the latest completed New York session:
  1. Is last week's thesis holding?   2. What changed since Friday's close?
  3. Where are consolidations and breakouts?   4. Which traps are forming?
"""

from __future__ import annotations

import json
import math
import re
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import requests

from . import analytics, metrics, sources
from .metrics import change, classify_setup, setup_metrics, technicals, value_on_or_before

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"
PULSES = REPORTS / "pulse"
UNIVERSE = ROOT / "config" / "universe.toml"
HISTORY_DAYS = 760
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# Names screened for setups and traps (closing prices). GLD duplicates gold, VIX is not a price trend.
SCREEN_GROUPS = ("equities_us", "sectors", "equities_global", "megacap_tech", "industries", "precious",
                 "gold_miners", "industrial", "pharma", "bond_etfs", "context")
SCREEN_EXCLUDE = {"vix", "gld"}
INDEX_KEYS = ("spx", "ndx", "dji", "rut", "nifty", "sx5e", "dax", "n225", "kospi", "hsi")
REF_SESSIONS = 50  # the closing range a breakout is judged against
MIN_WINDOW = 3  # traps need a few sessions to form, so early-week pulses also look at late last week
CHART_KEYS = ("spx", "ndx", "nifty", "gold", "gdx", "googl")
NOTABLE_Z = 2.0

# The pulse story's H2 headings -> section id (first keyword match wins).
SECTIONS = [
    ("bottom", ("bottom line",)),
    ("thesis", ("thesis",)),
    ("changed", ("changed",)),
    ("setups", ("consolidation", "breakout")),
    ("traps", ("trap",)),
    ("watchlist", ("watchlist",)),
    ("ahead", ("rest of the week", "still to come", "ahead")),
    ("sources", ("source",)),
]
REQUIRED = ["bottom", "thesis", "changed", "setups", "traps", "watchlist", "ahead", "sources"]
VERDICTS = ("holding", "bending", "breaking")
MIN_LINKS = 5
WORDS_MIN, WORDS_MAX = 500, 1400
LINK = re.compile(r"\]\((https?://[^)\s]+)\)")
GROUNDING = "vertexaisearch.cloud.google.com"
PCT = re.compile(r"(?<![\w.])([+\-−]\d+\.\d{2})%")
FIGURE = re.compile(r"[+\-−]?\$?\d{1,3}(?:,\d{3})+(?:\.\d+)?|[+\-−]?\$?\d+\.\d+|[+\-−]?\d+\s?(?:%|bp)")
MAX_FIGURES_PER_LINE = 10


NY_TZ = ZoneInfo("America/New_York")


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


def _is_us_market_holiday(ts: pd.Timestamp) -> bool:
    d = ts.date()
    y = d.year
    holidays = {
        _observed(date(y, 1, 1)),
        _observed(date(y + 1, 1, 1)),  # Jan 1 next year observed on Dec 31 if Sat
        _nth_weekday(y, 1, 0, 3),      # MLK Day
        _nth_weekday(y, 2, 0, 3),      # Presidents' Day
        _easter_sunday(y) - timedelta(days=2),  # Good Friday
        _nth_weekday(y, 5, 0, 5) if (_nth_weekday(y, 5, 0, 5)).month == 5 else _nth_weekday(y, 5, 0, 4),  # Memorial Day
        _observed(date(y, 7, 4)),      # Independence Day
        _nth_weekday(y, 9, 0, 1),      # Labor Day
        _nth_weekday(y, 11, 3, 4),     # Thanksgiving
        _observed(date(y, 6, 19)) if y >= 2021 else date(y, 12, 25),  # Juneteenth
        _observed(date(y, 12, 25)),    # Christmas
    }
    return d in holidays


# ---------------- dates ----------------
def pulse_asof(now: datetime | None = None) -> pd.Timestamp:
    """Date of the latest completed New York session (close + 30 min), skipping weekends and US holidays."""
    if now is None:
        now = datetime.now(NY_TZ)
    else:
        now = now.astimezone(NY_TZ) if now.tzinfo else now.replace(tzinfo=NY_TZ)
    d = pd.Timestamp(now.date())
    if now.time() < time(16, 30):
        d -= pd.Timedelta(days=1)
    while d.weekday() >= 5 or _is_us_market_holiday(d):
        d -= pd.Timedelta(days=1)
    return d


def prev_friday(asof: pd.Timestamp) -> pd.Timestamp:
    return asof - pd.Timedelta(days=asof.weekday() + 3)


def unavailable(asof: pd.Timestamp) -> str | None:
    """Why a pulse can't be built for this date (None if it can)."""
    if asof.weekday() >= 4:
        return "the week is complete — use the weekly refresh"
    if _is_us_market_holiday(asof):
        return f"{asof:%Y-%m-%d} is a US market holiday"
    return None


def pulse_dir(asof: pd.Timestamp) -> Path:
    return PULSES / asof.strftime("%Y-%m-%d")


def list_pulses(pulses: Path | None = None) -> list[str]:
    pulses = pulses or PULSES
    if not pulses.exists():
        return []
    return sorted(p.name for p in pulses.iterdir() if p.is_dir() and DATE_RE.match(p.name)
                  and (p / "snapshot.json").exists())


def baseline_dir(asof: pd.Timestamp, reports: Path | None = None) -> Path | None:
    """The latest weekly story that ended before this pulse's week (normally last week's)."""
    from .render import list_weeks
    reports = reports or REPORTS
    fri = prev_friday(asof)
    cands = []
    for w in list_weeks(reports):
        snap = _read(reports / w / "snapshot.json", {}) or {}
        if snap.get("asof") and pd.Timestamp(snap["asof"]) <= fri and (reports / w / "narrative.md").exists():
            cands.append((snap["asof"], w))
    return reports / max(cands)[1] if cands else None


def _read(path: Path, default=None):
    try:
        return json.loads(path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def _f(x) -> float:
    return math.nan if x is None else float(x)


# ---------------- screens ----------------
def wtd_z(weekly: pd.Series, unit: str, wtd: float, week: pd.Timestamp, sessions: int) -> float:
    """z of a partial-week move vs the prior 52 full-week moves, scaled to the sessions elapsed
    (random-walk scaling: mean x f, sd x sqrt(f) with f = sessions/5)."""
    hist = metrics.weekly_changes(weekly, unit).dropna()
    hist = hist[hist.index < week].tail(metrics.Z_LOOKBACK_WEEKS)
    if len(hist) < 20 or pd.isna(wtd) or not sessions:
        return math.nan
    f = sessions / 5
    sd = hist.std() * math.sqrt(f)
    return float((wtd - hist.mean() * f) / sd) if sd else math.nan


def range_events(s: pd.Series, window: int, ref: int = REF_SESSIONS) -> list[dict]:
    """Breaks of the prior `ref`-session closing range inside the last `window` sessions."""
    s = s.dropna()
    if len(s) < ref + window + 5:
        return []
    win, base = s.iloc[-window:], s.iloc[-(window + ref):-window]
    hi, lo, last = float(base.max()), float(base.min()), float(s.iloc[-1])
    out = []
    if win.max() > hi:
        out.append({"kind": "breakout_held" if last >= hi else "failed_breakout", "level": hi,
                    "extreme": float(win.max()), "date": win.idxmax().strftime("%Y-%m-%d"), "last": last})
    if win.min() < lo:
        out.append({"kind": "breakdown_held" if last <= lo else "failed_breakdown", "level": lo,
                    "extreme": float(win.min()), "date": win.idxmin().strftime("%Y-%m-%d"), "last": last})
    return out


def ma_events(s: pd.Series, window: int, n: int = 200) -> list[dict]:
    """Crosses of the n-day average inside the last `window` sessions, and whether they held."""
    s = s.dropna()
    d = pd.DataFrame({"c": s, "ma": s.rolling(n).mean()}).dropna()
    if len(d) < window + 2:
        return []
    ref, win, last = d.iloc[-window - 1], d.iloc[-window:], d.iloc[-1]
    above = win["c"] > win["ma"]
    if ref["c"] < ref["ma"] and above.any():
        kind = "reclaim_held" if last["c"] >= last["ma"] else "failed_reclaim"
    elif ref["c"] > ref["ma"] and (~above).any():
        kind = "loss_held" if last["c"] <= last["ma"] else "failed_loss"
    else:
        return []
    return [{"kind": kind, "ma": n, "level": float(last["ma"]), "last": float(last["c"])}]


TRAP_TEXT = {
    "failed_breakout": ("Bull trap", "Failed breakout: closed above its {ref}-day range top {level} on {date}, now back below at {last}",
                        "Back above {level} revives the breakout; staying below makes {level} resistance"),
    "failed_breakdown": ("Bear trap", "Failed breakdown: closed below its {ref}-day range floor {level} on {date}, now back above at {last}",
                         "A close back below {level} confirms the breakdown; holding above makes it a shakeout"),
    "failed_reclaim": ("Bull trap", "Reclaimed its {ma}-day average this week but closed back below it ({last} vs {level})",
                       "A close back above {level} is needed to call the reclaim real"),
    "failed_loss": ("Bear trap", "Lost its {ma}-day average this week but recovered it ({last} vs {level})",
                    "A close back below {level} would confirm the breakdown"),
}
HELD_TEXT = {
    "breakout_held": "Broke out above its {ref}-day range top {level} ({date}) and is holding at {last}",
    "breakdown_held": "Broke below its {ref}-day range floor {level} ({date}) and is holding at {last}",
    "reclaim_held": "Reclaimed its {ma}-day average ({level}); now {last}",
    "loss_held": "Lost its {ma}-day average ({level}); now {last}",
}


def _fmt(v: float, unit: str = "price") -> str:
    if v is None or pd.isna(v):
        return "–"
    if unit == "yield":
        return f"{v:.2f}%"
    if unit == "spread":
        return f"{v * 100:.0f} bp"
    return f"{v:,.2f}" if abs(v) < 10_000 else f"{v:,.0f}"


def screen(daily: pd.DataFrame, rows: dict[str, dict], asof: pd.Timestamp, fri: pd.Timestamp,
           sessions: int) -> tuple[list[dict], list[dict], list[dict]]:
    """(setups, held events, trap events) for the screen universe."""
    window = max(sessions, MIN_WINDOW)
    spx = daily["spx"] if "spx" in daily else None
    setups, held, traps = [], [], []
    for key, r in rows.items():
        if r.get("source") == "derived" or r["group"] not in SCREEN_GROUPS or key in SCREEN_EXCLUDE or r["unit"] != "price" or key not in daily:
            continue
        s = daily[key].dropna()
        s = s[s.index <= asof]
        if len(s) < 260 or s.index[-1] <= fri or (asof - s.index[-1]).days > metrics.STALE_DAYS:
            continue
        lbl = r["label"]
        if spx is not None:
            now_m = technicals(s, asof) | setup_metrics(s, spx, asof)
            fri_m = technicals(s, fri) | setup_metrics(s, spx, fri)
            now_s, fri_s = classify_setup(now_m), classify_setup(fri_m) if fri_m.get("range_pctile") is not None else "n/a"
            setups.append({"key": key, "label": lbl, "group": r["group"], "setup": now_s, "setup_prev": fri_s,
                           "changed": now_s != fri_s, "range_hi": now_m.get("range_hi"), "range_lo": now_m.get("range_lo"),
                           "range_pctile": now_m.get("range_pctile"), "range_pos": now_m.get("range_pos"),
                           "rs_4w": now_m.get("rs_4w"), "rs_13w": now_m.get("rs_13w"), "vs_200d": now_m.get("vs_200d"),
                           "rsi14": now_m.get("rsi14")})
        evs = range_events(s, window) + ma_events(s, window, 200)
        if key in INDEX_KEYS:
            evs += ma_events(s, window, 50)
        for e in evs:
            fmt = {"ref": REF_SESSIONS, "level": _fmt(e["level"]), "last": _fmt(e["last"]),
                   "date": e.get("date", ""), "ma": e.get("ma", "")}
            base = {"key": key, "label": lbl, "group": r["group"], "level": e["level"], "last": e["last"]}
            if e["kind"] in TRAP_TEXT:
                kind, ev, inv = TRAP_TEXT[e["kind"]]
                traps.append(base | {"type": kind, "rule": e["kind"], "evidence": ev.format(**fmt),
                                     "invalidation": inv.format(**fmt)})
            else:
                held.append(base | {"rule": e["kind"], "evidence": HELD_TEXT[e["kind"]].format(**fmt)})
        rsi = r.get("rsi14")
        if rsi is not None and not pd.isna(rsi) and (rsi >= 75 or rsi <= 25):
            hot = rsi >= 75
            traps.append({"key": key, "label": lbl, "group": r["group"], "type": "Stretched" if hot else "Washed out",
                          "rule": "rsi_extreme", "level": r.get("sma50"), "last": r.get("last"),
                          "evidence": f"RSI {rsi:.0f}, {r.get('vs_50d', math.nan):+.1f}% vs its 50-day "
                                      + ("— late buyers are exposed to a snap-back" if hot else "— shorts are exposed to a squeeze"),
                          "invalidation": f"Reversion toward the 50-day ({_fmt(r.get('sma50'))}) is the usual path"})
        z, v50 = r.get("z_wtd"), r.get("vs_50d")
        if z is not None and v50 is not None and not pd.isna(z) and not pd.isna(v50) and z >= 2 and v50 < -1:
            traps.append({"key": key, "label": lbl, "group": r["group"], "type": "Relief rally", "rule": "relief_rally",
                          "level": r.get("sma50"), "last": r.get("last"),
                          "evidence": f"{r['chg_wtd']:+.2f}% since Friday (z {z:+.1f}) but still {v50:+.1f}% vs its 50-day "
                                      f"({_fmt(r.get('sma50'))}) — rebounds inside a downtrend often stall at that average",
                          "invalidation": f"A close above the 50-day ({_fmt(r.get('sma50'))}) turns the bounce into a repair"})
    order = {k: i for i, k in enumerate(metrics.SETUP_ORDER)}
    setups.sort(key=lambda x: (order.get(x["setup"], 99), x.get("range_pctile") or 100))
    seen, uniq = set(), []
    for h in held:
        dedup_key = (h["key"], h["rule"], round(float(h["level"]), 4) if h.get("level") is not None else None)
        if dedup_key not in seen:
            seen.add(dedup_key)
            uniq.append(h)
    return setups, uniq, traps


def merge_relief(traps: list[dict], keep: set[str]) -> list[dict]:
    """Relief rallies in secondary names are one phenomenon: fold them into a single flag."""
    minor = [x for x in traps if x["rule"] == "relief_rally" and x["key"] not in keep]
    if len(minor) < 2:
        return traps
    names = "; ".join(f"{x['label']} {x['evidence'].split(' since')[0]}" for x in minor)
    merged = {"key": "relief_group", "label": "Sector relief rallies", "group": "cross-asset", "type": "Relief rally",
              "rule": "relief_rally", "level": None, "last": None,
              "evidence": f"Sharp bounces still below their 50-day averages: {names}",
              "invalidation": "Closes back above the 50-day averages would turn bounces into repairs"}
    return [x for x in traps if x not in minor] + [merged]


NOTABLE_SETUPS = ("Breaking out", "Coiled near highs", "Basing, RS turning up", "Coiled near lows", "Breaking down")
MUST_DISCUSS = 8  # the story must address the top-ranked trap flags; the rest are context


def prio(item: dict, watch_keys: set[str]) -> tuple:
    if item.get("rule") == "cash_crunch":
        return (-1, item.get("label", ""))
    k, g = item.get("key"), item.get("group")
    rank = (0 if k in watch_keys else 1 if k in INDEX_KEYS else 2 if g in ("cross-asset", "positioning")
            else 3 if g in ("sectors", "megacap_tech", "gold_miners", "precious", "context") else 4)
    return (rank, item.get("label", ""))


def divergences(rows: dict[str, dict], liquidity_ctx: dict | None = None) -> list[dict]:
    """Cross-asset non-confirmation: a move one market makes that the market that should confirm it doesn't."""
    w = {k: r.get("chg_wtd") for k, r in rows.items()}
    g = lambda k: (w.get(k) if w.get(k) is not None and not pd.isna(w.get(k)) else None)  # noqa: E731
    z_of = lambda k: (rows.get(k, {}).get("z_wtd") if rows.get(k, {}).get("z_wtd") is not None and not pd.isna(rows.get(k, {}).get("z_wtd")) else None)  # noqa: E731
    out = []

    def add(key, label, evidence, invalidation, *, typ="Non-confirmation", rule="divergence"):
        out.append({"key": key, "label": label, "group": "cross-asset", "type": typ,
                    "rule": rule, "evidence": evidence, "invalidation": invalidation, "level": None, "last": None})

    spx, hy, rsp, vix, rut = g("spx"), g("hy_oas"), g("rsp_spy"), g("vix"), g("rut")
    if spx is not None and spx > 0.5 and hy is not None and hy >= 8:
        add("hy_oas", "Credit vs S&P 500", f"S&P 500 {spx:+.2f}% while high-yield spreads widened {hy:+.0f} bp",
            "Spreads narrowing back would confirm the equity move")
    if spx is not None and spx > 0.5 and rsp is not None and rsp < -0.3:
        add("rsp_spy", "Breadth vs S&P 500", f"S&P 500 {spx:+.2f}% but equal-weight lagged cap-weight by {rsp:.2f}%",
            "Equal-weight catching up would broaden the rally")
    if spx is not None and spx > 0.5 and vix is not None and vix > 5:
        add("vix", "VIX vs S&P 500", f"S&P 500 {spx:+.2f}% with VIX also up {vix:+.1f}% — protection is being bought into the rally",
            "VIX easing with prices up would remove the warning")
    if spx is not None and spx > 0.5 and rut is not None and rut < -1:
        add("rut", "Small caps vs S&P 500", f"S&P 500 {spx:+.2f}% but Russell 2000 {rut:+.2f}%",
            "Small caps turning up would confirm risk appetite")
    if spx is not None and spx < -0.5 and hy is not None and hy <= -8:
        add("hy_oas", "Credit vs S&P 500 (bearish)", f"S&P 500 {spx:+.2f}% but high-yield spreads tightened {hy:+.0f} bp — credit isn't buying the sell-off",
            "Spreads widening would validate the equity weakness")

    gold, gdxg, real, dxy = g("gold"), g("gdx_gold"), g("real10"), g("dxy")
    gold_z = z_of("gold")
    if gold is not None and gold > 1 and gdxg is not None and gdxg < -1.5:
        add("gdx_gold", "Miners vs gold", f"Gold {gold:+.2f}% but GDX lagged the metal by {gdxg:.2f}%",
            "Miners outpacing gold again would confirm the metal's move")

    # Bullish gold vs macro headwinds (merge DXY + real10 into one flag when both fire to avoid crowding MUST top-8).
    real_div = gold is not None and gold > 1.5 and real is not None and real > 8
    dxy_div = (gold_z is not None and gold_z >= 1.5) and dxy is not None and dxy > 1.0
    if real_div and dxy_div:
        add("real10", "Gold vs real yields & DXY",
            f"Gold {gold:+.2f}% (z {gold_z:+.1f}) despite real 10Y {real:+.0f} bp and DXY {dxy:+.2f}% "
            f"(note EUR/JPY ~71% of DXY) — flows or haven demand may be driving the move",
            "Cooling real yields or dollar would validate the bid; fading flows can unwind fast")
    elif real_div:
        add("real10", "Gold vs real yields", f"Gold {gold:+.2f}% even as the 10-year real yield rose {real:+.0f} bp",
            "Flows or haven demand are driving gold, which can reverse faster than a rates-driven move")
    elif dxy_div:
        add("dxy", "Gold vs DXY divergence",
            f"Gold {gold:+.2f}% (z {gold_z:+.1f}) while DXY rose {dxy:+.2f}% (note EUR/JPY ~71% of DXY)",
            "Dollar easing or falling real yields would confirm; a sudden unwind flags haven-flow exhaustion")

    # Cash-crunch selling check: requires sharp session-scaled gold drop AND >= 2 independent stress confirmations.
    if gold_z is not None and gold_z <= -1.5:
        confirms: list[str] = []
        if isinstance(liquidity_ctx, dict):
            si_med = liquidity_ctx.get("sofr_iorb_median_bp")
            srf_ex = liquidity_ctx.get("srf_ex_turn_b")
            if (si_med is not None and si_med > 5) or (srf_ex is not None and srf_ex > 10):
                parts = []
                if si_med is not None and si_med > 5:
                    parts.append(f"SOFR minus IORB {si_med:+.1f} bp on normal days")
                if srf_ex is not None and srf_ex > 10:
                    parts.append(f"SRF ${srf_ex:.1f}B on normal days")
                confirms.append("funding stress (" + ", ".join(parts) + ")")
        vix_last, vix3m_last = rows.get("vix", {}).get("last"), rows.get("vix3m", {}).get("last")
        if vix_last is not None and vix3m_last and vix3m_last > 0 and (vix_last / vix3m_last) > 1.0:
            confirms.append(f"VIX/VIX3M {vix_last / vix3m_last:.2f} (inverted fear curve)")
        if spx is not None and spx < -2.0:
            confirms.append(f"S&P 500 {spx:+.2f}%")
        if hy is not None and hy >= 8:
            confirms.append(f"HY OAS {hy:+.0f} bp")
        if len(confirms) >= 2:
            rate_note = f"; note real 10Y also {real:+.0f} bp (rate shock overlap)" if (real is not None and real > 10) else ""
            add("gold_cash_crunch", "Gold cash-crunch selling",
                f"Gold {gold:+.2f}% (z {gold_z:+.1f}) alongside {len(confirms)} stress checks: "
                f"{', '.join(confirms)}{rate_note}. Note SOFR/IORB/HY lag equities and gold by one day",
                "Easing funding stress, VIX term structure back below 1.0, or stabilizing credit",
                typ="Cash crunch", rule="cash_crunch")
    return out


def crowding(positioning: list[dict]) -> list[dict]:
    out = []
    for p in positioning or []:
        pc = p.get("pctile_3y")
        if pc is None or pd.isna(pc) or 10 < pc < 90:
            continue
        net = p["net_pct_oi"]
        if pc >= 90:
            kind = "Crowded long" if net > 0 else "Shorts nearly covered"
        else:
            kind = "Crowded short" if net < 0 else "Longs nearly gone"
        out.append({"key": p["key"], "label": p["label"], "group": "positioning", "type": kind,
                    "rule": "crowded", "level": None, "last": None,
                    "evidence": f"Net {net:+.1f}% of open interest, {pc:.0f}th percentile of 3 years (CFTC, {p['date']})",
                    "invalidation": "One-sided positioning unwinds fastest on a surprise against it"})
    return out


# ---------------- baseline ----------------
def baseline_story(bdir: Path | None) -> dict:
    from .render import split_sections
    if bdir is None:
        return {}
    text = (bdir / "narrative.md").read_text() if (bdir / "narrative.md").exists() else ""
    secs = split_sections(text)
    cal = secs.get("calendar", {}).get("raw", "")
    scen = [re.sub(r"^\s*([-*+]|\d+\.)\s*", "", ln).strip() for ln in cal.splitlines()
            if re.search(r"\bIf\b", ln) and ("→" in ln or "then" in ln.lower())]
    threads = (_read(bdir / "threads.json", {}) or {}).get("threads", [])
    snap = _read(bdir / "snapshot.json", {}) or {}
    return {"week": bdir.name, "asof": snap.get("asof"), "thesis": secs.get("thesis", {}).get("raw", "").strip(),
            "scenarios": scen[:6],
            "regime": {"label": (snap.get("regime") or {}).get("label"), "score": (snap.get("regime") or {}).get("score")},
            "threads": [{"id": t.get("id"), "title": t.get("title"), "status": t.get("status"),
                         "last": ((t.get("updates") or [{}])[-1]).get("text", "")} for t in threads]}


# ---------------- snapshot ----------------
def build_pulse(daily: pd.DataFrame, instruments, groups: dict, asof: pd.Timestamp, patched: dict, cfg: dict,
                bdir: Path | None, fut: pd.DataFrame | None = None, positioning: list[dict] | None = None,
                liquidity_ctx: dict | None = None) -> dict:
    snap, weekly = metrics.build_snapshot(daily, instruments, groups, asof, patched, cfg)
    d = metrics.add_derived(daily[daily.index <= asof])
    fri = prev_friday(asof)
    anchor = d["spx"].dropna() if "spx" in d else pd.Series(dtype=float)
    days = anchor[(anchor.index > fri) & (anchor.index <= asof)].index
    sessions = len(days)
    week = metrics.week_end(asof)

    rows: dict[str, dict] = {}
    for r in snap["instruments"]:
        k = r["key"]
        if k not in d:
            continue
        base, _ = value_on_or_before(d[k], fri)
        wtd = change(_f(r.get("last")), base, r["unit"])
        inst_s = d[k].dropna()
        inst_sessions = int(((inst_s.index > fri) & (inst_s.index <= asof)).sum())
        last_dt = inst_s.index[-1] if len(inst_s) else None
        if last_dt is None or last_dt <= fri or inst_sessions == 0 or k not in weekly:
            z = math.nan
        else:
            z = wtd_z(weekly[k], r["unit"], wtd, week, inst_sessions)
        keep = ("key", "label", "source", "group", "unit", "last", "last_date", "prelim", "vs_50d", "vs_200d",
                "sma50", "sma200", "rsi14", "hi_52w", "lo_52w", "from_hi", "setup", "range_hi", "range_lo", "range_pctile")
        rows[k] = {f: r.get(f) for f in keep} | {"base": base, "chg_wtd": wtd, "z_wtd": z,
                                                 "notable": bool(not pd.isna(z) and abs(z) >= NOTABLE_Z)}

    setups, held, traps = screen(d, rows, asof, fri, sessions)
    traps += divergences(rows, liquidity_ctx) + crowding(positioning or [])
    wkeys = set((cfg.get("watchlist") or {}).get("rows", []))
    traps = merge_relief(traps, wkeys | set(INDEX_KEYS))
    traps.sort(key=lambda x: prio(x, wkeys))
    held.sort(key=lambda x: prio(x, wkeys))
    for i, tr in enumerate(traps):
        tr["must"] = i < MUST_DISCUSS
    watch = (_read(bdir / "watch.json", {}) or {}) if bdir else {}
    units = {k: r["unit"] for k, r in rows.items()}
    items = watch.get("items", [])
    scored = analytics.evaluate_watch(items, d, units, fri, asof)
    dists = analytics.watch_distance(items, rows, units)
    for w, d_row in zip(scored, dists):
        w["distance"] = d_row.get("distance")

    hist = snap.get("regime_history") or []
    fp = None
    if fut is not None and not fut.empty:
        effr = _f(rows.get("effr", {}).get("last"))
        fp = analytics.fed_path(fut, effr, asof)
        fp["chg_wtd_bp"] = [(a - value_on_or_before(fut[m], fri)[0]) * 100 if not pd.isna(a) else math.nan
                            for a, m in zip(fp["series"]["now"], fp["months"])]

    wl = cfg.get("watchlist", {})
    chart_keys = [k for k in CHART_KEYS if k in d]
    ctx = d.loc[d.index <= asof, chart_keys].dropna(how="all").tail(30)
    out = {
        "kind": "pulse", "date": asof.strftime("%Y-%m-%d"), "dow": asof.strftime("%a"),
        "week": metrics.iso_week_label(asof), "since": fri.strftime("%Y-%m-%d"), "sessions": sessions,
        "session_days": [x.strftime("%a") for x in days],
        "generated_at": datetime.now(ZoneInfo("UTC")).strftime("%Y-%m-%d %H:%M UTC"),
        "groups": groups, "instruments": list(rows.values()),
        "notable": [k for k, r in sorted(rows.items(), key=lambda kv: -abs(_f(kv[1]["z_wtd"]) if not pd.isna(_f(kv[1]["z_wtd"])) else 0))
                    if r["notable"] and r["group"] not in ("regime_inputs", "breadth")],
        "regime": snap.get("regime"),
        "regime_friday": ({"score": hist[-2]["score"], "label": hist[-2]["label"]} if len(hist) > 1 else None),
        "regime_flips": snap.get("regime_flips", []),
        "week_days": snap.get("week_days", []),
        "watch": scored, "setups": setups, "held": held, "traps": traps,
        "fed_path": fp, "positioning": positioning or [], "liquidity_ctx": liquidity_ctx,
        "baseline": baseline_story(bdir), "watchlist": wl,
        "chart": {"dates": [x.strftime("%Y-%m-%d") for x in ctx.index],
                  **{k: [None if pd.isna(v) else round(float(v), 4) for v in ctx[k]] for k in chart_keys}},
        "prelim": patched, "warnings": snap.get("warnings", []),
    }
    return metrics.to_jsonable(out)


def fetch(asof: pd.Timestamp) -> Path:
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
    if why := unavailable(asof):
        raise SystemExit(f"No pulse for {asof:%a %Y-%m-%d}: {why}.")
    cfg = sources.load_config(UNIVERSE)
    instruments, groups = sources.load_universe(UNIVERSE)
    start = asof - pd.Timedelta(days=HISTORY_DAYS)
    print(f"Pulse {asof:%a %Y-%m-%d}: fetching {len(instruments)} instruments …")
    yf_df = sources.fetch_yahoo(instruments, start, asof)
    fred_df = sources.fetch_fred(instruments, start)
    warnings, fut, pos = [], None, []
    fred_df, patched = sources.treasury_topup(fred_df, instruments, asof, warnings)
    daily = yf_df.join(fred_df, how="outer").sort_index()
    try:
        fut = sources.fetch_fed_futures(asof, cfg.get("fed_path", {}).get("months_ahead", 9))
    except (requests.RequestException, RuntimeError, ValueError, KeyError, OSError) as exc:
        warnings.append(f"Fed path unavailable: {exc}")
    try:
        cot = sources.fetch_cot(cfg.get("cot", []), asof - pd.DateOffset(years=3, weeks=2))
        pos = analytics.positioning(cot, cfg.get("cot", []), asof)
    except (requests.RequestException, RuntimeError, ValueError, KeyError, OSError) as exc:
        warnings.append(f"Positioning (CFTC) unavailable: {exc}")
    liq_ctx: dict | None = None
    try:
        from . import liquidity

        ctx: dict = {}
        try:
            iorb = sources.fetch_iorb_optional(asof - pd.Timedelta(days=45), asof)
            sofr = fred_df["sofr"].dropna() if "sofr" in fred_df else pd.Series(dtype="float64", index=pd.DatetimeIndex([]))
            pair = pd.DataFrame({"sofr": sofr, "iorb": iorb}).dropna() if (not sofr.empty and not iorb.empty) else pd.DataFrame()
            if not pair.empty:
                pair = pair[pair.index <= asof]
            if not pair.empty:
                sp = (pair["sofr"] - pair["iorb"]) * 100.0
                turns = pd.Series([liquidity.turn_tag(d) for d in sp.index], index=sp.index)
                ex = sp[turns.isna()].tail(5)
                ctx["sofr_iorb_bp"] = float(sp.iloc[-1])
                ctx["sofr_iorb_median_bp"] = float(ex.median()) if not ex.empty else float(sp.iloc[-1])
                ctx["sofr_iorb_date"] = sp.index[-1].strftime("%Y-%m-%d")
                ctx["sofr_iorb_turn"] = turns.iloc[-1]
        except (requests.RequestException, RuntimeError, ValueError, KeyError, OSError) as exc:
            warnings.append(f"IORB unavailable for pulse: {exc}")
        srf_start = asof - pd.Timedelta(days=20)
        srf, srf_src, fb_reason = pd.DataFrame(), "unavailable", None
        try:
            srf = sources.fetch_nyfed_srf(
                srf_start,
                asof,
                last_two_weeks=(asof >= pulse_asof() - pd.Timedelta(days=10)),
            )
            srf_src = "nyfed"
            srf = (
                srf[srf.index <= asof].dropna(subset=["accepted_b"]).sort_index()
                if (not srf.empty and "accepted_b" in srf)
                else pd.DataFrame()
            )
            if srf.empty and len(pd.bdate_range(srf_start, asof)) > 0:
                fb_reason = "NY Fed SRF returned empty"
        except (requests.RequestException, RuntimeError, ValueError, KeyError, OSError) as exc:
            fb_reason = f"NY Fed SRF unavailable ({exc})"
        if fb_reason is not None:
            warnings.append(f"{fb_reason}; trying RPONTTLD fallback.")
            try:
                srf = sources.fetch_rponttld_fallback(srf_start, asof)
                srf_src = "rponttld"
            except (requests.RequestException, RuntimeError, ValueError, KeyError, OSError) as fb_exc:
                warnings.append(f"RPONTTLD fallback unavailable: {fb_exc}")
                srf, srf_src = pd.DataFrame(), "unavailable"
        if not srf.empty and "accepted_b" in srf:
            srf = srf[srf.index <= asof].dropna(subset=["accepted_b"]).sort_index()
            if not srf.empty:
                turns = [liquidity.turn_tag(d) for d in srf.index]
                ex_idx = [i for i, t in enumerate(turns) if t is None]
                recent_ex_val = (
                    float(srf["accepted_b"].iloc[ex_idx[-1]])
                    if (ex_idx and (len(srf) - ex_idx[-1]) <= 5)
                    else None
                )
                ctx["srf_b"] = float(srf["accepted_b"].iloc[-1])
                ctx["srf_ex_turn_b"] = recent_ex_val if recent_ex_val is not None else float(srf["accepted_b"].iloc[-1])
                ctx["srf_date"] = srf.index[-1].strftime("%Y-%m-%d")
                ctx["srf_turn"] = turns[-1]
                ctx["srf_source"] = srf_src
        if ctx:
            liq_ctx = ctx
    except (requests.RequestException, RuntimeError, ValueError, KeyError, OSError) as exc:
        warnings.append(f"Funding context unavailable: {exc}")
    bdir = baseline_dir(asof)
    p = build_pulse(daily, instruments, groups, asof, patched, cfg, bdir, fut, pos, liq_ctx)
    p["warnings"] += warnings + ([] if bdir else ["No earlier weekly story found to check against."])
    from . import verify
    verify.save_baseline("pulse", asof.strftime("%Y-%m-%d"), ROOT)
    out = pulse_dir(asof)
    out.mkdir(parents=True, exist_ok=True)
    (out / "snapshot.json").write_text(json.dumps(p, indent=1))
    print(f"Wrote {out.relative_to(ROOT)}/snapshot.json · {p['sessions']} session(s) since {p['since']} · "
          f"baseline {p['baseline'].get('week', 'none')} · {len(p['traps'])} trap flag(s)")
    return out


# ---------------- facts sheet ----------------
def _chg(v, unit) -> str:
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return "–"
    return f"{v:+.2f}%" if unit == "price" else f"{v:+.0f}bp"


def _fn(v, fmt: str = "{:+.1f}") -> str:
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return "–"
    return fmt.format(v)


def facts_text(p: dict) -> str:
    days = "–".join([p["session_days"][0], p["session_days"][-1]]) if len(p["session_days"]) > 1 else "".join(p["session_days"])
    by = {r["key"]: r for r in p["instruments"]}
    out = [f"# PULSE FACTS {p['date']} ({p['dow']}) — week {p['week']}, {p['sessions']} session(s) since Friday {p['since']} close ({days})",
           "Quote numbers exactly as written. WTD = change since last Friday's close (prices %, yields/spreads bp).",
           "z = the move vs the prior 52 weekly moves, scaled to the sessions so far. 'P' = preliminary Treasury.gov yield.",
           "[keys] are for reference only — in the story write plain names, never keys or backticks.", ""]
    b = p.get("baseline") or {}
    if b:
        reg_b = b.get("regime") or {}
        out += [f"## Baseline: weekly story {b.get('week', '–')} (week ending {b.get('asof', '–')}) — regime then "
                f"{reg_b.get('label', '–')} ({reg_b.get('score', '–')})",
                "Thesis: " + re.sub(r"\s+", " ", b.get("thesis", "")).strip()]
        out += ["Scenario: " + s for s in b.get("scenarios", [])]
        out += [f"Thread [{t['id']}] {t['title']} ({t.get('status')}): {t['last']}" for t in b.get("threads", [])]
        out.append("")
    reg, rf = p.get("regime") or {}, p.get("regime_friday") or {}
    out.append(f"## Regime now: {reg.get('label')} {reg.get('score')} of ±{reg.get('max')} (Friday: {rf.get('label')} {rf.get('score')})")
    out += [f"- {g['name']}: {g['status']} — {g['reading']} | flips if: {g['flip']}" for g in reg.get("signals", [])]
    if p.get("regime_flips"):
        out.append("- FLIPPED since Friday: " + ", ".join(f"{f['name']} {f['from']}→{f['to']}" for f in p["regime_flips"]))
    out.append("")
    out.append("## Day by day")
    for dd in p.get("week_days", []):
        if not dd.get("open"):
            out.append(f"- {dd['dow']} {dd['date']}: closed")
            continue
        out.append(f"- {dd['dow']} {dd['date']}: S&P {_fn(dd.get('spx'), '{:+.2f}%')}, NDX {_fn(dd.get('ndx'), '{:+.2f}%')}, 10y "
                   f"{_fn(dd.get('ust10'), '{:+.0f}bp')}, gold {_fn(dd.get('gold'), '{:+.2f}%')}, VIX {_fn(dd.get('vix'), '{:.1f}')}")
    out.append("")
    out.append("## Notable since Friday (|z| >= 2): " + (", ".join(
        f"{by[k]['label']} {_chg(by[k].get('chg_wtd'), by[k]['unit'])} (z {_fn(by[k].get('z_wtd'))})"
        for k in p["notable"] if k in by) or "none"))
    out.append("")
    out.append(f"## Last week's watch levels ({b.get('week', '–')}), checked since Friday")
    for w in p.get("watch", []):
        dist = w.get("distance")
        latest = _fn(w.get("close"), "{:,.2f}")
        out.append(f"- {w['label']}: {w['result']} (level {w.get('level')}, latest {latest}"
                   + (f", distance {_fn(dist, '{:+.1f}')}{'%' if w.get('unit', 'price') == 'price' else 'bp'}"
                      if dist is not None else "") + ")")
    out.append("")
    out.append("## TRAPS flagged by the screen (closing prices), ranked by relevance to the reader")
    out.append("MUST = address it in 'Traps forming' (confirm with news/flows, or say why it doesn't matter); others are context.")
    for t in p.get("traps", []):
        out.append(f"- {'MUST ' if t.get('must') else ''}[{t['key']}] {t['label']} — {t['type']}: {t['evidence']}. "
                   f"Line in the sand: {t['invalidation']}.")
    if not p.get("traps"):
        out.append("- none flagged")
    out.append("")
    out.append("## Breaks that are holding")
    held = p.get("held", [])
    out += [f"- [{h['key']}] {h['label']}: {h['evidence']}" for h in held[:16]] or ["- none"]
    if len(held) > 16:
        out.append(f"- … and {len(held) - 16} more (see the page's table)")
    out.append("")
    out.append("## Setups (50-day closing range; setup now vs Friday; trigger = range edge)")
    for s in p.get("setups", []):
        if s["setup"] not in NOTABLE_SETUPS:
            continue
        chg = f" (NEW — was {s['setup_prev']})" if s["changed"] else ""
        out.append(f"- [{s['key']}] {s['label']}: {s['setup']}{chg} | range {_fmt(s.get('range_lo'))}–{_fmt(s.get('range_hi'))}"
                   f" | tightness pctile {_fn(s.get('range_pctile'), '{:.0f}')} | RS4w {_fn(s.get('rs_4w'))} RS13w {_fn(s.get('rs_13w'))}")
    out.append("")
    fp = p.get("fed_path")
    if fp:
        out.append(f"## Fed path (futures; EFFR {_fn(fp.get('effr'), '{:.2f}')}%): implied rate, change since Friday")
        out += [f"- {m}: {r:.3f}% ({c:+.1f}bp)" for m, r, c in zip(fp["labels"], fp["series"]["now"], fp["chg_wtd_bp"])
                if r is not None and c is not None]
        out.append("")
    if p.get("positioning"):
        out.append("## Positioning (CFTC, Tuesday data)")
        out += [f"- {x['label']}: {_fn(x.get('net_pct_oi'))}% of OI, 3y pctile {_fn(x.get('pctile_3y'), '{:.0f}')}, as of {x['date']}"
                for x in p["positioning"]]
        out.append("")
    lc = p.get("liquidity_ctx")
    if isinstance(lc, dict):
        bits = []
        if lc.get("sofr_iorb_bp") is not None:
            tt = f" ({lc['sofr_iorb_turn']})" if lc.get("sofr_iorb_turn") else ""
            bits.append(f"SOFR−IORB {_fn(lc.get('sofr_iorb_median_bp'))}bp 5d ex-turn / {_fn(lc.get('sofr_iorb_bp'))}bp latest {lc.get('sofr_iorb_date', '')}{tt}")
        if lc.get("srf_b") is not None:
            tt = f" ({lc['srf_turn']})" if lc.get("srf_turn") else ""
            prx = " [RPONTTLD]" if lc.get("srf_source") == "rponttld" else ""
            bits.append(
                f"SRF ${_fn(lc.get('srf_ex_turn_b'), '{:.2f}')}B ex-turn / "
                f"${_fn(lc.get('srf_b'), '{:.2f}')}B latest {lc.get('srf_date', '')}{tt}{prx}"
            )
        if bits:
            out += ["## Funding plumbing (SOFR/IORB lag same-day gold/VIX by 1 day; 'ex-turn' excludes month/quarter-end & tax days): " + " | ".join(bits), ""]
    order = p["groups"]["order"]
    labels = p["groups"]["labels"]
    out.append("## All instruments (WTD since Friday)")
    for g in order:
        rs = [r for r in p["instruments"] if r["group"] == g]
        if not rs:
            continue
        out.append(f"### {labels.get(g, g)}")
        for r in rs:
            bits = [f"{r['label']} [{r['key']}]", f"last {_fmt(r.get('last'), r['unit'])}{' P' if r.get('prelim') else ''}",
                    f"WTD {_chg(r.get('chg_wtd'), r['unit'])}", f"z {_fn(r.get('z_wtd'))}"]
            if r.get("vs_50d") is not None:
                bits.append(f"vs50d {_fn(r.get('vs_50d'), '{:+.1f}%')}")
            if r.get("vs_200d") is not None:
                bits.append(f"vs200d {_fn(r.get('vs_200d'), '{:+.1f}%')}")
            if r.get("rsi14") is not None:
                bits.append(f"RSI {_fn(r.get('rsi14'), '{:.0f}')}")
            if r.get("last_date") and r["last_date"] != p["date"]:
                bits.append(f"last print {r['last_date']}")
            out.append("- " + " | ".join(bits))
    if p.get("warnings"):
        out += ["", "## Data warnings"] + [f"- {w}" for w in p["warnings"]]
    return "\n".join(out)


# ---------------- story ----------------
def split(text: str) -> dict[str, dict]:
    out: dict[str, dict] = {}
    parts = re.split(r"^##\s+(.+?)\s*$", text, flags=re.M)
    for heading, body in zip(parts[1::2], parts[2::2]):
        h = heading.lower()
        sid = next((s for s, kws in SECTIONS if any(k in h for k in kws)), None)
        if sid and body.strip():
            out.setdefault(sid, {"heading": heading.strip(), "raw": ""})
            out[sid]["raw"] = (out[sid]["raw"] + "\n\n" + body.strip()).strip()
    return out


def verdict(secs: dict) -> str | None:
    blob = (secs.get("thesis", {}).get("heading", "") + " " + secs.get("thesis", {}).get("raw", "")[:400]).lower()
    m = re.search(r"verdict\W{0,4}(holding|bending|breaking)", blob) or re.search(r"\b(holding|bending|breaking)\b", blob)
    return m.group(1) if m else None


def check(pdir: Path) -> tuple[list[str], list[str]]:
    errors, warnings = [], []
    p = _read(pdir / "snapshot.json")
    if p is None:
        return [f"No snapshot in {pdir}; run `mr pulse-fetch` first."], []
    path = pdir / "pulse.md"
    if not path.exists():
        return [f"{path.relative_to(ROOT) if ROOT in path.parents else path} not written yet."], []
    text = path.read_text()
    secs = split(text)
    for sid in REQUIRED:
        if sid not in secs:
            errors.append(f"Missing section: {dict(SECTIONS)[sid][0].title()}")
    words = len(re.sub(r"\(https?://[^)]+\)", "", text).split())
    if words > WORDS_MAX:
        errors.append(f"Too long: {words} words (max {WORDS_MAX}). Cut repetition; this is a 10-minute read.")
    elif words < WORDS_MIN:
        warnings.append(f"Short: {words} words (aim for {WORDS_MIN}–1,200).")
    links = LINK.findall(text)
    real = [u for u in links if GROUNDING not in u]
    if any(GROUNDING in u for u in links):
        errors.append("Grounding-redirect links found; resolve them with `uv run mr resolve <url>` and cite the publisher.")
    if len(set(real)) < MIN_LINKS:
        errors.append(f"Only {len(set(real))} distinct publisher links (need at least {MIN_LINKS}).")
    if not verdict(secs):
        errors.append("Thesis check must state a verdict: Holding, Bending or Breaking.")
    if "`" in text:
        errors.append("Backticks found; write plain names (no data keys or code formatting).")
    # Readability: a decision read, not analyst notes.
    body = re.split(r"(?im)^##\s+sources\b", text, maxsplit=1)[0]
    bolds = len(re.findall(r"\*\*[^*]*\d[^*]*\*\*", body))
    limit = max(30, int(words * 0.04))
    if bolds > limit:
        errors.append(f"{bolds} bolded figures (max ~{limit}): bold only the one number that decides each point.")
    dense = [ln.strip()[:50] for ln in body.splitlines()
             if len(FIGURE.findall(re.sub(r"\(https?://[^)]+\)", "", ln))) > MAX_FIGURES_PER_LINE]
    if dense:
        errors.append(f"{len(dense)} bullet(s)/paragraph(s) pack more than {MAX_FIGURES_PER_LINE} figures — name the 2–4 "
                      "names that matter with their trigger and say what they mean; the page's tables hold the rest: "
                      + " | ".join(dense[:4]))
    plain = re.sub(r"\(https?://[^)]+\)", "", text).lower()
    trap_sec = re.sub(r"\(https?://[^)]+\)", "", secs.get("traps", {}).get("raw", "")).lower()
    setup_sec = re.sub(r"\(https?://[^)]+\)", "", secs.get("setups", {}).get("raw", "")).lower()

    def named(label: str, blob: str) -> bool:
        lab = label.lower()
        if "gold cash-crunch" in lab:
            return "gold" in blob and any(w in blob for w in ("cash crunch", "cash-crunch", "funding", "liquidat", "forced selling"))
        if "gold vs real yields & dxy" in lab:
            return "gold" in blob and "real" in blob and ("dxy" in blob or "dollar" in blob)
        if "gold vs real yields" in lab:
            return "gold" in blob and "real" in blob
        if "gold vs dxy" in lab:
            return "gold" in blob and ("dxy" in blob or "dollar" in blob)
        base = re.sub(r"\([^)]*\)", "", lab).strip()
        short = re.split(r"[\s(/,:]", base)[0]
        sig = next((w for w in re.findall(r"[a-z0-9&]+", base) if len(w) >= 4), "")
        return (lab in blob or base in blob or (len(short) >= 3 and short in blob) or (sig and sig in blob)
                or any(len(t) >= 3 and t in blob for t in re.findall(r"\(([^)]+)\)", lab)))

    for t in p.get("traps", []):
        if t.get("must", True) and not named(t["label"], trap_sec):
            errors.append(f"Traps forming must address the flagged {t['type'].lower()} in {t['label']} (or say why it doesn't matter).")
    wkeys = set((p.get("watchlist") or {}).get("rows", [])) | set(INDEX_KEYS)
    for h in p.get("held", []):
        if h["key"] in wkeys and not named(h["label"], setup_sec + " " + trap_sec):
            warnings.append(f"Consolidation and breakouts doesn't mention {h['label']} ({h['rule'].replace('_', ' ')}).")
    wl_sec = re.sub(r"\(https?://[^)]+\)", "", secs.get("watchlist", {}).get("raw", "")).lower()
    by = {r["key"]: r for r in p["instruments"]}
    for k in (p.get("watchlist") or {}).get("featured", []):
        if k in by and not named(by[k]["label"], wl_sec):
            errors.append(f"Your watchlist must cover {by[k]['label']}.")
    for f in p.get("regime_flips", []):
        if f["name"].lower().split()[0] not in plain:
            errors.append(f"Regime signal '{f['name']}' flipped since Friday ({f['from']}→{f['to']}); explain it.")
    ahead = secs.get("ahead", {}).get("raw", "")
    if len(re.findall(r"(^|\n)\s*([-*+]|\d+\.)?\s*\**If\b", ahead)) < 2:
        errors.append("Rest of the week needs at least 2 'If … → …' scenarios with levels.")
    mp = pdir / "map.json"
    if not mp.exists():
        errors.append("map.json missing — write the 'what drove what since Friday' graph (see prompts/pulse.md)")
    else:
        try:
            m = json.loads(mp.read_text())
        except json.JSONDecodeError as exc:
            errors.append(f"map.json is not valid JSON: {exc}")
        else:
            from .storymap import validate
            e, w = validate(m, by, pd.Timestamp(p["since"]), pd.Timestamp(p["date"]), "pulse",
                            (p.get("watchlist") or {}).get("featured") or None)
            errors += [f"map.json: {x}" for x in e]
            warnings += [f"map.json: {x}" for x in w]
    known = {f"{r['chg_wtd']:+.2f}" for r in p["instruments"] if r.get("chg_wtd") is not None and r["unit"] == "price"}
    known |= {f"{d[k]:+.2f}" for d in p.get("week_days", []) for k in ("spx", "ndx", "gold", "dxy") if d.get(k) is not None}
    missing = sorted({m.replace("−", "-") for m in PCT.findall(plain)} - known)
    if missing:
        warnings.append("Percentages not found in the pulse snapshot (check them): " + ", ".join(missing[:8]))
    from .check import readability_warnings
    warnings += readability_warnings(text, skip_sections=("sources",))
    return errors, warnings


# ---------------- render ----------------
def render(pdir: Path, template_dir: Path) -> Path:
    from jinja2 import Environment, FileSystemLoader, select_autoescape

    from . import charts, storymap
    from .render import MERMAID_SRI, MERMAID_URL, fmt_chg, fmt_level, fmt_watch_level, fmt_z, md_html, md_inline

    p = json.loads((pdir / "snapshot.json").read_text())
    text = (pdir / "pulse.md").read_text() if (pdir / "pulse.md").exists() else ""
    smap = storymap.load(pdir / "map.json") or {}
    causal = smap.get("causal") if isinstance(smap.get("causal"), dict) else None
    secs = split(text)
    story = {sid: md_html(s["raw"]) for sid, s in secs.items()}
    by = {r["key"]: r for r in p["instruments"]}
    wl = p.get("watchlist") or {}
    strip_keys = [k for k in (*wl.get("featured", []), "ndx", "ust10", "ust2", "dxy", "vix", "hy_oas", "usdinr") if k in by]
    figs = {}
    ch = p.get("chart") or {}
    if ch.get("dates"):
        import plotly.graph_objects as go
        fig = go.Figure()
        for i, k in enumerate(x for x in CHART_KEYS if x in ch):
            vals = ch[k]
            ref = next((vals[j] for j in range(len(vals) - 1, -1, -1) if ch["dates"][j] <= p["since"] and vals[j]), None)
            if not ref:
                continue
            fig.add_trace(go.Scatter(x=ch["dates"], y=[None if v is None else v / ref * 100 for v in vals],
                                     name=by.get(k, {}).get("label", k), mode="lines", connectgaps=True,
                                     line=dict(width=2.2 if k in ("spx", "gold") else 1.6, color=charts.PALETTE[i % len(charts.PALETTE)])))
        fig.add_vline(x=p["since"], line=dict(dash="dot", width=1, color="#888"))
        fig.add_annotation(x=p["since"], y=1, yref="paper", text="Friday close = 100", showarrow=False,
                           xanchor="right", yanchor="bottom", font=dict(size=11))
        figs["context"] = charts.to_json(charts._base(fig, 320, yaxis=dict(title=dict(text="rebased to last Friday = 100"))))
    env = Environment(loader=FileSystemLoader(template_dir), autoescape=select_autoescape(["html", "j2"]))
    env.filters.update(level=fmt_level, chg=fmt_chg, z=fmt_z, wlevel=fmt_watch_level)
    env.globals.update(zip=zip)
    others = [d for d in list_pulses(pdir.parent) if d != pdir.name]
    b = p.get("baseline") or {}
    html = env.get_template("pulse.html.j2").render(
        p=p, story=story, secs=secs, strip=[by[k] for k in strip_keys], verdict=verdict(secs),
        traps=p.get("traps", []), held=p.get("held", []),
        setups=[s for s in p.get("setups", []) if s["setup"] in NOTABLE_SETUPS],
        watch=p.get("watch", []), watchlist=[by[k] for k in wl.get("rows", []) if k in by],
        thesis=md_inline(b.get("thesis", "")) if b.get("thesis") else "", baseline=b,
        figs=figs, plotly_url=charts.PLOTLYJS_URL, plotly_sri=charts.PLOTLYJS_SRI,
        others=others[-6:], mermaid_url=MERMAID_URL, mermaid_sri=MERMAID_SRI,
        causal_src=storymap.causal_source(causal, by, "chg_wtd") if causal else "",
        causal_events=storymap.event_sources(causal) if causal else [],
        weekly_href=f"../../{b['week']}/dashboard.html" if b.get("week") else "../../index.html",
        days="–".join([p["session_days"][0], p["session_days"][-1]]) if len(p["session_days"]) > 1 else "".join(p["session_days"]),
    )
    out = pdir / "pulse.html"
    out.write_text(html)
    return out


def latest(pulses: Path | None = None) -> dict | None:
    """The newest pulse that has a written story, for the dashboard banner."""
    pulses = pulses or PULSES
    for name in reversed(list_pulses(pulses)):
        if (pulses / name / "pulse.html").exists() and (pulses / name / "pulse.md").exists():
            p = _read(pulses / name / "snapshot.json", {}) or {}
            v = verdict(split((pulses / name / "pulse.md").read_text()))
            return {"date": name, "url": f"/pulse/{name}/pulse.html", "dow": p.get("dow"), "week": p.get("week"),
                    "baseline": (p.get("baseline") or {}).get("week"), "verdict": v}
    return None
