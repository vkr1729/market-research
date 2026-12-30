"""Deterministic desk `context_pack.json` builder grounded strictly in `snapshot.json`."""

from __future__ import annotations

import calendar
import json
import os
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from .config import DESK_IDS

SCHEMA_VERSION = "4.0"

_LIQ_SRF_KEY_DATES: tuple[str, ...] = (
    "2025-12-26",
    "2025-12-29",
    "2025-12-31",
    "2026-01-02",
    "2026-11-27",
    "2026-11-30",
    "2026-12-01",
    "2026-12-02",
    "2026-12-18",
    "2026-12-22",
    "2026-12-23",
    "2026-12-24",
)
_LIQ_SOFR_IORB_KEY_DATES: tuple[str, ...] = (
    "2025-12-26",
    "2026-11-27",
    "2026-11-30",
    "2026-12-01",
    "2026-12-02",
    "2026-12-10",
    "2026-12-15",
    "2026-12-18",
    "2026-12-22",
    "2026-12-23",
)


def calibrated_state(pctile: float | None, *, beyond_trigger: bool = False) -> dict[str, str]:
    """Map percentile/trigger breach to calibrated 3-tier status badge (`<p60`, `p60–p85/90`, `>p90`)."""
    if beyond_trigger or (pctile is not None and pctile > 90.0):
        return {"state": "deviation", "symbol": "▲", "label": "▲ Deviation"}
    if pctile is not None and pctile >= 60.0:
        return {"state": "drift", "symbol": "◐", "label": "◐ Mild drift"}
    return {"state": "normal", "symbol": "●", "label": "● Normal"}


def format_quarter_label(iso_date: str | None) -> str | None:
    """Convert quarter-start ISO date (`YYYY-01-01/04-01/07-01/10-01`) to `Q1..Q4 YYYY`."""
    if not iso_date or len(iso_date) < 10:
        return None
    if iso_date[4:] == "-01-01":
        return f"Q1 {iso_date[:4]}"
    if iso_date[4:] == "-04-01":
        return f"Q2 {iso_date[:4]}"
    if iso_date[4:] == "-07-01":
        return f"Q3 {iso_date[:4]}"
    if iso_date[4:] == "-10-01":
        return f"Q4 {iso_date[:4]}"
    return iso_date


def upcoming_turn_dates(asof_str: str, *, business_days: int = 10) -> list[dict[str, str]]:
    """Return deterministic month/quarter/year-end turn dates within the next `business_days` weekdays."""
    if not asof_str:
        return []
    cur = date.fromisoformat(asof_str[:10])
    out: list[dict[str, str]] = []
    seen_bd = 0
    while seen_bd < business_days:
        cur += timedelta(days=1)
        if cur.weekday() >= 5:
            continue
        seen_bd += 1
        last_dom = calendar.monthrange(cur.year, cur.month)[1]
        # Last calendar day (if weekday) or final Friday when month-end falls on weekend.
        last_dt = date(cur.year, cur.month, last_dom)
        while last_dt.weekday() >= 5:
            last_dt -= timedelta(days=1)
        if cur == last_dt:
            if cur.month == 12:
                kind = "year-end turn"
            elif cur.month in (3, 6, 9):
                kind = "quarter-end turn"
            else:
                kind = "month-end turn"
            out.append({"date": cur.isoformat(), "kind": kind})
    return out


def _pick_series_rows(
    dates: list[str],
    values: list[Any],
    turns: list[Any] | None,
    key_dates: tuple[str, ...],
    *,
    value_key: str,
) -> list[dict[str, Any]]:
    by_date: dict[str, dict[str, Any]] = {}
    turn_list = turns if isinstance(turns, list) else []
    for idx, dt in enumerate(dates):
        if idx >= len(values):
            continue
        by_date[str(dt)] = {
            "date": str(dt),
            value_key: values[idx],
            "turn": turn_list[idx] if idx < len(turn_list) else None,
        }
    rows: list[dict[str, Any]] = []
    for kd in key_dates:
        if kd in by_date:
            rows.append(by_date[kd])
    return rows


def _liquidity_pack(snapshot: dict[str, Any]) -> dict[str, Any]:
    liq = snapshot.get("liquidity") or {}
    meta = liq.get("meta") or {}
    fred = liq.get("fred_liq") or {}
    series = liq.get("series") or {}
    srf = series.get("srf") or {}
    si = series.get("sofr_iorb") or {}
    nl = series.get("net_liquidity") or {}
    rg_meta = meta.get("reserves_gdp_latest") or {}
    nl_meta = meta.get("net_liquidity_latest") or {}
    si_meta = meta.get("sofr_iorb_latest") or {}
    sr = snapshot.get("sofr_rates") or {}
    sr_latest = sr.get("latest") or {}
    sr_series = sr.get("series") or {}

    net_liq_t = nl_meta.get("level_t")
    wresbal_t = fred.get("wresbal_latest_t")
    other_liab_t = (
        round(float(net_liq_t) - float(wresbal_t), 4)
        if isinstance(net_liq_t, (int, float)) and isinstance(wresbal_t, (int, float))
        else None
    )

    nl_vals = nl.get("values") or []
    nl_d1w_b = (
        round((float(nl_vals[-1]) - float(nl_vals[-2])) * 1000.0, 1)
        if len(nl_vals) >= 2
        and isinstance(nl_vals[-1], (int, float))
        and isinstance(nl_vals[-2], (int, float))
        else None
    )

    slope_pp_wk = None
    for sig in liq.get("signals") or []:
        if isinstance(sig, dict) and sig.get("name") == "Reserves / GDP":
            slope_pp_wk = sig.get("slope_pp_wk")
            break

    srf_dates = srf.get("dates") or []
    srf_vals = srf.get("accepted_b") or []
    srf_turns = srf.get("turns") or []
    srf_history = _pick_series_rows(srf_dates, srf_vals, srf_turns, _LIQ_SRF_KEY_DATES, value_key="accepted_b")

    si_dates = si.get("dates") or []
    si_vals = si.get("values") or []
    si_turns = si.get("turns") or []
    si_history = _pick_series_rows(si_dates, si_vals, si_turns, _LIQ_SOFR_IORB_KEY_DATES, value_key="bp")

    # 1y max dispersion & IQR percentile computed strictly from sofr_rates.series.
    sr_dates = sr_series.get("dates") or []
    sr_disp = sr_series.get("sofr_disp_bp") or []
    disp_pairs = [
        (float(v), str(d))
        for d, v in zip(sr_dates, sr_disp)
        if isinstance(v, (int, float)) and not isinstance(v, bool)
    ]
    disp_1y_max = (
        {"date": max(disp_pairs, key=lambda x: x[0])[1], "bp": round(max(disp_pairs, key=lambda x: x[0])[0], 1)}
        if disp_pairs
        else None
    )

    p25_list = sr_series.get("sofr_p25") or []
    p75_list = sr_series.get("sofr_p75") or []
    iqr_hist = [
        round((float(h) - float(lo)) * 100.0, 2)
        for lo, h in zip(p25_list, p75_list)
        if isinstance(lo, (int, float)) and isinstance(h, (int, float))
    ]
    cur_iqr = sr_latest.get("iqr_bp")
    iqr_pctile = (
        round(sum(1 for x in iqr_hist if x <= float(cur_iqr) + 1e-9) / len(iqr_hist) * 100.0, 1)
        if iqr_hist and isinstance(cur_iqr, (int, float))
        else None
    )

    tgcr_list = sr_series.get("sofr_tgcr_bp") or []
    sofr_tgcr_recent_5 = [
        {"date": str(d), "bp": float(v)}
        for d, v in list(zip(sr_dates, tgcr_list))[-5:]
        if isinstance(v, (int, float))
    ]

    disp_pctile = sr_latest.get("disp_pctile_1y")
    return {
        "plumbing": {
            "walcl_latest_t": fred.get("walcl_latest_t"),
            "wdtgal_latest_b": fred.get("wdtgal_latest_b"),
            "wdtgal_d1w_b": fred.get("wdtgal_d1w_b"),
            "wlrral_latest_b": fred.get("wlrral_latest_b"),
            "net_liquidity_latest_t": net_liq_t,
            "net_liquidity_date": nl_meta.get("date"),
            "net_liquidity_d1w_b": nl_d1w_b,
            "net_liquidity_d13_b": nl_meta.get("d13_b"),
            "net_liquidity_d13_pct": nl_meta.get("d13_pct"),
            "net_liquidity_band_b": nl_meta.get("band_b"),
            "wresbal_latest_t": wresbal_t,
            "other_liabilities_t": other_liab_t,
            "reserves_gdp_pct": rg_meta.get("pct"),
            "reserves_date": rg_meta.get("reserves_date"),
            "gdp_date": rg_meta.get("gdp_date"),
            "gdp_quarter": format_quarter_label(rg_meta.get("gdp_date")),
            "slope_pp_wk": slope_pp_wk,
            "iorb_latest": fred.get("iorb_latest"),
            "iorb_date": fred.get("iorb_date"),
        },
        "srf_turn_history": srf_history,
        "srf_latest": meta.get("srf_latest"),
        "srf_latest_offering_rate": srf.get("latest_offering_rate"),
        "sofr_iorb_turn_history": si_history,
        "sofr_iorb_latest": si_meta,
        "sofr_distribution": {
            "latest_date": sr.get("latest_date"),
            "sofr": sr_latest.get("sofr"),
            "sofr_p1": sr_latest.get("sofr_p1"),
            "sofr_p25": sr_latest.get("sofr_p25"),
            "sofr_p75": sr_latest.get("sofr_p75"),
            "sofr_p99": sr_latest.get("sofr_p99"),
            "sofr_disp_bp": sr_latest.get("sofr_disp_bp"),
            "disp_pctile_1y": disp_pctile,
            "disp_badge": calibrated_state(float(disp_pctile) if isinstance(disp_pctile, (int, float)) else None),
            "disp_1y_max": disp_1y_max,
            "iqr_bp": cur_iqr,
            "iqr_pctile_1y": iqr_pctile,
            "iqr_badge": calibrated_state(iqr_pctile),
            "sofr_tgcr_recent_5": sofr_tgcr_recent_5,
            "sofr_vol_b": sr_latest.get("sofr_vol_b"),
        },
        "signals": liq.get("signals") or [],
        "caveats": [
            "SRF offering rate is stored as a scalar latest_offering_rate only (no per-day historical Dec 23 rate in snapshot.json).",
            "No external auction or tax-receipt calendar is stored in snapshot.json; upcoming_turns are deterministic weekday turn dates only.",
        ],
    }


def _generic_desk_pack(snapshot: dict[str, Any], desk_id: str) -> dict[str, Any]:
    instruments = [r for r in (snapshot.get("instruments") or []) if isinstance(r, dict)]
    positioning = [r for r in (snapshot.get("positioning") or []) if isinstance(r, dict)]
    return {
        "desk_summary": {
            "desk_id": desk_id,
            "regime": snapshot.get("regime"),
            "instruments_count": len(instruments),
            "positioning_count": len(positioning),
            "warnings": snapshot.get("warnings") or [],
        },
        "caveats": [
            "Deterministic summary pack; add desk-specific history extractors when expanding this desk.",
        ],
    }


def build_context_pack(snapshot: dict[str, Any], desk_id: str) -> dict[str, Any]:
    """Compile a deterministic, snapshot-grounded `context_pack.json` for `desk_id`."""
    if desk_id not in DESK_IDS:
        raise ValueError(f"Unknown desk_id {desk_id!r}; expected one of {', '.join(DESK_IDS)}.")
    asof_str = str(snapshot.get("asof") or "")
    base: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "week": str(snapshot.get("week") or ""),
        "asof": asof_str,
        "desk_id": desk_id,
        "regime": snapshot.get("regime"),
        "upcoming_turns": upcoming_turn_dates(asof_str, business_days=10),
    }
    if desk_id == "liquidity":
        base.update(_liquidity_pack(snapshot))
    else:
        base.update(_generic_desk_pack(snapshot, desk_id))
    return base


def write_context_pack(week_dir: Path, desk_id: str, out_path: Path | None = None) -> Path:
    snap_path = week_dir / "snapshot.json"
    if not snap_path.exists():
        raise FileNotFoundError(f"Missing snapshot.json in {week_dir}")
    snapshot = json.loads(snap_path.read_text(encoding="utf-8"))
    pack = build_context_pack(snapshot, desk_id)
    dest = out_path if out_path is not None else (week_dir / "video" / "desks" / desk_id / "context_pack.json")
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f".{dest.stem}.{os.getpid()}.tmp.json")
    try:
        tmp.write_text(json.dumps(pack, indent=2), encoding="utf-8")
        os.replace(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)
    return dest
