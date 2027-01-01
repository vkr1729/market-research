"""Official events for the coming week. Parsers are pure functions; only `fetch_week_ahead` touches the network."""

from __future__ import annotations

import html
import json
import re
from collections.abc import Callable
from datetime import date, datetime, time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from .us_calendar import bond_holidays, month_turn_bdays, nyse_holidays, quarterly_expiry

NY, SGT = ZoneInfo("America/New_York"), ZoneInfo("Asia/Singapore")
TREASURY = "https://www.treasurydirect.gov/TA_WS/securities"
FED_CALENDAR = "https://www.federalreserve.gov/json/calendar.json"
FOMC_PAGE = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
BEA_ICS = "https://www.bea.gov/news/schedule/ics/online-calendar-subscription.ics"
FRED_DATES = "https://api.stlouisfed.org/fred/releases/dates"
MONTHS = {m: i for i, m in enumerate(("January February March April May June July August September October "
                                      "November December").split(), 1)}


def clock(text: str) -> time | None:
    """'1:00 PM', '9:25 a.m.' -> time; anything else -> None."""
    m = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*([ap])\.?m\.?\s*", text or "", re.I)
    if not m or not 1 <= int(m[1]) <= 12:
        return None
    return time(int(m[1]) % 12 + (12 if m[3].lower() == "p" else 0), int(m[2]))


def event(kind: str, title: str, day: date, at: time | None, *, desk: str, importance: int, source: str, url: str,
          usual: bool = False, **details: Any) -> dict:
    et = datetime.combine(day, at, tzinfo=NY) if at else None
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:60]
    return {"id": f"{kind}-{day}-{slug}", "kind": kind, "title": title, "date_et": day.isoformat(),
            "starts_et": et.isoformat() if et else None, "starts_sgt": et.astimezone(SGT).isoformat() if et else None,
            "time_is_usual": usual, "importance": importance, "desk": desk, "source_name": source, "source_url": url,
            "details": {k: v for k, v in details.items() if v not in (None, "")}}


def _num(raw: Any) -> float | None:
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def _standard_term(term: str) -> str:
    """Before a reopening Treasury lists only the time left: '9-Year 10-Month' is the 10-year note."""
    m = re.fullmatch(r"(\d+)-Year(?: (\d+)-Month)?", term.strip())
    if not m:
        return term
    years = int(m[1]) + int(m[2] or 0) / 12
    return f"{next((t for t in (2, 3, 5, 7, 10, 20, 30) if years <= t), int(m[1]))}-Year"


def _security(row: dict) -> tuple[str, str]:
    kind = ("TIPS" if row.get("inflationProtected") == "Yes" else "FRN" if row.get("floatingRate") == "Yes"
            else row.get("securityType") or "Security")
    reopened = row.get("reopening") == "Yes" and kind != "Bill"
    term = (row.get("originalSecurityTerm") or _standard_term(row.get("securityTerm") or "")) if reopened else (
        row.get("securityTerm") or "")
    return kind, f"{term} {kind}{' (reopening)' if reopened else ''}".strip()


def treasury_upcoming(rows: list[dict], start: date, end: date) -> list[dict]:
    out = []
    for r in rows:
        raw_d = str(r.get("competitiveAuctionCloseDate") or "")[:10]
        try:
            day = date.fromisoformat(raw_d)
        except ValueError:
            continue
        if not start <= day <= end:
            continue
        kind, name = _security(r)
        size = _num(r.get("offeringAmount"))
        imp = 1 if kind in ("Bill", "FRN") else 3 if any(t in name for t in ("10-Year", "20-Year", "30-Year")) else 2
        out.append(event("auction", f"{name} auction", day, clock(r.get("competitiveAuctionCloseTime", "")), desk="rates",
                         importance=imp,
                         source="TreasuryDirect", url="https://www.treasurydirect.gov/auctions/upcoming/",
                         size_bn=size / 1e9 if size else None, cusip=r.get("cusip")))
    return out


def treasury_results(rows: list[dict], start: date, end: date) -> list[dict]:
    """Shares use the competitive total inside the offering, as Treasury's own release does. No tail: no free source."""
    out = []
    for r in rows:
        raw_d = str(r.get("competitiveAuctionCloseDate") or "")[:10]
        try:
            day = date.fromisoformat(raw_d)
        except ValueError:
            continue
        kind, name = _security(r)
        total = _num(r.get("subtotalCompetitiveParAwardedInsideOfOfferingAmount"))
        if kind in ("Bill", "FRN") or not start <= day <= end or not total:
            continue
        share = {k: round(v / total * 100, 1) for k, f in (("indirect_pct", "indirectBiddersCompetitiveParAwarded"),
                 ("direct_pct", "directBiddersCompetitiveParAwarded"), ("dealer_pct", "primaryDealersCompetitiveParAwarded"))
                 if (v := _num(r.get(f))) is not None}
        hy = _num(r.get("highYield"))
        size = _num(r.get("offeringAmount"))
        out.append({"date": day.isoformat(), "security": name, "cusip": r.get("cusip"),
                    "high_yield_pct": hy,
                    "bid_to_cover": _num(r.get("bidToCoverRatio")), "size_bn": size / 1e9 if size else None,
                    **share})
    return sorted(out, key=lambda x: (x["date"], x["security"]))


def fed_calendar(raw: bytes, start: date, end: date) -> list[dict]:
    """Speeches, testimony, Beige Book, minutes and H.4.1. Meetings come from the FOMC page."""
    out = []
    for e in json.loads(raw.decode("utf-8-sig")).get("events", []):
        kind, title = e.get("type"), html.unescape(e.get("title") or "")
        if kind in ("Speeches", "Testimony"):
            tag, desk, rank = "fed_speaker", "rates", 2 if "Chair" in title and "Vice" not in title else 1
        elif kind == "Beige" or "Minutes" in title:
            tag, desk, rank = "fed_release", "rates", 2
        elif title.startswith("H.4.1"):
            tag, desk, rank = "fed_release", "liquidity", 2
        else:
            continue
        for d in re.findall(r"\d+", str(e.get("days") or "")):
            try:
                day = date.fromisoformat(f"{e['month']}-{int(d):02d}")
            except (KeyError, ValueError):
                continue
            if start <= day <= end:
                out.append(event(tag, title, day, clock(e.get("time") or ""), desk=desk, importance=rank,
                                 source="Federal Reserve", url="https://www.federalreserve.gov/newsevents/calendar.htm",
                                 about=html.unescape(e.get("description") or ""), where=html.unescape(e.get("location") or "")))
    return out


def fomc_meetings(page: str, year: int) -> list[dict]:
    """[{'start', 'end', 'projections'}]; the decision is on the last day at 14:00 New York time."""
    block = re.search(rf"{year} FOMC Meetings(.*?)(?:\d{{4}} FOMC Meetings|$)", page, re.S)
    out = []
    for month, days in re.findall(r"fomc-meeting__month[^>]*>\s*<strong>([^<]+)</strong>.*?fomc-meeting__date[^>]*>([^<]+)<",
                                  block[1] if block else "", re.S):
        m = re.fullmatch(r"\s*(\d+)-(\d+)(\*?)\s*", days)
        names = [MONTHS.get(x.strip()) or next((i for n, i in MONTHS.items() if n.startswith(x.strip()[:3])), None)
                 for x in month.split("/") if x.strip()]
        if m and names and all(names):  # "Apr/May 30-1" spans two months; cancelled and unscheduled rows do not match
            out.append({"start": date(year, names[0], int(m[1])).isoformat(),
                        "end": date(year, names[-1], int(m[2])).isoformat(), "projections": bool(m[3])})
    return out


def bea_events(ics: str, start: date, end: date) -> list[dict]:
    out = []
    for block in re.sub(r"\r?\n[ \t]", "", ics).split("BEGIN:VEVENT")[1:]:
        name, when = re.search(r"SUMMARY:(.*)", block), re.search(r"DTSTART:(\d{8}T\d{6})Z", block)
        if not name or not when:
            continue
        et = datetime.strptime(when[1], "%Y%m%dT%H%M%S").replace(tzinfo=timezone.utc).astimezone(NY)
        title = name[1].strip().replace("\\,", ",").replace("\\;", ";")
        if start <= et.date() <= end:
            regional = ("by county" in title.lower()) or ("by state" in title.lower())
            big = (not regional) and title.startswith(("GDP", "Personal Income"))
            desk = "rates" if (not regional and "Personal Income" in title) else "global-macro"
            imp = 3 if big else 2 if (not regional and "International Trade" in title) else 1
            out.append(event("data", title, et.date(), et.time(), desk=desk, importance=imp, source="BEA",
                             url="https://www.bea.gov/news/schedule"))
    return out


def fred_releases(payload: dict, wanted: list[dict], start: date, end: date) -> list[dict]:
    """`wanted` comes from config/calendar.toml: name, title, time, desk, importance. FRED gives dates, not times."""
    by_name = {w["name"]: w for w in wanted}
    out = []
    for r in payload.get("release_dates", []):
        w, day = by_name.get(r.get("release_name")), date.fromisoformat(r["date"])
        if w and start <= day <= end:
            out.append(event("data", w["title"], day, time.fromisoformat(w["time"]), desk=w["desk"], usual=True,
                             importance=w["importance"], source=w["source"], url=w["url"]))
    return out


def fixed_dates(start: date, end: date) -> list[dict]:
    """Dates that follow from the calendar itself: closures, funding turns and quarterly expiry."""
    out, d = [], start
    nyse = "https://www.nyse.com/markets/hours-calendars"
    while d <= end:
        if name := nyse_holidays(d.year).get(d):
            out.append(event("holiday", f"US markets closed: {name}", d, None, desk="equities", importance=2, source="NYSE", url=nyse))
        elif name := bond_holidays(d.year).get(d):
            out.append(event("holiday", f"US bond market closed: {name}", d, None, desk="rates", importance=2, source="SIFMA",
                             url="https://www.sifma.org/resources/general/holiday-schedule/"))
        if d == month_turn_bdays(d.year, d.month)[1]:
            turn = "Year-end" if d.month == 12 else "Quarter-end" if d.month % 3 == 0 else "Month-end"
            out.append(event("turn", f"{turn} funding date", d, None, desk="liquidity", importance=3 if d.month % 3 == 0 else 1,
                             source="Calendar rule", url=""))
        if d.month % 3 == 0 and d == quarterly_expiry(d.year, d.month):
            out.append(event("expiry", "Quarterly futures and options expiry", d, None, desk="equities", importance=2,
                             source="Calendar rule", url=""))
        d += timedelta(days=1)
    return out


def build(asof: date, parts: dict[str, Callable[[date, date], list[dict]]]) -> dict:
    """Run each source on its own, so one outage removes only that source's events."""
    start = asof + timedelta(days=7 - asof.weekday())  # Monday after the edition's Friday
    end = start + timedelta(days=4)
    events, problems = {}, []
    for name, part in parts.items():
        try:
            for e in part(start, end):
                events.setdefault(e["id"], e)
        except Exception as exc:  # noqa: BLE001 — the calendar is optional and must never stop the week
            problems.append(f"Week ahead: {name} unavailable ({type(exc).__name__})")
    ordered = sorted(events.values(), key=lambda e: (e["date_et"], e["starts_et"] or "", -e["importance"], e["title"]))
    return {"start": start.isoformat(), "end": end.isoformat(), "events": ordered, "problems": problems}
