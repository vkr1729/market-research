"""Validator for v4.0 desk `storyboard.json` scenes, cues, spoilers, and SVG ID safety."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .script_check import COMPLIANCE_BANS, _words

SCHEMA_VERSION = "4.0"
VALID_ARCHETYPES = frozenset({
    "hook_title",
    "flow_waterfall",
    "corridor_whisker",
    "annotated_series",
    "release_timeline",
    "threshold_scorecard",
    "shift_bars",
})
ID_RE = re.compile(r"^[a-z0-9_]+$")

SPOILER_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("normal", re.compile(r"\bnormal\b", re.I)),
    ("zero", re.compile(r"\bzero\b", re.I)),
    ("no breach", re.compile(r"\bno\s+breach\b", re.I)),
    ("stays calm", re.compile(r"\bstays?\s+calm\b", re.I)),
)

FORBIDDEN_VISIBLE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("raw date stamp", re.compile(r"\b2026-07-01\s+stamp\b|\b\d{4}-\d{2}-\d{2}\s+stamp\b", re.I)),
    ("Cold Open label", re.compile(r"\bcold\s+open\b", re.I)),
    ("SECTION N label", re.compile(r"\bsection\s+\d+\b", re.I)),
    ("raw JSON path", re.compile(r"\b(?:liquidity|snapshot|sofr_rates)\.(?:series|meta|signals)\b|\.[A-Za-z_]+\[\d*\]")),
)

_NON_VISIBLE_KEYS = frozenset({
    "id",
    "idPrefix",
    "id_prefix",
    "archetype",
    "beat_id",
    "veo_theme",
    "start_cue",
    "cue_word",
    "snapshot_path",
    "ref",
    "source_ref",
    "data_key",
    "url",
    "href",
    "color",
    "accent",
    "state",
    "symbol",
})

_BP_INT_RE = re.compile(r"(?<![.\d])([+-]?\d+)\s*bp\b", re.I)
_BP_DEC_RE = re.compile(r"(?<![.\d])([+-]?\d+)\.0\s*bp\b", re.I)


def _norm_ws(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip()).lower()


def _collect_visible_strings(obj: Any, path: str, out: list[tuple[str, str]]) -> None:
    if isinstance(obj, str):
        if obj.strip():
            out.append((path, obj))
    elif isinstance(obj, list):
        for i, item in enumerate(obj):
            _collect_visible_strings(item, f"{path}[{i}]", out)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if str(k) in _NON_VISIBLE_KEYS:
                continue
            _collect_visible_strings(v, f"{path}.{k}" if path else str(k), out)


def _spoken_texts_by_beat(desk_json: dict[str, Any] | None) -> tuple[dict[str, tuple[str, int]], str]:
    if not isinstance(desk_json, dict):
        return {}, ""
    beats = ((desk_json.get("video") or {}).get("beats") or [])
    by_id: dict[str, tuple[str, int]] = {}
    all_parts: list[str] = []
    cursor = 0
    for beat in beats:
        if not isinstance(beat, dict):
            continue
        bid = str(beat.get("id") or beat.get("beat_id") or "").strip()
        spoken_norm = _norm_ws(str(beat.get("spoken_text") or ""))
        if not spoken_norm:
            continue
        if bid:
            by_id[bid] = (spoken_norm, cursor)
        all_parts.append(spoken_norm)
        cursor += len(spoken_norm) + 1
    return by_id, " ".join(all_parts)


def validate_storyboard(
    storyboard: dict[str, Any],
    *,
    desk_json: dict[str, Any] | None = None,
    snapshot: dict[str, Any] | None = None,  # noqa: ARG001 — reserved for future data cross-checks
) -> tuple[list[str], list[str]]:
    """Validate v4.0 `storyboard.json` structure, cues, spoilers, chrome bans, and precision consistency."""
    errors: list[str] = []
    warnings: list[str] = []

    if storyboard.get("schema_version") != SCHEMA_VERSION:
        errors.append(f"schema_version must be {SCHEMA_VERSION!r}, got {storyboard.get('schema_version')!r}.")

    scenes = storyboard.get("scenes")
    if not isinstance(scenes, list) or not scenes:
        errors.append("scenes must be a non-empty list.")
        return errors, warnings

    spoken_by_beat, spoken_all_norm = _spoken_texts_by_beat(desk_json)
    seen_ids: set[str] = set()
    seen_prefixes: dict[str, str] = {}
    visible_all: list[tuple[str, str]] = []
    bp_int_vals: set[str] = set()
    bp_dec_vals: set[str] = set()
    prev_scene_pos = 0

    has_scene_end_slate = False
    for idx, scene in enumerate(scenes):
        ctx = f"scenes[{idx}]"
        if not isinstance(scene, dict):
            errors.append(f"{ctx}: scene must be an object.")
            continue
        sid = str(scene.get("id") or "").strip()
        if not sid or not ID_RE.match(sid):
            errors.append(f"{ctx}: id must match ^[a-z0-9_]+$, got {sid!r}.")
        elif sid in seen_ids:
            errors.append(f"{ctx}: duplicate scene id {sid!r}.")
        else:
            seen_ids.add(sid)
            ctx = f"scene[{sid}]"

        id_prefix = scene.get("idPrefix", scene.get("id_prefix", sid))
        if not isinstance(id_prefix, str) or not ID_RE.match(id_prefix):
            errors.append(f"{ctx}: idPrefix must match ^[a-z0-9_]+$, got {id_prefix!r}.")
        elif id_prefix in seen_prefixes:
            errors.append(
                f"{ctx}: duplicate idPrefix {id_prefix!r} (already used by {seen_prefixes[id_prefix]!r})."
            )
        else:
            seen_prefixes[id_prefix] = sid or ctx

        arch = str(scene.get("archetype") or "").strip()
        if arch == "end_slate":
            has_scene_end_slate = True
        elif arch not in VALID_ARCHETYPES:
            errors.append(f"{ctx}: invalid archetype {arch!r}.")

        if "blog_embed" in scene and not isinstance(scene["blog_embed"], bool):
            errors.append(f"{ctx}: blog_embed must be a boolean.")

        headline = scene.get("headline")
        if headline is not None:
            if not isinstance(headline, str) or not headline.strip():
                errors.append(f"{ctx}: headline must be a non-empty string when provided.")
            elif _words(headline) > 7:
                errors.append(f"{ctx}: headline exceeds 7 words ({_words(headline)}): {headline!r}.")

        beat_id = str(scene.get("beat_id") or "").strip()
        if beat_id and beat_id in spoken_by_beat:
            target_spoken, base_offset = spoken_by_beat[beat_id]
        else:
            target_spoken, base_offset = spoken_all_norm, 0

        scene_start_global = prev_scene_pos
        start_cue = scene.get("start_cue")
        if isinstance(start_cue, str) and start_cue.strip() and target_spoken:
            norm_cue = _norm_ws(start_cue)
            local_min = max(0, prev_scene_pos - base_offset)
            hit_after = target_spoken.find(norm_cue, local_min)
            if hit_after >= 0:
                scene_start_global = base_offset + hit_after
                prev_scene_pos = scene_start_global
            else:
                hit_any = target_spoken.find(norm_cue)
                if hit_any >= 0:
                    errors.append(
                        f"{ctx}: start_cue {start_cue!r} is out of chronological order (before previous scene cue)."
                    )
                else:
                    errors.append(f"{ctx}: start_cue {start_cue!r} not found verbatim in spoken_text.")

        reveals = scene.get("reveals")
        if reveals is not None:
            if not isinstance(reveals, list):
                errors.append(f"{ctx}: reveals must be a list.")
            else:
                prev_rev_local = max(0, scene_start_global - base_offset)
                for ri, rev in enumerate(reveals):
                    if not isinstance(rev, dict):
                        continue
                    cue = rev.get("cue_word")
                    if isinstance(cue, str) and cue.strip() and target_spoken:
                        norm_rc = _norm_ws(cue)
                        rhit = target_spoken.find(norm_rc, prev_rev_local)
                        if rhit >= 0:
                            prev_rev_local = rhit
                        else:
                            r_any = target_spoken.find(norm_rc)
                            if r_any >= 0:
                                errors.append(
                                    f"{ctx}.reveals[{ri}]: cue_word {cue!r} is out of chronological order."
                                )
                            else:
                                errors.append(
                                    f"{ctx}.reveals[{ri}]: cue_word {cue!r} not found verbatim in spoken_text."
                                )

        scene_vis: list[tuple[str, str]] = []
        _collect_visible_strings(scene, ctx, scene_vis)
        visible_all.extend(scene_vis)

        if arch == "hook_title":
            for vpath, vtext in scene_vis:
                for label, pat in SPOILER_PATTERNS:
                    m = pat.search(vtext)
                    if m:
                        errors.append(f"{vpath}: hook_title spoiler ({label}) matched {m.group(0)!r}.")

    # Check end_slate sources (top-level end_slate or scene with archetype="end_slate").
    end_slate = storyboard.get("end_slate")
    if isinstance(end_slate, dict):
        sources = end_slate.get("sources")
        if not isinstance(sources, list) or not sources:
            errors.append("end_slate.sources must be a non-empty list.")
        _collect_visible_strings(end_slate, "end_slate", visible_all)
    elif not has_scene_end_slate:
        errors.append("end_slate with non-empty sources is required.")
    else:
        slate_scene = next(
            (s for s in scenes if isinstance(s, dict) and str(s.get("archetype") or "") == "end_slate"),
            {},
        )
        sources = slate_scene.get("sources")
        if not isinstance(sources, list) or not sources:
            errors.append("end_slate.sources must be a non-empty list.")

    for vpath, vtext in visible_all:
        for label, pat in FORBIDDEN_VISIBLE_PATTERNS:
            m = pat.search(vtext)
            if m:
                errors.append(f"{vpath}: forbidden visible text ({label}) matched {m.group(0)!r}.")
        for label, pat in COMPLIANCE_BANS:
            m = pat.search(vtext)
            if m:
                errors.append(f"{vpath}: compliance ban ({label}) matched {m.group(0)!r}.")
        for m in _BP_DEC_RE.finditer(vtext):
            bp_dec_vals.add(m.group(1).lstrip("+"))
        for m in _BP_INT_RE.finditer(vtext):
            bp_int_vals.add(m.group(1).lstrip("+"))

    mixed_bp = sorted(bp_int_vals & bp_dec_vals)
    if mixed_bp:
        warnings.append(
            f"Mixed bp precision ({', '.join(f'{v} bp / {v}.0 bp' for v in mixed_bp)}); standardize precision."
        )

    if isinstance(snapshot, dict) and isinstance(storyboard.get("cited_values"), list):
        from .script_check import _check_cited_value
        for cited in storyboard["cited_values"]:
            if isinstance(cited, dict) and "ref" in cited and isinstance(cited.get("value"), (int, float)):
                _check_cited_value(cited, snapshot, ctx="storyboard cited_values", errors=errors, warnings=warnings)

    return errors, warnings


def check_storyboard_file(
    storyboard_path: Path,
    *,
    desk_json_path: Path | None = None,
    snapshot_path: Path | None = None,
) -> tuple[list[str], list[str]]:
    storyboard = json.loads(storyboard_path.read_text(encoding="utf-8"))
    desk_json = json.loads(desk_json_path.read_text(encoding="utf-8")) if desk_json_path and desk_json_path.exists() else None
    snapshot = json.loads(snapshot_path.read_text(encoding="utf-8")) if snapshot_path and snapshot_path.exists() else None
    return validate_storyboard(storyboard, desk_json=desk_json, snapshot=snapshot)
