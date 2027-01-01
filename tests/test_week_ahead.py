import json
from datetime import date
from pathlib import Path

from market_research import week_ahead as wa

FIX = Path(__file__).parent / "fixtures"
MON, FRI = date(2027, 1, 4), date(2027, 1, 8)


def rows(name):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


def broken(_start, _end):
    raise ConnectionError


def test_one_dead_source_removes_only_its_own_events():
    out = wa.build(date(2027, 1, 1), {
        "auctions": lambda s, e: wa.treasury_upcoming(rows("treasury_upcoming.json"), s, e),
        "fed": lambda s, e: wa.fed_calendar((FIX / "fed_calendar.json").read_bytes(), s, e),
        "bea": lambda s, e: wa.bea_events((FIX / "bea.ics").read_text(encoding="utf-8"), s, e),
        "dead": broken})
    assert (out["start"], out["end"]) == ("2027-01-04", "2027-01-08")
    assert out["problems"] == ["Week ahead: dead unavailable (ConnectionError)"]
    assert {e["source_name"] for e in out["events"]} == {"TreasuryDirect", "Federal Reserve", "BEA"}
    assert len({e["id"] for e in out["events"]}) == len(out["events"])
    trade = next(e for e in out["events"] if e["source_name"] == "BEA")
    assert trade["starts_et"][11:16] == "08:30" and trade["starts_sgt"].startswith("2027-01-07T21:30")
    assert sum(e["title"].startswith("H.4.1") for e in out["events"]) == 1


def test_reopened_auctions_keep_their_name_and_blank_sizes_stay_out():
    found = wa.treasury_upcoming(rows("treasury_upcoming.json"), date(2027, 1, 11), date(2027, 1, 15))
    notes = [e for e in found if e["importance"] > 1]
    assert [e["title"] for e in notes] == ["3-Year Note auction", "10-Year Note (reopening) auction", "30-Year Bond (reopening) auction"]
    assert all("size_bn" not in e["details"] for e in notes)


def test_auction_results():
    two = wa.treasury_results(rows("treasury_results.json"), date(2026, 12, 28), date(2027, 1, 1))[0]
    assert (two["security"], two["high_yield_pct"], two["bid_to_cover"], two["indirect_pct"]) == ("2-Year Note", 4.864, 2.47, 56.0)
    assert abs(two["indirect_pct"] + two["direct_pct"] + two["dealer_pct"] - 100) < 0.2


def test_fomc_meetings():
    m = wa.fomc_meetings((FIX / "fomc_2027.html").read_text(encoding="utf-8"), 2027)
    assert len(m) == 8 and m[0] == {"start": "2027-01-26", "end": "2027-01-27", "projections": False}
    assert [x["projections"] for x in m] == [False, True] * 4


def test_fred_dates_get_the_usual_time():
    wanted = [{"name": "Employment Situation", "title": "Jobs report", "time": "08:30", "desk": "rates", "importance": 3, "source": "BLS", "url": "u"}]
    payload = {"release_dates": [{"release_name": "Employment Situation", "date": "2027-01-08"}, {"release_name": "Other", "date": "2027-01-08"}]}
    found = wa.fred_releases(payload, wanted, MON, FRI)
    assert len(found) == 1 and found[0]["time_is_usual"] and found[0]["starts_et"][11:16] == "08:30"


def test_new_york_clock_change_moves_singapore_time():
    def sgt(day):
        return wa.event("x", "t", day, wa.clock("2:00 p.m."), desk="rates", importance=1, source="", url="")["starts_sgt"][:16]

    assert sgt(date(2027, 3, 12)) == "2027-03-13T03:00" and sgt(date(2027, 3, 17)) == "2027-03-18T02:00"
    assert wa.clock("12:00 p.m.").hour == 12 and wa.clock("12:30 AM").hour == 0 and wa.clock("TBA") is None


def test_calendar_rules():
    titles = [e["title"] for e in wa.fixed_dates(date(2027, 3, 15), date(2027, 3, 31))]
    assert titles == ["Quarterly futures and options expiry", "US markets closed: Good Friday", "Quarter-end funding date"]
