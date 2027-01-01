"""Ordered multi-account Vertex AI client pool with credential isolation and monthly spend breaker.

Strictly routes through `aiplatform.googleapis.com` (`vertexai=True`). Never mutates
`GOOGLE_APPLICATION_CREDENTIALS`, never reads `.env`, and fails closed if standalone
`GEMINI_API_KEY` or `GOOGLE_API_KEY` env vars are set in the process environment.
"""

from __future__ import annotations

import fcntl
import json
import logging
import math
import os
import re
import time
import uuid
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, TypeVar

from ..spend import billing_month, crossed, surely_unbilled, with_retry
from .config import GcpProfile, ROOT, VideoConfig

T = TypeVar("T")

_log = logging.getLogger(__name__)
_CLOUD_SCOPE = "https://www.googleapis.com/auth/cloud-platform"
FX_RATES: dict[str, float] = {"USD": 1.0, "SGD": 1.32, "INR": 95.0}

_STRUCTURED_NON_FAILOVER_CODES = frozenset({400, 401, 403, 404})
_STRUCTURED_NON_FAILOVER_STATUSES = frozenset(
    {"INVALID_ARGUMENT", "UNAUTHENTICATED", "PERMISSION_DENIED", "NOT_FOUND"}
)
_STRUCTURED_FAILOVER_CODES = frozenset({402})
_STRUCTURED_FAILOVER_REASONS = frozenset(
    {"BILLING_DISABLED", "SPEND_CAP", "SPEND_CAP_EXCEEDED", "INSUFFICIENT_FUNDS"}
)
_HARD_EXHAUSTION_MARKERS = (
    "spend cap",
    "spend_cap",
    "billing_disabled",
    "billing account",
    "billing",
    "budget",
    "insufficient_funds",
    "insufficient funds",
    "quota exceeded",
    "quota_exceeded",
    "daily limit",
    "monthly limit",
)
_RESOURCE_EXHAUSTED_MARKERS = ("resource_exhausted", "resource exhausted")
_TRANSIENT_RATE_MARKERS = (
    "rate_limit_exceeded",
    "rate limit",
    "requests per minute",
    "tokens per minute",
    "per minute",
    "deadline_exceeded",
)
_SECRET_KEY_RE = re.compile(r"(token|secret|authorization|api[_-]?key|password|billing[_-]?id)", re.I)
_LOCAL_HOME_PATH_RE = re.compile(
    r"(?:(?:file://)?/(?:home|Users|root)/[^\s'\",;:)\]}]+|[A-Za-z]:\\Users\\[^\s'\",;:)\]}]+|~/(?:[^\s'\",;:)\]}]+))"
)


def convert_usd(usd: float, currency: str) -> float:
    """Convert an estimated USD cost into `currency` (`USD`, `SGD`, `INR`)."""
    cur = (currency or "").upper()
    if cur not in FX_RATES:
        raise ValueError(f"Unsupported billing currency {currency!r}; expected one of {sorted(FX_RATES)}")
    if not math.isfinite(usd) or usd < 0:
        raise ValueError(f"est_cost_usd must be finite and non-negative (got {usd!r})")
    return round(float(usd) * FX_RATES[cur], 6)


class SpendBreakerError(RuntimeError):
    """Raised when a profile's calendar-month local spend ledger reaches its breaker limit."""


class VertexEnvError(RuntimeError):
    """Raised when standalone Gemini Developer API env vars would bypass Vertex AI billing."""


def assert_vertex_only_env(env: dict[str, str] | None = None) -> None:
    """Fail closed if standalone AI Studio / Developer API keys are present in env."""
    target = os.environ if env is None else env
    leaked = [k for k in ("GEMINI_API_KEY", "GOOGLE_API_KEY") if target.get(k, "").strip()]
    if leaked:
        raise VertexEnvError(
            f"Refusing to run Vertex AI while standalone key env var(s) are set: {', '.join(leaked)}. "
            "Unset them so calls cannot route outside Google Cloud Vertex AI credits."
        )


def _month_key(ts: datetime | None = None) -> str:
    return billing_month(datetime.now(timezone.utc) if ts is None else ts)


def _row_billing_month(row: dict[str, Any]) -> str:
    explicit = row.get("billing_month")
    if isinstance(explicit, str) and len(explicit) == 7:
        return explicit
    raw_ts = str(row.get("ts", "")).strip()
    if raw_ts:
        try:
            dt = datetime.fromisoformat(raw_ts.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return billing_month(dt)
        except ValueError:
            pass
    return raw_ts[:7]


def _sum_month_rows(
    lines: list[str],
    profile_name: str,
    target_month: str,
    want_cur: str | None,
    ledger_path: Path,
) -> float:
    total = 0.0
    for lineno, line in enumerate(lines, start=1):
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            _log.warning("Skipping corrupt JSONL row %d in %s", lineno, ledger_path)
            continue
        if not isinstance(row, dict):
            _log.warning("Skipping non-object JSONL row %d in %s", lineno, ledger_path)
            continue
        if row.get("profile") != profile_name or _row_billing_month(row) != target_month:
            continue
        row_cur = str(row.get("currency", "")).upper()
        if want_cur is not None and row_cur != want_cur:
            _log.warning(
                "Skipping ledger row %d for %s: currency %r != expected %r",
                lineno, profile_name, row.get("currency"), want_cur,
            )
            continue
        val = row.get("est_cost", 0.0)
        if isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val):
            total += float(val)
        else:
            _log.warning("Skipping ledger row %d for %s: invalid est_cost %r", lineno, profile_name, val)
    return round(total, 6)


def resolve_ledger_path(raw: str | Path) -> Path:
    """Resolve `~` or absolute ledger paths directly; keep repo-relative paths under `ROOT`."""
    p = Path(raw).expanduser()
    return p if p.is_absolute() else (ROOT / p)


def check_ledger_health(ledger_path: Path) -> list[str]:
    """Inspect ledger under `LOCK_SH` without raising: report missing file or corrupt JSONL lines."""
    if not ledger_path.exists():
        return [f"usage ledger missing: {ledger_path}"]
    bad = 0
    try:
        with ledger_path.open("r", encoding="utf-8") as fh:
            fcntl.flock(fh.fileno(), fcntl.LOCK_SH)
            try:
                lines = fh.readlines()
            finally:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        for raw in lines:
            s = raw.strip()
            if not s:
                continue
            try:
                obj = json.loads(s)
            except json.JSONDecodeError:
                bad += 1
                continue
            if not isinstance(obj, dict):
                bad += 1
    except OSError as exc:
        return [f"usage ledger unreadable: {type(exc).__name__}"]
    return [f"usage ledger has {bad} corrupt row(s): {ledger_path}"] if bad else []


def monthly_spend(
    ledger_path: Path,
    profile_name: str,
    month: str | None = None,
    *,
    currency: str | None = None,
) -> float:
    """Sum recorded estimated cost across calendar month `YYYY-MM` for `profile_name`.

    When `currency` is supplied, only rows matching that currency are summed and any
    mismatched or corrupt ledger rows emit a warning instead of silently mixing units.
    """
    target_month = _month_key() if month is None else month
    want_cur = currency.upper() if currency else None
    try:
        fh = ledger_path.open("r", encoding="utf-8")
    except FileNotFoundError:
        return 0.0
    with fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_SH)
        try:
            return _sum_month_rows(fh.readlines(), profile_name, target_month, want_cur, ledger_path)
        finally:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def _redact_string(val: str) -> str:
    """Replace local home directory paths (including current user's `$HOME`) with `<local-path>`."""
    out = val
    try:
        home = str(Path.home())
    except RuntimeError:
        home = ""
    if home and home != "/" and home in out:
        home_re = re.compile(re.escape(home) + r"(?:/[^\s'\",;:)\]}]*)?")
        out = home_re.sub("<local-path>", out)
    return _LOCAL_HOME_PATH_RE.sub("<local-path>", out)


def _sanitize_value(val: Any) -> Any:
    if isinstance(val, str):
        return _redact_string(val)
    if isinstance(val, dict):
        return _sanitize_meta(val)
    if isinstance(val, list):
        return [_sanitize_value(item) for item in val]
    return val


def _sanitize_meta(meta: dict[str, Any] | None) -> dict[str, Any]:
    """Strip any secret-like keys, project IDs, or local home-dir paths before logging."""
    if not meta:
        return {}
    out: dict[str, Any] = {}
    for k, v in meta.items():
        ks = str(k)
        if _SECRET_KEY_RE.search(ks) or ks.lower() in ("project_id", "quota_project_id"):
            continue
        out[ks] = _sanitize_value(v)
    return out


def reserve_usage(
    ledger_path: Path,
    *,
    profile: GcpProfile,
    kind: str,
    model: str,
    location: str,
    est_cost: float,
    month: str | None = None,
    week: str | None = None,
    meta: dict[str, Any] | None = None,
    ts: datetime | None = None,
) -> tuple[str | None, float]:
    """Atomically check monthly spend and write a `reserved` row under `LOCK_EX` (never held over HTTP)."""
    dt = datetime.now(timezone.utc) if ts is None else ts
    target_month = _month_key(dt) if month is None else month
    ts_str = dt.strftime("%Y-%m-%dT%H:%M:%SZ") if ts is not None else (
        f"{target_month}-01T00:00:00Z" if month and month != _month_key(dt) else dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    )
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(ledger_path, os.O_RDWR | os.O_CREAT, 0o600)
    with os.fdopen(fd, "r+", encoding="utf-8") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        try:
            os.fchmod(fh.fileno(), 0o600)
            fh.seek(0)
            spent = _sum_month_rows(fh.readlines(), profile.name, target_month, profile.currency.upper(), ledger_path)
            if profile.stop_at_limit and spent + est_cost > profile.breaker_limit:
                return None, spent
            rid = uuid.uuid4().hex[:16]
            entry = {
                "ts": ts_str,
                "billing_month": target_month,
                "profile": profile.name,
                "currency": profile.currency,
                "week": week or "",
                "kind": kind,
                "model": model,
                "location": location,
                "est_cost": round(float(est_cost), 6),
                "status": "reserved",
                "reservation_id": rid,
                "meta": _sanitize_meta(meta),
            }
            fh.seek(0, os.SEEK_END)
            fh.write(json.dumps(entry, separators=(",", ":")) + "\n")
            fh.flush()
            return rid, spent
        finally:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def finalize_reservation(ledger_path: Path, reservation_id: str, *, commit: bool) -> None:
    """Commit (`status=committed`) or release (remove) a ledger reservation under `LOCK_EX`."""
    if not reservation_id or not ledger_path.exists():
        return
    fd = os.open(ledger_path, os.O_RDWR, 0o600)
    with os.fdopen(fd, "r+", encoding="utf-8") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        try:
            os.fchmod(fh.fileno(), 0o600)
            fh.seek(0)
            lines = fh.readlines()
            updated: list[str] = []
            changed = False
            for line in lines:
                stripped = line.strip()
                if not stripped:
                    continue
                try:
                    row = json.loads(stripped)
                except json.JSONDecodeError:
                    updated.append(line if line.endswith("\n") else line + "\n")
                    continue
                if isinstance(row, dict) and row.get("reservation_id") == reservation_id:
                    changed = True
                    if commit:
                        row["status"] = "committed"
                        updated.append(json.dumps(row, separators=(",", ":")) + "\n")
                    # On release (commit=False), drop the tentative row so failover doesn't consume quota.
                    continue
                updated.append(line if line.endswith("\n") else line + "\n")
            if changed:
                fh.seek(0)
                fh.truncate()
                fh.writelines(updated)
                fh.flush()
        finally:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def record_usage(
    ledger_path: Path,
    *,
    profile: GcpProfile,
    kind: str,
    model: str,
    location: str,
    est_cost: float,
    week: str | None = None,
    meta: dict[str, Any] | None = None,
    ts: datetime | None = None,
) -> dict[str, Any]:
    """Append a redacted usage event to the cross-week JSONL ledger (locked, mode 0o600)."""
    dt = datetime.now(timezone.utc) if ts is None else ts
    entry = {
        "ts": dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "billing_month": _month_key(dt),
        "profile": profile.name,
        "currency": profile.currency,
        "week": week or "",
        "kind": kind,
        "model": model,
        "location": location,
        "est_cost": round(float(est_cost), 6),
        "meta": _sanitize_meta(meta),
    }
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(entry, separators=(",", ":")) + "\n"
    fd = os.open(ledger_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        try:
            os.fchmod(fh.fileno(), 0o600)
            fh.write(line)
            fh.flush()
        finally:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    return entry


def _extract_error_meta(exc: BaseException) -> tuple[int | None, set[str], set[str]]:
    """Extract structured HTTP/gRPC code, status strings, and detail `reason` values."""
    code: int | None = None
    statuses: set[str] = set()
    reasons: set[str] = set()

    raw_code = getattr(exc, "code", None)
    if callable(raw_code):
        try:
            raw_code = raw_code()
        except Exception:  # noqa: BLE001 — ignore exotic code() callables
            raw_code = None
    if isinstance(raw_code, int) and not isinstance(raw_code, bool):
        code = raw_code
    elif isinstance(raw_code, str):
        statuses.add(raw_code.upper())
        if raw_code.isdigit():
            code = int(raw_code)
    else:
        name = getattr(raw_code, "name", None)
        if isinstance(name, str):
            statuses.add(name.upper())

    status_code = getattr(exc, "status_code", None)
    if code is None and isinstance(status_code, int) and not isinstance(status_code, bool):
        code = status_code

    raw_status = getattr(exc, "status", None)
    if isinstance(raw_status, str):
        statuses.add(raw_status.upper())

    raw_reason = getattr(exc, "reason", None)
    if isinstance(raw_reason, str):
        reasons.add(raw_reason.upper())

    def _walk_details(obj: Any) -> None:
        if isinstance(obj, dict):
            r = obj.get("reason")
            if isinstance(r, str):
                reasons.add(r.upper())
            s = obj.get("status")
            if isinstance(s, str):
                statuses.add(s.upper())
            for v in obj.values():
                if isinstance(v, (dict, list)):
                    _walk_details(v)
        elif isinstance(obj, list):
            for item in obj:
                _walk_details(item)

    _walk_details(getattr(exc, "details", None))
    return code, statuses, reasons


_HTTP_NON_FAILOVER_RE = re.compile(
    r"(?:^(?:[a-z_]+:\s*)?(?:400|401|403|404)\b|\b(?:http|status|code|error)\s*[:=]?\s*(?:400|401|403|404)\b)"
)
_HTTP_402_RE = re.compile(
    r"(?:^(?:[a-z_]+:\s*)?402\b|\b(?:http|status|code|error)\s*[:=]?\s*402\b)"
)


def is_failover_error(exc: BaseException) -> bool:
    """Return True for billing/spend-cap/quota exhaustion errors, False for 400/403/transient RPM."""
    code, statuses, reasons = _extract_error_meta(exc)
    msg = f"{type(exc).__name__}: {exc}".lower()
    has_explicit_billing = (
        bool(reasons & _STRUCTURED_FAILOVER_REASONS)
        or any(
            m in msg
            for m in (
                "spend cap",
                "spend_cap",
                "billing_disabled",
                "billing disabled",
                "billing not enabled",
                "billing account",
                "insufficient_funds",
                "insufficient funds",
            )
        )
    )

    if code in _STRUCTURED_FAILOVER_CODES or bool(reasons & _STRUCTURED_FAILOVER_REASONS):
        return True
    if code in _STRUCTURED_NON_FAILOVER_CODES or bool(statuses & _STRUCTURED_NON_FAILOVER_STATUSES):
        return has_explicit_billing

    # Message-level fallback for non-structured exceptions (e.g. RuntimeError / ValueError).
    if _HTTP_NON_FAILOVER_RE.search(msg) or any(t in msg for t in ("invalid_argument", "permission_denied", "unauthenticated")):
        return has_explicit_billing
    if _HTTP_402_RE.search(msg):
        return True

    has_hard_exhaustion = any(m in msg for m in _HARD_EXHAUSTION_MARKERS) or "QUOTA_EXCEEDED" in reasons
    if has_hard_exhaustion:
        return True

    has_resource_exhausted = (
        "RESOURCE_EXHAUSTED" in statuses
        or "RESOURCE_EXHAUSTED" in reasons
        or any(m in msg for m in _RESOURCE_EXHAUSTED_MARKERS)
    )
    has_rpm_transient = (
        "RATE_LIMIT_EXCEEDED" in reasons
        or any(m in msg for m in ("rate limit", "requests per minute", "tokens per minute", "per minute"))
    )
    if has_resource_exhausted:
        # "try again" inside a generic RESOURCE_EXHAUSTED message must NOT suppress failover;
        # only explicit per-minute rate-limit markers defer failover.
        return not has_rpm_transient

    if any(m in msg for m in _TRANSIENT_RATE_MARKERS):
        return False
    return False


def _default_client_factory(profile: GcpProfile, location: str) -> Any:
    """Build an isolated `google.genai.Client(vertexai=True, ...)` without mutating os.environ."""
    from google import genai
    from google.oauth2.credentials import Credentials

    adc = profile.resolved_adc_path
    if not adc.exists():
        raise FileNotFoundError(f"ADC file missing for profile {profile.name!r}: {adc}")
    creds = Credentials.from_authorized_user_file(str(adc), scopes=[_CLOUD_SCOPE])
    if profile.quota_project_id:
        creds = creds.with_quota_project(profile.quota_project_id)
    return genai.Client(
        vertexai=True,
        project=profile.project_id,
        location=location,
        credentials=creds,
    )


class VertexClientPool:
    """Runs Vertex AI operations across ordered `gcp_profiles` with monthly spend guards."""

    def __init__(
        self,
        cfg: VideoConfig,
        *,
        ledger_path: Path | None = None,
        client_factory: Callable[[GcpProfile, str], Any] | None = None,
        env: dict[str, str] | None = None,
        alert_levels: dict[str, list[float]] | None = None,
        on_alert: Callable[[str, str], None] | None = None,
    ) -> None:
        self.cfg = cfg
        self.ledger_path = ledger_path if ledger_path is not None else resolve_ledger_path(cfg.cache.ledger_path)
        self._factory = _default_client_factory if client_factory is None else client_factory
        self._env = env
        self._alert_levels = alert_levels or {}
        self._on_alert = on_alert
        if self._on_alert is not None:
            for issue in check_ledger_health(self.ledger_path):
                self._on_alert(f"ledger:{self.ledger_path.name}:{issue.split(':', 1)[0]}", issue)

    @property
    def active_profiles(self) -> list[GcpProfile]:
        return [p for p in self.cfg.gcp_profiles if p.enabled and p.project_id]

    def run(
        self,
        *,
        kind: str,
        model: str,
        location: str,
        fn: Callable[[Any, GcpProfile], T],
        est_cost_usd: float | None = None,
        cost_fn: Callable[[str], float] | None = None,
        est_cost: float | None = None,
        week: str | None = None,
        month: str | None = None,
        meta: dict[str, Any] | None = None,
    ) -> tuple[T, GcpProfile]:
        """Execute `fn(client, profile)` on the first enabled profile within its monthly breaker.

        Prefer `est_cost_usd` (converted per profile currency inside the loop) or `cost_fn(currency)`.
        Legacy `est_cost` is retained only for callers already supplying profile-local currency.
        """
        assert_vertex_only_env(self._env)
        if est_cost_usd is None and cost_fn is None and est_cost is None:
            raise ValueError("Must supply est_cost_usd, cost_fn, or est_cost to VertexClientPool.run().")
        profiles = self.active_profiles
        if not profiles:
            raise RuntimeError("No enabled GCP profiles with project_id configured in config/video.toml.")

        errors: list[str] = []
        for profile in profiles:
            if cost_fn is not None:
                profile_cost = float(cost_fn(profile.currency))
            elif est_cost_usd is not None:
                profile_cost = convert_usd(est_cost_usd, profile.currency)
            else:
                profile_cost = float(est_cost)  # type: ignore[arg-type]
            if not math.isfinite(profile_cost) or profile_cost < 0:
                raise ValueError(f"Invalid estimated cost {profile_cost!r} for profile {profile.name!r}")

            try:
                client = self._factory(profile, location)
            except Exception as exc:  # noqa: BLE001 — fail over without charging ledger before HTTP call
                if is_failover_error(exc):
                    errors.append(f"{profile.name}: {type(exc).__name__}: {exc}")
                    continue
                raise
            rid, spent = reserve_usage(
                self.ledger_path,
                profile=profile,
                kind=kind,
                model=model,
                location=location,
                est_cost=profile_cost,
                month=month,
                week=week,
                meta=meta,
            )
            if rid is None:
                errors.append(
                    f"{profile.name}: monthly spend breaker reached "
                    f"({spent:.2f} + {profile_cost:.2f} > {profile.breaker_limit:.2f} {profile.currency})"
                )
                continue
            try:
                result = with_retry(
                    lambda c=client, p=profile: fn(c, p),
                    time.sleep,
                    should_retry=lambda exc: not is_failover_error(exc),
                )
            except Exception as exc:  # noqa: BLE001 — inspect typed/message billing errors for failover
                # A timeout may still be billed, so its cost stays on the books. A rejected call costs nothing.
                finalize_reservation(self.ledger_path, rid, commit=not surely_unbilled(exc))
                if is_failover_error(exc):
                    errors.append(f"{profile.name}: {type(exc).__name__}: {exc}")
                    continue
                raise
            finalize_reservation(self.ledger_path, rid, commit=True)
            alert_month = month or _month_key()
            if self._on_alert is not None:
                levels = self._alert_levels.get(profile.currency.upper(), [])
                for lvl in crossed(spent, spent + profile_cost, levels):
                    self._on_alert(
                        f"spend:{alert_month}:{profile.name}:{lvl:.2f}",
                        f"Monthly voice spend on {profile.name} crossed {lvl:.2f} {profile.currency} "
                        f"(now ~{spent + profile_cost:.2f} {profile.currency}). Videos continue uninterrupted.",
                    )
            return result, profile

        raise SpendBreakerError("All enabled GCP profiles exhausted or blocked: " + " | ".join(errors))
