"""Strict pre-TTS validator for `reports/<WEEK>/video/video_script.json`.

Checks schema completeness, numeric/unit/sign parity against `snapshot.json`,
anti-cringe 2-host dialogue rules, MAS/SEBI/SEC public-safety banlist, visual
layout rotation, Veo budget, word caps, and required closing disclosures.
"""

from __future__ import annotations

import json
import math
import re
from decimal import Decimal
from pathlib import Path
from typing import Any

from .config import DeskEpisodeConfig, EpisodeConfig

VALID_SPEAKERS = frozenset({"strategist", "skeptic"})
VALID_DESK_SPEAKERS = frozenset({"narrator"})
VALID_LAYOUTS = frozenset({"A", "B", "C", "D"})
VALID_FLAGS = frozenset({"P", "S", "inv"})
REQUIRED_SIGN_OFF = "weekly-market-dashboard.vercel.app"
DEFAULT_DESK_SPOKEN_DISCLOSURE = ""

# Compliance banlist (MAS / SEBI / SEC public-safety; zero personal/portfolio framing).
COMPLIANCE_BANS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("personal watchlist/holdings", re.compile(r"\byour\s+(?:watchlist|holdings|core\s+trio|portfolio)\b", re.I)),
    ("personal position/book", re.compile(r"\bmy\s+(?:position|positions|book|portfolio|holdings)\b", re.I)),
    ("US/India holder framing", re.compile(r"\b(?:us\s+holdings|india[- ]based\s+holders)\b", re.I)),
    ("direct trade instruction", re.compile(r"\b(?:you\s+should\s+(?:buy|sell|add|trim|short|hedge)|buy\s+signal|sell\s+signal|strong\s+buy|price\s+target)\b", re.I)),
    ("forecast probability call", re.compile(r"\b(?:wrong\s+if\b|our\s+forecast\s+calls?\b|\b\d{2}%\s+probability\s+(?:up|down)\b)", re.I)),
    ("forward single-stock trigger", re.compile(r"\b(?:watch\s+(?:above|below)\s+\$?\d|entry\s+(?:level|point|zone)\b|stop[- ]loss\s+at\b)", re.I)),
    ("base case forecast phrasing", re.compile(r"\bbase\s+case\b", re.I)),
    ("percent odds phrasing", re.compile(r"\b\d{1,3}(?:\.\d+)?%\s+odds\b|\bodds\s+(?:of|at)\s+\d{1,3}%", re.I)),
    ("we expect to forecast phrasing", re.compile(r"\bwe\s+expect\b[^.!?\n]{0,60}\bto\b", re.I)),
    ("implied probability phrasing", re.compile(r"\bimplied\s+probabilit(?:y|ies)\b", re.I)),
    ("history predictive phrasing", re.compile(r"\bhistory\s+suggests\b[^.!?\n]{0,80}\bwill\b", re.I)),
    ("repeat forecast phrasing", re.compile(r"\bon\s+track\s+to\s+repeat\b", re.I)),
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

# Editorial AI-slop banlist for desk mode (in addition to FILLER_BANS).
DESK_FILLER_BANS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("it's worth noting", re.compile(r"\bit['’]?s\s+worth\s+noting\b", re.I)),
    ("crucially", re.compile(r"\bcrucially\b", re.I)),
    ("at its core", re.compile(r"\bat\s+its\s+core\b", re.I)),
    ("against this backdrop", re.compile(r"\bagainst\s+this\s+backdrop\b", re.I)),
    ("only time will tell", re.compile(r"\bonly\s+time\s+will\s+tell\b", re.I)),
    ("a tale of two", re.compile(r"\ba\s+tale\s+of\s+two\b", re.I)),
    ("calm before the storm", re.compile(r"\bcalm\s+before\s+the\s+storm\b", re.I)),
    ("here's the catch", re.compile(r"\bhere['’]?s\s+the\s+catch\b", re.I)),
    ("not so fast", re.compile(r"\bnot\s+so\s+fast\b", re.I)),
    ("taken together", re.compile(r"\btaken\s+together\b", re.I)),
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
    "EditorialSchematic",
})


# Regex helpers for v3.2 desk density / date / foreign-event checks.
_MONTH_ALT = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)
_SPOKEN_DAY_ALT = (
    r"(?:thirty[- ]first|thirtieth|"
    r"twenty[- ](?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth)|"
    r"twentieth|nineteenth|eighteenth|seventeenth|sixteenth|fifteenth|fourteenth|thirteenth|"
    r"twelfth|eleventh|tenth|ninth|eighth|seventh|sixth|fifth|fourth|third|second|first|"
    r"\d{1,2}(?:st|nd|rd|th)?)"
)
_STRIP_FOR_FIGURES: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b\d{4}-\d{2}-\d{2}\b"),
    re.compile(r"\b\d{4}-W\d{1,2}\b", re.I),
    re.compile(
        rf"\b{_MONTH_ALT}\.?\s+\d{{1,2}}(?:st|nd|rd|th)?(?:\s*[–-]\s*\d{{1,2}}(?:st|nd|rd|th)?)?(?:,?\s+\d{{4}})?\b",
        re.I,
    ),
    re.compile(rf"\b\d{{1,2}}(?:st|nd|rd|th)?\s+{_MONTH_ALT}\b", re.I),
    re.compile(r"\bH\.4\.1\b", re.I),
    re.compile(r"\bS\.\s*\d{3,5}\b"),
    re.compile(r"\bQ[1-4](?:\s+\d{4})?\b", re.I),
    re.compile(r"\bW\d{1,2}\b", re.I),
    re.compile(r"\bp(?:1|5|10|25|50|75|90|95|99)(?:\s*[−-]\s*p(?:1|5|10|25|50|75|90|95|99))?\b", re.I),
    re.compile(r"\b\d+s\d+s(?:[−-]?\d+s)?\b", re.I),
    re.compile(r"\b\d+[dwmy]\b", re.I),
    re.compile(r"\b\d+\s*(?:weeks?|months?|days?|sessions?|years?)\b", re.I),
    re.compile(r"\b\d+[–-](?:day|week|month|year)\b", re.I),
    re.compile(r"\b0?\d\s*·"),
    re.compile(r"\b(?:19|20)\d{2}\b"),
)
_FIGURE_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9])[+$€£₹−-]?\d{1,3}(?:,\d{3})*(?:\.\d+)?(?:\s*(?:%|bp|bps|pp|x|×)|[BTMK]\b|st\b|nd\b|rd\b|th\b)?(?![A-Za-z])",
    re.I,
)
_SPOKEN_DATE_RE = re.compile(rf"\b{_MONTH_ALT}\.?\s+{_SPOKEN_DAY_ALT}\b|\b\d{{4}}-\d{{2}}-\d{{2}}\b", re.I)
_EVENT_SHORT_TOKENS = frozenset({
    "pce", "srf", "cpi", "gdp", "boj", "ecb", "vix", "hy", "ccc", "tga", "rrp", "sofr", "iorb", "tgcr", "2s10s",
})
_EVENT_STOP_TOKENS = frozenset({
    "the", "and", "for", "with", "from", "into", "over", "disp", "rolloff", "ban", "halt",
    "chip", "china", "trade", "rate", "rates", "move", "hold", "desk",
})
_DESK_FOOTNOTE_MAX_CHARS = 140


def _words(text: str) -> int:
    return len(re.findall(r"[A-Za-z0-9$%Δρ]+(?:['’.-][A-Za-z0-9%]+)*", text or ""))


def _count_stripped_figures(text: str) -> int:
    """Count market value tokens after stripping dates, report codes, quantiles, and lookback labels."""
    cleaned = text or ""
    for pat in _STRIP_FOR_FIGURES:
        cleaned = pat.sub(" ", cleaned)
    return len(_FIGURE_TOKEN_RE.findall(cleaned))


def _count_spoken_calendar_dates(text: str) -> int:
    """Count explicit calendar date mentions (numeric or spelled-out days) in `spoken_text`."""
    return len(_SPOKEN_DATE_RE.findall(text or ""))


def _foreign_event_patterns(event_key: str) -> list[re.Pattern[str]]:
    parts = [p for p in re.split(r"[_-]+", event_key.lower()) if p]
    pats: list[re.Pattern[str]] = []
    for p in parts:
        if p in _EVENT_STOP_TOKENS or p.isdigit() and len(p) < 4:
            continue
        if re.fullmatch(r"p\d{1,2}", p):
            continue
        if p in _EVENT_SHORT_TOKENS or (len(p) >= 4 and not p.isdigit()) or (p.isdigit() and len(p) == 4):
            pats.append(re.compile(rf"\b{re.escape(p)}\b", re.I))
    return pats


def _lookup_ref(snapshot: dict[str, Any], ref: str) -> Any:
    """Resolve dot-path (and `[index]`) references into `snapshot.json`, including `instruments.<key>.<field>`."""
    normalized = re.sub(r"\[(\d+)\]", r".\1", ref)
    parts = [p for p in normalized.split(".") if p]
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
            elif isinstance(cur, list) and p.isdigit() and int(p) < len(cur):
                cur = cur[int(p)]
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
            elif isinstance(cur, list) and p.isdigit() and int(p) < len(cur):
                cur = cur[int(p)]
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


def _unit_tolerance(unit: str, actual: float, value: float | None = None) -> float:
    u = (unit or "").lower()
    if u in ("score", "count", "int"):
        return 0.01
    if value is not None and not isinstance(value, bool) and math.isfinite(value):
        dp = max(0, -Decimal(repr(value)).as_tuple().exponent)
        return 0.5 * 10**-dp + 1e-9  # half a unit in the last quoted digit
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
    tol = _unit_tolerance(unit, float(actual), val)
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


def _derive_desk_visual_kind(beat: dict[str, Any]) -> str:
    explicit = str(beat.get("visual_kind", "")).strip()
    if explicit:
        return explicit
    if beat.get("schematic_step") is not None:
        return "EditorialSchematic"
    if beat.get("chart_key"):
        return "DeskChart"
    if beat.get("veo_theme"):
        return "VeoBackdrop"
    if beat.get("hero_figure"):
        return "HeroFigure"
    return "EditorialProse"


def compile_desk_script(
    desk_json: dict[str, Any],
    *,
    snapshot: dict[str, Any] | None = None,
    episode_cfg: EpisodeConfig | None = None,
    desk_cfg: DeskEpisodeConfig | None = None,
) -> dict[str, Any]:
    """Adapt flat `desks/<slug>.json` (`video.beats[]`) into legacy-compatible `video_script.json`."""
    ep = EpisodeConfig() if episode_cfg is None else episode_cfg
    dcfg = DeskEpisodeConfig() if desk_cfg is None else desk_cfg
    video = desk_json.get("video") or {}
    raw_beats = video.get("beats") or []
    disc = dict(video.get("disclosure") or {})
    spoken_disc = str(disc.get("spoken_line") or "").strip()
    disc_out = {
        "educational_only": bool(disc.get("educational_only", False)),
        "synthetic_media": bool(disc.get("synthetic_media", False)),
        "signoff_url": str(disc.get("signoff_url") or REQUIRED_SIGN_OFF),
        "spoken_line": spoken_disc,
    }

    acts: list[dict[str, Any]] = []
    cur_act: dict[str, Any] | None = None
    act_num = 0
    for idx, beat in enumerate(raw_beats):
        if not isinstance(beat, dict):
            continue
        is_break = bool(beat.get("is_chapter_break", False))
        chapter = str(beat.get("chapter") or (cur_act["chapter_title"] if cur_act else "Opening")).strip()
        if cur_act is None or is_break:
            act_num += 1
            cur_act = {
                "act": act_num,
                "chapter_title": chapter or f"Section {act_num}",
                "beats": [],
            }
            acts.append(cur_act)

        veo_theme = beat.get("veo_theme")
        if veo_theme is not None and not str(veo_theme).strip():
            veo_theme = None
        overrides = beat.get("pronounce_overrides")
        beat_overrides = dict(overrides) if isinstance(overrides, dict) else {}
        compiled_beat: dict[str, Any] = {
            "beat_id": str(beat.get("id") or beat.get("beat_id") or f"b{idx + 1}"),
            "visual_kind": _derive_desk_visual_kind(beat),
            "layout": "D" if veo_theme else "B",
            "is_chapter_break": is_break,
            "flags": list(beat.get("flags") or []),
            "pause_after_ms": int(beat.get("pause_after_ms", dcfg.pause_act_break_ms)),
            "focus_keys": list(beat.get("focus_keys") or []),
            "highlight_series": list(beat.get("highlight_series") or []),
            "source_footnote": str(beat.get("source_footnote") or ""),
            "hero_figure": (
                None if beat.get("hero_figure") in (None, "")
                else {"value": beat["hero_figure"], "label": ""} if isinstance(beat.get("hero_figure"), str)
                else beat.get("hero_figure")
            ),
            "schematic_step": None if beat.get("schematic_step") == "" else beat.get("schematic_step"),
            "chart_key": None if beat.get("chart_key") == "" else beat.get("chart_key"),
            "turns": [
                {
                    "speaker": str(beat.get("speaker") or "narrator").strip().lower(),
                    "display_text": str(beat.get("display_text") or ""),
                    "spoken_text": str(beat.get("spoken_text") or ""),
                    "cited_values": list(beat.get("cited_values") or []),
                }
            ],
        }
        if veo_theme is not None:
            compiled_beat["veo_theme"] = str(veo_theme).strip()
        if beat_overrides:
            compiled_beat["pronounce_overrides"] = beat_overrides
        footnote = str(beat.get("footnote") or "").strip()
        if footnote:
            compiled_beat["footnote"] = footnote
        cur_act["beats"].append(compiled_beat)

    slate_turns = (
        [
            {
                "speaker": "narrator",
                "display_text": spoken_disc,
                "spoken_text": spoken_disc,
                "cited_values": [],
            }
        ]
        if spoken_disc
        else []
    )
    acts.append({
        "act": "slate",
        "chapter_title": "Sources",
        "beats": [
            {
                "beat_id": "slate_b1",
                "visual_kind": "EditorialEndSlate",
                "layout": "B",
                "is_chapter_break": False,
                "flags": [],
                "pause_after_ms": 0,
                "turns": slate_turns,
            }
        ],
    })

    asof = str((snapshot or {}).get("asof") or desk_json.get("asof") or "")
    out: dict[str, Any] = {
        "schema_version": str(desk_json.get("schema_version") or ep.schema_version),
        "desk_id": str(desk_json.get("desk_id") or ""),
        "mode": str(desk_json.get("mode") or "active"),
        "week": str(desk_json.get("week") or (snapshot or {}).get("week") or ""),
        "asof": asof,
        "selected_title": str(video.get("selected_title") or ""),
        "disclosure": disc_out,
        "pronounce_hints": dict(ep.pronounce_hints),
        "desk_cited_values": list(desk_json.get("cited_values") or []),
        "meta_badges": list(desk_json.get("meta_badges") or []),
        "acts": acts,
    }
    if isinstance(desk_json.get("desk_schematic"), dict):
        out["desk_schematic"] = desk_json["desk_schematic"]
    if isinstance(video.get("thumbnail_spec"), dict):
        out["thumbnail_spec"] = video["thumbnail_spec"]
    return out


def _collect_desk_text_fields(desk_json: dict[str, Any]) -> list[tuple[str, str]]:
    """Collect `(field_path, text)` across essay, schematic, metadata, and video sections."""
    fields: list[tuple[str, str]] = []

    def _add(path: str, val: Any) -> None:
        if isinstance(val, str) and val.strip():
            fields.append((path, val))

    for key in ("thesis_headline", "deck", "desk_implication", "whats_unchanged", "thesis_pullquote", "prev_week_continuity"):
        _add(key, desk_json.get(key))
    for i, badge in enumerate(desk_json.get("meta_badges") or []):
        if isinstance(badge, dict):
            _add(f"meta_badges[{i}].label", badge.get("label"))
            _add(f"meta_badges[{i}].value", badge.get("value"))
    for i, para in enumerate(desk_json.get("essay_paragraphs") or []):
        if isinstance(para, dict):
            _add(f"essay_paragraphs[{i}].text", para.get("text"))
        elif isinstance(para, str):
            _add(f"essay_paragraphs[{i}]", para)
    sch = desk_json.get("desk_schematic")
    if isinstance(sch, dict):
        for key in ("alt", "aria_label", "caption", "source_note"):
            _add(f"desk_schematic.{key}", sch.get(key))
        for i, node in enumerate(sch.get("nodes") or []):
            if isinstance(node, dict):
                _add(f"desk_schematic.nodes[{i}].label", node.get("label"))
                _add(f"desk_schematic.nodes[{i}].sublabel", node.get("sublabel"))
                _add(f"desk_schematic.nodes[{i}].mechanism", node.get("mechanism"))
                _add(f"desk_schematic.nodes[{i}].status_label", node.get("status_label"))
                _add(f"desk_schematic.nodes[{i}].value_display", node.get("value_display"))
        for i, edge in enumerate(sch.get("edges") or []):
            if isinstance(edge, dict):
                _add(f"desk_schematic.edges[{i}].label", edge.get("label"))
        for i, step in enumerate(sch.get("steps") or []):
            if isinstance(step, dict):
                _add(f"desk_schematic.steps[{i}].cue_phrase", step.get("cue_phrase"))
    for i, trig in enumerate(desk_json.get("flip_triggers") or []):
        if isinstance(trig, dict):
            _add(f"flip_triggers[{i}].label", trig.get("label"))
            _add(f"flip_triggers[{i}].value", trig.get("value"))
    video = desk_json.get("video")
    if isinstance(video, dict):
        _add("video.selected_title", video.get("selected_title"))
        tspec = video.get("thumbnail_spec")
        if isinstance(tspec, dict):
            _add("video.thumbnail_spec.hook_words", tspec.get("hook_words"))
            _add("video.thumbnail_spec.badge_text", tspec.get("badge_text"))
        for i, beat in enumerate(video.get("beats") or []):
            if isinstance(beat, dict):
                _add(f"video.beats[{i}].chapter", beat.get("chapter"))
                _add(f"video.beats[{i}].display_text", beat.get("display_text"))
                _add(f"video.beats[{i}].spoken_text", beat.get("spoken_text"))
                _add(f"video.beats[{i}].footnote", beat.get("footnote"))
                _add(f"video.beats[{i}].source_footnote", beat.get("source_footnote"))
                hf = beat.get("hero_figure")
                if isinstance(hf, dict):
                    _add(f"video.beats[{i}].hero_figure.value", hf.get("value"))
                    _add(f"video.beats[{i}].hero_figure.label", hf.get("label"))
        disc = video.get("disclosure")
        if isinstance(disc, dict):
            _add("video.disclosure.spoken_line", disc.get("spoken_line"))
    return fields


def check_desk_json_compliance(desk_json: dict[str, Any]) -> list[str]:
    """Run `COMPLIANCE_BANS` across all human-facing text in `desks/<slug>.json` (essay, schematic, video)."""
    errors: list[str] = []
    for path, text in _collect_desk_text_fields(desk_json):
        for label, pat in COMPLIANCE_BANS:
            m = pat.search(text)
            if m:
                errors.append(f"{path}: compliance ban ({label}) matched {m.group(0)!r}.")
    return errors


def validate_script(
    script: dict[str, Any],
    snapshot: dict[str, Any],
    cfg: EpisodeConfig | None = None,
    *,
    strict_word_floor: bool = True,
    mode: str = "weekly",
    desk_cfg: DeskEpisodeConfig | None = None,
    overview: dict[str, Any] | None = None,
) -> tuple[list[str], list[str]]:
    """Validate `video_script.json` (or compiled desk script) against `snapshot.json`."""
    if mode not in ("weekly", "desk"):
        raise ValueError(f"Unsupported script validation mode: {mode!r} (expected weekly|desk).")
    ep = EpisodeConfig() if cfg is None else cfg
    dcfg = DeskEpisodeConfig() if desk_cfg is None else desk_cfg
    is_desk = mode == "desk"
    errors: list[str] = []
    warnings: list[str] = []

    if script.get("schema_version") != ep.schema_version:
        errors.append(f"schema_version must be {ep.schema_version!r}, got {script.get('schema_version')!r}.")
    if script.get("asof") and snapshot.get("asof") and script.get("asof") != snapshot.get("asof"):
        errors.append(f"asof mismatch: script={script.get('asof')!r} vs snapshot={snapshot.get('asof')!r}.")
    if is_desk:
        for cited in script.get("desk_cited_values") or []:
            if isinstance(cited, dict) and "ref" in cited:
                _check_cited_value(cited, snapshot, ctx="desk cited_values", errors=errors, warnings=warnings)
        for idx, badge in enumerate(script.get("meta_badges") or []):
            if isinstance(badge, dict) and "ref" in badge:
                _check_cited_value(badge, snapshot, ctx=f"meta_badges[{idx}]", errors=errors, warnings=warnings)

    title_max = dcfg.desk_title_max_chars if is_desk else 60
    title = str(script.get("selected_title", "")).strip()
    if not title:
        errors.append("selected_title is required.")
    elif len(title) > title_max:
        errors.append(f"selected_title exceeds {title_max} chars ({len(title)}): {title!r}.")
    elif "<" in title or ">" in title:
        errors.append("selected_title must not contain '<' or '>'.")
    if re.search(r"\bweekly\s+market\s+briefing\b", title, re.I):
        warnings.append("selected_title uses generic 'Weekly Market Briefing' phrasing; prefer Paradox + Number + Stakes.")

    thumb = script.get("thumbnail_spec") or {}
    hook_words = str(thumb.get("hook_words", "")).strip().split()
    if hook_words and not (2 <= len(hook_words) <= 5):
        warnings.append(f"thumbnail_spec.hook_words should be 3–4 words (got {len(hook_words)}).")

    disc = script.get("disclosure") or {}
    if not is_desk:
        if disc.get("educational_only") is not True:
            errors.append("disclosure.educational_only must be true.")
        if disc.get("synthetic_media") is not True:
            errors.append("disclosure.synthetic_media must be true.")

    acts = script.get("acts")
    if not isinstance(acts, list) or not acts:
        errors.append("acts must be a non-empty list.")
        return errors, warnings

    valid_speakers = VALID_DESK_SPEAKERS if is_desk else VALID_SPEAKERS
    turn_max_words = dcfg.turn_max_words if is_desk else 55
    filler_bans = (*FILLER_BANS, *DESK_FILLER_BANS) if is_desk else FILLER_BANS
    wpm = dcfg.estimated_wpm if is_desk else 145.0
    desk_mode = str(script.get("mode") or "active").lower()
    valid_step_ids: set[str] | None = None
    if is_desk and isinstance(script.get("desk_schematic"), dict):
        valid_step_ids = {
            str(st.get("step_id"))
            for st in (script["desk_schematic"].get("steps") or [])
            if isinstance(st, dict) and st.get("step_id")
        }

    total_words = 0
    total_spoken_words = 0
    total_pause_ms = 0
    total_desk_figs = 0
    veo_est_s = 0.0
    prev_layout: str | None = None
    layout_b_count = 0
    seen_beat_ids: set[str] = set()
    slate_text_all: list[str] = []
    desk_spoken_all: list[str] = []
    that_said_count = 0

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
                if not is_desk and prev_layout == layout and act_id.lower() != "slate":
                    warnings.append(f"{bid}: consecutive beats share layout {layout!r}.")
                if layout == "B":
                    layout_b_count += 1
                prev_layout = layout

            vkind = str(beat.get("visual_kind", "")).strip()
            beat_has_veo = bool(beat.get("veo_theme")) or (act_veo and layout == "D")
            if beat_has_veo and vkind in DENSE_VISUALS:
                errors.append(f"{bid}: Veo b-roll must never sit behind dense visual {vkind!r}.")

            if is_desk and beat.get("schematic_step") is not None and valid_step_ids is not None:
                step_ref = str(beat["schematic_step"])
                if step_ref not in valid_step_ids:
                    errors.append(f"{bid}: schematic_step {step_ref!r} not found in desk_schematic.steps[].")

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

            default_pause = dcfg.pause_act_break_ms if is_desk else ep.pause_act_break_ms
            pause_ms = beat.get("pause_after_ms", default_pause)
            beat_pause_ms = int(pause_ms) if isinstance(pause_ms, (int, float)) and not isinstance(pause_ms, bool) else 0

            beat_spoken_words = 0
            beat_figs = 0
            beat_dates = 0
            if is_desk:
                footnote = str(beat.get("footnote") or "").strip()
                if footnote:
                    if len(footnote) > _DESK_FOOTNOTE_MAX_CHARS:
                        errors.append(
                            f"{bid}.footnote: exceeds {_DESK_FOOTNOTE_MAX_CHARS} chars ({len(footnote)})."
                        )
                    for label, pat in COMPLIANCE_BANS:
                        m = pat.search(footnote)
                        if m:
                            errors.append(f"{bid}.footnote: compliance ban ({label}) matched {m.group(0)!r}.")
                    for label, pat in filler_bans:
                        m = pat.search(footnote)
                        if m:
                            errors.append(f"{bid}.footnote: banned filler ({label}) matched {m.group(0)!r}.")
            turns = beat.get("turns") or []
            for ti, turn in enumerate(turns):
                ctx = f"{bid}.turns[{ti}]"
                spk = str(turn.get("speaker", "")).strip().lower()
                if spk not in valid_speakers:
                    exp = "|".join(sorted(valid_speakers))
                    errors.append(f"{ctx}: invalid speaker {spk!r} (expected {exp}).")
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
                    same_spk_ms = dcfg.pause_same_speaker_ms if is_desk else ep.pause_same_speaker_ms
                    handoff_ms = dcfg.pause_turn_handoff_ms if is_desk else ep.pause_turn_handoff_ms
                    beat_pause_ms += same_spk_ms if next_spk == spk else handoff_ms
                if act_id.lower() == "slate":
                    slate_text_all.append(disp)
                elif is_desk:
                    desk_spoken_all.append(spoken)
                    beat_figs += _count_stripped_figures(disp)
                    beat_dates += _count_spoken_calendar_dates(spoken)

                if is_desk:
                    if turn_max_words > 0 and swc > turn_max_words:
                        errors.append(f"{ctx}: spoken_text has {swc} words (hard max {turn_max_words}).")
                    elif dcfg.spoken_turn_warn_words > 0 and swc > dcfg.spoken_turn_warn_words:
                        warnings.append(
                            f"{ctx}: spoken_text has {swc} words (target <= {dcfg.spoken_turn_warn_words})."
                        )
                elif wc > turn_max_words:
                    errors.append(f"{ctx}: turn has {wc} words (hard max {turn_max_words}).")
                elif wc > 32:
                    long_turns += 1
                    if long_turns > 1:
                        warnings.append(f"{ctx}: act {act_id} has multiple >32w turns ({wc}w).")

                if is_desk:
                    that_said_count += len(re.findall(r"\bthat\s+said\b", disp, re.I))

                for text_val in (disp, spoken):
                    for label, pat in COMPLIANCE_BANS:
                        m = pat.search(text_val)
                        if m:
                            errors.append(f"{ctx}: compliance ban ({label}) matched {m.group(0)!r}.")
                    for label, pat in filler_bans:
                        m = pat.search(text_val)
                        if m:
                            errors.append(f"{ctx}: banned filler ({label}) matched {m.group(0)!r}.")

                for cited in turn.get("cited_values") or []:
                    if isinstance(cited, dict):
                        _check_cited_value(cited, snapshot, ctx=ctx, errors=errors, warnings=warnings)

            if is_desk and act_id.lower() != "slate":
                total_desk_figs += beat_figs
                if beat_figs > dcfg.max_figures_per_beat_error:
                    errors.append(
                        f"{bid}: {beat_figs} stripped figures exceeds hard max {dcfg.max_figures_per_beat_error}."
                    )
                elif beat_figs > dcfg.max_figures_per_beat_warn:
                    warnings.append(
                        f"{bid}: {beat_figs} stripped figures (target <= {dcfg.max_figures_per_beat_warn})."
                    )
                if beat_dates > dcfg.max_dates_per_beat_warn:
                    warnings.append(
                        f"{bid}: {beat_dates} spoken calendar dates (target <= {dcfg.max_dates_per_beat_warn})."
                    )

            total_pause_ms += beat_pause_ms
            if beat_has_veo:
                veo_est_s += beat_spoken_words / (wpm / 60.0) + (beat_pause_ms / 1000.0)

        if not is_desk:
            cap_key = act_id.lower()
            cap = ep.act_word_caps.get(cap_key)
            if cap is not None and act_words > cap:
                errors.append(f"Act {act_id}: {act_words} words exceeds cap of {cap}.")
            if act_id not in ("1", "slate", "Slate") and skeptic_turns == 0:
                warnings.append(f"Act {act_id}: has 0 skeptic pushback turns.")

    if is_desk and that_said_count > 1:
        warnings.append(f"Phrase 'that said' used {that_said_count} times (max 1 recommended).")

    if veo_est_s > ep.veo_max_total_s:
        errors.append(f"Estimated Veo runtime {veo_est_s:.1f}s exceeds cap of {ep.veo_max_total_s}s.")
    if not is_desk and layout_b_count < 2 and len(acts) >= 6:
        warnings.append(f"Warm paper editorial reset (layout B) used only {layout_b_count} time(s); aim for 3–4.")

    if is_desk:
        if desk_mode == "quiet":
            min_w, max_w = dcfg.quiet_min_words, dcfg.quiet_max_words
            rt_min_s, rt_max_s = (55.0, 110.0) if max_w > 0 else (0.0, 0.0)
        else:
            min_w, max_w = dcfg.min_words, dcfg.max_words
            rt_min_s, rt_max_s = 0.0, 0.0
        if strict_word_floor and min_w > 0 and total_spoken_words < min_w:
            errors.append(f"Total spoken words {total_spoken_words} below desk {desk_mode} min_words {min_w}.")
        if max_w > 0 and total_spoken_words > max_w:
            errors.append(f"Total spoken words {total_spoken_words} exceeds desk {desk_mode} max_words {max_w}.")
        if dcfg.max_figures_per_episode_error > 0 and total_desk_figs > dcfg.max_figures_per_episode_error:
            errors.append(
                f"Total stripped figures {total_desk_figs} exceeds desk hard max {dcfg.max_figures_per_episode_error}."
            )
        elif dcfg.max_figures_per_episode_warn > 0 and total_desk_figs > dcfg.max_figures_per_episode_warn:
            warnings.append(
                f"Total stripped figures {total_desk_figs} exceeds desk target {dcfg.max_figures_per_episode_warn}."
            )
        est_runtime_s = (total_spoken_words / (wpm / 60.0)) + (total_pause_ms / 1000.0) + (dcfg.end_slate_hold_ms / 1000.0)
        if strict_word_floor and rt_max_s > 0 and not (rt_min_s <= est_runtime_s <= rt_max_s):
            warnings.append(
                f"Estimated desk runtime {est_runtime_s / 60.0:.2f} min outside target "
                f"{rt_min_s / 60.0:.2f}–{rt_max_s / 60.0:.2f} min."
            )
        if desk_spoken_all:
            spoken_blob = " ".join(desk_spoken_all)
            ex_turn_count = len(re.findall(r"\bex[- ]turn\b", spoken_blob, re.I))
            if ex_turn_count > 2:
                warnings.append(
                    f"Phrase 'ex-turn' used {ex_turn_count} times in spoken_text (target <= 2; mix 'regular-day'/'routine')."
                )
            for slur_phrase in ("floor reading", "scarce line"):
                if re.search(rf"\b{re.escape(slur_phrase)}\b", spoken_blob, re.I):
                    warnings.append(
                        f"Ear slur-watch phrase {slur_phrase!r} found in spoken_text; consider crisper phrasing."
                    )
            if re.search(r"\bSOFR\b", spoken_blob):
                has_global_hint = bool((script.get("pronounce_hints") or {}).get("SOFR"))
                has_beat_override = any(
                    bool((beat.get("pronounce_overrides") or {}).get("SOFR"))
                    for act in acts
                    if isinstance(act, dict)
                    for beat in (act.get("beats") or [])
                    if isinstance(beat, dict)
                )
                if not has_global_hint and not has_beat_override:
                    warnings.append("SOFR appears in spoken_text without pronounce_hints/pronounce_overrides['SOFR'].")
        owners = (overview or {}).get("event_owners") if isinstance(overview, dict) else None
        desk_id = str(script.get("desk_id") or "").strip()
        if isinstance(owners, dict) and desk_id and desk_spoken_all:
            sentences = [s.strip() for s in re.split(r"[.!?]+", " ".join(desk_spoken_all)) if s.strip()]
            for ev_key, owner in owners.items():
                if not isinstance(owner, str) or owner == desk_id:
                    continue
                ev_pats = _foreign_event_patterns(str(ev_key))
                if not ev_pats:
                    continue
                ev_hits = sum(1 for sent in sentences if any(pat.search(sent) for pat in ev_pats))
                if ev_hits > 1:
                    warnings.append(
                        f"Foreign-owned event {ev_key!r} (owner={owner!r}) mentioned in {ev_hits} sentences of spoken_text."
                    )
    else:
        if strict_word_floor and total_words < ep.min_words:
            errors.append(f"Total words {total_words} below min_words {ep.min_words}.")
        if total_words > ep.max_words:
            errors.append(f"Total words {total_words} exceeds max_words {ep.max_words}.")

        est_runtime_s = (total_spoken_words / (wpm / 60.0)) + (total_pause_ms / 1000.0) + (ep.end_slate_hold_ms / 1000.0)
        if strict_word_floor and not (ep.target_runtime_min_s <= est_runtime_s <= ep.target_runtime_max_s):
            warnings.append(
                f"Estimated runtime {est_runtime_s / 60.0:.2f} min outside target "
                f"{ep.target_runtime_min_s / 60.0:.1f}–{ep.target_runtime_max_s / 60.0:.1f} min."
            )

    if any(str(a.get("act", "")).lower() == "slate" for a in acts if isinstance(a, dict)):
        if is_desk and not slate_text_all:
            if REQUIRED_SIGN_OFF not in str(disc.get("signoff_url") or ""):
                errors.append(f"End Slate must reference {REQUIRED_SIGN_OFF!r}.")
        elif REQUIRED_SIGN_OFF not in " ".join(slate_text_all):
            errors.append(f"End Slate must reference {REQUIRED_SIGN_OFF!r}.")
    else:
        errors.append("Missing required closing 'slate' act.")

    return errors, warnings


def check_script_file(
    script_path: Path,
    snapshot_path: Path,
    cfg: EpisodeConfig | None = None,
    *,
    mode: str = "weekly",
    desk_cfg: DeskEpisodeConfig | None = None,
    overview: dict[str, Any] | None = None,
) -> tuple[list[str], list[str]]:
    raw = json.loads(script_path.read_text(encoding="utf-8"))
    snapshot = json.loads(snapshot_path.read_text(encoding="utf-8"))
    extra_errors: list[str] = []
    eff_overview = overview
    if mode == "desk" and eff_overview is None and script_path.parent.name == "desks":
        ov_path = script_path.parents[1] / "overview.json"
        if ov_path.exists():
            try:
                loaded_ov = json.loads(ov_path.read_text(encoding="utf-8"))
                if isinstance(loaded_ov, dict):
                    eff_overview = loaded_ov
            except (OSError, json.JSONDecodeError):
                pass
    if mode == "desk" and "acts" not in raw and isinstance(raw.get("video"), dict):
        extra_errors.extend(check_desk_json_compliance(raw))
        script = compile_desk_script(raw, snapshot=snapshot, episode_cfg=cfg, desk_cfg=desk_cfg)
    else:
        script = raw
    errors, warnings = validate_script(script, snapshot, cfg, mode=mode, desk_cfg=desk_cfg, overview=eff_overview)
    seen = set(errors)
    for err in extra_errors:
        if err not in seen:
            errors.append(err)
            seen.add(err)
    return errors, warnings
