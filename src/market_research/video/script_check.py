"""Strict pre-TTS validator for `reports/<WEEK>/video/video_script.json`.

Checks schema completeness, numeric/unit/sign parity against `snapshot.json`,
anti-cringe 2-host dialogue rules, MAS/SEBI/SEC public-safety banlist, visual
layout rotation, Veo budget, word caps, and required closing disclosures.
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

from .config import EpisodeConfig

VALID_SPEAKERS = frozenset({"strategist", "skeptic"})
VALID_LAYOUTS = frozenset({"A", "B", "C", "D"})
VALID_FLAGS = frozenset({"P", "S", "inv"})
REQUIRED_SIGN_OFF = "weekly-market-dashboard.vercel.app"

# Compliance banlist (MAS / SEBI / SEC public-safety; zero personal/portfolio framing).
COMPLIANCE_BANS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("personal watchlist/holdings", re.compile(r"\byour\s+(?:watchlist|holdings|core\s+trio|portfolio)\b", re.I)),
    ("personal position/book", re.compile(r"\bmy\s+(?:position|positions|book|portfolio|holdings)\b", re.I)),
    ("US/India holder framing", re.compile(r"\b(?:us\s+holdings|india[- ]based\s+holders)\b", re.I)),
    ("direct trade instruction", re.compile(r"\b(?:you\s+should\s+(?:buy|sell|add|trim|short|hedge)|buy\s+signal|sell\s+signal|strong\s+buy|price\s+target)\b", re.I)),
    ("forecast probability call", re.compile(r"\b(?:wrong\s+if\b|our\s+forecast\s+calls?\b|\b\d{2}%\s+probability\s+(?:up|down)\b)", re.I)),
    ("forward single-stock trigger", re.compile(r"\b(?:watch\s+(?:above|below)\s+\$?\d|entry\s+(?:level|point|zone)\b|stop[- ]loss\s+at\b)", re.I)),
)

# 2-host anti-cringe filler banlist.
FILLER_BANS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("great point", re.compile(r"\bgreat\s+point\b", re.I)),
    ("fascinating", re.compile(r"\bfascinating\b", re.I)),
    ("totally agree", re.compile(r"\btotally\s+agree\b", re.I)),
    ("let's unpack", re.compile(r"\blet['’]?s\s+unpack\b", re.I)),
    ("let's dive into", re.compile(r"\blet['’]?s\s+dive\s+into\b", re.I)),
    ("welcome back", re.compile(r"\bwelcome\s+back\b", re.I)),
    ("in this next section", re.compile(r"\bin\s+this\s+next\s+section\b", re.I)),
    ("as we saw earlier", re.compile(r"\bas\s+we\s+saw\s+earlier\b", re.I)),
    ("stage direction", re.compile(r"\[(?:laughs|chuckles|sighs|pause|music)\]|\b(?:Host|Strategist|Skeptic)\s*:", re.I)),
)

# Dense visual kinds that must NEVER sit over moving Veo b-roll.
DENSE_VISUALS = frozenset({
    "WowLedgerTable",
    "AnimatedLineChart",
    "AnimatedWaterfall",
    "AnimatedDAG",
    "AnimatedRRG",
    "AnimatedHistogram",
    "SyncedTape3Row",
    "TermStructureCurve",
    "SpreadDivergence",
    "CorrBreakCard",
    "BreadthFunnel",
    "CotPhaseQuadrant",
    "DiversificationScatter",
    "TriggerLadder",
    "RegimeHeatmapStrip",
})


def _words(text: str) -> int:
    return len(re.findall(r"[A-Za-z0-9$%Δρ]+(?:['’.-][A-Za-z0-9%]+)*", text or ""))


def _lookup_ref(snapshot: dict[str, Any], ref: str) -> Any:
    """Resolve dot-path references into `snapshot.json`, including `instruments.<key>.<field>`."""
    parts = [p for p in ref.split(".") if p]
    if not parts:
        return None
    if parts[0] == "instruments" and len(parts) >= 3:
        key = parts[1]
        row = next((r for r in snapshot.get("instruments", []) if isinstance(r, dict) and r.get("key") == key), None)
        if row is None:
            return None
        cur: Any = row
        for p in parts[2:]:
            if isinstance(cur, dict) and p in cur:
                cur = cur[p]
            else:
                return None
        return cur
    if parts[0] == "positioning" and len(parts) >= 3:
        key = parts[1]
        row = next((r for r in snapshot.get("positioning", []) if isinstance(r, dict) and r.get("key") == key), None)
        if row is None:
            return None
        cur = row
        for p in parts[2:]:
            if isinstance(cur, dict) and p in cur:
                cur = cur[p]
            else:
                return None
        return cur
    cur = snapshot
    for p in parts:
        if isinstance(cur, dict) and p in cur:
            cur = cur[p]
        elif isinstance(cur, list) and p.isdigit() and int(p) < len(cur):
            cur = cur[int(p)]
        else:
            return None
    return cur


def _unit_tolerance(unit: str, actual: float) -> float:
    u = (unit or "").lower()
    if u in ("score", "count", "int"):
        return 0.01
    if u == "bp":
        return 1.0
    if u in ("pct", "pp", "percent"):
        return 0.11
    if u == "ratio":
        return 0.02
    return max(0.05, abs(actual) * 0.005)


def _check_cited_value(
    cited: dict[str, Any],
    snapshot: dict[str, Any],
    *,
    ctx: str,
    errors: list[str],
    warnings: list[str],
) -> None:
    ref = str(cited.get("ref", "")).strip()
    if not ref:
        errors.append(f"{ctx}: cited_values entry missing 'ref'.")
        return
    val = cited.get("value")
    if not isinstance(val, (int, float)) or isinstance(val, bool) or not math.isfinite(val):
        errors.append(f"{ctx}: cited_values[{ref}] has non-numeric value {val!r}.")
        return
    actual = _lookup_ref(snapshot, ref)
    if actual is None:
        errors.append(f"{ctx}: cited_values ref {ref!r} not found in snapshot.json.")
        return
    if not isinstance(actual, (int, float)) or isinstance(actual, bool) or not math.isfinite(actual):
        errors.append(f"{ctx}: snapshot ref {ref!r} resolved to non-numeric {actual!r}.")
        return
    unit = str(cited.get("unit", "")).lower()
    tol = _unit_tolerance(unit, float(actual))
    # Handle explicit 100x scale mismatch (e.g. quoting raw fraction 0.05 vs 5.04%)
    if abs(float(val) - float(actual)) > tol:
        if abs(float(val) - float(actual) * 100.0) <= tol or abs(float(val) * 100.0 - float(actual)) <= tol:
            errors.append(
                f"{ctx}: unit/scale mismatch on {ref!r} — script says {val} ({unit}), snapshot has {actual}."
            )
        elif (float(val) * float(actual)) < 0 and abs(abs(float(val)) - abs(float(actual))) <= tol:
            errors.append(
                f"{ctx}: SIGN FLIP on {ref!r} — script says {val} ({unit}), snapshot has {actual}."
            )
        else:
            errors.append(
                f"{ctx}: value mismatch on {ref!r} — script says {val} ({unit}), snapshot has {actual} (tol ±{tol})."
            )
    # Warn if an inverse_price COT row is cited without sign care
    if ref.startswith("positioning.") and ref.endswith(".price_chg_4w"):
        key = ref.split(".")[1]
        row = next((r for r in snapshot.get("positioning", []) if r.get("key") == key), {})
        if row.get("inverse_price") and row.get("price_unit") == "price":
            disp = str(cited.get("display", ""))
            if "inv" not in disp.lower() and "−" not in disp and "-" not in disp:
                warnings.append(f"{ctx}: inverse_price contract {key!r} should clarify quote polarity in display.")


def validate_script(
    script: dict[str, Any],
    snapshot: dict[str, Any],
    cfg: EpisodeConfig | None = None,
    *,
    strict_word_floor: bool = True,
) -> tuple[list[str], list[str]]:
    """Validate `video_script.json` against `snapshot.json` and return `(errors, warnings)`."""
    ep = EpisodeConfig() if cfg is None else cfg
    errors: list[str] = []
    warnings: list[str] = []

    if script.get("schema_version") != ep.schema_version:
        errors.append(f"schema_version must be {ep.schema_version!r}, got {script.get('schema_version')!r}.")
    if script.get("asof") and snapshot.get("asof") and script.get("asof") != snapshot.get("asof"):
        errors.append(f"asof mismatch: script={script.get('asof')!r} vs snapshot={snapshot.get('asof')!r}.")

    title = str(script.get("selected_title", "")).strip()
    if not title:
        errors.append("selected_title is required.")
    elif len(title) > 60:
        errors.append(f"selected_title exceeds 60 chars ({len(title)}): {title!r}.")
    elif "<" in title or ">" in title:
        errors.append("selected_title must not contain '<' or '>'.")
    if re.search(r"\bweekly\s+market\s+briefing\b", title, re.I):
        warnings.append("selected_title uses generic 'Weekly Market Briefing' phrasing; prefer Paradox + Number + Stakes.")

    thumb = script.get("thumbnail_spec") or {}
    hook_words = str(thumb.get("hook_words", "")).strip().split()
    if hook_words and not (2 <= len(hook_words) <= 5):
        warnings.append(f"thumbnail_spec.hook_words should be 3–4 words (got {len(hook_words)}).")

    disc = script.get("disclosure") or {}
    if disc.get("educational_only") is not True:
        errors.append("disclosure.educational_only must be true.")
    if disc.get("synthetic_media") is not True:
        errors.append("disclosure.synthetic_media must be true.")

    acts = script.get("acts")
    if not isinstance(acts, list) or not acts:
        errors.append("acts must be a non-empty list.")
        return errors, warnings

    total_words = 0
    total_spoken_words = 0
    total_pause_ms = 0
    veo_est_s = 0.0
    prev_layout: str | None = None
    layout_b_count = 0
    seen_beat_ids: set[str] = set()
    slate_text_all: list[str] = []

    for act in acts:
        if not isinstance(act, dict):
            errors.append("Each entry in acts must be an object.")
            continue
        act_id = str(act.get("act", "?"))
        beats = act.get("beats") or []
        if not isinstance(beats, list) or not beats:
            errors.append(f"Act {act_id}: beats must be a non-empty list.")
            continue
        if not str(act.get("chapter_title", "")).strip():
            errors.append(f"Act {act_id}: missing chapter_title.")

        act_words = 0
        skeptic_turns = 0
        long_turns = 0
        act_veo = bool(act.get("veo_theme"))

        for beat in beats:
            if not isinstance(beat, dict):
                errors.append(f"Act {act_id}: beat must be an object.")
                continue
            bid = str(beat.get("beat_id", "")).strip()
            if not bid:
                errors.append(f"Act {act_id}: beat missing beat_id.")
                bid = f"a{act_id}_?"
            elif bid in seen_beat_ids:
                errors.append(f"Duplicate beat_id: {bid!r}.")
            seen_beat_ids.add(bid)

            layout = str(beat.get("layout", "")).upper()
            if layout not in VALID_LAYOUTS:
                errors.append(f"{bid}: invalid layout {layout!r} (expected A|B|C|D).")
            else:
                if prev_layout == layout and act_id.lower() != "slate":
                    warnings.append(f"{bid}: consecutive beats share layout {layout!r}.")
                if layout == "B":
                    layout_b_count += 1
                prev_layout = layout

            vkind = str(beat.get("visual_kind", "")).strip()
            beat_has_veo = bool(beat.get("veo_theme")) or (act_veo and layout == "D")
            if beat_has_veo and vkind in DENSE_VISUALS:
                errors.append(f"{bid}: Veo b-roll must never sit behind dense visual {vkind!r}.")

            flags = beat.get("flags") or []
            for fl in flags:
                if fl not in VALID_FLAGS:
                    errors.append(f"{bid}: invalid flag {fl!r} (expected P|S|inv).")

            if vkind == "AnimatedRRG":
                hi = beat.get("highlight_series") or []
                if len(hi) > 7:
                    errors.append(f"{bid}: AnimatedRRG highlight_series capped at 7 (got {len(hi)}).")
            if vkind == "CotPhaseQuadrant":
                fk = beat.get("focus_keys") or []
                if len(fk) > 4:
                    errors.append(f"{bid}: CotPhaseQuadrant focus_keys capped at 4 (got {len(fk)}).")

            pause_ms = beat.get("pause_after_ms", ep.pause_act_break_ms)
            beat_pause_ms = int(pause_ms) if isinstance(pause_ms, (int, float)) and not isinstance(pause_ms, bool) else 0

            beat_spoken_words = 0
            turns = beat.get("turns") or []
            for ti, turn in enumerate(turns):
                ctx = f"{bid}.turns[{ti}]"
                spk = str(turn.get("speaker", "")).strip().lower()
                if spk not in VALID_SPEAKERS:
                    errors.append(f"{ctx}: invalid speaker {spk!r} (expected strategist|skeptic).")
                if spk == "skeptic":
                    skeptic_turns += 1

                disp = str(turn.get("display_text", "")).strip()
                spoken = str(turn.get("spoken_text", "")).strip()
                if not disp or not spoken:
                    errors.append(f"{ctx}: display_text and spoken_text are both required.")
                wc = _words(disp)
                swc = _words(spoken)
                beat_spoken_words += swc
                act_words += wc
                total_words += wc
                total_spoken_words += swc
                if ti < len(turns) - 1:
                    next_spk = str(turns[ti + 1].get("speaker", "")).strip().lower()
                    beat_pause_ms += ep.pause_same_speaker_ms if next_spk == spk else ep.pause_turn_handoff_ms
                if act_id.lower() == "slate":
                    slate_text_all.append(disp)

                if wc > 55:
                    errors.append(f"{ctx}: turn has {wc} words (hard max 55).")
                elif wc > 32:
                    long_turns += 1
                    if long_turns > 1:
                        warnings.append(f"{ctx}: act {act_id} has multiple >32w turns ({wc}w).")

                for text_val in (disp, spoken):
                    for label, pat in COMPLIANCE_BANS:
                        m = pat.search(text_val)
                        if m:
                            errors.append(f"{ctx}: compliance ban ({label}) matched {m.group(0)!r}.")
                    for label, pat in FILLER_BANS:
                        m = pat.search(text_val)
                        if m:
                            errors.append(f"{ctx}: banned filler ({label}) matched {m.group(0)!r}.")

                for cited in turn.get("cited_values") or []:
                    if isinstance(cited, dict):
                        _check_cited_value(cited, snapshot, ctx=ctx, errors=errors, warnings=warnings)

            total_pause_ms += beat_pause_ms
            if beat_has_veo:
                veo_est_s += beat_spoken_words / (145.0 / 60.0) + (beat_pause_ms / 1000.0)

        cap_key = act_id.lower()
        cap = ep.act_word_caps.get(cap_key)
        if cap is not None and act_words > cap:
            errors.append(f"Act {act_id}: {act_words} words exceeds cap of {cap}.")
        if act_id not in ("1", "slate", "Slate") and skeptic_turns == 0:
            warnings.append(f"Act {act_id}: has 0 skeptic pushback turns.")

    if veo_est_s > ep.veo_max_total_s:
        errors.append(f"Estimated Veo runtime {veo_est_s:.1f}s exceeds cap of {ep.veo_max_total_s}s.")
    if layout_b_count < 2 and len(acts) >= 6:
        warnings.append(f"Warm paper editorial reset (layout B) used only {layout_b_count} time(s); aim for 3–4.")
    if strict_word_floor and total_words < ep.min_words:
        errors.append(f"Total words {total_words} below min_words {ep.min_words}.")
    if total_words > ep.max_words:
        errors.append(f"Total words {total_words} exceeds max_words {ep.max_words}.")

    est_runtime_s = (total_spoken_words / (145.0 / 60.0)) + (total_pause_ms / 1000.0) + (ep.end_slate_hold_ms / 1000.0)
    if strict_word_floor and not (ep.target_runtime_min_s <= est_runtime_s <= ep.target_runtime_max_s):
        warnings.append(
            f"Estimated runtime {est_runtime_s / 60.0:.2f} min outside target "
            f"{ep.target_runtime_min_s / 60.0:.1f}–{ep.target_runtime_max_s / 60.0:.1f} min."
        )

    if any(str(a.get("act", "")).lower() == "slate" for a in acts if isinstance(a, dict)):
        if REQUIRED_SIGN_OFF not in " ".join(slate_text_all):
            errors.append(f"End Slate must reference {REQUIRED_SIGN_OFF!r}.")
    else:
        errors.append("Missing required closing 'slate' act.")

    return errors, warnings


def check_script_file(script_path: Path, snapshot_path: Path, cfg: EpisodeConfig | None = None) -> tuple[list[str], list[str]]:
    script = json.loads(script_path.read_text(encoding="utf-8"))
    snapshot = json.loads(snapshot_path.read_text(encoding="utf-8"))
    return validate_script(script, snapshot, cfg)
