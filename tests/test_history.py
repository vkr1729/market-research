from datetime import date, timedelta

from market_research import history as h
from market_research import history_setups as hs

WEEKS = [(date(1999, 1, 1) + timedelta(weeks=i)).isoformat() for i in range(1450)]


def wave(n, size, drift, start=100.0):
    """A made-up series that rises and falls in a fixed rhythm."""
    return [start * (1 + drift) ** i * (1 + size * ((i * 7919 % 97) / 97 - 0.5)) for i in range(n)]


def test_one_long_spell_is_one_case():
    assert h.cases([True] * 10, 4) == [0]
    assert h.cases([True, False, False, False, True, True, False, False, False, True], 4) == [0, 4, 9]
    assert h.cases([True] * 10, 4, episodes=False) == [0, 4, 8]


def test_binomial():
    assert abs(h.binomial_p(5, 10, 0.5) - 1) < 1e-9 and abs(h.binomial_p(9, 10, 0.5) - 22 / 1024) < 1e-9


def test_future_data_never_changes_a_past_signal():
    x = wave(700, 0.2, 0.001)
    y = x[:600] + [v * 9 for v in x[600:]]
    for f in (lambda s: h.percentile(s, 260), lambda s: h.change(s, 26, pct=True), lambda s: h.is_extreme(s, 52, high=True), lambda s: h.average_gap(s, 40)):
        assert f(x)[:600] == f(y)[:600]


def test_few_cases_give_dates_and_no_statistics():
    rising = [float(i + 1) for i in range(300)]
    r = h.summarise(rising, [i % 50 == 0 for i in range(300)], WEEKS[:300])
    assert r["n"] == 6 and not r["enough"] and "too few to summarise" in h.sentence("Gold", r)
    assert h.outcomes(rising, [290], 13, pct=True) == []  # not finished yet


def test_normal_rate_is_always_shown():
    y = wave(900, 0.1, 0.002)
    r = h.summarise(y, [i % 30 == 0 for i in range(900)], WEEKS[:900])
    text = h.sentence("Gold", r)
    assert r["enough"] and "Across all weeks it was higher" in text and ("not clearly different" in text) != r["distinct"]


def made_up_market():
    return {k: wave(len(WEEKS), 0.15 + i / 100, 0.0005 * (i % 3), 20.0 + i) for i, k in enumerate((*hs.SYMBOLS, *hs.FRED))}


def test_every_desk_has_a_state_first_and_at_most_two_events():
    out = hs.build(WEEKS, made_up_market())
    assert set(out) == {"equities", "rates", "credit-vol", "gold-metals", "global-macro", "liquidity"}
    assert all(rows[0]["state"] and len(rows) <= 3 and not any(r["state"] for r in rows[1:]) for rows in out.values())


def test_late_source_shows_nothing_for_its_desks():
    s = made_up_market()
    s["vix"] = s["vix"][:-1] + [None]
    assert set(hs.build(WEEKS, s)) >= {"rates", "gold-metals", "global-macro"} and not {"equities", "credit-vol"} & {
        d for d, rows in hs.build(WEEKS, s).items() if rows[0]["state"]}


def test_align_uses_only_recent_values():
    weeks, s = h.align({"a": [("2027-01-01", 1.0), ("2027-01-08", 2.0), ("2027-01-29", 3.0)], "b": [("2027-01-01", 5.0)]})
    assert weeks == ["2027-01-01", "2027-01-08", "2027-01-29"] and s["b"] == [5.0, 5.0, None]
