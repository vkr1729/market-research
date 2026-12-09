"""`mr fetch | render | weekly [--asof YYYY-MM-DD]`"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import pandas as pd
from dotenv import load_dotenv

from . import analytics, metrics, render, sources

ROOT = Path(__file__).resolve().parents[2]
UNIVERSE = ROOT / "config" / "universe.toml"
REPORTS = ROOT / "reports"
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
        macro_df = sources.fetch_fred_macro(cfg.get("macro", []), asof - pd.DateOffset(years=4))
        extra["macro"] = analytics.macro_pulse(macro_df, cfg.get("macro", []), asof)
    except Exception as exc:  # noqa: BLE001
        warnings.append(f"Macro pulse unavailable: {exc}")
    try:
        fut = sources.fetch_fed_futures(asof, cfg.get("fed_path", {}).get("months_ahead", 9))
        effr = by_key.get("effr", {}).get("last")
        extra["fed_path"] = analytics.fed_path(fut, effr if effr is not None else float("nan"), asof)
    except Exception as exc:  # noqa: BLE001
        warnings.append(f"Fed path unavailable: {exc}")
    try:
        cot = sources.fetch_cot(cfg.get("cot", []), asof - pd.DateOffset(years=3, weeks=2))
        extra["positioning"] = analytics.positioning(cot, cfg.get("cot", []), asof)
    except Exception as exc:  # noqa: BLE001
        warnings.append(f"Positioning (CFTC) unavailable: {exc}")

    prev = read_json(prev_week_dir(asof) / "watch.json", {}) or {}
    daily_d = metrics.add_derived(daily[daily.index <= asof])
    extra["watch_scorecard"] = {
        "week": prev.get("week", prev_week_dir(asof).name),
        "items": analytics.evaluate_watch(prev.get("items", []), daily_d, units,
                                          asof - pd.Timedelta(days=7), asof),
    }
    snapshot = snapshot | metrics.to_jsonable(extra)
    snapshot["warnings"] += warnings

    out = week_dir(asof)
    out.mkdir(parents=True, exist_ok=True)
    weekly.round(4).to_csv(out / "weekly_closes.csv", index_label="week_ending")
    (out / "snapshot.json").write_text(json.dumps(snapshot, indent=1))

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
    elif kind in ("editor", "forecast"):
        src = jobs.EDITOR_PROMPT if kind == "editor" else jobs.FORECAST_PROMPT
        print(src.read_text().replace("{WEEK}", week).replace("{ASOF}", a))
    else:
        raise SystemExit("usage: mr prompt weekly|editor|forecast|pulse [--asof YYYY-MM-DD]")
    return 0


def cmd_verify(value: str | None) -> int:
    """Interactive runs have no job lock: list any change outside the story outputs."""
    from . import verify
    d = pd.Timestamp(value).normalize() if value else None
    if d is not None and d.weekday() <= 3:  # a Mon–Thu date is a pulse
        return verify.report(metrics.iso_week_label(d), d.strftime("%Y-%m-%d"))
    return verify.report(metrics.iso_week_label(parse_asof(value)))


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
        print(pulse.facts_text(read_json(pdir / "snapshot.json")))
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


def cmd_forecast(sub: str, asof: pd.Timestamp) -> int:
    """Experimental forecasts: inputs → agent draft → check → issue (frozen) → score + scorecard page."""
    from . import forecast
    wd = week_dir(asof)
    if sub == "fetch":
        forecast.fetch(asof)
        return 0
    if sub == "facts":
        inputs = read_json(wd / "forecast_inputs.json")
        if inputs is None:
            raise SystemExit(f"No forecast inputs for {wd.name}; run `mr forecast-fetch` first.")
        print(forecast.facts_text(inputs, forecast.load_scores()))
        return 0
    if sub == "check":
        errors, warnings = forecast.check(wd)
        for w in warnings:
            print(f"WARN  {w}")
        for e in errors:
            print(f"ERROR {e}")
        print(f"forecast {wd.name}: {len(errors)} error(s), {len(warnings)} warning(s)")
        return 1 if errors else 0
    if sub == "issue":
        forecast.issue(wd)
        return 0
    scores = forecast.score(asof)
    page = forecast.render_scorecard(scores, read_json(wd / "forecast_inputs.json"), TEMPLATES, REPORTS / "forecasts.html")
    sm = scores.get("summary", {})
    print(f"Scored {sm.get('n', 0)} resolved call(s), {scores.get('pending', 0)} pending · wrote {page.relative_to(ROOT)}")
    return 0


GROUNDING_HOST = "vertexaisearch.cloud.google.com"


def cmd_resolve(urls: list[str]) -> None:
    """Resolve Google grounding-redirect links (from agents' web search) to publisher URLs.
    Deliberately limited to that one redirect host: it only reads the redirect's Location header."""
    from urllib.parse import urlparse
    import requests
    for u in urls[:60]:
        p = urlparse(u)
        if p.scheme != "https" or p.netloc != GROUNDING_HOST or not p.path.startswith("/grounding-api-redirect/"):
            print(f"{u} -> SKIPPED (only {GROUNDING_HOST}/grounding-api-redirect/ links are resolved)")
            continue
        try:
            r = requests.get(u, allow_redirects=False, timeout=15)
            loc = r.headers.get("Location")
            print(f"{u} -> {loc if loc and r.status_code in (301, 302, 303, 307, 308) else 'UNRESOLVED'}")
        except requests.RequestException as exc:
            print(f"{u} -> UNRESOLVED ({type(exc).__name__})")


def parse_asof(value: str | None) -> pd.Timestamp:
    if not value:
        return metrics.default_asof()
    asof = pd.Timestamp(value).normalize()
    if asof.weekday() >= 5:  # weekend -> that week's Friday
        asof -= pd.Timedelta(days=asof.weekday() - 4)
    return asof


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="mr", description="Weekly market research dashboard")
    parser.add_argument("command", choices=["fetch", "render", "weekly", "facts", "check", "serve", "open", "resolve",
                                            "score", "pulse-fetch", "pulse-facts", "pulse-check", "pulse-render", "forecast-fetch",
                                            "forecast-facts", "forecast-check", "forecast-issue", "forecast-score", "prompt",
                                            "verify", "publish", "email", "auto-weekly"])
    parser.add_argument("urls", nargs="*", help="For `mr resolve`: grounding-redirect URLs to resolve. "
                                                "For `mr prompt`: weekly | editor | forecast | pulse")
    parser.add_argument("--asof", help="Week-ending date, YYYY-MM-DD (default: last completed trading week's Friday). "
                                       "For pulse-*: the session date (default: latest completed New York session)")
    parser.add_argument("--port", type=int, default=8777, help="Port for `mr serve` / `mr open` (default 8777)")
    parser.add_argument("--project", help="Vercel project name for `mr publish` (default: weekly-market-dashboard)")
    parser.add_argument("--email", action="store_true", help="Send the weekly summary email after `mr publish`")
    parser.add_argument("--force", action="store_true", help="Bypass schedule-window and idempotency guards in `mr auto-weekly`")
    args = parser.parse_args(argv)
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
        raise SystemExit(cmd_verify(args.asof))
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
    if args.command == "auto-weekly":
        from . import publish
        asof = parse_asof(args.asof)
        res = publish.auto_weekly(asof=asof, force=args.force, project=args.project)
        if res["status"] == "skipped":
            print(f"Skipped {res['week']}: {res['reason']}")
        else:
            print(f"Auto-published {res['week']} ({res['job_id']}) to {res['url']}; "
                  f"emailed {', '.join(res['recipients'])}")
        return
    if args.command.startswith("pulse-"):
        raise SystemExit(cmd_pulse(args.command[6:], args.asof))
    asof = parse_asof(args.asof)
    if args.command.startswith("forecast-"):
        raise SystemExit(cmd_forecast(args.command[9:], asof))
    if args.command == "facts":
        cmd_facts(asof)
        return
    if args.command == "check":
        raise SystemExit(cmd_check(asof))
    if args.command == "score":
        from .score import score_text
        bench = ROOT / "benchmarks" / "2026-W48-opus"
        print(score_text(week_dir(asof), bench if bench.exists() else None))
        return
    print(f"Week {metrics.iso_week_label(asof)} (as of {asof:%Y-%m-%d})")

    if args.command in ("fetch", "weekly"):
        cmd_fetch(asof)
    if args.command in ("render", "weekly"):
        cmd_render(asof)


if __name__ == "__main__":
    main()
