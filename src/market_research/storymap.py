"""Story maps: a mind map of the week and a cause-and-effect graph of how events affected each other.

The agent writes `map.json` next to the story (weekly: both parts; pulse: the causal graph only). Code turns it
into Mermaid source, so the diagrams always parse and look consistent, and asset nodes get their move filled in
from the snapshot (numbers come from code, never from the agent).

map.json:
{
  "mindmap": {"center": "the thesis in a few words",
              "branches": [{"label": "Fed & rates", "items": ["short point", ...]}, ...]},
  "causal": {"nodes": [{"id": "pce", "type": "event", "label": "Core PCE 3.3%", "date": "YYYY-MM-DD", "source": "https://..."},
                       {"id": "hikes", "type": "channel", "label": "Hike odds rise"},
                       {"id": "gold", "type": "asset", "key": "gold", "label": "Gold"}],
             "edges": [{"from": "pce", "to": "hikes", "label": "hot inflation"}, ...]}
}
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pandas as pd

NODE_TYPES = ("event", "channel", "asset")
MECHANISMS = ("fundamental", "positioning", "policy", "geopolitical")
POLARITIES = ("+", "-")
EDGE_WEIGHTS = (1, 2, 3)
ID_RE = re.compile(r"^[a-z][a-z0-9_]{0,24}$")
MERMAID_RESERVED = {
    "end", "subgraph", "graph", "flowchart", "mindmap",
    "classdef", "class", "click", "style", "linkstyle", "direction",
}
GROUNDING = "vertexaisearch.cloud.google.com"
HOLDINGS_BRANCH = re.compile(r"\b(your|holding|holdings|watchlist|portfolio|key\s+markets)\b", re.I)
INVERSE = {"vix", "vix3m"}  # fear gauges: a fall is the risk-on colour
TYPED_MOVE = re.compile(r"[+\-−]\d+(?:\.\d+)?\s?(?:%|bp)")
CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")

LIMITS = {
    "weekly": {"nodes": (7, 13), "edges": (6, 18), "events": 3, "assets": 3, "watch_assets": 2},
    "pulse": {"nodes": (4, 11), "edges": (3, 16), "events": 2, "assets": 2, "watch_assets": 1},
}

# Neutral editorial fills with crisp dark text (safe on light pages; remapped cleanly for dark mode).
CLASSDEFS = [
    "classDef event fill:#F1F3F5,stroke:#5B6270,color:#111827",
    "classDef channel fill:#F6F1E8,stroke:#8B5E26,color:#111827",
    "classDef up fill:#EBF1EF,stroke:#2F5D50,color:#111827",
    "classDef down fill:#F8ECE9,stroke:#A64632,color:#111827",
    "classDef flat fill:#F1F3F5,stroke:#5B6270,color:#111827",
]
MECH_CLASSDEFS = {
    "fundamental": "classDef mech_fundamental stroke:#355C7D,stroke-width:2.5px",
    "positioning": "classDef mech_positioning stroke:#8B5E26,stroke-width:2.5px,stroke-dasharray:4 2",
    "policy": "classDef mech_policy stroke:#6B4C6E,stroke-width:3px",
    "geopolitical": "classDef mech_geopolitical stroke:#A64632,stroke-width:2.5px,stroke-dasharray:2 2",
}


def load(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return None


# ---------------- validation ----------------
def validate(m: dict, by_key: dict, start: pd.Timestamp, end: pd.Timestamp, kind: str = "weekly",
             watch_keys: list[str] | None = None) -> tuple[list[str], list[str]]:
    errors, warnings = [], []
    if not isinstance(m, dict):
        return ["map.json must be a JSON object"], []
    if kind == "weekly":
        errors += _validate_mindmap(m.get("mindmap"))
    c = m.get("causal")
    if not isinstance(c, dict):
        return errors + ["map.json needs a 'causal' object with 'nodes' and 'edges'"], warnings
    lim = LIMITS[kind]
    nodes, edges = c.get("nodes"), c.get("edges")
    if not isinstance(nodes, list) or not isinstance(edges, list):
        return errors + ["map.json 'causal' must contain list 'nodes' and list 'edges'"], warnings
    lo, hi = lim["nodes"]
    if not lo <= len(nodes) <= hi:
        errors.append(f"causal graph has {len(nodes)} nodes; use {lo}–{hi} (the few links that explain the week)")
    ids: dict[str, dict] = {}
    for n in nodes:
        if not isinstance(n, dict):
            errors.append("each causal node must be a JSON object")
            continue
        raw_nid, typ, raw_label = n.get("id", ""), n.get("type"), n.get("label")
        nid = raw_nid if isinstance(raw_nid, str) else str(raw_nid)
        label = raw_label.strip() if isinstance(raw_label, str) else ""
        tag = f"node '{nid or label}'"
        if not ID_RE.match(nid):
            errors.append(f"{tag}: id must be lowercase letters/digits/underscores (max 25), e.g. 'core_pce'")
        elif nid in MERMAID_RESERVED:
            errors.append(f"{tag}: id '{nid}' is a reserved Mermaid keyword")
        if nid in ids:
            errors.append(f"{tag}: duplicate id")
        ids[nid] = n
        if typ not in NODE_TYPES:
            errors.append(f"{tag}: type must be one of {', '.join(NODE_TYPES)}")
        mech = n.get("mechanism")
        if mech is not None and mech not in MECHANISMS:
            errors.append(f"{tag}: mechanism must be one of {', '.join(MECHANISMS)}")
        if not isinstance(raw_label, str) or not 2 <= len(label) <= 40:
            errors.append(f"{tag}: label must be 2–40 characters")
        if isinstance(raw_label, str) and "`" in label:
            errors.append(f"{tag}: no backticks in labels")
        if typ == "asset":
            if n.get("key") not in by_key:
                errors.append(f"{tag}: asset needs a 'key' from the facts sheet (got {n.get('key')!r})")
            if TYPED_MOVE.search(label):
                warnings.append(f"{tag}: don't type the move in an asset label; it is filled in from the data")
        if typ == "event":
            d = n.get("date")
            if not isinstance(d, str) or not re.match(r"^\d{4}-\d{2}-\d{2}$", d):
                errors.append(f"{tag}: event needs an ISO 'date' (YYYY-MM-DD)")
            else:
                try:
                    ts = pd.Timestamp(d)
                except (ValueError, TypeError):
                    errors.append(f"{tag}: invalid ISO date {d!r}")
                else:
                    if not start - pd.Timedelta(days=10) <= ts <= end + pd.Timedelta(days=1):
                        warnings.append(f"{tag}: date {d} is outside the period")
            src = n.get("source")
            if not isinstance(src, str) or not src.startswith("https://") or CONTROL_CHARS.search(src) or any(ch.isspace() for ch in src):
                errors.append(f"{tag}: event needs a valid https:// 'source' publisher URL")
            elif GROUNDING in src:
                errors.append(f"{tag}: source is a grounding redirect; resolve it with `uv run mr resolve`")
    lo, hi = lim["edges"]
    if not lo <= len(edges) <= hi:
        errors.append(f"causal graph has {len(edges)} edges; use {lo}–{hi}")
    seen, used = set(), set()
    for e in edges:
        if not isinstance(e, dict):
            errors.append("each causal edge must be a JSON object")
            continue
        a, b = e.get("from"), e.get("to")
        if not isinstance(a, str) or not isinstance(b, str) or a not in ids or b not in ids:
            errors.append(f"edge {a}→{b}: both ends must be node ids")
            continue
        if a == b:
            errors.append(f"edge {a}→{b}: no self-loops")
        if (a, b) in seen:
            errors.append(f"edge {a}→{b}: duplicate")
        elab = e.get("label")
        if elab is not None and (not isinstance(elab, str) or len(elab) > 24):
            errors.append(f"edge {a}→{b}: label must be 24 characters or fewer")
        pol = e.get("polarity")
        if pol is not None and pol not in POLARITIES:
            errors.append(f"edge {a}→{b}: polarity must be '+' or '-'")
        wt = e.get("weight")
        if wt is not None and (isinstance(wt, bool) or not isinstance(wt, int) or wt not in EDGE_WEIGHTS):
            errors.append(f"edge {a}→{b}: weight must be 1, 2, or 3")
        fb = e.get("feedback")
        if fb is not None and not isinstance(fb, bool):
            errors.append(f"edge {a}→{b}: feedback must be a boolean")
        seen.add((a, b))
        used |= {a, b}
    for nid in ids:
        if nid not in used:
            errors.append(f"node '{nid}' has no edges; connect it or drop it")
    types = [n.get("type") for n in nodes if isinstance(n, dict)]
    if types.count("event") < lim["events"]:
        errors.append(f"causal graph needs at least {lim['events']} dated, sourced events")
    if types.count("asset") < lim["assets"]:
        errors.append(f"causal graph needs at least {lim['assets']} asset outcomes")
    if watch_keys:
        hit = {n.get("key") for n in nodes if isinstance(n, dict) and n.get("type") == "asset"} & set(watch_keys)
        if len(hit) < lim["watch_assets"]:
            errors.append(f"causal graph must show how events reached the reader's holdings "
                          f"(at least {lim['watch_assets']} of: {', '.join(watch_keys)})")
    return errors, warnings


def _validate_mindmap(mm) -> list[str]:
    if not isinstance(mm, dict):
        return ["map.json needs a 'mindmap' object with 'center' and 'branches'"]
    errs = []
    raw_center = mm.get("center")
    center = raw_center.strip() if isinstance(raw_center, str) else ""
    if not isinstance(raw_center, str) or not 3 <= len(center) <= 48:
        errs.append("mindmap center must be 3–48 characters (the thesis in a few words)")
    branches = mm.get("branches")
    if not isinstance(branches, list):
        return errs + ["mindmap 'branches' must be a list"]
    if not 3 <= len(branches) <= 5:
        errs.append(f"mindmap has {len(branches)} branches; use 3–5 themes")
    has_holdings = False
    for b in branches:
        if not isinstance(b, dict):
            errs.append("each mindmap branch must be an object")
            continue
        raw_lbl, items = b.get("label"), b.get("items")
        lbl = raw_lbl.strip() if isinstance(raw_lbl, str) else ""
        if not isinstance(raw_lbl, str) or not 2 <= len(lbl) <= 24:
            errs.append(f"mindmap branch '{lbl}': label must be 2–24 characters")
        if HOLDINGS_BRANCH.search(lbl):
            has_holdings = True
        if not isinstance(items, list) or not 1 <= len(items) <= 4:
            errs.append(f"mindmap branch '{lbl}': use 1–4 items")
            continue
        for it in items:
            if not isinstance(it, str) or not 3 <= len(it.strip()) <= 44:
                errs.append(f"mindmap branch '{lbl}': item must be 3–44 characters (a glance, not a sentence): {str(it)[:50]}")
            if isinstance(it, str) and "`" in it:
                errs.append(f"mindmap branch '{lbl}': no backticks")
    if branches and not has_holdings:
        errs.append("mindmap needs a 'Your holdings' branch (what the week meant for the reader's watchlist)")
    return errs


# ---------------- Mermaid source ----------------
def _flow_label(text: str, allow_empty: bool = False) -> str:
    cleaned = CONTROL_CHARS.sub(" ", str(text))
    cleaned = re.sub(r"[`<>\\|]", "", cleaned).replace('"', "'").replace("%%", "%")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned and not allow_empty:
        return "–"
    return cleaned


def _mind_label(text: str) -> str:
    # Mindmap syntax treats brackets/parens/braces as node shapes and '::' as icons; keep plain text only.
    cleaned = CONTROL_CHARS.sub(" ", str(text))
    cleaned = re.sub(r"[`<>\[\](){}\"\\]", "", cleaned).replace("%%", "%").replace("&", "\uff06")
    cleaned = re.sub(r":{2,}", ":", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned or "–"


def move_text(row: dict, field: str) -> tuple[str, str]:
    v = row.get(field)
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return "", "flat"
    unit = row.get("unit", "price")
    if unit == "price":
        txt, cls = f"{v:+.2f}%", ("up" if v > 0.005 else "down" if v < -0.005 else "flat")
        if row.get("key") in INVERSE and cls != "flat":
            cls = "down" if cls == "up" else "up"
    else:  # yields/spreads: rising is the risk-off colour, like the rest of the dashboard
        txt, cls = f"{v:+.0f} bp", ("down" if v >= 0.5 else "up" if v <= -0.5 else "flat")
    return txt.replace("-", "−"), cls


def mindmap_source(mm: dict) -> str:
    lines = ["mindmap", f"  root(({_mind_label(mm.get('center', 'The week'))}))"]
    for b in mm.get("branches", []):
        lines.append(f"    {_mind_label(b.get('label', ''))}")
        lines += [f"      {_mind_label(it)}" for it in b.get("items", [])]
    return "\n".join(lines)


def causal_source(c: dict, by_key: dict, field: str = "chg_1w") -> str:
    nodes = [n for n in c.get("nodes", [])
             if isinstance(n, dict) and ID_RE.match(str(n.get("id", ""))) and n.get("id") not in MERMAID_RESERVED]
    used_mechs = [m for m in MECHANISMS if any(n.get("mechanism") == m for n in nodes)]
    lines = ["flowchart LR", *[f"  {d}" for d in CLASSDEFS], *[f"  {MECH_CLASSDEFS[m]}" for m in used_mechs]]
    ok = {n["id"] for n in nodes}
    mech_assigns: list[str] = []
    for n in nodes:
        nid, typ, label = n["id"], n.get("type"), _flow_label(n.get("label", ""))
        if typ == "event":
            d = str(n.get("date", ""))
            try:
                d = pd.Timestamp(d).strftime("%b %-d")
            except (ValueError, TypeError):
                pass
            d = _flow_label(d, allow_empty=True)
            lines.append(f'  {nid}(["{d} · {label}"]):::event')
        elif typ == "channel":
            lines.append(f'  {nid}{{{{"{label}"}}}}:::channel')
        else:
            mv, cls = move_text(by_key.get(n.get("key"), {}), field)
            lines.append(f'  {nid}["{label}' + (f"<br/><b>{mv}</b>" if mv else "") + f'"]:::{cls}')
        mech = n.get("mechanism")
        if mech in MECH_CLASSDEFS:
            mech_assigns.append(f"  class {nid} mech_{mech}")
    lines += mech_assigns
    link_styles: list[str] = []
    edge_idx = 0
    for e in c.get("edges", []):
        if not isinstance(e, dict) or e.get("from") not in ok or e.get("to") not in ok:
            continue
        raw_lab = _flow_label(e.get("label") or "", allow_empty=True)
        pol = e.get("polarity")
        if pol in POLARITIES:
            psym = "(+)" if pol == "+" else "(−)"
            lab = f"{psym} {raw_lab}" if raw_lab else psym
        else:
            lab = raw_lab
        arrow = "-.->" if e.get("feedback") is True else "-->"
        lines.append(f'  {e["from"]} {arrow}|"{lab}"| {e["to"]}' if lab else f'  {e["from"]} {arrow} {e["to"]}')
        wt = e.get("weight")
        if isinstance(wt, int) and not isinstance(wt, bool) and wt in (2, 3):
            link_styles.append(f"  linkStyle {edge_idx} stroke-width:{wt + 1}px")
        edge_idx += 1
    lines += link_styles
    return "\n".join(lines)


def from_chains(raw: str) -> dict | None:
    """Fallback for weeks without map.json: turn the Transmission chains ("A → B → C") into a graph,
    merging steps with the same text so shared causes and outcomes connect."""
    nodes: dict[str, dict] = {}
    edges: list[dict] = []
    for line in raw.splitlines():
        if "→" not in line:
            continue
        line = re.sub(r"^\s*([-*+]|\d+\.)\s*", "", line)
        steps = [re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s).replace("**", "").replace("*", "").strip()
                 for s in line.split("→") if s.strip()]
        prev = None
        for i, s in enumerate(steps):
            key = re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()
            if key not in nodes:
                typ = "event" if i == 0 else "channel"
                nodes[key] = {"id": f"n{len(nodes)}", "type": typ, "label": s[:60]}
            if prev is not None and not any(e["from"] == prev and e["to"] == nodes[key]["id"] for e in edges):
                edges.append({"from": prev, "to": nodes[key]["id"]})
            prev = nodes[key]["id"]
    if not edges:
        return None
    return {"nodes": list(nodes.values()), "edges": edges}


def chains_source(c: dict) -> str:
    lines = ["flowchart LR", *[f"  {d}" for d in CLASSDEFS]]
    for n in c["nodes"]:
        cls = "event" if n["type"] == "event" else "channel"
        lines.append(f'  {n["id"]}["{_flow_label(n["label"])}"]:::{cls}')
    lines += [f'  {e["from"]} --> {e["to"]}' for e in c["edges"]]
    return "\n".join(lines)


def event_sources(c: dict) -> list[dict]:
    from .render import safe_http_url
    out = []
    for n in sorted((n for n in c.get("nodes", []) if isinstance(n, dict) and n.get("type") == "event"),
                    key=lambda n: str(n.get("date", ""))):
        src = safe_http_url(n.get("source"))
        if src:
            out.append({"date": str(n.get("date", "")), "label": str(n.get("label", "")), "source": src})
    return out
