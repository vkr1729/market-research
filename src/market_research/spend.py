"""Voice spending: recorded and reported, never used to shorten or stop a video (owner's decision, 1 January 2027)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

PACIFIC = ZoneInfo("America/Los_Angeles")                 # Google Cloud bills by Pacific-time months
REJECTED = frozenset({400, 401, 402, 403, 404, 429, 500, 503})   # answered with an error: no audio, so no charge
RETRY = frozenset({429, 500, 503})
MAX_TAKES = 3                                             # a guard against bugs: no line is ever bought more often


def billing_month(ts: datetime) -> str:
    return ts.astimezone(PACIFIC).strftime("%Y-%m")


def crossed(before: float, after: float, levels: list[float]) -> list[float]:
    """Alert levels passed by this spending. Each one is reported once a month because spending only goes up."""
    return [x for x in sorted(levels) if before < x <= after]


def http_code(exc: BaseException) -> int | None:
    status_map = {
        "INVALID_ARGUMENT": 400, "UNAUTHENTICATED": 401, "PAYMENT_REQUIRED": 402, "PERMISSION_DENIED": 403,
        "NOT_FOUND": 404, "RESOURCE_EXHAUSTED": 429, "INTERNAL": 500, "UNAVAILABLE": 503,
    }
    for name in ("code", "status_code"):
        val = getattr(exc, name, None)
        if callable(val):
            try:
                val = val()
            except Exception:  # noqa: BLE001 — fall through to other attributes
                val = None
        if isinstance(val, int) and not isinstance(val, bool):
            return val
        if isinstance(val, str):
            if val.isdigit():
                return int(val)
            mapped = status_map.get(val.upper())
            if mapped is not None:
                return mapped
        vname = getattr(val, "name", None)
        if isinstance(vname, str):
            mapped = status_map.get(vname.upper())
            if mapped is not None:
                return mapped
    return None


def surely_unbilled(exc: BaseException) -> bool:
    """True only when Google answered with an error. Timeouts and dropped connections may still be billed."""
    return http_code(exc) in REJECTED


def with_retry(
    call: Callable[[], Any],
    sleep: Callable[[float], None],
    waits: tuple[float, ...] = (5, 20, 60),
    *,
    should_retry: Callable[[BaseException], bool] | None = None,
) -> Any:
    """Retry rejected calls inside one ledger reservation. A timeout is not retried here: that could pay twice."""
    for wait in (*waits, None):
        try:
            return call()
        except Exception as exc:
            if wait is None or http_code(exc) not in RETRY or (should_retry is not None and not should_retry(exc)):
                raise
            sleep(wait)
    raise AssertionError("unreachable")
