"""Plain warnings about this week's data, shown at the top of `mr facts` and in every context pack."""

from __future__ import annotations

from datetime import date, timedelta

from .us_calendar import is_us_market_holiday, month_turn_bdays, nyse_holidays, quarterly_expiry


def data_traps(s: dict) -> list[str]:
    asof = date.fromisoformat(s["asof"])
    week = [asof - timedelta(days=i) for i in range(6, -1, -1)]
    out = []
    for d in {(x.year, x.month) for x in (*week, asof - timedelta(days=14))}:
        exp = quarterly_expiry(*d) if d[1] % 3 == 0 else None
        if exp and 0 <= (asof - exp).days <= 13:
            out.append(f"Index futures expired on {exp}. CFTC equity positions changed because contracts closed or rolled. "
                       "Do not describe that change as buying or selling.")
    closed = [f"{d} ({nyse_holidays(d.year).get(d, 'special closure')})" for d in week if d.weekday() < 5 and is_us_market_holiday(d)]
    if closed:
        out.append(f"Short trading week: US markets were closed on {', '.join(closed)}. Weekly moves cover fewer sessions.")
    for d in week:
        if d == month_turn_bdays(d.year, d.month)[1]:
            name = "Year-end" if d.month == 12 else "Quarter-end" if d.month % 3 == 0 else "Month-end"
            out.append(f"{name} fell on {d}. Funding rates and reserve balances around it are distorted by reporting dates.")
    rows = s.get("instruments") or []
    if prelim := [r["label"] for r in rows if r.get("prelim")]:
        extra = f" (+{len(prelim) - 8} more)" if len(prelim) > 8 else ""
        out.append(f"Preliminary values, marked P, may be revised: {', '.join(prelim[:8])}{extra}.")
    for r in rows:
        last = r.get("last_date")
        if not last:
            continue
        try:
            if (asof - date.fromisoformat(str(last))).days > 7:
                out.append(f"{r['label']} was last updated on {last}. Do not describe it as this week's value.")
        except ValueError:
            out.append(f"{r.get('label', 'unknown')} has an unreadable last_date ({last!r}).")
    odd = []
    for r in s.get("positioning") or []:
        days = []
        for x in ((r.get("series") or {}).get("dates") or [])[-5:]:
            try:
                days.append(date.fromisoformat(str(x)))
            except ValueError:
                days = []
                break
        if any((b - a).days != 7 for a, b in zip(days, days[1:])):
            odd.append(r["label"])
    if odd:
        out.append(f"CFTC report dates are not 7 days apart for: {', '.join(odd[:6])}. Say which dates a change covers.")
    bench = (s.get("gold_fv") or {})
    bench = next((v for v in (bench, *bench.values()) if isinstance(v, dict) and "out_of_domain" in v), {})
    if bench.get("out_of_domain"):
        out.append("Real yields are outside the range the gold benchmark was fitted on. Its gap is not evidence of mispricing.")
    return out
