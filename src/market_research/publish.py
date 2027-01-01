"""Build the stripped public site, deploy to Vercel, and send weekly email updates."""

from __future__ import annotations

import fcntl
import hashlib
import html
import json
import logging
import os
import smtplib
import socket
import ssl
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, time as dt_time, timezone
from email.message import EmailMessage
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

import pandas as pd
import requests
from dotenv import load_dotenv

from . import jobs, metrics, render, sources

ROOT = Path(__file__).resolve().parents[2]
ENV_FILE = ROOT / ".env"
REPORTS = ROOT / "reports"
TEMPLATES = Path(__file__).resolve().parent / "templates"
PLAYBOOK = ROOT / "content" / "playbook.md"
SITE_DIR = ROOT / ".cache" / "site"
STATE_FILE = ROOT / ".cache" / "publish.json"
UNIVERSE = ROOT / "config" / "universe.toml"

VERCEL_API = "https://api.vercel.com"
DEFAULT_VERCEL_PROJECT = "weekly-market-dashboard"
SGT_TZ = ZoneInfo("Asia/Singapore")
VIDEO_ID_RE = render.VIDEO_ID_RE
logger = logging.getLogger(__name__)


def _load_env(env_file: Path | None = None) -> None:
    path = ENV_FILE if env_file is None else env_file
    if path.exists():
        load_dotenv(path)


def _require_env(names: list[str]) -> dict[str, str]:
    values: dict[str, str] = {}
    missing: list[str] = []
    for name in names:
        val = os.environ.get(name, "").strip()
        if not val:
            missing.append(name)
        else:
            values[name] = val
    if missing:
        raise RuntimeError(f"Missing required environment variable(s): {', '.join(missing)}")
    return values


def _api_params() -> dict[str, str]:
    team_id = os.environ.get("VERCEL_TEAM_ID", "").strip()
    return {"teamId": team_id} if team_id else {}


def build_site(
    reports: Path = REPORTS,
    templates: Path = TEMPLATES,
    out_dir: Path = SITE_DIR,
    playbook: Path | None = PLAYBOOK,
) -> tuple[list[Path], str]:
    """Render the public static bundle (without local refresh controls) into `out_dir`."""
    return render.render_public_site(reports, templates, out_dir, playbook)


def _clear_sso_protection(session: requests.Session, project_ref: str, params: dict[str, str]) -> bool:
    """Disable Vercel deployment/SSO protection on the read-only public project if enabled."""
    qref = quote(project_ref, safe="")
    try:
        resp = session.get(f"{VERCEL_API}/v9/projects/{qref}", params=params, timeout=30)
        if not resp.ok:
            return False
        proj = resp.json()
        if proj.get("ssoProtection") is None:
            return False
        patch = session.patch(
            f"{VERCEL_API}/v9/projects/{qref}",
            params=params,
            json={"ssoProtection": None},
            timeout=30,
        )
        return patch.ok
    except (requests.RequestException, ValueError):
        return False  # the site is already live; do not fail the run over this


def deploy_vercel(
    site_dir: Path = SITE_DIR,
    project: str | None = None,
    timeout_s: int = 120,
    state_path: Path = STATE_FILE,
    latest_week: str | None = None,
    env_file: Path | None = ENV_FILE,
    clear_sso: bool | None = None,
) -> dict:
    """Upload static files from `site_dir` to Vercel production and disable SSO protection."""
    if env_file is not None:
        _load_env(env_file)
    token = _require_env(["VERCEL_TOKEN"])["VERCEL_TOKEN"]
    project_name = (project or os.environ.get("VERCEL_PROJECT") or DEFAULT_VERCEL_PROJECT).strip()
    params = _api_params()

    site_root = site_dir.resolve()
    files: list[Path] = []
    for p in sorted(site_dir.rglob("*")):
        if p.is_symlink():
            raise ValueError(f"Refusing to upload symlink in site_dir: {p}")
        if p.is_file():
            resolved = p.resolve()
            if site_root not in resolved.parents:
                raise ValueError(f"Refusing to upload path outside site_dir: {p}")
            files.append(p)
    if not files:
        raise FileNotFoundError(f"No built site files found in {site_dir}")

    should_clear_sso = (project_name == DEFAULT_VERCEL_PROJECT) if clear_sso is None else clear_sso

    from requests.adapters import HTTPAdapter
    from urllib3.util.retry import Retry

    upload_retry = Retry(
        total=4, connect=4, read=4, backoff_factor=1.5,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset({"GET", "HEAD", "POST"}),
    )
    no_retry = Retry(total=0)
    with requests.Session() as session:
        if hasattr(session, "mount"):
            session.mount("https://", HTTPAdapter(max_retries=upload_retry))
        session.headers["Authorization"] = f"Bearer {token}"

        manifest: list[dict] = []
        for path in files:
            data = path.read_bytes()
            sha1 = hashlib.sha1(data).hexdigest()
            rel = path.relative_to(site_dir).as_posix()
            up = session.post(
                f"{VERCEL_API}/v2/files",
                params=params,
                headers={
                    "Content-Type": "application/octet-stream",
                    "x-vercel-digest": sha1,
                    "Content-Length": str(len(data)),
                },
                data=data,
                timeout=60,
            )
            up.raise_for_status()
            manifest.append({"file": rel, "sha": sha1, "size": len(data)})

        if hasattr(session, "mount"):
            session.mount("https://", HTTPAdapter(max_retries=no_retry))
        dep_resp = session.post(
            f"{VERCEL_API}/v13/deployments",
            params=params,
            json={
                "name": project_name,
                "target": "production",
                "files": manifest,
                "projectSettings": {"framework": None},
            },
            timeout=60,
        )
        dep_resp.raise_for_status()
        deploy = dep_resp.json()
        deploy_id = deploy["id"]
        project_ref = deploy.get("projectId") or project_name

        if hasattr(session, "mount"):
            session.mount("https://", HTTPAdapter(max_retries=upload_retry))
        sso_cleared = _clear_sso_protection(session, project_ref, params) if should_clear_sso else False

        deadline = time.monotonic() + timeout_s
        while deploy.get("readyState") not in ("READY", "ERROR", "CANCELED"):
            if time.monotonic() > deadline:
                raise TimeoutError(f"Timed out waiting for Vercel deployment {deploy_id} to become READY")
            time.sleep(2)
            poll = session.get(f"{VERCEL_API}/v13/deployments/{quote(deploy_id, safe='')}", params=params, timeout=30)
            poll.raise_for_status()
            deploy = poll.json()

    if deploy.get("readyState") != "READY":
        raise RuntimeError(f"Vercel deployment {deploy_id} failed with state {deploy.get('readyState')}")

    aliases = deploy.get("alias") or []
    canonical_host = aliases[0] if aliases else deploy.get("url", "")
    url = canonical_host if canonical_host.startswith("http") else f"https://{canonical_host}"
    dep_host = deploy.get("url", "")
    deployment_url = dep_host if dep_host.startswith("http") else f"https://{dep_host}"

    state = {
        "project": project_name,
        "project_id": project_ref,
        "deployment_id": deploy_id,
        "url": url,
        "deployment_url": deployment_url,
        "ready_state": deploy.get("readyState"),
        "sso_protection_cleared": sso_cleared,
        "latest_week": latest_week,
        "published_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    _update_state(state_path, **state)
    return load_publish_state(state_path)


def _write_json_atomic(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile("w", dir=path.parent, prefix=f".{path.stem}-", suffix=".tmp",
                                         encoding="utf-8", delete=False) as tmp:
            tmp_path = Path(tmp.name)
            tmp.write(json.dumps(data, indent=2) + "\n")
        os.replace(tmp_path, path)
        tmp_path = None
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)


def _update_state(path: Path, **kv) -> None:
    lock_path = path.with_suffix(path.suffix + ".lock")
    with _blocking_lock(lock_path):
        _write_json_atomic(path, load_publish_state(path) | kv)


def load_publish_state(state_path: Path = STATE_FILE) -> dict:
    try:
        return json.loads(state_path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _format_scorecard_rows(snapshot: dict) -> list[dict[str, str]]:
    by_key = {r["key"]: r for r in snapshot.get("instruments", [])}
    out = []
    for key in render.SCORECARD:
        row = by_key.get(key)
        if not row:
            continue
        unit = row["unit"]
        out.append({
            "label": row["label"],
            "close": render.fmt_level(row),
            "chg_1w": render.fmt_chg(row.get("chg_1w"), unit),
            "chg_1m": render.fmt_chg(row.get("chg_1m"), unit),
        })
    return out


def _build_email_bodies(week: str, snapshot: dict, narrative_text: str, live_url: str | None,
                        published_video: dict | None = None,
                        desk_editions: list[dict] | None = None) -> tuple[str, str]:
    sections = render.split_sections(narrative_text) if narrative_text else {}
    thesis_raw = sections.get("thesis", {}).get("raw", "").strip()
    deep_heading = sections.get("deepdive", {}).get("heading", "").strip()
    regime = snapshot.get("regime") or {}
    regime_str = f"{regime.get('label', '–')} ({regime['score']:+d})" if regime.get("score") is not None else regime.get("label", "–")
    rows = _format_scorecard_rows(snapshot)

    safe_live_url = render.safe_http_url(live_url) if live_url else None
    week_url = f"{safe_live_url.rstrip('/')}/{week}/dashboard.html" if safe_live_url else None
    archive_url = f"{safe_live_url.rstrip('/')}/index.html" if safe_live_url else None

    text_lines = [
        f"Weekly Market Dashboard — {week} (as of {snapshot['asof']})",
        f"Regime: {regime_str}",
        "",
    ]
    if week_url:
        text_lines += [
            f"Read this week's report: {week_url}",
            f"Archive: {archive_url}",
            "",
        ]
    video_html = ""
    if published_video and published_video.get("url"):
        safe_vurl = render.safe_http_url(str(published_video["url"]))
        if safe_vurl:
            text_lines += [f"Watch this week's video briefing: {safe_vurl}", ""]
            has_thumb = bool(published_video.get("thumb_public_rel") or published_video.get("thumb_rel"))
            thumb_url = f"{safe_live_url.rstrip('/')}/{week}/video_thumb.jpg" if safe_live_url and has_thumb else ""
            img_tag = (
                f"<img src='{html.escape(thumb_url)}' alt='Video briefing thumbnail' style='display:block;width:100%;max-width:480px;border-radius:10px;margin:8px 0;border:1px solid #e2e3e7'>"
                if thumb_url else ""
            )
            video_html = (
                f"<div style='margin:16px 0'><a href='{html.escape(safe_vurl)}' style='color:#2563eb;font-weight:600;text-decoration:none'>"
                f"▶ Watch this week's video briefing{img_tag}</a></div>"
            )
    if thesis_raw:
        text_lines += ["THESIS", thesis_raw, ""]
    if deep_heading:
        text_lines += [deep_heading, ""]

    desk_text_items: list[str] = []
    desk_html_items: list[str] = []
    for d in desk_editions or []:
        if not isinstance(d, dict):
            continue
        did = str(d.get("desk_id", ""))
        if not render.is_valid_desk_id(did):
            continue
        title = str(d.get("title") or render.DESK_META[did]["title"])
        headline = str(d.get("thesis_headline") or "").strip()
        badge = str(d.get("score_badge") or "").strip()
        d_mode = str(d.get("mode") or "active")
        d_url = render.safe_http_url(f"{safe_live_url.rstrip('/')}/{week}/{did}.html") if safe_live_url else None
        if not d_url and d.get("url"):
            d_url = render.safe_http_url(str(d["url"]))
        pv = d.get("published_video") if isinstance(d.get("published_video"), dict) else None
        v_url = None
        v_thumb = None
        if pv and pv.get("privacy_actual") == "public":
            v_url = render.safe_http_url(str(pv.get("url") or ""))
            if safe_live_url and pv.get("thumb_public_rel"):
                v_thumb = render.safe_http_url(f"{safe_live_url.rstrip('/')}/{week}/{pv['thumb_public_rel']}")
        line = f"- {title}" + (f" [{badge}]" if badge else "") + (f" ({d_mode})" if d_mode == "quiet" else "")
        if headline:
            line += f": {headline}"
        if d_url:
            line += f" — {d_url}"
        if v_url:
            line += f" (Video: {v_url})"
        desk_text_items.append(line)

        hdr = html.escape(title) + (f" <span style='color:#475569;font-weight:400'>({html.escape(badge)})</span>" if badge else "")
        if d_url:
            hdr = f"<a href='{html.escape(d_url)}' style='color:#0F5C6E;text-decoration:none'>{hdr}</a>"
        sub = f"<div style='font-family:Georgia,serif;color:#1C1917;font-size:14px;margin-top:2px'>{html.escape(headline)}</div>" if headline else ""
        v_html = ""
        if v_url:
            t_img = (
                f"<img src='{html.escape(v_thumb)}' alt='{html.escape(title)} video thumbnail' "
                f"style='display:block;width:100%;max-width:260px;border-radius:6px;margin-top:6px;border:1px solid #D6CEC0'>"
                if v_thumb else ""
            )
            v_html = f"<div style='margin-top:4px;font-size:12px'><a href='{html.escape(v_url)}' style='color:#9E3E18;text-decoration:none'>▶ Watch desk briefing</a>{t_img}</div>"
        desk_html_items.append(
            f"<div style='padding:10px 12px;border-top:1px solid #D6CEC0;background:#F7F3EC'>"
            f"<div style='font-weight:700;font-size:13px;color:#1C1917'>{hdr}</div>{sub}{v_html}</div>"
        )
    if desk_text_items:
        text_lines += ["DESK EDITIONS", *desk_text_items, ""]
    desks_html = ""
    if desk_html_items:
        desks_html = (
            "<div style='margin:16px 0;border:1px solid #D6CEC0;border-radius:8px;overflow:hidden;"
            "font-family:Georgia,system-ui,-apple-system,Segoe UI,sans-serif'>"
            "<div style='padding:8px 12px;background:#EFE9DF;font-size:11px;font-weight:700;"
            "letter-spacing:0.07em;text-transform:uppercase;color:#475569'>Desk Editions</div>"
            + "".join(desk_html_items)
            + "</div>"
        )

    text_lines.append("SCORECARD (Close | 1W | 1M)")
    for r in rows:
        text_lines.append(f"- {r['label']}: {r['close']} ({r['chg_1w']} 1W, {r['chg_1m']} 1M)")
    text_lines += ["", "Experimental & educational analysis; not investment advice."]

    thesis_html = render.md_html(thesis_raw) if thesis_raw else "<p><em>No thesis narrative found.</em></p>"
    rows_html = "".join(
        f"<tr><td style='padding:6px 10px;border-bottom:1px solid #e2e3e7;text-align:left'>{html.escape(r['label'])}</td>"
        f"<td style='padding:6px 10px;border-bottom:1px solid #e2e3e7;text-align:right'>{html.escape(r['close'])}</td>"
        f"<td style='padding:6px 10px;border-bottom:1px solid #e2e3e7;text-align:right'>{html.escape(r['chg_1w'])}</td>"
        f"<td style='padding:6px 10px;border-bottom:1px solid #e2e3e7;text-align:right'>{html.escape(r['chg_1m'])}</td></tr>"
        for r in rows
    )
    links_html = ""
    if week_url:
        links_html = (
            f"<p style='margin:16px 0'>"
            f"<a href='{html.escape(week_url)}' style='display:inline-block;background:#2563eb;color:#ffffff;padding:10px 16px;border-radius:8px;text-decoration:none;font-weight:600'>Open {html.escape(week)} Dashboard</a> "
            f"&nbsp;&nbsp;<a href='{html.escape(archive_url)}' style='color:#2563eb'>Archive</a></p>"
        )
    deep_html = f"<p><strong>{html.escape(deep_heading)}</strong></p>" if deep_heading else ""

    html_body = (
        "<!doctype html><html><body style='font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;color:#1d2127;line-height:1.55;max-width:680px;margin:0 auto;padding:20px'>"
        f"<h1 style='margin:0 0 4px;font-size:22px'>Weekly Market Dashboard &mdash; {html.escape(week)}</h1>"
        f"<p style='margin:0 0 12px;color:#6b7280'>Week ending {html.escape(snapshot['asof'])} &middot; Regime: <strong>{html.escape(regime_str)}</strong></p>"
        f"{links_html}"
        f"{video_html}"
        f"<div style='background:#f8fafc;border:1px solid #e2e3e7;border-radius:10px;padding:14px 16px;margin:16px 0'>{thesis_html}</div>"
        f"{desks_html}"
        f"{deep_html}"
        "<table style='border-collapse:collapse;width:100%;font-size:14px;margin:14px 0'>"
        "<thead><tr>"
        "<th style='padding:6px 10px;border-bottom:2px solid #cbd5e1;text-align:left;color:#6b7280'>Asset</th>"
        "<th style='padding:6px 10px;border-bottom:2px solid #cbd5e1;text-align:right;color:#6b7280'>Close</th>"
        "<th style='padding:6px 10px;border-bottom:2px solid #cbd5e1;text-align:right;color:#6b7280'>1W</th>"
        "<th style='padding:6px 10px;border-bottom:2px solid #cbd5e1;text-align:right;color:#6b7280'>1M</th>"
        "</tr></thead>"
        f"<tbody>{rows_html}</tbody></table>"
        "<p style='margin-top:20px;color:#6b7280;font-size:12px'>Experimental &amp; educational analysis; not investment advice.</p>"
        "</body></html>"
    )
    return "\n".join(text_lines), html_body


def send_message(
    subject: str,
    text: str,
    html_body: str | None = None,
    *,
    to: list[str] | str | None = None,
    env_file: Path | None = ENV_FILE,
    redact: bool = False,
) -> list[str]:
    """Send an email via SMTP. When `to` is omitted, sends ONLY to ALERT_EMAIL (or SENDER_EMAIL), never RECIPIENT_EMAIL."""
    if env_file is not None:
        _load_env(env_file)
    env = _require_env(["SMTP_SERVER", "SMTP_USERNAME", "SMTP_PASSWORD", "SENDER_EMAIL"])
    port = int(os.environ.get("SMTP_PORT", "587").strip() or "587")

    if to is None:
        raw_to = os.environ.get("ALERT_EMAIL", "").strip() or env["SENDER_EMAIL"]
        recipients = [r.strip() for r in raw_to.split(",") if r.strip()]
    elif isinstance(to, str):
        recipients = [r.strip() for r in to.split(",") if r.strip()]
    else:
        recipients = [r.strip() for r in to if r.strip()]
    if not recipients:
        raise RuntimeError("No email recipient configured")

    if redact:
        from .video.gcp import _redact_string
        subject = _redact_string(subject)
        text = _redact_string(text)
        if html_body is not None:
            html_body = _redact_string(html_body)

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = env["SENDER_EMAIL"]
    msg["To"] = ", ".join(recipients)
    msg.set_content(text)
    if html_body is not None:
        msg.add_alternative(html_body, subtype="html")

    ctx = ssl.create_default_context()
    if port == 465:
        with smtplib.SMTP_SSL(env["SMTP_SERVER"], port, timeout=30, context=ctx) as client:
            client.login(env["SMTP_USERNAME"], env["SMTP_PASSWORD"])
            client.send_message(msg)
    else:
        with smtplib.SMTP(env["SMTP_SERVER"], port, timeout=30) as client:
            client.ehlo()
            client.starttls(context=ctx)
            client.ehlo()
            client.login(env["SMTP_USERNAME"], env["SMTP_PASSWORD"])
            client.send_message(msg)
    return recipients


def send_email(
    asof: pd.Timestamp,
    live_url: str | None = None,
    reports_dir: Path = REPORTS,
    state_path: Path = STATE_FILE,
    env_file: Path | None = ENV_FILE,
) -> dict:
    """Send an HTML + plain-text weekly report email via SMTP using credentials in `.env`."""
    if env_file is not None:
        _load_env(env_file)
    env = _require_env([
        "SMTP_SERVER",
        "SMTP_USERNAME",
        "SMTP_PASSWORD",
        "SENDER_EMAIL",
        "RECIPIENT_EMAIL",
    ])

    week = metrics.iso_week_label(asof)
    wd = reports_dir / week
    snap_path = wd / "snapshot.json"
    if not snap_path.exists():
        raise FileNotFoundError(f"No snapshot found for {week} at {snap_path}")
    snapshot = json.loads(snap_path.read_text())
    narrative_path = wd / "narrative.md"
    narrative_text = narrative_path.read_text() if narrative_path.exists() else ""

    if live_url is None:
        live_url = load_publish_state(state_path).get("url")

    published_video = render.load_published_video(wd, embed_unlisted=False)
    loaded_desks = render.load_desk_editions(wd)
    desk_editions = []
    for did in render.DESK_IDS:
        dj = loaded_desks.get(did)
        if not dj:
            continue
        score_badge = ""
        for b in dj.get("meta_badges") or []:
            if isinstance(b, dict) and str(b.get("label", "")).lower() == "score":
                score_badge = str(b.get("value") or "")
                break
        desk_editions.append({
            "desk_id": did,
            "title": render.DESK_META[did]["title"],
            "mode": dj.get("mode", "active"),
            "score_badge": score_badge,
            "thesis_headline": dj.get("thesis_headline", ""),
            "published_video": render.load_published_video(wd, desk_id=did, embed_unlisted=False),
        })
    text_body, html_body = _build_email_bodies(
        week, snapshot, narrative_text, live_url,
        published_video=published_video,
        desk_editions=desk_editions or None,
    )

    recipients = send_message(
        f"Weekly Market Dashboard — {week} (as of {snapshot['asof']})",
        text_body,
        html_body,
        to=env["RECIPIENT_EMAIL"],
        env_file=None,
    )
    return {
        "week": week,
        "asof": snapshot["asof"],
        "recipients": recipients,
        "url": live_url,
    }


SCHEDULE_TIME_SGT = dt_time(12, 0)  # keep in sync with weekly-market-refresh.timer
FRESHNESS_CHECKS = 4                 # Yahoo checks before giving up (first one immediate)
FRESHNESS_WAIT_S = 30 * 60           # wait between checks


def schedule_window_start(asof: pd.Timestamp) -> datetime:
    """Saturday 12:00 Asia/Singapore following the target week-ending Friday `asof`."""
    sat_date = (asof.normalize() + pd.Timedelta(days=1)).date()
    return datetime.combine(sat_date, SCHEDULE_TIME_SGT, tzinfo=SGT_TZ)


def lagged_us_closes(asof: pd.Timestamp, universe: Path = UNIVERSE) -> list[str]:
    """US stock/ETF symbols whose `asof` close Yahoo hasn't posted yet, though the S&P 500 index has.

    Mirrors the "lagged vs open US session" warning in `metrics.build_snapshot`; series already
    stale (> STALE_DAYS old) are left to that warning and don't count here.
    """
    instruments, _ = sources.load_universe(universe)
    us = [i for i in instruments if i.source == "yf"
          and (i.group in metrics.US_EQUITY_GROUPS or i.key == "gld")]
    close = sources.fetch_yahoo(us, asof - pd.Timedelta(days=14), asof)
    from .us_calendar import last_us_session

    expected = last_us_session(asof)
    lagged, dead = [], []
    for inst in us:
        s = close[inst.key].dropna() if inst.key in close else pd.Series(dtype=float)
        if s.empty or (expected - s.index[-1]).days > metrics.STALE_DAYS:
            (lagged if inst.key in ("spx", "ndx", "spy", "gld") else dead).append(inst.symbol)
        elif s.index[-1] < expected:
            lagged.append(inst.symbol)
    return lagged + (dead if len(dead) > 2 else [])  # tolerate a couple of delisted tickers


def wait_for_fresh_closes(asof: pd.Timestamp, checks: int = FRESHNESS_CHECKS,
                          wait_s: float = FRESHNESS_WAIT_S) -> None:
    """Re-check Yahoo until every US close for `asof` is posted; raise if still missing after `checks`."""
    lagged: list[str] = []
    for attempt in range(1, checks + 1):
        try:
            lagged = lagged_us_closes(asof)
        except Exception as exc:  # noqa: BLE001 — yfinance raises varied network/parse errors
            if not lagged:  # no lag seen yet: let the job's own fetch surface data-source errors
                print(f"Freshness pre-check failed ({exc}); continuing to the refresh job.", flush=True)
                return
            print(f"Freshness re-check failed ({exc}) after a lagged result (check {attempt}/{checks}).",
                  flush=True)
        else:
            if not lagged:
                return
            print(f"{len(lagged)} US close(s) for {asof:%Y-%m-%d} not posted yet "
                  f"(check {attempt}/{checks}): {', '.join(lagged[:8])}{' …' if len(lagged) > 8 else ''}",
                  flush=True)
        if attempt < checks:
            time.sleep(wait_s)
    raise RuntimeError(
        f"{len(lagged)} US close(s) for {asof:%Y-%m-%d} still missing on Yahoo after {checks} checks "
        f"({', '.join(lagged[:8])}{' …' if len(lagged) > 8 else ''}); nothing refreshed or published. "
        "Retry later with `uv run mr auto-weekly`."
    )


def wait_for_network(host: str = "api.vercel.com", port: int = 443, timeout_s: int = 45,
                     interval_s: float = 3.0) -> bool:
    """Bounded readiness check (DNS + TCP reachability) after suspend/boot."""
    deadline = time.monotonic() + timeout_s
    while True:
        try:
            with socket.create_connection((host, port), timeout=5):
                return True
        except OSError:
            if time.monotonic() >= deadline:
                return False
            time.sleep(min(interval_s, max(0.0, deadline - time.monotonic())))


@contextmanager
def _blocking_lock(lock_path: Path):
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "a+") as f:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)


@contextmanager
def _exclusive_lock(lock_path: Path):
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "a+") as f:
        try:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        try:
            f.seek(0)
            f.truncate()
            f.write(f"{os.getpid()}\n")
            f.flush()
            yield True
        finally:
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)


def auto_weekly(
    asof: pd.Timestamp | None = None,
    force: bool = False,
    now_sgt: datetime | None = None,
    reports_dir: Path | None = None,
    site_dir: Path = SITE_DIR,
    state_path: Path = STATE_FILE,
    lock_path: Path | None = None,
    project: str | None = None,
) -> dict:
    """Run guarded headless weekly refresh (`jobs.py`), Vercel publish, and email notification.

    Respects an exclusive file lock + `jobs.is_busy()`, enforces the Saturday 12:00 Asia/Singapore
    schedule window and per-week idempotency unless `force=True`, waits briefly for network
    readiness after suspend/boot, waits for Yahoo to post every US close for `asof` (no job runs
    while any is missing), and only publishes/emails when `jobs.run` completes cleanly.
    """
    reports = reports_dir or jobs.REPORTS
    target = (asof or jobs.target_asof()).normalize()
    week = metrics.iso_week_label(target)
    lock_file = lock_path or ((reports / ".jobs" / "auto-weekly.lock") if reports_dir else (jobs.JOBS / "auto-weekly.lock"))

    with _exclusive_lock(lock_file) as acquired:
        if not acquired:
            return {"status": "skipped", "reason": "lock held", "week": week}
        if jobs.is_busy():
            return {"status": "skipped", "reason": "refresh job busy", "week": week}

        if not force:
            cur_sgt = (now_sgt or datetime.now(SGT_TZ))
            if cur_sgt.tzinfo is None:
                cur_sgt = cur_sgt.replace(tzinfo=SGT_TZ)
            window_start = schedule_window_start(target)
            if cur_sgt < window_start:
                return {
                    "status": "skipped",
                    "reason": f"before scheduled window ({window_start:%Y-%m-%d %H:%M %Z})",
                    "week": week,
                }
            pub_state = load_publish_state(state_path)
            if (reports / week / "narrative.md").exists() and pub_state.get("latest_week") == week:
                if pub_state.get("emailed_week") != week:
                    info = send_email(target, live_url=pub_state.get("url"), reports_dir=reports, state_path=state_path)
                    _update_state(state_path, emailed_week=week)
                    return {"status": "emailed", "week": week, "recipients": info["recipients"]}
                return {
                    "status": "skipped",
                    "reason": "already refreshed and published",
                    "week": week,
                    "url": pub_state.get("url"),
                }

        from . import check

        reusable_job = None
        if not force and (reports / week / "narrative.md").exists():
            orig_jobs_dir = jobs.JOBS
            try:
                if reports != REPORTS:
                    jobs.JOBS = reports / ".jobs"
                done_jobs = [j for j in jobs.list_jobs() if j.get("week") == week and j.get("state") == "done"]
            finally:
                jobs.JOBS = orig_jobs_dir
            if done_jobs and not check.publish_blockers(reports / week, strict=True):
                reusable_job = done_jobs[-1]["id"]

        if not wait_for_network():
            raise RuntimeError("Network unavailable after wake/startup readiness check")
        if reusable_job:
            job_id = reusable_job
        else:
            wait_for_fresh_closes(target)
            job = jobs.create_weekly_job(asof=target, agent="agy", confirm_rebuild=True)
            job_id = job["id"]
            jobs.run(job_id)
            status = jobs.read_status(job_id)
            if not status or status.get("state") != "done":
                err = (status or {}).get("error") or "weekly refresh job did not reach state='done'"
                raise RuntimeError(err)

        files, latest = build_site(reports=reports, out_dir=site_dir)
        if latest != week:
            raise RuntimeError(f"{week} is not ready to publish (see log); the site still shows {latest}")
        pub = deploy_vercel(site_dir=site_dir, project=project, state_path=state_path, latest_week=latest)
        email_info = send_email(target, live_url=pub["url"], reports_dir=reports, state_path=state_path)
        _update_state(state_path, emailed_week=week)
        return {
            "status": "published",
            "week": week,
            "job_id": job_id,
            "files": len(files),
            "url": pub["url"],
            "recipients": email_info["recipients"],
        }
