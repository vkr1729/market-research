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

from market_research import forecast, jobs, publish, render

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "src" / "market_research" / "templates"


def test_render_public_site_strips_local_controls_and_includes_scorecard(tmp_path, monkeypatch, sample_w48):
    fc_dir = tmp_path / "forecasts"
    fc_dir.mkdir()
    (fc_dir / "scores.json").write_text(json.dumps({"summary": {"n": 0}, "pending": 1}))
    monkeypatch.setattr(forecast, "FORECASTS", fc_dir)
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
    assert len(written) == 4

    rel_paths = {p.relative_to(out_dir).as_posix() for p in out_dir.rglob("*") if p.is_file()}
    assert rel_paths == {
        "2026-W48/dashboard.html",
        "index.html",
        "robots.txt",
        "vercel.json",
    }

    pub_html = (out_dir / "2026-W48" / "dashboard.html").read_text()
    for forbidden in ('id="refresh"', 'id="pulse-banner"', 'id="forecasts"', "Your watchlist", "../forecasts.html", "window.MR_LOCAL", "Refresh with", "Mid-week pulse", "/api/refresh"):
        assert forbidden not in pub_html, forbidden
    for required in ('href="../index.html"', "Market focus", "Archive"):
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
    plain, html_body = publish._build_email_bodies("2026-W48", snap, nar, None, None, "javascript:alert(3)")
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
    state.write_text(json.dumps({"latest_week": "2026-W49", "url": "https://example.vercel.app"}))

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
    frame = _closes({"spx": "2026-12-10", "spy": "2026-12-09", "gld": "2026-12-10",
                     "xlk": "2026-12-10", "dead": "2026-12-10"})
    monkeypatch.setattr(publish.sources, "fetch_yahoo", lambda *a: frame)
    assert publish.lagged_us_closes(pd.Timestamp("2026-12-11"), universe=_universe(tmp_path)) == []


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
