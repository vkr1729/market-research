"""Desk essay validation (`check_desk` / `mr desk-check`), accepting desks with or without a `video` block."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .check import readability_warnings
from .render import DESK_IDS
from .video.script_check import DESK_FILLER_BANS, check_desk_json_compliance

REQUIRED_FIELDS = ("desk_id", "week", "mode", "thesis_headline", "deck", "essay_paragraphs", "sources")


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
        # Hooked in Phase 4 when evidence.py is added; no-op until then.
        try:
            from . import evidence  # type: ignore[attr-defined]
        except ImportError:
            pass
        else:
            ev_errs, ev_warns = evidence.audit_desk_file(week_dir, desk_id)
            errors.extend(ev_errs)
            warnings.extend(ev_warns)
    return errors, warnings
