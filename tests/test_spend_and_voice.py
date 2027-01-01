from datetime import datetime, timezone

import pytest

from market_research import spend
from market_research import voice_check as vc


class Refused(Exception):
    def __init__(self, code):
        super().__init__(str(code))
        self.code = code


def test_google_months_follow_pacific_time():
    assert spend.billing_month(datetime(2027, 5, 1, 4, tzinfo=timezone.utc)) == "2027-04"
    assert spend.billing_month(datetime(2027, 5, 1, 12, tzinfo=timezone.utc)) == "2027-05"


def test_levels_are_reported_once():
    assert spend.crossed(7.5, 8.2, [12.5, 8]) == [8] and spend.crossed(8.2, 9, [8, 12.5]) == [] and spend.crossed(0, 13, [8, 12.5]) == [8, 12.5]


def test_rejected_calls_are_retried_and_timeouts_are_not():
    calls = []

    def flaky():
        calls.append(1)
        if len(calls) < 3:
            raise Refused(429)
        return "audio"

    assert spend.with_retry(flaky, lambda _s: None) == "audio" and len(calls) == 3

    def slow():
        calls.append(1)
        raise TimeoutError

    calls.clear()
    with pytest.raises(TimeoutError):
        spend.with_retry(slow, lambda _s: None)
    assert len(calls) == 1
    assert spend.surely_unbilled(Refused(500)) and not spend.surely_unbilled(Refused(504)) and not spend.surely_unbilled(TimeoutError())


def test_spoken_and_written_numbers_are_equal():
    for said, written in (("fifteen basis points", "15 bp"), ("four point one nine percent", "4.19%"), ("one hundred and four billion dollars", "$104 billion"),
                          ("the seventy-third percentile", "the 73rd percentile"), ("in twenty twenty-six", "in 2026"), ("zero dollars", "$0"),
                          ("six thousand eight hundred and forty-five", "6,845"), ("on December thirty-first", "on December 31st")):
        assert vc.tokens(said) == vc.tokens(written)
    assert not any(t.startswith("#") for t in vc.tokens("the first point is that a second look helps"))


def test_retakes():
    script = "Repo tails widened to fifteen basis points this week, while the facility took one billion dollars."

    def retake(heard):
        return vc.needs_retake(vc.score(script, heard))

    assert not retake("Repo tales widened to 15 basis points this week while the facility took $1 billion.")
    assert retake("Repo tails widened to 50 basis points this week while the facility took $1 billion.")
    assert retake("Repo tails widened to 15 basis points this week")
    assert retake("Repo tails widened to 15 basis points this week this week this week this week while the facility took 1 billion dollars")
