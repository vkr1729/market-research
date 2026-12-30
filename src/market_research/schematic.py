"""Shared declarative `desk_schematic` v1.0 validator and deterministic inline SVG renderer.

One JSON spec drives both static inline SVG on desk web pages (`desktop` and
stacked `mobile` variants) and animated React SVG in Remotion (`EditorialSchematic`).

Safety contract:
- Every text node and XML attribute is passed through `html.escape(..., quote=True)`.
- Never pass renderer output through `nh3.clean()` (which strips `<svg>`) or
  render unescaped user/JSON strings with Jinja `|safe`.
- Every `<defs>` / `<marker>` ID is prefixed by `schematic["id"]` (`^[a-z0-9_]+$`)
  so multiple schematics on one page never collide in the DOM.
"""

from __future__ import annotations

import html
import math
import re
import textwrap
from typing import Any

SCHEMA_VERSION = "1.0"
ARCHETYPES = frozenset({
    "simple_flow",
    "plumbing_flow",
    "transmission_chain",
    "tension_scale",
    "regime_ladder",
    "causal_loop",
})
NODE_SHAPES = frozenset({"reservoir", "pipe", "gate", "gauge"})
SIMPLE_FLOW_SHAPES = NODE_SHAPES | frozenset({"card"})
STATES = frozenset({"normal", "drift", "deviation"})
POLARITIES = frozenset({"positive", "negative", "neutral"})
EDGE_WEIGHTS = frozenset({1, 2, 3})
ROUTINGS = frozenset({"orthogonal", "direct"})
VALID_MODES = frozenset({"desk", "web", "video"})
VALID_VARIANTS = frozenset({"desktop", "mobile"})

ID_RE = re.compile(r"^[a-z0-9_]+$")
CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_LIST_INDEX_RE = re.compile(r"^([A-Za-z0-9_]+)\[(\d+)\]$")

# Locked v2.1 accessible editorial palette on warm archival paper (#F7F3EC).
PAPER = "#F7F3EC"
SURFACE = "#EFE9DF"
RULE = "#D6CEC0"  # Decorative rules only (1.41:1); never sole UI border.
INK = "#1C1917"   # Body text and ALL text inside tinted SVG nodes (>13:1).

TONE_HEX: dict[str, str] = {
    "ink": "#1C1917",
    "teal": "#0F5C6E",
    "amber": "#765410",
    "terracotta": "#9E3E18",
    "muted": "#475569",
}
TONES = frozenset(TONE_HEX)

# Pre-blended 12% tone over #F7F3EC for deterministic contrast without opacity stacking.
def _blend_hex(fg: str, bg: str, alpha: float) -> str:
    fr, fg_c, fb = int(fg[1:3], 16), int(fg[3:5], 16), int(fg[5:7], 16)
    br, bg_c, bb = int(bg[1:3], 16), int(bg[3:5], 16), int(bg[5:7], 16)
    r = round(alpha * fr + (1.0 - alpha) * br)
    g = round(alpha * fg_c + (1.0 - alpha) * bg_c)
    b = round(alpha * fb + (1.0 - alpha) * bb)
    return f"#{r:02X}{g:02X}{b:02X}"


TONE_TINT: dict[str, str] = {k: _blend_hex(v, PAPER, 0.12) for k, v in TONE_HEX.items()}

# Locked v3.1 quiet modern-minimal palette for `simple_flow` (legacy `plumbing_flow` stays intact).
SF_CANVAS = "#FAFAF8"
SF_SURFACE = "#F3F2EF"
SF_CARD = "#FFFFFF"
SF_RULE = "#E2E0DB"  # Decorative only; never connectors/arrows.
SF_INK = "#1E2022"
SF_MUTED = "#5C6166"
SF_ACCENT = "#3D4F44"
SF_DEVIATION = "#8C3B2B"
SF_DEVIATION_TINT = "#F6ECE9"  # 8% rust tint on deviation cards ONLY.

SF_STATE_STYLE: dict[str, dict[str, str]] = {
    "normal": {
        "border": SF_ACCENT,
        "top_bar": SF_ACCENT,
        "card_bg": SF_CARD,
        "pill_bg": _blend_hex(SF_ACCENT, SF_CARD, 0.08),
        "pill_fg": SF_ACCENT,
        "value_fg": SF_INK,
        "icon": "●",
        "default_label": "Normal",
        "dot_fill": SF_ACCENT,
    },
    "drift": {
        "border": SF_MUTED,
        "top_bar": SF_MUTED,
        "card_bg": SF_CARD,
        "pill_bg": SF_SURFACE,
        "pill_fg": SF_MUTED,
        "value_fg": SF_INK,
        "icon": "◐",
        "default_label": "Mild drift",
        "dot_fill": SF_MUTED,
    },
    "deviation": {
        "border": SF_DEVIATION,
        "top_bar": SF_DEVIATION,
        "card_bg": SF_DEVIATION_TINT,
        "pill_bg": _blend_hex(SF_DEVIATION, SF_CARD, 0.14),
        "pill_fg": SF_DEVIATION,
        "value_fg": SF_DEVIATION,
        "icon": "▲",
        "default_label": "Deviation",
        "dot_fill": SF_DEVIATION,
    },
}
_STATE_ICONS = frozenset({"●", "◐", "▲", "◆", "○", "■"})
_CARD_PREFIX_RE = re.compile(r"^(\d{2}\s*·\s*)(.+)$")

# Non-color encoding: luminance pairs (#9E3E18 vs #765410 = 1.04:1, vs #0F5C6E = 1.14:1)
# are nearly indistinguishable in grayscale, so every tone pairs with dash + glyph.
TONE_DASH: dict[str, str] = {
    "ink": "",
    "teal": "",
    "amber": "6,3",
    "terracotta": "2.5,2.5",
    "muted": "9,3,2,3",
}
TONE_GLYPH: dict[str, str] = {
    "ink": "■",
    "teal": "▲",
    "amber": "◆",
    "terracotta": "●",
    "muted": "○",
}

POLARITY_STYLE: dict[str, dict[str, str]] = {
    "positive": {"color": TONE_HEX["teal"], "dash": "", "symbol": "(+)"},
    "negative": {"color": TONE_HEX["terracotta"], "dash": "6,3", "symbol": "(−)"},
    "neutral": {"color": TONE_HEX["muted"], "dash": "2.5,3", "symbol": "(·)"},
}

EDGE_STROKE_WIDTH: dict[int, float] = {1: 1.5, 2: 2.4, 3: 3.4}

VALUE_FORMATS = frozenset({
    "raw",
    "t_usd",
    "b_usd",
    "b_usd_signed",
    "m_to_t_usd",
    "m_to_b_usd_signed",
    "pct_2",
    "pct_1",
    "pct_2_signed",
    "rate_pct",
    "bp",
    "bp_signed",
    "disp_pctile",
})


def _esc(val: Any) -> str:
    return html.escape(str(val), quote=True)


def _clean_text(val: Any) -> str:
    return re.sub(r"\s+", " ", CONTROL_CHARS.sub(" ", str(val))).strip()


def _wrap_text(text: str, max_chars: int, max_lines: int | None = None) -> list[str]:
    cleaned = _clean_text(text)
    if not cleaned:
        return []
    width = max(6, int(max_chars))
    lines = textwrap.wrap(
        cleaned,
        width=width,
        break_long_words=True,
        break_on_hyphens=True,
    )
    if max_lines is not None and len(lines) > max_lines:
        kept = lines[:max_lines]
        tail = kept[-1]
        if len(tail) >= width:
            kept[-1] = tail[: max(1, width - 1)].rstrip() + "…"
        else:
            kept[-1] = tail.rstrip() + "…"
        return kept
    return lines


def resolve_snapshot_key(snapshot: dict[str, Any] | None, key: str) -> tuple[bool, Any]:
    """Resolve dot/index paths (e.g. `liquidity.signals[0].scored_bp`, `instruments.ust10.last`)."""
    if not isinstance(snapshot, dict) or not isinstance(key, str) or not key.strip():
        return False, None
    raw_key = key.strip()
    if raw_key.startswith("planned:"):
        raw_key = raw_key[len("planned:"):].strip()
    parts = [p for p in raw_key.split(".") if p]
    if not parts:
        return False, None

    cur: Any = snapshot
    for idx, part in enumerate(parts):
        # Support list-of-dicts lookup for `instruments.<key>.<field>` and `positioning.<key>.<field>`.
        if idx == 1 and parts[0] in ("instruments", "positioning") and isinstance(cur, list):
            match = next((r for r in cur if isinstance(r, dict) and r.get("key") == part), None)
            if match is None:
                return False, None
            cur = match
            continue
        m = _LIST_INDEX_RE.match(part)
        if m:
            field, pos = m.group(1), int(m.group(2))
            if not isinstance(cur, dict) or field not in cur:
                return False, None
            arr = cur[field]
            if not isinstance(arr, list) or pos >= len(arr):
                return False, None
            cur = arr[pos]
            continue
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return False, None
    return True, cur


def _format_bound_value(val: Any, fmt: str = "raw", prefix: str = "", suffix: str = "") -> str:
    if val is None or (isinstance(val, float) and math.isnan(val)):
        return "n/a"
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        num = float(val)
        if fmt == "t_usd":
            body = f"${num:.2f}T"
        elif fmt == "b_usd":
            body = f"${num:,.2f}B" if abs(num) < 10 else f"${num:,.0f}B"
        elif fmt == "b_usd_signed":
            body = f"{'+' if num >= 0 else '−'}${abs(num):,.0f}B"
        elif fmt == "m_to_t_usd":
            body = f"${num / 1e6:.2f}T"
        elif fmt == "m_to_b_usd_signed":
            b = num / 1e3
            body = f"{'+' if b >= 0 else '−'}${abs(b):,.0f}B"
        elif fmt == "pct_2":
            body = f"{num:.2f}%"
        elif fmt == "pct_1":
            body = f"{num:.1f}%"
        elif fmt == "pct_2_signed":
            sign = "+" if num >= 0 else "−"
            body = f"{sign}{abs(num):.2f}%"
        elif fmt == "rate_pct":
            body = f"{num:.2f}%"
        elif fmt == "bp":
            body = f"{num:.0f} bp" if float(num).is_integer() else f"{num:.1f} bp"
        elif fmt == "bp_signed":
            sign = "+" if num >= 0 else "−"
            body = f"{sign}{abs(num):.0f} bp" if float(num).is_integer() else f"{sign}{abs(num):.1f} bp"
        elif fmt == "disp_pctile":
            body = f"p{round(num)}"
        else:
            body = f"{num:g}"
    else:
        body = str(val)
    return f"{prefix}{body}{suffix}"


def _node_value_text(node: dict[str, Any], snapshot: dict[str, Any] | None) -> str:
    """Return escaped-ready formatted numeric string strictly from bound snapshot key (or verified value)."""
    key = node.get("value_snapshot_key")
    if isinstance(key, str) and key.strip() and snapshot is not None:
        ok, raw = resolve_snapshot_key(snapshot, key)
        if ok and raw is not None:
            return _format_bound_value(
                raw,
                fmt=str(node.get("value_format") or "raw"),
                prefix=str(node.get("value_prefix") or ""),
                suffix=str(node.get("value_suffix") or ""),
            )
    if isinstance(node.get("value_display"), str) and node["value_display"].strip():
        return _clean_text(node["value_display"])
    if "value" in node and node["value"] is not None:
        return _clean_text(node["value"])
    return ""


def _has_intermediate_node(a: dict[str, Any], b: dict[str, Any], nodes: list[dict[str, Any]]) -> bool:
    """Return True if another node sits directly between `a` and `b` on the same row or column."""
    ca, ra = a.get("column"), a.get("row")
    cb, rb = b.get("column"), b.get("row")
    if not all(isinstance(x, int) and not isinstance(x, bool) for x in (ca, ra, cb, rb)):
        return False
    if ra == rb and abs(ca - cb) > 1:
        lo, hi = min(ca, cb), max(ca, cb)
        return any(
            n.get("id") not in (a.get("id"), b.get("id"))
            and n.get("row") == ra
            and isinstance(n.get("column"), int)
            and lo < n["column"] < hi
            for n in nodes
        )
    if ca == cb and abs(ra - rb) > 1:
        lo, hi = min(ra, rb), max(ra, rb)
        return any(
            n.get("id") not in (a.get("id"), b.get("id"))
            and n.get("column") == ca
            and isinstance(n.get("row"), int)
            and lo < n["row"] < hi
            for n in nodes
        )
    return False


def iter_text_fields(schematic: dict[str, Any]) -> list[tuple[str, str]]:
    """Yield `(field_path, text)` pairs for compliance/anti-slop sweeps across schematic copy."""
    if not isinstance(schematic, dict):
        return []
    out: list[tuple[str, str]] = []
    for key in ("alt", "aria_label", "caption", "source_note"):
        val = schematic.get(key)
        if isinstance(val, str) and val:
            out.append((key, val))
    for i, node in enumerate(schematic.get("nodes") or []):
        if not isinstance(node, dict):
            continue
        for key in ("label", "sublabel", "value", "value_display", "mechanism", "status_label"):
            val = node.get(key)
            if isinstance(val, str) and val:
                out.append((f"nodes[{i}].{key}", val))
    for i, edge in enumerate(schematic.get("edges") or []):
        if not isinstance(edge, dict):
            continue
        val = edge.get("label")
        if isinstance(val, str) and val:
            out.append((f"edges[{i}].label", val))
    for i, step in enumerate(schematic.get("steps") or []):
        if not isinstance(step, dict):
            continue
        val = step.get("cue_phrase")
        if isinstance(val, str) and val:
            out.append((f"steps[{i}].cue_phrase", val))
    return out


# ---------------- validation ----------------
def validate(
    schematic: dict[str, Any],
    snapshot: dict[str, Any] | None = None,
    *,
    mode: str = "desk",
    beats: list[dict[str, Any]] | None = None,
    cited_values: list[dict[str, Any]] | None = None,
) -> tuple[list[str], list[str]]:
    """Validate a `desk_schematic` v1.0 dict. Returns `(errors, warnings)`."""
    errors: list[str] = []
    warnings: list[str] = []

    if mode not in VALID_MODES:
        errors.append(f"invalid mode {mode!r}; expected one of {sorted(VALID_MODES)}")
    if not isinstance(schematic, dict):
        return ["desk_schematic must be a JSON object"], warnings

    if schematic.get("schema_version") != SCHEMA_VERSION:
        errors.append(f"schema_version must be {SCHEMA_VERSION!r} (got {schematic.get('schema_version')!r})")

    sid = schematic.get("id")
    if not isinstance(sid, str) or not ID_RE.match(sid) or len(sid) > 64:
        errors.append(f"id must match ^[a-z0-9_]+$ (max 64 chars), got {sid!r}")

    archetype = schematic.get("archetype")
    if archetype not in ARCHETYPES:
        errors.append(f"archetype must be one of {sorted(ARCHETYPES)}, got {archetype!r}")

    for field in ("alt", "aria_label", "caption", "source_note"):
        val = schematic.get(field)
        if not isinstance(val, str) or not val.strip():
            errors.append(f"{field} is required and must be a non-empty string")
        elif CONTROL_CHARS.search(val):
            errors.append(f"{field} contains forbidden control characters")

    grid = schematic.get("grid")
    cols = rows = 0
    if not isinstance(grid, dict):
        errors.append("grid must be an object with integer 'cols' and 'rows'")
    else:
        raw_cols, raw_rows = grid.get("cols"), grid.get("rows")
        if isinstance(raw_cols, bool) or not isinstance(raw_cols, int) or not 1 <= raw_cols <= 8:
            errors.append(f"grid.cols must be an int in 1..8, got {raw_cols!r}")
        else:
            cols = raw_cols
        if isinstance(raw_rows, bool) or not isinstance(raw_rows, int) or not 1 <= raw_rows <= 6:
            errors.append(f"grid.rows must be an int in 1..6, got {raw_rows!r}")
        else:
            rows = raw_rows

    cited_strings: set[str] = set()
    if cited_values:
        for cv in cited_values:
            if isinstance(cv, dict) and cv.get("value") is not None:
                cited_strings.add(_clean_text(cv["value"]))

    raw_nodes = schematic.get("nodes")
    if not isinstance(raw_nodes, list) or not raw_nodes:
        errors.append("nodes must be a non-empty list")
        raw_nodes = []

    nodes_by_id: dict[str, dict[str, Any]] = {}
    used_cells: dict[tuple[int, int], str] = {}
    valid_nodes: list[dict[str, Any]] = []

    is_simple_flow = (archetype == "simple_flow")
    if is_simple_flow and rows and rows != 1:
        errors.append(f"simple_flow requires grid.rows == 1, got {rows}")
    for idx, node in enumerate(raw_nodes):
        if not isinstance(node, dict):
            errors.append(f"nodes[{idx}] must be an object")
            continue
        nid = node.get("id")
        tag = f"node {nid!r}" if isinstance(nid, str) and nid else f"nodes[{idx}]"
        if not isinstance(nid, str) or not ID_RE.match(nid) or len(nid) > 48:
            errors.append(f"{tag}: id must match ^[a-z0-9_]+$ (max 48 chars)")
        elif nid in nodes_by_id:
            errors.append(f"{tag}: duplicate node id")
        else:
            nodes_by_id[nid] = node
            valid_nodes.append(node)

        shape = node.get("shape")
        if is_simple_flow:
            if shape is not None and shape not in SIMPLE_FLOW_SHAPES:
                errors.append(f"{tag}: shape must be one of {sorted(SIMPLE_FLOW_SHAPES)}, got {shape!r}")
        elif shape not in NODE_SHAPES:
            errors.append(f"{tag}: shape must be one of {sorted(NODE_SHAPES)}, got {shape!r}")

        state = node.get("state")
        if state is not None and state not in STATES:
            errors.append(f"{tag}: state must be one of {sorted(STATES)}, got {state!r}")

        tone = node.get("tone")
        if is_simple_flow and tone is None and state in STATES:
            pass
        elif tone not in TONES:
            errors.append(f"{tag}: tone must be one of {sorted(TONES)}, got {tone!r}")

        mech = node.get("mechanism")
        if mech is not None:
            if not isinstance(mech, str):
                errors.append(f"{tag}: mechanism must be a string when present")
            elif CONTROL_CHARS.search(mech):
                errors.append(f"{tag}: mechanism contains forbidden control characters")
            elif len(_clean_text(mech)) > 120:
                errors.append(f"{tag}: mechanism length {len(_clean_text(mech))} exceeds 120 chars")

        status_label = node.get("status_label")
        if status_label is not None:
            if not isinstance(status_label, str):
                errors.append(f"{tag}: status_label must be a string when present")
            elif CONTROL_CHARS.search(status_label):
                errors.append(f"{tag}: status_label contains forbidden control characters")
            elif len(_clean_text(status_label)) > 40:
                errors.append(f"{tag}: status_label length {len(_clean_text(status_label))} exceeds 40 chars")

        col, row = node.get("column"), node.get("row")
        col_ok = not isinstance(col, bool) and isinstance(col, int)
        row_ok = not isinstance(row, bool) and isinstance(row, int)
        if not col_ok or (cols and not 0 <= col < cols):
            errors.append(f"{tag}: column {col!r} out of bounds for grid.cols={cols}")
        if not row_ok or (rows and not 0 <= row < rows):
            errors.append(f"{tag}: row {row!r} out of bounds for grid.rows={rows}")
        if col_ok and row_ok and cols and rows and 0 <= col < cols and 0 <= row < rows:
            cell = (col, row)
            if cell in used_cells:
                errors.append(f"{tag}: duplicate grid cell ({col}, {row}) already used by {used_cells[cell]!r}")
            else:
                used_cells[cell] = str(nid)

        default_mc = 24 if is_simple_flow else 16
        default_mct = 64 if is_simple_flow else 48
        max_chars = node.get("max_chars", default_mc)
        max_chars_total = node.get("max_chars_total", default_mct)
        max_lines = node.get("max_lines", 3)
        if isinstance(max_chars, bool) or not isinstance(max_chars, int) or not 6 <= max_chars <= 40:
            errors.append(f"{tag}: max_chars must be an int in 6..40, got {max_chars!r}")
            max_chars = default_mc
        if isinstance(max_chars_total, bool) or not isinstance(max_chars_total, int) or not max_chars <= max_chars_total <= 120:
            errors.append(f"{tag}: max_chars_total must be an int in {max_chars}..120, got {max_chars_total!r}")
            max_chars_total = max(max_chars, default_mct)
        if isinstance(max_lines, bool) or not isinstance(max_lines, int) or not 1 <= max_lines <= 5:
            errors.append(f"{tag}: max_lines must be an int in 1..5, got {max_lines!r}")
            max_lines = 3

        label = node.get("label")
        if not isinstance(label, str) or not label.strip():
            errors.append(f"{tag}: label is required and must be a non-empty string")
        else:
            if CONTROL_CHARS.search(label):
                errors.append(f"{tag}: label contains forbidden control characters")
            cl = _clean_text(label)
            if len(cl) > max_chars_total:
                errors.append(f"{tag}: label length {len(cl)} exceeds max_chars_total={max_chars_total}")
            wrapped = _wrap_text(cl, max_chars)
            if len(wrapped) > max_lines:
                errors.append(f"{tag}: label wraps to {len(wrapped)} lines (exceeds max_lines={max_lines})")

        sublabel = node.get("sublabel")
        if sublabel is not None:
            if not isinstance(sublabel, str):
                errors.append(f"{tag}: sublabel must be a string when present")
            elif sublabel.strip():
                if CONTROL_CHARS.search(sublabel):
                    errors.append(f"{tag}: sublabel contains forbidden control characters")
                cs = _clean_text(sublabel)
                if len(cs) > max_chars_total:
                    errors.append(f"{tag}: sublabel length {len(cs)} exceeds max_chars_total={max_chars_total}")
                sub_wrap_w = max(max_chars, 24) if is_simple_flow else max(max_chars, 20)
                sub_wrapped = _wrap_text(cs, sub_wrap_w)
                if len(sub_wrapped) > max_lines:
                    errors.append(f"{tag}: sublabel wraps to {len(sub_wrapped)} lines (exceeds max_lines={max_lines})")

        # Anti-hallucination number binding.
        val_key = node.get("value_snapshot_key")
        val_disp = node.get("value_display")
        if val_disp is not None:
            if not isinstance(val_disp, str):
                errors.append(f"{tag}: value_display must be a string when present")
            elif CONTROL_CHARS.search(val_disp):
                errors.append(f"{tag}: value_display contains forbidden control characters")
            elif not val_key and val_disp.strip():
                vd_str = _clean_text(val_disp)
                if not cited_strings or vd_str not in cited_strings:
                    errors.append(
                        f"{tag}: unbound 'value_display' ({vd_str!r}) is forbidden; bind via value_snapshot_key "
                        "or match a verified cited_values[] entry"
                    )
        if "value" in node and node["value"] is not None:
            val_str = _clean_text(node["value"])
            if not cited_strings or val_str not in cited_strings:
                errors.append(
                    f"{tag}: free-text 'value' ({val_str!r}) is forbidden; bind via value_snapshot_key "
                    "or match a verified cited_values[] entry"
                )
        if val_key is not None:
            if not isinstance(val_key, str) or not val_key.strip():
                errors.append(f"{tag}: value_snapshot_key must be a non-empty string")
            else:
                vkey = val_key.strip()
                is_planned = vkey.startswith("planned:")
                if snapshot is not None:
                    ok, resolved = resolve_snapshot_key(snapshot, vkey)
                    if is_planned:
                        if ok and resolved is not None:
                            warnings.append(f"{tag}: planned key {vkey!r} exists in snapshot; drop 'planned:' prefix")
                        else:
                            warnings.append(f"{tag}: planned key {vkey!r} not yet exported in snapshot")
                    elif not ok or resolved is None:
                        errors.append(f"{tag}: value_snapshot_key {vkey!r} not found or null in snapshot")
                elif is_planned:
                    warnings.append(f"{tag}: uses planned key {vkey!r}")

        vfmt = node.get("value_format")
        if vfmt is not None and vfmt not in VALUE_FORMATS:
            errors.append(f"{tag}: value_format must be one of {sorted(VALUE_FORMATS)}, got {vfmt!r}")

    raw_edges = schematic.get("edges")
    if not isinstance(raw_edges, list):
        errors.append("edges must be a list")
        raw_edges = []

    edges_by_id: dict[str, dict[str, Any]] = {}
    for idx, edge in enumerate(raw_edges):
        if not isinstance(edge, dict):
            errors.append(f"edges[{idx}] must be an object")
            continue
        eid = edge.get("id")
        tag = f"edge {eid!r}" if isinstance(eid, str) and eid else f"edges[{idx}]"
        if not isinstance(eid, str) or not ID_RE.match(eid) or len(eid) > 48:
            errors.append(f"{tag}: id must match ^[a-z0-9_]+$ (max 48 chars)")
        elif eid in edges_by_id:
            errors.append(f"{tag}: duplicate edge id")
        else:
            edges_by_id[eid] = edge

        if "highlight_step" in edge:
            errors.append(f"{tag}: highlight_step is deprecated; declare highlights only in steps[]")

        src, dst = edge.get("from"), edge.get("to")
        if src not in nodes_by_id:
            errors.append(f"{tag}: 'from' node {src!r} does not exist")
        if dst not in nodes_by_id:
            errors.append(f"{tag}: 'to' node {dst!r} does not exist")
        if isinstance(src, str) and src == dst:
            errors.append(f"{tag}: self-loop forbidden ({src!r} -> {dst!r})")

        pol = edge.get("polarity")
        if pol not in POLARITIES:
            errors.append(f"{tag}: polarity must be one of {sorted(POLARITIES)}, got {pol!r}")

        wt = edge.get("weight")
        if isinstance(wt, bool) or not isinstance(wt, int) or wt not in EDGE_WEIGHTS:
            errors.append(f"{tag}: weight must be an int in {{1, 2, 3}}, got {wt!r}")

        routing = edge.get("routing", "orthogonal")
        if routing not in ROUTINGS:
            errors.append(f"{tag}: routing must be one of {sorted(ROUTINGS)}, got {routing!r}")

        if src in nodes_by_id and dst in nodes_by_id:
            if _has_intermediate_node(nodes_by_id[src], nodes_by_id[dst], valid_nodes):
                if routing != "orthogonal":
                    errors.append(
                        f"{tag}: skip-cell edge ({src!r} -> {dst!r}) crosses an intermediate node; "
                        "routing must be 'orthogonal'"
                    )

        elab = edge.get("label")
        if elab is not None:
            if not isinstance(elab, str):
                errors.append(f"{tag}: label must be a string when present")
            else:
                if CONTROL_CHARS.search(elab):
                    errors.append(f"{tag}: label contains forbidden control characters")
                if len(_clean_text(elab)) > 32:
                    errors.append(f"{tag}: label exceeds 32 chars ({len(_clean_text(elab))})")

    if is_simple_flow and raw_edges:
        ordered_nodes = sorted(
            (
                n for n in valid_nodes
                if isinstance(n.get("column"), int) and not isinstance(n.get("column"), bool)
                and isinstance(n.get("row"), int) and not isinstance(n.get("row"), bool)
            ),
            key=lambda n: (int(n["row"]), int(n["column"])),
        )
        expected_pairs = {
            (str(ordered_nodes[i]["id"]), str(ordered_nodes[i + 1]["id"]))
            for i in range(len(ordered_nodes) - 1)
        }
        seen_pairs: set[tuple[str, str]] = set()
        for idx, edge in enumerate(raw_edges):
            if not isinstance(edge, dict):
                continue
            eid = edge.get("id")
            tag = f"edge {eid!r}" if isinstance(eid, str) and eid else f"edges[{idx}]"
            src, dst = edge.get("from"), edge.get("to")
            if src in nodes_by_id and dst in nodes_by_id:
                pair = (str(src), str(dst))
                if pair not in expected_pairs:
                    errors.append(
                        f"{tag}: simple_flow edges must form a linear nodes[i] -> nodes[i+1] chain "
                        f"(got {src!r} -> {dst!r})"
                    )
                elif pair in seen_pairs:
                    errors.append(f"{tag}: duplicate simple_flow edge {src!r} -> {dst!r}")
                else:
                    seen_pairs.add(pair)
            elab = edge.get("label")
            if isinstance(elab, str) and elab.strip():
                warnings.append(f"{tag}: edge.label is not rendered in simple_flow")

    raw_steps = schematic.get("steps")
    step_ids: set[str] = set()
    if raw_steps is None:
        if mode == "video":
            errors.append("steps[] is required when mode='video'")
    elif not isinstance(raw_steps, list):
        errors.append("steps must be a list when present")
    else:
        if mode == "video" and not raw_steps:
            errors.append("steps[] must be non-empty when mode='video'")
        for idx, step in enumerate(raw_steps):
            if not isinstance(step, dict):
                errors.append(f"steps[{idx}] must be an object")
                continue
            stid = step.get("step_id")
            tag = f"step {stid!r}" if isinstance(stid, str) and stid else f"steps[{idx}]"
            if not isinstance(stid, str) or not ID_RE.match(stid) or len(stid) > 48:
                errors.append(f"{tag}: step_id must match ^[a-z0-9_]+$ (max 48 chars)")
            elif stid in step_ids:
                errors.append(f"{tag}: duplicate step_id")
            else:
                step_ids.add(stid)

            hn = step.get("highlight_nodes") or []
            if not isinstance(hn, list):
                errors.append(f"{tag}: highlight_nodes must be a list")
            else:
                for nid in hn:
                    if nid not in nodes_by_id:
                        errors.append(f"{tag}: highlight_nodes references unknown node {nid!r}")

            he = step.get("highlight_edges") or []
            if not isinstance(he, list):
                errors.append(f"{tag}: highlight_edges must be a list")
            else:
                for eid in he:
                    if eid not in edges_by_id:
                        errors.append(f"{tag}: highlight_edges references unknown edge {eid!r}")

            cue = step.get("cue_phrase")
            if cue is not None and (not isinstance(cue, str) or CONTROL_CHARS.search(cue)):
                errors.append(f"{tag}: cue_phrase must be a plain string")

    if beats is not None:
        if not isinstance(beats, list):
            errors.append("beats must be a list when provided")
        else:
            for idx, beat in enumerate(beats):
                if not isinstance(beat, dict):
                    continue
                bstep = beat.get("schematic_step")
                if bstep is not None and bstep not in step_ids:
                    bid = beat.get("id", f"beats[{idx}]")
                    errors.append(f"beat {bid!r}: schematic_step {bstep!r} not found in steps[]")

    return errors, warnings


# ---------------- SVG shape helpers ----------------
def _shape_path(shape: str, x: float, y: float, w: float, h: float, stroke: str, fill: str, dash: str) -> str:
    dash_attr = f' stroke-dasharray="{dash}"' if dash else ""
    stroke_attrs = f'stroke="{stroke}" stroke-width="1.8" fill="{fill}"{dash_attr}'
    if shape == "reservoir":
        # Open-top architectural tank with subtle waterline rule inside.
        water_y = y + h * 0.72
        return (
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="2" fill="{fill}" stroke="none"/>'
            f'<path d="M {x:.1f} {y + 6:.1f} L {x:.1f} {y + h:.1f} L {x + w:.1f} {y + h:.1f} L {x + w:.1f} {y + 6:.1f}" '
            f'fill="none" stroke="{stroke}" stroke-width="2.1"{dash_attr}/>'
            f'<line x1="{x + 6:.1f}" y1="{y:.1f}" x2="{x + w - 6:.1f}" y2="{y:.1f}" '
            f'stroke="{stroke}" stroke-width="0.9" stroke-dasharray="3,3" opacity="0.55"/>'
            f'<line x1="{x + 10:.1f}" y1="{water_y:.1f}" x2="{x + w - 10:.1f}" y2="{water_y:.1f}" '
            f'stroke="{stroke}" stroke-width="1.0" opacity="0.32"/>'
        )
    if shape == "pipe":
        rx = min(18.0, h * 0.34)
        return (
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="{rx:.1f}" {stroke_attrs}/>'
            f'<line x1="{x + 10:.1f}" y1="{y + 5:.1f}" x2="{x + 10:.1f}" y2="{y + h - 5:.1f}" '
            f'stroke="{stroke}" stroke-width="1.0" opacity="0.35"/>'
            f'<line x1="{x + w - 10:.1f}" y1="{y + 5:.1f}" x2="{x + w - 10:.1f}" y2="{y + h - 5:.1f}" '
            f'stroke="{stroke}" stroke-width="1.0" opacity="0.35"/>'
        )
    if shape == "gate":
        # Chamfered octagonal valve/corridor gate with inner frame rule.
        ch = 11.0
        pts = (
            f"{x + ch:.1f},{y:.1f} {x + w - ch:.1f},{y:.1f} {x + w:.1f},{y + ch:.1f} "
            f"{x + w:.1f},{y + h - ch:.1f} {x + w - ch:.1f},{y + h:.1f} {x + ch:.1f},{y + h:.1f} "
            f"{x:.1f},{y + h - ch:.1f} {x:.1f},{y + ch:.1f}"
        )
        return (
            f'<polygon points="{pts}" {stroke_attrs}/>'
            f'<line x1="{x + 12:.1f}" y1="{y + 4:.1f}" x2="{x + w - 12:.1f}" y2="{y + 4:.1f}" '
            f'stroke="{stroke}" stroke-width="0.9" opacity="0.4"/>'
        )
    # "gauge": clean square frame with notched threshold header bar + tick marks.
    bar_h = 8.0
    ticks = "".join(
        f'<line x1="{x + 18 + i * ((w - 36) / 4):.1f}" y1="{y + 2:.1f}" '
        f'x2="{x + 18 + i * ((w - 36) / 4):.1f}" y2="{y + bar_h:.1f}" '
        f'stroke="{PAPER}" stroke-width="1.1"/>'
        for i in range(5)
    )
    return (
        f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="4" {stroke_attrs}/>'
        f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{bar_h:.1f}" rx="2" fill="{stroke}" opacity="0.88"/>'
        f'{ticks}'
    )


def _node_layout_metrics(node: dict[str, Any], snapshot: dict[str, Any] | None, *, default_w: float) -> dict[str, Any]:
    max_chars = int(node.get("max_chars", 16))
    max_lines = int(node.get("max_lines", 3))
    label_lines = _wrap_text(str(node.get("label") or ""), max_chars, max_lines)
    val_text = _node_value_text(node, snapshot)
    sub_raw = node.get("sublabel")
    sub_lines = _wrap_text(str(sub_raw), max(max_chars + 4, 20), max_lines) if isinstance(sub_raw, str) and sub_raw.strip() else []

    top_pad = 19.0 if node.get("shape") == "gauge" else 14.0
    bottom_pad = 12.0
    label_h = len(label_lines) * 16.0
    val_h = 22.0 if val_text else 0.0
    sub_h = (len(sub_lines) * 13.5 + 4.0) if sub_lines else 0.0
    h = max(72.0, top_pad + label_h + val_h + sub_h + bottom_pad)
    return {
        "w": default_w,
        "h": h,
        "top_pad": top_pad,
        "label_lines": label_lines,
        "val_text": val_text,
        "sub_lines": sub_lines,
    }


def _render_node_text(
    node: dict[str, Any],
    metrics: dict[str, Any],
    x: float,
    y: float,
    *,
    tone_color: str,
    glyph: str,
) -> str:
    w = metrics["w"]
    cx = x + w / 2.0
    parts: list[str] = []
    # Small top-right non-color semantic glyph (color-blind / print distinction).
    parts.append(
        f'<text x="{x + w - 10:.1f}" y="{y + (19.0 if node.get("shape") == "gauge" else 14.0):.1f}" '
        f'text-anchor="end" font-family="Lato, system-ui, sans-serif" font-size="9.5" '
        f'fill="{tone_color}" aria-hidden="true">{_esc(glyph)}</text>'
    )
    cursor_y = y + metrics["top_pad"] + 11.5
    label_lines = metrics["label_lines"]
    if label_lines:
        tspans = []
        for i, line in enumerate(label_lines):
            dy = "0" if i == 0 else "1.15em"
            tspans.append(f'<tspan x="{cx:.1f}" dy="{dy}">{_esc(line)}</tspan>')
        parts.append(
            f'<text x="{cx:.1f}" y="{cursor_y:.1f}" text-anchor="middle" '
            f'font-family="Lato, system-ui, sans-serif" font-size="13" font-weight="700" '
            f'fill="{INK}">{"".join(tspans)}</text>'
        )
        cursor_y += (len(label_lines) - 1) * 15.0 + 17.5

    val_text = metrics["val_text"]
    if val_text:
        parts.append(
            f'<text x="{cx:.1f}" y="{cursor_y + 2.0:.1f}" text-anchor="middle" '
            f'font-family="Lato, system-ui, sans-serif" font-size="15" font-weight="700" '
            f'font-variant-numeric="tabular-nums" fill="{INK}">{_esc(val_text)}</text>'
        )
        cursor_y += 19.0

    sub_lines = metrics["sub_lines"]
    if sub_lines:
        tspans = []
        for i, line in enumerate(sub_lines):
            dy = "0" if i == 0 else "1.15em"
            tspans.append(f'<tspan x="{cx:.1f}" dy="{dy}">{_esc(line)}</tspan>')
        parts.append(
            f'<text x="{cx:.1f}" y="{cursor_y + 1.0:.1f}" text-anchor="middle" '
            f'font-family="Lato, system-ui, sans-serif" font-size="10.8" font-weight="400" '
            f'fill="{TONE_HEX["muted"]}">{"".join(tspans)}</text>'
        )
    return "".join(parts)


def _defs_markup(prefix: str) -> str:
    # Distinct marker geometry per polarity for non-color legibility.
    return (
        "<defs>"
        f'<marker id="{prefix}_arr_positive" viewBox="0 0 10 10" refX="8.5" refY="5" '
        f'markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
        f'<path d="M 1 1.5 L 9 5 L 1 8.5 Z" fill="{POLARITY_STYLE["positive"]["color"]}"/>'
        "</marker>"
        f'<marker id="{prefix}_arr_negative" viewBox="0 0 10 10" refX="8.5" refY="5" '
        f'markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
        f'<path d="M 1 1.5 L 8.5 5 L 1 8.5 Z" fill="{PAPER}" stroke="{POLARITY_STYLE["negative"]["color"]}" stroke-width="1.5"/>'
        "</marker>"
        f'<marker id="{prefix}_arr_neutral" viewBox="0 0 10 10" refX="8.5" refY="5" '
        f'markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
        f'<path d="M 1.5 2 L 8.5 5 L 1.5 8" fill="none" stroke="{POLARITY_STYLE["neutral"]["color"]}" stroke-width="1.6"/>'
        "</marker>"
        "</defs>"
    )


def _render_desktop_svg(schematic: dict[str, Any], snapshot: dict[str, Any] | None) -> str:
    sid = str(schematic["id"])
    prefix = sid
    grid = schematic["grid"]
    cols, rows = int(grid["cols"]), int(grid["rows"])
    nodes = [n for n in schematic.get("nodes", []) if isinstance(n, dict)]
    edges = [e for e in schematic.get("edges", []) if isinstance(e, dict)]

    node_w = 200.0
    col_gap = 64.0
    row_gap = 58.0
    pad_x = 36.0
    pad_top = 48.0   # Room for orthogonal skip-bus above row 0.
    pad_bottom = 52.0  # Room for skip-bus below last row + legend.

    # Compute dynamic row heights from wrapped labels so no node overflows vertically.
    metrics_by_id: dict[str, dict[str, Any]] = {}
    row_heights = [76.0] * rows
    for n in nodes:
        nid = str(n["id"])
        m = _node_layout_metrics(n, snapshot, default_w=node_w)
        metrics_by_id[nid] = m
        r = int(n["row"])
        if 0 <= r < rows:
            row_heights[r] = max(row_heights[r], m["h"])

    col_x = [pad_x + c * (node_w + col_gap) for c in range(cols)]
    row_y: list[float] = []
    cy_acc = pad_top
    for r in range(rows):
        row_y.append(cy_acc)
        cy_acc += row_heights[r] + (row_gap if r < rows - 1 else 0.0)

    svg_w = pad_x * 2 + cols * node_w + max(0, cols - 1) * col_gap
    legend_h = 26.0
    svg_h = cy_acc + pad_bottom + legend_h

    # Place node bounding boxes centered vertically within their row slot.
    boxes: dict[str, tuple[float, float, float, float]] = {}
    nodes_by_id: dict[str, dict[str, Any]] = {}
    for n in nodes:
        nid = str(n["id"])
        c, r = int(n["column"]), int(n["row"])
        m = metrics_by_id[nid]
        nx = col_x[c]
        ny = row_y[r] + (row_heights[r] - m["h"]) / 2.0
        boxes[nid] = (nx, ny, m["w"], m["h"])
        nodes_by_id[nid] = n

    # Render edges first (behind nodes) with orthogonal skip-cell bus routing.
    edge_parts: list[str] = []
    skip_idx = 0
    for edge in edges:
        src_id, dst_id = str(edge["from"]), str(edge["to"])
        if src_id not in boxes or dst_id not in boxes:
            continue
        src_n, dst_n = nodes_by_id[src_id], nodes_by_id[dst_id]
        sx, sy, sw, sh = boxes[src_id]
        dx, dy, dw, dh = boxes[dst_id]
        s_cx, s_cy = sx + sw / 2.0, sy + sh / 2.0
        d_cx, d_cy = dx + dw / 2.0, dy + dh / 2.0
        ca, ra = int(src_n["column"]), int(src_n["row"])
        cb, rb = int(dst_n["column"]), int(dst_n["row"])

        pol = str(edge.get("polarity") or "neutral")
        pstyle = POLARITY_STYLE.get(pol, POLARITY_STYLE["neutral"])
        wt = int(edge.get("weight") or 1)
        sw_px = EDGE_STROKE_WIDTH.get(wt, 1.5)
        dash_attr = f' stroke-dasharray="{pstyle["dash"]}"' if pstyle["dash"] else ""
        routing = str(edge.get("routing") or "orthogonal")
        is_skip = _has_intermediate_node(src_n, dst_n, nodes)

        if is_skip and ra == rb:
            # Orthogonal bus around intermediate node(s), alternating top/bottom lanes.
            above = (skip_idx % 2 == 0)
            lane = (skip_idx // 2) * 14.0
            skip_idx += 1
            if above:
                bus_y = row_y[ra] - 20.0 - lane
                start_y, end_y = sy, dy
            else:
                bus_y = row_y[ra] + row_heights[ra] + 20.0 + lane
                start_y, end_y = sy + sh, dy + dh
            d_path = (
                f"M {s_cx:.1f} {start_y:.1f} L {s_cx:.1f} {bus_y:.1f} "
                f"L {d_cx:.1f} {bus_y:.1f} L {d_cx:.1f} {end_y:.1f}"
            )
            lbl_x, lbl_y = (s_cx + d_cx) / 2.0, bus_y - 5.0 if above else bus_y + 13.0
        elif is_skip and ca == cb:
            side_x = sx + sw + 22.0 + (skip_idx % 2) * 14.0
            skip_idx += 1
            d_path = (
                f"M {sx + sw:.1f} {s_cy:.1f} L {side_x:.1f} {s_cy:.1f} "
                f"L {side_x:.1f} {d_cy:.1f} L {dx + dw:.1f} {d_cy:.1f}"
            )
            lbl_x, lbl_y = side_x + 6.0, (s_cy + d_cy) / 2.0
        elif routing == "direct" or ra == rb:
            if cb >= ca:
                x1, y1, x2, y2 = sx + sw, s_cy, dx, d_cy
            else:
                x1, y1, x2, y2 = sx, s_cy, dx + dw, d_cy
            d_path = f"M {x1:.1f} {y1:.1f} L {x2:.1f} {y2:.1f}"
            lbl_x, lbl_y = (x1 + x2) / 2.0, (y1 + y2) / 2.0 - 7.0
        elif ca == cb:
            if rb >= ra:
                x1, y1, x2, y2 = s_cx, sy + sh, d_cx, dy
            else:
                x1, y1, x2, y2 = s_cx, sy, d_cx, dy + dh
            d_path = f"M {x1:.1f} {y1:.1f} L {x2:.1f} {y2:.1f}"
            lbl_x, lbl_y = x1 + 8.0, (y1 + y2) / 2.0
        else:
            # Diagonal-grid orthogonal elbow through horizontal mid-gap.
            if cb > ca:
                x1, x2 = sx + sw, dx
                mid_x = (x1 + x2) / 2.0
            else:
                x1, x2 = sx, dx + dw
                mid_x = (x1 + x2) / 2.0
            d_path = (
                f"M {x1:.1f} {s_cy:.1f} L {mid_x:.1f} {s_cy:.1f} "
                f"L {mid_x:.1f} {d_cy:.1f} L {x2:.1f} {d_cy:.1f}"
            )
            lbl_x, lbl_y = mid_x, (s_cy + d_cy) / 2.0 - 5.0

        edge_parts.append(
            f'<g class="sch-edge" data-edge-id="{_esc(edge["id"])}">'
            f'<path d="{d_path}" fill="none" stroke="{pstyle["color"]}" stroke-width="{sw_px:.1f}"'
            f'{dash_attr} marker-end="url(#{prefix}_arr_{pol})"/>'
        )
        raw_elab = edge.get("label")
        if isinstance(raw_elab, str) and raw_elab.strip():
            lbl_txt = f"{pstyle['symbol']} {_clean_text(raw_elab)}"
            pill_w = max(48.0, len(lbl_txt) * 5.8 + 10.0)
            edge_parts.append(
                f'<rect x="{lbl_x - pill_w / 2:.1f}" y="{lbl_y - 9.5:.1f}" width="{pill_w:.1f}" height="14.5" '
                f'rx="3" fill="{PAPER}" stroke="{RULE}" stroke-width="0.7"/>'
                f'<text x="{lbl_x:.1f}" y="{lbl_y + 1.2:.1f}" text-anchor="middle" '
                f'font-family="Lato, system-ui, sans-serif" font-size="9.6" font-weight="400" '
                f'fill="{INK}">{_esc(lbl_txt)}</text>'
            )
        edge_parts.append("</g>")

    node_parts: list[str] = []
    for n in nodes:
        nid = str(n["id"])
        x, y, _, _ = boxes[nid]
        m = metrics_by_id[nid]
        tone = str(n.get("tone") or "muted")
        stroke = TONE_HEX.get(tone, TONE_HEX["muted"])
        fill = TONE_TINT.get(tone, TONE_TINT["muted"])
        dash = TONE_DASH.get(tone, "")
        glyph = TONE_GLYPH.get(tone, "○")
        node_parts.append(
            f'<g class="sch-node" data-node-id="{_esc(nid)}" data-shape="{_esc(n["shape"])}" data-tone="{_esc(tone)}">'
            f'{_shape_path(str(n["shape"]), x, y, m["w"], m["h"], stroke, fill, dash)}'
            f'{_render_node_text(n, m, x, y, tone_color=stroke, glyph=glyph)}'
            "</g>"
        )

    # Compact non-color polarity legend along the bottom baseline.
    leg_y = svg_h - 14.0
    legend = (
        f'<g class="sch-legend" font-family="Lato, system-ui, sans-serif" font-size="10" fill="{TONE_HEX["muted"]}">'
        f'<line x1="{pad_x:.1f}" y1="{leg_y - 3:.1f}" x2="{pad_x + 24:.1f}" y2="{leg_y - 3:.1f}" '
        f'stroke="{POLARITY_STYLE["positive"]["color"]}" stroke-width="2" marker-end="url(#{prefix}_arr_positive)"/>'
        f'<text x="{pad_x + 30:.1f}" y="{leg_y:.1f}">(+) adds / supports</text>'
        f'<line x1="{pad_x + 150:.1f}" y1="{leg_y - 3:.1f}" x2="{pad_x + 174:.1f}" y2="{leg_y - 3:.1f}" '
        f'stroke="{POLARITY_STYLE["negative"]["color"]}" stroke-width="2" stroke-dasharray="6,3" marker-end="url(#{prefix}_arr_negative)"/>'
        f'<text x="{pad_x + 180:.1f}" y="{leg_y:.1f}">(−) drains / caps</text>'
        f'<line x1="{pad_x + 292:.1f}" y1="{leg_y - 3:.1f}" x2="{pad_x + 316:.1f}" y2="{leg_y - 3:.1f}" '
        f'stroke="{POLARITY_STYLE["neutral"]["color"]}" stroke-width="1.8" stroke-dasharray="2.5,3" marker-end="url(#{prefix}_arr_neutral)"/>'
        f'<text x="{pad_x + 322:.1f}" y="{leg_y:.1f}">(·) reference / check</text>'
        "</g>"
    )

    title_id = f"{prefix}_title"
    desc_id = f"{prefix}_desc"
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {svg_w:.0f} {svg_h:.0f}" '
        f'width="100%" role="img" aria-labelledby="{_esc(title_id)} {_esc(desc_id)}" '
        f'class="desk-schematic-svg desk-schematic-svg--desktop">'
        f'<title id="{_esc(title_id)}">{_esc(schematic["aria_label"])}</title>'
        f'<desc id="{_esc(desc_id)}">{_esc(schematic["alt"])}</desc>'
        f'{_defs_markup(prefix)}'
        f'<rect x="0" y="0" width="{svg_w:.0f}" height="{svg_h:.0f}" fill="{PAPER}" stroke="{RULE}" stroke-width="1"/>'
        f'{"".join(edge_parts)}'
        f'{"".join(node_parts)}'
        f'{legend}'
        "</svg>"
    )


def _render_mobile_svg(schematic: dict[str, Any], snapshot: dict[str, Any] | None) -> str:
    """Stacked vertical SVG layout readable at 375px with zero horizontal scroll."""
    sid = str(schematic["id"])
    prefix = f"{sid}_mob"
    nodes = sorted(
        (n for n in schematic.get("nodes", []) if isinstance(n, dict)),
        key=lambda n: (int(n.get("column", 0)), int(n.get("row", 0))),
    )
    edges = [e for e in schematic.get("edges", []) if isinstance(e, dict)]
    label_by_id = {str(n["id"]): _clean_text(n.get("label") or n["id"]) for n in nodes}

    svg_w = 344.0
    pad_x = 18.0
    card_w = svg_w - 2 * pad_x
    gap_y = 26.0
    cur_y = 18.0

    cards: list[str] = []
    for i, n in enumerate(nodes):
        nid = str(n["id"])
        m = _node_layout_metrics(n, snapshot, default_w=card_w)
        tone = str(n.get("tone") or "muted")
        stroke = TONE_HEX.get(tone, TONE_HEX["muted"])
        fill = TONE_TINT.get(tone, TONE_TINT["muted"])
        dash = TONE_DASH.get(tone, "")
        glyph = TONE_GLYPH.get(tone, "○")
        cards.append(
            f'<g class="sch-node" data-node-id="{_esc(nid)}" data-shape="{_esc(n["shape"])}" data-tone="{_esc(tone)}">'
            f'{_shape_path(str(n["shape"]), pad_x, cur_y, card_w, m["h"], stroke, fill, dash)}'
            f'{_render_node_text(n, m, pad_x, cur_y, tone_color=stroke, glyph=glyph)}'
            "</g>"
        )
        cur_y += m["h"]
        if i < len(nodes) - 1:
            mid_x = svg_w / 2.0
            cards.append(
                f'<line x1="{mid_x:.1f}" y1="{cur_y + 2:.1f}" x2="{mid_x:.1f}" y2="{cur_y + gap_y - 3:.1f}" '
                f'stroke="{RULE}" stroke-width="1.5" stroke-dasharray="2,3"/>'
                f'<path d="M {mid_x - 3.5:.1f} {cur_y + gap_y - 7:.1f} L {mid_x:.1f} {cur_y + gap_y - 2:.1f} '
                f'L {mid_x + 3.5:.1f} {cur_y + gap_y - 7:.1f}" fill="none" stroke="{TONE_HEX["muted"]}" stroke-width="1.2"/>'
            )
            cur_y += gap_y

    # Compact flows index so every non-linear edge remains visible on mobile.
    if edges:
        cur_y += 14.0
        cards.append(
            f'<line x1="{pad_x:.1f}" y1="{cur_y:.1f}" x2="{svg_w - pad_x:.1f}" y2="{cur_y:.1f}" '
            f'stroke="{RULE}" stroke-width="1"/>'
        )
        cur_y += 18.0
        cards.append(
            f'<text x="{pad_x:.1f}" y="{cur_y:.1f}" font-family="Lato, system-ui, sans-serif" '
            f'font-size="10.5" font-weight="700" fill="{INK}">Links</text>'
        )
        cur_y += 14.0
        for edge in edges:
            pol = str(edge.get("polarity") or "neutral")
            pstyle = POLARITY_STYLE.get(pol, POLARITY_STYLE["neutral"])
            src_lbl = label_by_id.get(str(edge.get("from")), str(edge.get("from")))
            dst_lbl = label_by_id.get(str(edge.get("to")), str(edge.get("to")))
            elab = _clean_text(edge.get("label") or "")
            line_txt = f"{pstyle['symbol']} {src_lbl} → {dst_lbl}" + (f": {elab}" if elab else "")
            wrapped = _wrap_text(line_txt, 46, 2)
            tspans = "".join(
                f'<tspan x="{pad_x:.1f}" dy="{"0" if j == 0 else "1.2em"}">{_esc(ln)}</tspan>'
                for j, ln in enumerate(wrapped)
            )
            cards.append(
                f'<text x="{pad_x:.1f}" y="{cur_y:.1f}" font-family="Lato, system-ui, sans-serif" '
                f'font-size="10.2" fill="{pstyle["color"]}">{tspans}</text>'
            )
            cur_y += len(wrapped) * 13.0 + 4.0

    svg_h = cur_y + 14.0
    title_id = f"{prefix}_title"
    desc_id = f"{prefix}_desc"
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {svg_w:.0f} {svg_h:.0f}" '
        f'width="100%" role="img" aria-labelledby="{_esc(title_id)} {_esc(desc_id)}" '
        f'class="desk-schematic-svg desk-schematic-svg--mobile">'
        f'<title id="{_esc(title_id)}">{_esc(schematic["aria_label"])}</title>'
        f'<desc id="{_esc(desc_id)}">{_esc(schematic["alt"])}</desc>'
        f'{_defs_markup(prefix)}'
        f'<rect x="0" y="0" width="{svg_w:.0f}" height="{svg_h:.0f}" fill="{PAPER}" stroke="{RULE}" stroke-width="1"/>'
        f'{"".join(cards)}'
        "</svg>"
    )


# ---------------- simple_flow v3.1 renderer ----------------
def _resolve_node_state(node: dict[str, Any]) -> str:
    st = node.get("state")
    if isinstance(st, str) and st in STATES:
        return st
    tone = str(node.get("tone") or "")
    if tone == "terracotta":
        return "deviation"
    if tone in ("amber", "muted"):
        return "drift"
    return "normal"


def _status_pill_text(node: dict[str, Any], state: str) -> str:
    st = SF_STATE_STYLE[state]
    raw = _clean_text(node.get("status_label") or "")
    if not raw:
        return f"{st['icon']} {st['default_label']}"
    if raw[0] in _STATE_ICONS:
        return raw
    return f"{st['icon']} {raw}"


def _simple_flow_card_metrics(
    node: dict[str, Any],
    snapshot: dict[str, Any] | None,
    *,
    label_wrap: int,
    mech_wrap: int,
    sub_wrap: int,
) -> dict[str, Any]:
    label_raw = _clean_text(node.get("label") or "")
    label_lines = _wrap_text(label_raw, label_wrap, 2)
    mech_raw = _clean_text(node.get("mechanism") or "")
    mech_lines = _wrap_text(mech_raw, mech_wrap, 3) if mech_raw else []
    val_text = _node_value_text(node, snapshot)
    sub_raw = _clean_text(node.get("sublabel") or "")
    sub_lines = _wrap_text(sub_raw, sub_wrap, 2) if sub_raw else []

    top_pad = 14.0  # 3px accent bar + 11px breathing room
    label_h = max(1, len(label_lines)) * 14.5
    pill_gap = 6.0
    pill_h = 18.0
    mech_gap = 10.0 if mech_lines else 0.0
    mech_h = len(mech_lines) * 13.5
    val_gap = 10.0
    pre_val_h = top_pad + label_h + pill_gap + pill_h + mech_gap + mech_h + val_gap
    val_h = 28.0 if val_text else 0.0
    sub_gap = 8.0 if sub_lines else 0.0
    sub_h = len(sub_lines) * 12.5
    bottom_pad = 13.0
    post_val_h = val_h + sub_gap + sub_h + bottom_pad
    return {
        "label_lines": label_lines,
        "mech_lines": mech_lines,
        "val_text": val_text,
        "sub_lines": sub_lines,
        "pre_val_h": pre_val_h,
        "post_val_h": post_val_h,
    }


def _simple_flow_defs(prefix: str, card_rects: list[tuple[str, float, float, float, float]]) -> str:
    clips = "".join(
        f'<clipPath id="{_esc(prefix)}_clip_{_esc(nid)}">'
        f'<rect x="{x + 0.75:.2f}" y="{y + 0.75:.2f}" width="{w - 1.5:.2f}" height="{h - 1.5:.2f}" rx="9.5"/>'
        "</clipPath>"
        for nid, x, y, w, h in card_rects
    )
    return (
        "<defs>"
        f'<marker id="{_esc(prefix)}_arr_flow" viewBox="0 0 10 10" refX="8.5" refY="5" '
        f'markerWidth="6.5" markerHeight="6.5" orient="auto-start-reverse">'
        f'<path d="M 1.5 2 L 8.5 5 L 1.5 8" fill="none" stroke="{SF_MUTED}" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>'
        "</marker>"
        f"{clips}"
        "</defs>"
    )


def _render_simple_flow_card(
    node: dict[str, Any],
    metrics: dict[str, Any],
    idx: int,
    prefix: str,
    x: float,
    y: float,
    w: float,
    h: float,
    *,
    val_offset_y: float,
) -> str:
    nid = str(node["id"])
    state = _resolve_node_state(node)
    st = SF_STATE_STYLE[state]
    pill_txt = _status_pill_text(node, state)
    pad_c = 13.0
    tx = x + pad_c

    parts: list[str] = [
        f'<g class="sch-node simple-flow-card simple-flow-card--{idx}" '
        f'data-node-id="{_esc(nid)}" data-shape="card" data-state="{_esc(state)}">',
        # Solid uniform rounded card background + 3px top accent bar clipped to rounded top corners.
        f'<rect x="{x + 0.75:.2f}" y="{y + 0.75:.2f}" width="{w - 1.5:.2f}" height="{h - 1.5:.2f}" '
        f'rx="10" fill="{st["card_bg"]}" stroke="none"/>',
        f'<rect x="{x:.2f}" y="{y:.2f}" width="{w:.2f}" height="4.2" '
        f'fill="{st["top_bar"]}" clip-path="url(#{_esc(prefix)}_clip_{_esc(nid)})"/>',
        f'<rect x="{x + 0.75:.2f}" y="{y + 0.75:.2f}" width="{w - 1.5:.2f}" height="{h - 1.5:.2f}" '
        f'rx="10" fill="none" stroke="{st["border"]}" stroke-width="1.5"/>',
    ]

    cursor_y = y + 25.0
    label_lines = metrics["label_lines"]
    if label_lines:
        tspans: list[str] = []
        for li, line in enumerate(label_lines):
            dy = "0" if li == 0 else "1.22em"
            if li == 0 and (m := _CARD_PREFIX_RE.match(line)):
                tspans.append(
                    f'<tspan x="{tx:.1f}" dy="{dy}" fill="{SF_MUTED}" font-weight="700">{_esc(m.group(1))}</tspan>'
                    f'<tspan fill="{SF_INK}" font-weight="700">{_esc(m.group(2))}</tspan>'
                )
            else:
                tspans.append(f'<tspan x="{tx:.1f}" dy="{dy}" fill="{SF_INK}" font-weight="700">{_esc(line)}</tspan>')
        parts.append(
            f'<text x="{tx:.1f}" y="{cursor_y:.1f}" text-anchor="start" '
            f'font-family="Lato, system-ui, sans-serif" font-size="11.5" font-weight="700" '
            f'fill="{SF_INK}">{"".join(tspans)}</text>'
        )
        cursor_y += (len(label_lines) - 1) * 14.5 + 8.0

    # Non-color state pill (icon + text, borderless soft tint to avoid border soup).
    pill_w = min(w - 2 * pad_c, max(62.0, len(pill_txt) * 5.8 + 16.0))
    parts.append(
        f'<rect x="{tx:.1f}" y="{cursor_y:.1f}" width="{pill_w:.1f}" height="18" rx="9" '
        f'fill="{st["pill_bg"]}" stroke="none"/>'
        f'<text x="{tx + pill_w / 2:.1f}" y="{cursor_y + 12.2:.1f}" text-anchor="middle" '
        f'font-family="Lato, system-ui, sans-serif" font-size="9.5" font-weight="700" '
        f'letter-spacing="0.01em" fill="{st["pill_fg"]}">{_esc(pill_txt)}</text>'
    )
    cursor_y += 28.0

    mech_lines = metrics["mech_lines"]
    if mech_lines:
        tspans = [
            f'<tspan x="{tx:.1f}" dy="{"0" if mi == 0 else "1.28em"}">{_esc(line)}</tspan>'
            for mi, line in enumerate(mech_lines)
        ]
        parts.append(
            f'<text x="{tx:.1f}" y="{cursor_y + 2.5:.1f}" text-anchor="start" '
            f'font-family="Lato, system-ui, sans-serif" font-size="10.5" font-weight="400" '
            f'fill="{SF_MUTED}">{"".join(tspans)}</text>'
        )

    # Align decisive figures on a shared horizontal baseline across desktop cards.
    val_y = y + val_offset_y + 21.0
    if metrics["val_text"]:
        parts.append(
            f'<text x="{tx:.1f}" y="{val_y:.1f}" text-anchor="start" '
            f'font-family="Noto Serif, Georgia, serif" font-size="24" font-weight="700" '
            f'font-variant-numeric="tabular-nums" fill="{st["value_fg"]}">{_esc(metrics["val_text"])}</text>'
        )

    sub_lines = metrics["sub_lines"]
    if sub_lines:
        sub_y = val_y + 18.0
        tspans = [
            f'<tspan x="{tx:.1f}" dy="{"0" if si == 0 else "1.25em"}">{_esc(line)}</tspan>'
            for si, line in enumerate(sub_lines)
        ]
        parts.append(
            f'<text x="{tx:.1f}" y="{sub_y:.1f}" text-anchor="start" '
            f'font-family="Lato, system-ui, sans-serif" font-size="9.9" font-weight="400" '
            f'fill="{SF_MUTED}">{"".join(tspans)}</text>'
        )

    parts.append("</g>")
    return "".join(parts)


def _render_simple_flow_desktop_svg(schematic: dict[str, Any], snapshot: dict[str, Any] | None) -> str:
    """Horizontal 4-card quiet modern-minimal SVG (`pad_x=0, gap=20, w=181` in `viewBox="0 0 784 H"`)."""
    sid = str(schematic["id"])
    prefix = sid
    nodes = sorted(
        (n for n in schematic.get("nodes", []) if isinstance(n, dict)),
        key=lambda n: (int(n.get("row", 0)), int(n.get("column", 0))),
    )
    edges = [e for e in schematic.get("edges", []) if isinstance(e, dict)]
    edge_by_pair = {(str(e.get("from")), str(e.get("to"))): e for e in edges}

    svg_w = 784.0
    pad_x = 0.0
    pad_y = 4.0
    gap = 20.0
    n_cards = max(1, len(nodes))
    card_w = (svg_w - 2 * pad_x - max(0, n_cards - 1) * gap) / n_cards

    metrics_list = [
        _simple_flow_card_metrics(
            n,
            snapshot,
            label_wrap=22,
            mech_wrap=24,
            sub_wrap=25,
        )
        for n in nodes
    ]
    val_offset_y = max((m["pre_val_h"] for m in metrics_list), default=86.0)
    post_val_h = max((m["post_val_h"] for m in metrics_list), default=62.0)
    card_h = max(180.0, val_offset_y + post_val_h)
    svg_h = math.ceil(card_h + 2 * pad_y)

    card_rects = [
        (str(n["id"]), pad_x + i * (card_w + gap), pad_y, card_w, card_h)
        for i, n in enumerate(nodes)
    ]

    conn_parts: list[str] = []
    mid_y = pad_y + card_h / 2.0
    for i in range(len(nodes) - 1):
        src_n, dst_n = nodes[i], nodes[i + 1]
        _, sx, _, sw, _ = card_rects[i]
        _, dx, _, _, _ = card_rects[i + 1]
        edge = edge_by_pair.get((str(src_n["id"]), str(dst_n["id"])))
        dst_state = _resolve_node_state(dst_n)
        dot_fill = SF_STATE_STYLE[dst_state]["dot_fill"]
        path_id = f"{prefix}_flow_{i}"
        x1 = sx + sw + 1.0
        x2 = dx - 2.5
        edge_attr = f' data-edge-id="{_esc(edge["id"])}"' if edge and edge.get("id") else ""
        conn_parts.append(
            f'<g class="sch-edge"{edge_attr}>'
            f'<path id="{_esc(path_id)}" d="M {x1:.1f} {mid_y:.1f} L {x2:.1f} {mid_y:.1f}" '
            f'fill="none" stroke="{SF_MUTED}" stroke-width="1.5" marker-end="url(#{_esc(prefix)}_arr_flow)"/>'
            f'<circle class="flow-dot" r="2.5" fill="{dot_fill}" aria-hidden="true">'
            f'<animateMotion dur="3.6s" begin="{i * 0.9:.1f}s" repeatCount="indefinite" calcMode="linear">'
            f'<mpath href="#{_esc(path_id)}"/>'
            "</animateMotion></circle>"
            "</g>"
        )

    card_parts = [
        _render_simple_flow_card(
            n, metrics_list[i], i, prefix, x, y, w, h, val_offset_y=val_offset_y
        )
        for i, (n, (_, x, y, w, h)) in enumerate(zip(nodes, card_rects))
    ]

    title_id = f"{prefix}_title"
    desc_id = f"{prefix}_desc"
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {svg_w:.0f} {svg_h:.0f}" '
        f'width="100%" role="img" aria-labelledby="{_esc(title_id)} {_esc(desc_id)}" '
        f'class="desk-schematic-svg desk-schematic-svg--desktop desk-schematic-svg--simple-flow">'
        f'<title id="{_esc(title_id)}">{_esc(schematic["aria_label"])}</title>'
        f'<desc id="{_esc(desc_id)}">{_esc(schematic["alt"])}</desc>'
        f'{_simple_flow_defs(prefix, card_rects)}'
        f'{"".join(conn_parts)}'
        f'{"".join(card_parts)}'
        "</svg>"
    )


def _render_simple_flow_mobile_svg(schematic: dict[str, Any], snapshot: dict[str, Any] | None) -> str:
    """Stacked vertical `simple_flow` SVG with `<sid>_mob_` prefixed flow IDs."""
    sid = str(schematic["id"])
    prefix = f"{sid}_mob"
    nodes = sorted(
        (n for n in schematic.get("nodes", []) if isinstance(n, dict)),
        key=lambda n: (int(n.get("row", 0)), int(n.get("column", 0))),
    )
    edges = [e for e in schematic.get("edges", []) if isinstance(e, dict)]
    edge_by_pair = {(str(e.get("from")), str(e.get("to"))): e for e in edges}

    svg_w = 344.0
    pad_x = 12.0
    pad_y = 4.0
    card_w = svg_w - 2 * pad_x
    gap_y = 26.0

    metrics_list = [
        _simple_flow_card_metrics(
            n,
            snapshot,
            label_wrap=38,
            mech_wrap=44,
            sub_wrap=46,
        )
        for n in nodes
    ]
    cur_y = pad_y
    card_rects: list[tuple[str, float, float, float, float]] = []
    val_offsets: list[float] = []
    for n, m in zip(nodes, metrics_list):
        ch = max(142.0, m["pre_val_h"] + m["post_val_h"])
        card_rects.append((str(n["id"]), pad_x, cur_y, card_w, ch))
        val_offsets.append(m["pre_val_h"])
        cur_y += ch + gap_y
    svg_h = math.ceil(cur_y - gap_y + pad_y if nodes else 60.0)

    mid_x = svg_w / 2.0
    conn_parts: list[str] = []
    for i in range(len(nodes) - 1):
        src_n, dst_n = nodes[i], nodes[i + 1]
        _, _, sy, _, sh = card_rects[i]
        _, _, dy, _, _ = card_rects[i + 1]
        edge = edge_by_pair.get((str(src_n["id"]), str(dst_n["id"])))
        dst_state = _resolve_node_state(dst_n)
        dot_fill = SF_STATE_STYLE[dst_state]["dot_fill"]
        path_id = f"{prefix}_flow_{i}"
        y1 = sy + sh + 1.0
        y2 = dy - 2.5
        edge_attr = f' data-edge-id="{_esc(edge["id"])}"' if edge and edge.get("id") else ""
        conn_parts.append(
            f'<g class="sch-edge"{edge_attr}>'
            f'<path id="{_esc(path_id)}" d="M {mid_x:.1f} {y1:.1f} L {mid_x:.1f} {y2:.1f}" '
            f'fill="none" stroke="{SF_MUTED}" stroke-width="1.5" marker-end="url(#{_esc(prefix)}_arr_flow)"/>'
            f'<circle class="flow-dot" r="2.5" fill="{dot_fill}" aria-hidden="true">'
            f'<animateMotion dur="3.6s" begin="{i * 0.9:.1f}s" repeatCount="indefinite" calcMode="linear">'
            f'<mpath href="#{_esc(path_id)}"/>'
            "</animateMotion></circle>"
            "</g>"
        )

    card_parts = [
        _render_simple_flow_card(
            n, metrics_list[i], i, prefix, x, y, w, h, val_offset_y=val_offsets[i]
        )
        for i, (n, (_, x, y, w, h)) in enumerate(zip(nodes, card_rects))
    ]

    title_id = f"{prefix}_title"
    desc_id = f"{prefix}_desc"
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {svg_w:.0f} {svg_h:.0f}" '
        f'width="100%" role="img" aria-labelledby="{_esc(title_id)} {_esc(desc_id)}" '
        f'class="desk-schematic-svg desk-schematic-svg--mobile desk-schematic-svg--simple-flow">'
        f'<title id="{_esc(title_id)}">{_esc(schematic["aria_label"])}</title>'
        f'<desc id="{_esc(desc_id)}">{_esc(schematic["alt"])}</desc>'
        f'{_simple_flow_defs(prefix, card_rects)}'
        f'{"".join(conn_parts)}'
        f'{"".join(card_parts)}'
        "</svg>"
    )


def render_svg(
    schematic: dict[str, Any],
    *,
    variant: str = "desktop",
    snapshot: dict[str, Any] | None = None,
) -> str:
    """Render a validated `desk_schematic` v1.0 dict as an escaped inline `<svg>` string."""
    if variant not in VALID_VARIANTS:
        raise ValueError(f"variant must be 'desktop' or 'mobile', got {variant!r}")
    sid = schematic.get("id")
    if not isinstance(sid, str) or not ID_RE.match(sid) or len(sid) > 64:
        raise ValueError(f"unsafe or invalid schematic id {sid!r}")
    if schematic.get("archetype") == "simple_flow":
        if variant == "mobile":
            return _render_simple_flow_mobile_svg(schematic, snapshot)
        return _render_simple_flow_desktop_svg(schematic, snapshot)
    if variant == "mobile":
        return _render_mobile_svg(schematic, snapshot)
    return _render_desktop_svg(schematic, snapshot)


def render_figure(
    schematic: dict[str, Any],
    *,
    variant: str = "desktop",
    snapshot: dict[str, Any] | None = None,
) -> str:
    """Wrap `render_svg()` in an editorial `<figure>` with escaped caption and source note."""
    svg = render_svg(schematic, variant=variant, snapshot=snapshot)
    cap = _esc(schematic.get("caption") or "")
    src = _esc(schematic.get("source_note") or "")
    return (
        f'<figure class="desk-schematic desk-schematic--{_esc(variant)}">'
        f'{svg}'
        f'<figcaption class="desk-schematic-caption">{cap} '
        f'<span class="desk-schematic-source">Source: {src}</span></figcaption>'
        "</figure>"
    )
