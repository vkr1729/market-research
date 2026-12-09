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
ID_RE = re.compile(r"^[a-z][a-z0-9_]{0,24}$")
GROUNDING = "vertexaisearch.cloud.google.com"
HOLDINGS_BRANCH = re.compile(r"\b(your|holding|holdings|watchlist|portfolio)\b", re.I)
INVERSE = {"vix", "vix3m"}  # fear gauges: a fall is the risk-on colour
TYPED_MOVE = re.compile(r"[+\-−]\d+(?:\.\d+)?\s?(?:%|bp)")

LIMITS = {
    "weekly": {"nodes": (7, 13), "edges": (6, 18), "events": 3, "assets": 3, "watch_assets": 2},
    "pulse": {"nodes": (4, 11), "edges": (3, 16), "events": 2, "assets": 2, "watch_assets": 1},
}

# Fixed pastel fills with dark text stay legible on both light and dark pages.
CLASSDEFS = [
    "classDef event fill:#e0e7ff,stroke:#4f46e5,color:#1e1b4b",
    "classDef channel fill:#fef3c7,stroke:#d97706,color:#451a03",
    "classDef up fill:#d1fae5,stroke:#059669,color:#064e3b",
    "classDef down fill:#fee2e2,stroke:#dc2626,color:#450a0a",
    "classDef flat fill:#e5e7eb,stroke:#6b7280,color:#111827",
]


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
    nodes, edges = c.get("nodes") or [], c.get("edges") or []
    lo, hi = lim["nodes"]
    if not lo <= len(nodes) <= hi:
        errors.append(f"causal graph has {len(nodes)} nodes; use {lo}–{hi} (the few links that explain the week)")
    ids: dict[str, dict] = {}
    for n in nodes:
        nid, typ, label = n.get("id", ""), n.get("type"), str(n.get("label", "")).strip()
        tag = f"node '{nid or label}'"
        if not ID_RE.match(str(nid)):
            errors.append(f"{tag}: id must be lowercase letters/digits/underscores (max 25), e.g. 'core_pce'")
        if nid in ids:
            errors.append(f"{tag}: duplicate id")
        ids[nid] = n
        if typ not in NODE_TYPES:
            errors.append(f"{tag}: type must be one of {', '.join(NODE_TYPES)}")
        if not 2 <= len(label) <= 40:
            errors.append(f"{tag}: label must be 2–40 characters")
        if "`" in label:
            errors.append(f"{tag}: no backticks in labels")
        if typ == "asset":
            if n.get("key") not in by_key:
                errors.append(f"{tag}: asset needs a 'key' from the facts sheet (got {n.get('key')!r})")
            if TYPED_MOVE.search(label):
                warnings.append(f"{tag}: don't type the move in an asset label; it is filled in from the data")
        if typ == "event":
            d = str(n.get("date") or "")
            if not re.match(r"^\d{4}-\d{2}-\d{2}$", d):
                errors.append(f"{tag}: event needs an ISO 'date' (YYYY-MM-DD)")
            elif not start - pd.Timedelta(days=10) <= pd.Timestamp(d) <= end + pd.Timedelta(days=1):
                warnings.append(f"{tag}: date {d} is outside the period")
            src = str(n.get("source", ""))
            if not src.startswith("https://"):
                errors.append(f"{tag}: event needs a 'source' publisher URL")
            elif GROUNDING in src:
                errors.append(f"{tag}: source is a grounding redirect; resolve it with `uv run mr resolve`")
    lo, hi = lim["edges"]
    if not lo <= len(edges) <= hi:
        errors.append(f"causal graph has {len(edges)} edges; use {lo}–{hi}")
    seen, used = set(), set()
    for e in edges:
        a, b = e.get("from"), e.get("to")
        if a not in ids or b not in ids:
            errors.append(f"edge {a}→{b}: both ends must be node ids")
            continue
        if a == b:
            errors.append(f"edge {a}→{b}: no self-loops")
        if (a, b) in seen:
            errors.append(f"edge {a}→{b}: duplicate")
        if len(str(e.get("label", ""))) > 24:
            errors.append(f"edge {a}→{b}: label must be 24 characters or fewer")
        seen.add((a, b))
        used |= {a, b}
    for nid in ids:
        if nid not in used:
            errors.append(f"node '{nid}' has no edges; connect it or drop it")
    types = [n.get("type") for n in nodes]
    if types.count("event") < lim["events"]:
        errors.append(f"causal graph needs at least {lim['events']} dated, sourced events")
    if types.count("asset") < lim["assets"]:
        errors.append(f"causal graph needs at least {lim['assets']} asset outcomes")
    if watch_keys:
        hit = {n.get("key") for n in nodes if n.get("type") == "asset"} & set(watch_keys)
        if len(hit) < lim["watch_assets"]:
            errors.append(f"causal graph must show how events reached the reader's holdings "
                          f"(at least {lim['watch_assets']} of: {', '.join(watch_keys)})")
    return errors, warnings


def _validate_mindmap(mm) -> list[str]:
    if not isinstance(mm, dict):
        return ["map.json needs a 'mindmap' object with 'center' and 'branches'"]
    errs = []
    center = str(mm.get("center", "")).strip()
    if not 3 <= len(center) <= 48:
        errs.append("mindmap center must be 3–48 characters (the thesis in a few words)")
    branches = mm.get("branches") or []
    if not 3 <= len(branches) <= 5:
        errs.append(f"mindmap has {len(branches)} branches; use 3–5 themes")
    for b in branches:
        lbl, items = str(b.get("label", "")).strip(), b.get("items") or []
        if not 2 <= len(lbl) <= 24:
            errs.append(f"mindmap branch '{lbl}': label must be 2–24 characters")
        if not 1 <= len(items) <= 4:
            errs.append(f"mindmap branch '{lbl}': use 1–4 items")
        for it in items:
            if not 3 <= len(str(it)) <= 44:
                errs.append(f"mindmap branch '{lbl}': item must be 3–44 characters (a glance, not a sentence): {str(it)[:50]}")
            if "`" in str(it):
                errs.append(f"mindmap branch '{lbl}': no backticks")
    if branches and not any(HOLDINGS_BRANCH.search(str(b.get("label", ""))) for b in branches):
        errs.append("mindmap needs a 'Your holdings' branch (what the week meant for the reader's watchlist)")
    return errs


# ---------------- Mermaid source ----------------
def _flow_label(text: str) -> str:
    text = re.sub(r"[`<>]", "", str(text)).replace('"', "'").strip()
    return text


def _mind_label(text: str) -> str:
    # Mindmap syntax treats brackets/parens/braces as node shapes and '::' as icons; keep plain text only.
    text = re.sub(r"[`<>\[\](){}\"]", "", str(text)).replace("::", ":").replace("&", "\uff06").strip()
    return re.sub(r"\s+", " ", text)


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
    lines = ["flowchart LR", *[f"  {d}" for d in CLASSDEFS]]
    ok = {n.get("id") for n in c.get("nodes", []) if ID_RE.match(str(n.get("id", "")))}
    for n in c.get("nodes", []):
        if n.get("id") not in ok:
            continue
        nid, typ, label = n["id"], n.get("type"), _flow_label(n.get("label", ""))
        if typ == "event":
            d = str(n.get("date", ""))
            try:
                d = pd.Timestamp(d).strftime("%b %-d")
            except (ValueError, TypeError):
                pass
            lines.append(f'  {nid}(["{d} · {label}"]):::event')
        elif typ == "channel":
            lines.append(f'  {nid}{{{{"{label}"}}}}:::channel')
        else:
            mv, cls = move_text(by_key.get(n.get("key"), {}), field)
            lines.append(f'  {nid}["{label}' + (f"<br/><b>{mv}</b>" if mv else "") + f'"]:::{cls}')
    for e in c.get("edges", []):
        if e.get("from") not in ok or e.get("to") not in ok:
            continue
        lab = _flow_label(e.get("label", ""))
        lines.append(f'  {e["from"]} -->|"{lab}"| {e["to"]}' if lab else f'  {e["from"]} --> {e["to"]}')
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
    out = []
    for n in sorted((n for n in c.get("nodes", []) if n.get("type") == "event"), key=lambda n: str(n.get("date", ""))):
        out.append({"date": n.get("date", ""), "label": n.get("label", ""), "source": n.get("source", "")})
    return out
