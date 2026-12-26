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
        "privacy_actual": "unlisted",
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
    monkeypatch.setattr(gcp, "VertexClientPool", lambda _cfg: object())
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
    from market_research.video import align as valign, audio_mix, bundle as vbundle, config as vcfg, script_check, tts as vtts

    reports = tmp_path / "reports"
    w48 = reports / "2026-W48"
    vdir = w48 / "video"
    vdir.mkdir(parents=True)
    (w48 / "snapshot.json").write_text("{}")
    (vdir / "video_script.json").write_text(json.dumps({
        "acts": [{"act": 1, "beats": [{"beat_id": "a1_b1", "layout": "D", "veo_theme": "opening_horizon"}]}],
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
    monkeypatch.setattr(script_check, "check_script_file", lambda *a, **kw: ([], []))
    tts_calls = []
    monkeypatch.setattr(vtts, "synthesize_script_turns", lambda *a, **kw: tts_calls.append(1) or {"cache_hits": 0, "cache_misses": 1, "turns": []})
    whisper_flags = []
    monkeypatch.setattr(valign, "align_manifest", lambda m, d, c, use_whisper=True: whisper_flags.append(use_whisper) or {"duration_in_frames": 240})
    monkeypatch.setattr(vbundle, "build_episode_bundle", lambda *a, **kw: {"schema_version": "1.0", "week": "2026-W48"})
    monkeypatch.setattr(audio_mix, "build_final_mix", lambda t, d: (d / "mix.wav").write_bytes(b"wav") and (d / "mix.wav"))

    run_cmds = []
    durations = {"raw_video.mp4": "10.00", "mix.wav": "10.02"}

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

    with pytest.raises(SystemExit) as exc:
        cli.main(["video-build", "--asof", "2026-11-27", "--skip-tts", "--no-whisper"])
    assert exc.value.code == 0
    assert tts_calls == []
    assert whisper_flags == [False]
    assert (tmp_path / "video" / "public" / "episode" / "episode_bundle.json").exists()
    props = json.loads((tmp_path / "video" / "out" / "props.json").read_text())
    assert props["totalFrames"] == 240
    assert props["bundle"]["week"] == "2026-W48"
    assert props["availableVeo"] == ["opening_horizon"]
    assert (vdir / "final.mp4").read_bytes() == b"final"
    remotion_cmd = next(c[0] for c in run_cmds if c[0][0] == "npx")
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
        cli.main(["video-build", "--asof", "2026-11-27", "--skip-tts", "--skip-render"])
    assert exc.value.code == 1
    assert "Duration mismatch" in capsys.readouterr().out
    assert not (vdir / "final.mp4").exists()

    # --audio-only stops after staging
    run_cmds.clear()
    with pytest.raises(SystemExit) as exc:
        cli.main(["video-build", "--asof", "2026-11-27", "--skip-tts", "--audio-only"])
    assert exc.value.code == 0
    assert run_cmds == []

    # --act 1 renders preview only (no mux)
    run_cmds.clear()
    with pytest.raises(SystemExit) as exc:
        cli.main(["video-build", "--asof", "2026-11-27", "--skip-tts", "--act", "1"])
    assert exc.value.code == 0
    assert (tmp_path / "video" / "out" / "preview_act1.mp4").exists()
    assert not any(c[0][0] == "ffmpeg" for c in run_cmds)
    assert json.loads((tmp_path / "video" / "out" / "props.json").read_text())["onlyAct"] == "1"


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
    from market_research.video import align as valign, audio_mix, bundle as vbundle, config as vcfg, script_check

    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        pytest.skip("ffmpeg/ffprobe not installed")

    reports = tmp_path / "reports"
    w48 = reports / "2026-W48"
    vdir = w48 / "video"
    vdir.mkdir(parents=True)
    raw_mp4 = tmp_path / "video" / "out" / "raw_video.mp4"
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
    (vdir / "video_script.json").write_text(json.dumps({"acts": [{"act": 1, "beats": []}]}))
    (vdir / "tts_manifest.json").write_text(json.dumps({"turns": []}))
    (vdir / "words.json").write_text("[]")

    monkeypatch.setattr(cli, "ROOT", tmp_path)
    monkeypatch.setattr(cli, "REPORTS", reports)
    monkeypatch.setattr(vcfg, "load_video_config", lambda: vcfg.VideoConfig(
        models=vcfg.ModelsConfig(), voices=vcfg.VoicesConfig(), episode=vcfg.EpisodeConfig(fps=24),
        cache=vcfg.CacheConfig(), youtube=vcfg.YouTubeConfig(), gcp_profiles=(),
    ))
    monkeypatch.setattr(script_check, "check_script_file", lambda *a, **kw: ([], []))
    monkeypatch.setattr(valign, "align_manifest", lambda *a, **kw: {"duration_in_frames": 6})
    monkeypatch.setattr(vbundle, "build_episode_bundle", lambda *a, **kw: {"schema_version": "1.0", "week": "2026-W48"})
    monkeypatch.setattr(audio_mix, "build_final_mix", lambda _t, _d: mix_wav)

    with pytest.raises(SystemExit) as exc:
        cli.main(["video-build", "--asof", "2026-11-27", "--skip-tts", "--skip-render", "--no-whisper"])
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
