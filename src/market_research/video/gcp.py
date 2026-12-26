"""Ordered multi-account Vertex AI client pool with credential isolation and monthly spend breaker.

Strictly routes through `aiplatform.googleapis.com` (`vertexai=True`). Never mutates
`GOOGLE_APPLICATION_CREDENTIALS`, never reads `.env`, and fails closed if standalone
`GEMINI_API_KEY` or `GOOGLE_API_KEY` env vars are set in the process environment.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, TypeVar

from .config import GcpProfile, ROOT, VideoConfig

T = TypeVar("T")

_CLOUD_SCOPE = "https://www.googleapis.com/auth/cloud-platform"
_FAILOVER_MARKERS = (
    "spend cap",
    "budget",
    "billing",
    "quota exceeded",
    "resource_exhausted",
    "daily limit",
    "credit",
)
_TRANSIENT_MARKERS = ("rate limit", "requests per minute", "try again", "deadline_exceeded")
_SECRET_KEY_RE = re.compile(r"(token|secret|authorization|api[_-]?key|password|billing[_-]?id)", re.I)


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
    dt = datetime.now(timezone.utc) if ts is None else ts
    return dt.strftime("%Y-%m")


def monthly_spend(ledger_path: Path, profile_name: str, month: str | None = None) -> float:
    """Sum recorded estimated cost across calendar month `YYYY-MM` for `profile_name`."""
    target_month = _month_key() if month is None else month
    if not ledger_path.exists():
        return 0.0
    total = 0.0
    for line in ledger_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if row.get("profile") == profile_name and str(row.get("ts", "")).startswith(target_month):
            val = row.get("est_cost", 0.0)
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                total += float(val)
    return round(total, 6)


def _sanitize_meta(meta: dict[str, Any] | None) -> dict[str, Any]:
    """Strip any secret-like keys, project IDs, or home-dir paths before logging."""
    if not meta:
        return {}
    out: dict[str, Any] = {}
    for k, v in meta.items():
        if _SECRET_KEY_RE.search(k) or k.lower() in ("project_id", "quota_project_id"):
            continue
        if isinstance(v, str) and v.startswith("/home/"):
            out[k] = "<local-path>"
        else:
            out[k] = v
    return out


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
    """Append a redacted usage event to the cross-week JSONL ledger (alias-only)."""
    dt = datetime.now(timezone.utc) if ts is None else ts
    entry = {
        "ts": dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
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
    with ledger_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, separators=(",", ":")) + "\n")
    return entry


def is_failover_error(exc: BaseException) -> bool:
    """Return True for billing/spend-cap/quota exhaustion errors, False for 400/403/transient RPM."""
    msg = f"{type(exc).__name__}: {exc}".lower()
    if any(t in msg for t in ("400 ", "invalid_argument", "permission_denied", "403 ")):
        # Do not silently fail over on bad requests or auth/IAM misconfig.
        return "spend cap" in msg or "billing" in msg
    if any(t in msg for t in _TRANSIENT_MARKERS) and not any(m in msg for m in ("spend cap", "budget", "daily limit", "quota exceeded")):
        return False
    return any(m in msg for m in _FAILOVER_MARKERS)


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
    ) -> None:
        self.cfg = cfg
        self.ledger_path = ledger_path if ledger_path is not None else (ROOT / cfg.cache.ledger_path)
        self._factory = _default_client_factory if client_factory is None else client_factory
        self._env = env

    @property
    def active_profiles(self) -> list[GcpProfile]:
        return [p for p in self.cfg.gcp_profiles if p.enabled and p.project_id]

    def run(
        self,
        *,
        kind: str,
        model: str,
        location: str,
        est_cost: float,
        fn: Callable[[Any, GcpProfile], T],
        week: str | None = None,
        month: str | None = None,
        meta: dict[str, Any] | None = None,
    ) -> tuple[T, GcpProfile]:
        """Execute `fn(client, profile)` on the first enabled profile within its monthly breaker."""
        assert_vertex_only_env(self._env)
        profiles = self.active_profiles
        if not profiles:
            raise RuntimeError("No enabled GCP profiles with project_id configured in config/video.toml.")

        errors: list[str] = []
        for profile in profiles:
            spent = monthly_spend(self.ledger_path, profile.name, month=month)
            if spent + est_cost > profile.breaker_limit:
                errors.append(
                    f"{profile.name}: monthly spend breaker reached ({spent:.2f} + {est_cost:.2f} > {profile.breaker_limit:.2f} {profile.currency})"
                )
                continue
            try:
                client = self._factory(profile, location)
                result = fn(client, profile)
            except Exception as exc:  # noqa: BLE001 — inspect typed/message billing errors for failover
                if is_failover_error(exc):
                    errors.append(f"{profile.name}: {type(exc).__name__}: {exc}")
                    continue
                raise
            record_usage(
                self.ledger_path,
                profile=profile,
                kind=kind,
                model=model,
                location=location,
                est_cost=est_cost,
                week=week,
                meta=meta,
            )
            return result, profile

        raise SpendBreakerError("All enabled GCP profiles exhausted or blocked: " + " | ".join(errors))
