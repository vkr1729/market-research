"""Phase 2 integration tests: real Work class, board protection, receipts, backup restore, waiting, quota, desks."""

from __future__ import annotations

import json
import shutil
from datetime import date, datetime, timezone
from pathlib import Path

from market_research import autopilot as ap
from market_research import autopilot_runner as ar
from market_research import desks, doctor, jobs, render, verify
from market_research.agent_io import AgentResult
from market_research.stages import Runner, StageError

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"


def _desk_doc(week: str, desk_id: str, headline: str = "Headline holds steady") -> dict:
    return {
        "desk_id": desk_id,
        "week": week,
        "asof": "2026-11-27",
        "mode": "active",
        "thesis_headline": headline,
        "deck": "Short deck.",
        "essay_paragraphs": [{"text": "Paragraph one explains the move."}],
        "meta_badges": [{"label": "Score", "value": "+1/4"}],
        "sources": [{"name": "NY Fed", "url": "https://www.newyorkfed.org", "as_of": "2026-11-27"}],
    }


def test_parse_usage_fixture():
    payload = json.loads((FIXTURES / "agy_usage.json").read_text(encoding="utf-8"))
    pct, reset_dt = doctor.parse_usage(payload)
    assert pct is not None and 19.8 < pct < 19.9
    assert reset_dt == datetime(2027, 1, 3, 3, 20, 5, tzinfo=timezone.utc)
    assert doctor.parse_usage({}) == (None, None)


def test_waiting_blocks_weekly_not_pulse(tmp_path, monkeypatch):
    monkeypatch.setattr(jobs, "JOBS", tmp_path / ".jobs")
    jdir = jobs.job_dir("autopilot-2026-W53")
    jdir.mkdir(parents=True)
    jobs.write_status("autopilot-2026-W53", id="autopilot-2026-W53", agent="agy",
                      kind="autopilot", week="2026-W53", state="waiting", pid=999999, created_ts=0)
    assert jobs.current()["state"] == "waiting"
    assert jobs.is_busy() is True
    assert jobs.is_busy(kind="weekly") is True
    assert jobs.is_busy(kind="pulse") is False

    jobs.write_status("autopilot-2026-W53", state="running", pid=999999)
    assert jobs.current()["state"] == "running"  # autopilot running job stays resumable


def test_desk_check_accepts_desk_without_video_and_blocks_compliance(tmp_path):
    wdir = tmp_path / "2026-W48"
    (wdir / "desks").mkdir(parents=True)
    (wdir / "desks" / "rates.json").write_text(json.dumps(_desk_doc("2026-W48", "rates")), encoding="utf-8")
    errs, _ = desks.check_desk(wdir, "rates")
    assert errs == []

    bad = _desk_doc("2026-W48", "rates")
    bad["essay_paragraphs"] = [{"text": "You should buy bonds before your portfolio lags."}]
    (wdir / "desks" / "rates.json").write_text(json.dumps(bad), encoding="utf-8")
    errs, _ = desks.check_desk(wdir, "rates")
    assert any("compliance ban" in e for e in errs)


def test_work_class_with_fake_agent_restores_non_video_keys_and_keeps_receipt(tmp_path, monkeypatch, sample_w48, sample_bench):
    reports = tmp_path / "reports"
    wdir = reports / "2026-W48"
    shutil.copytree(sample_w48, wdir)
    jdir = tmp_path / "job"
    jdir.mkdir()
    receipt = wdir / "video" / "desks" / "rates" / "published.json"
    receipt.parent.mkdir(parents=True)
    receipt.write_text('{"video_id":"abc123DEF45"}', encoding="utf-8")

    class FakeCtx:
        min_quota_pct = 15

        def __init__(self):
            self.notes = []

        def quota(self):
            return 80.0, None

        def now(self):
            return datetime(2026, 11, 28, 4, 0, tzinfo=timezone.utc)

        def guard(self, _outputs):
            return type("G", (), {"enforce": lambda self: []})()

        def note(self, label, res):
            self.notes.append((label, res.ok))

        def agent(self, prompt, *, label, writable, **_kw):
            if label.startswith(("story", "editor")):
                for fn in ("narrative.md", "watch.json", "threads.json", "map.json"):
                    shutil.copyfile(sample_bench / fn, wdir / fn)
            elif label.startswith("plan"):
                (wdir / "overview.json").write_text(json.dumps({
                    "week": "2026-W48", "asof": "2026-11-27", "headline": "Calm week",
                    "lede": "Rates eased.", "bullets": ["A: 1", "B: 2", "C: 3"],
                    "why_it_matters": "Matters.", "event_owners": {"cpi": "rates"},
                    "desk_angles": {"rates": {"question": "Why?", "quiet": False}}, "week_ahead": [],
                }), encoding="utf-8")
            elif label.startswith("rates:write"):
                (wdir / "desks" / "rates.json").parent.mkdir(parents=True, exist_ok=True)
                (wdir / "desks" / "rates.json").write_text(json.dumps(_desk_doc("2026-W48", "rates", "Rates held")), encoding="utf-8")
                (wdir / "evidence" / "rates.json").parent.mkdir(parents=True, exist_ok=True)
                (wdir / "evidence" / "rates.json").write_text('{"claims":[]}', encoding="utf-8")
            elif label.startswith("edition"):
                (wdir / "edition_notes.json").write_text('{"conflicts":[],"changes":[]}', encoding="utf-8")
            elif label.startswith("rates:board"):
                # Deliberately tamper with thesis_headline alongside adding video block.
                tampered = _desk_doc("2026-W48", "rates", "TAMPERED")
                tampered["video"] = {
                    "selected_title": "Why Rates Held",
                    "beats": [{
                        "id": "b1",
                        "speaker": "narrator",
                        "display_text": "Rates held steady.",
                        "spoken_text": "Rates held steady.",
                    }],
                }
                (wdir / "desks" / "rates.json").write_text(json.dumps(tampered), encoding="utf-8")
                sb = {
                    "schema_version": "4.0", "desk_id": "rates", "week": "2026-W48", "fps": 24,
                    "scenes": [{"id": "s1", "archetype": "hook_title", "headline": "Why Rates Held?",
                                "start_cue": "Rates held", "reveals": [], "props": {}, "blog_embed": False}],
                    "end_slate": {"title": "Rates", "url": "https://example.com", "data_dates_summary": "Nov 27",
                                  "sources": [{"name": "NY Fed", "date": "2026-11-27"}]},
                }
                sb_path = wdir / "video" / "desks" / "rates" / "storyboard.json"
                sb_path.parent.mkdir(parents=True, exist_ok=True)
                sb_path.write_text(json.dumps(sb), encoding="utf-8")
            return AgentResult(ok=True, reason="ok", conversation_id="c1")

    def fake_run_mr(args, timeout_s=1800, **_kw):
        if args[0] == "fetch":
            wdir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(sample_w48 / "snapshot.json", wdir / "snapshot.json")
            shutil.copy2(sample_w48 / "weekly_closes.csv", wdir / "weekly_closes.csv")
            return type("R", (), {"returncode": 0, "stdout": "", "stderr": ""})()
        if args[0] == "video-diagrams":
            svg_dir = wdir / "video" / "desks" / "rates" / "svgs"
            svg_dir.mkdir(parents=True, exist_ok=True)
            (svg_dir / "s1.svg").write_text("<svg/>", encoding="utf-8")
            return type("R", (), {"returncode": 0, "stdout": "Exported 1 SVG", "stderr": ""})()
        return type("R", (), {"returncode": 1, "stdout": "", "stderr": "unexpected"})()

    monkeypatch.setattr(ar, "_run_mr", fake_run_mr)
    monkeypatch.setattr(ar.publish, "lagged_us_closes", lambda _a: [])
    monkeypatch.setattr(ar.check_mod, "data_blockers", lambda _s: [])
    monkeypatch.setattr(ar, "ROOT", tmp_path)
    pdir = tmp_path / "prompts"
    pdir.mkdir()
    for name in ("weekly_refresh.md", "editor_review.md", "edition_plan.md", "desk_essay.md",
                 "edition_editor.md", "storyboard_architect.md", "style_guide.md"):
        (pdir / name).write_text("prompt {WEEK} {ASOF} {DESK}", encoding="utf-8")
    monkeypatch.setattr(ar, "PROMPTS", pdir)
    def _fake_render(_r, _t, out, _p):
        (out / "2026-W48").mkdir(parents=True, exist_ok=True)
        (out / "index.html").write_text("<html><body>ok</body></html>", encoding="utf-8")
        (out / "2026-W48" / "dashboard.html").write_text("<html><body>ok</body></html>", encoding="utf-8")
        (out / "2026-W48" / "history.html").write_text("<html><body>ok</body></html>", encoding="utf-8")
        (out / "2026-W48" / "regime.html").write_text("<html><body>ok</body></html>", encoding="utf-8")

    monkeypatch.setattr(ar.render, "render_public_site", _fake_render)

    ctx = FakeCtx()
    work = ar.Work(date(2026, 11, 27), jdir, ctx, reports_dir=reports, shadow=True, desks=("rates",))
    stages = ap.build_stages(work, desks=("rates",), min_desks=1, videos=True)
    runner = Runner(ctx, stages, jdir, tmp_path, log=lambda _m: None)
    out = runner.run()
    assert "publish" in out.done and "republish" in out.done
    # Non-video key was restored after board tampered with it.
    saved = json.loads((wdir / "desks" / "rates.json").read_text(encoding="utf-8"))
    assert saved["thesis_headline"] == "Rates held"
    assert "video" in saved
    # Receipt survived the whole run and reset/rerun of upload.
    runner.reset("video:rates:upload")
    runner.run()
    assert receipt.is_file() and json.loads(receipt.read_text())["video_id"] == "abc123DEF45"


def test_public_backup_restore_on_failed_rebuild(tmp_path):
    jdir = tmp_path / "job"
    wdir = tmp_path / "reports" / "2026-W52"
    wdir.mkdir(parents=True)
    (wdir / "narrative.md").write_text("GOOD", encoding="utf-8")
    ar._backup_if_public(jdir, wdir)
    (wdir / "narrative.md").write_text("CORRUPT", encoding="utf-8")
    assert ar._restore_public_backup(jdir, wdir) is True
    assert (wdir / "narrative.md").read_text(encoding="utf-8") == "GOOD"


def test_render_fills_desk_cards_and_verify_accepts_evidence(tmp_path, sample_w48):
    reports = tmp_path / "reports"
    w48 = reports / "2026-W48"
    shutil.copytree(sample_w48, w48)
    (w48 / "desks").mkdir()
    (w48 / "desks" / "rates.json").write_text(json.dumps(_desk_doc("2026-W48", "rates", "Derived Headline")), encoding="utf-8")
    (w48 / "overview.json").write_text(json.dumps({
        "headline": "Top", "desk_cards": [{"desk_id": "rates", "thesis_one_liner": "STALE HANDWRITTEN"}],
    }), encoding="utf-8")
    out_dir = tmp_path / "site"
    render.render_public_site(reports, ROOT / "src" / "market_research" / "templates", out_dir, ROOT / "content" / "playbook.md")
    dash = (out_dir / "2026-W48" / "dashboard.html").read_text(encoding="utf-8")
    assert "Derived Headline" in dash and "STALE HANDWRITTEN" not in dash

    res = verify.classify([
        ("??", "reports/2026-W52/edition_notes.json"),
        ("??", "reports/2026-W52/evidence/rates.json"),
        ("??", "reports/2026-W52/evidence/rates.links.json"),
        ("??", "reports/2026-W52/evidence/rates.review.json"),
    ], week="2026-W52", mode="weekly")
    assert not res["errors"] and len(res["ok"]) == 4


def test_parse_agy_stream_real_fixture():
    from market_research.agent_io import parse_agy_stream

    lines = (FIXTURES / "agy_stream.jsonl").read_text(encoding="utf-8").splitlines()
    res = parse_agy_stream(lines, 0)
    assert res.ok is True
    assert res.conversation_id == "00000000-0000-0000-0000-000000000001"
    assert res.tools == 1  # ERROR step does not increment completed tool count
    assert any("Permission denied" in r for r in res.refused)
    assert any("denied_action: command" in r for r in res.refused)


def test_stage_error_is_propagated():
    # Ensure StageError alias works with autopilot runner.
    assert issubclass(StageError, RuntimeError)
