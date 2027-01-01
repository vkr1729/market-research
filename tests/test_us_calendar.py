from datetime import date, datetime

from market_research import us_calendar as cal


def test_nyse_holidays_match_the_published_list():
    assert [f"{d:%m-%d}" for d in sorted(cal.nyse_holidays(2026))] == [
        "01-01", "01-19", "02-16", "04-03", "05-25", "06-19", "07-03", "09-07", "11-26", "12-25"]
    assert [f"{d:%m-%d}" for d in sorted(cal.nyse_holidays(2027))] == [
        "01-01", "01-18", "02-15", "03-26", "05-31", "06-18", "07-05", "09-06", "11-25", "12-24"]
    assert [f"{d:%m-%d}" for d in sorted(cal.nyse_holidays(2028))] == [
        "01-17", "02-21", "04-14", "05-29", "06-19", "07-04", "09-04", "11-23", "12-25"]


def test_31_december_is_open_when_new_year_falls_on_saturday():
    assert cal.is_us_session(date(2027, 12, 31))


def test_last_session_keeps_the_type():
    assert cal.last_us_session(date(2027, 1, 1)) == date(2026, 12, 31)
    assert cal.last_us_session(datetime(2026, 12, 25, 9)) == datetime(2026, 12, 24)


def test_bond_days_and_expiry():
    assert cal.month_turn_bdays(2027, 5) == (date(2027, 5, 3), date(2027, 5, 28))
    assert date(2028, 11, 10) not in cal.bond_holidays(2028) and date(2027, 11, 11) in cal.bond_holidays(2027)
    assert cal.quarterly_expiry(2026, 12) == date(2026, 12, 18)
    assert cal.quarterly_expiry(2027, 6) == date(2027, 6, 17)  # the Friday is a holiday
