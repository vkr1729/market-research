"""Desk essay validation (`check_desk` / `mr desk-check`), accepting desks with or without a `video` block."""

from __future__ import annotations

import functools
import json
import time
from pathlib import Path
from typing import Any

from .check import readability_warnings
from .render import DESK_IDS
from .stages import atomic_json
from .video.script_check import DESK_FILLER_BANS, _lookup_ref, check_desk_json_compliance

REQUIRED_FIELDS = ("desk_id", "week", "mode", "thesis_headline", "deck", "essay_paragraphs", "sources")
LINK_CACHE_TTL_S = 86400


def audit_desk_file(week_dir: Path, desk_id: str) -> tuple[list[str], list[str]]:
    """Run `evidence.audit` on `desks/<desk_id>.json` + `evidence/<desk_id>.json` against `snapshot.json`."""
    from . import evidence

    desk_path = week_dir / "desks" / f"{desk_id}.json"
    ev_path = week_dir / "evidence" / f"{desk_id}.json"
    snap_path = week_dir / "snapshot.json"
    if not (desk_path.is_file() and ev_path.is_file() and snap_path.is_file()):
        return [], []
    try:
        desk = json.loads(desk_path.read_text(encoding="utf-8"))
        ev = json.loads(ev_path.read_text(encoding="utf-8"))
        snap = json.loads(snap_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return [f"{desk_id}: invalid evidence or snapshot JSON ({exc})"], []
    if not (isinstance(desk, dict) and isinstance(ev, dict) and isinstance(snap, dict)):
        return [f"{desk_id}: desk, evidence, and snapshot must be JSON objects"], []
    return evidence.audit(desk, ev, functools.partial(_lookup_ref, snap))


def check_desk_links(week_dir: Path, desk_id: str, *, get: Any = None, ttl_s: int = LINK_CACHE_TTL_S) -> tuple[list[str], list[str]]:
    """Check every news claim URL safely with a 1-day cache in `evidence/<desk>.links.json`."""
    import requests
    from . import links

    ev_path = week_dir / "evidence" / f"{desk_id}.json"
    cache_path = week_dir / "evidence" / f"{desk_id}.links.json"
    if not ev_path.is_file():
        return [], []
    try:
        ev = json.loads(ev_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return [f"{desk_id}: invalid evidence JSON ({exc})"], []
    if not isinstance(ev, dict):
        return [f"{desk_id}: evidence JSON must be an object"], []
    try:
        cache = json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        cache = {}
    if not isinstance(cache, dict):
        cache = {}
    getter = get or requests.get
    now_ts = time.time()
    errors: list[str] = []
    warnings: list[str] = []
    dirty = not cache_path.is_file()
    for c in ev.get("claims") or []:
        if not isinstance(c, dict) or c.get("kind") not in ("news", "news_figure"):
            continue
        cid, url, quote = str(c.get("id") or "?"), str(c.get("url") or ""), str(c.get("quote") or "")
        key = f"{url}|{quote}"
        hit = cache.get(key)
        if isinstance(hit, dict) and now_ts - float(hit.get("checked_ts") or 0) < ttl_s:
            status, final_url = str(hit.get("status")), str(hit.get("final_url") or url)
        else:
            status, final_url = links.check_link(url, quote, getter)
            if status in ("verified", "dead", "quote_missing"):
                cache[key] = {"status": status, "final_url": final_url, "checked_ts": now_ts}
                dirty = True
        if status == "verified":
            continue
        if status == "blocked":
            warnings.append(f"{cid}: link blocked/paywalled ({final_url}); reviewer must confirm in another source")
        else:
            errors.append(f"{cid}: link check {status} ({final_url})")
    if dirty:
        atomic_json(cache_path, cache)
    return errors, warnings


def _essay_text(desk: dict[str, Any]) -> str:
    parts: list[str] = []
    for k in ("thesis_headline", "deck", "desk_implication", "whats_unchanged"):
        if isinstance(desk.get(k), str) and desk[k].strip():
            parts.append(desk[k])
    for p in desk.get("essay_paragraphs") or []:
        if isinstance(p, dict) and isinstance(p.get("text"), str) and p["text"].strip():
            parts.append(p["text"])
        elif isinstance(p, str) and p.strip():
            parts.append(p)
    return "\n\n".join(parts)


def check_desk(week_dir: Path, desk_id: str) -> tuple[list[str], list[str]]:
    """Validate `desks/<desk_id>.json` without requiring a `video` block. Returns (errors, warnings)."""
    if desk_id not in DESK_IDS:
        return [f"unknown desk id: {desk_id!r}"], []
    path = week_dir / "desks" / f"{desk_id}.json"
    if not path.is_file():
        return [f"{path.name} missing"], []
    try:
        desk = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return [f"{path.name} is not valid JSON: {exc}"], []
    if not isinstance(desk, dict):
        return [f"{path.name} must be a JSON object"], []

    errors: list[str] = []
    warnings: list[str] = []
    for key in REQUIRED_FIELDS:
        val = desk.get(key)
        if val is None or (isinstance(val, (str, list)) and not val):
            errors.append(f"{desk_id}: missing required field {key!r}")
    if desk.get("desk_id") and desk["desk_id"] != desk_id:
        errors.append(f"{desk_id}: desk_id mismatch ({desk['desk_id']!r})")
    if desk.get("week") and desk["week"] != week_dir.name:
        errors.append(f"{desk_id}: week mismatch ({desk['week']!r} vs {week_dir.name!r})")
    if desk.get("mode") not in (None, "active", "quiet"):
        errors.append(f"{desk_id}: mode must be 'active' or 'quiet', got {desk['mode']!r}")

    paras = desk.get("essay_paragraphs")
    if isinstance(paras, list):
        for idx, p in enumerate(paras):
            txt = p.get("text") if isinstance(p, dict) else p
            if not isinstance(txt, str) or not txt.strip():
                errors.append(f"{desk_id}: essay_paragraphs[{idx}] has empty text")
    elif paras is not None:
        errors.append(f"{desk_id}: essay_paragraphs must be a list")

    errors.extend(check_desk_json_compliance(desk))

    prose = _essay_text(desk)
    for label, pat in DESK_FILLER_BANS:
        if m := pat.search(prose):
            warnings.append(f"{desk_id}: filler phrase ({label}) matched {m.group(0)!r}")
    warnings.extend(f"{desk_id}: {w}" for w in readability_warnings(prose))

    snap_path = week_dir / "snapshot.json"
    ev_path = week_dir / "evidence" / f"{desk_id}.json"
    if ev_path.is_file() and snap_path.is_file():
        ev_errs, ev_warns = audit_desk_file(week_dir, desk_id)
        errors.extend(ev_errs)
        warnings.extend(ev_warns)
    return errors, warnings
