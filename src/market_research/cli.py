"""`mr fetch | render | weekly [--asof YYYY-MM-DD]`"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import posixpath
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import pandas as pd
import requests
from dotenv import load_dotenv

from . import analytics, jobs as jobs_mod, metrics, render, sources, verify

ROOT = Path(__file__).resolve().parents[2]
UNIVERSE = ROOT / "config" / "universe.toml"
REPORTS = Path(os.environ["MR_REPORTS_DIR"]).resolve() if os.environ.get("MR_REPORTS_DIR") else ROOT / "reports"
TEMPLATES = Path(__file__).resolve().parent / "templates"
PLAYBOOK = ROOT / "content" / "playbook.md"
HISTORY_DAYS = 760  # ~2 years: 1Y change + 52-week z-score lookback + 2y charts


def week_dir(asof: pd.Timestamp) -> Path:
    return REPORTS / metrics.iso_week_label(asof)


def prev_week_dir(asof: pd.Timestamp) -> Path:
    return week_dir(asof - pd.Timedelta(days=7))


def read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def _summarize_sofr_rates(df: pd.DataFrame, asof: pd.Timestamp, *, max_rows: int = 180) -> dict | None:
    """Compact summary + trailing series (<= max_rows) for NY Fed SOFR dispersion & TGCR spread."""
    if df is None or df.empty:
        return None
    sr = df.loc[df.index <= asof].sort_index().dropna(how="all")
    if sr.empty:
        return None
    last_dt = sr.index[-1]
    last_row = sr.iloc[-1]
    p25, p75 = last_row.get("sofr_p25"), last_row.get("sofr_p75")
    iqr_bp = (float(p75) - float(p25)) * 100.0 if pd.notna(p25) and pd.notna(p75) else None
    disp_s = sr["sofr_disp_bp"].dropna() if "sofr_disp_bp" in sr else pd.Series(dtype="float64")
    disp_pctile_1y = None
    disp_chg_1w_bp = None
    if not disp_s.empty and pd.notna(last_row.get("sofr_disp_bp")):
        cur_disp = float(last_row["sofr_disp_bp"])
        disp_pctile_1y = float((disp_s <= cur_disp).mean() * 100.0)
        base_disp, _ = metrics.value_on_or_before(disp_s, last_dt - pd.Timedelta(days=7))
        if pd.notna(base_disp):
            disp_chg_1w_bp = cur_disp - float(base_disp)

    # Keep full daily resolution for the recent tail and weekly samples for older history (<= max_rows).
    tail_n = min(120, max_rows)
    if len(sr) > max_rows:
        tail = sr.tail(tail_n)
        older = sr.iloc[:-tail_n].resample(metrics.WEEK_RULE).last().dropna(how="all")
        compact = pd.concat([older.tail(max(0, max_rows - len(tail))), tail])
        compact = compact[~compact.index.duplicated(keep="last")].sort_index()
    else:
        compact = sr

    from . import liquidity

    turn = liquidity.turn_tag(last_dt)
    cols = [c for c in ("sofr", "sofr_p1", "sofr_p25", "sofr_p75", "sofr_p99", "sofr_vol_b", "tgcr", "sofr_disp_bp", "sofr_tgcr_bp") if c in compact]
    latest = {c: last_row.get(c) for c in cols} | {
        "iqr_bp": iqr_bp,
        "disp_pctile_1y": disp_pctile_1y,
        "disp_chg_1w_bp": disp_chg_1w_bp,
        "is_turn": bool(turn),
        "turn_tag": turn,
    }
    return {
        "latest_date": last_dt.strftime("%Y-%m-%d"),
        "latest": latest,
        "series": {
            "dates": [d.strftime("%Y-%m-%d") for d in compact.index],
            **{c: [None if pd.isna(v) else float(v) for v in compact[c]] for c in cols},
        },
    }


def _prev_week_summary(prev_snap: dict) -> dict:
    reg = prev_snap.get("regime") or {}
    liq = prev_snap.get("liquidity") or {}
    return {
        "week": prev_snap.get("week"),
        "asof": prev_snap.get("asof"),
        "regime_score": reg.get("score"),
        "regime_max": reg.get("max"),
        "regime_label": reg.get("label"),
        "liq_score": liq.get("score"),
        "liq_label": liq.get("label"),
        "curve_regime": liq.get("curve_regime"),
    }


def _load_history_daily(
    asof: pd.Timestamp,
    cache_dir: Path,
    *,
    fetcher: Any = None,
) -> pd.DataFrame:
    """Load daily Yahoo closes for history_setups; full download once a month replaces cache, recent weeks otherwise."""
    from . import history_setups

    cache_dir.mkdir(parents=True, exist_ok=True)
    csv_path = cache_dir / "yahoo_daily.csv"
    meta_path = cache_dir / "meta.json"
    cur_month = asof.strftime("%Y-%m")
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.is_file() else {}
    except (OSError, json.JSONDecodeError):
        meta = {}
    do_full = (not csv_path.is_file()) or meta.get("last_full_month") != cur_month
    insts = [
        sources.Instrument(key=k, label=k, symbol=sym, source="yf", group="history", unit="price")
        for k, sym in history_setups.SYMBOLS.items()
    ]
    fetch_fn = fetcher or sources.fetch_yahoo
    cached: pd.DataFrame | None = None
    if not do_full:
        try:
            cached = pd.read_csv(csv_path, index_col=0, parse_dates=True)
        except (OSError, pd.errors.EmptyDataError, pd.errors.ParserError, ValueError):
            do_full = True
    start = pd.Timestamp("1985-01-01") if do_full else (asof - pd.Timedelta(days=45))
    fresh = fetch_fn(insts, start, asof)
    if do_full:
        existing: pd.DataFrame | None = None
        if csv_path.is_file():
            try:
                existing = pd.read_csv(csv_path, index_col=0, parse_dates=True).sort_index()
            except (OSError, pd.errors.EmptyDataError, pd.errors.ParserError, ValueError):
                existing = None
        prev_month = str(meta.get("last_full_month") or "")
        if fresh is not None and not fresh.empty and any(
            k in fresh.columns and fresh[k].notna().any() for k in history_setups.SYMBOLS
        ):
            fresh_sorted = fresh.sort_index()
            all_present = all(k in fresh_sorted.columns and fresh_sorted[k].notna().any() for k in history_setups.SYMBOLS)
            if existing is not None and not existing.empty:
                if all_present:
                    newer = existing.loc[existing.index > asof]
                    merged = pd.concat([fresh_sorted, newer]).sort_index() if not newer.empty else fresh_sorted
                    merged = merged[~merged.index.duplicated(keep="first")]
                else:
                    merged = fresh_sorted.combine_first(existing).sort_index()
            else:
                merged = fresh_sorted
            if all_present and cur_month >= prev_month:
                meta["last_full_month"] = cur_month
        elif existing is not None:
            # Keep existing cache intact when a monthly full fetch returns empty/outage data.
            merged = existing
        else:
            merged = pd.DataFrame()
    else:
        assert cached is not None
        merged = fresh.combine_first(cached).sort_index()
    if not merged.empty:
        # Never truncate rows newer than `asof` out of the shared cache on backfill runs.
        _write_atomic(csv_path, merged.to_csv(index_label="date"))
        _write_atomic(meta_path, json.dumps(meta, indent=1))
        return merged.loc[merged.index <= asof]
    return merged


def _fetch_history_context(
    asof: pd.Timestamp,
    cache_dir: Path,
    *,
    fred_liq: pd.DataFrame | None = None,
    warnings: list[str] | None = None,
    fetcher: Any = None,
) -> dict[str, list[dict]]:
    """Build snapshot['history'] from daily closes reduced to the last close of each week."""
    from . import history, history_setups

    daily = _load_history_daily(asof, cache_dir, fetcher=fetcher)
    weekly_series: dict[str, list[tuple[str, float]]] = {}
    if not daily.empty:
        # Reduce daily closes to the last available daily close of each week (Friday-labelled).
        weekly_df = daily.resample("W-FRI").last()
        for key in history_setups.SYMBOLS:
            if key not in weekly_df.columns:
                continue
            col = weekly_df[key].dropna()
            if not col.empty:
                weekly_series[key] = [(idx.strftime("%Y-%m-%d"), float(val)) for idx, val in col.items()]
    if isinstance(fred_liq, pd.DataFrame) and not fred_liq.empty:
        # fetch_fred_liquidity returns lowercase keys in USD millions; history_setups multiplies `rrp` by 1000.
        col_specs = (
            (("WALCL", "walcl"), "walcl", 1.0),
            (("WDTGAL", "tga"), "tga", 1.0),
            (("wdtgal",), "tga", 1.0),
            (("RRPONTSYD", "rrp"), "rrp", 1.0),
            (("wlrral",), "rrp", 1.0 / 1000.0),
        )
        liq_w = fred_liq.loc[fred_liq.index <= asof].resample("W-FRI").last()
        for src_cols, dst_key, scale in col_specs:
            if dst_key in weekly_series:
                continue
            for src_col in src_cols:
                if src_col in liq_w.columns:
                    s = liq_w[src_col].dropna()
                    if not s.empty:
                        weekly_series[dst_key] = [
                            (idx.strftime("%Y-%m-%d"), float(val) * scale) for idx, val in s.items()
                        ]
                        break
    if not weekly_series:
        return {}
    weeks, aligned = history.align(weekly_series)
    if not weeks:
        return {}
    needed = set(history_setups.SYMBOLS)
    missing = sorted(needed - set(aligned))
    if missing:
        if warnings is not None:
            warnings.append("History context skipped: missing series " + ", ".join(missing))
        return {}
    return history_setups.build(weeks, aligned)


def _fetch_week_ahead(asof: pd.Timestamp, warnings: list[str]) -> tuple[dict, list[dict]]:
    """Fetch optional week-ahead events and last week's Treasury auction results. Never fails the fetch."""
    import os
    import tomllib
    from datetime import date, timedelta

    from . import week_ahead as wa_mod

    cal_path = ROOT / "config" / "calendar.toml"
    cal_cfg = tomllib.loads(cal_path.read_text(encoding="utf-8")) if cal_path.is_file() else {}
    asof_d = asof.date()
    with requests.Session() as session, requests.Session() as fred_session:
        session.headers["User-Agent"] = "market-research/1.0"
        # Keep requests' default User-Agent for FRED (sources.py note).

        def _treasury(s: date, e: date) -> list[dict]:
            r = session.get(f"{wa_mod.TREASURY}/upcoming?format=json", timeout=20)
            r.raise_for_status()
            rows = r.json()
            out = wa_mod.treasury_upcoming(rows, s, e)
            # Also include 10Y/20Y/30Y auctions within four weeks.
            later = wa_mod.treasury_upcoming(rows, e + timedelta(days=1), s + timedelta(days=28))
            out.extend(ev for ev in later if ev.get("importance", 0) >= 3)
            return out

        def _fed(s: date, e: date) -> list[dict]:
            r = session.get(wa_mod.FED_CALENDAR, timeout=20)
            r.raise_for_status()
            return wa_mod.fed_calendar(r.content, s, e)

        def _fomc(s: date, e: date) -> list[dict]:
            r = session.get(wa_mod.FOMC_PAGE, timeout=20)
            r.raise_for_status()
            meetings = wa_mod.fomc_meetings(r.text, s.year)
            target_year = s.year
            upcoming = [m for m in meetings if date.fromisoformat(m["end"]) >= asof_d]
            if not upcoming:
                target_year = s.year + 1
                meetings = wa_mod.fomc_meetings(r.text, target_year)
                upcoming = [m for m in meetings if date.fromisoformat(m["end"]) >= asof_d]
            cfg_dates = set(cal_cfg.get(f"fomc_{target_year}") or [])
            live_dates = {m["end"] for m in meetings}
            if cfg_dates and live_dates and cfg_dates != live_dates:
                warnings.append(
                    f"FOMC calendar mismatch for {target_year}: config={sorted(cfg_dates)} vs fed={sorted(live_dates)}"
                )
            out: list[dict] = []
            if upcoming:
                nxt = upcoming[0]
                end_d = date.fromisoformat(nxt["end"])
                out.append(wa_mod.event(
                    "fomc",
                    "FOMC policy decision" + (" (SEP)" if nxt.get("projections") else ""),
                    end_d,
                    wa_mod.clock("2:00 PM"),
                    desk="rates",
                    importance=3,
                    source="Federal Reserve",
                    url=wa_mod.FOMC_PAGE,
                ))
            return out

        def _bea(s: date, e: date) -> list[dict]:
            r = session.get(wa_mod.BEA_ICS, timeout=20)
            r.raise_for_status()
            return wa_mod.bea_events(r.text, s, e)

        def _fred_dates(s: date, e: date) -> list[dict]:
            key = os.getenv("FRED_API_KEY")
            if not key:
                return []
            r = fred_session.get(
                wa_mod.FRED_DATES,
                params={
                    "api_key": key,
                    "file_type": "json",
                    "include_release_dates_with_no_data": "true",
                    "realtime_start": s.isoformat(),
                    "realtime_end": e.isoformat(),
                },
                timeout=20,
            )
            r.raise_for_status()
            return wa_mod.fred_releases(r.json(), cal_cfg.get("release", []), s, e)

        wa = wa_mod.build(asof_d, {
            "fixed": wa_mod.fixed_dates,
            "treasury": _treasury,
            "fed": _fed,
            "fomc": _fomc,
            "bea": _bea,
            "fred_dates": _fred_dates,
        })
        warnings.extend(wa.get("problems") or [])

        results: list[dict] = []
        try:
            r = session.get(f"{wa_mod.TREASURY}/auctioned?format=json&days=10", timeout=20)
            r.raise_for_status()
            results = wa_mod.treasury_results(r.json(), asof_d - timedelta(days=6), asof_d)
        except Exception as exc:  # noqa: BLE001 — optional source must never stop cmd_fetch
            warnings.append(f"Treasury auction results unavailable ({type(exc).__name__})")
        return wa, results


def cmd_fetch(asof: pd.Timestamp) -> Path:
    load_dotenv(ROOT / ".env")
    cfg = sources.load_config(UNIVERSE)
    instruments, groups = sources.load_universe(UNIVERSE)
    start = asof - pd.Timedelta(days=HISTORY_DAYS)

    print(f"Fetching {len(instruments)} instruments, {start:%Y-%m-%d} → {asof:%Y-%m-%d} …")
    yf_df = sources.fetch_yahoo(instruments, start, asof)
    fred_df = sources.fetch_fred(instruments, start)
    topup_problems: list[str] = []
    fred_df, patched = sources.treasury_topup(fred_df, instruments, asof, topup_problems)
    daily = yf_df.join(fred_df, how="outer").sort_index()

    snapshot, weekly = metrics.build_snapshot(daily, instruments, groups, asof, patched, cfg)
    extra, warnings = {}, list(topup_problems)
    by_key = {r["key"]: r for r in snapshot["instruments"]}
    units = {r["key"]: r["unit"] for r in snapshot["instruments"]}

    # Each add-on source is optional: a failure becomes a warning, never a crash.
    try:
        macro_df = sources.fetch_fred_macro(cfg.get("macro", []), asof - pd.DateOffset(years=4), warnings)
        extra["macro"] = analytics.macro_pulse(macro_df, cfg.get("macro", []), asof)
    except (requests.RequestException, RuntimeError, ValueError, KeyError, OSError) as exc:
        warnings.append(f"Macro pulse unavailable: {exc}")
    try:
        fut = sources.fetch_fed_futures(asof, cfg.get("fed_path", {}).get("months_ahead", 9))
        effr = by_key.get("effr", {}).get("last")
        extra["fed_path"] = analytics.fed_path(fut, effr if effr is not None else float("nan"), asof)
    except (requests.RequestException, RuntimeError, ValueError, KeyError, OSError) as exc:
        warnings.append(f"Fed path unavailable: {exc}")
    try:
        cot = sources.fetch_cot(cfg.get("cot", []), asof - pd.DateOffset(years=3, weeks=2), warnings)
        extra["positioning"] = analytics.positioning(cot, cfg.get("cot", []), asof, daily=daily[daily.index <= asof])
    except (requests.RequestException, RuntimeError, ValueError, KeyError, OSError) as exc:
        warnings.append(f"Positioning (CFTC) unavailable: {exc}")

    # NY Fed SOFR percentiles/volume & TGCR bilateral spread (free, unauthenticated)
    try:
        sofr_df = sources.fetch_nyfed_sofr_rates(asof - pd.DateOffset(years=1), asof, problems=warnings)
        sofr_summary = _summarize_sofr_rates(sofr_df, asof)
        if sofr_summary is not None:
            extra["sofr_rates"] = sofr_summary
    except (requests.RequestException, RuntimeError, ValueError, KeyError, OSError) as exc:
        warnings.append(f"NY Fed SOFR dispersion unavailable: {exc}")

    # Liquidity plumbing (FRED + NY Fed Markets API, with RPONTTLD fallback)
    try:
        from datetime import datetime
        from zoneinfo import ZoneInfo

        from . import liquidity

        liq_start = asof - pd.DateOffset(years=4)
        existing_sofr = fred_df["sofr"] if "sofr" in fred_df else None
        fred_liq = sources.fetch_fred_liquidity(liq_start, asof, warnings, existing_sofr=existing_sofr)
        srf_df = None
        srf_source = "unavailable"
        try:
            srf_df = sources.fetch_nyfed_srf(asof - pd.DateOffset(years=2), asof)
            srf_source = "nyfed"
            ny_now = datetime.now(ZoneInfo("America/New_York"))
            if asof.date() == ny_now.date() and ny_now.hour < 14:
                warnings.append("Afternoon SRF operation typically posts after 13:45 ET; today's SRF print may be incomplete.")
        except (requests.RequestException, RuntimeError, ValueError, KeyError, OSError) as exc:
            warnings.append(f"NY Fed SRF API unavailable ({exc}); trying FRED RPONTTLD fallback.")
            try:
                srf_df = sources.fetch_rponttld_fallback(asof - pd.DateOffset(years=2), asof)
                srf_source = "rponttld"
            except (requests.RequestException, RuntimeError, ValueError, KeyError, OSError) as fb_exc:
                warnings.append(f"FRED RPONTTLD fallback unavailable: {fb_exc}")
        extra["liquidity"] = liquidity.build_liquidity(fred_liq, srf_df, daily, asof, srf_source=srf_source)
    except (requests.RequestException, RuntimeError, ValueError, KeyError, OSError) as exc:
        warnings.append(f"Liquidity & funding unavailable: {exc}")

    # Pre-2022 Gold Macro Benchmark (cached 2010+ slices under .cache/liquidity/)
    try:
        from . import liquidity

        recent_r10 = fred_df["real10"] if "real10" in fred_df else None
        hist = sources.fetch_gold_macro_history(asof, ROOT / ".cache" / "liquidity", recent_real10=recent_r10, problems=warnings)
        usdinr_s = daily["usdinr"] if "usdinr" in daily else None
        gfv = liquidity.build_gold_benchmark(hist["gold"], hist["dxy"], hist["real10"], hist["cpi"], asof, usdinr_daily=usdinr_s)
        if gfv is not None:
            extra["gold_fv"] = gfv
    except (requests.RequestException, RuntimeError, ValueError, KeyError, OSError) as exc:
        warnings.append(f"Gold macro benchmark unavailable: {exc}")

    # Week-ahead calendar and recent Treasury auction results (optional, free sources; no Fiscal Data).
    try:
        wa_data, auction_res = _fetch_week_ahead(asof, warnings)
        extra["week_ahead"] = wa_data
        if auction_res:
            extra["auction_results"] = auction_res
    except (requests.RequestException, RuntimeError, ValueError, KeyError, OSError) as exc:
        warnings.append(f"Week-ahead calendar unavailable: {type(exc).__name__}")

    # Historical context engine (optional, daily Yahoo closes cached under .cache/history/; no ICE spreads).
    try:
        hist_data = _fetch_history_context(asof, ROOT / ".cache" / "history", fred_liq=locals().get("fred_liq"), warnings=warnings)
        if hist_data:
            extra["history"] = hist_data
    except Exception as exc:  # noqa: BLE001 — optional context must never stop cmd_fetch
        warnings.append(f"History context unavailable: {type(exc).__name__}")

    prev_snap = read_json(prev_week_dir(asof) / "snapshot.json")
    if isinstance(prev_snap, dict):
        extra["prev_week"] = _prev_week_summary(prev_snap)

    prev = read_json(prev_week_dir(asof) / "watch.json", {}) or {}
    daily_d = metrics.add_derived(daily[daily.index <= asof])
    extra["watch_scorecard"] = {
        "week": prev.get("week", prev_week_dir(asof).name),
        "items": analytics.evaluate_watch(prev.get("items", []), daily_d, units,
                                          asof - pd.Timedelta(days=7), asof),
    }
    snapshot = snapshot | metrics.to_jsonable(extra)
    if hasattr(analytics, "contradictions"):
        snapshot["contradictions"] = metrics.to_jsonable(analytics.contradictions(snapshot))
    if hasattr(analytics, "wow_ledger"):
        snapshot["wow_ledger"] = metrics.to_jsonable(
            analytics.wow_ledger(snapshot, prev_snap if isinstance(prev_snap, dict) else None)
        )
    snapshot["warnings"] += warnings

    out = week_dir(asof)
    verify.save_baseline("weekly", out.name, ROOT)
    out.mkdir(parents=True, exist_ok=True)
    _write_atomic(out / "weekly_closes.csv", weekly.round(4).to_csv(index_label="week_ending"))
    _write_atomic(out / "snapshot.json", json.dumps(snapshot, indent=1))

    print(f"Wrote {out.relative_to(ROOT)}/snapshot.json and weekly_closes.csv")
    if patched:
        print("Treasury.gov top-up (FRED lagging): " + ", ".join(f"{k} {v[-1]}" for k, v in patched.items()))
    for w in snapshot["warnings"]:
        print(f"WARNING: {w}")
    if snapshot["notable"]:
        print("Notable moves (|z|≥2): " + ", ".join(snapshot["notable"]))
    return out


def cmd_render(asof: pd.Timestamp) -> None:
    out = week_dir(asof)
    if not (out / "snapshot.json").exists():
        raise SystemExit(f"No snapshot for {out.name}; run `mr fetch` first.")
    if not (out / "narrative.md").exists():
        print(f"Note: {out.name}/narrative.md not found — rendering numbers only.")
    for path in render.render_week(out, TEMPLATES, PLAYBOOK):
        print(f"Wrote {path.relative_to(ROOT)}")
    for path in render.render_index(REPORTS, TEMPLATES):
        print(f"Wrote {path.relative_to(ROOT)}")


def cmd_facts(asof: pd.Timestamp) -> None:
    from .facts import facts_text
    snap = read_json(week_dir(asof) / "snapshot.json")
    if snap is None:
        raise SystemExit(f"No snapshot for {week_dir(asof).name}; run `mr fetch` first.")
    print(facts_text(snap))


def cmd_lookup(asof: pd.Timestamp, refs: list[str]) -> int:
    """Print compact values for specific dot/index paths in snapshot.json."""
    from .video.script_check import _lookup_ref
    snap = read_json(week_dir(asof) / "snapshot.json")
    if snap is None:
        raise SystemExit(f"No snapshot for {week_dir(asof).name}; run `mr fetch` first.")
    if not refs:
        print("usage: mr lookup <ref1> [ref2 ...] [--asof YYYY-MM-DD]")
        return 1
    out: dict[str, Any] = {}
    for ref in refs[:40]:
        val = _lookup_ref(snap, ref)
        if isinstance(val, list) and len(val) > 10:
            out[ref] = {"len": len(val), "first": val[:3], "last": val[-5:]}
        elif isinstance(val, dict) and len(val) > 20:
            out[ref] = {"keys": sorted(val.keys())}
        else:
            out[ref] = val
    print(json.dumps(out, indent=1))
    return 0


def cmd_check(asof: pd.Timestamp) -> int:
    from .check import check_week
    errors, warnings = check_week(week_dir(asof))
    for w in warnings:
        print(f"WARN  {w}")
    for e in errors:
        print(f"ERROR {e}")
    print(f"{week_dir(asof).name}: {len(errors)} error(s), {len(warnings)} warning(s)")
    return 1 if errors else 0


def cmd_prompt(kind: str, value: str | None) -> int:
    """Print the exact prompt the refresh job would give the agent, placeholders filled (for interactive runs)."""
    from . import jobs
    if kind == "pulse":
        from . import pulse
        a = pd.Timestamp(value).normalize() if value else pulse.pulse_asof()
        snap = read_json(pulse.pulse_dir(a) / "snapshot.json")
        if snap is None:
            raise SystemExit(f"No pulse snapshot for {a:%Y-%m-%d}; run `uv run mr pulse-fetch` first.")
        print(jobs.build_pulse_prompt(snap))
        return 0
    asof = parse_asof(value)
    week, a = metrics.iso_week_label(asof), asof.strftime("%Y-%m-%d")
    if kind == "weekly":
        prev = metrics.iso_week_label(asof - pd.Timedelta(days=7))
        print(jobs.build_prompt(week, a, prev, (REPORTS / prev / "narrative.md").exists()))
    elif kind == "editor":
        print(jobs.EDITOR_PROMPT.read_text().replace("{WEEK}", week).replace("{ASOF}", a))
    else:
        raise SystemExit("usage: mr prompt weekly|editor|pulse [--asof YYYY-MM-DD]")
    return 0


def cmd_verify(value: str | None, mode: str | None = None) -> int:
    """Interactive runs have no job lock: list any change outside the story outputs."""
    d = pd.Timestamp(value).normalize() if value else None
    if mode is None:
        mode = "pulse" if (d is not None and d.weekday() <= 3) else "weekly"
    if mode == "pulse":
        from . import pulse
        target = d or pulse.pulse_asof()
        return verify.report(None, target.strftime("%Y-%m-%d"), root=ROOT, mode="pulse")
    return verify.report(metrics.iso_week_label(parse_asof(value)), None, root=ROOT, mode="weekly")


def cmd_pulse(sub: str, value: str | None) -> int:
    """Mid-week pulse (reports/pulse/<date>/): separate from the weekly story and its archive."""
    from . import pulse
    asof = pd.Timestamp(value).normalize() if value else pulse.pulse_asof()
    pdir = pulse.pulse_dir(asof)
    if sub == "fetch":
        pulse.fetch(asof)
        return 0
    if not (pdir / "snapshot.json").exists():
        raise SystemExit(f"No pulse snapshot for {asof:%Y-%m-%d}; run `mr pulse-fetch --asof {asof:%Y-%m-%d}` first.")
    if sub == "facts":
        snap = read_json(pdir / "snapshot.json")
        if not isinstance(snap, dict):
            raise SystemExit(f"Invalid pulse snapshot for {asof:%Y-%m-%d}; run `mr pulse-fetch --asof {asof:%Y-%m-%d}` again.")
        print(pulse.facts_text(snap))
        return 0
    if sub == "check":
        errors, warnings = pulse.check(pdir)
        for w in warnings:
            print(f"WARN  {w}")
        for e in errors:
            print(f"ERROR {e}")
        print(f"pulse {pdir.name}: {len(errors)} error(s), {len(warnings)} warning(s)")
        return 1 if errors else 0
    print(f"Wrote {pulse.render(pdir, TEMPLATES).relative_to(ROOT)}")
    return 0


GROUNDING_HOST = "vertexaisearch.cloud.google.com"
AGENT_BLOCKED_COMMANDS = frozenset(jobs_mod.BLOCKED_MR_SUBCOMMANDS)


def _make_spend_pool(cfg: Any, week: str) -> Any:
    """Create a VertexClientPool wired to `config/autopilot.toml` spend alert levels."""
    from . import autopilot_runner
    from .video import gcp

    acfg = autopilot_runner.load_config()
    levels = [float(x) for x in (acfg["video"].get("alert_at_sgd") or [])]
    is_shadow = acfg["autopilot"]["mode"] != "live"

    def _on_alert(key: str, msg: str) -> None:
        try:
            autopilot_runner._send_alert(
                key,
                f"Voice spend alert ({week})",
                msg,
                job_dir=jobs_mod.JOBS,
                shadow=is_shadow,
            )
        except Exception as exc:  # noqa: BLE001 — alerts must never interrupt synthesis
            print(f"WARN  spend alert failed ({type(exc).__name__}): {msg}")

    return gcp.VertexClientPool(
        cfg,
        alert_levels={"SGD": levels} if levels else {},
        on_alert=_on_alert,
    )


def _has_control_chars(text: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in text)


def cmd_resolve(urls: list[str]) -> None:
    """Resolve Google grounding-redirect links (from agents' web search) to publisher URLs.
    Deliberately limited to that one redirect host: it only reads the redirect's Location header."""
    import requests
    for u in urls[:60]:
        if _has_control_chars(u):
            print(f"{u!r} -> SKIPPED (control characters not allowed)")
            continue
        p = urlparse(u)
        norm_path = posixpath.normpath(p.path) if p.path else ""
        if (p.scheme != "https" or p.netloc != GROUNDING_HOST
                or p.username is not None or p.password is not None or p.port is not None
                or ".." in p.path.split("/") or not norm_path.startswith("/grounding-api-redirect/")):
            print(f"{u} -> SKIPPED (only {GROUNDING_HOST}/grounding-api-redirect/ links are resolved)")
            continue
        resp = None
        try:
            from . import links
            resp = requests.get(u, allow_redirects=False, timeout=15, stream=True)
            loc = resp.headers.get("Location")
            if loc and resp.status_code in (301, 302, 303, 307, 308) and links.public_url(loc):
                print(f"{u} -> {loc}")
            else:
                print(f"{u} -> UNRESOLVED")
        except requests.RequestException as exc:
            print(f"{u} -> UNRESOLVED ({type(exc).__name__})")
        finally:
            close = getattr(resp, "close", None)
            if callable(close):
                close()


def _probe_media_duration_s(path: Path) -> float:
    out = subprocess.run(
        [
            "ffprobe", "-v", "error",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    return float(out)


def _check_render_assets(
    script: dict,
    video_root: Path,
    only_act: str | None,
    *,
    is_desk: bool = False,
    storyboard: dict | None = None,
) -> list[str]:
    missing: list[str] = []
    veo_dir = video_root / "public" / "veo"
    backdrops_dir = video_root / "public" / "backdrops"
    if not is_desk and not (backdrops_dir / "backdrop_rates_macro.jpg").exists():
        missing.append("video/public/backdrops/backdrop_rates_macro.jpg")
    for act in script.get("acts", []):
        if only_act is not None and str(act.get("act")) != only_act:
            continue
        act_theme = act.get("veo_theme")
        for beat in act.get("beats", []):
            theme = beat.get("veo_theme") or (act_theme if beat.get("layout") == "D" else None)
            if theme and not (veo_dir / f"{theme}.mp4").exists():
                rel = f"video/public/veo/{theme}.mp4"
                if rel not in missing:
                    missing.append(rel)
    if isinstance(storyboard, dict):
        for scene in storyboard.get("scenes") or []:
            if not isinstance(scene, dict):
                continue
            s_props = scene.get("props") if isinstance(scene.get("props"), dict) else {}
            theme = scene.get("veo_theme") or s_props.get("veo_theme")
            if isinstance(theme, str) and theme.strip() and not (veo_dir / f"{theme.strip()}.mp4").exists():
                rel = f"video/public/veo/{theme.strip()}.mp4"
                if rel not in missing:
                    missing.append(rel)
    return missing


def _resolve_desk_slug(raw_desk: str | None, desk_ids: tuple[str, ...]) -> str | None:
    if raw_desk is None:
        return None
    slug = str(raw_desk).strip()
    if not re.fullmatch(r"[a-z0-9-]+", slug) or slug not in desk_ids:
        raise SystemExit(f"Invalid --desk value {raw_desk!r}; expected one of {', '.join(desk_ids)}.")
    return slug


def _desk_video_paths(wd: Path, video_root: Path, desk: str | None) -> dict[str, Path]:
    if desk is None:
        return {
            "vdir": wd / "video",
            "staged_bundle": video_root / "public" / "episode" / "episode_bundle.json",
            "out_dir": video_root / "out",
            "props_path": video_root / "out" / "props.json",
        }
    return {
        "desk_json": wd / "desks" / f"{desk}.json",
        "vdir": wd / "video" / "desks" / desk,
        "staged_bundle": video_root / "public" / "episode" / desk / "episode_bundle.json",
        "out_dir": video_root / "out" / "desks" / desk,
        "props_path": video_root / "out" / "desks" / desk / "props.json",
    }


def _display_path(path: Path) -> Path:
    try:
        return path.relative_to(ROOT)
    except ValueError:
        return path


def _audio_stamp(
    manifest_path: Path,
    manifest: dict[str, object],
    vdir: Path,
    ep_cfg: object,
    *,
    script: dict[str, object],
    ambient_bed: object,
    sfx_style: str,
    use_whisper: bool,
) -> str:
    """Hash every input that affects Whisper alignment or `mix.wav` so `--reuse-audio` fails closed."""
    h = hashlib.sha256()
    h.update(manifest_path.read_bytes() if manifest_path.is_file() else b"<missing-manifest>")
    h.update(b"\0")
    lines_dir = vdir / "lines"
    turns_meta = []
    for row in manifest.get("turns") or []:  # type: ignore[union-attr]
        if not isinstance(row, dict):
            continue
        wav_name = str(row.get("wav") or "")
        wp = lines_dir / wav_name if wav_name else None
        if wp is not None and wp.is_file():
            st = wp.stat()
            turns_meta.append([wav_name, st.st_size, st.st_mtime_ns])
        else:
            turns_meta.append([wav_name, None, None])
    script_turns = [
        [
            t.get("turn_id"),
            t.get("speaker"),
            t.get("display_text"),
            t.get("spoken_text"),
            b.get("pause_after_ms"),
        ]
        for act in (script.get("acts") or [])  # type: ignore[union-attr]
        if isinstance(act, dict)
        for b in (act.get("beats") or [])
        if isinstance(b, dict)
        for t in (b.get("turns") or [])
        if isinstance(t, dict)
    ]
    payload = {
        "turns": turns_meta,
        "script": script_turns,
        "cfg": {
            "sample_rate": getattr(ep_cfg, "sample_rate", None),
            "fps": getattr(ep_cfg, "fps", None),
            "pause_same_speaker_ms": getattr(ep_cfg, "pause_same_speaker_ms", None),
            "pause_turn_handoff_ms": getattr(ep_cfg, "pause_turn_handoff_ms", None),
            "pause_act_break_ms": getattr(ep_cfg, "pause_act_break_ms", None),
            "end_slate_hold_ms": getattr(ep_cfg, "end_slate_hold_ms", None),
        },
        "ambient_bed": str(ambient_bed) if isinstance(ambient_bed, Path) else ambient_bed,
        "sfx_style": sfx_style,
        "use_whisper": use_whisper,
    }
    h.update(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8"))
    return h.hexdigest()


def cmd_video(sub: str, asof: pd.Timestamp, *, args: argparse.Namespace | None = None) -> int:
    from dataclasses import replace

    from .video import assets as vassets, bundle as vbundle, config as vcfg, script_check

    wd = week_dir(asof)
    cfg = vcfg.load_video_config()
    video_root = ROOT / "video"
    desk = _resolve_desk_slug(getattr(args, "desk", None) if args is not None else None, vcfg.DESK_IDS)
    is_desk = desk is not None
    paths = _desk_video_paths(wd, video_root, desk)
    vdir = paths["vdir"]
    tag = f"{wd.name}/{desk}" if desk else wd.name

    if sub == "prompt":
        prompt_path = ROOT / "prompts" / ("desk_narrative.md" if is_desk else "video_script.md")
        print(f"=== Video script prompt ({tag}, asof {asof:%Y-%m-%d}) ===")
        print(prompt_path.read_text(encoding="utf-8"))
        return 0
    if sub == "context":
        from .video import context_pack

        if not is_desk or desk is None:
            print("ERROR --desk <slug> is required for `mr video-context`.")
            return 1
        out_path = context_pack.write_context_pack(wd, desk)
        print(f"Wrote {_display_path(out_path)} ({out_path.stat().st_size:,} bytes)")
        return 0
    if sub == "check":
        script_path = paths["desk_json"] if is_desk else (vdir / "video_script.json")
        snap_path = wd / "snapshot.json"
        if not script_path.exists():
            print(f"ERROR Missing {_display_path(script_path)}")
            return 1
        errors, warnings = script_check.check_script_file(
            script_path,
            snap_path,
            cfg.episode,
            mode="desk" if is_desk else "weekly",
            desk_cfg=cfg.desk_episode if is_desk else None,
        )
        for w in warnings:
            print(f"WARN  {w}")
        for e in errors:
            print(f"ERROR {e}")
        print(f"video {tag}: {len(errors)} error(s), {len(warnings)} warning(s)")
        return 1 if errors else 0
    if sub == "bundle":
        prev_wd = week_dir(asof - pd.Timedelta(days=7))
        out_path = vdir / "episode_bundle.json"
        veo_dir = video_root / "public" / "veo"
        backdrops_dir = video_root / "public" / "backdrops"
        veo_durs = vassets.probe_veo_durations_frames(veo_dir, fps=cfg.episode.fps)
        if is_desk:
            assert desk is not None
            desk_json_path = paths["desk_json"]
            if not desk_json_path.exists():
                print(f"ERROR Missing {_display_path(desk_json_path)}")
                return 1
            desk_json = json.loads(desk_json_path.read_text(encoding="utf-8"))
            sb_path = vdir / "storyboard.json"
            sb_data = json.loads(sb_path.read_text(encoding="utf-8")) if sb_path.exists() else None
            data = vbundle.build_desk_bundle(
                wd,
                desk,
                desk_json=desk_json,
                prev_week_dir=prev_wd if prev_wd.exists() else None,
                cfg=cfg.episode,
                desk_cfg=cfg.desk_episode,
                veo_durations_frames=veo_durs,
                available_veo=sorted(veo_durs.keys()),
                backdrops=sorted(p.name for p in backdrops_dir.glob("*.jpg")) if backdrops_dir.exists() else [],
                storyboard=sb_data,
            )
        else:
            print("ERROR --desk <slug> is required for `mr video-bundle` (legacy weekly Episode retired).")
            return 1
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
        print(f"Wrote {_display_path(out_path)} ({out_path.stat().st_size:,} bytes, schema v{data['schema_version']})")
        return 0
    if sub == "assets":
        from .video import gcp

        raw_themes = getattr(args, "themes", None) if args is not None else None
        if raw_themes:
            themes = tuple(t.strip() for item in raw_themes for t in str(item).split(",") if t.strip())
        elif is_desk:
            desk_json_path = paths["desk_json"]
            found: list[str] = []
            if desk_json_path.exists():
                dj = json.loads(desk_json_path.read_text(encoding="utf-8"))
                for beat in ((dj.get("video") or {}).get("beats") or []):
                    th = beat.get("veo_theme") if isinstance(beat, dict) else None
                    if isinstance(th, str) and th.strip() and th.strip() not in found:
                        found.append(th.strip())
            themes = tuple(found) if found else ("atrium_dawn",)
        else:
            themes = ("opening_horizon",)
        for theme in themes:
            if theme not in vassets.VEO_PROMPTS:
                print(f"ERROR Unknown Veo theme {theme!r}; expected one of {sorted(vassets.VEO_PROMPTS)}")
                return 1
        req_model = getattr(args, "model", None) if args is not None else None
        req_dur = getattr(args, "duration", None) if args is not None else None
        req_res = (getattr(args, "resolution", None) if args is not None else None) or "720p"
        use_model = req_model or (cfg.desk_episode.veo_model if is_desk else cfg.models.veo)
        pool = _make_spend_pool(cfg, wd.name)
        pub_veo = video_root / "public" / "veo"
        for theme in themes:
            p = vassets.ensure_veo_clip(
                theme,
                pool,
                cfg,
                model=use_model,
                duration_seconds=req_dur,
                resolution=req_res,
                public_veo_dir=pub_veo,
                week=wd.name,
            )
            print(f"Veo clip ready: {p} ({use_model}, {req_res})")
        return 0
    if sub == "build":
        from .video import align as valign, audio_mix, tts as vtts

        skip_tts = bool(getattr(args, "skip_tts", False)) if args is not None else False
        reuse_audio = bool(getattr(args, "reuse_audio", False)) if args is not None else False
        audio_only = bool(getattr(args, "audio_only", False)) if args is not None else False
        skip_render = bool(getattr(args, "skip_render", False)) if args is not None else False
        no_whisper = bool(getattr(args, "no_whisper", False)) if args is not None else False
        raw_act = getattr(args, "act", None) if args is not None else None
        only_act = str(raw_act).strip() if raw_act is not None else None

        snap_path = wd / "snapshot.json"
        storyboard: dict[str, object] | None = None
        if is_desk:
            assert desk is not None
            desk_json_path = paths["desk_json"]
            if not desk_json_path.exists():
                print(f"ERROR Missing {_display_path(desk_json_path)}")
                return 1
            errors, warnings = script_check.check_script_file(
                desk_json_path, snap_path, cfg.episode, mode="desk", desk_cfg=cfg.desk_episode
            )
            for w in warnings:
                print(f"WARN  {w}")
            if errors:
                for e in errors:
                    print(f"ERROR {e}")
                return 1
            desk_json = json.loads(desk_json_path.read_text(encoding="utf-8"))
            snap = json.loads(snap_path.read_text(encoding="utf-8"))
            script = script_check.compile_desk_script(
                desk_json, snapshot=snap, episode_cfg=cfg.episode, desk_cfg=cfg.desk_episode
            )
            vdir.mkdir(parents=True, exist_ok=True)
            (vdir / "video_script.json").write_text(json.dumps(script, indent=2), encoding="utf-8")
            ep_cfg = replace(
                cfg.episode,
                end_slate_hold_ms=cfg.desk_episode.end_slate_hold_ms,
                pause_same_speaker_ms=cfg.desk_episode.pause_same_speaker_ms,
                pause_turn_handoff_ms=cfg.desk_episode.pause_turn_handoff_ms,
            )
            max_tts_calls: int | None = None
            bed_opt: bool | None = cfg.desk_episode.ambient_bed
            sfx_style = cfg.desk_episode.sfx_style
            sb_path = vdir / "storyboard.json"
            if sb_path.exists():
                from .video import storyboard_check

                sb_errs, sb_warns = storyboard_check.check_storyboard_file(
                    sb_path, desk_json_path=desk_json_path, snapshot_path=snap_path
                )
                for w in sb_warns:
                    print(f"WARN  storyboard: {w}")
                if sb_errs:
                    for e in sb_errs:
                        print(f"ERROR storyboard: {e}")
                    return 1
                storyboard = json.loads(sb_path.read_text(encoding="utf-8"))
                composition = "DeskStoryboard"
            else:
                print(
                    f"ERROR Missing {_display_path(sb_path)} — legacy DeskEssay composition has been retired; "
                    "DeskStoryboard requires storyboard.json."
                )
                return 1
        else:
            print(
                "ERROR Legacy weekly Episode composition has been retired; "
                "pass --desk <slug> with storyboard.json for DeskStoryboard."
            )
            return 1

        if only_act is not None:
            if not re.fullmatch(r"[A-Za-z0-9_-]+", only_act):
                print(f"ERROR Invalid --act value: {only_act!r}")
                return 1
            valid_acts = {str(a.get("act")) for a in script.get("acts", [])}
            if only_act not in valid_acts:
                print(f"ERROR Act {only_act!r} not found in script acts {sorted(valid_acts)}")
                return 1

        manifest_path = vdir / "tts_manifest.json"
        if skip_tts:
            if not manifest_path.exists():
                print(f"ERROR --skip-tts specified but missing {_display_path(manifest_path)}")
                return 1
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                print(f"ERROR Failed to read {_display_path(manifest_path)}: {exc}")
                return 1
            print(f"Reusing TTS manifest: {_display_path(manifest_path)}")
        else:
            from .video import gcp
            pool = _make_spend_pool(cfg, wd.name) if gcp else None
            manifest = vtts.synthesize_script_turns(
                script,
                cfg,
                vdir,
                pool=pool,
                max_calls=max_tts_calls,
                desk_cfg=cfg.desk_episode if is_desk else None,
            )
            print(f"TTS done: {manifest['cache_hits']} cached, {manifest['cache_misses']} synthesized")

        stamp_path = vdir / "audio_stamp.json"
        audio_stamp = _audio_stamp(
            manifest_path, manifest, vdir, ep_cfg,
            script=script, ambient_bed=bed_opt, sfx_style=sfx_style, use_whisper=not no_whisper,
        )
        reused_audio = False
        if skip_tts and reuse_audio and stamp_path.is_file():
            try:
                saved_stamp = json.loads(stamp_path.read_text(encoding="utf-8")).get("stamp")
            except (OSError, json.JSONDecodeError):
                saved_stamp = None
            if (
                saved_stamp == audio_stamp
                and (vdir / "timeline.json").is_file()
                and (vdir / "words.json").is_file()
                and (vdir / "mix.wav").is_file()
            ):
                timeline = json.loads((vdir / "timeline.json").read_text(encoding="utf-8"))
                words = json.loads((vdir / "words.json").read_text(encoding="utf-8"))
                reused_audio = True
                print(f"Reusing aligned audio and mix (unchanged stamp): {_display_path(vdir / 'mix.wav')}")

        if not reused_audio:
            timeline = valign.align_manifest(manifest, vdir, ep_cfg, use_whisper=not no_whisper)
            words = json.loads((vdir / "words.json").read_text(encoding="utf-8"))
        prev_wd = week_dir(asof - pd.Timedelta(days=7))
        backdrops_dir = video_root / "public" / "backdrops"
        veo_dir = video_root / "public" / "veo"
        backdrops = sorted(p.name for p in backdrops_dir.glob("*.jpg")) if backdrops_dir.exists() else []
        veo_durs = vassets.probe_veo_durations_frames(veo_dir, fps=ep_cfg.fps)
        available_veo = sorted(veo_durs.keys())

        if is_desk:
            assert desk is not None and desk_json is not None
            bundle_data = vbundle.build_desk_bundle(
                wd,
                desk,
                desk_json=desk_json,
                prev_week_dir=prev_wd if prev_wd.exists() else None,
                script=script,
                words=words,
                cfg=ep_cfg,
                desk_cfg=cfg.desk_episode,
                veo_durations_frames=veo_durs,
                available_veo=available_veo,
                backdrops=backdrops,
                storyboard=storyboard,
            )
        else:
            bundle_data = vbundle.build_episode_bundle(
                wd,
                prev_week_dir=prev_wd if prev_wd.exists() else None,
                script=script,
                words=words,
                cfg=ep_cfg,
                veo_durations_frames=veo_durs,
            )
        bundle_path = vdir / "episode_bundle.json"
        bundle_path.parent.mkdir(parents=True, exist_ok=True)
        bundle_path.write_text(json.dumps(bundle_data, separators=(",", ":")), encoding="utf-8")

        if reused_audio:
            mix_wav = vdir / "mix.wav"
        else:
            mix_wav = audio_mix.build_final_mix(
                timeline,
                vdir,
                ambient_bed=bed_opt,
                sfx_style=sfx_style,
            )
            stamp_path.write_text(json.dumps({"stamp": audio_stamp}, indent=2) + "\n", encoding="utf-8")
        total_frames = int(timeline["duration_in_frames"])
        print(f"Audio mix ready: {_display_path(mix_wav)} ({total_frames} frames @ {ep_cfg.fps} fps)")

        staged_bundle = paths["staged_bundle"]
        staged_bundle.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(bundle_path, staged_bundle)

        props_path = paths["props_path"]
        props_path.parent.mkdir(parents=True, exist_ok=True)
        props: dict[str, object] = {
            "bundle": bundle_data,
            "totalFrames": total_frames,
            "backdrops": backdrops,
            "availableVeo": available_veo,
            "veo_durations_frames": veo_durs,
        }
        if only_act is not None:
            props["onlyAct"] = only_act
        if storyboard is not None:
            props["storyboard"] = storyboard
        props_path.write_text(json.dumps(props, separators=(",", ":")), encoding="utf-8")
        print(f"Staged {_display_path(staged_bundle)} and {_display_path(props_path)}")

        if audio_only:
            return 0

        raw_rel_prefix = f"out/desks/{desk}" if desk else "out"
        props_rel = f"{raw_rel_prefix}/props.json"
        raw_rel = f"{raw_rel_prefix}/preview_act{only_act}.mp4" if only_act is not None else f"{raw_rel_prefix}/raw_video.mp4"
        raw_mp4 = video_root / raw_rel
        if not skip_render:
            missing_assets = _check_render_assets(
                script, video_root, only_act, is_desk=is_desk, storyboard=storyboard
            )
            if missing_assets:
                for asset in missing_assets:
                    print(f"ERROR Missing required render asset: {asset}")
                return 1
            render_cmd = [
                "npx", "remotion", "render", "src/index.ts", composition, raw_rel,
                f"--props={props_rel}",
                "--muted",
                "--codec=h264",
                "--crf=19",
                "--pixel-format=yuv420p",
                "--color-space=bt709",
                "--concurrency=2",
            ]
            try:
                subprocess.run(render_cmd, cwd=video_root, check=True)
            except (OSError, subprocess.CalledProcessError) as exc:
                print(f"ERROR Remotion render failed: {exc}")
                return 1
            print(f"Rendered muted video: {_display_path(raw_mp4)}")

        if only_act is not None:
            print(f"Act {only_act} preview ready (skipping full-episode audio mux): {_display_path(raw_mp4)}")
            return 0

        if not raw_mp4.exists():
            print(f"ERROR Missing raw video for mux: {_display_path(raw_mp4)}")
            return 1

        try:
            v_dur = _probe_media_duration_s(raw_mp4)
            a_dur = _probe_media_duration_s(mix_wav)
        except (OSError, subprocess.CalledProcessError, ValueError) as exc:
            print(f"ERROR ffprobe duration check failed: {exc}")
            return 1

        if not (math.isfinite(v_dur) and math.isfinite(a_dur) and abs(v_dur - a_dur) < 0.05):
            print(
                f"ERROR Duration mismatch: video={v_dur:.4f}s vs audio={a_dur:.4f}s "
                f"(diff={abs(v_dur - a_dur):.4f}s >= 0.05s)"
            )
            return 1

        final_mp4 = vdir / "final.mp4"
        tmp_mp4 = vdir / ".final.tmp.mp4"
        mux_cmd = [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(raw_mp4),
            "-i", str(mix_wav),
            "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "copy",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
            "-movflags", "+faststart",
            "-f", "mp4",
            str(tmp_mp4),
        ]
        try:
            subprocess.run(mux_cmd, check=True)
            tmp_mp4.replace(final_mp4)
        except (OSError, subprocess.CalledProcessError) as exc:
            print(f"ERROR ffmpeg mux failed: {exc}")
            return 1
        finally:
            tmp_mp4.unlink(missing_ok=True)
        print(f"Final video ready: {_display_path(final_mp4)} (video={v_dur:.3f}s, audio={a_dur:.3f}s)")
        return 0
    if sub == "thumbnail":
        from . import autopilot_runner
        if not is_desk or desk is None:
            print("ERROR --desk <slug> is required for `mr video-thumbnail`.")
            return 1
        acfg = autopilot_runner.load_config()
        plate = autopilot_runner._plate_for_desk(acfg, desk)
        clip = video_root / "public" / "veo" / f"{plate}.mp4"
        if not clip.is_file():
            print(f"ERROR Opening clip missing: {_display_path(clip)}")
            return 1
        vdir.mkdir(parents=True, exist_ok=True)
        frame_jpg = vdir / ".thumb_frame.jpg"
        subprocess.run(
            ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-ss", "1", "-i", str(clip), "-frames:v", "1", str(frame_jpg)],
            check=True,
        )
        desk_json = read_json(paths["desk_json"], {}) or {}
        sb = read_json(vdir / "storyboard.json", {}) or {}
        thumb_spec = ((desk_json.get("video") or {}).get("thumbnail_spec") or {}) if isinstance(desk_json, dict) else {}
        hook_words = str(thumb_spec.get("hook_words") or "")
        if not hook_words and isinstance(sb, dict):
            h_scene = next((sc for sc in (sb.get("scenes") or []) if isinstance(sc, dict) and sc.get("archetype") == "hook_title"), None)
            if h_scene:
                hook_words = " ".join(str(h_scene.get("headline") or "").split()[:4])
        if not hook_words:
            hook_words = str(vcfg.DESK_LABELS.get(desk, desk)).upper()
        badge = str(thumb_spec.get("badge_text") or vcfg.DESK_LABELS.get(desk, desk).upper())
        out_png, out_jpg = vassets.render_thumbnail(
            frame_jpg, hook_words=hook_words, badge_text=badge,
            out_png=vdir / "video_thumb.png", out_jpg=vdir / "video_thumb.jpg",
        )
        frame_jpg.unlink(missing_ok=True)
        print(f"Wrote {_display_path(out_png)}" + (f" and {_display_path(out_jpg)}" if out_jpg else ""))
        return 0
    if sub == "flip":
        from . import publish as pubmod
        from .video import youtube

        req_privacy = getattr(args, "privacy", None) if args is not None else None
        if req_privacy not in ("private", "unlisted", "public"):
            print("ERROR --privacy (public|unlisted|private) is required for `mr video-flip`.")
            return 1
        approve = bool(getattr(args, "approve", False)) if args is not None else False
        force_dry = bool(getattr(args, "dry_run", False)) if args is not None else False
        skip_deploy = bool(getattr(args, "skip_deploy", False)) if args is not None else False
        dry_run = force_dry or (not approve)
        res = youtube.flip_video_privacy(
            manifest_path=vdir / "published.json",
            target_privacy=req_privacy,
            cfg=cfg.youtube,
            dry_run=dry_run,
        )
        print(json.dumps(res, indent=2))
        if res.get("dry_run"):
            if not approve:
                print("Dry-run only (pass --approve to flip YouTube privacy live).")
            return 0
        if skip_deploy:
            print("Skipping Vercel redeploy (--skip-deploy).")
            return 0
        files, latest = pubmod.build_site()
        state = pubmod.deploy_vercel(pubmod.SITE_DIR, latest_week=latest)
        print(f"Redeployed {len(files)} file(s) to {state['url']}")
        return 0
    if sub == "publish":
        from . import publish as pubmod
        from .video import youtube

        approve = bool(getattr(args, "approve", False)) if args is not None else False
        force_dry = bool(getattr(args, "dry_run", False)) if args is not None else False
        skip_deploy = bool(getattr(args, "skip_deploy", False)) if args is not None else False
        flip_privacy = getattr(args, "flip_privacy", None) if args is not None else None
        dry_run = force_dry or (not approve)

        if flip_privacy is not None:
            res = youtube.flip_video_privacy(
                manifest_path=vdir / "published.json",
                target_privacy=flip_privacy,
                cfg=cfg.youtube,
                dry_run=dry_run,
            )
            print(json.dumps(res, indent=2))
            if res.get("dry_run"):
                if not approve:
                    print("Dry-run only (pass --approve to flip YouTube privacy live).")
                return 0
            if skip_deploy:
                print("Skipping Vercel redeploy (--skip-deploy).")
                return 0
            files, latest = pubmod.build_site()
            state = pubmod.deploy_vercel(pubmod.SITE_DIR, latest_week=latest)
            print(f"Redeployed {len(files)} file(s) to {state['url']}")
            return 0

        mp4 = vdir / "final.mp4"
        script_path = vdir / "video_script.json"
        chapters = (vdir / "chapters.txt").read_text(encoding="utf-8") if (vdir / "chapters.txt").exists() else ""
        script = read_json(script_path, {}) or {}
        if not isinstance(script, dict):
            script = {}
        desk_json = read_json(paths["desk_json"], {}) if is_desk else {}
        if not isinstance(desk_json, dict):
            desk_json = {}

        if is_desk:
            assert desk is not None
            desk_label = vcfg.DESK_LABELS[desk]
            title = str(
                ((desk_json.get("video") or {}).get("selected_title"))
                or script.get("selected_title")
                or f"{desk_label} · {wd.name}"
            )
            summary = str(desk_json.get("deck") or title)
            page_url = f"{cfg.youtube.dashboard_url.rstrip('/')}/{wd.name}/{desk}.html"
            tags = [desk, desk_label.lower(), "macroeconomics", "markets", "federal reserve", wd.name]
            playlist_title = f"{desk_label} This Week"
            playlist_desc = f"Weekly {desk_label} macro essays and explainer schematics."
            registry_path = ROOT / cfg.cache.playlist_registry_path
        else:
            title = str(script.get("selected_title") or f"{wd.name} Macro Briefing")
            summary = title
            page_url = None
            tags = ["macroeconomics", "markets", "rates", "gold", "equities", "liquidity"]
            playlist_title = None
            playlist_desc = ""
            registry_path = youtube.DEFAULT_PLAYLIST_REGISTRY

        desc = youtube.build_description(
            summary=summary,
            chapters_text=chapters,
            dashboard_url=cfg.youtube.dashboard_url,
            week=wd.name,
            page_url=page_url,
            include_disclaimer=not is_desk,
        )
        req_privacy = getattr(args, "privacy", None) if args is not None else None
        privacy = req_privacy if req_privacy in ("private", "unlisted", "public") else cfg.youtube.default_privacy
        if privacy not in ("private", "unlisted", "public"):
            print(f"ERROR Invalid privacy setting: {privacy!r}")
            return 1

        if not dry_run and not mp4.exists():
            print(f"ERROR Missing {_display_path(mp4)} for live upload (run `mr video-build` first).")
            return 1

        thumb_png = vdir / "video_thumb.png"
        if not thumb_png.exists():
            thumb_png = vdir / "thumbnail.png"
        thumb_jpg = vdir / "video_thumb.jpg"
        max_thumb_bytes = 2 * 1024 * 1024
        thumb_path: Path | None = None
        if thumb_png.exists() and thumb_png.stat().st_size <= max_thumb_bytes:
            thumb_path = thumb_png
        elif thumb_jpg.exists() and thumb_jpg.stat().st_size <= max_thumb_bytes:
            if thumb_png.exists():
                print(
                    f"WARN  {thumb_png.name} exceeds 2 MB ({thumb_png.stat().st_size:,} bytes); "
                    f"using {thumb_jpg.name} ({thumb_jpg.stat().st_size:,} bytes)."
                )
            thumb_path = thumb_jpg
        elif thumb_png.exists() or thumb_jpg.exists():
            print("ERROR Thumbnail exceeds YouTube 2 MB limit (neither thumbnail.png nor video_thumb.jpg fits).")
            return 1

        res = youtube.upload_episode(
            video_path=mp4,
            thumbnail_path=thumb_path,
            captions_path=vdir / "captions.srt",
            title=title,
            description=desc,
            tags=tags,
            privacy=privacy,
            cfg=cfg.youtube,
            out_manifest=vdir / "published.json",
            week=wd.name,
            dry_run=dry_run,
            desk_id=desk,
            playlist_title=playlist_title,
            playlist_description=playlist_desc,
            playlist_registry_path=registry_path,
        )
        print(json.dumps(res, indent=2))
        if res.get("dry_run"):
            if not approve:
                print("Dry-run only (pass --approve to perform a live YouTube upload).")
            return 0
        if res.get("privacy_actual") == "private":
            print(
                "WARNING [YouTube API Compliance Audit]: Upload is locked to 'private' "
                f"(requested {res.get('privacy_requested')!r}). "
                "Aborting Vercel redeploy so the public dashboard does not embed a private video link. "
                "Complete the YouTube API Compliance Audit before deploying publicly."
            )
            return 0
        if is_desk and not res.get("warning"):
            pruned = youtube.prune_desk_intermediates(vdir, out_dir=paths["out_dir"])
            if pruned["removed_paths"]:
                print(f"Pruned {len(pruned['removed_paths'])} intermediate(s) ({pruned['freed_bytes']:,} bytes)")
        if skip_deploy:
            print("Skipping Vercel redeploy (--skip-deploy).")
            return 0
        files, latest = pubmod.build_site()
        state = pubmod.deploy_vercel(pubmod.SITE_DIR, latest_week=latest)
        print(f"Redeployed {len(files)} file(s) to {state['url']}")
        return 0
    if sub == "weekly-playlist":
        from .video import youtube

        if os.environ.get("MR_AGENT_RUN") == "1":
            raise SystemExit("`mr video-weekly-playlist` is blocked during agent runs (MR_AGENT_RUN=1).")
        approve = bool(getattr(args, "approve", False)) if args is not None else False
        force_dry = bool(getattr(args, "dry_run", False)) if args is not None else False
        dry_run = force_dry or (not approve)
        res = youtube.sync_weekly_playlist(
            week_dir=wd,
            week=wd.name,
            cfg=cfg.youtube,
            registry_path=ROOT / cfg.cache.playlist_registry_path,
            dry_run=dry_run,
        )
        print(json.dumps(res, indent=2))
        if res.get("dry_run") and not approve:
            print("Dry-run only (pass --approve to create/update the weekly YouTube playlist).")
        return 0
    print(f"Unknown video subcommand: {sub}")
    return 1


def _write_atomic(path: Path, text: str) -> None:
    import tempfile

    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, prefix=f".{path.stem}-", suffix=".tmp",
                                     encoding="utf-8", delete=False) as tmp:
        tmp.write(text)
        tmp_path = Path(tmp.name)
    os.replace(tmp_path, path)


def parse_asof(value: str | None) -> pd.Timestamp:
    if not value:
        return metrics.default_asof()
    asof = pd.Timestamp(value).normalize()
    if asof.weekday() >= 5:  # weekend -> that week's Friday
        asof -= pd.Timedelta(days=asof.weekday() - 4)
    return asof


def _require_friday(asof: pd.Timestamp) -> pd.Timestamp:
    if asof.weekday() != 4:
        raise SystemExit(f"--asof {asof:%Y-%m-%d} is a {asof:%A}; weekly commands require a Friday (or weekend).")
    return asof


def cmd_video_diagrams(asof: pd.Timestamp, desk: str | None) -> int:
    from .video import config as vcfg

    desk_id = _resolve_desk_slug(desk, vcfg.DESK_IDS)
    if not desk_id:
        print("ERROR Pass --desk <id> to `mr video-diagrams`.")
        return 1
    wd = week_dir(asof)
    sb_path = wd / "video" / "desks" / desk_id / "storyboard.json"
    svg_dir = wd / "video" / "desks" / desk_id / "svgs"
    if not sb_path.is_file():
        print(f"ERROR Missing {sb_path}")
        return 1
    vroot = ROOT / "video"
    out_dir = vroot / "out"
    out_dir.mkdir(parents=True, exist_ok=True)
    import tempfile

    with tempfile.NamedTemporaryFile(suffix=".cjs", dir=out_dir, delete=False) as tmp:
        bundle_js = Path(tmp.name)
    try:
        esbuild = vroot / "node_modules" / ".bin" / "esbuild"
        r1 = subprocess.run(
            [str(esbuild), "scripts/export_blog_svgs.tsx", "--bundle", "--platform=node",
             "--format=cjs", f"--outfile={bundle_js}"],
            cwd=vroot, capture_output=True, text=True, timeout=180,
        )
        if r1.returncode != 0:
            print(r1.stdout + r1.stderr, end="")
            return r1.returncode
        r2 = subprocess.run(["node", str(bundle_js), str(sb_path), str(svg_dir)],
                            cwd=vroot, capture_output=True, text=True, timeout=180)
        print(r2.stdout + r2.stderr, end="")
        return r2.returncode
    finally:
        bundle_js.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="mr", description="Weekly market research dashboard")
    parser.add_argument("command", choices=["fetch", "render", "weekly", "facts", "lookup", "check", "desk-check", "serve", "open", "resolve",
                                            "score", "pulse-fetch", "pulse-facts", "pulse-check", "pulse-render", "prompt",
                                            "verify", "publish", "email", "auto-weekly", "autopilot", "doctor", "youtube-login",
                                            "budget",
                                            "video-prompt", "video-check", "video-bundle", "video-diagrams",
                                            "video-assets", "video-build", "video-thumbnail", "video-publish", "video-flip", "video-weekly-playlist",
                                            "video-context"])
    parser.add_argument("urls", nargs="*", help="For `mr resolve`: grounding-redirect URLs to resolve. "
                                                "For `mr prompt`: weekly | editor | pulse")
    parser.add_argument("--asof", help="Week-ending date, YYYY-MM-DD (default: last completed trading week's Friday). "
                                       "For pulse-*: the session date (default: latest completed New York session)")
    parser.add_argument("--port", type=int, default=8777, help="Port for `mr serve` / `mr open` (default 8777)")
    parser.add_argument("--project", help="Vercel project name for `mr publish` (default: weekly-market-dashboard)")
    parser.add_argument("--email", action="store_true", help="Send the weekly summary email after `mr publish`")
    parser.add_argument("--force", action="store_true", help="Bypass schedule-window and idempotency guards in `mr auto-weekly`")
    parser.add_argument("--mode", choices=["weekly", "pulse"], help="Explicit verification mode for `mr verify`")
    parser.add_argument("--privacy", choices=["private", "unlisted", "public"], help="YouTube privacy for `mr video-publish` (default: config)")
    parser.add_argument("--approve", action="store_true", help="Required confirmation to perform live upload in `mr video-publish`")
    parser.add_argument("--dry-run", action="store_true", help="Force dry-run mode in `mr video-publish`")
    parser.add_argument("--skip-deploy", action="store_true", help="Skip Vercel redeploy after `mr video-publish`")
    parser.add_argument("--skip-tts", action="store_true", help="Reuse existing tts_manifest.json in `mr video-build`")
    parser.add_argument("--reuse-audio", action="store_true", help="Reuse timeline.json, words.json, and mix.wav when audio inputs stamp matches (with --skip-tts)")
    parser.add_argument("--audio-only", action="store_true", help="Stop `mr video-build` after audio mix + staging bundle/props")
    parser.add_argument("--skip-render", action="store_true", help="Skip Remotion render in `mr video-build` and mux existing raw_video.mp4")
    parser.add_argument("--no-whisper", action="store_true", help="Skip faster-whisper alignment in `mr video-build`")
    parser.add_argument("--act", help="Render preview for a single act (e.g. 1) in `mr video-build`")
    parser.add_argument("--themes", nargs="+", help="Veo themes for `mr video-assets` (default: opening_horizon)")
    parser.add_argument("--desk", help="Desk slug allowlist for isolated desk video runs (e.g. liquidity)")
    parser.add_argument("--model", help="Override Veo model ID in `mr video-assets`")
    parser.add_argument("--duration", type=int, choices=[4, 6, 8], help="Veo clip duration in seconds (4|6|8)")
    parser.add_argument("--resolution", choices=["720p", "1080p"], help="Veo clip resolution (default: 720p)")
    parser.add_argument("--flip-privacy", choices=["private", "unlisted", "public"], help="Flip existing published video privacy via videos.list->update in `mr video-publish`")
    parser.add_argument("--bench", default="2026-W48-opus", help="Benchmark folder name under benchmarks/ for `mr score`")
    parser.add_argument("--all", action="store_true", help="Check all desks in `mr desk-check`")
    parser.add_argument("--tick", action="store_true", help="Run one tick of `mr autopilot`")
    parser.add_argument("--status", action="store_true", help="Show status of `mr autopilot`")
    parser.add_argument("--shadow", action="store_true", help="Run `mr autopilot` in shadow mode (no publish/email/paid voice/upload)")
    parser.add_argument("--from", dest="from_stage", help="Reset a stage in `mr autopilot`")
    parser.add_argument("--adopt", dest="adopt_stage", help="Adopt files on disk for a stage in `mr autopilot`")
    parser.add_argument("--report-crash", action="store_true", help="Send a crash alert for `mr autopilot`")
    parser.add_argument("--agent", action="store_true", help="Run Phase 2.1 live agent checks in `mr doctor`")
    parser.add_argument("--mail-problems", action="store_true", help="Email ALERT_EMAIL if `mr doctor` reports failures")
    args = parser.parse_args(argv)
    if os.environ.get("MR_AGENT_RUN") == "1" and args.command in AGENT_BLOCKED_COMMANDS:
        raise SystemExit(f"`mr {args.command}` is blocked during agent runs (MR_AGENT_RUN=1).")
    if args.command == "resolve":
        cmd_resolve(args.urls)
        return
    if args.command == "serve":
        from .server import serve
        serve(args.port)
        return
    if args.command == "open":
        from .launcher import open_dashboard
        print(f"Dashboard: {open_dashboard(args.port)}")
        return
    if args.command == "prompt":
        raise SystemExit(cmd_prompt((args.urls or ["weekly"])[0], args.asof))
    if args.command == "verify":
        raise SystemExit(cmd_verify(args.asof, args.mode))
    if args.command == "publish":
        from . import publish
        files, latest = publish.build_site()
        print(f"Built {len(files)} public file(s) for {latest} in {publish.SITE_DIR.relative_to(ROOT)}")
        state = publish.deploy_vercel(publish.SITE_DIR, project=args.project, latest_week=latest)
        print(f"Published to {state['url']} (deployment {state['deployment_id']})")
        if state.get("sso_protection_cleared"):
            print("Disabled Vercel deployment protection on project.")
        if args.email:
            info = publish.send_email(parse_asof(args.asof), live_url=state["url"])
            print(f"Emailed {info['week']} summary to {', '.join(info['recipients'])}")
        return
    if args.command == "email":
        from . import publish
        info = publish.send_email(parse_asof(args.asof))
        print(f"Emailed {info['week']} summary to {', '.join(info['recipients'])}")
        return
    if args.command == "youtube-login":
        from google_auth_oauthlib.flow import InstalledAppFlow
        from .video import config as vcfg, youtube

        vc = vcfg.load_video_config(ROOT / "config" / "video.toml")
        secret_path = Path(vc.youtube.client_secret_file).expanduser()
        token_path = Path(vc.youtube.token_file).expanduser()
        if not secret_path.is_file():
            raise SystemExit(f"Missing YouTube client secret file: {secret_path}")
        flow = InstalledAppFlow.from_client_secrets_file(str(secret_path), youtube.SCOPES)
        creds = flow.run_local_server(port=0)
        token_path.parent.mkdir(parents=True, exist_ok=True)
        youtube._atomic_write_text(token_path, creds.to_json(), mode=0o600)
        print(f"Saved YouTube token to {token_path}")
        return
    if args.command == "budget":
        from . import autopilot_runner
        from .spend import billing_month
        from .video import config as vcfg, gcp
        v_cfg = vcfg.load_video_config()
        a_cfg = autopilot_runner.load_config()
        ledger = gcp.resolve_ledger_path(v_cfg.cache.ledger_path)
        month = billing_month(pd.Timestamp.now("UTC").to_pydatetime())
        levels = a_cfg["video"].get("alert_at_sgd") or []
        print(f"Billing month (PT): {month}")
        print(f"Ledger: {ledger}")
        for issue in gcp.check_ledger_health(ledger):
            print(f"WARN  {issue}")
        for p in v_cfg.gcp_profiles:
            if not p.enabled:
                continue
            spent = gcp.monthly_spend(ledger, p.name, month, currency=p.currency) if ledger.exists() else 0.0
            print(f"  {p.name}: {spent:.2f} {p.currency} (alert levels SGD: {levels}; spending never stops videos)")
        return
    if args.command == "doctor":
        from . import doctor
        if args.agent:
            res = doctor.check_agent()
        else:
            res = doctor.run_full_checks()
        for row in res:
            print(f"{row['status']:4s}  {row['check']:22s}  {row['detail']}")
        bad = any(r["status"] == "FAIL" for r in res)
        if bad and not args.agent:
            from . import autopilot_runner
            if args.mail_problems or autopilot_runner.load_config()["autopilot"]["mode"] == "live":
                body = "\n".join(f"{r['status']} {r['check']}: {r['detail']}" for r in res if r["status"] != "PASS")
                autopilot_runner._send_alert(f"doctor:{pd.Timestamp.now('UTC'):%Y-%m-%d}", "Health check failed", body,
                                             job_dir=jobs_mod.JOBS, shadow=False)
        raise SystemExit(1 if bad else 0)
    if args.command == "autopilot":
        from . import autopilot_runner
        if args.report_crash:
            raise SystemExit(autopilot_runner.report_crash())
        asof_d = _require_friday(parse_asof(args.asof)).date() if args.asof else None
        if args.status:
            print(autopilot_runner.format_status(asof_d, shadow=True if args.shadow else None))
            return
        res = autopilot_runner.tick(
            asof=asof_d,
            shadow=True if args.shadow else None,
            from_stage=args.from_stage,
            adopt_stage=args.adopt_stage,
        )
        print(json.dumps(res, indent=2, default=str))
        return
    if args.command == "auto-weekly":
        from . import autopilot_runner
        asof_d = _require_friday(parse_asof(args.asof)).date() if args.asof else None
        res = autopilot_runner.tick(asof=asof_d, shadow=True if args.shadow else None)
        print(json.dumps(res, indent=2, default=str))
        return
    if args.command.startswith("pulse-"):
        raise SystemExit(cmd_pulse(args.command[6:], args.asof))
    asof = _require_friday(parse_asof(args.asof))
    if args.command == "video-diagrams":
        raise SystemExit(cmd_video_diagrams(asof, args.desk))
    if args.command == "desk-check":
        from . import desks as desks_mod
        from .render import DESK_IDS
        wd = week_dir(asof)
        targets = list(DESK_IDS) if args.all else ([args.desk] if args.desk else [])
        if not targets:
            raise SystemExit("Pass --desk <id> or --all to `mr desk-check`.")
        bad = 0
        for did in targets:
            errs, warns = desks_mod.check_desk(wd, did)
            for w in warns:
                print(f"WARN  {w}")
            for e in errs:
                print(f"ERROR {e}")
            bad += len(errs)
            print(f"{wd.name}/{did}: {len(errs)} error(s), {len(warns)} warning(s)")
        raise SystemExit(1 if bad else 0)
    if args.command.startswith("video-"):
        raise SystemExit(cmd_video(args.command[6:], asof, args=args))
    if args.command == "facts":
        cmd_facts(asof)
        return
    if args.command == "lookup":
        raise SystemExit(cmd_lookup(asof, args.urls))
    if args.command == "check":
        raise SystemExit(cmd_check(asof))
    if args.command == "score":
        from .score import score_text
        bench = ROOT / "benchmarks" / args.bench
        print(score_text(week_dir(asof), bench if bench.exists() else None))
        return
    print(f"Week {metrics.iso_week_label(asof)} (as of {asof:%Y-%m-%d})")

    if args.command in ("fetch", "weekly"):
        cmd_fetch(asof)
    if args.command in ("render", "weekly"):
        cmd_render(asof)


if __name__ == "__main__":
    main()
