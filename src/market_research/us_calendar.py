"""US market calendars: the only copy. Used by pulse, liquidity, publish, metrics, render, week_ahead and traps."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from functools import lru_cache

EXTRA_CLOSURES: frozenset[date] = frozenset()  # one-off NYSE closures, for example a day of mourning


def _day(ts: date | datetime) -> date:
    return ts.date() if isinstance(ts, datetime) else ts  # pd.Timestamp is a datetime


def observed(d: date) -> date:
    return d - timedelta(days=1) if d.weekday() == 5 else d + timedelta(days=1) if d.weekday() == 6 else d


def nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))


def easter_sunday(year: int) -> date:
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    g = (b - (b + 8) // 25 + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    ell = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * ell) // 451
    month, day = divmod(h + ell - 7 * m + 114, 31)
    return date(year, month, day + 1)


@lru_cache(maxsize=64)
def nyse_holidays(year: int) -> dict[date, str]:
    """A Saturday 1 January is not observed: NYSE trades on Friday 31 December (next: 2027)."""
    out = {
        observed(date(year, 1, 1)): "New Year's Day",
        nth_weekday(year, 1, 0, 3): "Martin Luther King Jr. Day",
        nth_weekday(year, 2, 0, 3): "Presidents' Day",
        easter_sunday(year) - timedelta(days=2): "Good Friday",
        date(year, 5, 31) - timedelta(days=date(year, 5, 31).weekday()): "Memorial Day",
        observed(date(year, 7, 4)): "Independence Day",
        nth_weekday(year, 9, 0, 1): "Labor Day",
        nth_weekday(year, 11, 3, 4): "Thanksgiving",
        observed(date(year, 12, 25)): "Christmas",
    }
    if year >= 2022:
        out[observed(date(year, 6, 19))] = "Juneteenth"
    return {d: n for d, n in out.items() if d.year == year}


@lru_cache(maxsize=64)
def bond_holidays(year: int) -> dict[date, str]:
    veterans = date(year, 11, 11)  # the bond market stays open on the Friday when this falls on a Saturday
    return nyse_holidays(year) | {
        nth_weekday(year, 10, 0, 2): "Columbus Day",
        (veterans + timedelta(days=1) if veterans.weekday() == 6 else veterans): "Veterans Day",
    }


def is_us_market_holiday(ts: date | datetime) -> bool:
    d = _day(ts)
    return d in nyse_holidays(d.year) or d in EXTRA_CLOSURES


def is_bond_market_holiday(ts: date | datetime) -> bool:
    d = _day(ts)
    return d in bond_holidays(d.year)


def is_us_session(ts: date | datetime) -> bool:
    return _day(ts).weekday() < 5 and not is_us_market_holiday(ts)


def last_us_session(ts):
    """Latest NYSE session on or before `ts`, returned as the same type (date or pd.Timestamp, at midnight)."""
    d = _day(ts)
    while not is_us_session(d):
        d -= timedelta(days=1)
    if isinstance(ts, datetime):
        return ts.replace(year=d.year, month=d.month, day=d.day, hour=0, minute=0, second=0, microsecond=0)
    return d


def month_turn_bdays(year: int, month: int) -> tuple[date, date]:
    """First and last bond-market business day of the month."""
    first = date(year, month, 1)
    last = (date(year + month // 12, month % 12 + 1, 1)) - timedelta(days=1)
    while first.weekday() > 4 or is_bond_market_holiday(first):
        first += timedelta(days=1)
    while last.weekday() > 4 or is_bond_market_holiday(last):
        last -= timedelta(days=1)
    return first, last


def quarterly_expiry(year: int, month: int) -> date:
    """Index futures and options expiry: third Friday, or the session before it when that is a holiday."""
    return last_us_session(nth_weekday(year, month, 4, 3))
