"""Voice spending: recorded and reported, never used to shorten or stop a video (owner's decision, 1 January 2027)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

PACIFIC = ZoneInfo("America/Los_Angeles")                 # Google Cloud bills by Pacific-time months
REJECTED = frozenset({400, 401, 403, 404, 429, 500, 503})   # answered with an error: no audio, so no charge
RETRY = frozenset({429, 500, 503})
MAX_TAKES = 3                                             # a guard against bugs: no line is ever bought more often


def billing_month(ts: datetime) -> str:
    return ts.astimezone(PACIFIC).strftime("%Y-%m")


def crossed(before: float, after: float, levels: list[float]) -> list[float]:
    """Alert levels passed by this spending. Each one is reported once a month because spending only goes up."""
    return [x for x in sorted(levels) if before < x <= after]


def http_code(exc: BaseException) -> int | None:
    for name in ("code", "status_code"):
        val = getattr(exc, name, None)
        if isinstance(val, int) and not isinstance(val, bool):
            return val
    return None


def surely_unbilled(exc: BaseException) -> bool:
    """True only when Google answered with an error. Timeouts and dropped connections may still be billed."""
    return http_code(exc) in REJECTED


def with_retry(call: Callable[[], Any], sleep: Callable[[float], None], waits: tuple[float, ...] = (5, 20, 60)) -> Any:
    """Retry rejected calls inside one ledger reservation. A timeout is not retried here: that could pay twice."""
    for wait in (*waits, None):
        try:
            return call()
        except Exception as exc:
            if wait is None or http_code(exc) not in RETRY:
                raise
            sleep(wait)
    raise AssertionError("unreachable")
