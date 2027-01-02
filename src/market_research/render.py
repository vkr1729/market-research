"""Render a week's snapshot + story files into the dashboard.

Per week (reports/<YYYY-Www>/):
  dashboard.html     standalone page for local reading / `mr serve`
  artifact.html      fragment (no <html>/<head>/<body>) for the published claude.ai page
  artifact_week.html standalone page used as an archive entry inside the published page
Across weeks (reports/):
  index.html, archive_artifact.html   week archive (local / published)
"""

from __future__ import annotations

import html
import json
import logging
import math
import re
import shutil
from pathlib import Path
from urllib.parse import urlparse

import markdown
import nh3
import pandas as pd
from jinja2 import Environment, FileSystemLoader, Undefined, select_autoescape

from . import analytics, charts, schematic, storymap

SCORECARD = ["spx", "nifty", "ndx", "gold", "gdx", "ust10", "ust2", "dxy", "vix", "hy_oas"]
STATE_MATRIX_KEYS = ["spx", "nifty", "ndx", "gold", "gdx", "wti", "ust10", "ust2", "us2s10s", "dxy", "vix", "hy_oas"]
STATE_MATRIX_POS_KEYS: tuple[str, ...] = ("es_am", "es_lev")
MERMAID_URL = "https://cdn.jsdelivr.net/npm/mermaid@11.4.1/dist/mermaid.min.js"  # pinned; artifacts render natively
MERMAID_SRI = "sha384-rbtjAdnIQE/aQJGEgXrVUlMibdfTSa4PQju4HDhN3sR2PmaKFzhEafuePsl9H/9I"
WEEK_RE = re.compile(r"^\d{4}-W\d{2}$")
VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
PLAYLIST_ID_RE = re.compile(r"^[A-Za-z0-9_-]{10,64}$")
SVG_ID_RE = re.compile(r"^[a-z0-9_]+$")
def _is_safe_svg(raw: str) -> bool:
    """Reject unsafe inline SVG elements/attributes via XML parsing (blocks namespaces, entities, scripts, external refs)."""
    import xml.etree.ElementTree as ET

    if not (raw.startswith("<svg ") or raw.startswith("<svg>")) or not raw.endswith("</svg>"):
        return False
    if "<!doctype" in raw.lower() or "<!entity" in raw.lower():
        return False
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return False
    blocked_tags = {"script", "style", "foreignobject", "iframe", "object", "embed", "animate", "animatetransform",
                    "animatemotion", "set", "handler", "listener", "a", "image"}
    for elem in root.iter():
        tag = elem.tag.split("}", 1)[-1].lower() if isinstance(elem.tag, str) else ""
        if tag in blocked_tags:
            return False
        for attr, val in elem.attrib.items():
            name = attr.split("}", 1)[-1].lower()
            if name.startswith("on"):
                return False
            sval = str(val).strip()
            low = sval.lower()
            if name == "style" and "\\" in sval:
                return False
            if "javascript:" in low or "vbscript:" in low or "data:" in low:
                return False
            if name == "href" and not (sval.startswith("#") or sval == ""):
                return False
            if "url(" in low and not re.fullmatch(
                r"(?:[^u]|u(?!rl\())*(?:url\(\s*['\"]?#[^)'\"]+['\"]?\s*\)(?:[^u]|u(?!rl\())*)+",
                low,
            ):
                return False
    return True
_GDP_STAMP_INLINE_RE = re.compile(
    r"(?i)(\bgdp\b[\s:(]{1,3})(\d{4})-(01|04|07|10)-01\b|\b(\d{4})-(01|04|07|10)-01(?=\s+(?:gdp|stamp)\b)"
)
_GDP_QUARTER_MAP = {"01": "Q1", "04": "Q2", "07": "Q3", "10": "Q4"}
PLAYLIST_URL_PREFIX = "https://www.youtube.com/playlist?list="
PUBLIC_THUMB_MAX_BYTES = 200_000
DESK_IDS: tuple[str, ...] = ("equities", "rates", "credit-vol", "liquidity", "gold-metals", "global-macro")
DESK_ALLOWLIST: frozenset[str] = frozenset(DESK_IDS)
DESK_ID_RE = re.compile(r"^[a-z0-9-]+$")
DESK_META: dict[str, dict[str, str]] = {
    "equities": {"title": "Equities"},
    "rates": {"title": "Rates"},
    "credit-vol": {"title": "Credit & Vol"},
    "liquidity": {"title": "Liquidity & Funding"},
    "gold-metals": {"title": "Gold & Metals"},
    "global-macro": {"title": "Global & Macro"},
}
DESK_CHART_ALIASES: dict[str, str] = {
    "sofr_iorb": "funding",
    "sofr": "funding",
    "srf": "funding",
    "curve_2s10s": "curve_2s10s",
}
FLAGSHIP_CHART_IDS: tuple[str, ...] = ("week_context", "z_dist", "corr_regimes", "curve")
PACK_GROUPS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("Rates & Macro", "rates", ("fed_path", "curve_2s10s", "cot_phase")),
    ("Credit & Vol", "credit-vol", ("credit", "vol_panel")),
    ("Liquidity & Funding", "liquidity", ("funding", "reserves_gdp", "net_liquidity")),
    ("Equities", "equities", ("equities", "breadth", "breadth_internals", "tech_1w", "tech_1y", "rotation")),
    ("Gold, Metals & FX", "gold-metals", (
        "gold_real", "miners", "gdx_gold", "cot_gold_mm",
        "gold_fv", "gold_waterfall", "gold_fv_level", "gold_dxy", "gold_silver", "copper_gold",
    )),
    ("Cross-Asset", "", ("corr",)),
)
FONTS_DIR_NAME = "fonts"
FONT_EXTS = frozenset({".woff2", ".ttf"})
logger = logging.getLogger(__name__)


def is_valid_desk_id(desk_id: str) -> bool:
    """Return True iff `desk_id` matches the strict 6-desk slug allowlist."""
    return bool(isinstance(desk_id, str) and DESK_ID_RE.fullmatch(desk_id) and desk_id in DESK_ALLOWLIST)


def load_published_video(
    week_dir: Path,
    *,
    desk_id: str | None = None,
    embed_unlisted: bool = True,
) -> dict | None:
    """Safely load weekly or desk `published.json`, skipping corrupt, invalid, or restricted entries.

    Legacy weekly calls omit `desk_id` and keep `embed_unlisted=True`.
    Public desk editions pass `desk_id=<slug>, embed_unlisted=False` so only `public` videos embed.
    """
    if desk_id is not None:
        if not is_valid_desk_id(desk_id):
            logger.warning("Ignoring invalid desk_id %r for published video lookup", desk_id)
            return None
        vdir = week_dir / "video" / "desks" / desk_id
        thumb_local_rel = f"video/desks/{desk_id}/video_thumb.jpg"
        thumb_public_rel = f"video_thumb_{desk_id}.jpg"
        default_title = f"{week_dir.name} {DESK_META[desk_id]['title']} Briefing"
    else:
        vdir = week_dir / "video"
        thumb_local_rel = "video/video_thumb.jpg"
        thumb_public_rel = "video_thumb.jpg"
        default_title = f"{week_dir.name} Video Briefing"

    pub_path = vdir / "published.json"
    if not pub_path.exists():
        return None
    try:
        pv = json.loads(pub_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Ignoring unreadable/corrupt %s: %s", pub_path, exc)
        return None
    if not isinstance(pv, dict):
        logger.warning("Ignoring non-object %s", pub_path)
        return None
    privacy = str(pv.get("privacy_actual") or "")
    if privacy == "private":
        logger.warning("Skipping private YouTube video in %s", pub_path)
        return None
    if not embed_unlisted and privacy != "public":
        logger.warning("Skipping non-public YouTube video (%r) in %s", privacy or "missing", pub_path)
        return None
    vid = str(pv.get("video_id", ""))
    if not VIDEO_ID_RE.fullmatch(vid):
        logger.warning("Ignoring invalid YouTube video_id %r in %s", vid, pub_path)
        return None
    thumb_path = vdir / "video_thumb.jpg"
    has_thumb = thumb_path.exists()
    public_thumb = has_thumb and thumb_path.stat().st_size <= PUBLIC_THUMB_MAX_BYTES
    return {
        "video_id": vid,
        "url": safe_http_url(f"https://www.youtube.com/watch?v={vid}"),
        "title": str(pv.get("title") or default_title),
        "privacy_actual": privacy,
        "thumb_local_rel": thumb_local_rel if has_thumb else "",
        "thumb_public_rel": thumb_public_rel if public_thumb else "",
    }


def _load_weekly_playlist(week_dir: Path) -> dict | None:
    """Safely load `<week_dir>/video/weekly_playlist.json`, skipping invalid or empty entries."""
    pl_path = week_dir / "video" / "weekly_playlist.json"
    if not pl_path.exists():
        return None
    try:
        raw = json.loads(pl_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Ignoring unreadable/corrupt %s: %s", pl_path, exc)
        return None
    if not isinstance(raw, dict):
        logger.warning("Ignoring non-object %s", pl_path)
        return None
    pid = raw.get("playlist_id")
    if not isinstance(pid, str) or not PLAYLIST_ID_RE.fullmatch(pid):
        logger.warning("Ignoring invalid playlist_id %r in %s", pid, pl_path)
        return None
    url = safe_http_url(raw.get("url"))
    if not url or not url.startswith(PLAYLIST_URL_PREFIX) or any(ch in url for ch in ('"', "'", "<", ">")):
        logger.warning("Ignoring invalid playlist url %r in %s", raw.get("url"), pl_path)
        return None
    vids = raw.get("video_ids")
    if not isinstance(vids, list) or not all(isinstance(v, str) and VIDEO_ID_RE.fullmatch(v) for v in vids):
        logger.warning("Ignoring invalid video_ids in %s", pl_path)
        return None
    desk_count = raw.get("desk_count")
    expected_count = raw.get("expected_count")
    if isinstance(desk_count, bool) or not isinstance(desk_count, int) or desk_count < 0:
        logger.warning("Ignoring invalid desk_count %r in %s", desk_count, pl_path)
        return None
    if isinstance(expected_count, bool) or not isinstance(expected_count, int) or expected_count < 1:
        logger.warning("Ignoring invalid expected_count %r in %s", expected_count, pl_path)
        return None
    if not vids or desk_count == 0:
        return None
    if desk_count != len(vids):
        logger.warning("Ignoring mismatched desk_count (%d != %d video_ids) in %s", desk_count, len(vids), pl_path)
        return None
    title_raw = raw.get("title")
    title = str(title_raw).strip() if isinstance(title_raw, str) and title_raw.strip() else f"All {expected_count} Desks · {week_dir.name}"
    return {
        "week": str(raw.get("week") or week_dir.name),
        "playlist_id": pid,
        "url": url,
        "title": title,
        "video_ids": list(vids),
        "desk_count": desk_count,
        "expected_count": expected_count,
        "updated_at": str(raw.get("updated_at") or ""),
    }


def _load_desk_svgs(week_dir: Path, desk_id: str, storyboard: dict | None = None) -> list[dict]:
    """Safely load inline storyboard SVGs from `video/desks/<desk>/svgs/*.svg`."""
    if not is_valid_desk_id(desk_id):
        return []
    svg_dir = week_dir / "video" / "desks" / desk_id / "svgs"
    if not svg_dir.is_dir():
        return []

    scenes_meta: list[dict] = []
    if isinstance(storyboard, dict) and isinstance(storyboard.get("scenes"), list):
        for sc in storyboard["scenes"]:
            if not isinstance(sc, dict) or not sc.get("blog_embed"):
                continue
            sid = sc.get("id")
            if isinstance(sid, str) and SVG_ID_RE.fullmatch(sid):
                scenes_meta.append(sc)
    else:
        for fp in sorted(svg_dir.glob("*.svg")):
            if fp.is_file() and not fp.is_symlink() and SVG_ID_RE.fullmatch(fp.stem):
                scenes_meta.append({"id": fp.stem})

    out: list[dict] = []
    for sc in scenes_meta:
        sid = str(sc["id"])
        fp = svg_dir / f"{sid}.svg"
        if not fp.is_file() or fp.is_symlink():
            continue
        try:
            raw = fp.read_text(encoding="utf-8").strip()
        except OSError as exc:
            logger.warning("Ignoring unreadable SVG %s: %s", fp, exc)
            continue
        if not _is_safe_svg(raw):
            logger.warning("Ignoring unsafe or non-SVG content in %s", fp)
            continue
        out.append({
            "id": sid,
            "svg": raw,
            "headline": str(sc.get("headline") or ""),
            "chapter": str(sc.get("chapter") or ""),
            "archetype": str(sc.get("archetype") or ""),
        })
    return out


def fmt_gdp_quarter(val) -> str:
    """Replace BEA quarter-start stamps only in explicit GDP context (`GDP 2026-07-01` -> `GDP Q3 2026`)."""
    if val is None or isinstance(val, Undefined):
        return ""

    def _sub(m: re.Match[str]) -> str:
        if m.group(1) is not None:
            return f"{m.group(1)}{_GDP_QUARTER_MAP[m.group(3)]} {m.group(2)}"
        return f"{_GDP_QUARTER_MAP[m.group(5)]} {m.group(4)}"

    return _GDP_STAMP_INLINE_RE.sub(_sub, str(val))


def _fmt_short_date(raw: str | None) -> str:
    if not isinstance(raw, str) or not raw.strip():
        return ""
    head = raw.strip()[:10]
    try:
        dt = pd.Timestamp(head)
        return f"{dt:%b} {dt.day}, {dt.year}"
    except (ValueError, TypeError):
        return head


def load_desk_editions(week_dir: Path) -> dict[str, dict]:
    """Load allowlisted `desks/<desk_id>.json` files from `week_dir`."""
    desks_dir = week_dir / "desks"
    if not desks_dir.is_dir():
        return {}
    out: dict[str, dict] = {}
    for did in DESK_IDS:
        data = read_json(desks_dir / f"{did}.json")
        if isinstance(data, dict):
            out[did] = data
    return out


def load_overview(week_dir: Path) -> dict | None:
    """Load `<week_dir>/overview.json` if present and valid."""
    data = read_json(week_dir / "overview.json")
    return data if isinstance(data, dict) else None

ALLOWED_MD_TAGS = {
    "p", "br", "hr", "strong", "b", "em", "i", "code", "pre", "blockquote",
    "ul", "ol", "li", "h1", "h2", "h3", "h4", "h5", "h6", "a",
    "table", "thead", "tbody", "tr", "th", "td", "sup", "sub", "del", "s", "span", "div", "abbr",
}
ALLOWED_MD_ATTRS = {"a": {"href", "title"}, "abbr": {"title"}, "th": {"align"}, "td": {"align"}}
ALLOWED_URL_SCHEMES = {"http", "https"}


def safe_http_url(url: str | None) -> str | None:
    if not isinstance(url, str):
        return None
    u = url.strip()
    if not u or any(ord(c) < 32 or ord(c) == 127 for c in u):
        return None
    p = urlparse(u)
    if p.scheme in ALLOWED_URL_SCHEMES and p.netloc:
        return u
    return None


def clean_html(raw_html: str) -> str:
    return nh3.clean(
        raw_html,
        tags=ALLOWED_MD_TAGS,
        attributes=ALLOWED_MD_ATTRS,
        url_schemes=ALLOWED_URL_SCHEMES,
        clean_content_tags={"script", "style"},
    )


# narrative.md "## Heading" -> section id. First keyword match wins, so order matters.
NARRATIVE_SECTIONS = [
    ("thesis", ("thesis",)),
    ("deepdive", ("deep dive",)),
    ("brief", ("week in brief", "chapters")),
    ("timeline", ("timeline",)),
    ("transmission", ("transmission", "chain")),
    ("watchlist", ("watchlist",)),
    ("diversification", ("diversif",)),
    ("regime", ("regime",)),
    ("tech", ("tech stock", "top tech")),
    ("setups", ("inflection", "setup", "sector")),
    ("metals", ("gold", "miner", "metal")),
    ("macro", ("macro", "fed", "rates")),
    ("equities", ("equit",)),
    ("calendar", ("next week",)),
    ("sources", ("source",)),
]
REQUIRED_SECTIONS = ["thesis", "brief", "timeline", "transmission", "watchlist", "diversification",
                     "macro", "regime", "equities", "tech", "setups", "metals", "deepdive", "calendar", "sources"]

CHART_TITLES = {
    "week_context": "6-week daily cross-asset tape with dated event markers (Equities / Rates & FX / Stress & Metals)",
    "z_dist": "Universe 1W z-score dispersion (trailing 52w σ; dashed ±2σ)",
    "equities": "Major indices, last 52 weeks (rebased = 100)",
    "breadth": "Breadth: RSP / SPY × 100 (2y)",
    "breadth_internals": "Breadth internals: % > 50d / > 200d (12w path & group snapshot)",
    "tech_1w": "Mega-cap tech — 1W Δ (%)",
    "tech_1y": "AI mega-caps, last 52 weeks (rebased = 100)",
    "rotation": "RRG rotation map: RS 13w vs RS 4w vs SPX (4w breadcrumb trails)",
    "miners": "GDX, GDXJ and gold, last 52 weeks (rebased = 100)",
    "gdx_gold": "GDX / gold ratio × 1000 (2y)",
    "gold_real": "Gold vs 10y real yield (inverted, 2y)",
    "gold_silver": "Gold / silver ratio (2y)",
    "copper_gold": "Copper / gold ratio vs UST 10y (2y)",
    "curve": "US Treasury curve snapshots & Δ1W / Δ1M tenor changes (bp)",
    "decomp": "10y decomposition: nominal = real + breakeven (1W Δ, bp)",
    "credit": "Corporate credit OAS (IG / BB / HY, 2y)",
    "corr": "26w rolling return correlation matrix",
    "corr_regimes": "Correlation-regime shifts: 26w ρ(SPX, UST10), ρ(Gold, Real10) & 52w β(GDX, Gold)",
    "fed_path": "CBOT 30-day fed funds futures: implied policy path",
    "regime_history": "Regime score (−8…+8) vs S&P 500 (52w)",
    "regime_heatmap": "Regime cascade heatmap: signal state by week (trailing 12 Fridays)",
    "vol_panel": "Vol surface & VRP: VIX vs SPX RV20 (+ MOVE) & VIX/VIX3M ratio",
    "cot_gold_mm": "Gold: managed-money net pos. (% OI, 3y)",
    "cot_ust10_lev": "10y T-note: leveraged-fund net pos. (% OI, 3y)",
    "cot_es_lev": "S&P e-mini: leveraged-fund net pos. (% OI, 3y)",
    "cot_es_am": "S&P e-mini: asset-manager net pos. (% OI, 3y)",
    "cot_phase": "CFTC Δ4w net positioning vs 4w underlying move (flow-driven labels)",
    "funding": "Funding plumbing: SOFR − IORB (bp), SRF accepted ($B) & dispersion",
    "reserves_gdp": "Reserves / nominal GDP (%, H.4.1 weekly avg vs lagged BEA GDP)",
    "net_liquidity": "Fed Net Liquidity: WALCL − WDTGAL − WLRRAL ($T)",
    "curve_2s10s": "2s10s Treasury curve spread (bp, 2y)",
    "gold_fv": "Gold Δ26w real-return OLS vs 2010–21 fit (%)",
    "gold_waterfall": "Gold Δ26w factor attribution waterfall (pp)",
    "gold_fv_level": "Gold vs Pre-2022 Macro Benchmark (DXY + real 10Y, constant $)",
    "gold_dxy": "Gold (CPI-adjusted $/oz) vs DXY (inverted, ~4y)",
}

LIST_ITEM = re.compile(r"^\s*([-*+]|\d+\.)\s")
SHORTCODE = re.compile(r"^\s*\{\{chart:([^}|]+)(?:\|([^}]*))?\}\}\s*$")
ISO_DATE = re.compile(r"(\d{4}-\d{2}-\d{2})")
THREAD_SEVERITY = {"resolved": 0, "fading": 1, "stable": 2, "building": 3, "escalating": 4}


# ---------------- markdown helpers ----------------
def normalize_lists(md: str) -> str:
    """Adapt CommonMark-style lists to Python-Markdown: 2-space nesting -> 4-space,
    and a blank line before a list that directly follows a paragraph."""
    out: list[str] = []
    prev = ""
    for line in md.splitlines():
        stripped = line.lstrip(" ")
        indent = len(line) - len(stripped)
        if indent and stripped:
            line = " " * (indent * 2) + stripped
        if indent == 0 and LIST_ITEM.match(line) and prev.strip() and not LIST_ITEM.match(prev) \
                and not prev.startswith("#"):
            out.append("")
        out.append(line)
        prev = line
    return "\n".join(out)


def md_html(text: str) -> str:
    return clean_html(markdown.markdown(normalize_lists(text.strip()), extensions=["extra", "sane_lists"]))


def md_inline(text: str) -> str:
    h = clean_html(markdown.markdown(text.strip(), extensions=["extra"]))
    return re.sub(r"^<p>(.*)</p>$", r"\1", h, flags=re.S)


def split_sections(text: str) -> dict[str, dict]:
    """{section id: {"heading", "raw"}} from H2 headings."""
    out: dict[str, dict] = {}
    parts = re.split(r"^##\s+(.+?)\s*$", text, flags=re.M)
    for heading, body in zip(parts[1::2], parts[2::2]):
        h = heading.lower()
        sid = next((s for s, kws in NARRATIVE_SECTIONS if any(k in h for k in kws)), None)
        if sid and body.strip():
            if sid in out:
                out[sid]["raw"] += "\n\n" + body.strip()
            else:
                out[sid] = {"heading": heading.strip(), "raw": body.strip()}
    return out


def split_narrative(text: str) -> dict[str, str]:
    """{section id: html} — kept for tests and simple callers (no shortcode expansion)."""
    return {sid: md_html(sec["raw"]) for sid, sec in split_sections(text).items()}


def parse_timeline(raw: str) -> list[dict]:
    """Top-level bullets that start with an ISO date; indented sub-bullets are folded into their event."""
    events: list[dict] = []
    cur: dict | None = None
    for line in raw.splitlines():
        if not line.strip():
            continue
        indented = line[:1].isspace()
        if not indented and LIST_ITEM.match(line):
            m = ISO_DATE.search(line)
            if not m:
                cur = None
                continue
            body = LIST_ITEM.sub("", line, count=1)
            body = re.sub(r"\*{0,2}" + m.group(1) + r"\*{0,2}\s*[—–:\-·]*\s*", "", body, count=1).strip()
            short = body.split(":", 1)[0] if ":" in body[:60] else body[:48]
            short = re.sub(r"<[^>]+>", "", re.sub(r"[*_`]", "", short)).strip()
            if len(short) > 48:
                short = short[:47].rsplit(" ", 1)[0].rstrip(";,:") + "…"
            cur = {"date": m.group(1), "text": body, "short": short}
            events.append(cur)
        elif indented and cur is not None:
            sub = LIST_ITEM.sub("", line.strip(), count=1).strip()
            sep = " " if cur["text"].rstrip().endswith(":") else "; "
            cur["text"] = cur["text"].rstrip() + sep + sub
    for e in events:
        e["html"] = md_inline(e.pop("text"))
    return events


def parse_chains(raw: str) -> list[list[str]]:
    chains = []
    for line in raw.splitlines():
        if "→" not in line:
            continue
        line = LIST_ITEM.sub("", line, count=1).strip()
        chains.append([md_inline(step) for step in line.split("→") if step.strip()])
    return chains


def word_count(text: str) -> int:
    return len(re.sub(r"\(https?://[^)]+\)", "", text).split())


# ---------------- formatting filters ----------------
def _v(x):
    """Template values may be missing (jinja Undefined) or NaN; treat both as None."""
    if isinstance(x, Undefined):
        return None
    if isinstance(x, float) and (math.isnan(x) or math.isinf(x)):
        return None
    return x


def fmt_level(row: dict) -> str:
    v = _v(row.get("last"))
    if v is None:
        return "–"
    if row["unit"] == "yield":
        return f"{v:.2f}%"
    if row["unit"] == "spread":
        return f"{v * 100:.0f} bp"
    return f"{v:,.2f}"


def fmt_chg(v: float | None, unit: str) -> str:
    v = _v(v)
    if v is None:
        return "–"
    if unit == "price":
        return f"{v:+.2f}%"
    return f"{v:+.0f} bp"


def chg_class(v: float | None, unit: str) -> str:
    v = _v(v)
    if v is None or abs(v) < (0.005 if unit == "price" else 0.5):
        return "flat"
    if unit == "price":
        return "up" if v > 0 else "dn"
    return "rise" if v > 0 else "fall"


def fmt_z(v: float | None) -> str:
    v = _v(v)
    return "–" if v is None else f"{v:+.1f}σ"


def fmt_pct(v: float | None, digits: int = 1) -> str:
    v = _v(v)
    return "–" if v is None else f"{v:+.{digits}f}%"


def fmt_num(v: float | None, digits: int = 0) -> str:
    v = _v(v)
    return "–" if v is None else f"{v:,.{digits}f}"


def fmt_watch_level(v: float | None, unit: str) -> str:
    v = _v(v)
    if v is None:
        return "–"
    return {"yield": f"{v:.2f}%", "spread": f"{v:.0f} bp"}.get(unit, f"{v:,.2f}")


def fmt_distance(v: float | None, unit: str) -> str:
    v = _v(v)
    if v is None:
        return "–"
    return f"{v:+.1f}%" if unit == "price" else f"{v:+.0f} bp"


def trend_tag(row: dict) -> str:
    v50, v200 = _v(row.get("vs_50d")), _v(row.get("vs_200d"))
    if v50 is None or v200 is None:
        return "–"
    if v200 > 0:
        return "Uptrend" if v50 > 0 else "Pullback in uptrend"
    return "Recovering" if v50 > 0 else "Downtrend"


def sort_key_num(val) -> str:
    v = _v(val)
    return "" if v is None else f"{float(v):.6f}"


def sparkline(values: list[float | None], width: int = 140, height: int = 34) -> str:
    pts = [v for v in values if v is not None and not (isinstance(v, float) and (math.isnan(v) or math.isinf(v)))]
    if len(pts) < 2:
        return ""
    lo, hi = min(pts), max(pts)
    span = (hi - lo) or 1.0
    step = width / (len(pts) - 1)
    coords = " ".join(f"{i * step:.1f},{height - 2 - (v - lo) / span * (height - 4):.1f}" for i, v in enumerate(pts))
    trend = "up" if pts[-1] >= pts[0] else "dn"
    return (f'<svg class="spark {trend}" viewBox="0 0 {width} {height}" width="{width}" height="{height}" '
            f'aria-hidden="true"><polyline fill="none" stroke="currentColor" stroke-width="1.6" '
            f'stroke-linecap="round" stroke-linejoin="round" points="{coords}"/></svg>')


# ---------------- cockpit / storytelling helpers ----------------
def _pct_52w(row: dict) -> float | None:
    last, lo, hi = _v(row.get("last")), _v(row.get("lo_52w")), _v(row.get("hi_52w"))
    if last is None or lo is None or hi is None or hi <= lo:
        return None
    return max(0.0, min(100.0, (last - lo) / (hi - lo) * 100.0))


def _scorecard_matrix(keys: list[str], by_key: dict, weekly: pd.DataFrame) -> list[dict]:
    out = []
    for k in keys:
        r = by_key.get(k)
        if not r:
            continue
        sp = sparkline(list(weekly[k].dropna().tail(12)), width=78, height=22) if k in weekly else ""
        z = _v(r.get("z_1w"))
        heat = "heat-hi" if (z is not None and abs(z) >= 2.0) else ("heat-md" if (z is not None and abs(z) >= 1.5) else "")
        out.append({"row": r, "pct_52w": _pct_52w(r), "spark_12w": sp, "heat": heat})
    return out


def _scorecard_positioning(keys: tuple[str, ...], pos_list: list) -> list[dict]:
    by_k = {p["key"]: p for p in (pos_list or []) if isinstance(p, dict) and p.get("key")}
    out: list[dict] = []
    for k in keys:
        p = by_k.get(k)
        if not p or _v(p.get("net_pct_oi")) is None:
            continue
        raw_pct = _v(p.get("pctile_3y"))
        pct_3y = max(0.0, min(100.0, float(raw_pct))) if raw_pct is not None else None
        ser = p.get("series")
        vals = ser.get("values") if isinstance(ser, dict) and isinstance(ser.get("values"), list) else []
        sp = sparkline(vals[-12:], width=78, height=22) if vals else ""
        out.append({
            "key": k,
            "label": str(p.get("label") or k),
            "date": str(p.get("date") or ""),
            "net": _fmt_num_val(p.get("net_pct_oi"), 1, "% OI", signed=True),
            "d1w": _fmt_num_val(p.get("chg_1w_pct_oi"), 1, " pts", signed=True),
            "d4w": _fmt_num_val(p.get("chg_4w_pct_oi"), 1, " pts", signed=True),
            "d1w_cls": "flat",
            "d4w_cls": "flat",
            "z_3y": fmt_z(p.get("z_3y")),
            "pct_3y": pct_3y,
            "quadrant": str(p.get("quadrant") or ""),
            "spark_12w": sp,
        })
    return out


def _history_entries(snapshot: dict, available_desks: list[str] | set[str]) -> list[dict]:
    hist = snapshot.get("history")
    if not isinstance(hist, dict):
        return []
    avail = set(available_desks)
    entries: list[dict] = []
    for did in DESK_IDS:
        raw_items = hist.get(did)
        if not isinstance(raw_items, list):
            continue
        items = [{**it, "svg": _history_svg(it)} for it in raw_items if isinstance(it, dict)]
        if items:
            entries.append({
                "desk_id": did,
                "desk_title": DESK_META[did]["title"],
                "has_page": did in avail,
                "items": items,
            })
    return entries


def _wow_fallback(snapshot: dict, prev_snap: dict | None) -> list[dict]:
    """Lightweight WoW State-Change Ledger when snapshot.json has no precomputed wow_ledger."""
    if not isinstance(prev_snap, dict):
        return []
    rows: list[dict] = []
    pr, cr = prev_snap.get("regime") or {}, snapshot.get("regime") or {}
    if cr.get("score") is not None and pr.get("score") is not None:
        d = int(cr["score"]) - int(pr["score"])
        flips = len(snapshot.get("regime_flips") or [])
        rows.append({
            "metric": "Market regime",
            "prev": f"{pr.get('label', '–')} ({pr['score']:+d})",
            "cur": f"{cr.get('label', '–')} ({cr['score']:+d})",
            "delta": f"{d:+d}",
            "note": f"{flips} flip(s)" if flips else "unchanged",
            "tone": "up" if d > 0 else ("dn" if d < 0 else "flat"),
        })
    pl, cl = prev_snap.get("liquidity") or {}, snapshot.get("liquidity") or {}
    if cl.get("score") is not None and pl.get("score") is not None:
        d = int(cl["score"]) - int(pl["score"])
        rows.append({
            "metric": "Liquidity plumbing",
            "prev": f"{pl.get('label', '–')} ({pl['score']:+d})",
            "cur": f"{cl.get('label', '–')} ({cl['score']:+d})",
            "delta": f"{d:+d}",
            "note": (cl.get("curve_regime") or {}).get("label", ""),
            "tone": "up" if d > 0 else ("dn" if d < 0 else "flat"),
        })
    p_by = {r["key"]: r for r in prev_snap.get("instruments", []) if isinstance(r, dict) and r.get("key")}
    c_by = {r["key"]: r for r in snapshot.get("instruments", []) if isinstance(r, dict) and r.get("key")}
    for k, label in (("spx", "S&P 500"), ("ust10", "UST 10Y"), ("us2s10s", "2s10s spread"),
                     ("hy_oas", "HY OAS"), ("vix", "VIX"), ("dxy", "DXY"), ("gold", "Gold"), ("gdx", "GDX"), ("nifty", "Nifty 50")):
        p, c = p_by.get(k), c_by.get(k)
        if not p or not c or _v(c.get("last")) is None or _v(p.get("last")) is None:
            continue
        unit = c.get("unit", "price")
        chg = _v(c.get("chg_1w"))
        rows.append({
            "metric": label,
            "prev": fmt_level(p),
            "cur": fmt_level(c),
            "delta": fmt_chg(chg, unit),
            "note": fmt_z(c.get("z_1w")),
            "tone": chg_class(chg, unit),
        })
    return rows


def _thread_ribbons(threads: list[dict]) -> tuple[list[str], list[dict]]:
    if not threads:
        return [], []
    all_weeks: list[str] = sorted({
        str(u.get("week"))
        for t in threads if isinstance(t, dict)
        for u in (t.get("updates") or []) if isinstance(u, dict) and u.get("week")
    })
    recent_weeks = all_weeks[-6:]
    enriched = []
    for t in threads:
        if not isinstance(t, dict):
            continue
        ups = [u for u in (t.get("updates") or []) if isinstance(u, dict)]
        by_w = {str(u.get("week")): str(u.get("status", "stable")) for u in ups if u.get("week")}
        ribbon = [{"week": w, "short": w[-3:], "status": by_w.get(w)} for w in recent_weeks]
        prev_st = ups[-2].get("status") if len(ups) >= 2 else None
        cur_st = t.get("status") or (ups[-1].get("status") if ups else "stable")
        delta_tag = None
        if len(ups) == 1:
            delta_tag = "new"
        elif prev_st and prev_st != cur_st:
            p_sev = THREAD_SEVERITY.get(prev_st, 2)
            c_sev = THREAD_SEVERITY.get(cur_st, 2)
            if c_sev > p_sev:
                delta_tag = "escalated"
            elif c_sev < p_sev:
                delta_tag = "cooled"
        enriched.append(t | {"ribbon": ribbon, "prev_status": prev_st, "delta_tag": delta_tag})
    return recent_weeks, enriched


# ---------------- week discovery ----------------
def list_weeks(reports: Path) -> list[str]:
    if not reports.exists():
        return []
    return sorted(p.name for p in reports.iterdir()
                  if p.is_dir() and WEEK_RE.match(p.name) and (p / "snapshot.json").exists())


def public_weeks(reports: Path) -> list[str]:
    from .check import publish_blockers  # check.py imports render.py, so import here

    weeks = list_weeks(reports)
    out = []
    for w in weeks:
        why = publish_blockers(reports / w, strict=(w == weeks[-1]))
        if why:
            logger.warning("Not publishing %s: %s", w, "; ".join(why[:5]))
        else:
            out.append(w)
    return out


def read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def week_summary(week_dir: Path) -> dict:
    snap = read_json(week_dir / "snapshot.json", {}) or {}
    nar = week_dir / "narrative.md"
    secs = split_sections(nar.read_text()) if nar.exists() else {}
    by_key = {r["key"]: r for r in snap.get("instruments", [])}
    reg = snap.get("regime") or {}
    return {
        "week": week_dir.name, "asof": snap.get("asof"),
        "thesis": md_inline(secs["thesis"]["raw"]) if "thesis" in secs else "",
        "regime_label": reg.get("label"), "regime_score": reg.get("score"),
        "spx_1w": by_key.get("spx", {}).get("chg_1w"), "gold_1w": by_key.get("gold", {}).get("chg_1w"),
        "ust10_1w": by_key.get("ust10", {}).get("chg_1w"),
        "deepdive": secs.get("deepdive", {}).get("heading", "").split(":", 1)[-1].strip(),
        "weekly_playlist": _load_weekly_playlist(week_dir),
    }


# ---------------- main render ----------------
class Story:
    """Narrative sections rendered to HTML, with chart shortcodes expanded into figures."""

    def __init__(self, text: str, snapshot: dict, weekly: pd.DataFrame, figs: dict):
        self.sections = split_sections(text) if text else {}
        self.snapshot, self.weekly, self.figs = snapshot, weekly, figs
        self.used: set[str] = set()
        self.html: dict[str, str] = {}
        self.chart_counts: dict[str, int] = {}
        self.section_charts: dict[str, set[str]] = {}
        self.unknown_shortcodes: list[str] = []
        for sid, sec in self.sections.items():
            if sid in ("timeline", "transmission", "thesis"):
                continue
            self.html[sid] = self._render(sid, sec["raw"])

    def _render(self, sid: str, raw: str) -> str:
        blocks: dict[str, str] = {}
        lines = []
        for line in raw.splitlines():
            m = SHORTCODE.match(line)
            if not m:
                lines.append(line)
                continue
            spec, caption = m.group(1).strip(), (m.group(2) or "").strip()
            fid = spec if spec in self.figs else None
            if fid is None:
                fig = charts.dynamic(spec, self.snapshot, self.weekly)
                if fig is not None:
                    fid = "sc_" + re.sub(r"[^a-z0-9]+", "_", spec.lower())
                    self.figs[fid] = fig
            if fid is None:
                self.unknown_shortcodes.append(spec)
                continue
            self.used.add(fid)
            self.section_charts.setdefault(sid, set()).add(fid)
            token = f"SCBLOCK{len(blocks)}X{sid}"
            blocks[token] = figure_html(fid, caption or CHART_TITLES.get(fid, ""), fid in ("corr", "rotation"))
            self.chart_counts[sid] = self.chart_counts.get(sid, 0) + 1
            lines += ["", f"<div>{token}</div>", ""]
        out = md_html("\n".join(lines))
        for token, fig_html in blocks.items():
            out = out.replace(f"<div>{token}</div>", fig_html)
        return out

    def words(self, sid: str) -> int:
        return word_count(self.sections.get(sid, {}).get("raw", ""))


def figure_html(fid: str, title: str, wide: bool = False) -> str:
    inner = f'<div class="chart{" chart-wide" if wide else ""}" data-fig="{html.escape(fid)}"></div>'
    if wide:
        inner = f'<div class="scroll">{inner}</div>'
    return f'<figure class="chart-card"><figcaption>{html.escape(title)}</figcaption>{inner}</figure>'


def minutes(words: int, charts_n: int = 0, tables_n: int = 0) -> int:
    """Reading budget: analytical prose ~180 wpm, ~1.2 min to study a chart, ~1.5 min per table."""
    return max(1, round(words / 180 + charts_n * 1.2 + tables_n * 1.5))


def _make_template_env(template_dir: Path) -> Environment:
    env = Environment(loader=FileSystemLoader(template_dir), autoescape=select_autoescape(["html", "j2"]))
    env.filters.update(level=fmt_level, chg=fmt_chg, cls=chg_class, z=fmt_z, pct=fmt_pct, num=fmt_num,
                       wlevel=fmt_watch_level, dist=fmt_distance, trend=trend_tag, sortnum=sort_key_num,
                       gdp_q=fmt_gdp_quarter)
    env.globals.update(figure=figure_html, titles=CHART_TITLES, spark_svg=sparkline)
    return env


def _build_week_bundle(week_dir: Path, template_dir: Path, playbook: Path | None = None,
                       weeks: list[str] | None = None, *, embed_unlisted: bool = True):
    """Build template, serialized charts, context, snapshot, raw figs, and desk editions for a week."""
    snapshot = json.loads((week_dir / "snapshot.json").read_text(encoding="utf-8"))
    weekly = pd.read_csv(week_dir / "weekly_closes.csv", index_col=0, parse_dates=True)
    narrative_path = week_dir / "narrative.md"
    text = narrative_path.read_text(encoding="utf-8") if narrative_path.exists() else ""

    rows = snapshot["instruments"]
    by_key = {r["key"]: r for r in rows}
    units = {r["key"]: r["unit"] for r in rows}
    groups: dict[str, list[dict]] = {}
    for r in rows:
        groups.setdefault(r["group"], []).append(r)
    if "megacap_tech" in groups:
        groups["megacap_tech"].sort(key=lambda r: -(r["chg_1w"] if r["chg_1w"] is not None else -1e9))

    sections = split_sections(text) if text else {}
    events = parse_timeline(sections.get("timeline", {}).get("raw", ""))
    figs = charts.build_all(snapshot, weekly, events)
    story = Story(text, snapshot, weekly, figs)

    reports = week_dir.parent
    weeks = list_weeks(reports) if weeks is None else weeks
    idx = weeks.index(week_dir.name) if week_dir.name in weeks else -1
    prev_week = weeks[idx - 1] if idx > 0 else None
    next_week = weeks[idx + 1] if 0 <= idx < len(weeks) - 1 else None
    prev_snap = read_json(reports / prev_week / "snapshot.json") if prev_week else None

    threads_raw = read_json(week_dir / "threads.json")
    threads_carried = False
    if threads_raw is None and prev_week:
        threads_raw, threads_carried = read_json(reports / prev_week / "threads.json"), True
    thread_weeks, thread_rows = _thread_ribbons((threads_raw or {}).get("threads", []))

    watch = read_json(week_dir / "watch.json", {}) or {}
    wl = snapshot.get("watchlist") or {}

    smap = storymap.load(week_dir / "map.json") or {}
    mind_src = storymap.mindmap_source(smap["mindmap"]) if isinstance(smap.get("mindmap"), dict) else ""
    causal_src, causal_events = "", []
    if isinstance(smap.get("causal"), dict):
        causal_src = storymap.causal_source(smap["causal"], by_key, "chg_1w")
        causal_events = storymap.event_sources(smap["causal"])
    elif (fb := storymap.from_chains(sections.get("transmission", {}).get("raw", ""))):
        causal_src = storymap.chains_source(fb)  # older weeks: the Transmission chains as a graph

    wow_ledger = snapshot.get("wow_ledger")
    if not isinstance(wow_ledger, list):
        wow_ledger = _wow_fallback(snapshot, prev_snap)

    liq = snapshot.get("liquidity")
    sofr_rates = snapshot.get("sofr_rates") or (liq.get("sofr_rates") if isinstance(liq, dict) else None)
    pos_list = snapshot.get("positioning", [])
    cot_phase_rows = [p for p in pos_list if isinstance(p, dict) and p.get("quadrant")]

    deep_heading = sections.get("deepdive", {}).get("heading", "Deep dive")
    deep_title = deep_heading.split(":", 1)[1].strip() if ":" in deep_heading else ""
    macro_set = ({"fed_path", "curve", "credit", "funding", "reserves_gdp", "cot_phase"} & set(figs))
    regime_set = ({"regime_history", "regime_heatmap", "vol_panel", "corr_regimes"} & set(figs))
    eq_set = ({"equities", "breadth", "breadth_internals", "tech_1w", "tech_1y", "rotation"} & set(figs))
    metals_set = ({"gold_real", "miners", "gdx_gold", "cot_gold_mm", "gold_fv", "gold_waterfall"} & set(figs))
    builtin_rendered = (
        {"week_context", "z_dist", "net_liquidity", "curve_2s10s", "gold_fv_level", "gold_dxy", "corr", "gold_silver", "copper_gold"}
        | macro_set | regime_set | eq_set | metals_set
    )
    deep_extra = story.section_charts.get("deepdive", set()) - builtin_rendered
    macro_charts = len(macro_set | (story.section_charts.get("macro", set()) - builtin_rendered))
    regime_charts = len(regime_set | (story.section_charts.get("regime", set()) - builtin_rendered))
    eq_charts = len(eq_set | (story.section_charts.get("equities", set()) - builtin_rendered)
                    | (story.section_charts.get("tech", set()) - builtin_rendered)
                    | (story.section_charts.get("setups", set()) - builtin_rendered))
    metals_charts = len(metals_set | (story.section_charts.get("metals", set()) - builtin_rendered))
    macro_tables = 3 if isinstance(liq, dict) else 2
    section_minutes = {
        "onepage": minutes(story.words("thesis") + story.words("brief") + story.words("timeline")
                           + story.words("transmission"), 1 + int("z_dist" in figs) + bool(mind_src) + bool(causal_src), 2),
        "watchlist": minutes(story.words("watchlist") + story.words("diversification"), 0, 2),
        "macro": minutes(story.words("macro"), macro_charts, macro_tables),
        "regime": minutes(story.words("regime"), regime_charts, 1),
        "equities": minutes(story.words("equities") + story.words("tech") + story.words("setups"), eq_charts, 3),
        "metals": minutes(story.words("metals"), metals_charts, 1),
        "deepdive": minutes(story.words("deepdive"), len(deep_extra)),
        "threads": minutes(sum(len((t.get("updates") or [{}])[-1].get("text", "").split())
                               for t in thread_rows), 0, 0),
        "calendar": minutes(story.words("calendar"), 0, 1),
    }

    env = _make_template_env(template_dir)
    tpl = env.get_template("dashboard.html.j2")

    spark = {}
    for k in wl.get("featured", []):
        if k in weekly:
            spark[k] = sparkline(list(weekly[k].dropna().tail(26)))
    playbook_html = md_html(playbook.read_text(encoding="utf-8")) if playbook and playbook.exists() else ""

    published_video = load_published_video(week_dir, embed_unlisted=embed_unlisted)
    weekly_playlist = _load_weekly_playlist(week_dir)
    desk_editions = load_desk_editions(week_dir)
    available_desks = [d for d in DESK_IDS if d in desk_editions]
    desk_video_ready = [
        did for did in DESK_IDS
        if load_published_video(week_dir, desk_id=did, embed_unlisted=False) is not None
    ]
    overview = load_overview(week_dir)
    if overview is None and desk_editions:
        overview = {}
    if isinstance(overview, dict) and desk_editions:
        cards = []
        for did in DESK_IDS:
            dj = desk_editions.get(did)
            if not dj:
                continue
            badge = ""
            for b in dj.get("meta_badges") or []:
                if isinstance(b, dict) and str(b.get("label", "")).lower() == "score":
                    badge = str(b.get("value") or "")
                    break
            cards.append({
                "desk_id": did,
                "mode": dj.get("mode", "active"),
                "score_badge": badge,
                "thesis_one_liner": str(dj.get("thesis_headline") or ""),
            })
        overview = overview | {"desk_cards": cards}

    liq_pill_summary = ""
    if isinstance(liq, dict):
        parts_lp: list[str] = []
        srf_latest = ((liq.get("meta") or {}).get("srf_latest") or {})
        if srf_latest.get("accepted_b") is not None:
            sb = float(srf_latest["accepted_b"])
            parts_lp.append("SRF $0" if sb == 0 else f"SRF ${sb:.1f}B")
        sr_latest = (sofr_rates.get("latest") if isinstance(sofr_rates, dict) else None) or {}
        if sr_latest.get("sofr_disp_bp") is not None:
            disp_bp = float(sr_latest["sofr_disp_bp"])
            dpct = sr_latest.get("disp_pctile_1y")
            if isinstance(dpct, (int, float)) and not isinstance(dpct, bool):
                d_tag = "mild drift" if 60 <= float(dpct) <= 90 else ("deviation" if float(dpct) > 90 else "normal")
                parts_lp.append(f"{disp_bp:.0f} bp {d_tag}")
            else:
                parts_lp.append(f"disp {disp_bp:.0f} bp")
        if not parts_lp:
            rg_latest = ((liq.get("meta") or {}).get("reserves_gdp_latest") or {})
            if rg_latest.get("pct") is not None:
                parts_lp.append(f"Reserves {float(rg_latest['pct']):.2f}%")
        liq_pill_summary = " · ".join(parts_lp)

    pack_groups: list[dict] = []
    pack_seen: set[str] = set(FLAGSHIP_CHART_IDS)
    for title, did, cids in PACK_GROUPS:
        present = [cid for cid in cids if cid in figs and cid not in pack_seen]
        if present:
            pack_groups.append({"title": title, "desk_id": did, "charts": present})
            pack_seen.update(present)
    pack_charts_count = sum(len(g["charts"]) for g in pack_groups)
    flagship_present = [cid for cid in FLAGSHIP_CHART_IDS if cid in figs]

    # Replace inline story shortcodes for charts already mounted in flagship/chart-pack/regime-charts to prevent duplicate IDs.
    dedup_story_html = dict(story.html)
    _sc_fig_re = re.compile(
        r'<figure class="chart-card"><figcaption>([^<]*)</figcaption>'
        r'(?:<div class="scroll">)?<div class="chart[^"]*" data-fig="([^"]+)"></div>(?:</div>)?</figure>'
    )
    flagship_set = set(flagship_present)
    regime_chart_ids = [cid for cid in ("regime_heatmap", "regime_history") if cid in figs]
    regime_chart_set = set(regime_chart_ids)
    all_mounted = pack_seen | regime_chart_set
    for sid_k, raw_h in dedup_story_html.items():
        if "data-fig=" in raw_h:
            dedup_story_html[sid_k] = _sc_fig_re.sub(
                lambda m: (
                    f'<p class="muted" style="font-size:0.82rem"><em>Chart: <a href="'
                    f'{"dashboard.html#charts" if m.group(2) in flagship_set else ("#regime-charts" if m.group(2) in regime_chart_set else "dashboard.html#chart-pack")}'
                    f'">{m.group(1)}</a></em></p>'
                    if m.group(2) in all_mounted else m.group(0)
                ),
                raw_h,
            )

    from .us_calendar import last_us_session

    asof_ts = pd.Timestamp(snapshot["asof"])
    us_last = f"{last_us_session(asof_ts):%Y-%m-%d}"
    spx_last = (by_key.get("spx") or {}).get("last_date")
    is_ny_holiday_us_closed = bool(
        asof_ts.month == 1 and asof_ts.day == 1 and spx_last and int(spx_last[:4]) < asof_ts.year
    )
    ytd_label = f"FY {spx_last[:4]}" if is_ny_holiday_us_closed else "YTD"
    if is_ny_holiday_us_closed:
        ytd_note = (
            f"US markets were closed {snapshot['asof']}; US {ytd_label} columns reflect full-year {spx_last[:4]} through {spx_last}."
        )
    elif us_last != snapshot["asof"]:
        ytd_note = f"US markets were closed on {snapshot['asof']}; US figures are as of {us_last}."
    else:
        ytd_note = ""
    exceptions = [
        r for r in rows
        if r["last_date"] != snapshot["asof"]
        and not (us_last != snapshot["asof"] and r["last_date"] == us_last)
    ]

    ctx = dict(
        s=snapshot, groups=groups, group_labels=snapshot["groups"]["labels"], group_order=snapshot["groups"]["order"],
        published_video=published_video, weekly_playlist=weekly_playlist,
        available_desks=available_desks, desk_video_ready=desk_video_ready,
        desk_ids=DESK_IDS, desk_meta=DESK_META, overview=overview,
        week_ahead_days=_group_week_ahead_by_day(snapshot.get("week_ahead")),
        liq_pill_summary=liq_pill_summary,
        ytd_label=ytd_label, ytd_note=ytd_note,
        flagship_charts=flagship_present,
        pack_groups=pack_groups,
        pack_charts_count=pack_charts_count,
        pack_chart_ids=sorted(pack_seen),
        by_key=by_key, units=units,
        scorecard=[by_key[k] for k in SCORECARD if k in by_key],
        scorecard_matrix=_scorecard_matrix(STATE_MATRIX_KEYS, by_key, weekly),
        scorecard_positioning=_scorecard_positioning(STATE_MATRIX_POS_KEYS, pos_list),
        history_entries=_history_entries(snapshot, available_desks),
        surprises=[by_key[k] for k in snapshot.get("surprises", []) if k in by_key],
        screen=analytics.sector_view(rows),
        regime=snapshot.get("regime"), flips={f["name"]: f for f in snapshot.get("regime_flips", [])},
        prev_regime=(snapshot.get("regime_history") or [{}, {}])[-2] if len(snapshot.get("regime_history") or []) > 1 else {},
        miners_beta=snapshot.get("miners_beta", {}),
        exceptions=exceptions,
        story=dedup_story_html, thesis=md_inline(sections["thesis"]["raw"]) if "thesis" in sections else "",
        events=events, chains=parse_chains(sections.get("transmission", {}).get("raw", "")),
        deep_title=deep_title, used=story.used,
        watchlist_featured=[by_key[k] for k in wl.get("featured", []) if k in by_key],
        watchlist_rows=[by_key[k] for k in wl.get("rows", []) if k in by_key],
        spark=spark, threads=thread_rows, thread_weeks=thread_weeks, threads_carried=threads_carried,
        watch_next=analytics.watch_distance(watch.get("items", []), by_key, units),
        scorecard_prev=snapshot.get("watch_scorecard", {}),
        positioning={p["key"]: p for p in pos_list if isinstance(p, dict) and p.get("key")},
        cot_phase_rows=cot_phase_rows,
        macro=snapshot.get("macro", []), fed=snapshot.get("fed_path"),
        liquidity=liq, sofr_rates=sofr_rates, gold_fv=snapshot.get("gold_fv"),
        vol_context=snapshot.get("vol") or snapshot.get("vol_context"),
        corr_breaks=snapshot.get("corr_breaks"),
        breadth_internals=snapshot.get("breadth_internals"),
        contradictions=snapshot.get("contradictions") or [],
        wow_ledger=wow_ledger,
        divers=snapshot.get("diversification", {}),
        minutes=section_minutes, total_minutes=sum(section_minutes.values()),
        prev_week=prev_week, next_week=next_week, playbook=playbook_html,
        plotly_url=charts.PLOTLYJS_URL, plotly_sri=charts.PLOTLYJS_SRI, unknown_shortcodes=story.unknown_shortcodes,
        mind_src=mind_src, causal_src=causal_src, causal_events=causal_events, causal_mapped=bool(smap.get("causal")),
        mermaid_url=MERMAID_URL, mermaid_sri=MERMAID_SRI,
    )
    dash_ids = set(flagship_present) | set(pack_seen)
    fig_json = {k: charts.to_json(charts.apply_editorial_theme(f)) for k, f in figs.items() if k in dash_ids}
    story_ids = {fid for h in dedup_story_html.values() for fid in re.findall(r'data-fig="([^"]+)"', h)}
    regime_ids = set(regime_chart_ids) | story_ids
    regime_fig_json = {k: charts.to_json(charts.apply_editorial_theme(f)) for k, f in figs.items() if k in regime_ids}
    ctx["regime_charts"] = regime_chart_ids
    ctx["regime_fig_json"] = regime_fig_json
    return tpl, fig_json, ctx, snapshot, figs, desk_editions


def _sibling_desk_href(reports: Path, week: str | None, desk_id: str) -> str | None:
    if not week:
        return None
    if (reports / week / "desks" / f"{desk_id}.json").is_file():
        return f"../{week}/{desk_id}.html"
    return f"../{week}/dashboard.html"


def _fmt_num_val(val, digits: int = 1, suffix: str = "", signed: bool = False) -> str:
    if not isinstance(val, (int, float)) or isinstance(val, bool) or not math.isfinite(float(val)):
        return "–"
    fmt = f"{{:{'+' if signed else ''},.{digits}f}}{suffix}"
    return fmt.format(float(val))


def _pos_ref_rows(positioning: dict, keys: tuple[str, ...]) -> list[dict]:
    rows: list[dict] = []
    for k in keys:
        p = positioning.get(k)
        if not isinstance(p, dict) or p.get("net_pct_oi") is None:
            continue
        p_unit = p.get("price_unit")
        px4 = p.get("price_chg_4w")
        if isinstance(px4, (int, float)) and not isinstance(px4, bool) and math.isfinite(float(px4)):
            px_str = f"{float(px4):+.0f} bp" if p_unit in ("yield", "spread") else f"{float(px4):+.1f}%"
        else:
            px_str = "–"
        if k in ("ust2_lev", "ust10_lev", "ust30_lev"):
            note = "Inverse price: futures ↑ = lower yield"
        else:
            note = "Inverse price: spot ↑ = weaker currency" if p.get("inverse_price") else ""
        rows.append({
            "label": str(p.get("label") or k),
            "net": _fmt_num_val(p.get("net_pct_oi"), 1, "% OI", signed=True),
            "d1w": _fmt_num_val(p.get("chg_1w_pct_oi"), 1, " pts", signed=True),
            "d4w": _fmt_num_val(p.get("chg_4w_pct_oi"), 1, " pts", signed=True),
            "pctile": f"p{round(float(p['pctile_3y']))}" if isinstance(p.get("pctile_3y"), (int, float)) and not isinstance(p.get("pctile_3y"), bool) else "–",
            "px4": px_str,
            "quadrant": str(p.get("quadrant") or ""),
            "date": str(p.get("date") or ""),
            "note": note,
        })
    return rows


def _inst_ref_rows(items: list[dict], *, spread_to_bp: bool = False) -> list[dict]:
    out: list[dict] = []
    for r in items:
        if not isinstance(r, dict):
            continue
        unit = r.get("unit", "price")
        last_v = r.get("last")
        if spread_to_bp and unit == "spread" and isinstance(last_v, (int, float)) and not isinstance(last_v, bool):
            last_str = f"{float(last_v) * 100:,.0f} bp"
        elif r.get("key") == "hy_ig_ratio" and isinstance(last_v, (int, float)) and not isinstance(last_v, bool):
            last_str = f"{float(last_v):.2f}x"
        else:
            last_str = fmt_level(r)
        out.append({
            "label": str(r.get("label") or r.get("key") or ""),
            "prelim": bool(r.get("prelim")),
            "stale": bool(r.get("stale")),
            "last_date": str(r.get("last_date") or ""),
            "last": last_str,
            "chg_1w": fmt_chg(r.get("chg_1w"), unit),
            "chg_1m": fmt_chg(r.get("chg_1m"), unit),
            "chg_3m": fmt_chg(r.get("chg_3m"), unit),
            "chg_ytd": fmt_chg(r.get("chg_ytd"), unit),
            "z_1w": fmt_z(r.get("z_1w")),
            "vs_200d": fmt_pct(r.get("vs_200d")) if unit == "price" else "–",
        })
    return out


def _build_desk_reference(
    desk_id: str,
    snapshot: dict,
    desk: dict,
    by_key: dict,
    groups: dict,
    positioning: dict,
) -> dict | None:
    """Build null-safe reference tables + internal score metadata for a desk page's collapsed <details>."""
    if desk_id == "liquidity":
        return None
    sections: list[dict] = []
    score_label = ""
    score_value = ""
    score_meta = ""
    delta_note = str(desk.get("score_delta_note") or "") if isinstance(desk, dict) else ""

    if desk_id == "equities":
        reg = snapshot.get("regime") if isinstance(snapshot.get("regime"), dict) else None
        if reg and reg.get("score") is not None:
            sc = int(reg["score"])
            score_label = "Regime Score:"
            score_value = f"{sc:+d}/{reg.get('max', 8)}" if sc != 0 else f"0/{reg.get('max', 8)}"
            score_meta = str(reg.get("label") or "")
        bi = snapshot.get("breadth_internals") if isinstance(snapshot.get("breadth_internals"), dict) else None
        if bi:
            bk = (bi.get("buckets") or bi.get("groups") or {}) if isinstance(bi.get("buckets") or bi.get("groups"), dict) else {}
            kpis: list[dict] = []
            for key, lbl in (("sectors", "Sectors"), ("industries", "Industries"), ("megacaps", "Mega-caps"), ("megacap_tech", "Mega-caps")):
                b = bk.get(key)
                if not isinstance(b, dict):
                    continue
                v50 = b.get("pct_50d") if b.get("pct_50d") is not None else b.get("pct_above_50d")
                v200 = b.get("pct_200d") if b.get("pct_200d") is not None else b.get("pct_above_200d")
                if v50 is not None:
                    kpis.append({"label": f"{lbl} >50d", "value": _fmt_num_val(v50, 0, "%")})
                if v200 is not None:
                    kpis.append({"label": f"{lbl} >200d", "value": _fmt_num_val(v200, 0, "%")})
            if bi.get("sector_disp_sd") is not None:
                kpis.append({"label": "1W disp. SD", "value": _fmt_num_val(bi.get("sector_disp_sd"), 2, "%")})
            if bi.get("avg_sector_corr_13w") is not None:
                kpis.append({"label": "Avg 13w sector ρ", "value": _fmt_num_val(bi.get("avg_sector_corr_13w"), 2)})
            if bi.get("etf_hi_52w") is not None and bi.get("etf_lo_52w") is not None:
                kpis.append({"label": "52w Hi − Lo", "value": f"{int(bi['etf_hi_52w']) - int(bi['etf_lo_52w'])}"})
            if kpis:
                sections.append({"kind": "kpis", "title": "Breadth Internals", "items": kpis})
        eq_rows = [by_key[k] for k in ("spx", "ndx", "dji", "rut", "vix") if k in by_key]
        for gk in ("sectors", "industries", "megacap_tech"):
            eq_rows.extend(groups.get(gk) or [])
        if eq_rows:
            sections.append({
                "kind": "inst", "title": "US Indices, Sectors, Industries & Mega-Caps",
                "rows": _inst_ref_rows(eq_rows), "cols": ("last", "1w", "z", "1m", "ytd", "v200"),
            })
        pos = _pos_ref_rows(positioning, ("es_am", "es_lev", "ndx_lev"))
        if pos:
            sections.append({"kind": "pos", "title": "Equity Futures Positioning (CFTC)", "rows": pos})

    elif desk_id == "rates":
        decomp = snapshot.get("decomp_10y") if isinstance(snapshot.get("decomp_10y"), dict) else None
        liq = snapshot.get("liquidity") if isinstance(snapshot.get("liquidity"), dict) else None
        cr = liq.get("curve_regime") if isinstance(liq, dict) and isinstance(liq.get("curve_regime"), dict) else None
        rkpis: list[dict] = []
        if decomp:
            rkpis.extend([
                {"label": "10Y 1W Δ", "value": fmt_chg(decomp.get("nominal_bp"), "yield")},
                {"label": "Real 1W Δ", "value": fmt_chg(decomp.get("real_bp"), "yield")},
                {"label": "Breakeven 1W Δ", "value": fmt_chg(decomp.get("breakeven_bp"), "yield")},
            ])
        if cr:
            if cr.get("spread_bp") is not None:
                rkpis.append({"label": "2s10s Spread", "value": _fmt_num_val(cr.get("spread_bp"), 0, " bp")})
            if cr.get("d3m_bp") is not None:
                rkpis.append({"label": "2s10s Δ3M", "value": _fmt_num_val(cr.get("d3m_bp"), 0, " bp", signed=True)})
            if cr.get("shape"):
                rkpis.append({"label": "Curve Shape", "value": str(cr["shape"])})
        if rkpis:
            sections.append({"kind": "kpis", "title": "10Y Decomposition & Curve Regime", "items": rkpis})
        curve = snapshot.get("curve") if isinstance(snapshot.get("curve"), dict) else None
        if curve and isinstance(curve.get("series"), dict) and curve.get("labels"):
            ser_names = [sn for sn in ("Now", "1W ago", "1M ago", "1Y ago") if isinstance(curve["series"].get(sn), list)]
            if ser_names:
                crows = []
                for idx_t, lbl in enumerate(curve["labels"]):
                    vals = [
                        _fmt_num_val(curve["series"][sn][idx_t], 2, "%")
                        if idx_t < len(curve["series"][sn]) else "–"
                        for sn in ser_names
                    ]
                    crows.append({"tenor": str(lbl), "vals": vals})
                sections.append({"kind": "matrix", "title": "US Treasury Curve Snapshots", "headers": ["Tenor", *ser_names], "rows": crows})
        rate_rows = groups.get("rates") or []
        if rate_rows:
            sections.append({
                "kind": "inst", "title": "Rates, Real Yields & Breakevens",
                "rows": _inst_ref_rows(rate_rows), "cols": ("last", "1w", "1m", "ytd"),
            })
        fed = snapshot.get("fed_path") if isinstance(snapshot.get("fed_path"), dict) else None
        if fed and fed.get("labels") and isinstance(fed.get("series"), dict) and isinstance(fed["series"].get("now"), list):
            frows = []
            hp = fed.get("hikes_priced") or []
            cb = fed.get("chg_1w_bp") or []
            for i, lbl in enumerate(fed["labels"]):
                frows.append([
                    str(lbl),
                    _fmt_num_val(fed["series"]["now"][i], 3, "%") if i < len(fed["series"]["now"]) else "–",
                    _fmt_num_val(hp[i], 2, signed=True) if i < len(hp) else "–",
                    fmt_chg(cb[i], "yield") if i < len(cb) else "–",
                ])
            sections.append({
                "kind": "grid", "title": "Implied Policy Path (CBOT FF Futures)",
                "headers": ["Month", "Implied Avg", "Hikes vs EFFR", "Δ1W"], "rows": frows,
            })
        macro = snapshot.get("macro") if isinstance(snapshot.get("macro"), list) else []
        if macro:
            mrows = []
            for m in macro:
                if not isinstance(m, dict):
                    continue
                dig = 1 if m.get("digits") is None else int(m["digits"])
                mrows.append([
                    str(m.get("label") or m.get("key") or ""),
                    _fmt_num_val(m.get("last"), dig),
                    str(m.get("period") or ""),
                    _fmt_num_val(m.get("prev"), dig),
                    _fmt_num_val(m.get("chg"), dig, signed=True),
                    _fmt_num_val(m.get("avg_12"), dig),
                ])
            if mrows:
                sections.append({
                    "kind": "grid", "title": "Macro Pulse",
                    "headers": ["Indicator", "Latest", "Period", "Prior", "Δ", "12-pt avg"], "rows": mrows,
                })
        pos = _pos_ref_rows(positioning, ("ust2_lev", "ust10_lev", "ust30_lev"))
        if pos:
            sections.append({"kind": "pos", "title": "Treasury Futures Positioning (CFTC)", "rows": pos})

    elif desk_id == "credit-vol":
        vol = (snapshot.get("vol") or snapshot.get("vol_context")) if isinstance(snapshot.get("vol") or snapshot.get("vol_context"), dict) else None
        if vol:
            vg = vol.get("gauges") if isinstance(vol.get("gauges"), dict) else {}
            vkpis: list[dict] = []
            for k, lbl, dg, sgn in (("vix", "VIX", 2, False), ("rv20", "RV20", 1, False), ("vrp", "VRP", 1, True), ("vix_vix3m_last", "VIX/VIX3M", 2, False)):
                if vol.get(k) is not None:
                    vkpis.append({"label": lbl, "value": _fmt_num_val(vol.get(k), dg, signed=sgn)})
            for gk, gl in (("move", "MOVE"), ("vvix", "VVIX"), ("vix9d", "VIX9D"), ("vix6m", "VIX6M")):
                gv = vg.get(gk)
                if isinstance(gv, dict) and gv.get("last") is not None:
                    pct = f" (p{round(float(gv['pctile_52w']))})" if isinstance(gv.get("pctile_52w"), (int, float)) and not isinstance(gv.get("pctile_52w"), bool) else ""
                    vkpis.append({"label": gl, "value": f"{_fmt_num_val(gv.get('last'), 2)}{pct}"})
            if vkpis:
                sections.append({"kind": "kpis", "title": "Volatility Surface & VRP", "items": vkpis})
        credit_rows = groups.get("credit") or []
        if credit_rows:
            sections.append({
                "kind": "inst", "title": "Corporate Credit OAS (bp) & Ratios",
                "rows": _inst_ref_rows(credit_rows, spread_to_bp=True), "cols": ("last", "1w", "1m", "3m", "ytd"),
            })
        etf_rows = groups.get("bond_etfs") or []
        if etf_rows:
            sections.append({
                "kind": "inst", "title": "Credit & Duration ETFs",
                "rows": _inst_ref_rows(etf_rows), "cols": ("last", "1w", "1m", "ytd", "v200"),
            })
        stress_macro = [
            m for m in (snapshot.get("macro") or [])
            if isinstance(m, dict) and str(m.get("key") or "").lower() in ("nfci", "stlfsi4", "stlfsi")
        ]
        if stress_macro:
            sections.append({
                "kind": "kpis", "title": "Financial Conditions Indices",
                "items": [{"label": str(m.get("label") or m.get("key")), "value": f"{_fmt_num_val(m.get('last'), int(m.get('digits') or 2))} ({m.get('period') or ''})"} for m in stress_macro],
            })
        pos = _pos_ref_rows(positioning, ("vix_lev",))
        if pos:
            sections.append({"kind": "pos", "title": "VIX Futures Positioning (CFTC)", "rows": pos})

    elif desk_id == "gold-metals":
        mb = snapshot.get("miners_beta") if isinstance(snapshot.get("miners_beta"), dict) else {}
        gfv = snapshot.get("gold_fv") if isinstance(snapshot.get("gold_fv"), dict) else None
        gkpis: list[dict] = []
        if mb.get("gdx") is not None:
            gkpis.append({"label": "GDX β (52w)", "value": _fmt_num_val(mb.get("gdx"), 2, "x")})
        if mb.get("gdxj") is not None:
            gkpis.append({"label": "GDXJ β (52w)", "value": _fmt_num_val(mb.get("gdxj"), 2, "x")})
        if gfv and isinstance(gfv.get("chg26w_fit"), dict):
            cf = gfv["chg26w_fit"]
            if cf.get("actual_26w_pct") is not None:
                gkpis.append({"label": "Δ26w Actual", "value": _fmt_num_val(cf.get("actual_26w_pct"), 1, "%", signed=True)})
            if cf.get("pred_26w_pct") is not None:
                gkpis.append({"label": "Δ26w Model", "value": _fmt_num_val(cf.get("pred_26w_pct"), 1, "%", signed=True)})
            if cf.get("residual_26w_pct") is not None:
                gkpis.append({"label": "Δ26w Resid.", "value": _fmt_num_val(cf.get("residual_26w_pct"), 1, "%", signed=True)})
            if cf.get("r2") is not None:
                gkpis.append({"label": "Δ26w R²", "value": _fmt_num_val(cf.get("r2"), 2)})
        if gfv and isinstance(gfv.get("level_fit"), dict):
            lf = gfv["level_fit"]
            if lf.get("oos_rmse_pct") is not None:
                gkpis.append({"label": "Level Fit OOS RMSE", "value": _fmt_num_val(lf.get("oos_rmse_pct"), 1, "%")})
            if lf.get("out_of_domain"):
                gkpis.append({"label": "Level Fit Status", "value": f"Out of domain (real 10Y {_fmt_num_val(lf.get('current_real10'), 2, '%')})"})
        if gkpis:
            sections.append({"kind": "kpis", "title": "Miners Beta & Pre-2022 Gold Benchmark", "items": gkpis})
        m_rows: list[dict] = []
        for gk in ("precious", "gold_miners", "industrial"):
            m_rows.extend(groups.get(gk) or [])
        if m_rows:
            sections.append({
                "kind": "inst", "title": "Precious Metals, Miners & Industrials",
                "rows": _inst_ref_rows(m_rows), "cols": ("last", "1w", "z", "1m", "ytd", "v200"),
            })
        pos = _pos_ref_rows(positioning, ("gold_mm", "silver_mm", "copper_mm"))
        if pos:
            sections.append({"kind": "pos", "title": "Metals Futures Positioning (CFTC)", "rows": pos})

    elif desk_id == "global-macro":
        gm_rows = list(groups.get("equities_global") or []) + list(groups.get("context") or [])
        if gm_rows:
            sections.append({
                "kind": "inst", "title": "Global Indices, FX & Energy",
                "rows": _inst_ref_rows(gm_rows), "cols": ("last", "1w", "z", "1m", "ytd", "v200"),
            })
        cb = snapshot.get("corr_breaks") if isinstance(snapshot.get("corr_breaks"), dict) else None
        if cb and isinstance(cb.get("breaks"), list) and cb["breaks"]:
            crows = []
            for b in cb["breaks"][:12]:
                if not isinstance(b, dict):
                    continue
                pair_lbl = b.get("pair") or (
                    f"{by_key.get(b.get('a'), {}).get('label', b.get('a', '')).split(' (')[0]} / "
                    f"{by_key.get(b.get('b'), {}).get('label', b.get('b', '')).split(' (')[0]}"
                )
                fz = b.get("fisher_z") if b.get("fisher_z") is not None else b.get("z")
                crows.append([
                    str(pair_lbl),
                    _fmt_num_val(b.get("corr_13w"), 2, signed=True),
                    _fmt_num_val(b.get("corr_52w"), 2, signed=True),
                    _fmt_num_val(b.get("delta"), 2, signed=True),
                    _fmt_num_val(fz, 1, "σ", signed=True),
                ])
            if crows:
                sections.append({
                    "kind": "grid", "title": "Top Correlation Breaks (13w vs Prior 52w)",
                    "headers": ["Pair", "13w ρ", "52w ρ", "Δρ", "Fisher z"], "rows": crows,
                })
        div = snapshot.get("diversification") if isinstance(snapshot.get("diversification"), dict) else None
        if div and isinstance(div.get("rows"), list) and div["rows"] and isinstance(div.get("base"), list):
            bl = div.get("base_labels") or div["base"]
            headers = ["Market", *[f"ρ vs {str(lbl).split(' (')[0]}" for lbl in bl], "Vol ann.", "Max DD 2y", "1Y"]
            drows = []
            for r in div["rows"]:
                if not isinstance(r, dict):
                    continue
                corr_m = r.get("corr") if isinstance(r.get("corr"), dict) else {}
                drows.append([
                    str(r.get("label") or r.get("key") or ""),
                    *[_fmt_num_val(corr_m.get(bk), 2) for bk in div["base"]],
                    _fmt_num_val(r.get("vol_ann"), 1, "%"),
                    _fmt_num_val(r.get("max_dd_2y"), 1, "%"),
                    _fmt_num_val(r.get("ret_1y"), 1, "%", signed=True),
                ])
            if drows:
                sections.append({
                    "kind": "grid", "title": f"Diversification Lens ({div.get('weeks', 52)}w Weekly Returns)",
                    "headers": headers, "rows": drows,
                })
        pos = _pos_ref_rows(positioning, ("jpy_lev", "dxy_lev", "wti_mm"))
        if pos:
            sections.append({"kind": "pos", "title": "FX & Energy Futures Positioning (CFTC)", "rows": pos})

    if not sections and not score_label:
        return None
    return {
        "score_label": score_label,
        "score_value": score_value,
        "score_meta": score_meta,
        "delta_note": delta_note,
        "sections": sections,
    }


def _group_week_ahead_by_day(wa: dict | None, *, desk_id: str | None = None) -> list[dict]:
    """Group week_ahead events by Singapore calendar day (falling back to date_et), SGT time shown first."""
    if not isinstance(wa, dict):
        return []
    events = wa.get("events") or []
    if not isinstance(events, list):
        return []
    from datetime import datetime as _dt

    groups: dict[str, list[dict]] = {}
    for ev in events:
        if not isinstance(ev, dict):
            continue
        if desk_id and ev.get("desk") != desk_id:
            continue
        sgt_iso = ev.get("starts_sgt")
        et_iso = ev.get("starts_et")
        if isinstance(sgt_iso, str) and sgt_iso:
            try:
                dt_sgt = _dt.fromisoformat(sgt_iso)
                day_key = dt_sgt.strftime("%Y-%m-%d")
                sgt_lbl = dt_sgt.strftime("%H:%M SGT")
            except ValueError:
                day_key = str(ev.get("date_et") or "")
                sgt_lbl = ""
        else:
            day_key = str(ev.get("date_et") or "")
            sgt_lbl = ""
        et_lbl = ""
        if isinstance(et_iso, str) and et_iso:
            try:
                et_lbl = _dt.fromisoformat(et_iso).strftime("%H:%M ET")
            except ValueError:
                et_lbl = ""
        groups.setdefault(day_key, []).append({
            "id": str(ev.get("id") or ""),
            "title": str(ev.get("title") or ""),
            "desk": str(ev.get("desk") or ""),
            "source_name": str(ev.get("source_name") or ""),
            "source_url": safe_http_url(ev.get("source_url")),
            "sgt_time": sgt_lbl,
            "et_time": et_lbl,
            "usual": bool(ev.get("time_is_usual")),
            "importance": int(ev.get("importance") or 1),
        })
    out: list[dict] = []
    for day in sorted(groups):
        try:
            label = _dt.fromisoformat(day).strftime("%a %d %b")
        except ValueError:
            label = day
        out.append({"date": day, "label": label, "events": groups[day]})
    return out


def _history_svg(item: dict) -> str:
    """Compact accessible SVG strip plot of all historical cases with the median highlighted."""
    from html import escape

    cases = item.get("cases") or []
    if not item.get("enough") or not cases:
        return ""
    pairs = [
        (c, float(c["move"]))
        for c in cases
        if isinstance(c, dict)
        and isinstance(c.get("move"), (int, float))
        and not isinstance(c.get("move"), bool)
        and math.isfinite(float(c["move"]))
    ]
    if not pairs:
        return ""
    raw_med = item.get("median", 0.0)
    if not isinstance(raw_med, (int, float)) or isinstance(raw_med, bool) or not math.isfinite(float(raw_med)):
        return ""
    med = float(raw_med)
    vals = [v for _, v in pairs]
    lo = min(*vals, med, 0.0)
    hi = max(*vals, med, 0.0)
    span = hi - lo
    if not math.isfinite(span) or span == 0.0:
        span = 1.0
    pad = span * 0.1
    lo -= pad
    hi += pad
    w, h, left, right = 420, 56, 20, 20

    def _x(v: float) -> float:
        return left + (v - lo) / (hi - lo) * (w - left - right)

    is_pct = item.get("unit") == "pct"
    fmt = (lambda v: f"{v:+.1f}%") if is_pct else (lambda v: f"{v * 100:+.0f} bp")
    zero_x = _x(0.0)
    med_x = _x(med)
    raw_h = item.get("horizon_weeks", 13)
    horizon_w = int(raw_h) if isinstance(raw_h, (int, float)) and not isinstance(raw_h, bool) and math.isfinite(float(raw_h)) else 13
    dots = "".join(
        f'<circle cx="{_x(v):.1f}" cy="24" r="4" fill="var(--muted, #5B6270)" fill-opacity="0.55">'
        f'<title>{escape(str(c.get("week", "")))}: {escape(fmt(v))}</title></circle>'
        for c, v in pairs
    )
    return (
        f'<svg viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img" '
        f'aria-label="Historical {horizon_w}-week moves across {len(vals)} cases; '
        f'median {escape(fmt(med))}">'
        f'<line x1="{left}" y1="24" x2="{w - right}" y2="24" stroke="var(--border-strong, #CBD2DB)" stroke-width="1"/>'
        f'<line x1="{zero_x:.1f}" y1="10" x2="{zero_x:.1f}" y2="38" stroke="var(--muted, #9CA3AF)" stroke-dasharray="3,2"/>'
        f'{dots}'
        f'<line x1="{med_x:.1f}" y1="8" x2="{med_x:.1f}" y2="40" stroke="var(--accent, #2F5D50)" stroke-width="2.5"/>'
        f'<text x="{left}" y="52" font-size="10" fill="var(--muted, #5B6270)">{escape(fmt(min(vals)))}</text>'
        f'<text x="{med_x:.1f}" y="52" font-size="10" font-weight="700" text-anchor="middle" fill="var(--accent, #2F5D50)">Med {escape(fmt(med))}</text>'
        f'<text x="{w - right}" y="52" font-size="10" text-anchor="end" fill="var(--muted, #5B6270)">{escape(fmt(max(vals)))}</text>'
        f'</svg>'
    )


def _build_desk_context(
    week_dir: Path,
    desk_id: str,
    desk: dict,
    snapshot: dict,
    figs: dict,
    ctx: dict,
    *,
    mode: str,
    embed_unlisted: bool,
) -> dict:
    reports = week_dir.parent
    storyboard = read_json(week_dir / "video" / "desks" / desk_id / "storyboard.json")
    desk_storyboard = storyboard if isinstance(storyboard, dict) else {}
    desk_svgs = _load_desk_svgs(week_dir, desk_id, desk_storyboard or None)

    spec = desk.get("desk_schematic") if isinstance(desk.get("desk_schematic"), dict) else None
    schematic_desktop_svg = ""
    schematic_mobile_svg = ""
    schematic_warnings: list[str] = []
    if spec and not desk_svgs:
        beats = (desk.get("video") or {}).get("beats") if isinstance(desk.get("video"), dict) else None
        cited = desk.get("cited_values") if isinstance(desk.get("cited_values"), list) else None
        errors, warns = schematic.validate(spec, snapshot=snapshot, mode="web", beats=beats, cited_values=cited)
        for msg in warns:
            logger.warning("Schematic warning (%s/%s): %s", week_dir.name, desk_id, msg)
        if errors:
            logger.warning("Schematic invalid (%s/%s); rendering fallback: %s", week_dir.name, desk_id, "; ".join(errors))
            schematic_warnings = errors
        else:
            schematic_desktop_svg = schematic.render_svg(spec, variant="desktop", snapshot=snapshot)
            schematic_mobile_svg = schematic.render_svg(spec, variant="mobile", snapshot=snapshot)

    desk_charts: list[dict] = []
    desk_figs: dict[str, str] = {}
    seen_fids: set[str] = set()
    for raw_ref in desk.get("chart_refs") or []:
        if not isinstance(raw_ref, str):
            continue
        fid = DESK_CHART_ALIASES.get(raw_ref, raw_ref)
        if fid in seen_fids or fid not in figs:
            continue
        seen_fids.add(fid)
        desk_figs[fid] = charts.to_json(charts.apply_editorial_theme(figs[fid]))
        desk_charts.append({
            "id": fid,
            "title": CHART_TITLES.get(fid, fid),
            "takeaway": "",
        })
        if len(desk_charts) >= 2:
            break

    extra_desk_charts: list[dict] = []
    if desk_id == "liquidity":
        if "net_liquidity" not in seen_fids and "net_liquidity" in figs:
            seen_fids.add("net_liquidity")
            desk_figs["net_liquidity"] = charts.to_json(charts.apply_editorial_theme(figs["net_liquidity"]))
            desk_charts.append({"id": "net_liquidity", "title": CHART_TITLES.get("net_liquidity", "net_liquidity"), "takeaway": ""})
        if "curve_2s10s" not in seen_fids and "curve_2s10s" in figs:
            desk_figs["curve_2s10s"] = charts.to_json(charts.apply_editorial_theme(figs["curve_2s10s"]))
            extra_desk_charts.append({"id": "curve_2s10s", "title": CHART_TITLES.get("curve_2s10s", "curve_2s10s")})

    desk_sources: list[dict] = []
    for src in desk.get("sources") or []:
        if not isinstance(src, dict) or not src.get("name"):
            continue
        src_name = str(src["name"])
        raw_asof = str(src.get("as_of") or "")
        if "gdp" in src_name.lower() and raw_asof:
            asof_fmt = fmt_gdp_quarter(f"GDP {raw_asof}")[4:]
        else:
            asof_fmt = raw_asof
        if asof_fmt and asof_fmt.lower() in src_name.lower():
            asof_fmt = ""
        desk_sources.append({
            "name": src_name,
            "url": safe_http_url(src.get("url")),
            "as_of": asof_fmt,
        })

    ev_data = read_json(week_dir / "evidence" / f"{desk_id}.json", {}) or {}
    evidence_claims = ev_data.get("claims") if isinstance(ev_data, dict) and isinstance(ev_data.get("claims"), list) else []

    def _ev_annotate(text: str, where: str, did: str, claims: list[dict]):
        from markupsafe import Markup
        from . import evidence
        return Markup(evidence.annotate(text, where, did, claims, clean=fmt_gdp_quarter))

    return dict(
        s=snapshot,
        mode=mode,
        desk_id=desk_id,
        desk_title=DESK_META[desk_id]["title"],
        desk=desk,
        evidence_claims=evidence_claims,
        ev_annotate=_ev_annotate,
        desk_storyboard=desk_storyboard,
        desk_svgs=desk_svgs,
        desk_schematic=spec or {},
        schematic_desktop_svg=schematic_desktop_svg,
        schematic_mobile_svg=schematic_mobile_svg,
        schematic_warnings=schematic_warnings,
        desk_charts=desk_charts,
        extra_desk_charts=extra_desk_charts,
        desk_figs=desk_figs,
        desk_sources=desk_sources,
        desk_week_ahead=_group_week_ahead_by_day(snapshot.get("week_ahead"), desk_id=desk_id),
        desk_history=[
            {**it, "svg": _history_svg(it)}
            for it in ((snapshot.get("history") or {}).get(desk_id) or [])
            if isinstance(it, dict)
        ] if isinstance(snapshot.get("history"), dict) else [],
        auction_results=(snapshot.get("auction_results") or []) if desk_id == "rates" else [],
        desk_reference=_build_desk_reference(desk_id, snapshot, desk, ctx["by_key"], ctx["groups"], ctx["positioning"]),
        edition_date=_fmt_short_date(snapshot.get("generated_at")),
        data_through=_fmt_short_date(snapshot.get("asof")),
        desk_video=load_published_video(week_dir, desk_id=desk_id, embed_unlisted=embed_unlisted),
        available_desks=ctx["available_desks"],
        desk_ids=DESK_IDS,
        desk_meta=DESK_META,
        prev_week=ctx["prev_week"],
        next_week=ctx["next_week"],
        prev_week_href=_sibling_desk_href(reports, ctx["prev_week"], desk_id),
        next_week_href=_sibling_desk_href(reports, ctx["next_week"], desk_id),
        archive_href="../index.html",
        liquidity=ctx["liquidity"],
        ytd_label=ctx["ytd_label"],
        ytd_note=ctx["ytd_note"],
        sofr_rates=ctx["sofr_rates"],
        plotly_url=charts.PLOTLYJS_URL,
        plotly_sri=charts.PLOTLYJS_SRI,
    )


def render_week(week_dir: Path, template_dir: Path, playbook: Path | None = None) -> list[Path]:
    """Render local, artifact, and any desk essay HTML outputs for a single week directory."""
    tpl, fig_json, ctx, snapshot, figs, desk_editions = _build_week_bundle(week_dir, template_dir, playbook)

    modes = {
        "dashboard.html": dict(standalone=True, mode="local", archive_href="../index.html",
                               week_href="../{w}/dashboard.html"),
        "artifact.html": dict(standalone=False, mode="artifact", archive_href="archive.html",
                              week_href="weeks/{w}.html"),
        "artifact_week.html": dict(standalone=True, mode="artifact_week", archive_href="../archive.html",
                                   week_href="{w}.html"),
    }
    written = []
    env = _make_template_env(template_dir)
    for name, mode in modes.items():
        path = week_dir / name
        path.write_text(tpl.render(figs=fig_json, **mode, **ctx), encoding="utf-8")
        written.append(path)

    regime_tpl = env.get_template("regime.html.j2")
    regime_path = week_dir / "regime.html"
    regime_path.write_text(regime_tpl.render(
        figs=ctx["regime_fig_json"],
        standalone=True,
        mode="local",
        archive_href="../index.html",
        week_href="../{w}/regime.html",
        **ctx,
    ), encoding="utf-8")
    written.append(regime_path)

    history_tpl = env.get_template("history.html.j2")
    history_path = week_dir / "history.html"
    history_path.write_text(history_tpl.render(
        standalone=True,
        mode="local",
        archive_href="../index.html",
        week_href="../{w}/history.html",
        **ctx,
    ), encoding="utf-8")
    written.append(history_path)

    if desk_editions:
        desk_tpl = env.get_template("desk.html.j2")
        for did in DESK_IDS:
            if did not in desk_editions:
                continue
            dctx = _build_desk_context(
                week_dir, did, desk_editions[did], snapshot, figs, ctx,
                mode="local", embed_unlisted=True,
            )
            dest = week_dir / f"{did}.html"
            dest.write_text(desk_tpl.render(**dctx), encoding="utf-8")
            written.append(dest)
    return written


def _index_template_and_weeks(reports: Path, template_dir: Path, names: list[str] | None = None):
    weeks = [week_summary(reports / w) for w in reversed(list_weeks(reports) if names is None else names)]
    env = Environment(loader=FileSystemLoader(template_dir), autoescape=select_autoescape(["html", "j2"]))
    env.filters.update(pct=fmt_pct, chg=fmt_chg)
    return env.get_template("index.html.j2"), weeks


def render_index(reports: Path, template_dir: Path) -> list[Path]:
    """Render local and artifact archive pages across all weekly reports."""
    tpl, weeks = _index_template_and_weeks(reports, template_dir)
    out = []
    for name, href in (("index.html", "{w}/dashboard.html"), ("archive_artifact.html", "weeks/{w}.html")):
        path = reports / name
        path.write_text(tpl.render(weeks=weeks, href=href), encoding="utf-8")
        out.append(path)
    return out


def _copy_public_fonts(reports: Path, out_dir: Path) -> list[Path]:
    """Copy subsetted web fonts into `<out_dir>/fonts/` when at least one desk page is emitted."""
    src_dir = reports / FONTS_DIR_NAME
    if not src_dir.is_dir():
        return []
    copied: list[Path] = []
    dst_dir = out_dir / FONTS_DIR_NAME
    for fp in sorted(src_dir.iterdir()):
        if not fp.is_file() or fp.is_symlink() or fp.suffix.lower() not in FONT_EXTS:
            continue
        dst_dir.mkdir(parents=True, exist_ok=True)
        dst = dst_dir / fp.name
        shutil.copy2(fp, dst)
        copied.append(dst)
    return copied


def render_public_site(reports: Path, template_dir: Path, out_dir: Path,
                       playbook: Path | None = None,
                       *, excluded_desks: set[str] | tuple[str, ...] = ()) -> tuple[list[Path], str]:
    """Build a standalone static site in `out_dir` with local refresh controls stripped.

    Includes each week's public `dashboard.html`, any desk essays `{desk}.html` (with `embed_unlisted=False`
    and flattened `video_thumb_{desk}.jpg`), shared `fonts/`, `index.html`, `robots.txt`, and `vercel.json`
    redirecting `/` to the latest week. Forecasts remain strictly local-only. Returns `(files, latest_week)`.
    """
    weeks = public_weeks(reports)
    if not weeks:
        raise FileNotFoundError(f"No weekly reports found in {reports}")
    latest = weeks[-1]
    excluded = set(excluded_desks)

    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    env = _make_template_env(template_dir)
    regime_tpl = env.get_template("regime.html.j2")
    history_tpl = env.get_template("history.html.j2")
    desk_tpl = None
    written: list[Path] = []
    skipped: list[str] = []
    for w in list(weeks):
        try:
            week_dir = reports / w
            tpl, fig_json, ctx, snapshot, figs, desk_editions = _build_week_bundle(
                week_dir, template_dir, playbook, weeks=weeks, embed_unlisted=False
            )
            if w == latest and excluded:
                desk_editions = {k: v for k, v in desk_editions.items() if k not in excluded}
                ctx["available_desks"] = [d for d in ctx["available_desks"] if d not in excluded]
                ctx["desk_video_ready"] = [d for d in ctx.get("desk_video_ready", []) if d not in excluded]
                ctx["history_entries"] = _history_entries(snapshot, ctx["available_desks"])
                if isinstance(ctx.get("overview"), dict) and "desk_cards" in ctx["overview"]:
                    ctx["overview"] = ctx["overview"] | {
                        "desk_cards": [c for c in ctx["overview"]["desk_cards"] if c.get("desk_id") not in excluded]
                    }
            dest = out_dir / w / "dashboard.html"
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(tpl.render(
                figs=fig_json,
                standalone=True,
                mode="public",
                archive_href="../index.html",
                week_href="../{w}/dashboard.html",
                **ctx,
            ), encoding="utf-8")
            written.append(dest)
            r_dest = out_dir / w / "regime.html"
            r_dest.write_text(regime_tpl.render(
                figs=ctx["regime_fig_json"],
                standalone=True,
                mode="public",
                archive_href="../index.html",
                week_href="../{w}/regime.html",
                **ctx,
            ), encoding="utf-8")
            written.append(r_dest)
            h_dest = out_dir / w / "history.html"
            h_dest.write_text(history_tpl.render(
                standalone=True,
                mode="public",
                archive_href="../index.html",
                week_href="../{w}/history.html",
                **ctx,
            ), encoding="utf-8")
            written.append(h_dest)
            thumb_src = week_dir / "video" / "video_thumb.jpg"
            if ctx["published_video"] and thumb_src.exists() and thumb_src.stat().st_size <= PUBLIC_THUMB_MAX_BYTES:
                thumb_dst = out_dir / w / "video_thumb.jpg"
                shutil.copy2(thumb_src, thumb_dst)
                written.append(thumb_dst)

            if desk_editions:
                if desk_tpl is None:
                    desk_tpl = _make_template_env(template_dir).get_template("desk.html.j2")
                for did in DESK_IDS:
                    if did not in desk_editions:
                        continue
                    dctx = _build_desk_context(
                        week_dir, did, desk_editions[did], snapshot, figs, ctx,
                        mode="public", embed_unlisted=False,
                    )
                    d_dest = out_dir / w / f"{did}.html"
                    d_dest.write_text(desk_tpl.render(**dctx), encoding="utf-8")
                    written.append(d_dest)
                    dthumb_src = week_dir / "video" / "desks" / did / "video_thumb.jpg"
                    if (
                        dctx["desk_video"]
                        and dthumb_src.exists()
                        and dthumb_src.stat().st_size <= PUBLIC_THUMB_MAX_BYTES
                    ):
                        dthumb_dst = out_dir / w / f"video_thumb_{did}.jpg"
                        shutil.copy2(dthumb_src, dthumb_dst)
                        written.append(dthumb_dst)
        except Exception:
            if w == latest:
                raise
            logger.exception("Skipping %s: it could not be rendered", w)
            shutil.rmtree(out_dir / w, ignore_errors=True)
            written = [p for p in written if (out_dir / w) not in p.parents]
            skipped.append(w)

    written.extend(_copy_public_fonts(reports, out_dir))

    idx_tpl, idx_weeks = _index_template_and_weeks(reports, template_dir, [w for w in weeks if w not in skipped])
    idx_dest = out_dir / "index.html"
    idx_dest.write_text(idx_tpl.render(weeks=idx_weeks, href="{w}/dashboard.html"), encoding="utf-8")
    written.append(idx_dest)

    robots = out_dir / "robots.txt"
    robots.write_text("User-agent: *\nAllow: /\n", encoding="utf-8")
    written.append(robots)

    vercel_cfg = out_dir / "vercel.json"
    vercel_cfg.write_text(json.dumps({
        "cleanUrls": False,
        "trailingSlash": False,
        "redirects": [
            {"source": "/", "destination": f"/{latest}/dashboard.html", "permanent": False},
        ],
        "headers": [
            {
                "source": "/(.*)",
                "headers": [
                    {"key": "X-Content-Type-Options", "value": "nosniff"},
                    {"key": "X-Robots-Tag", "value": "noindex"},
                ],
            },
        ],
    }, indent=2) + "\n", encoding="utf-8")
    written.append(vercel_cfg)

    from datetime import datetime, timezone

    latest_snap = read_json(reports / latest / "snapshot.json", {}) or {}
    latest_desks = sorted(d for d in load_desk_editions(reports / latest) if d not in excluded)
    status_file = out_dir / "status.json"
    status_file.write_text(json.dumps({
        "week": latest,
        "asof": latest_snap.get("asof"),
        "published_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "desks": [d for d in DESK_IDS if d in latest_desks],
        "missing": [d for d in DESK_IDS if d not in latest_desks],
    }, indent=2) + "\n", encoding="utf-8")
    written.append(status_file)
    return written, latest
