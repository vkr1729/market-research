"""Tests for public static rendering, Vercel deployment, and SMTP email delivery."""

import fcntl
import hashlib
import json
import os
import shutil
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import pytest
import requests

from market_research import jobs, publish, render

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "src" / "market_research" / "templates"


def test_render_public_site_strips_local_controls_and_includes_scorecard(tmp_path, sample_w48):
    reports = tmp_path / "reports"
    w48 = reports / "2026-W48"
    shutil.copytree(sample_w48, w48)
    # Seed non-public files/dirs that must never leak into the Vercel bundle
    (reports / "pulse" / "2026-12-01").mkdir(parents=True)
    (reports / "pulse" / "2026-12-01" / "pulse.html").write_text("<html>pulse</html>")
    (reports / ".jobs").mkdir(parents=True)
    (reports / ".jobs" / "job1.json").write_text("{}")
    (reports / "forecasts.html").write_text("<html><a href='index.html'>Archive</a>scorecard</html>")

    render.render_week(w48, TEMPLATES, ROOT / "content" / "playbook.md")
    local_html = (w48 / "dashboard.html").read_text()
    assert 'id="refresh"' in local_html
    assert "window.MR_LOCAL" in local_html
    assert "Refresh with Agy" in local_html

    out_dir = tmp_path / "site"
    written, latest = render.render_public_site(reports, TEMPLATES, out_dir, ROOT / "content" / "playbook.md")
    assert latest == "2026-W48"
    assert len(written) == 7

    rel_paths = {p.relative_to(out_dir).as_posix() for p in out_dir.rglob("*") if p.is_file()}
    assert rel_paths == {
        "2026-W48/dashboard.html",
        "2026-W48/history.html",
        "2026-W48/regime.html",
        "index.html",
        "robots.txt",
        "status.json",
        "vercel.json",
    }

    pub_html = (out_dir / "2026-W48" / "dashboard.html").read_text()
    for forbidden in ('id="refresh"', 'id="pulse-banner"', 'id="forecasts"', "Your watchlist", "../forecasts.html", "window.MR_LOCAL", "Refresh with", "Mid-week pulse", "/api/refresh"):
        assert forbidden not in pub_html, forbidden
    for required in ('href="../index.html"', 'href="regime.html"', "Archive"):
        assert required in pub_html, required

    vcfg = json.loads((out_dir / "vercel.json").read_text())
    assert vcfg["redirects"] == [{"source": "/", "destination": "/2026-W48/dashboard.html", "permanent": False}]


class _FakeResp:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload or {}
        self.ok = 200 <= status_code < 400

    def raise_for_status(self):
        if not self.ok:
            resp = requests.Response()
            resp.status_code = self.status_code
            raise requests.HTTPError(f"HTTP {self.status_code}", response=resp)

    def json(self):
        return self._payload


def test_deploy_vercel_uploads_clears_sso_and_writes_state(tmp_path, monkeypatch):
    site = tmp_path / "site"
    (site / "2026-W49").mkdir(parents=True)
    (site / "2026-W49" / "dashboard.html").write_text("<html>ok</html>")
    (site / "index.html").write_text("<html>idx</html>")

    monkeypatch.setenv("VERCEL_TOKEN", "secret-vercel-token")
    monkeypatch.delenv("VERCEL_TEAM_ID", raising=False)
    monkeypatch.setattr(publish.time, "sleep", lambda _s: None)

    calls = []
    poll_count = {"n": 0}

    class _FakeSession:
        def __init__(self):
            self.headers = {}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, params=None, headers=None, data=None, json=None, timeout=None):
            calls.append(("POST", url, headers, data, json))
            if url.endswith("/v2/files"):
                return _FakeResp(200, {"uploaded": True})
            if url.endswith("/v13/deployments"):
                return _FakeResp(200, {
                    "id": "dpl_123",
                    "projectId": "prj_123",
                    "url": "weekly-market-dashboard-abc.vercel.app",
                    "alias": ["weekly-market-dashboard.vercel.app"],
                    "readyState": "BUILDING",
                })
            raise AssertionError(url)

        def get(self, url, params=None, timeout=None):
            calls.append(("GET", url))
            if "/v9/projects/" in url:
                return _FakeResp(200, {"id": "prj_123", "ssoProtection": {"deploymentType": "all"}})
            if "/v13/deployments/" in url:
                poll_count["n"] += 1
                return _FakeResp(200, {
                    "id": "dpl_123",
                    "projectId": "prj_123",
                    "url": "weekly-market-dashboard-abc.vercel.app",
                    "alias": ["weekly-market-dashboard.vercel.app"],
                    "readyState": "READY",
                })
            raise AssertionError(url)

        def patch(self, url, params=None, json=None, timeout=None):
            calls.append(("PATCH", url, json))
            return _FakeResp(200, {"id": "prj_123", "ssoProtection": None})

    monkeypatch.setattr(publish.requests, "Session", _FakeSession)

    state_file = tmp_path / "publish.json"
    state = publish.deploy_vercel(site, project="weekly-market-dashboard", state_path=state_file, latest_week="2026-W49", env_file=None)

    assert state["url"] == "https://weekly-market-dashboard.vercel.app"
    assert state["sso_protection_cleared"] is True
    assert state["ready_state"] == "READY"
    assert poll_count["n"] == 1
    assert "secret-vercel-token" not in state_file.read_text()

    uploaded = [c for c in calls if c[0] == "POST" and c[1].endswith("/v2/files")]
    assert len(uploaded) == 2
    expected_sha = hashlib.sha1(b"<html>idx</html>").hexdigest()
    assert any(c[2]["x-vercel-digest"] == expected_sha for c in uploaded)
    assert any(c[0] == "PATCH" and c[2] == {"ssoProtection": None} for c in calls)


def test_deploy_vercel_missing_token_raises(tmp_path, monkeypatch):
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text("<html></html>")
    monkeypatch.delenv("VERCEL_TOKEN", raising=False)
    with pytest.raises(RuntimeError, match="VERCEL_TOKEN"):
        publish.deploy_vercel(site, env_file=None)


def test_deploy_vercel_blocks_symlinks_quotes_project_and_gates_sso(tmp_path, monkeypatch):
    site = tmp_path / "site"
    site.mkdir()
    secret = tmp_path / "secret.txt"
    secret.write_text("leak")
    os.symlink(secret, site / "index.html")
    monkeypatch.setenv("VERCEL_TOKEN", "tok")
    with pytest.raises(ValueError, match="symlink"):
        publish.deploy_vercel(site, env_file=None)

    (site / "index.html").unlink()
    (site / "index.html").write_text("<html>ok</html>")
    calls = []

    class _Sess:
        def __init__(self):
            self.headers = {}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, **kw):
            calls.append(("POST", url))
            if url.endswith("/v2/files"):
                return _FakeResp(200, {"uploaded": True})
            return _FakeResp(200, {"id": "dpl/1", "projectId": "prj/custom", "url": "x.vercel.app", "readyState": "READY"})

        def get(self, url, **kw):
            calls.append(("GET", url))
            return _FakeResp(200, {"ssoProtection": {"deploymentType": "all"}})

        def patch(self, url, **kw):
            calls.append(("PATCH", url))
            return _FakeResp(200, {})

    monkeypatch.setattr(publish.requests, "Session", _Sess)
    st = publish.deploy_vercel(site, project="custom-proj", state_path=tmp_path / "st.json", env_file=None)
    assert st["sso_protection_cleared"] is False
    assert not any(c[0] == "PATCH" for c in calls)


def test_build_email_bodies_rejects_unsafe_live_url_and_sanitizes_html():
    snap = {"asof": "2026-11-27", "regime": {"label": "Mixed", "score": 0}, "instruments": []}
    nar = "## Thesis\nHello <script>alert(1)</script> [click](javascript:alert(2))\n"
    plain, html_body = publish._build_email_bodies("2026-W48", snap, nar, "javascript:alert(3)")
    assert "javascript:" not in html_body and "<script>" not in html_body
    assert "javascript:alert(3)" not in plain


def test_send_email_ssl_port_465_and_timeouts(tmp_path, monkeypatch, sample_w48):
    reports = tmp_path / "reports"
    shutil.copytree(sample_w48, reports / "2026-W48")
    monkeypatch.setenv("SMTP_SERVER", "smtp.example.com")
    monkeypatch.setenv("SMTP_PORT", "465")
    monkeypatch.setenv("SMTP_USERNAME", "u")
    monkeypatch.setenv("SMTP_PASSWORD", "p")
    monkeypatch.setenv("SENDER_EMAIL", "u@example.com")
    monkeypatch.setenv("RECIPIENT_EMAIL", "r@example.com")

    used_ssl = []

    class _FakeSSL:
        def __init__(self, host, port, timeout=None, context=None):
            used_ssl.append((host, port, timeout))

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def login(self, u, p):
            pass

        def send_message(self, msg):
            pass

    monkeypatch.setattr(publish.smtplib, "SMTP_SSL", _FakeSSL)
    publish.send_email(pd.Timestamp("2026-11-27"), reports_dir=reports, env_file=None)
    assert used_ssl == [("smtp.example.com", 465, 30)]

    # wait_for_network timeout
    monkeypatch.setattr(publish.socket, "create_connection", lambda *a, **kw: (_ for _ in ()).throw(OSError("down")))
    assert publish.wait_for_network(timeout_s=0, interval_s=0) is False

    # deploy_vercel timeout
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text("<html></html>")
    monkeypatch.setenv("VERCEL_TOKEN", "tok")
    monkeypatch.setattr(publish.time, "sleep", lambda _s: None)

    class _PollSession:
        def __init__(self):
            self.headers = {}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, **kw):
            if url.endswith("/v2/files"):
                return _FakeResp(200, {})
            return _FakeResp(200, {"id": "d1", "projectId": "p1", "url": "x.vercel.app", "readyState": "BUILDING"})

        def get(self, url, **kw):
            return _FakeResp(200, {"id": "d1", "readyState": "BUILDING"})

    monkeypatch.setattr(publish.requests, "Session", _PollSession)
    with pytest.raises(TimeoutError, match="Timed out"):
        publish.deploy_vercel(site, project="custom", timeout_s=0, env_file=None)


def test_send_email_formats_summary_and_sends_smtp(tmp_path, monkeypatch, sample_w48):
    reports = tmp_path / "reports"
    shutil.copytree(sample_w48, reports / "2026-W48")

    monkeypatch.setenv("SMTP_SERVER", "smtp.example.com")
    monkeypatch.setenv("SMTP_PORT", "587")
    monkeypatch.setenv("SMTP_USERNAME", "sender@example.com")
    monkeypatch.setenv("SMTP_PASSWORD", "app-pass")
    monkeypatch.setenv("SENDER_EMAIL", "sender@example.com")
    monkeypatch.setenv("RECIPIENT_EMAIL", "reader@example.com")

    sent = []

    class _FakeSMTP:
        def __init__(self, host, port, timeout=None):
            sent.append(("init", host, port))

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def ehlo(self):
            sent.append(("ehlo",))

        def starttls(self, context=None):
            sent.append(("starttls",))

        def login(self, user, pwd):
            sent.append(("login", user))

        def send_message(self, msg):
            sent.append(("send", msg))

    monkeypatch.setattr(publish.smtplib, "SMTP", _FakeSMTP)

    res = publish.send_email(
        pd.Timestamp("2026-11-27"),
        live_url="https://weekly-market-dashboard.vercel.app",
        reports_dir=reports,
        env_file=None,
    )
    assert res["week"] == "2026-W48"
    assert res["recipients"] == ["reader@example.com"]
    assert ("starttls",) in sent
    assert ("login", "sender@example.com") in sent

    msg = next(item[1] for item in sent if item[0] == "send")
    assert "2026-W48" in msg["Subject"]
    plain = msg.get_body(preferencelist=("plain",)).get_content()
    html_part = msg.get_body(preferencelist=("html",)).get_content()
    assert "https://weekly-market-dashboard.vercel.app/2026-W48/dashboard.html" in plain
    assert "forecasts.html" not in html_part
    assert "forecasts.html" not in plain
    assert "not investment advice" in html_part


def test_send_email_missing_env_raises(tmp_path, monkeypatch):
    monkeypatch.delenv("SMTP_PASSWORD", raising=False)
    monkeypatch.delenv("SMTP_SERVER", raising=False)
    with pytest.raises(RuntimeError, match="SMTP_SERVER"):
        publish.send_email(pd.Timestamp("2026-11-27"), reports_dir=tmp_path, env_file=None)


def test_auto_weekly_skips_before_saturday_noon_sgt(tmp_path, monkeypatch):
    called = []
    monkeypatch.setattr(publish, "wait_for_network", lambda *a, **kw: called.append("net") or True)
    monkeypatch.setattr(jobs, "is_busy", lambda: False)
    monkeypatch.setattr(jobs, "create_weekly_job", lambda **kw: called.append("job") or {"id": "j1"})

    reports = tmp_path / "reports"
    reports.mkdir()
    res = publish.auto_weekly(
        asof=pd.Timestamp("2026-12-04"),
        now_sgt=datetime(2026, 12, 5, 11, 30, tzinfo=ZoneInfo("Asia/Singapore")),
        reports_dir=reports,
        site_dir=tmp_path / "site",
        state_path=tmp_path / "publish.json",
    )
    assert res["status"] == "skipped"
    assert "before scheduled window" in res["reason"]
    assert called == []


def test_auto_weekly_skips_when_already_published(tmp_path, monkeypatch):
    called = []
    monkeypatch.setattr(publish, "wait_for_network", lambda *a, **kw: called.append("net") or True)
    monkeypatch.setattr(jobs, "is_busy", lambda: False)
    monkeypatch.setattr(jobs, "create_weekly_job", lambda **kw: called.append("job") or {"id": "j1"})

    reports = tmp_path / "reports"
    (reports / "2026-W49").mkdir(parents=True)
    (reports / "2026-W49" / "narrative.md").write_text("# Story")
    state = tmp_path / "publish.json"
    state.write_text(json.dumps({"latest_week": "2026-W49", "emailed_week": "2026-W49", "url": "https://example.vercel.app"}))

    res = publish.auto_weekly(
        asof=pd.Timestamp("2026-12-04"),
        now_sgt=datetime(2026, 12, 5, 12, 5, tzinfo=ZoneInfo("Asia/Singapore")),
        reports_dir=reports,
        site_dir=tmp_path / "site",
        state_path=state,
    )
    assert res == {
        "status": "skipped",
        "reason": "already refreshed and published",
        "week": "2026-W49",
        "url": "https://example.vercel.app",
    }
    assert called == []


def test_auto_weekly_skips_when_lock_held_or_job_busy(tmp_path, monkeypatch):
    lock_file = tmp_path / "auto-weekly.lock"
    with open(lock_file, "a+") as holder:
        fcntl.flock(holder.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        res_locked = publish.auto_weekly(
            asof=pd.Timestamp("2026-12-04"),
            force=True,
            reports_dir=tmp_path / "reports",
            site_dir=tmp_path / "site",
            state_path=tmp_path / "publish.json",
            lock_path=lock_file,
        )
    assert res_locked == {"status": "skipped", "reason": "lock held", "week": "2026-W49"}

    monkeypatch.setattr(jobs, "is_busy", lambda: True)
    res_busy = publish.auto_weekly(
        asof=pd.Timestamp("2026-12-04"),
        force=True,
        reports_dir=tmp_path / "reports",
        site_dir=tmp_path / "site",
        state_path=tmp_path / "publish.json",
        lock_path=lock_file,
    )
    assert res_busy == {"status": "skipped", "reason": "refresh job busy", "week": "2026-W49"}


def test_auto_weekly_stops_before_publish_and_email_on_job_failure(tmp_path, monkeypatch):
    called = []
    monkeypatch.setattr(jobs, "is_busy", lambda: False)
    monkeypatch.setattr(publish, "wait_for_network", lambda *a, **kw: True)
    monkeypatch.setattr(publish, "wait_for_fresh_closes", lambda asof: None)
    monkeypatch.setattr(jobs, "create_weekly_job", lambda **kw: {"id": "job-fail"})
    monkeypatch.setattr(jobs, "run", lambda jid: called.append(("run", jid)))
    monkeypatch.setattr(jobs, "read_status", lambda jid: {"id": jid, "state": "failed", "error": "agent timed out"})
    monkeypatch.setattr(publish, "build_site", lambda **kw: called.append("build") or ([], "2026-W49"))
    monkeypatch.setattr(publish, "deploy_vercel", lambda **kw: called.append("deploy") or {"url": "https://x"})
    monkeypatch.setattr(publish, "send_email", lambda *a, **kw: called.append("email") or {})

    with pytest.raises(RuntimeError, match="agent timed out"):
        publish.auto_weekly(
            asof=pd.Timestamp("2026-12-04"),
            now_sgt=datetime(2026, 12, 5, 12, 15, tzinfo=ZoneInfo("Asia/Singapore")),
            reports_dir=tmp_path / "reports",
            site_dir=tmp_path / "site",
            state_path=tmp_path / "publish.json",
        )
    assert called == [("run", "job-fail")]


def test_auto_weekly_happy_path_force_runs_job_publishes_and_emails(tmp_path, monkeypatch):
    called = []
    monkeypatch.setattr(jobs, "is_busy", lambda: False)
    monkeypatch.setattr(publish, "wait_for_network", lambda *a, **kw: called.append("net") or True)
    monkeypatch.setattr(publish, "wait_for_fresh_closes", lambda asof: called.append(("fresh", str(asof.date()))))
    monkeypatch.setattr(jobs, "create_weekly_job", lambda **kw: called.append(("create", kw["agent"], kw["confirm_rebuild"])) or {"id": "job-ok"})
    monkeypatch.setattr(jobs, "run", lambda jid: called.append(("run", jid)))
    monkeypatch.setattr(jobs, "read_status", lambda jid: {"id": jid, "state": "done"})
    monkeypatch.setattr(publish, "build_site", lambda **kw: called.append(("build", kw["out_dir"])) or ([Path("a"), Path("b")], "2026-W49"))
    monkeypatch.setattr(publish, "deploy_vercel", lambda **kw: called.append(("deploy", kw["latest_week"])) or {"url": "https://weekly-market-dashboard.vercel.app"})
    monkeypatch.setattr(publish, "send_email", lambda asof, **kw: called.append(("email", kw["live_url"])) or {"recipients": ["user@example.com"]})

    site_dir = tmp_path / "site"
    res = publish.auto_weekly(
        asof=pd.Timestamp("2026-12-04"),
        force=True,
        now_sgt=datetime(2026, 12, 5, 8, 0, tzinfo=ZoneInfo("Asia/Singapore")),
        reports_dir=tmp_path / "reports",
        site_dir=site_dir,
        state_path=tmp_path / "publish.json",
    )
    assert res == {
        "status": "published",
        "week": "2026-W49",
        "job_id": "job-ok",
        "files": 2,
        "url": "https://weekly-market-dashboard.vercel.app",
        "recipients": ["user@example.com"],
    }
    assert called == [
        "net",
        ("fresh", "2026-12-04"),
        ("create", "agy", True),
        ("run", "job-ok"),
        ("build", site_dir),
        ("deploy", "2026-W49"),
        ("email", "https://weekly-market-dashboard.vercel.app"),
    ]


def _universe(tmp_path):
    path = tmp_path / "universe.toml"
    rows = [("spx", "^GSPC", "equities_us"), ("spy", "SPY", "breadth"), ("gld", "GLD", "metals"),
            ("xlk", "XLK", "sectors"), ("dead", "DEAD", "sectors"), ("gold", "GC=F", "metals")]
    path.write_text("[groups]\n" + "".join(
        f'[[instrument]]\nkey = "{k}"\nlabel = "{k}"\nsymbol = "{sym}"\nsource = "yf"\ngroup = "{g}"\nunit = "price"\n'
        for k, sym, g in rows))
    return path


def _closes(last: dict[str, str]) -> pd.DataFrame:
    idx = pd.bdate_range("2026-11-25", "2026-12-11")
    return pd.DataFrame({k: [1.0 if d <= pd.Timestamp(v) else float("nan") for d in idx] for k, v in last.items()},
                        index=idx)


def test_lagged_us_closes_flags_missing_last_bar_only(tmp_path, monkeypatch):
    asof = pd.Timestamp("2026-12-11")
    seen = {}
    frame = _closes({"spx": "2026-12-11", "spy": "2026-12-10", "gld": "2026-12-10",
                     "xlk": "2026-12-11", "dead": "2026-11-27"})
    monkeypatch.setattr(publish.sources, "fetch_yahoo",
                        lambda insts, start, end: seen.setdefault("keys", [i.key for i in insts]) and frame)
    assert publish.lagged_us_closes(asof, universe=_universe(tmp_path)) == ["SPY", "GLD"]
    assert "gold" not in seen["keys"]  # non-US futures aren't checked


def test_lagged_us_closes_empty_when_index_has_no_session(tmp_path, monkeypatch):
    idx = pd.bdate_range("2026-12-15", "2026-12-24")
    frame = pd.DataFrame({k: 1.0 for k in ("spx", "spy", "gld", "xlk", "dead")}, index=idx)
    monkeypatch.setattr(publish.sources, "fetch_yahoo", lambda *a: frame)
    assert publish.lagged_us_closes(pd.Timestamp("2026-12-25"), universe=_universe(tmp_path)) == []


def test_wait_for_fresh_closes_retries_then_passes(monkeypatch):
    answers = iter([["SPY", "GLD"], ["SPY"], []])
    sleeps = []
    monkeypatch.setattr(publish, "lagged_us_closes", lambda asof: next(answers))
    monkeypatch.setattr(publish.time, "sleep", sleeps.append)
    publish.wait_for_fresh_closes(pd.Timestamp("2026-12-11"), checks=4, wait_s=60)
    assert sleeps == [60, 60]


def test_wait_for_fresh_closes_raises_after_last_check(monkeypatch):
    sleeps = []
    monkeypatch.setattr(publish, "lagged_us_closes", lambda asof: ["SPY"])
    monkeypatch.setattr(publish.time, "sleep", sleeps.append)
    with pytest.raises(RuntimeError, match="still missing on Yahoo after 3 checks"):
        publish.wait_for_fresh_closes(pd.Timestamp("2026-12-11"), checks=3, wait_s=5)
    assert sleeps == [5, 5]


def test_wait_for_fresh_closes_proceeds_when_precheck_errors(monkeypatch):
    def boom(asof):
        raise ConnectionError("yahoo down")
    monkeypatch.setattr(publish, "lagged_us_closes", boom)
    publish.wait_for_fresh_closes(pd.Timestamp("2026-12-11"), checks=2, wait_s=0)


def test_auto_weekly_publishes_nothing_while_closes_lagged(tmp_path, monkeypatch):
    called = []
    monkeypatch.setattr(jobs, "is_busy", lambda: False)
    monkeypatch.setattr(publish, "wait_for_network", lambda *a, **kw: True)
    monkeypatch.setattr(publish, "lagged_us_closes", lambda asof: ["SPY"])
    monkeypatch.setattr(publish.time, "sleep", lambda s: None)
    monkeypatch.setattr(jobs, "create_weekly_job", lambda **kw: called.append("job") or {"id": "j"})
    with pytest.raises(RuntimeError, match="nothing refreshed or published"):
        publish.auto_weekly(asof=pd.Timestamp("2026-12-11"), force=True, reports_dir=tmp_path / "reports",
                            site_dir=tmp_path / "site", state_path=tmp_path / "publish.json")
    assert called == []


def test_wait_for_fresh_closes_keeps_holding_when_recheck_errors_after_lag(monkeypatch):
    results = iter([["SPY"], ConnectionError("yahoo down")])

    def lagged(asof):
        r = next(results)
        if isinstance(r, Exception):
            raise r
        return r
    monkeypatch.setattr(publish, "lagged_us_closes", lagged)
    monkeypatch.setattr(publish.time, "sleep", lambda s: None)
    with pytest.raises(RuntimeError, match="still missing on Yahoo after 2 checks"):
        publish.wait_for_fresh_closes(pd.Timestamp("2026-12-11"), checks=2, wait_s=0)


def test_published_video_corrupt_invalid_and_private_guards(tmp_path, monkeypatch, caplog, sample_w48):
    reports = tmp_path / "reports"
    w48 = reports / "2026-W48"
    shutil.copytree(sample_w48, w48)
    vdir = w48 / "video"
    vdir.mkdir()
    (vdir / "video_thumb.jpg").write_bytes(b"\xff\xd8\xff\xe0" + b"0" * 128)
    pub_json = vdir / "published.json"

    monkeypatch.setenv("SMTP_SERVER", "smtp.example.com")
    monkeypatch.setenv("SMTP_PORT", "587")
    monkeypatch.setenv("SMTP_USERNAME", "sender@example.com")
    monkeypatch.setenv("SMTP_PASSWORD", "app-pass")
    monkeypatch.setenv("SENDER_EMAIL", "sender@example.com")
    monkeypatch.setenv("RECIPIENT_EMAIL", "reader@example.com")

    sent = []

    class _FakeSMTP:
        def __init__(self, host, port, timeout=None):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def ehlo(self):
            pass

        def starttls(self, context=None):
            pass

        def login(self, user, pwd):
            pass

        def send_message(self, msg):
            sent.append(msg)

    monkeypatch.setattr(publish.smtplib, "SMTP", _FakeSMTP)

    cases = [
        "{bad json",
        json.dumps(["not-a-dict"]),
        json.dumps({"video_id": "bad!", "title": "Bad ID", "privacy_actual": "unlisted"}),
        json.dumps({"video_id": "dQw4w9WgXcQ", "title": "Locked", "privacy_actual": "private"}),
    ]
    for idx, payload in enumerate(cases):
        caplog.clear()
        pub_json.write_text(payload, encoding="utf-8")
        assert render.load_published_video(w48) is None
        assert caplog.records

        render.render_week(w48, TEMPLATES, ROOT / "content" / "playbook.md")
        assert 'id="video-briefing"' not in (w48 / "dashboard.html").read_text()

        out_dir = tmp_path / f"site_{idx}"
        render.render_public_site(reports, TEMPLATES, out_dir, ROOT / "content" / "playbook.md")
        assert not (out_dir / "2026-W48" / "video_thumb.jpg").exists()
        assert 'id="video-briefing"' not in (out_dir / "2026-W48" / "dashboard.html").read_text()

        publish.send_email(
            pd.Timestamp("2026-11-27"),
            live_url="https://weekly-market-dashboard.vercel.app",
            reports_dir=reports,
            env_file=None,
        )
        msg = sent[-1]
        html_part = msg.get_body(preferencelist=("html",)).get_content()
        plain_part = msg.get_body(preferencelist=("plain",)).get_content()
        assert "video_thumb.jpg" not in html_part
        assert "youtube.com/watch" not in plain_part


def test_published_video_local_vs_public_thumb_copy_and_email_link(tmp_path, monkeypatch, sample_w48):
    reports = tmp_path / "reports"
    w48 = reports / "2026-W48"
    shutil.copytree(sample_w48, w48)
    vdir = w48 / "video"
    vdir.mkdir()
    (vdir / "published.json").write_text(json.dumps({
        "video_id": "dQw4w9WgXcQ",
        "title": "W48 Macro Briefing",
        "privacy_actual": "public",
    }), encoding="utf-8")
    thumb_bytes = b"\xff\xd8\xff\xe0" + b"x" * 256
    (vdir / "video_thumb.jpg").write_bytes(thumb_bytes)

    pv = render.load_published_video(w48)
    assert pv is not None
    assert pv["thumb_local_rel"] == "video/video_thumb.jpg"
    assert pv["thumb_public_rel"] == "video_thumb.jpg"

    render.render_week(w48, TEMPLATES, ROOT / "content" / "playbook.md")
    local_html = (w48 / "dashboard.html").read_text()
    assert 'src="video/video_thumb.jpg"' in local_html
    assert 'data-yt-title="W48 Macro Briefing"' in local_html
    assert "el.getAttribute('data-yt-title')" in local_html

    out_dir = tmp_path / "site"
    written, latest = render.render_public_site(reports, TEMPLATES, out_dir, ROOT / "content" / "playbook.md")
    assert latest == "2026-W48"
    copied_thumb = out_dir / "2026-W48" / "video_thumb.jpg"
    assert copied_thumb.exists()
    assert copied_thumb in written
    assert copied_thumb.read_bytes() == thumb_bytes
    pub_html = (out_dir / "2026-W48" / "dashboard.html").read_text()
    assert 'src="video_thumb.jpg"' in pub_html
    assert 'src="video/video_thumb.jpg"' not in pub_html

    monkeypatch.setenv("SMTP_SERVER", "smtp.example.com")
    monkeypatch.setenv("SMTP_PORT", "587")
    monkeypatch.setenv("SMTP_USERNAME", "sender@example.com")
    monkeypatch.setenv("SMTP_PASSWORD", "app-pass")
    monkeypatch.setenv("SENDER_EMAIL", "sender@example.com")
    monkeypatch.setenv("RECIPIENT_EMAIL", "reader@example.com")

    sent = []

    class _FakeSMTP:
        def __init__(self, host, port, timeout=None):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def ehlo(self):
            pass

        def starttls(self, context=None):
            pass

        def login(self, user, pwd):
            pass

        def send_message(self, msg):
            sent.append(msg)

    monkeypatch.setattr(publish.smtplib, "SMTP", _FakeSMTP)
    publish.send_email(
        pd.Timestamp("2026-11-27"),
        live_url="https://weekly-market-dashboard.vercel.app",
        reports_dir=reports,
        env_file=None,
    )
    msg = sent[-1]
    plain_part = msg.get_body(preferencelist=("plain",)).get_content()
    html_part = msg.get_body(preferencelist=("html",)).get_content()
    assert "https://www.youtube.com/watch?v=dQw4w9WgXcQ" in plain_part
    assert "https://weekly-market-dashboard.vercel.app/2026-W48/video_thumb.jpg" in html_part
    assert "https://www.youtube.com/watch?v=dQw4w9WgXcQ" in html_part

    # Oversized public thumbnail is not copied and not emitted as a broken link in public mode/email.
    (vdir / "video_thumb.jpg").write_bytes(b"0" * (render.PUBLIC_THUMB_MAX_BYTES + 1))
    out_big = tmp_path / "site_big"
    render.render_public_site(reports, TEMPLATES, out_big, ROOT / "content" / "playbook.md")
    assert not (out_big / "2026-W48" / "video_thumb.jpg").exists()
    assert 'src="video_thumb.jpg"' not in (out_big / "2026-W48" / "dashboard.html").read_text()
    publish.send_email(
        pd.Timestamp("2026-11-27"),
        live_url="https://weekly-market-dashboard.vercel.app",
        reports_dir=reports,
        env_file=None,
    )
    assert "video_thumb.jpg" not in sent[-1].get_body(preferencelist=("html",)).get_content()


def test_cli_video_assets_defaults_to_opening_horizon(tmp_path, monkeypatch):
    from market_research import cli
    from market_research.video import assets as vassets, config as vcfg, gcp

    seen_themes = []
    monkeypatch.setattr(cli, "ROOT", tmp_path)
    monkeypatch.setattr(cli, "REPORTS", tmp_path / "reports")
    monkeypatch.setattr(gcp, "VertexClientPool", lambda _cfg, **_kw: object())
    monkeypatch.setattr(vassets, "ensure_veo_clip", lambda theme, *a, **kw: seen_themes.append(theme) or tmp_path / f"{theme}.mp4")
    monkeypatch.setattr(vcfg, "load_video_config", lambda: vcfg.VideoConfig(
        models=vcfg.ModelsConfig(), voices=vcfg.VoicesConfig(), episode=vcfg.EpisodeConfig(),
        cache=vcfg.CacheConfig(), youtube=vcfg.YouTubeConfig(), gcp_profiles=(),
    ))

    with pytest.raises(SystemExit) as exc:
        cli.main(["video-assets", "--asof", "2026-11-27"])
    assert exc.value.code == 0
    assert seen_themes == ["opening_horizon"]

    seen_themes.clear()
    with pytest.raises(SystemExit) as exc:
        cli.main(["video-assets", "--asof", "2026-11-27", "--themes", "opening_horizon", "closing_desk"])
    assert exc.value.code == 0
    assert seen_themes == ["opening_horizon", "closing_desk"]


def test_cli_video_build_end_to_end_and_flags(tmp_path, monkeypatch, capsys):
    from market_research import cli
    from market_research.video import align as valign, audio_mix, bundle as vbundle, config as vcfg, script_check, storyboard_check, tts as vtts

    reports = tmp_path / "reports"
    w48 = reports / "2026-W48"
    (w48 / "desks").mkdir(parents=True)
    (w48 / "desks" / "liquidity.json").write_text(json.dumps(_minimal_desk_json("2026-W48")), encoding="utf-8")
    vdir = w48 / "video" / "desks" / "liquidity"
    vdir.mkdir(parents=True)
    (w48 / "snapshot.json").write_text("{}")
    (vdir / "storyboard.json").write_text(json.dumps({
        "schema_version": "4.0", "desk_id": "liquidity", "week": "2026-W48", "scenes": [],
    }))
    (vdir / "tts_manifest.json").write_text(json.dumps({"turns": []}))
    (vdir / "words.json").write_text("[]")
    (tmp_path / "video" / "public" / "veo").mkdir(parents=True)
    (tmp_path / "video" / "public" / "veo" / "opening_horizon.mp4").write_bytes(b"veo")
    (tmp_path / "video" / "public" / "veo" / ".hidden.mp4").write_bytes(b"tmp")
    (tmp_path / "video" / "public" / "backdrops").mkdir(parents=True)
    (tmp_path / "video" / "public" / "backdrops" / "backdrop_rates_macro.jpg").write_bytes(b"jpg")

    monkeypatch.setattr(cli, "ROOT", tmp_path)
    monkeypatch.setattr(cli, "REPORTS", reports)
    monkeypatch.setattr(vcfg, "load_video_config", lambda: vcfg.VideoConfig(
        models=vcfg.ModelsConfig(), voices=vcfg.VoicesConfig(), episode=vcfg.EpisodeConfig(fps=24),
        cache=vcfg.CacheConfig(), youtube=vcfg.YouTubeConfig(), gcp_profiles=(),
    ))
    monkeypatch.setattr(script_check, "check_desk_json_compliance", lambda *a, **kw: [])
    monkeypatch.setattr(script_check, "compile_desk_script", lambda *a, **kw: {
        "acts": [{"act": 1, "beats": [{"beat_id": "a1_b1", "layout": "D", "veo_theme": "opening_horizon"}]}],
    })
    monkeypatch.setattr(script_check, "validate_script", lambda *a, **kw: ([], []))
    monkeypatch.setattr(storyboard_check, "check_storyboard_file", lambda *a, **kw: ([], []))
    tts_calls = []
    monkeypatch.setattr(vtts, "synthesize_script_turns", lambda *a, **kw: tts_calls.append(1) or {"cache_hits": 0, "cache_misses": 1, "turns": []})
    whisper_flags = []
    monkeypatch.setattr(valign, "align_manifest", lambda m, d, c, use_whisper=True: whisper_flags.append(use_whisper) or {"duration_in_frames": 240})
    monkeypatch.setattr(vbundle, "build_desk_bundle", lambda *a, **kw: {"schema_version": "1.0", "week": "2026-W48"})
    monkeypatch.setattr(audio_mix, "build_final_mix", lambda t, d, **_kw: (d / "mix.wav").write_bytes(b"wav") and (d / "mix.wav"))

    run_cmds = []
    durations = {"raw_video.mp4": "10.00", "mix.wav": "10.02", "opening_horizon.mp4": "4.00"}

    def _fake_run(cmd, cwd=None, check=False, capture_output=False, text=False):
        run_cmds.append((cmd, cwd))
        if cmd[0] == "npx":
            out_rel = cmd[5]
            (cwd / out_rel).parent.mkdir(parents=True, exist_ok=True)
            (cwd / out_rel).write_bytes(b"mp4")
        elif cmd[0] == "ffprobe":
            name = Path(cmd[-1]).name
            return type("R", (), {"stdout": durations[name] + "\n"})()
        elif cmd[0] == "ffmpeg":
            Path(cmd[-1]).write_bytes(b"final")
        return type("R", (), {"stdout": ""})()

    monkeypatch.setattr(cli.subprocess, "run", _fake_run)

    # Legacy non-desk weekly Episode build is retired and fails closed.
    with pytest.raises(SystemExit) as exc_legacy:
        cli.main(["video-build", "--asof", "2026-11-27", "--skip-tts", "--no-whisper"])
    assert exc_legacy.value.code == 1
    assert "retired" in capsys.readouterr().out.lower()

    with pytest.raises(SystemExit) as exc:
        cli.main(["video-build", "--desk", "liquidity", "--asof", "2026-11-27", "--skip-tts", "--no-whisper"])
    assert exc.value.code == 0
    assert tts_calls == []
    assert whisper_flags == [False]
    assert (tmp_path / "video" / "public" / "episode" / "liquidity" / "episode_bundle.json").exists()
    props = json.loads((tmp_path / "video" / "out" / "desks" / "liquidity" / "props.json").read_text())
    assert props["totalFrames"] == 240
    assert props["bundle"]["week"] == "2026-W48"
    assert props["availableVeo"] == ["opening_horizon"]
    assert (vdir / "final.mp4").read_bytes() == b"final"
    remotion_cmd = next(c[0] for c in run_cmds if c[0][0] == "npx")
    assert remotion_cmd[4] == "DeskStoryboard"
    assert "--muted" in remotion_cmd and "--codec=h264" in remotion_cmd and "--crf=19" in remotion_cmd
    assert "--pixel-format=yuv420p" in remotion_cmd and "--color-space=bt709" in remotion_cmd
    ffmpeg_cmd = next(c[0] for c in run_cmds if c[0][0] == "ffmpeg")
    assert "-c:v" in ffmpeg_cmd and "copy" in ffmpeg_cmd and "aac" in ffmpeg_cmd and "+faststart" in ffmpeg_cmd
    assert "-f" in ffmpeg_cmd and ffmpeg_cmd[ffmpeg_cmd.index("-f") + 1] == "mp4"
    assert ffmpeg_cmd[-1].endswith(".final.tmp.mp4")

    # Duration mismatch fails closed without replacing final.mp4
    (vdir / "final.mp4").unlink()
    durations["mix.wav"] = "10.20"
    with pytest.raises(SystemExit) as exc:
        cli.main(["video-build", "--desk", "liquidity", "--asof", "2026-11-27", "--skip-tts", "--skip-render"])
    assert exc.value.code == 1
    assert "Duration mismatch" in capsys.readouterr().out
    assert not (vdir / "final.mp4").exists()

    # --audio-only stops after staging (no render/mux; ffprobe only probes Veo duration metadata)
    run_cmds.clear()
    with pytest.raises(SystemExit) as exc:
        cli.main(["video-build", "--desk", "liquidity", "--asof", "2026-11-27", "--skip-tts", "--audio-only"])
    assert exc.value.code == 0
    assert not any(c[0][0] in ("npx", "ffmpeg") for c in run_cmds)

    # --act 1 renders preview only (no mux)
    run_cmds.clear()
    with pytest.raises(SystemExit) as exc:
        cli.main(["video-build", "--desk", "liquidity", "--asof", "2026-11-27", "--skip-tts", "--act", "1"])
    assert exc.value.code == 0
    assert (tmp_path / "video" / "out" / "desks" / "liquidity" / "preview_act1.mp4").exists()
    assert not any(c[0][0] == "ffmpeg" for c in run_cmds)
    assert json.loads((tmp_path / "video" / "out" / "desks" / "liquidity" / "props.json").read_text())["onlyAct"] == "1"


def test_cli_video_publish_safety_flags_and_thumbnail_fallback(tmp_path, monkeypatch, capsys):
    from market_research import cli
    from market_research.video import config as vcfg, youtube

    reports = tmp_path / "reports"
    w48 = reports / "2026-W48"
    vdir = w48 / "video"
    vdir.mkdir(parents=True)
    (vdir / "video_script.json").write_text(json.dumps({"selected_title": "W48 Title"}))
    (vdir / "thumbnail.png").write_bytes(b"p" * (2 * 1024 * 1024 + 10))
    (vdir / "video_thumb.jpg").write_bytes(b"j" * 1024)

    monkeypatch.setattr(cli, "ROOT", tmp_path)
    monkeypatch.setattr(cli, "REPORTS", reports)
    monkeypatch.setattr(vcfg, "load_video_config", lambda: vcfg.VideoConfig(
        models=vcfg.ModelsConfig(), voices=vcfg.VoicesConfig(), episode=vcfg.EpisodeConfig(),
        cache=vcfg.CacheConfig(), youtube=vcfg.YouTubeConfig(default_privacy="private"), gcp_profiles=(),
    ))
    upload_calls = []
    deploy_calls = []
    monkeypatch.setattr(publish, "build_site", lambda: deploy_calls.append("build") or ([], "2026-W48"))
    monkeypatch.setattr(publish, "deploy_vercel", lambda *a, **kw: deploy_calls.append("deploy") or {"url": "https://x"})

    def _fake_upload(**kw):
        upload_calls.append(kw)
        if kw["dry_run"]:
            return {"dry_run": True, "privacy_requested": kw["privacy"]}
        return {"dry_run": False, "privacy_requested": kw["privacy"], "privacy_actual": "private", "video_id": "dQw4w9WgXcQ"}

    monkeypatch.setattr(youtube, "upload_episode", _fake_upload)

    # Without --approve, stays dry-run and preserves default_privacy='private' (never coerces to public!).
    with pytest.raises(SystemExit) as exc:
        cli.main(["video-publish", "--asof", "2026-11-27"])
    assert exc.value.code == 0
    assert upload_calls[-1]["dry_run"] is True
    assert upload_calls[-1]["privacy"] == "private"
    assert upload_calls[-1]["thumbnail_path"] == vdir / "video_thumb.jpg"
    assert deploy_calls == []

    # With --approve and missing final.mp4, fails closed.
    upload_calls.clear()
    with pytest.raises(SystemExit) as exc:
        cli.main(["video-publish", "--asof", "2026-11-27", "--approve"])
    assert exc.value.code == 1
    assert upload_calls == []

    # With final.mp4 present and privacy_actual == 'private', aborts Vercel deploy with Compliance Audit warning.
    (vdir / "final.mp4").write_bytes(b"mp4")
    with pytest.raises(SystemExit) as exc:
        cli.main(["video-publish", "--asof", "2026-11-27", "--approve", "--privacy", "public"])
    assert exc.value.code == 0
    assert upload_calls[-1]["dry_run"] is False
    assert upload_calls[-1]["privacy"] == "public"
    assert deploy_calls == []
    assert "Compliance Audit" in capsys.readouterr().out

    # --skip-deploy skips Vercel even when privacy_actual == 'unlisted'.
    monkeypatch.setattr(youtube, "upload_episode", lambda **kw: {
        "dry_run": False, "privacy_requested": kw["privacy"], "privacy_actual": "unlisted", "video_id": "dQw4w9WgXcQ",
    })
    with pytest.raises(SystemExit) as exc:
        cli.main(["video-publish", "--asof", "2026-11-27", "--approve", "--privacy", "unlisted", "--skip-deploy"])
    assert exc.value.code == 0
    assert deploy_calls == []


def test_cli_video_build_real_ffmpeg_mux_smoke(tmp_path, monkeypatch):
    import subprocess

    from market_research import cli
    from market_research.video import align as valign, audio_mix, bundle as vbundle, config as vcfg, script_check, storyboard_check

    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        pytest.skip("ffmpeg/ffprobe not installed")

    reports = tmp_path / "reports"
    w48 = reports / "2026-W48"
    (w48 / "desks").mkdir(parents=True)
    (w48 / "desks" / "liquidity.json").write_text(json.dumps(_minimal_desk_json("2026-W48")), encoding="utf-8")
    vdir = w48 / "video" / "desks" / "liquidity"
    vdir.mkdir(parents=True)
    raw_mp4 = tmp_path / "video" / "out" / "desks" / "liquidity" / "raw_video.mp4"
    raw_mp4.parent.mkdir(parents=True)
    mix_wav = vdir / "mix.wav"

    subprocess.run(
        [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "color=c=black:s=160x90:r=24:d=0.25",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-an", str(raw_mp4),
        ],
        check=True,
    )
    subprocess.run(
        [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo:d=0.25",
            "-c:a", "pcm_s16le", str(mix_wav),
        ],
        check=True,
    )

    (w48 / "snapshot.json").write_text("{}")
    (vdir / "storyboard.json").write_text(json.dumps({
        "schema_version": "4.0", "desk_id": "liquidity", "week": "2026-W48", "scenes": [],
    }))
    (vdir / "tts_manifest.json").write_text(json.dumps({"turns": []}))
    (vdir / "words.json").write_text("[]")

    monkeypatch.setattr(cli, "ROOT", tmp_path)
    monkeypatch.setattr(cli, "REPORTS", reports)
    monkeypatch.setattr(vcfg, "load_video_config", lambda: vcfg.VideoConfig(
        models=vcfg.ModelsConfig(), voices=vcfg.VoicesConfig(), episode=vcfg.EpisodeConfig(fps=24),
        cache=vcfg.CacheConfig(), youtube=vcfg.YouTubeConfig(), gcp_profiles=(),
    ))
    monkeypatch.setattr(script_check, "check_desk_json_compliance", lambda *a, **kw: [])
    monkeypatch.setattr(script_check, "compile_desk_script", lambda *a, **kw: {"acts": [{"act": 1, "beats": []}]})
    monkeypatch.setattr(script_check, "validate_script", lambda *a, **kw: ([], []))
    monkeypatch.setattr(storyboard_check, "check_storyboard_file", lambda *a, **kw: ([], []))
    monkeypatch.setattr(valign, "align_manifest", lambda *a, **kw: {"duration_in_frames": 6})
    monkeypatch.setattr(vbundle, "build_desk_bundle", lambda *a, **kw: {"schema_version": "1.0", "week": "2026-W48"})
    monkeypatch.setattr(audio_mix, "build_final_mix", lambda _t, _d, **_kw: mix_wav)

    with pytest.raises(SystemExit) as exc:
        cli.main(["video-build", "--desk", "liquidity", "--asof", "2026-11-27", "--skip-tts", "--skip-render", "--no-whisper"])
    assert exc.value.code == 0
    final_mp4 = vdir / "final.mp4"
    assert final_mp4.exists() and final_mp4.stat().st_size > 0
    assert not (vdir / ".final.tmp.mp4").exists()
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name", "-of", "json", str(final_mp4)],
        capture_output=True, text=True, check=True,
    )
    streams = {s["codec_type"]: s["codec_name"] for s in json.loads(probe.stdout)["streams"]}
    assert streams == {"video": "h264", "audio": "aac"}


def _minimal_desk_json(week: str = "2026-W48") -> dict:
    return {
        "schema_version": "1.0",
        "desk_id": "liquidity",
        "week": week,
        "mode": "active",
        "prev_week_continuity": "Score moved 0/4 -> +1/4.",
        "thesis_headline": "The Fed's Cash Floor Holds",
        "deck": "Short deck summarizing the funding window.",
        "thesis_pullquote": "Repo clears near the floor while dispersion ticks up.",
        "meta_badges": [
            {"label": "Score", "value": "+1/4", "as_of": week},
            {"label": "Curve", "value": "19 bp", "as_of": "2026-11-27", "is_prelim": True},
        ],
        "essay_paragraphs": [
            {"id": "p1", "text": "Opening paragraph explaining calm SRF readings.", "figure_refs": []},
            {"id": "p2", "text": "Second paragraph on reserve balances and repo.", "figure_refs": []},
            {"id": "p3", "text": "Third paragraph covering triggers and lags.", "figure_refs": []},
        ],
        "desk_schematic": {
            "schema_version": "1.0",
            "id": "liq_test_w48",
            "archetype": "plumbing_flow",
            "alt": "Simple plumbing diagram.",
            "aria_label": "Liquidity plumbing diagram",
            "caption": "Fed liabilities feed reserves.",
            "source_note": "NY Fed; H.4.1.",
            "grid": {"cols": 2, "rows": 1},
            "nodes": [
                {"id": "walcl", "shape": "reservoir", "label": "Fed Assets", "sublabel": "H.4.1", "tone": "teal", "column": 0, "row": 0},
                {"id": "reserves", "shape": "gauge", "label": "Bank Reserves", "sublabel": "Floor", "tone": "amber", "column": 1, "row": 0},
            ],
            "edges": [
                {"id": "e1", "from": "walcl", "to": "reserves", "label": "feeds", "polarity": "positive", "weight": 2, "routing": "orthogonal"},
            ],
        },
        "chart_refs": ["sofr_iorb", "reserves_gdp"],
        "flip_triggers": [{"label": "SOFR-IORB", "threshold_ref": "liquidity.signals[0].flip", "value": "> +5 bp"}],
        "sources": [
            {"name": "NY Fed", "url": "https://www.newyorkfed.org/markets/reference-rates", "as_of": "2026-11-27"},
            {"name": "Evil", "url": "javascript:alert(1)", "as_of": "2026-11-27"},
        ],
        "cited_values": [{"id": "s1", "value": "+1/4", "snapshot_path": "liquidity.score", "as_of": "2026-11-27"}],
        "video": {
            "selected_title": "Fed Cash Floor Holds | Liquidity · W48",
            "beats": [],
            "disclosure": {"educational_only": True, "synthetic_media": True, "spoken_line": "Educational market analysis only."},
        },
    }


def test_desk_edition_render_public_fonts_thumbs_and_unlisted_gate(tmp_path, caplog, sample_w48):
    reports = tmp_path / "reports"
    w48 = reports / "2026-W48"
    shutil.copytree(sample_w48, w48)
    (reports / "fonts").mkdir()
    (reports / "fonts" / "Lato-Regular.woff2").write_bytes(b"wOF2dummy")
    (w48 / "overview.json").write_text(json.dumps({
        "schema_version": "1.0",
        "week": "2026-W48",
        "headline": "Weekly summary",
        "summary_paragraph": "Markets moved steadily during W48 with calm funding.",
        "desk_cards": [{"desk_id": "liquidity", "mode": "active", "score_badge": "+1/4", "thesis_one_liner": "Cash floor holds"}],
    }), encoding="utf-8")
    (w48 / "desks").mkdir()
    (w48 / "desks" / "liquidity.json").write_text(json.dumps(_minimal_desk_json("2026-W48")), encoding="utf-8")
    (w48 / "desks" / "evil.json").write_text(json.dumps({"thesis_headline": "Must be ignored"}), encoding="utf-8")

    # Legacy weekly video stays unlisted-embeddable (embed_unlisted=True by default).
    legacy_vdir = w48 / "video"
    legacy_vdir.mkdir()
    (legacy_vdir / "published.json").write_text(json.dumps({
        "video_id": "dQw4w9WgXcQ", "title": "Legacy Weekly", "privacy_actual": "unlisted",
    }), encoding="utf-8")
    (legacy_vdir / "video_thumb.jpg").write_bytes(b"\xff\xd8\xff\xe0" + b"a" * 128)

    # Desk video starts unlisted.
    desk_vdir = legacy_vdir / "desks" / "liquidity"
    desk_vdir.mkdir(parents=True)
    desk_thumb_bytes = b"\xff\xd8\xff\xe0" + b"d" * 256
    (desk_vdir / "video_thumb.jpg").write_bytes(desk_thumb_bytes)
    (desk_vdir / "published.json").write_text(json.dumps({
        "video_id": "abc123DEF45", "title": "Desk Pilot", "privacy_actual": "unlisted",
    }), encoding="utf-8")

    assert render.load_published_video(w48) is not None
    assert render.load_published_video(w48, desk_id="liquidity", embed_unlisted=True) is not None
    assert render.load_published_video(w48, desk_id="liquidity", embed_unlisted=False) is None
    assert render.load_published_video(w48, desk_id="../etc", embed_unlisted=True) is None
    assert render.load_published_video(w48, desk_id="evil", embed_unlisted=True) is None

    # Local render keeps Unlisted Preview + local scorecard link.
    written_local = render.render_week(w48, TEMPLATES, ROOT / "content" / "playbook.md")
    assert (w48 / "liquidity.html") in written_local
    assert not (w48 / "evil.html").exists()
    local_desk = (w48 / "liquidity.html").read_text(encoding="utf-8")
    assert 'src="video/desks/liquidity/video_thumb.jpg"' in local_desk
    assert "Unlisted Preview" in local_desk
    assert "forecasts.html" not in local_desk
    assert 'id="yt-facade"' in local_desk

    # Public render gates unlisted desk AND weekly videos (L9), copies fonts, strips leaks.
    out_unlisted = tmp_path / "site_unlisted"
    written_pub, latest = render.render_public_site(reports, TEMPLATES, out_unlisted, ROOT / "content" / "playbook.md")
    assert latest == "2026-W48"
    assert (out_unlisted / "fonts" / "Lato-Regular.woff2").exists()
    assert not (out_unlisted / "2026-W48" / "video_thumb.jpg").exists()
    assert not (out_unlisted / "2026-W48" / "video_thumb_liquidity.jpg").exists()
    assert not (out_unlisted / "2026-W48" / "evil.html").exists()
    pub_desk = (out_unlisted / "2026-W48" / "liquidity.html").read_text(encoding="utf-8")
    for forbidden in (
        "forecasts.html", "MR_LOCAL", "#refresh", "mr-theme", "javascript:",
        'id="yt-facade"', "video_thumb_liquidity.jpg",
        'class="disclosure"', "Disclosure:", "not investment advice", "synthetic voice",
    ):
        assert forbidden not in pub_desk, forbidden
    above_fold, rest = pub_desk.split("<details", 1)
    details_block = rest.split("</details>", 1)[0]
    for hidden_above in ("+1/4", 'class="meta-badge"', 'class="continuity"', "Score moved 0/4"):
        assert hidden_above not in above_fold, hidden_above
    assert "Reference Tables &amp; Internal Score" in details_block
    assert "2026-11-27" in above_fold  # compact unique meta_badges[].as_of fallback date line
    assert "Cited Data Audit" not in pub_desk
    assert "Flip Triggers (Macro / Index / Spread Only)" not in pub_desk
    assert 'class="sources-section"' in pub_desk.split("</details>", 1)[1]
    assert "Edition:" in pub_desk and "Data through" in pub_desk
    assert "Generated " not in pub_desk
    assert "EXPLAINER SCHEMATIC" not in pub_desk
    for required in ("Video Briefing · Unpublished", "color-scheme", "liq_test_w48", "NY Fed", "#F8F9FA", "#2F5D50", "#A64632"):
        assert required in pub_desk, required
    assert "<svg" in pub_desk and "desk-schematic-svg--desktop" in pub_desk and "desk-schematic-svg--mobile" in pub_desk
    assert (out_unlisted / "fonts" / "Lato-Regular.woff2") in written_pub

    pub_dash = (out_unlisted / "2026-W48" / "dashboard.html").read_text(encoding="utf-8")
    for nav_tok in ('href="regime.html"', 'href="liquidity.html"', "Six Market Desks", 'id="charts"', 'id="chart-pack"'):
        assert nav_tok in pub_dash, nav_tok
    pub_regime = (out_unlisted / "2026-W48" / "regime.html").read_text(encoding="utf-8")
    assert "Eight-Signal Scorecard" in pub_regime and 'id="regime-charts"' in pub_regime

    # Flip desk video to public -> flattened video_thumb_liquidity.jpg copied & embedded.
    (desk_vdir / "published.json").write_text(json.dumps({
        "video_id": "abc123DEF45", "title": "Desk Pilot Public", "privacy_actual": "public",
    }), encoding="utf-8")
    out_pub = tmp_path / "site_public"
    written_pub2, _ = render.render_public_site(reports, TEMPLATES, out_pub, ROOT / "content" / "playbook.md")
    flat_thumb = out_pub / "2026-W48" / "video_thumb_liquidity.jpg"
    assert flat_thumb.exists() and flat_thumb in written_pub2
    assert flat_thumb.read_bytes() == desk_thumb_bytes
    pub_desk2 = (out_pub / "2026-W48" / "liquidity.html").read_text(encoding="utf-8")
    assert 'src="video_thumb_liquidity.jpg"' in pub_desk2
    assert "video/desks/liquidity/" not in pub_desk2
    assert 'id="yt-facade"' in pub_desk2

    # Oversized desk thumb is not copied and not emitted.
    (desk_vdir / "video_thumb.jpg").write_bytes(b"0" * (render.PUBLIC_THUMB_MAX_BYTES + 1))
    out_big = tmp_path / "site_big"
    render.render_public_site(reports, TEMPLATES, out_big, ROOT / "content" / "playbook.md")
    assert not (out_big / "2026-W48" / "video_thumb_liquidity.jpg").exists()
    assert 'src="video_thumb_liquidity.jpg"' not in (out_big / "2026-W48" / "liquidity.html").read_text(encoding="utf-8")

    # Corrupt, non-dict, bad video_id, and private desk published.json are rejected.
    (desk_vdir / "video_thumb.jpg").write_bytes(desk_thumb_bytes)
    for bad in (
        "{bad json",
        json.dumps(["not-dict"]),
        json.dumps({"video_id": "short", "privacy_actual": "public"}),
        json.dumps({"video_id": "abc123DEF45", "privacy_actual": "private"}),
    ):
        caplog.clear()
        (desk_vdir / "published.json").write_text(bad, encoding="utf-8")
        assert render.load_published_video(w48, desk_id="liquidity", embed_unlisted=False) is None
        assert caplog.records


def test_desk_v3_minimal_masthead_simple_flow_and_internal_score(tmp_path, sample_w48):
    from market_research import charts, schematic
    import plotly.graph_objects as go

    w48 = tmp_path / "reports" / "2026-W48"
    shutil.copytree(sample_w48, w48)
    snap = json.loads((w48 / "snapshot.json").read_text(encoding="utf-8"))
    snap["liquidity"] = {
        "score": 1,
        "max": 4,
        "label": "Balanced",
        "signals": [{"name": "Reserves/GDP", "reading": "9.06%", "status": "neutral", "flip": "< 8%", "why": "Above LCLoR"}],
        "history_8w": [],
        "series": {
            "sofr_iorb": {"dates": ["2026-11-20", "2026-11-27"], "values": [2.0, 4.0], "turns": [None, "turn"]},
            "srf": {"dates": ["2026-11-20", "2026-11-27"], "accepted_b": [1.0, 0.0], "turns": [None, None]},
            "reserves_gdp": {"dates": ["2026-11-20", "2026-11-27"], "values": [9.05, 9.06]},
        },
        "sofr_rates": {"series": {"dates": ["2026-11-20", "2026-11-27"], "sofr_disp_bp": [10.0, 15.0], "sofr_tgcr_bp": [4.0, 2.0]}},
    }
    (w48 / "snapshot.json").write_text(json.dumps(snap), encoding="utf-8")

    desk = _minimal_desk_json("2026-W48")
    desk["data_dates_line"] = "NY Fed Dec 23–24 · H.4.1 Dec 16"
    desk["cited_values"] = []
    desk["desk_schematic"] = {
        "schema_version": "1.0",
        "id": "liq_sf_w48",
        "archetype": "simple_flow",
        "alt": "Four-step liquidity flow.",
        "aria_label": "Liquidity flow diagram",
        "caption": "Mechanism and current readings.",
        "source_note": "NY Fed; H.4.1.",
        "grid": {"cols": 4, "rows": 1},
        "nodes": [
            {"id": "res", "label": "01 · Bank Reserves", "state": "normal", "mechanism": "Banks hold cash above the 8% scarce line.", "value_snapshot_key": "liquidity.series.reserves_gdp.values[1]", "value_format": "pct_2", "sublabel": "H.4.1 Dec 16 · Q3 GDP · 26w drift", "column": 0, "row": 0},
            {"id": "repo", "label": "02 · Repo Floor", "state": "drift", "mechanism": "Overnight repo clears near the Fed's floor (4.15%).", "value_snapshot_key": "liquidity.series.sofr_iorb.values[1]", "value_format": "bp_signed", "sublabel": "Dec 23 · 5d ex-turn med +2 bp", "column": 1, "row": 0},
            {"id": "tails", "label": "03 · Price Tails", "state": "deviation", "mechanism": "Most overnight trades cluster near the median.", "value_snapshot_key": "liquidity.sofr_rates.series.sofr_disp_bp[1]", "value_format": "bp", "sublabel": "p99−p1 · 73rd pct (clustered) · Dec 23", "column": 2, "row": 0},
            {"id": "srf", "label": "04 · Fed Backstop", "state": "normal", "mechanism": "Standing Repo offers cash at 4.25%.", "value_snapshot_key": "liquidity.series.srf.accepted_b[1]", "value_format": "b_usd", "sublabel": "Dec 24 · last draw $1.0B (Dec 18)", "column": 3, "row": 0},
        ],
        "edges": [
            {"id": "e1", "from": "res", "to": "repo", "polarity": "neutral", "weight": 2},
            {"id": "e2", "from": "repo", "to": "tails", "polarity": "neutral", "weight": 2},
            {"id": "e3", "from": "tails", "to": "srf", "polarity": "neutral", "weight": 2},
        ],
    }
    (w48 / "desks").mkdir()
    (w48 / "desks" / "liquidity.json").write_text(json.dumps(desk), encoding="utf-8")

    render.render_week(w48, TEMPLATES, ROOT / "content" / "playbook.md")
    html_out = (w48 / "liquidity.html").read_text(encoding="utf-8")
    above_fold, rest = html_out.split("<details", 1)
    details_block = rest.split("</details>", 1)[0]

    assert '<p class="data-dates">NY Fed Dec 23–24 · H.4.1 Dec 16</p>' in above_fold
    assert "+1/4" not in above_fold and "Liquidity Score" not in above_fold
    assert 'class="disclosure"' not in html_out and "not investment advice" not in html_out
    assert "Liquidity Score:" in details_block and "+1/4" in details_block
    assert "desk-schematic-svg--simple-flow" in html_out
    assert "max-width: 760px" in html_out and "prefers-reduced-motion: reduce" in html_out
    assert "liq_sf_w48_flow_0" in html_out and "liq_sf_w48_mob_flow_0" in html_out
    assert "● Normal" in html_out and "◐ Mild drift" in html_out and "▲ Deviation" in html_out
    for bound_val in ("9.06%", "+4 bp", "15 bp", "$0.00B"):
        assert bound_val in html_out, bound_val
    svg_block = html_out.split('class="desk-schematic-svg', 1)[1].split("</svg>", 1)[0]
    assert "#F6ECE9" in html_out and "<style>" not in svg_block
    svg_open = html_out.split("<svg ", 1)[1].split(">", 1)[0]
    assert "aria-labelledby=" in svg_open and "aria-label=" not in svg_open

    # simple_flow topology validation: rejects rows != 1 and non-linear edges; warns on edge.label.
    bad_rows = json.loads(json.dumps(desk["desk_schematic"]))
    bad_rows["grid"]["rows"] = 2
    errs, _ = schematic.validate(bad_rows, snap)
    assert any("grid.rows == 1" in e for e in errs)
    bad_edge = json.loads(json.dumps(desk["desk_schematic"]))
    bad_edge["edges"][0]["to"] = "tails"
    bad_edge["edges"][0]["label"] = "skip"
    errs, warns = schematic.validate(bad_edge, snap)
    assert any("linear nodes[i] -> nodes[i+1]" in e for e in errs)
    assert any("edge.label is not rendered" in w for w in warns)

    # Charts themed for desk pages emit only v3.1 sage/rust/muted/rule tokens (zero teal/gold/red rgba leaks).
    for fn in (charts.funding, charts.reserves_gdp):
        raw_fig = fn(snap["liquidity"])
        assert raw_fig is not None
        themed_json = charts.to_json(charts.apply_editorial_theme(raw_fig))
        for leak in ("#2E7A8C", "#B85935", "#0F5C6E", "#9E3E18", "#765410", "239,68,68", "217,119,6", "16,185,129"):
            assert leak not in themed_json, leak
        assert any(c in themed_json for c in ("#2F5D50", "#355C7D", "#3D4F44", "#A64632", "#9A6B2F", "#6B4C6E"))
        assert "166,70,50" in themed_json
    assert '"dash":"dash"' in charts.to_json(charts.apply_editorial_theme(charts.reserves_gdp(snap["liquidity"])))
    assert '"symbol":"circle-open"' in charts.to_json(charts.apply_editorial_theme(charts.funding(snap["liquidity"])))
    lbl_fig = go.Figure(go.Scatter(x=[1], y=[2], mode="text", text=["A"], textfont=dict(color="#60a5fa")))
    lbl_json = charts.to_json(charts.apply_editorial_theme(lbl_fig))
    assert "#60a5fa" not in lbl_json and "#355C7D" in lbl_json
    hm_fig = go.Figure(go.Heatmap(z=[[-1, 0, 1]], colorscale=[[0.0, "#dc2626"], [0.5, "#94a3b8"], [1.0, "#059669"]]))
    hm_json = json.loads(charts.to_json(charts.apply_editorial_theme(hm_fig)))
    assert hm_json["data"][0]["colorscale"] == [[0.0, "#A64632"], [0.5, "#E5E7EB"], [1.0, "#2F5D50"]]


def test_desk_v4_inline_svgs_gdp_quarter_and_sources_outside_details(tmp_path, sample_w48):
    from market_research import liquidity

    assert liquidity.format_gdp_quarter("2026-07-01") == "Q3 2026"
    assert liquidity.format_gdp_quarter("2026-01-01") == "Q1 2026"
    assert render.fmt_gdp_quarter("GDP 2026-07-01 lag") == "GDP Q3 2026 lag"
    assert render.fmt_gdp_quarter("on 2026-10-01 the turn cleared") == "on 2026-10-01 the turn cleared"
    assert render.fmt_gdp_quarter("2026-04-01 auction") == "2026-04-01 auction"

    w48 = tmp_path / "reports" / "2026-W48"
    shutil.copytree(sample_w48, w48)
    snap = json.loads((w48 / "snapshot.json").read_text(encoding="utf-8"))
    snap["asof"] = "2026-12-25"
    snap["generated_at"] = "2026-12-26 10:00 UTC"
    snap["liquidity"] = {
        "score": 1,
        "max": 4,
        "label": "Mixed / transitional",
        "signals": [{"name": "Reserves / GDP", "reading": "9.06% (GDP 2026-07-01)", "status": "neutral", "flip": "< 8%", "why": "Above 8%"}],
        "history_8w": [],
        "series": {
            "net_liquidity": {"dates": ["2026-12-09", "2026-12-16"], "values": [5.59, 5.49]},
            "curve_2s10s": {"dates": ["2026-12-09", "2026-12-16"], "values": [18.0, 19.0]},
        },
        "curve_regime": {"spread_bp": 19.0, "d3m_bp": -12.0, "shape": "Normal", "history": {"dates": ["2026-12-09", "2026-12-16"], "values": [18.0, 19.0]}},
    }
    (w48 / "snapshot.json").write_text(json.dumps(snap), encoding="utf-8")

    desk = _minimal_desk_json("2026-W48")
    desk["data_dates_line"] = "NY Fed Dec 23–24 · Q3 2026 GDP (2026-07-01)"
    desk["score_delta_note"] = "Moved 0/4 → +1/4 as Dec 18 $1.0B SRF draw rolled off."
    desk["sources"].append({"name": "BEA Nominal GDP (Q3 2026)", "url": "https://www.bea.gov/", "as_of": "2026-07-01"})
    (w48 / "desks").mkdir()
    (w48 / "desks" / "liquidity.json").write_text(json.dumps(desk), encoding="utf-8")

    svgs_dir = w48 / "video" / "desks" / "liquidity" / "svgs"
    svgs_dir.mkdir(parents=True)
    (w48 / "video" / "desks" / "liquidity" / "storyboard.json").write_text(json.dumps({
        "schema_version": "4.0",
        "scenes": [
            {"id": "s1_tank", "archetype": "flow_waterfall", "headline": "Tank Bridge", "chapter": "Tank", "blog_embed": True},
            {"id": "s_bad", "archetype": "shift_bars", "headline": "Unsafe", "chapter": "Bad", "blog_embed": True},
            {"id": "s2_ruler", "archetype": "corridor_whisker", "headline": "Rate Ruler", "chapter": "Corridor", "blog_embed": True},
            {"id": "s_skip", "archetype": "hook_title", "headline": "Hook", "chapter": "Hook", "blog_embed": False},
        ],
    }), encoding="utf-8")
    (svgs_dir / "s1_tank.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 400"><title>Tank</title><rect width="10" height="10"/></svg>', encoding="utf-8")
    (svgs_dir / "s_bad.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 400"><script>alert(1)</script></svg>', encoding="utf-8")
    (svgs_dir / "s2_ruler.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 400"><title>Ruler</title><line x1="0" y1="0" x2="10" y2="10"/></svg>', encoding="utf-8")
    (svgs_dir / "s_skip.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 400"><title>Skip</title></svg>', encoding="utf-8")

    render.render_week(w48, TEMPLATES, ROOT / "content" / "playbook.md")
    html_out = (w48 / "liquidity.html").read_text(encoding="utf-8")
    assert 'data-scene-id="s1_tank"' in html_out and 'data-scene-id="s2_ruler"' in html_out
    assert 'data-scene-id="s_bad"' not in html_out and 'data-scene-id="s_skip"' not in html_out
    assert "<script>alert(1)</script>" not in html_out
    assert 'class="schematic-section"' not in html_out  # legacy schematic suppressed when desk_svgs present
    assert "2026-07-01" not in html_out and "Q3 2026" in html_out
    assert "Edition: Dec 26, 2026 · Data through Dec 25, 2026" in html_out
    assert "Moved 0/4 → +1/4" in html_out.split("<details", 1)[1].split("</details>", 1)[0]
    assert 'data-fig="net_liquidity"' in html_out.split("<details", 1)[0]
    assert 'data-fig="curve_2s10s"' in html_out.split("<details", 1)[1]
    assert 'class="sources-section"' in html_out.split("</details>", 1)[1]
    assert "● Normal (&lt; p60)" in html_out.split("<details", 1)[1].split("</details>", 1)[0]
    assert "p60–p90" in html_out and "p60–p85" not in html_out
    assert "BEA Nominal GDP (Q3 2026)</a> <span" not in html_out
    assert "BEA Nominal GDP (Q3 2026)</a></li>" in html_out
    assert 'class="essay-lede"' in html_out and ".video-band { order: 2;" in html_out
    assert "Math.max(layout.margin.r || 58, 58)" in html_out


def test_dashboard_v4_editorial_dark_theme_flagship_and_chart_pack(tmp_path, sample_w48):
    reports = tmp_path / "reports"
    w48 = reports / "2026-W48"
    shutil.copytree(sample_w48, w48)
    snap = json.loads((w48 / "snapshot.json").read_text(encoding="utf-8"))
    snap["liquidity"] = {
        "score": 1, "max": 4, "label": "Mixed / transitional", "signals": [], "history_8w": [],
        "meta": {"srf_latest": {"accepted_b": 0.0}, "reserves_gdp_latest": {"pct": 9.06}},
        "series": {"net_liquidity": {"dates": ["2026-11-20", "2026-11-27"], "values": [5.59, 5.49]}},
    }
    snap["sofr_rates"] = {"latest": {"sofr_disp_bp": 15.0}}
    (w48 / "snapshot.json").write_text(json.dumps(snap), encoding="utf-8")

    # Add a public liquidity desk video -> desk card gets "▶ Video" badge.
    desk_vdir = w48 / "video" / "desks" / "liquidity"
    desk_vdir.mkdir(parents=True)
    (desk_vdir / "published.json").write_text(json.dumps({
        "video_id": "lxTIn7mwmQQ", "title": "Liquidity v4.1", "privacy_actual": "public",
    }), encoding="utf-8")
    (w48 / "desks").mkdir()
    (w48 / "desks" / "liquidity.json").write_text(json.dumps(_minimal_desk_json("2026-W48")), encoding="utf-8")

    render.render_week(w48, TEMPLATES, ROOT / "content" / "playbook.md")
    dash = (w48 / "dashboard.html").read_text(encoding="utf-8")

    # Neutral light & dark editorial tokens (no old blue/navy leaks).
    for tok in ("#F8F9FA", "#2F5D50", "#A64632", "#0F1115", "#161920", "#E6E8EC", "#6DA896", "#D97A64"):
        assert tok in dash, tok
    for old in ("#1d4ed8", "#1e3a8a", "#2563eb", "#0b0e14", "#f3f4f1"):
        assert old not in dash.lower(), old

    # KPI pill row removed; ▶ Video badge stays on desk card and #state-matrix is score-free.
    onepage = dash.split('id="onepage"', 1)[1].split("id=\"charts\"", 1)[0]
    assert 'class="pill-row"' not in onepage
    assert "+1/±4" not in onepage
    assert "▶ Video" in onepage

    # 4 flagship grid + collapsed chart pack with dynamic count & zero duplicate data-fig IDs.
    assert 'class="flagship-grid" id="charts"' in dash
    assert 'details class="chart-pack" id="chart-pack"' in dash
    import re as _re
    m_pack = _re.search(r"Full Quantitative Chart Pack \((\d+) charts\)", dash)
    assert m_pack is not None
    pack_html = dash.split('id="chart-pack"', 1)[1].split("</details>", 1)[0]
    assert int(m_pack.group(1)) == len(_re.findall(r'data-fig="([^"]+)"', pack_html))
    assert sum(len(cids) for _, _, cids in render.PACK_GROUPS) == 25
    fig_ids = _re.findall(r'data-fig="([^"]+)"', dash)
    assert len(fig_ids) == len(set(fig_ids)), f"Duplicate chart IDs: {fig_ids}"
    assert 'data-fig="regime_heatmap"' not in dash and 'data-fig="regime_history"' not in dash
    assert 'data-fig="curve"' in dash

    # Dark-mode Plotly remap + theme-sync on <details> reopen + mobile r >= 58 + beforeprint.
    assert "LIGHT_TO_DARK_HEX" in dash and "LIGHT_TO_DARK_RGB" in dash
    assert "el.dataset.theme" in dash and "currentTheme()" in dash
    assert "Plotly.Plots.resize(el)" in dash
    assert "Math.max(layout.margin.r || 58, 58)" in dash
    assert 'window.addEventListener("beforeprint"' in dash
    # Serialized base JSON remains light editorial tokens (no legacy #3b82f6 blue).
    assert '"#3b82f6"' not in dash and '"#355C7D"' in dash and '"#2F5D50"' in dash

    # Flagship + pack charts keep zero duplicate data-fig IDs even when narrative contains shortcodes.
    nar = w48 / "narrative.md"
    if nar.exists():
        raw_nar = nar.read_text(encoding="utf-8")
        nar.write_text(raw_nar + "\n\n{{chart:z_dist}}\n{{chart:fed_path}}\n", encoding="utf-8")
        render.render_week(w48, TEMPLATES, ROOT / "content" / "playbook.md")
        dash2 = (w48 / "dashboard.html").read_text(encoding="utf-8")
        fig_ids2 = _re.findall(r'data-fig="([^"]+)"', dash2)
        assert len(fig_ids2) == len(set(fig_ids2))
        reg2 = (w48 / "regime.html").read_text(encoding="utf-8")
        reg_ids2 = _re.findall(r'data-fig="([^"]+)"', reg2)
        assert len(reg_ids2) == len(set(reg_ids2))


def test_desk_prev_week_fallback_and_email_desk_editions(tmp_path, sample_w48):
    reports = tmp_path / "reports"
    w48 = reports / "2026-W48"
    w49 = reports / "2026-W49"
    shutil.copytree(sample_w48, w48)
    shutil.copytree(sample_w48, w49)
    snap49 = json.loads((w49 / "snapshot.json").read_text(encoding="utf-8"))
    snap49["week"] = "2026-W49"
    snap49["asof"] = "2026-12-04"
    (w49 / "snapshot.json").write_text(json.dumps(snap49), encoding="utf-8")
    (w49 / "desks").mkdir()
    (w49 / "desks" / "liquidity.json").write_text(json.dumps(_minimal_desk_json("2026-W49")), encoding="utf-8")

    render.render_week(w49, TEMPLATES, ROOT / "content" / "playbook.md")
    desk49 = (w49 / "liquidity.html").read_text(encoding="utf-8")
    assert 'href="../2026-W48/dashboard.html"' in desk49
    assert "#macro" not in desk49
    assert "../2026-W48/liquidity.html" not in desk49

    plain, html_body = publish._build_email_bodies(
        "2026-W49",
        snap49,
        "## Thesis\nCalm week.\n",
        "https://weekly-market-dashboard.vercel.app",
        desk_editions=[
            {
                "desk_id": "liquidity",
                "title": "Liquidity & Funding",
                "score_badge": "+1/4",
                "thesis_headline": "Cash floor holds",
                "published_video": {
                    "url": "https://www.youtube.com/watch?v=abc123DEF45",
                    "privacy_actual": "unlisted",
                    "thumb_public_rel": "video_thumb_liquidity.jpg",
                },
            },
            {
                "desk_id": "rates",
                "title": "Rates",
                "score_badge": "",
                "thesis_headline": "Curve steady",
                "url": "javascript:alert(1)",
                "published_video": {
                    "url": "https://www.youtube.com/watch?v=xyz987UVW12",
                    "privacy_actual": "public",
                    "thumb_public_rel": "video_thumb_rates.jpg",
                },
            },
        ],
    )
    assert "DESK EDITIONS" in plain and "https://weekly-market-dashboard.vercel.app/2026-W49/liquidity.html" in plain
    assert "abc123DEF45" not in plain and "abc123DEF45" not in html_body
    assert "xyz987UVW12" in plain and "video_thumb_rates.jpg" in html_body
    assert "Georgia" in html_body and "javascript:" not in html_body and "forecasts.html" not in html_body


def test_phase3_nav_regime_pruning_and_w53_holiday_ytd(tmp_path, sample_w48):
    import re as _re
    from market_research import liquidity as liq_mod, metrics

    # 1. Nav order (Regime last), score-free Overview pills, warnings above footer, pruned regime.html.
    reports = tmp_path / "reports"
    w48 = reports / "2026-W48"
    shutil.copytree(sample_w48, w48)
    snap = json.loads((w48 / "snapshot.json").read_text(encoding="utf-8"))
    snap["warnings"] = ["Synthetic warning line"]
    snap["asof"] = "2027-01-01"
    snap["week"] = "2026-W53"
    for r in snap["instruments"]:
        if r.get("key") == "spx":
            r["last_date"] = "2026-12-31"
        elif r.get("key") == "ndx":
            r["last_date"] = "2026-12-31"
        elif r.get("key") == "dxy":
            r["last_date"] = "2026-12-18"
    (w48 / "snapshot.json").write_text(json.dumps(snap), encoding="utf-8")
    (w48 / "desks").mkdir()
    (w48 / "desks" / "liquidity.json").write_text(json.dumps(_minimal_desk_json("2026-W53")), encoding="utf-8")

    render.render_week(w48, TEMPLATES, ROOT / "content" / "playbook.md")
    dash = (w48 / "dashboard.html").read_text(encoding="utf-8")
    reg = (w48 / "regime.html").read_text(encoding="utf-8")
    desk = (w48 / "liquidity.html").read_text(encoding="utf-8")

    for html_doc in (dash, reg, desk):
        nav = html_doc.split('class="desk-nav"', 1)[1].split("</nav>", 1)[0]
        links = _re.findall(r">([^<]+)</a>", nav)
        assert links[-2:] == ["History", "Regime"], links

    assert 'data-fig="regime_heatmap"' not in dash and 'data-fig="regime_history"' not in dash
    assert 'data-fig="regime_heatmap"' in reg and 'data-fig="regime_history"' in reg

    assert 'class="pill-row"' not in dash
    assert "Week Ahead (SGT first)" not in dash
    assert 'class="util-row"' not in dash
    assert "Cross-Asset State Matrix" in dash and "Cross-Asset State Matrix" not in reg
    assert "WoW State-Change Ledger" not in reg
    assert "Next Week Calendar" not in reg
    assert "Method, Liquidity Feeds &amp; Exceptions" not in reg
    state_sec = dash.split('id="state-matrix"', 1)[1].split("</section>", 1)[0]
    assert "Regime" not in state_sec and "Liquidity" not in state_sec
    assert dash.index('class="warn"') < dash.index("<footer")

    for dropped in ("Day by Day", "Prior Watch Scorecard", "Levels on Watch", "forecasts.html"):
        assert dropped not in reg, dropped
    assert "US markets were closed 2027-01-01" in dash and "FY 2026" in dash
    assert (w48 / "history.html").is_file()

    # 2. Metrics & gold_inr FY 2026 anchor on 2026-W53 (asof=2027-01-01, US last close 2026-12-31).
    idx = pd.bdate_range("2025-12-31", "2026-12-31")
    s_us = pd.Series([100.0 + i * 0.1 for i in range(len(idx))], index=idx)
    asof = pd.Timestamp("2027-01-01")
    m = metrics.instrument_metrics(s_us, s_us.resample("W-FRI").last(), "price", asof)
    assert m["last_date"] == "2026-12-31"
    assert m["chg_ytd"] > 10.0  # full-year 2026 return vs 2025-12-31, NOT 0.00%

    s_fx = pd.Series([84.0] * len(idx), index=idx)
    gi = liq_mod._gold_inr_returns(s_us, s_fx, asof)
    assert gi is not None and gi["usd_ytd"] > 10.0 and gi["inr_ytd"] > 10.0


def test_weekly_playlist_bar_and_archive_link_validation(tmp_path, caplog, sample_w48):
    reports = tmp_path / "reports"
    w48 = reports / "2026-W48"
    shutil.copytree(sample_w48, w48)
    vdir = w48 / "video"
    vdir.mkdir(exist_ok=True)
    pl_path = vdir / "weekly_playlist.json"

    # Absent -> hidden cleanly on dashboard and archive.
    render.render_week(w48, TEMPLATES, ROOT / "content" / "playbook.md")
    render.render_index(reports, TEMPLATES)
    assert 'class="playlist-bar"' not in (w48 / "dashboard.html").read_text(encoding="utf-8")
    assert 'class="pl-link"' not in (reports / "index.html").read_text(encoding="utf-8")

    # Invalid / malicious / empty payloads rejected without rendering.
    bad_cases = [
        "{bad json",
        json.dumps(["not-dict"]),
        json.dumps({"playlist_id": "short", "url": "https://www.youtube.com/playlist?list=short", "video_ids": ["dQw4w9WgXcQ"], "desk_count": 1, "expected_count": 6}),
        json.dumps({"playlist_id": "PL1234567890", "url": "javascript:alert(1)", "video_ids": ["dQw4w9WgXcQ"], "desk_count": 1, "expected_count": 6}),
        json.dumps({"playlist_id": "PL1234567890", "url": "https://evil.example/playlist?list=PL1234567890", "video_ids": ["dQw4w9WgXcQ"], "desk_count": 1, "expected_count": 6}),
        json.dumps({"playlist_id": "PL1234567890", "url": "https://www.youtube.com/playlist?list=PL1234567890", "video_ids": ["bad!"], "desk_count": 1, "expected_count": 6}),
        json.dumps({"playlist_id": "PL1234567890", "url": "https://www.youtube.com/playlist?list=PL1234567890", "video_ids": ["dQw4w9WgXcQ"], "desk_count": True, "expected_count": 6}),
        json.dumps({"playlist_id": "PL1234567890", "url": "https://www.youtube.com/playlist?list=PL1234567890", "video_ids": ["dQw4w9WgXcQ"], "desk_count": 1, "expected_count": 0}),
        json.dumps({"playlist_id": "PL1234567890", "url": "https://www.youtube.com/playlist?list=PL1234567890", "video_ids": [], "desk_count": 0, "expected_count": 6}),
        json.dumps({"playlist_id": "PL1234567890", "url": "https://www.youtube.com/playlist?list=PL1234567890", "video_ids": ["dQw4w9WgXcQ"], "desk_count": 6, "expected_count": 6}),
    ]
    for payload in bad_cases:
        caplog.clear()
        pl_path.write_text(payload, encoding="utf-8")
        assert render._load_weekly_playlist(w48) is None

    # Partial rollout (4 of 6) + title XSS escaping + no nested <a> tags in index.html.
    vids = ["dQw4w9WgXcQ", "abc123DEF45", "xyz987UVW12", "l9Olbd0e9oM"]
    pl_path.write_text(json.dumps({
        "week": "2026-W48",
        "playlist_id": "PL1234567890ab",
        "url": "https://www.youtube.com/playlist?list=PL1234567890ab",
        "title": "All 6 Desks · <script>alert(1)</script>",
        "video_ids": vids,
        "desk_count": 4,
        "expected_count": 6,
        "updated_at": "2026-12-30T12:00:00Z",
    }), encoding="utf-8")
    render.render_week(w48, TEMPLATES, ROOT / "content" / "playbook.md")
    render.render_index(reports, TEMPLATES)
    dash = (w48 / "dashboard.html").read_text(encoding="utf-8")
    assert 'class="playlist-bar"' in dash
    assert "VIDEO BRIEFINGS · 2026-W48".lower() in dash.lower()
    assert "4 of 6 published" in dash
    assert "Watch playlist →" in dash
    assert "<script>alert(1)</script>" not in dash
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in dash
    assert "<video" not in dash

    idx_html = (reports / "index.html").read_text(encoding="utf-8")
    assert 'href="https://www.youtube.com/playlist?list=PL1234567890ab"' in idx_html
    assert "▶ Playlist (4)" in idx_html
    assert '<a class="week"' not in idx_html

    # Full weekly edition (6 of 6) switches meta copy cleanly.
    pl_path.write_text(json.dumps({
        "week": "2026-W48",
        "playlist_id": "PL1234567890ab",
        "url": "https://www.youtube.com/playlist?list=PL1234567890ab",
        "title": "All 6 Desks · 2026-W48",
        "video_ids": vids + ["aaaaaaaaaaa", "bbbbbbbbbbb"],
        "desk_count": 6,
        "expected_count": 6,
    }), encoding="utf-8")
    out_dir = tmp_path / "site_pl"
    render.render_public_site(reports, TEMPLATES, out_dir, ROOT / "content" / "playbook.md")
    pub_dash = (out_dir / "2026-W48" / "dashboard.html").read_text(encoding="utf-8")
    assert "Full weekly edition" in pub_dash
    assert "4 of 6 published" not in pub_dash
    assert "▶ Playlist (6)" in (out_dir / "index.html").read_text(encoding="utf-8")


def test_verify_desk_allowlist_media_skip_and_server_woff2_mime(tmp_path, monkeypatch):
    import http.client
    import threading
    from market_research import server, verify

    res = verify.classify([
        ("??", "reports/fonts/Lato-Regular.woff2"),
        ("M", "reports/2026-W52/liquidity.html"),
        ("??", "reports/2026-W52/overview.json"),
        ("??", "reports/2026-W52/desks/liquidity.json"),
        ("??", "reports/2026-W52/video/desks/liquidity/final.mp4"),
        ("??", "reports/2026-W52/desks/evil.json"),
        ("??", "reports/2026-W52/video/desks/evil/final.mp4"),
        ("??", "reports/2026-W52/video/desks/liquidity/../escape.txt"),
    ], week="2026-W52", mode="weekly")
    assert len(res["ok"]) == 5
    assert len(res["errors"]) == 3

    pulse_res = verify.classify([
        ("??", "reports/fonts/Lato-Regular.woff2"),
        ("??", "reports/2026-W52/desks/liquidity.json"),
        ("??", "reports/2026-W52/video/desks/liquidity/final.mp4"),
    ], week=None, pulse="2026-12-23", mode="pulse")
    assert len(pulse_res["errors"]) == 3

    mp4 = tmp_path / "reports" / "2026-W52" / "video" / "desks" / "liquidity" / "final.mp4"
    mp4.parent.mkdir(parents=True)
    mp4.write_bytes(b"0123456789")
    assert verify._file_fingerprint(mp4, "reports/2026-W52/video/desks/liquidity/final.mp4") == "stat:10"

    fonts_dir = tmp_path / "reports" / "fonts"
    fonts_dir.mkdir(parents=True)
    (fonts_dir / "Lato-Regular.woff2").write_bytes(b"wOF2test")
    monkeypatch.setattr(server, "REPORTS", tmp_path / "reports")
    srv = server.DashboardServer(0)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        c = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=5)
        c.request("GET", "/fonts/Lato-Regular.woff2", headers={"Host": f"127.0.0.1:{srv.port}"})
        r = c.getresponse()
        body = r.read()
        assert r.status == 200
        assert r.getheader("Content-Type") == "font/woff2"
        assert body == b"wOF2test"
        c.close()
    finally:
        srv.shutdown()
        srv.server_close()


def test_snapshot_only_folder_cannot_become_public_homepage(tmp_path, sample_w48):
    from market_research import check

    reports = tmp_path / "reports"
    w48 = reports / "2026-W48"
    shutil.copytree(sample_w48, w48)

    # A newer week with only snapshot.json must stay off the public site and homepage.
    w53 = reports / "2026-W53"
    w53.mkdir()
    shutil.copy2(sample_w48 / "snapshot.json", w53 / "snapshot.json")
    assert check.publish_blockers(w53, strict=True) == ["narrative.md missing"]
    assert render.public_weeks(reports) == ["2026-W48"]

    out_dir = tmp_path / "site"
    _, latest = render.render_public_site(reports, TEMPLATES, out_dir, ROOT / "content" / "playbook.md")
    assert latest == "2026-W48"
    assert not (out_dir / "2026-W53").exists()
    assert "2026-W53" not in (out_dir / "index.html").read_text(encoding="utf-8")
    assert "2026-W53" not in (out_dir / "2026-W48" / "dashboard.html").read_text(encoding="utf-8")
    vcfg = json.loads((out_dir / "vercel.json").read_text(encoding="utf-8"))
    assert vcfg["redirects"] == [{"source": "/", "destination": "/2026-W48/dashboard.html", "permanent": False}]

    # Starting from 2026-W52, narrative.md alone is not enough: overview.json and all six desks are required.
    (w53 / "narrative.md").write_text((sample_w48 / "narrative.md").read_text(encoding="utf-8"), encoding="utf-8")
    blockers = check.publish_blockers(w53, strict=False)
    assert "overview.json missing or invalid" in blockers
    assert any(b.startswith("desks missing:") for b in blockers)
    assert render.public_weeks(reports) == ["2026-W48"]


def test_auto_weekly_aborts_if_latest_public_week_differs(tmp_path, monkeypatch):
    monkeypatch.setattr(jobs, "is_busy", lambda: False)
    monkeypatch.setattr(publish, "wait_for_network", lambda *a, **kw: True)
    monkeypatch.setattr(publish, "wait_for_fresh_closes", lambda asof: None)
    monkeypatch.setattr(jobs, "create_weekly_job", lambda **kw: {"id": "job-stale"})
    monkeypatch.setattr(jobs, "run", lambda jid: None)
    monkeypatch.setattr(jobs, "read_status", lambda jid: {"id": jid, "state": "done"})
    monkeypatch.setattr(publish, "build_site", lambda **kw: ([Path("a")], "2026-W52"))
    deployed, emailed = [], []
    monkeypatch.setattr(publish, "deploy_vercel", lambda **kw: deployed.append(kw))
    monkeypatch.setattr(publish, "send_email", lambda *a, **kw: emailed.append(kw))

    with pytest.raises(RuntimeError, match="2026-W53 is not ready to publish.*2026-W52"):
        publish.auto_weekly(
            asof=pd.Timestamp("2027-01-01"),
            force=True,
            reports_dir=tmp_path / "reports",
            site_dir=tmp_path / "site",
            state_path=tmp_path / "publish.json",
        )
    assert not deployed and not emailed
