from datetime import date

from market_research import evidence as ev
from market_research import links
from market_research.traps import data_traps

DATA = {
    "instruments": {"spx": {"unit": "price", "last": 6845.5, "chg_1w": 1.234, "chg_4w": -2.06},
                    "ust10": {"unit": "yield", "last": 4.187, "chg_1w": -6.2}, "ust2": {"unit": "yield", "last": 4.02}},
    "positioning": {"es": {"chg_4w_pct_oi": -0.31}},
    "liq": {"reserves": 3.2386, "gdp": 35.75},
}


def lookup(ref):
    cur = DATA
    for part in ref.split("."):
        cur = cur.get(part) if isinstance(cur, dict) else None
    return cur


def figure(span, *args, op="value", scale=1):
    return {"kind": "figure", "span": span, "calc": {"op": op, "args": list(args), "scale": scale}}


NEWS = {"kind": "news", "span": "the House passed the bill", "url": "https://e.com/a", "source_name": "Reuters", "published": "2026-12-18",
        "quote": "The House of Representatives passed the bill"}


def audit(text, *claims):
    return ev.audit({"essay_paragraphs": [{"text": text}]}, {"claims": [{"id": f"c{i}", "where": "p1", **c} for i, c in enumerate(claims)]}, lookup)


def has(found, word):
    return any(word in x for x in found)


def test_numbers_are_found_with_units_and_names_are_ignored():
    def found(text):
        return [(f.value, f.unit) for f in ev.figures(text)]

    assert found("The S&P 500 rose 1.2% to 6,845.50 in the 10-year window") == [(1.2, "%"), (6845.5, "")]
    assert found("4500 and 12345.6") == [(4500, ""), (12345.6, "")]
    assert found("a 4.00–4.25% band, up 4 to 6 bp") == [(4.0, "%"), (4.25, "%"), (4, "bp"), (6, "bp")]
    assert found("fell −14.4 points, $3.24T, $74.6B") == [(-14.4, "pt"), (3.24, "T"), (74.6, "B")]
    assert found("On December 23 and 24, Dec 31 '25, 2026-12-25, W52, Q3 2026, 13 weeks, 200-day, 2s10s, H.4.1, p99, 2022") == []
    assert found("since December 18 and 4.2% of it, the 93rd percentile, 3.1x") == [(4.2, "%"), (93, "th"), (3.1, "x")]


def test_correct_figures_pass():
    assert audit("The S&P 500 rose 1.2%.", figure("1.2%", "instruments.spx.chg_1w")) == ([], [])
    assert audit("The 10-year yield fell 6 bp to 4.19%.", figure("6 bp", "instruments.ust10.chg_1w"), figure("4.19%", "instruments.ust10.last")) == ([], [])
    assert audit("The curve stands at 17 bp.", figure("17 bp", "instruments.ust10.last", "instruments.ust2.last", op="diff", scale=100)) == ([], [])
    assert audit("Reserves are 9.1% of GDP.", figure("9.1%", "liq.reserves", "liq.gdp", op="ratio", scale=100)) == ([], [])


def test_wrong_figures_are_errors():
    assert has(audit("The S&P 500 rose 1.3%.", figure("1.3%", "instruments.spx.chg_1w"))[0], "data gives")
    assert has(audit("It moved +2.1%.", figure("+2.1%", "instruments.spx.chg_4w"))[0], "wrong sign")
    assert has(audit("The yield fell 6%.", figure("6%", "instruments.ust10.chg_1w"))[0], "the data is in bp")
    assert has(audit("It rose 1.2%, and 44% of stocks gained.", figure("1.2%", "instruments.spx.chg_1w"))[0], "'44%' has no source")
    assert has(audit("Up 1.2%.", figure("1.2%", "instruments.spx.nothing"))[0], "not a number")
    assert has(audit("Up 1.2%.", figure("1.2%", "instruments.spx.chg_1w", scale=37))[0], "not allowed")
    assert has(audit("a 1% b 2% c 3% d 4%.")[0], "4 figures in one sentence")
    assert has(audit("a 1%. b 2%. c 3%. d 4%. e 5%. f 6%. g 7%.")[0], "7 figures, at most 6")


def test_direction_words_raise_doubts_for_the_reviewer():
    assert has(audit("The S&P 500 rose 2.1% in 4 weeks.", figure("2.1%", "instruments.spx.chg_4w"))[1], "wrong way")
    assert has(audit("The S&P 500 moved 2.1% in 4 weeks.", figure("2.1%", "instruments.spx.chg_4w"))[1], "does not say so")


def test_week_52_error_is_caught_twice():
    text = "Asset managers added 14.4 points of net length, an aggressive re-risking."
    assert has(audit(text, figure("14.4 points", "positioning.es.chg_4w_pct_oi"))[0], "data gives -0.310")
    assert has(data_traps({"asof": "2026-12-25"}), "expired on 2026-12-18")


def test_news_and_causes():
    text = "Stocks gained after the House passed the bill."
    cause = {"kind": "cause", "span": "after the House passed the bill", "strength": "reported"}
    assert audit(text, NEWS) == ([], [])
    assert has(audit(text, NEWS, cause)[0], "needs a supporting news claim")
    assert audit(text, NEWS, {**cause, "support": ["c0"]}) == ([], [])
    assert has(audit("Yields fell as dealers cut risk.", {"kind": "cause", "span": "as dealers cut risk", "strength": "inferred"})[0], "must read as one")
    vote = {**NEWS, "kind": "news_figure", "span": "218 votes"}
    assert has(audit("It passed by 218 votes.", vote)[0], "not in the quote")
    assert audit("It passed by 218 votes.", {**vote, "quote": "the vote was 218 to 210"}) == ([], [])


def test_page_text_is_always_escaped():
    claims = [{"id": 'c"1', "kind": "figure", "where": "p1", "span": "1.2%", "note": "<b>x</b>"},
              {"id": "n", "kind": "news", "where": "p1", "span": "the House", "url": 'https://e.com/?a="><script>', "source_name": '"R"', "published": "2026"}]
    html = ev.annotate("<script>x</script> rose 1.2% & the House", "p1", "rates", claims)
    assert "<script" not in html and "<b>" not in html and 'popovertarget="ev-rates-c-1"' in html
    bad = [{"id": "n", "kind": "news", "where": "p1", "span": "it", "url": "javascript:alert(1)"}]
    assert "href" not in ev.annotate("see it", "p1", "rates", bad)


class Answer:
    encoding = "utf-8"

    def __init__(self, status, body="", to=None):
        self.status_code, self.body, self.headers = status, body.encode(), {"Location": to} if to else {}

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return None

    def iter_content(self, _size):
        yield self.body


def test_links():
    addresses = {"ok.com": ["93.184.216.34"], "home.com": ["10.0.0.5"], "meta.com": ["169.254.169.254"], "mixed.com": ["93.184.216.34", "127.0.0.1"]}
    page = "<p>The House of <b>Representatives</b>, late Friday, passed the “stopgap” bill&nbsp;218–210.</p>"
    web = {"/a": Answer(200, page), "/moved": Answer(302, to="/a"), "/evil": Answer(302, to="https://meta.com/x"), "/plain": Answer(302, to="http://ok.com/a"),
           "/gone": Answer(404), "/paid": Answer(403), "/loop": Answer(302, to="/loop")}
    quote = 'the House of Representatives, late Friday, passed the "stopgap" bill 218-210'

    def check(url, q=quote):
        return links.check_link(url, q, lambda u, **_kw: web[u.removeprefix("https://ok.com")], lambda host: addresses.get(host, []))[0]

    assert {p: check("https://ok.com" + p) for p in web} == {
        "/a": "verified", "/moved": "verified", "/evil": "refused", "/plain": "refused", "/gone": "dead", "/paid": "blocked", "/loop": "blocked"}
    assert check("https://ok.com/a", "words that are not there") == "quote_missing"
    for url in ("https://home.com/", "https://mixed.com/", "https://unknown.com/", "http://ok.com/a", "https://u:p@ok.com/a", "https://ok.com:8080/a", "https://ok.com/a\nb"):
        assert check(url) == "refused"


def test_data_traps():
    found = data_traps({
        "asof": "2026-12-25",
        "instruments": [{"label": "Term premium", "last_date": "2026-12-11"}, {"label": "10-year", "last_date": "2026-12-24", "prelim": True}],
        "positioning": [{"label": "Nasdaq", "series": {"dates": ["2026-12-01", "2026-12-08", "2026-12-15", "2026-12-18"]}}],
        "gold_fv": {"model": {"out_of_domain": True}}})
    assert len(found) == 6 and has(found, "closed on 2026-12-25 (Christmas)") and has(found, "Term premium was last updated")
    assert data_traps({"asof": date(2027, 2, 12).isoformat()}) == []
