"""`mr check`: validate a week's story files before rendering (used by humans and agent runs)."""

from __future__ import annotations

import json
import math
import re
from pathlib import Path

import pandas as pd

from .analytics import WATCH_OPS
from .render import REQUIRED_SECTIONS, SHORTCODE, parse_chains, parse_timeline, split_sections, word_count

THREAD_STATUSES = {"escalating", "building", "stable", "fading", "resolved"}
STATIC_CHARTS = {"week_context", "equities", "breadth", "tech_1w", "tech_1y", "rotation", "miners", "gdx_gold",
                 "gold_real", "gold_silver", "copper_gold", "curve", "decomp", "credit", "corr", "fed_path",
                 "regime_history", "cot_gold_mm", "cot_ust10_lev", "cot_es_lev", "cot_es_am",
                 "funding", "reserves_gdp", "net_liquidity", "curve_2s10s", "gold_fv", "gold_fv_level", "gold_dxy",
                 "breadth_internals", "corr_regimes", "cot_phase", "gold_waterfall", "regime_heatmap", "vol_panel", "z_dist"}
CHART_REQUIRES = {
    "funding": "liquidity",
    "reserves_gdp": "liquidity",
    "net_liquidity": "liquidity",
    "curve_2s10s": "liquidity",
    "gold_fv": "gold_fv",
    "gold_fv_level": "gold_fv",
    "gold_dxy": "gold_fv",
    "gold_waterfall": "gold_fv",
    "breadth_internals": "breadth_internals",
    "corr_regimes": "corr_breaks",
    "vol_panel": "vol",
}
MIN_LINKS = 10
LIST_START = re.compile(r"^\s*([-*+]|\d+\.)\s")
PCT = re.compile(r"(?<![\w.])([+\-−]\d+\.\d{2})%")
FIGURE_ALL = re.compile(r"[+\-−]?\$?\d{1,3}(?:,\d{3})+(?:\.\d+)?|[+\-−]?\$?\d+\.\d+|[+\-−]?\d+\s?(?:%|bp)")
ABBREV_DOT = re.compile(r"\b(U\.S|Dec|Jan|Feb|Aug|Sept|Oct|Nov|vs|No|Inc|Co)\.")
DOT_TOKEN = "\u0000"


def _split_sentences(text: str) -> list[str]:
    safe = ABBREV_DOT.sub(lambda m: m.group(0).replace(".", DOT_TOKEN), text)
    return [p.replace(DOT_TOKEN, ".") for p in re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"'“])", safe)]


def readability_warnings(text: str, *, skip_sections: tuple[str, ...] = ("sources", "timeline", "transmission")) -> list[str]:
    """Soft plain-English warnings (never hard errors): long sentences, nested parens, dense paragraphs."""
    warns: list[str] = []
    # Strip markdown links, chart shortcodes, and URLs before counting prose words.
    # Strip linked publisher labels like "([Morningstar](https://...))" before counting parentheticals/words.
    no_links_raw = re.sub(r"\s*\(\[[^\]]+\]\(https?://[^)\s]+\)(?:,\s*\[[^\]]+\]\(https?://[^)\s]+\))*\)", "", text)
    no_links = re.sub(r"\[([^\]]+)\]\(https?://[^)\s]+\)", r"\1", no_links_raw)
    no_links = re.sub(r"\{\{chart:[^}]*\}\}", "", no_links)

    long_sents: list[str] = []
    paren_bullets = 0
    dense_paras = 0
    prose_chunks: list[str] = []
    cur_sec = ""
    for raw_line in no_links.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("## "):
            cur_sec = line[3:].strip().lower()
            continue
        if any(k in cur_sec for k in skip_sections):
            continue
        is_list = bool(LIST_START.match(raw_line))
        clean = re.sub(r"^\s*([-*+]|\d+\.)\s+", "", raw_line).replace("**", "").strip()
        if not clean:
            continue
        prose_chunks.append(clean)
        if is_list and clean.count("(") > 2:
            paren_bullets += 1
        elif not is_list and len(FIGURE_ALL.findall(clean)) > 12:
            dense_paras += 1
        for s in _split_sentences(clean):
            # Ignore short prefixes like "Read." and split decimal/abbreviated dots safely.
            wc = len(re.findall(r"[A-Za-z0-9]+(?:['’\-/][A-Za-z0-9]+)*", s))
            if wc > 32:
                long_sents.append(f"{wc}w: {s[:55]}…")

    if prose_chunks:
        all_sents = [
            len(re.findall(r"[A-Za-z0-9]+(?:['’\-/][A-Za-z0-9]+)*", s))
            for ch in prose_chunks
            for s in _split_sentences(ch)
        ]
        all_sents = [n for n in all_sents if n >= 4]
        if all_sents:
            mean_w = sum(all_sents) / len(all_sents)
            if mean_w > 22.0:
                warns.append(f"Average sentence is {mean_w:.1f} words (aim ≤22w; split stacked clauses so the takeaway stands out).")
    if long_sents:
        warns.append(f"{len(long_sents)} sentence(s) exceed 32 words — trim or split: " + " | ".join(long_sents[:3]))
    if paren_bullets:
        warns.append(f"{paren_bullets} bullet(s) pack more than 2 parenthetical asides — fold or move extra detail to tables.")
    if dense_paras:
        warns.append(f"{dense_paras} paragraph(s) pack more than 12 figures — explain the takeaway and drop secondary stats.")
    return warns


def _known_numbers(s: dict) -> set[str]:
    vals = set()
    for r in s["instruments"]:
        for k in ("chg_1w", "chg_1m", "chg_3m", "chg_ytd", "chg_1y", "from_hi", "from_lo"):
            v = r.get(k)
            if v is not None and r["unit"] == "price":
                vals.add(f"{v:+.2f}")
    for d in s.get("week_days", []):
        for k in ("spx", "ndx", "gold", "dxy"):
            if d.get(k) is not None:
                vals.add(f"{d[k]:+.2f}")
    for block in ("liquidity", "gold_fv"):
        for p in (s.get(block) or {}).get("known_pcts", []):
            if isinstance(p, str):
                vals.add(p)
    return vals


CORE_KEYS = ("spx", "ndx", "vix", "ust2", "ust10", "real10", "hy_oas", "gold", "dxy")
MAX_MISSING_SERIES = 5


def data_blockers(snapshot: dict) -> list[str]:
    have = {r["key"] for r in snapshot.get("instruments", [])}
    out = [f"core series missing: {k}" for k in CORE_KEYS if k not in have]
    n = sum(str(w).startswith("No data for ") for w in snapshot.get("warnings", []))
    if n > MAX_MISSING_SERIES:
        out.append(f"{n} series have no data (limit {MAX_MISSING_SERIES})")
    return out


def check_week(week_dir: Path) -> tuple[list[str], list[str]]:
    errors, warnings = [], []
    snap_path = week_dir / "snapshot.json"
    if not snap_path.exists():
        return [f"{week_dir.name}: snapshot.json missing — run `mr fetch` first"], []
    try:
        s = json.loads(snap_path.read_text(encoding="utf-8"))
        if not isinstance(s, dict):
            return [f"{week_dir.name}: snapshot.json must be a JSON object"], []
        asof = pd.Timestamp(s["asof"])
    except (json.JSONDecodeError, KeyError, ValueError, TypeError) as exc:
        return [f"{week_dir.name}: invalid snapshot.json ({exc})"], []
    by_key = {r["key"]: r for r in s.get("instruments", [])}
    errors.extend(data_blockers(s))

    # ---- narrative ----
    nar = week_dir / "narrative.md"
    if not nar.exists():
        errors.append("narrative.md missing")
        text = ""
    else:
        text = nar.read_text(encoding="utf-8")
    secs = split_sections(text)
    for sid in REQUIRED_SECTIONS:
        if sid not in secs:
            errors.append(f"narrative.md: missing section for '{sid}' (see prompts/weekly_refresh.md for the exact H2 headings)")
    if "thesis" in secs and word_count(secs["thesis"]["raw"]) > 60:
        warnings.append("Thesis is longer than 60 words — make it one or two sentences.")
    events = parse_timeline(secs.get("timeline", {}).get("raw", ""))
    if "timeline" in secs and len(events) < 3:
        errors.append("Timeline needs at least 3 bullets that start with an ISO date (**YYYY-MM-DD** — ...).")
    for e in events:
        try:
            d = pd.Timestamp(e["date"])
        except (ValueError, TypeError):
            errors.append(f"Timeline has invalid ISO date '{e['date']}'.")
            continue
        if d > asof + pd.Timedelta(days=3) or d < asof - pd.Timedelta(days=45):
            warnings.append(f"Timeline date {e['date']} is far from the as-of date {s['asof']}.")
    chains = parse_chains(secs.get("transmission", {}).get("raw", ""))
    if "transmission" in secs and not any(len(c) >= 3 for c in chains):
        errors.append("Transmission needs at least one chain of 3+ steps separated by →.")
    if "deepdive" in secs and ":" not in secs["deepdive"]["heading"]:
        warnings.append("Deep dive heading should be '## Deep dive: <title>'.")
    for line in text.splitlines():
        m = SHORTCODE.match(line)
        if not m:
            continue
        spec = m.group(1).strip()
        if spec in STATIC_CHARTS:
            req = CHART_REQUIRES.get(spec)
            _has_dates = lambda d: isinstance(d, dict) and bool(d.get("dates"))  # noqa: E731
            if req and not isinstance(s.get(req), dict):
                errors.append(f"Shortcode {{{{chart:{spec}}}}} requires '{req}' data, which is missing from snapshot.json")
            elif spec == "funding":
                liq_ser = (s.get("liquidity") or {}).get("series") or {}
                if not (_has_dates(liq_ser.get("sofr_iorb")) or _has_dates(liq_ser.get("srf"))):
                    errors.append("Shortcode {{chart:funding}} has no funding series data in snapshot.json")
            elif spec in ("reserves_gdp", "net_liquidity"):
                if not _has_dates(((s.get("liquidity") or {}).get("series") or {}).get(spec)):
                    errors.append(f"Shortcode {{{{chart:{spec}}}}} has no '{spec}' series data in snapshot.json")
            elif spec == "curve_2s10s":
                if not _has_dates(((s.get("liquidity") or {}).get("curve_regime") or {}).get("history")):
                    errors.append("Shortcode {{chart:curve_2s10s}} has no curve history data in snapshot.json")
            elif spec == "gold_fv":
                if not _has_dates(((s.get("gold_fv") or {}).get("chg26w_fit") or {}).get("series")):
                    errors.append("Shortcode {{chart:gold_fv}} has no 'chg26w_fit.series' data in snapshot.json")
            elif spec in ("gold_fv_level", "gold_dxy"):
                if not _has_dates((s.get("gold_fv") or {}).get("series")):
                    errors.append(f"Shortcode {{{{chart:{spec}}}}} has no 'series' data in snapshot.json")
            elif spec == "gold_waterfall":
                attr = ((s.get("gold_fv") or {}).get("chg26w_fit") or {}).get("attribution")
                need_keys = ("intercept_pct", "dxy_pct", "real10_pct", "residual_pct", "actual_pct")
                if not (isinstance(attr, dict) and all(
                    isinstance(attr.get(k), (int, float)) and not isinstance(attr.get(k), bool) and math.isfinite(attr[k])
                    for k in need_keys
                )):
                    errors.append("Shortcode {{chart:gold_waterfall}} has no 'chg26w_fit.attribution' data in snapshot.json")
            elif spec == "breadth_internals":
                bi = s.get("breadth_internals") or {}
                hist = bi.get("history_12w") or bi.get("history") or {}
                bks = bi.get("buckets") or bi.get("groups") or {}
                has_h = _has_dates(hist) and bool(hist.get("pct_200d") or hist.get("pct_above_200d") or hist.get("values"))
                has_b = any(isinstance(bks.get(k), dict) for k in ("sectors", "industries", "megacaps", "megacap_tech"))
                if not (has_h or has_b):
                    errors.append("Shortcode {{chart:breadth_internals}} has no breadth internals data in snapshot.json")
            elif spec == "corr_regimes":
                roll = (s.get("corr_breaks") or {}).get("rolling") or (s.get("corr_breaks") or {}).get("series") or {}
                has_r = _has_dates(roll) and bool(
                    roll.get("spx_ust10_26w") or roll.get("spx_ust10") or roll.get("corr_spx_ust10")
                    or roll.get("gold_real10_26w") or roll.get("gold_real10") or roll.get("corr_gold_real10")
                    or roll.get("gdx_gold_beta_52w") or roll.get("beta_gdx_gold") or roll.get("gdx_gold_beta")
                )
                if not has_r:
                    errors.append("Shortcode {{chart:corr_regimes}} has no rolling correlation/beta data in snapshot.json")
            elif spec == "vol_panel":
                vc = s.get("vol") or {}
                ser = vc.get("series") or {}
                vr = vc.get("vix_vix3m") or {}
                has_top = _has_dates(ser) and bool(ser.get("vix") or ser.get("rv20"))
                has_bot = bool(ser.get("ratio_dates") or vr.get("dates") or ser.get("dates")) and bool(ser.get("vix_vix3m") or vr.get("values"))
                if not (has_top or has_bot):
                    errors.append("Shortcode {{chart:vol_panel}} has no vol surface/VRP series data in snapshot.json")
            elif spec == "regime_heatmap":
                tail = [h for h in (s.get("regime_history") or []) if isinstance(h, dict) and h.get("statuses")]
                if len(tail) < 2:
                    errors.append("Shortcode {{chart:regime_heatmap}} needs at least 2 weeks of 'regime_history' statuses in snapshot.json")
            elif spec == "cot_phase":
                has_pt = any(
                    isinstance(p, dict)
                    and isinstance(p.get("chg_4w_pct_oi"), (int, float)) and not isinstance(p.get("chg_4w_pct_oi"), bool) and math.isfinite(p["chg_4w_pct_oi"])
                    and isinstance(p.get("price_chg_4w"), (int, float)) and not isinstance(p.get("price_chg_4w"), bool) and math.isfinite(p["price_chg_4w"])
                    and (p.get("price_unit") or "price") == "price"
                    for p in (s.get("positioning") or [])
                )
                if not has_pt:
                    errors.append("Shortcode {{chart:cot_phase}} has no price-unit positioning phase data in snapshot.json")
            elif spec == "z_dist":
                zd = s.get("z_dist") if isinstance(s.get("z_dist"), dict) else {}
                has_z = bool(zd.get("items") or zd.get("top_bottom") or zd.get("top") or zd.get("bottom")) or any(
                    r.get("group") not in ("sectors", "industries", "regime_inputs", "breadth")
                    and isinstance(r.get("z_1w"), (int, float)) and not isinstance(r.get("z_1w"), bool) and math.isfinite(r["z_1w"])
                    for r in s.get("instruments", [])
                )
                if not has_z:
                    errors.append("Shortcode {{chart:z_dist}} has no z-score distribution data in snapshot.json")
            continue
        parts = spec.split(":")
        if parts[0] in ("rebased", "line") and len(parts) >= 2:
            keys_part = [k.strip() for k in parts[1].split(",") if k.strip()]
            bad = [k for k in keys_part if k not in by_key]
            if not keys_part or bad:
                errors.append(f"Shortcode {{{{chart:{spec}}}}} references unknown keys: {', '.join(bad or ['(empty)'])}")
            if len(parts) > 2 and (not parts[2].isdigit() or int(parts[2]) <= 0):
                errors.append(f"Shortcode {{{{chart:{spec}}}}} has invalid week count '{parts[2]}' (must be > 0)")
            if parts[0] == "line" and not bad and keys_part:
                units = {by_key[k]["unit"] for k in keys_part}
                if len(units) > 1:
                    errors.append(f"Shortcode {{{{chart:{spec}}}}} mixes incompatible units ({', '.join(sorted(units))})")
        else:
            errors.append(f"Unknown chart shortcode {{{{chart:{spec}}}}}")
    links = re.findall(r"\]\((https?://[^)\s]+)\)", text)
    redirects = [u for u in links if "vertexaisearch.cloud.google.com" in u]
    real = [u for u in links if u not in redirects]
    if text and len(real) < MIN_LINKS:
        errors.append(f"Only {len(real)} source links; cite at least {MIN_LINKS} publisher URLs inline "
                      f"(resolve search redirect links with `uv run mr resolve <url> ...`).")
    if redirects:
        errors.append(f"{len(redirects)} links are Google grounding redirects; replace them with publisher URLs "
                      f"via `uv run mr resolve <url> ...`.")
    words = word_count(text)
    if words > 3100:
        errors.append(f"Narrative is {words} words; cut to 2,000–2,800 (max 3,100) so the week stays a 60–90 minute read.")
    elif text and words < 1200:
        warnings.append(f"Narrative is only {words} words; sections may be too thin.")
    known = _known_numbers(s)
    unmatched = sorted({m.replace("−", "-") for m in PCT.findall(text)} - known)
    if unmatched:
        warnings.append("Percentages not found in the snapshot (fine if they come from news; otherwise fix): "
                        + ", ".join(unmatched[:25]))

    if text:
        errors += coverage_errors(s, secs, text, week_dir, warnings)

    # ---- watch.json ----
    watch = week_dir / "watch.json"
    if not watch.exists():
        errors.append("watch.json missing")
    else:
        try:
            w = json.loads(watch.read_text(encoding="utf-8"))
            if not isinstance(w, dict) or not isinstance(w.get("items"), list):
                errors.append("watch.json must be an object with an 'items' list")
                items = []
            else:
                items = w["items"]
            if isinstance(w, dict) and isinstance(w.get("items"), list) and not 5 <= len(items) <= 12:
                warnings.append(f"watch.json has {len(items)} items; aim for 6–10.")
            for it in items:
                if not isinstance(it, dict):
                    errors.append("watch.json: each item must be an object")
                    continue
                key, op, lvl = it.get("key"), it.get("op"), it.get("level")
                tag = it.get("label", key)
                if key not in by_key:
                    errors.append(f"watch.json: unknown key '{key}' ({tag})")
                    continue
                if op not in WATCH_OPS:
                    errors.append(f"watch.json: op '{op}' must be one of {sorted(WATCH_OPS)} ({tag})")
                if not isinstance(lvl, (int, float)) or isinstance(lvl, bool) or not math.isfinite(lvl):
                    errors.append(f"watch.json: level must be a finite number ({tag})")
                    continue
                r, cur = by_key[key], by_key[key].get("last")
                if cur is None:
                    continue
                if r["unit"] == "spread":
                    if abs(lvl - cur * 100) > 300:
                        errors.append(f"watch.json: {tag} level {lvl} looks wrong — spreads are written in bp "
                                      f"(current {cur * 100:.0f})")
                elif r["unit"] == "yield":
                    if abs(lvl - cur) > 1.5:
                        errors.append(f"watch.json: {tag} level {lvl} looks wrong — yields are written in % (current {cur:.2f})")
                elif cur != 0 and abs(lvl / cur - 1) > 0.35:
                    errors.append(f"watch.json: {tag} level {lvl} is >35% from the current {cur:,.2f}")
                if not it.get("why"):
                    warnings.append(f"watch.json: add a 'why' for {tag}")
        except json.JSONDecodeError as exc:
            errors.append(f"watch.json is not valid JSON: {exc}")

    # ---- map.json (mind map + cause-and-effect graph) ----
    mp = week_dir / "map.json"
    if not mp.exists():
        errors.append("map.json missing — write the mind map and the cause-and-effect graph (see prompts/weekly_refresh.md)")
    else:
        try:
            m = json.loads(mp.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            errors.append(f"map.json is not valid JSON: {exc}")
        else:
            from .storymap import validate
            e, w = validate(m, by_key, asof - pd.Timedelta(days=4), asof, "weekly",
                            (s.get("watchlist") or {}).get("featured") or None)
            errors += [f"map.json: {x}" for x in e]
            warnings += [f"map.json: {x}" for x in w]

    # ---- threads.json ----
    th = week_dir / "threads.json"
    if not th.exists():
        errors.append("threads.json missing")
    else:
        try:
            t = json.loads(th.read_text(encoding="utf-8"))
            if not isinstance(t, dict) or not isinstance(t.get("threads"), list):
                errors.append("threads.json must be an object with a 'threads' list")
                threads = []
            else:
                threads = t["threads"]
            if isinstance(t, dict) and isinstance(t.get("threads"), list) and not 3 <= len(threads) <= 8:
                warnings.append(f"threads.json has {len(threads)} threads; aim for 4–7.")
            for x in threads:
                if not isinstance(x, dict):
                    errors.append("threads.json: each thread must be an object")
                    continue
                for f in ("id", "title", "status", "since", "updates"):
                    if f not in x:
                        errors.append(f"threads.json: thread missing '{f}' ({x.get('title', x.get('id'))})")
                if x.get("status") not in THREAD_STATUSES:
                    errors.append(f"threads.json: status '{x.get('status')}' must be one of {sorted(THREAD_STATUSES)}")
                ups = x.get("updates")
                if not isinstance(ups, list):
                    errors.append(f"threads.json: '{x.get('title')}' 'updates' must be a list")
                    continue
                last_up = ups[-1] if ups and isinstance(ups[-1], dict) else {}
                if x.get("status") != "resolved" and last_up.get("week") != s["week"]:
                    errors.append(f"threads.json: '{x.get('title')}' needs an update for {s['week']} as its last entry")
        except json.JSONDecodeError as exc:
            errors.append(f"threads.json is not valid JSON: {exc}")
    return errors, warnings


DESKS_REQUIRED_FROM = "2026-W52"  # first six-desk edition; ISO labels sort correctly across years


def publish_blockers(
    week_dir: Path,
    *,
    strict: bool,
    min_desks: int | None = None,
    excluded_desks: set[str] | tuple[str, ...] = (),
) -> list[str]:
    """Reasons this week must not be public. `strict` applies today's full checks (newest week only)."""
    if not (week_dir / "narrative.md").exists():
        return ["narrative.md missing"]
    if week_dir.name < DESKS_REQUIRED_FROM:
        return []
    from .render import DESK_IDS, load_desk_editions, load_overview

    out = list(check_week(week_dir)[0]) if strict else []
    if not load_overview(week_dir):
        out.append("overview.json missing or invalid")
    excluded = set(excluded_desks)
    desks = {d: j for d, j in load_desk_editions(week_dir).items() if d not in excluded}
    if min_desks is not None:
        if len(desks) < min_desks:
            out.append(f"only {len(desks)} desk(s) ready (need >= {min_desks})")
    else:
        absent = [d for d in DESK_IDS if d not in desks]
        if absent:
            out.append("desks missing: " + ", ".join(absent))
    stale = [d for d, j in desks.items() if j.get("week") and j["week"] != week_dir.name]
    if stale:
        out.append("desks from another week: " + ", ".join(stale))
    return out


SIGNAL_ALIASES = {
    "Long-term trend": ("long-term trend", "200-day", "200 day"),
    "Short-term trend": ("short-term trend", "50-day", "50 day"),
    "Drawdown": ("drawdown",),
    "Breadth": ("breadth",),
    "Volatility": ("volatility", "vix"),
    "Vol term structure": ("term structure", "vix3m", "vix/vix3m"),
    "Credit": ("credit", "hy spread", "high-yield", "oas"),
    "Monetary policy": ("policy", "2-year", "2y "),
}


def _short(label: str) -> str:
    return re.sub(r"\s*\(.*\)$", "", label).strip()


def _norm(x: str) -> str:
    return re.sub(r"\s*/\s*", "/", x.lower())


def _mentioned(r: dict, text: str) -> bool:
    low = _norm(re.sub(r"\(https?://[^)\s]+\)", "", text))  # links don't count as mentions
    names = {_norm(_short(r["label"])), r["key"].lower(), _norm(_short(r["label"]).replace(" ratio", ""))}
    sym = r.get("symbol", "")
    if sym and sym.isalpha() and len(sym) >= 2:
        names.add(sym.lower())
    first = _short(r["label"]).split()[0].lower() if _short(r["label"]) else ""
    if len(first) >= 3 and first not in {"gold", "us", "s&p", "the", "top", "copper", "silver"}:
        names.add(first)
    return any(re.search(r"(?<![a-z])" + re.escape(n) + r"(?![a-z])", low) for n in names if n)


def coverage_errors(s: dict, secs: dict, text: str, week_dir: Path, warnings: list[str]) -> list[str]:
    """Content coverage: the story must explain what mattered this week (not just be well-formed)."""
    errs: list[str] = []
    by_key = {r["key"]: r for r in s["instruments"]}
    sec = lambda sid: secs.get(sid, {}).get("raw", "")  # noqa: E731

    # 1. Every notable / surprising instrument (outside the sector screen) is discussed somewhere.
    keys = [k for k in dict.fromkeys(s.get("notable", []) + s.get("surprises", []))
            if k in by_key and by_key[k]["group"] not in ("sectors", "industries", "regime_inputs", "breadth")]
    missing = [_short(by_key[k]["label"]) for k in keys if not _mentioned(by_key[k], text)]
    if missing:
        errs.append("Notable/surprising moves not discussed anywhere: " + ", ".join(missing))

    # 2. Big tech movers are explained in the Top tech section.
    tech = sec("tech")
    big = [r for r in s["instruments"] if r["group"] == "megacap_tech" and r.get("chg_1w") is not None
           and (abs(r["chg_1w"]) >= 5 or abs(r.get("z_1w") or 0) >= 1.5)]
    miss = [_short(r["label"]) for r in big if not _mentioned(r, tech)]
    if tech and miss:
        errs.append("Top tech section must explain these big movers: " + ", ".join(miss))

    # 2b. Diversification lens follows the standing KOSPI volatility/correlation check.
    if sec("diversification") and "kospi" not in sec("diversification").lower():
        errs.append("Diversification lens must discuss KOSPI explicitly (the reader's standing question).")

    # 3. Watchlist section covers each of the reader's names.
    wl = sec("watchlist").lower()
    if wl:
        need = {"Gold": ("gold",), "GDX": ("gdx",), "S&P 500": ("s&p",), "Nifty 50": ("nifty",),
                "Alphabet": ("alphabet", "googl"), "Lilly/Novo": ("lilly", "novo")}
        gaps = [n for n, alts in need.items() if not any(a in wl for a in alts)]
        if gaps:
            errs.append("Your watchlist section is missing: " + ", ".join(gaps))

    # 4. Regime flips are explained.
    reg = sec("regime").lower()
    flips = [f["name"] for f in s.get("regime_flips", [])
             if not any(a in reg for a in SIGNAL_ALIASES.get(f["name"], (f["name"].lower(),)))]
    if reg and flips:
        errs.append("Regime section must explain these flipped signals: " + ", ".join(flips))

    # 5. Timeline anchors the week: at least 3 distinct dates inside Mon–Fri.
    days = {d["date"] for d in s.get("week_days", [])}
    from .render import parse_timeline
    inweek: set[str] = set()
    for e in parse_timeline(sec("timeline")):
        try:
            pd.Timestamp(e["date"])
        except (ValueError, TypeError):
            continue
        if e["date"] in days:
            inweek.add(e["date"])
    if sec("timeline") and len(inweek) < 3:
        errs.append(f"Timeline has events on only {len(inweek)} trading days of the week; cover at least 3.")

    # 6. Deep dive is substantive.
    dd = sec("deepdive")
    if dd:
        if word_count(dd) < 350:
            errs.append(f"Deep dive is {word_count(dd)} words; it needs 400–600.")
        if "{{chart:" not in dd:
            errs.append("Deep dive needs at least one {{chart:...}} shortcode.")
        if len(re.findall(r"\]\((https?://[^)\s]+)\)", dd)) < 2:
            errs.append("Deep dive needs at least two linked sources.")

    # 7. Next week has scenarios.
    nxt = sec("calendar")
    if nxt and len(re.findall(r"(?im)^\s*[-*]?\s*\**\s*if\b", nxt)) < 2:
        errs.append("Next week needs at least two 'If X → then Y; watch Z' scenario bullets.")

    # 8. Threads continue last week's series.
    prev = week_dir.parent / _prev_week(s)
    try:
        prev_threads = json.loads((prev / "threads.json").read_text()).get("threads", [])
        cur = json.loads((week_dir / "threads.json").read_text()).get("threads", [])
        cur_ids = {x.get("id") for x in cur}
        dropped = [x["title"] for x in prev_threads if x.get("status") != "resolved" and x.get("id") not in cur_ids]
        if dropped:
            errs.append("threads.json dropped last week's threads (keep them, or mark them resolved): "
                        + ", ".join(dropped))
    except (FileNotFoundError, json.JSONDecodeError):
        pass

    # Readability: this is a story for a human, not analyst notes.
    plain = re.sub(r"\{\{chart:[^}]*\}\}", "", text)
    codes = sorted(set(re.findall(r"`([^`]+)`", plain)))
    if codes:
        errs.append("Don't use code formatting or raw data keys in the story (write plain names, e.g. "
                    "'the 2-year yield', 'a 3.7σ move', 'Nov 6'): " + ", ".join(codes[:12]))
    bolds = len(re.findall(r"\*\*[^*]*\d[^*]*\*\*", text))
    limit = max(90, int(word_count(text) * 0.06))
    if bolds > limit:
        errs.append(f"{bolds} bolded figures — bold only the 1–2 numbers that carry each point (max ~{limit}).")
    dense = [ln.strip()[:60] for ln in text.splitlines()
             if LIST_START.match(ln) and len(re.findall(r"[+\-−]?\d[\d,.]*\s?(?:%|bp)", ln)) > 8]
    if dense:
        errs.append(f"{len(dense)} bullet(s) pack more than 8 figures — explain, don't list (the tables hold the data): "
                    + " | ".join(dense[:3]))
    if text.count("{{chart:") > 7:
        warnings.append(f"{text.count('{{chart:')} charts embedded in the story; keep it to the 3–6 that carry the argument.")
    warnings += readability_warnings(text)

    # Softer signals.
    if text.count("Read.") < 4:
        warnings.append("Use a labelled **Read.** interpretation in at least 4 sections.")
    if s.get("watch_scorecard", {}).get("items") and "watch" not in (sec("brief") + sec("regime") + sec("calendar")).lower():
        warnings.append("Mention how last week's watch-list levels played out (brief, regime or next week).")
    from urllib.parse import urlparse
    domains = {urlparse(u).netloc for u in re.findall(r"\]\((https?://[^)\s]+)\)", text)}
    if len(domains) < 5:
        warnings.append(f"Links come from only {len(domains)} sites; diversify sources.")
    return errs


def _prev_week(s: dict) -> str:
    from .metrics import iso_week_label
    return iso_week_label(pd.Timestamp(s["asof"]) - pd.Timedelta(days=7))

