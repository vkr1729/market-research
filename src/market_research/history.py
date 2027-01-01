"""What followed similar setups in the past. Describes; never forecasts. Setups are fixed in config/history.toml."""

from __future__ import annotations

import math
from bisect import bisect_left
from collections.abc import Callable
from statistics import median, quantiles

MIN_CASES = 8
P_LIMIT = 0.05   # with about 12 setups on the site, 0.10 would call one of them special every week by luck
Series = list[float | None]  # one value per week, aligned to a shared list of week-ending dates
Flags = list[bool | None]    # None = not enough history yet to tell


# ---------------- transforms: each value uses only data up to that week ----------------
def change(x: Series, n: int, *, pct: bool) -> Series:
    return [None if i < n or x[i] is None or x[i - n] is None else
            (x[i] / x[i - n] - 1) * 100 if pct else x[i] - x[i - n] for i in range(len(x))]


def percentile(x: Series, n: int, min_obs: int = 156) -> Series:
    out: Series = []
    for i, v in enumerate(x):
        win = [w for w in x[max(0, i - n + 1): i + 1] if w is not None]
        out.append(None if v is None or len(win) < min(min_obs, n) else sum(w <= v for w in win) / len(win) * 100)
    return out


def average_gap(x: Series, n: int) -> Series:
    """Per cent above or below the n-week average."""
    out: Series = []
    for i, v in enumerate(x):
        win = [w for w in x[max(0, i - n + 1): i + 1] if w is not None]
        out.append(None if v is None or len(win) < n else (v / (sum(win) / len(win)) - 1) * 100)
    return out


def is_extreme(x: Series, n: int, *, high: bool) -> Flags:
    """At its highest or lowest of the last n weeks."""
    out: Flags = []
    for i, v in enumerate(x):
        win = [w for w in x[max(0, i - n + 1): i + 1] if w is not None]
        out.append(None if v is None or len(win) < n else v == (max(win) if high else min(win)))
    return out


def flag(x: Series, test: Callable[[float], bool]) -> Flags:
    return [None if v is None else test(v) for v in x]


def ratio(a: Series, b: Series) -> Series:
    return [None if p is None or not q else p / q for p, q in zip(a, b)]


# ---------------- cases and outcomes ----------------
def cases(active: Flags, gap: int, *, episodes: bool = True) -> list[int]:
    """Weeks to count, at least `gap` weeks apart so that outcomes never overlap.

    An event (`episodes`) counts only when it begins after at least `gap` quiet weeks, so one long spell is one case.
    A state that is nearly always on is sampled once every `gap` weeks instead.
    """
    out: list[int] = []
    last: int | None = None
    for i, on in enumerate(active):
        if not on:
            continue
        if last is None or i - last >= gap:
            out.append(i)
            last = i
        if episodes:
            last = i
    return out


def outcomes(y: Series, starts: list[int], horizon: int, *, pct: bool) -> list[tuple[int, float]]:
    """(week index, move over the horizon). Cases that are not complete yet are left out."""
    fwd = change(y, horizon, pct=pct)
    return [(i, v) for i in starts if i + horizon < len(y) and (v := fwd[i + horizon]) is not None]


def binomial_p(k: int, n: int, p: float) -> float:
    """Two-sided exact test: how unusual k of n is if the true rate were p."""
    probs = [math.comb(n, i) * p**i * (1 - p) ** (n - i) for i in range(n + 1)]
    return min(1.0, sum(q for q in probs if q <= probs[k] * (1 + 1e-9)))


def summarise(y: Series, active: Flags, weeks: list[str], *, horizon: int = 13, pct: bool = True,
              episodes: bool = True) -> dict:
    """Result for one setup and one outcome series, next to the same figures for every week in the sample."""
    start = next((i for i, (v, on) in enumerate(zip(y, active)) if v is not None and on is not None), len(y))
    done = outcomes(y, [i for i in cases(active, horizon, episodes=episodes) if i >= start], horizon, pct=pct)
    base = [v for _, v in outcomes(y, list(range(start, len(y))), horizon, pct=pct)]
    vals = [v for _, v in done]
    out = {"n": len(vals), "since": weeks[start][:4] if start < len(weeks) else None, "horizon_weeks": horizon,
           "unit": "pct" if pct else "raw", "cases": [{"week": weeks[i], "move": round(v, 3)} for i, v in done]}
    if len(vals) < MIN_CASES or not base:
        return out | {"enough": False}
    up, rate = sum(v > 0 for v in vals), sum(v > 0 for v in base) / len(base)
    q1, _, q3 = quantiles(vals, n=4, method="inclusive")
    p = binomial_p(up, len(vals), rate)
    return out | {"enough": True, "up": up, "median": round(median(vals), 3), "q1": round(q1, 3), "q3": round(q3, 3),
                  "worst": round(min(vals), 3), "best": round(max(vals), 3), "base_up_pct": round(rate * 100),
                  "base_median": round(median(base), 3), "p_value": round(p, 3), "distinct": p <= P_LIMIT}


def sentence(outcome: str, r: dict, *, state: bool = False) -> str:
    """Written by code so that every edition says it the same careful way. The panel title names the setup."""
    if not r["n"]:
        return f"This has not happened before in data since {r['since']}."
    if not r["enough"]:
        return f"Since {r['since']} this has happened only {r['n']} times ({', '.join(c['week'] for c in r['cases'])}). That is too few to summarise."
    fmt = (lambda v: f"{v:+.1f}%") if r["unit"] == "pct" else (lambda v: f"{v * 100:+.0f} bp")
    lead = (f"Since {r['since']}, {r['n']} earlier points {r['horizon_weeks']} weeks apart looked like this." if state
            else f"Since {r['since']} this has happened {r['n']} times.")
    text = (f"{lead} {outcome} was higher {r['horizon_weeks']} weeks later in {r['up']} "
            f"of them (median {fmt(r['median'])}). Across all weeks it was higher {r['base_up_pct']}% of the time "
            f"(median {fmt(r['base_median'])}).")
    return text if r["distinct"] else text + " That is not clearly different from any other week."


def align(series: dict[str, list[tuple[str, float]]]) -> tuple[list[str], dict[str, Series]]:
    """Carry each series onto one weekly grid, using the latest value at most 10 days old."""
    from datetime import date
    grid = sorted({d for rows in series.values() for d, _ in rows})
    out: dict[str, Series] = {}
    for key, rows in series.items():
        rows = sorted(rows)
        days, vals, col = [d for d, _ in rows], [v for _, v in rows], []
        for g in grid:
            i = bisect_left(days, g)
            i = i if i < len(days) and days[i] == g else i - 1
            fresh = i >= 0 and (date.fromisoformat(g) - date.fromisoformat(days[i])).days <= 10
            col.append(vals[i] if fresh else None)
        out[key] = col
    return grid, out
