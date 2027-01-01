"""The fixed list of setups. Chosen before looking at results and never tuned: a different rule gives a different answer."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from .history import Flags, Series, average_gap, change, flag, is_extreme, percentile, ratio, sentence, summarise

SYMBOLS = {"spx": "^GSPC", "vix": "^VIX", "vix3m": "^VIX3M", "tnx": "^TNX", "irx": "^IRX", "hyg": "HYG", "ief": "IEF", "gold": "GC=F",
           "gdx": "GDX", "gld": "GLD", "rsp": "RSP", "spy": "SPY", "dxy": "DX-Y.NYB", "copper": "HG=F", "move": "^MOVE"}
FRED = {"walcl": "WALCL", "tga": "WDTGAL", "rrp": "RRPONTSYD"}  # million, million and billion dollars
NAMES = {"spx": "The S&P 500", "tnx": "The 10-year yield", "gold": "Gold", "gdx": "The gold miners fund", "dxy": "The dollar index"}


@dataclass(frozen=True)
class Event:
    id: str
    desk: str
    title: str
    outcome: str                                # key of the series measured afterwards
    when: Callable[[dict[str, Series]], Flags]


def _at_least(x: float) -> Callable[[float], bool]:
    return lambda v: v >= x


def _at_most(x: float) -> Callable[[float], bool]:
    return lambda v: v <= x


EVENTS = (
    Event("vix-inverted", "credit-vol", "VIX moved above 3-month VIX", "spx", lambda s: flag(ratio(s["vix"], s["vix3m"]), lambda v: v > 1)),
    Event("vix-low", "credit-vol", "VIX is in the lowest tenth of its last 5 years", "spx", lambda s: flag(percentile(s["vix"], 260), _at_most(10))),
    Event("credit-slide", "credit-vol", "High-yield bonds trailed Treasuries by 4% in 13 weeks", "spx",
          lambda s: flag(change(ratio(s["hyg"], s["ief"]), 13, pct=True), _at_most(-4))),
    Event("yield-jump-stocks", "equities", "The 10-year yield rose 50 bp in 13 weeks", "spx",
          lambda s: flag(change(s["tnx"], 13, pct=False), _at_least(0.5))),
    Event("equal-weight-low", "equities", "Equal-weight stocks hit a 52-week low against the S&P 500", "spx",
          lambda s: is_extreme(ratio(s["rsp"], s["spy"]), 52, high=False)),
    Event("yield-jump", "rates", "The 10-year yield rose 50 bp in 13 weeks", "tnx", lambda s: flag(change(s["tnx"], 13, pct=False), _at_least(0.5))),
    Event("move-high", "rates", "Treasury volatility is in the top tenth of its last 5 years", "tnx",
          lambda s: flag(percentile(s["move"], 260), _at_least(90))),
    Event("gold-surge", "gold-metals", "Gold rose 20% in 26 weeks", "gold", lambda s: flag(change(s["gold"], 26, pct=True), _at_least(20))),
    Event("miners-high", "gold-metals", "Gold miners hit a 52-week high against gold", "gdx",
          lambda s: is_extreme(ratio(s["gdx"], s["gld"]), 52, high=True)),
    Event("dollar-slide", "global-macro", "The dollar index fell 5% in 13 weeks", "dxy", lambda s: flag(change(s["dxy"], 13, pct=True), _at_most(-5))),
    Event("copper-gold-low", "global-macro", "Copper hit a 52-week low against gold", "tnx",
          lambda s: is_extreme(ratio(s["copper"], s["gold"]), 52, high=False)),
)


def _minus(a: Series, *others: Series) -> Series:
    return [None if any(v is None for v in row) else row[0] - sum(row[1:]) for row in zip(a, *others)]


def _states(s: dict[str, Series]) -> dict[str, tuple[str, list[tuple[Series, float, str, str]]]]:
    """desk -> (outcome, [(series, split, text when above, text when at or below)]). One of the four mixes is always on."""
    calm = (percentile(s["vix"], 260), 50, "VIX is above its 5-year median", "VIX is below its 5-year median")
    usd = (change(s["dxy"], 13, pct=True), 0, "the dollar rose over 13 weeks", "the dollar fell over 13 weeks")
    out = {
        "equities": ("spx", [(average_gap(s["spx"], 40), 0, "The S&P 500 is above its 40-week average", "The S&P 500 is below its 40-week average"), calm]),
        "rates": ("tnx", [(change(s["tnx"], 13, pct=False), 0, "The 10-year yield rose over 13 weeks", "The 10-year yield fell over 13 weeks"),
                          (change(_minus(s["tnx"], s["irx"]), 13, pct=False), 0, "the curve steepened", "the curve flattened")]),
        "credit-vol": ("spx", [(change(ratio(s["hyg"], s["ief"]), 13, pct=True), 0, "High-yield bonds beat Treasuries over 13 weeks",
                                "High-yield bonds trailed Treasuries over 13 weeks"), calm]),
        "gold-metals": ("gold", [(average_gap(s["gold"], 40), 0, "Gold is above its 40-week average", "Gold is below its 40-week average"), usd]),
        "global-macro": ("dxy", [(change(s["dxy"], 13, pct=True), 0, "The dollar rose over 13 weeks", "The dollar fell over 13 weeks"),
                                 (change(ratio(s["copper"], s["gold"]), 13, pct=True), 0, "copper beat gold", "copper trailed gold")]),
    }
    if {"walcl", "tga", "rrp"} <= set(s):
        net = _minus(s["walcl"], s["tga"], [None if v is None else v * 1000 for v in s["rrp"]])
        out["liquidity"] = ("spx", [(change(net, 13, pct=False), 0, "Net liquidity rose over 13 weeks", "Net liquidity fell over 13 weeks"), calm])
    return out


def build(weeks: list[str], s: dict[str, Series], horizon: int = 13) -> dict[str, list[dict]]:
    """Per desk: the current state first, then at most two events that are active this week."""
    out: dict[str, list[dict]] = {}

    def add(desk: str, sid: str, title: str, outcome: str, on: Flags, *, state: bool) -> None:
        r = summarise(s[outcome], on, weeks, horizon=horizon, pct=outcome not in ("tnx", "irx"), episodes=not state)
        out.setdefault(desk, []).append({"id": sid, "title": title, "outcome": NAMES[outcome], "state": state, **r,
                                         "text": sentence(NAMES[outcome], r, state=state)})

    for desk, (outcome, parts) in _states(s).items():
        sides = [flag(x, lambda v, c=c: v > c) for x, c, _, _ in parts]
        if any(side[-1] is None for side in sides):
            continue  # a source is late: show nothing instead of something wrong
        on = [None if a is None or b is None else a == sides[0][-1] and b == sides[1][-1] for a, b in zip(*sides)]
        title = " and ".join(up if side[-1] else down for side, (_, _, up, down) in zip(sides, parts))
        add(desk, f"state-{desk}", title, outcome, on, state=True)
    for e in EVENTS:
        on = e.when(s)
        if on[-1] and sum(not x["state"] for x in out.get(e.desk, [])) < 2:
            add(e.desk, e.id, e.title, e.outcome, on, state=False)
    return out
