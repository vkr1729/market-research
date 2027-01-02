"""Phase 3 tests: browser preflight fault rules, status.json, ALERT_EMAIL alerts, doctor checks."""

from __future__ import annotations

import json
import shutil
import subprocess
import time
from datetime import date
from pathlib import Path

import pytest

from market_research import autopilot as ap
from market_research import autopilot_runner as ar
from market_research import doctor, notify, publish, render
from market_research.stages import StageError

ROOT = Path(__file__).resolve().parents[1]


def test_send_message_targets_alert_email_never_recipient_list(monkeypatch):
    monkeypatch.setenv("SMTP_SERVER", "smtp.example.com")
    monkeypatch.setenv("SMTP_USERNAME", "user")
    monkeypatch.setenv("SMTP_PASSWORD", "pass")
    monkeypatch.setenv("SENDER_EMAIL", "owner@example.com")
    monkeypatch.setenv("RECIPIENT_EMAIL", "readers@example.com")
    monkeypatch.delenv("ALERT_EMAIL", raising=False)
    sent = []

    class _FakeSMTP:
        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def ehlo(self):
            pass

        def starttls(self, **kw):
            pass

        def login(self, *a):
            pass

        def send_message(self, msg):
            sent.append(msg)

    monkeypatch.setattr(publish.smtplib, "SMTP", _FakeSMTP)
    to = publish.send_message("Alert", f"failed reading {Path.home()}/.config/secret.json", env_file=None, redact=True)
    assert to == ["owner@example.com"]
    assert "readers@example.com" not in sent[0]["To"]
    assert str(Path.home()) not in sent[0].get_content()
    assert "<local-path>" in sent[0].get_content()

    monkeypatch.setenv("ALERT_EMAIL", "alerts@example.com")
    to2 = publish.send_message("Alert 2", "body", env_file=None)
    assert to2 == ["alerts@example.com"]


def test_render_public_site_writes_status_json(tmp_path, sample_w48):
    reports = tmp_path / "reports"
    shutil.copytree(sample_w48, reports / "2026-W48")
    out_dir = tmp_path / "site"
    render.render_public_site(reports, ROOT / "src" / "market_research" / "templates", out_dir, ROOT / "content" / "playbook.md")
    status = json.loads((out_dir / "status.json").read_text(encoding="utf-8"))
    assert status["week"] == "2026-W48"
    assert status["asof"] == "2026-11-27"
    assert len(status["missing"]) == 6


def test_browser_check_drops_bad_desk_stops_homepage_and_warns_outside(tmp_path):
    jdir, reports, site = tmp_path / "job", tmp_path / "reports", tmp_path / "site"
    w = "2026-W53"
    (reports / w / "desks").mkdir(parents=True)
    (site / w).mkdir(parents=True)
    (site / "index.html").write_text("ok", encoding="utf-8")
    (site / w / "dashboard.html").write_text("ok", encoding="utf-8")
    (site / w / "history.html").write_text("ok", encoding="utf-8")
    (site / w / "regime.html").write_text("ok", encoding="utf-8")
    for d in ap.DESKS:
        (reports / w / "desks" / f"{d}.json").write_text("{}", encoding="utf-8")
        (site / w / f"{d}.html").write_text("ok", encoding="utf-8")

    # 1. Outside file failure warns and passes.
    res = ar._check_browser(
        jdir, reports, site, w,
        checker=lambda _s, pages, _sh: {p: (["1280px: outside file failed: https://cdn.example/x"] if p == "index.html" else []) for p in pages},
    )
    assert res["ok"] is True and res["warnings"]

    # 2. Desk-only fault drops that desk when >=4 remain.
    calls = {"n": 0}
    def desk_fault_checker(_s, pages, _sh):
        calls["n"] += 1
        if calls["n"] == 1:
            return {p: (["1280px: empty chart: bad"] if p.endswith("rates.html") else []) for p in pages}
        return {p: [] for p in pages}

    def re_render():
        (site / w / "rates.html").unlink()

    res2 = ar._check_browser(jdir, reports, site, w, checker=desk_fault_checker, re_render=re_render)
    assert res2["ok"] is True and res2["dropped"] == ["rates"]
    # Upstream desk JSON stays intact; dropped desks are recorded in preflight/result.json only.
    assert (reports / w / "desks" / "rates.json").is_file()
    saved_pf = json.loads((jdir / "preflight" / "result.json").read_text(encoding="utf-8"))
    assert saved_pf["dropped"] == ["rates"]

    # 3. Homepage fault stops edition.
    with pytest.raises(StageError, match="browser faults"):
        ar._check_browser(
            jdir, reports, site, w,
            checker=lambda _s, pages, _sh: {p: (["1280px: script error: boom"] if p.endswith("dashboard.html") else []) for p in pages},
        )


def test_publish_refuses_tampered_site_hash(tmp_path, monkeypatch):
    reports, jdir = tmp_path / "reports", tmp_path / "job"
    wdir = reports / "2026-W48"
    wdir.mkdir(parents=True)
    site = jdir / "site"
    (site / "2026-W48").mkdir(parents=True)
    (site / "2026-W48" / "dashboard.html").write_text("clean", encoding="utf-8")
    (jdir / "preflight").mkdir(parents=True)
    (jdir / "preflight" / "result.json").write_text(json.dumps({"ok": True, "site_hash": "stale"}), encoding="utf-8")
    monkeypatch.setattr(ar.check_mod, "publish_blockers", lambda _w, strict=True, **_kw: [])
    work = ar.Work(date(2026, 11, 27), jdir, None, reports_dir=reports, shadow=False)  # type: ignore[arg-type]
    with pytest.raises(StageError, match="changed after browser preflight"):
        work.do("publish", None)


def test_doctor_warns_on_old_commit_and_fails_low_disk(tmp_path, monkeypatch):
    monkeypatch.setattr(doctor, "query_agy_quota", lambda _a: (80.0, None))
    monkeypatch.setattr(doctor.shutil, "disk_usage", lambda _p: type("D", (), {"free": 5 * 1024**3})())
    old_ts = str(int(time.time()) - 50 * 86400)
    monkeypatch.setattr(doctor.subprocess, "run", lambda *a, **kw: subprocess.CompletedProcess(a[0], 0, stdout=old_ts, stderr=""))
    rows = {r["check"]: r for r in doctor.run_full_checks(root=ROOT, check_youtube=False)}
    assert rows["disk_free_gb"]["status"] == "FAIL"
    assert rows["repo_commit_age"]["status"] == "WARN"


def test_alert_sent_once_across_repeated_ticks(tmp_path):
    sent, state = [], tmp_path / "alerts.json"
    assert notify.send_once("w53:fail", "Subj", "Body", state=state, send=lambda s, b: sent.append((s, b))) is True
    assert notify.send_once("w53:fail", "Subj", "Body", state=state, send=lambda s, b: sent.append((s, b))) is False
    assert len(sent) == 1
