"""Deterministic desk `context_pack.json` builder grounded strictly in `snapshot.json`."""

from __future__ import annotations

import json
import os
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from .config import DESK_IDS

SCHEMA_VERSION = "4.0"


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
    from ..us_calendar import month_turn_bdays

    cur = date.fromisoformat(asof_str[:10])
    out: list[dict[str, str]] = []
    seen_bd = 0
    while seen_bd < business_days:
        cur += timedelta(days=1)
        if cur.weekday() >= 5:
            continue
        seen_bd += 1
        _, last_dt = month_turn_bdays(cur.year, cur.month)
        if cur == last_dt:
            if cur.month == 12:
                kind = "year-end turn"
            elif cur.month in (3, 6, 9):
                kind = "quarter-end turn"
            else:
                kind = "month-end turn"
            out.append({"date": cur.isoformat(), "kind": kind})
    return out


def _select_dynamic_rows(
    dates: list[str],
    values: list[Any],
    turns: list[Any] | None,
    *,
    value_key: str,
    n_peaks: int = 3,
    n_recent_turns: int = 5,
    n_tail: int = 5,
) -> list[dict[str, Any]]:
    """Select peak turn/stress prints, recent turn dates, and latest tail prints (no hardcoded dates)."""
    turn_list = turns if isinstance(turns, list) else []
    all_rows: list[dict[str, Any]] = []
    for idx, dt in enumerate(dates):
        if idx >= len(values):
            continue
        all_rows.append({
            "date": str(dt),
            value_key: values[idx],
            "turn": turn_list[idx] if idx < len(turn_list) else None,
        })
    if not all_rows:
        return []
    keep_dates: set[str] = {r["date"] for r in all_rows[-n_tail:]}
    turn_rows = [r for r in all_rows if r.get("turn")]
    for r in turn_rows[-n_recent_turns:]:
        keep_dates.add(r["date"])
    numeric_rows = [
        r for r in all_rows
        if isinstance(r.get(value_key), (int, float)) and not isinstance(r.get(value_key), bool)
    ]
    for r in sorted(numeric_rows, key=lambda x: abs(float(x[value_key])), reverse=True)[:n_peaks]:
        keep_dates.add(r["date"])
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for r in all_rows:
        dt = r["date"]
        if dt in keep_dates and dt not in seen:
            seen.add(dt)
            out.append(r)
    return out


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
    srf_history = _select_dynamic_rows(srf_dates, srf_vals, srf_turns, value_key="accepted_b")

    si_dates = si.get("dates") or []
    si_vals = si.get("values") or []
    si_turns = si.get("turns") or []
    si_history = _select_dynamic_rows(si_dates, si_vals, si_turns, value_key="bp")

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
            "SRF offering rate is stored as a scalar latest_offering_rate only (no per-day historical rate in snapshot.json).",
            "Use only events in week_ahead; never state auction tails (no free source) or economists' forecasts (use fed_path for market pricing).",
        ],
    }


def _slim_instrument(row: dict[str, Any], *, add_spread_bp: bool = False) -> dict[str, Any]:
    out = {
        k: row.get(k)
        for k in (
            "key",
            "label",
            "group",
            "unit",
            "last",
            "last_date",
            "chg_1w",
            "chg_1m",
            "chg_3m",
            "chg_ytd",
            "z_1w",
            "pctile_1y",
            "pctile_52w",
            "vs_50d",
            "vs_200d",
            "ma50",
            "ma200",
            "rsi14",
            "vol_ann",
            "prelim",
        )
        if k in row
    }
    if add_spread_bp and row.get("unit") == "spread":
        last = row.get("last")
        if isinstance(last, (int, float)) and not isinstance(last, bool):
            out["oas_bp"] = round(float(last) * 100.0, 1)
            out["oas_unit_note"] = "converted from % in instrument.last to bp (chg_1w is already bp)"
    return out


def _select_instruments(
    snapshot: dict[str, Any],
    groups: tuple[str, ...],
    *,
    add_spread_bp: bool = False,
) -> list[dict[str, Any]]:
    wanted = set(groups)
    return [
        _slim_instrument(r, add_spread_bp=add_spread_bp)
        for r in (snapshot.get("instruments") or [])
        if isinstance(r, dict) and r.get("group") in wanted
    ]


def _select_positioning(snapshot: dict[str, Any], keys: tuple[str, ...]) -> list[dict[str, Any]]:
    wanted = set(keys)
    out: list[dict[str, Any]] = []
    for r in snapshot.get("positioning") or []:
        if not isinstance(r, dict) or r.get("key") not in wanted:
            continue
        item = {k: v for k, v in r.items() if k != "series"}
        if r.get("inverse_price"):
            item["inverse_price"] = True
        out.append(item)
    return out


def _select_macro(snapshot: dict[str, Any], keys: tuple[str, ...]) -> list[dict[str, Any]]:
    wanted = set(keys)
    out: list[dict[str, Any]] = []
    for r in snapshot.get("macro") or []:
        if isinstance(r, dict) and r.get("key") in wanted:
            out.append({k: v for k, v in r.items() if k != "series"})
    return out


def _filter_warnings(snapshot: dict[str, Any], tokens: tuple[str, ...]) -> list[str]:
    low_tokens = tuple(t.lower() for t in tokens)
    return [
        str(w)
        for w in (snapshot.get("warnings") or [])
        if any(tok in str(w).lower() for tok in low_tokens)
    ]


def _equities_pack(snapshot: dict[str, Any]) -> dict[str, Any]:
    reg_hist = snapshot.get("regime_history") or []
    z_dist = snapshot.get("z_dist") or {}
    return {
        "regime_flips": snapshot.get("regime_flips") or [],
        "regime_history_12w": reg_hist[-12:],
        "breadth": snapshot.get("breadth"),
        "breadth_internals": snapshot.get("breadth_internals"),
        "rotation_trails": snapshot.get("rotation_trails"),
        "z_dist": {k: v for k, v in z_dist.items() if k != "values"},
        "instruments": _select_instruments(
            snapshot, ("equities_us", "sectors", "industries", "megacap_tech", "breadth")
        ),
        "positioning": _select_positioning(snapshot, ("es_lev", "es_am", "ndx_lev")),
        "contradictions": snapshot.get("contradictions") or [],
        "caveats": [
            "Cite 10Y Treasury yields in <=1 clause as an input; rates desk owns PCE and auction mechanics.",
            "Note thin holiday volume when interpreting 1W megacap vs industry breadth moves.",
        ],
    }


def _rates_pack(snapshot: dict[str, Any]) -> dict[str, Any]:
    liq = snapshot.get("liquidity") or {}
    cr = liq.get("curve_regime") or {}
    cr_slim = {k: v for k, v in cr.items() if k != "history"}
    return {
        "curve": snapshot.get("curve"),
        "curve_regime": cr_slim,
        "decomp_10y": snapshot.get("decomp_10y"),
        "fed_path": snapshot.get("fed_path"),
        "instruments": _select_instruments(snapshot, ("rates",)),
        "prelim": snapshot.get("prelim"),
        "warnings": _filter_warnings(snapshot, ("THREEFYTP10", "term premium", "ust", "treasury")),
        "macro": _select_macro(snapshot, ("cpi", "core_cpi", "core_pce", "payrolls", "unrate", "claims")),
        "positioning": _select_positioning(snapshot, ("ust2_lev", "ust10_lev", "ust30_lev")),
        "caveats": [
            "Flag preliminary UST yields (P) when present in prelim[] and matched-close vs prelim offset on decomp_10y.",
            "Note THREEFYTP10 term-premium staleness when present in warnings[].",
        ],
    }


def _credit_vol_pack(snapshot: dict[str, Any]) -> dict[str, Any]:
    vol = snapshot.get("vol") or {}
    gauges = vol.get("gauges") or {}
    return {
        "instruments": _select_instruments(snapshot, ("credit", "bond_etfs", "regime_inputs"), add_spread_bp=True),
        "vol": {
            "asof": vol.get("asof"),
            "rv20": vol.get("rv20"),
            "vix": vol.get("vix"),
            "vix_vix3m_last": vol.get("vix_vix3m_last"),
            "vrp": vol.get("vrp"),
            "gauges": gauges,
        },
        "macro": _select_macro(snapshot, ("nfci", "stlfsi")),
        "positioning": _select_positioning(snapshot, ("vix_lev",)),
        "contradictions": snapshot.get("contradictions") or [],
        "caveats": [
            "Credit OAS `instruments[].last` is stored in % (e.g., 3.55 = 355 bp); use `oas_bp` for bp parity while `chg_1w` is already in bp.",
        ],
    }


def _gold_metals_pack(snapshot: dict[str, Any]) -> dict[str, Any]:
    gfv = snapshot.get("gold_fv") or {}
    level_fit = gfv.get("level_fit") or {}
    chg26_fit = gfv.get("chg26w_fit") or {}
    return {
        "instruments": _select_instruments(snapshot, ("precious", "gold_miners", "industrial")),
        "miners_beta": snapshot.get("miners_beta"),
        "gold_fv": {
            "model": gfv.get("model"),
            "asof": gfv.get("asof"),
            "cpi_date": gfv.get("cpi_date"),
            "train_start": gfv.get("train_start"),
            "train_end": gfv.get("train_end"),
            "n_train": gfv.get("n_train"),
            "caveat": gfv.get("caveat"),
            "level_fit": level_fit,
            "chg26w_fit": {k: v for k, v in chg26_fit.items() if k != "series"},
            "gold_inr": gfv.get("gold_inr"),
        },
        "positioning": _select_positioning(snapshot, ("gold_mm", "silver_mm", "copper_mm")),
        "caveats": [
            "level_fit is out_of_domain=true; never describe its residual as 'overvalued' — focus on chg26w_fit attribution.",
            "Keep gold_inr strictly impersonal (macro FX-translated benchmark only, zero personal holder framing).",
        ],
    }


def _global_macro_pack(snapshot: dict[str, Any]) -> dict[str, Any]:
    cb = snapshot.get("corr_breaks") or {}
    breaks = [b for b in (cb.get("breaks") or []) if isinstance(b, dict)]
    strong_breaks = [b for b in breaks if abs(float(b.get("fisher_z") or 0.0)) >= 2.8]
    nominal_ust10_breaks = [
        b for b in breaks if b.get("b") == "ust10" or b.get("a") == "ust10"
    ]
    strong_ust10_breaks = [
        b for b in strong_breaks if b.get("b") == "ust10" or b.get("a") == "ust10"
    ]
    strong_real10_breaks = [
        b for b in strong_breaks if b.get("b") == "real10" or b.get("a") == "real10"
    ]
    return {
        "instruments": _select_instruments(snapshot, ("equities_global", "context")),
        "corr_breaks": {
            "recent_weeks": cb.get("recent_weeks"),
            "prior_weeks": cb.get("prior_weeks"),
            "pairs_count": len(cb.get("pairs") or []),
            "total_breaks": len(breaks),
            "strong_breaks_z28_count": len(strong_breaks),
            "strong_ust10_breaks_count": len(strong_ust10_breaks),
            "strong_real10_breaks_count": len(strong_real10_breaks),
            "nominal_ust10_breaks_count": len(nominal_ust10_breaks),
            "reconciliation_note": (
                f"{len(breaks)} total flagged breaks in snapshot; "
                f"{len(strong_breaks)} strong ({len(strong_ust10_breaks)} UST10 + {len(strong_real10_breaks)} real10), "
                f"{len(nominal_ust10_breaks)} nominal UST10 pairs overall."
            ),
            "top_breaks": breaks[:10],
            "all_breaks": breaks,
        },
        "diversification": snapshot.get("diversification"),
        "warnings": _filter_warnings(snapshot, ("DTWEXBGS", "usd", "trade-weighted")),
        "macro": _select_macro(snapshot, ("cpi", "core_cpi", "core_pce", "payrolls", "unrate", "claims", "nfci", "stlfsi")),
        "positioning": _select_positioning(snapshot, ("jpy_lev", "dxy_lev", "wti_mm")),
        "caveats": [
            "jpy_lev carries inverse_price=true — clarify quote polarity (USD/JPY vs JPY futures).",
            "Reconcile total_breaks vs strong_breaks_z28_count explicitly; do not mix 5 vs 8 vs 18 counts.",
            "Tag external news (e.g., Tokyo CPI, BoJ Ueda, PBOC LPR) outside snapshot.json.",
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
    try:
        from ..traps import data_traps
        traps_list = data_traps(snapshot) if asof_str else []
    except (ValueError, KeyError, TypeError) as exc:
        traps_list = [f"data_traps unavailable: {type(exc).__name__}"]
    base: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "week": str(snapshot.get("week") or ""),
        "asof": asof_str,
        "desk_id": desk_id,
        "regime": snapshot.get("regime"),
        "upcoming_turns": upcoming_turn_dates(asof_str, business_days=10),
        "week_ahead": snapshot.get("week_ahead"),
        "auction_results": snapshot.get("auction_results") if desk_id == "rates" else None,
        "history": (snapshot.get("history") or {}).get(desk_id) if isinstance(snapshot.get("history"), dict) else None,
        "data_traps": traps_list,
    }
    extractors = {
        "liquidity": _liquidity_pack,
        "equities": _equities_pack,
        "rates": _rates_pack,
        "credit-vol": _credit_vol_pack,
        "gold-metals": _gold_metals_pack,
        "global-macro": _global_macro_pack,
    }
    base.update(extractors.get(desk_id, lambda s: _generic_desk_pack(s, desk_id))(snapshot))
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
