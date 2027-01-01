"""Deterministic `episode_bundle.json` exporter bridging `reports/<WEEK>/` to Remotion (`zod`)."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from ..metrics import DIAGNOSTIC_KEYS
from .config import DeskEpisodeConfig, EpisodeConfig

EXCLUDED_Z_GROUPS = frozenset({"regime_inputs", "breadth"})
HIST_VOL_KEYS = ("vvix", "vix9d", "vix6m", "move")
DEFAULT_HOLDINGS_REMAP = {"your holdings": "Focus set", "your watchlist": "Focus set"}


def _read_json(path: Path) -> Any:
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _read_csv_series(csv_path: Path, keys: tuple[str, ...]) -> dict[str, dict[str, list[Any]]]:
    if not csv_path.exists():
        return {}
    out: dict[str, dict[str, list[Any]]] = {k: {"dates": [], "values": []} for k in keys}
    with csv_path.open(encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        date_col = "date" if reader.fieldnames and "date" in reader.fieldnames else (reader.fieldnames[0] if reader.fieldnames else "")
        for row in reader:
            dt = row.get(date_col, "")
            if not dt:
                continue
            for k in keys:
                raw = row.get(k, "")
                if raw in ("", None):
                    continue
                try:
                    val = float(raw)
                except ValueError:
                    continue
                out[k]["dates"].append(dt)
                out[k]["values"].append(round(val, 4))
    return out


def _derive_z_values(snapshot: dict[str, Any]) -> list[float]:
    vals: list[float] = []
    for row in snapshot.get("instruments", []):
        if not isinstance(row, dict):
            continue
        key = row.get("key")
        if key in DIAGNOSTIC_KEYS or row.get("group") in EXCLUDED_Z_GROUPS:
            continue
        z = row.get("z_1w")
        if isinstance(z, (int, float)) and not isinstance(z, bool):
            vals.append(round(float(z), 4))
    return vals


def _remap_text(text: str) -> str:
    out = text
    for bad, good in (
        ("Your holdings", "Focus set"),
        ("your holdings", "Focus set"),
        ("Your watchlist", "Focus set"),
        ("your watchlist", "Focus set"),
        ("your core trio", "core diversifiers"),
    ):
        out = out.replace(bad, good)
    return out


_TEXT_FIELDS = ("label", "detail", "title", "text", "summary", "note", "mechanism")


def _sanitize_text_fields(obj: dict[str, Any]) -> None:
    for key in _TEXT_FIELDS:
        if isinstance(obj.get(key), str):
            obj[key] = _remap_text(obj[key])


def _sanitize_storymap(storymap: dict[str, Any] | None) -> dict[str, Any] | None:
    """Remap legacy `'Your holdings'` labels across `mindmap`, `causal` nodes & edges for public-safe video."""
    if not storymap or not isinstance(storymap, dict):
        return None
    cleaned = json.loads(json.dumps(storymap))
    mm = cleaned.get("mindmap")
    if isinstance(mm, dict):
        if isinstance(mm.get("center"), str):
            mm["center"] = _remap_text(mm["center"])
        for branch in mm.get("branches") or []:
            if isinstance(branch, dict):
                lbl = str(branch.get("label", "")).strip()
                if lbl.lower() in DEFAULT_HOLDINGS_REMAP:
                    branch["label"] = DEFAULT_HOLDINGS_REMAP[lbl.lower()]
                else:
                    _sanitize_text_fields(branch)
                if isinstance(branch.get("items"), list):
                    branch["items"] = [_remap_text(str(x)) for x in branch["items"]]
    causal = cleaned.get("causal")
    for node_list in (cleaned.get("nodes"), (causal if isinstance(causal, dict) else {}).get("nodes")):
        for node in node_list or []:
            if isinstance(node, dict):
                lbl = str(node.get("label", "")).strip()
                if lbl.lower() in DEFAULT_HOLDINGS_REMAP:
                    node["label"] = DEFAULT_HOLDINGS_REMAP[lbl.lower()]
                _sanitize_text_fields(node)
    if isinstance(causal, dict):
        for edge in causal.get("edges") or []:
            if isinstance(edge, dict):
                _sanitize_text_fields(edge)
    return cleaned


def _sanitize_threads(threads: dict[str, Any] | None) -> dict[str, Any] | None:
    """Remap legacy personal/portfolio framing across `threads.json` for public-safe video."""
    if not threads or not isinstance(threads, dict):
        return None
    cleaned = json.loads(json.dumps(threads))
    for item in cleaned.get("threads") or []:
        if not isinstance(item, dict):
            continue
        _sanitize_text_fields(item)
        for upd in item.get("updates") or []:
            if isinstance(upd, dict):
                _sanitize_text_fields(upd)
    return cleaned


def _strip_prev_week_bloat(prev_week: dict[str, Any] | None) -> dict[str, Any] | None:
    if not prev_week or not isinstance(prev_week, dict):
        return None
    out = dict(prev_week)
    cr = out.get("curve_regime")
    if isinstance(cr, dict) and "history" in cr:
        out["curve_regime"] = {k: v for k, v in cr.items() if k != "history"}
    return out


def _decimate(series: dict[str, Any] | None, max_points: int = 120) -> dict[str, Any] | None:
    """Downsample all list fields sharing length with `dates`, preserving non-array metadata."""
    if not series or not isinstance(series, dict):
        return series
    dates = series.get("dates")
    if not isinstance(dates, list) or len(dates) <= max_points:
        return series
    n = len(dates)
    step = max(1, (n + max_points - 1) // max_points)
    idx = list(range(0, n, step))
    if idx[-1] != n - 1:
        idx.append(n - 1)
    out: dict[str, Any] = {}
    for k, v in series.items():
        if isinstance(v, list) and len(v) == n:
            out[k] = [v[i] for i in idx]
        else:
            out[k] = v
    return out


def build_episode_bundle(
    week_dir: Path,
    *,
    prev_week_dir: Path | None = None,
    script: dict[str, Any] | None = None,
    words: list[dict[str, Any]] | None = None,
    spoken_words: list[dict[str, Any]] | None = None,
    cfg: EpisodeConfig | None = None,
    veo_durations_frames: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Compile a compact, public-safe `episode_bundle.json` (schema v1.0) for Remotion."""
    ep = EpisodeConfig() if cfg is None else cfg
    snap = _read_json(week_dir / "snapshot.json")
    if not snap:
        raise FileNotFoundError(f"Missing snapshot.json in {week_dir}")
    script_data = script if script is not None else _read_json(week_dir / "video" / "video_script.json")
    storymap = _sanitize_storymap(_read_json(week_dir / "map.json"))
    threads = _sanitize_threads(_read_json(week_dir / "threads.json"))
    prev_snap = _read_json(prev_week_dir / "snapshot.json") if prev_week_dir else None

    inst_by_key = {
        r["key"]: {
            "key": r["key"],
            "label": r.get("label"),
            "group": r.get("group"),
            "unit": r.get("unit"),
            "last": r.get("last"),
            "last_date": r.get("last_date"),
            "chg_1w": r.get("chg_1w"),
            "chg_1m": r.get("chg_1m"),
            "chg_ytd": r.get("chg_ytd"),
            "z_1w": r.get("z_1w"),
            "vs_50d": r.get("vs_50d"),
            "vs_200d": r.get("vs_200d"),
            "rsi14": r.get("rsi14"),
            "prelim": bool(r.get("prelim")),
        }
        for r in snap.get("instruments", [])
        if isinstance(r, dict) and r.get("key")
    }

    liq = snap.get("liquidity") or {}
    liq_series = liq.get("series") or {}
    vol = snap.get("vol") or {}
    gold = snap.get("gold_fv") or {}
    cot_rows = snap.get("positioning") or []
    ws = snap.get("watch_scorecard") or {}
    ws_items = [it for it in (ws.get("items") or []) if isinstance(it, dict)]
    ws_hit = ws.get("hit")
    ws_total = ws.get("total")
    if ws_total is None and ws_items:
        ws_total = len(ws_items)
    if ws_hit is None and ws_items:
        ws_hit = sum(1 for it in ws_items if str(it.get("result", "")).lower() == "hit")

    out: dict[str, Any] = {
        "schema_version": ep.schema_version,
        "week": snap.get("week"),
        "asof": snap.get("asof"),
        "warnings": snap.get("warnings") or [],
        "video": {
            "width": ep.width,
            "height": ep.height,
            "fps": ep.fps,
            "sample_rate": ep.sample_rate,
            "caption_safe_bottom_px": ep.caption_safe_bottom_px,
        },
        "regime": snap.get("regime"),
        "prev_regime": (prev_snap or {}).get("regime"),
        "prev_week": _strip_prev_week_bloat(snap.get("prev_week")),
        "regime_history": snap.get("regime_history"),
        "wow_ledger": snap.get("wow_ledger") or [],
        "contradictions": snap.get("contradictions") or [],
        "z_dist": {
            **(snap.get("z_dist") or {}),
            "values": _derive_z_values(snap),
        },
        "recent_daily": snap.get("recent_daily"),
        "watch_scorecard": {
            "week": ws.get("week"),
            "hit": ws_hit,
            "total": ws_total,
            "items": [
                it for it in ws_items
                if it.get("key") in ("spx", "vix", "ust10", "hy_oas", "dxy", "gold")
            ],
        },
        "liquidity": {
            "score": liq.get("score"),
            "max": liq.get("max", 4),
            "label": liq.get("label"),
            "signals": liq.get("signals"),
            "curve_regime": liq.get("curve_regime"),
            "srf_source": liq.get("srf_source"),
            "srf_note": liq.get("srf_note"),
            "series": {k: _decimate(v, 104) for k, v in liq_series.items()},
        },
        "sofr_rates": snap.get("sofr_rates"),
        "decomp_10y": snap.get("decomp_10y"),
        "fed_path": snap.get("fed_path"),
        "curve": snap.get("curve"),
        "vol": {
            **{k: vol.get(k) for k in ("asof", "gauges", "rv20", "vix", "vix_vix3m", "vix_vix3m_last", "vrp")},
            "csv_history": _read_csv_series(week_dir / "weekly_closes.csv", HIST_VOL_KEYS),
        },
        "corr_breaks": snap.get("corr_breaks"),
        "breadth_internals": snap.get("breadth_internals"),
        "rotation_trails": snap.get("rotation_trails"),
        "diversification": snap.get("diversification"),
        "miners_beta": snap.get("miners_beta"),
        "gold_fv": {
            "asof": gold.get("asof"),
            "model": gold.get("model"),
            "level_fit": gold.get("level_fit"),
            "chg26w_fit": gold.get("chg26w_fit"),
            "series": _decimate(gold.get("series"), 120) if isinstance(gold.get("series"), dict) else None,
        },
        "positioning": {
            "price_contracts": [r for r in cot_rows if isinstance(r, dict) and r.get("price_unit") != "yield"],
            "yield_contracts": [r for r in cot_rows if isinstance(r, dict) and r.get("price_unit") == "yield"],
        },
        "instruments": inst_by_key,
        "storymap": storymap,
        "threads": threads,
        "script": script_data,
        "words": words or [],
    }
    if veo_durations_frames is not None:
        out["veo_durations_frames"] = dict(veo_durations_frames)
    return out


def build_desk_bundle(
    week_dir: Path,
    desk_id: str,
    *,
    desk_json: dict[str, Any],
    prev_week_dir: Path | None = None,
    script: dict[str, Any] | None = None,
    words: list[dict[str, Any]] | None = None,
    spoken_words: list[dict[str, Any]] | None = None,
    cfg: EpisodeConfig | None = None,
    desk_cfg: DeskEpisodeConfig | None = None,
    veo_durations_frames: dict[str, int] | None = None,
    available_veo: list[str] | None = None,
    backdrops: list[str] | None = None,
    storyboard: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Export `episode_bundle.json` for `DeskStoryboard`, reusing snapshot data + desk JSON metadata."""
    from .script_check import compile_desk_script

    ep = EpisodeConfig() if cfg is None else cfg
    dcfg = DeskEpisodeConfig() if desk_cfg is None else desk_cfg
    snap = _read_json(week_dir / "snapshot.json") or {}
    compiled = (
        script
        if script is not None
        else compile_desk_script(desk_json, snapshot=snap, episode_cfg=ep, desk_cfg=dcfg)
    )
    beat_footnotes = {
        str(b.get("id") or b.get("beat_id")): str(b.get("footnote") or "").strip()
        for b in ((desk_json.get("video") or {}).get("beats") or [])
        if isinstance(b, dict) and str(b.get("footnote") or "").strip()
    }
    if beat_footnotes and isinstance(compiled, dict) and isinstance(compiled.get("acts"), list):
        synced_acts: list[dict[str, Any]] = []
        for act in compiled["acts"]:
            if not isinstance(act, dict):
                synced_acts.append(act)
                continue
            synced_beats: list[dict[str, Any]] = []
            for beat in act.get("beats") or []:
                if isinstance(beat, dict) and not beat.get("footnote"):
                    fn = beat_footnotes.get(str(beat.get("beat_id") or ""))
                    if fn:
                        beat = {**beat, "footnote": fn}
                synced_beats.append(beat)
            synced_acts.append({**act, "beats": synced_beats})
        compiled = {**compiled, "acts": synced_acts}
    out = build_episode_bundle(
        week_dir,
        prev_week_dir=prev_week_dir,
        script=compiled,
        words=words,
        cfg=ep,
        veo_durations_frames=veo_durations_frames if veo_durations_frames is not None else {},
    )
    out["video"]["end_slate_hold_ms"] = dcfg.end_slate_hold_ms
    out["desk_id"] = desk_id
    out["mode"] = str(desk_json.get("mode") or "active")
    out["desk"] = desk_json
    out["available_veo"] = list(available_veo or [])
    out["backdrops"] = list(backdrops or [])
    if storyboard is not None:
        out["storyboard"] = storyboard
    resolved_spoken = spoken_words
    if resolved_spoken is None:
        sw_path = week_dir / "video" / "desks" / desk_id / "spoken_words.json"
        if sw_path.exists():
            loaded_sw = _read_json(sw_path)
            if isinstance(loaded_sw, list):
                resolved_spoken = loaded_sw
    if resolved_spoken is not None:
        out["spoken_words"] = resolved_spoken
    return out
