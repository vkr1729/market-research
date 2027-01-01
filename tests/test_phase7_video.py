"""Phase 7 tests: spend alerts (never stop), timeout ledger retention, idempotent upload, quota/login, retakes, film check."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

from market_research import autopilot as ap
from market_research import autopilot_runner as ar
from market_research import cli, spend, voice_check
from market_research.stages import Waiting
from market_research.video import config as vconfig
from market_research.video import gcp, tts, youtube


def test_voice_check_handles_w52_whisper_spacing() -> None:
    assert voice_check.score("one point eight percent", "1 .8 %")["numbers_missing"] == []
    assert voice_check.score("seven thousand four hundred thirty-one", "7 ,431")["numbers_missing"] == []
    assert voice_check.score("eighteen point six five", "18 .65")["numbers_missing"] == []


def test_spend_above_every_level_completes_and_alerts_once(tmp_path: Path) -> None:
    cfg = vconfig.VideoConfig(
        models=vconfig.ModelsConfig(),
        voices=vconfig.VoicesConfig(),
        episode=vconfig.EpisodeConfig(),
        desk_episode=vconfig.DeskEpisodeConfig(),
        cache=vconfig.CacheConfig(),
        youtube=vconfig.YouTubeConfig(),
        gcp_profiles=(vconfig.GcpProfile("sg", "p1", "p1", "SGD", 12.91, 8.0, "unused", enabled=True),),
    )
    ledger = tmp_path / "usage_ledger.jsonl"
    ledger.write_text("", encoding="utf-8")
    alerts: list[tuple[str, str]] = []
    pool = gcp.VertexClientPool(
        cfg,
        ledger_path=ledger,
        client_factory=lambda _p, _l: object(),
        env={"GOOGLE_GENAI_USE_VERTEXAI": "true"},
        alert_levels={"SGD": [8.0, 12.5]},
        on_alert=lambda k, m: alerts.append((k, m)),
    )
    for _ in range(3):
        res, _ = pool.run(kind="tts", model="m", location="us", est_cost=7.0, fn=lambda _c, _p: "ok")
        assert res == "ok"
    # Total spent = 21.0 SGD (> 8.0 and > 12.5), never stopped!
    assert gcp.monthly_spend(ledger, "sg", spend.billing_month(datetime.now(timezone.utc)), currency="SGD") == pytest.approx(21.0)
    assert len(alerts) == 2
    assert "8.00" in alerts[0][1] and "12.50" in alerts[1][1]


def test_timeout_stays_on_ledger_and_rejected_released(tmp_path: Path) -> None:
    cfg = vconfig.VideoConfig(
        models=vconfig.ModelsConfig(),
        voices=vconfig.VoicesConfig(),
        episode=vconfig.EpisodeConfig(),
        desk_episode=vconfig.DeskEpisodeConfig(),
        cache=vconfig.CacheConfig(),
        youtube=vconfig.YouTubeConfig(),
        gcp_profiles=(vconfig.GcpProfile("sg", "p1", "p1", "SGD", 12.91, 8.0, "unused", enabled=True),),
    )
    ledger = tmp_path / "usage_ledger.jsonl"
    ledger.write_text("", encoding="utf-8")
    pool = gcp.VertexClientPool(cfg, ledger_path=ledger, client_factory=lambda _p, _l: object(), env={})

    class _Rejected(RuntimeError):
        code = 400

    with pytest.raises(_Rejected):
        pool.run(kind="tts", model="m", location="us", est_cost=3.0, fn=lambda _c, _p: (_ for _ in ()).throw(_Rejected("bad")))
    assert gcp.monthly_spend(ledger, "sg", spend.billing_month(datetime.now(timezone.utc)), currency="SGD") == pytest.approx(0.0)

    with pytest.raises(TimeoutError):
        pool.run(kind="tts", model="m", location="us", est_cost=5.0, fn=lambda _c, _p: (_ for _ in ()).throw(TimeoutError("slow")))
    assert gcp.monthly_spend(ledger, "sg", spend.billing_month(datetime.now(timezone.utc)), currency="SGD") == pytest.approx(5.0)


def test_missing_or_corrupt_ledger_alerts_and_continues(tmp_path: Path) -> None:
    alerts: list[tuple[str, str]] = []
    cfg = vconfig.VideoConfig(
        models=vconfig.ModelsConfig(), voices=vconfig.VoicesConfig(), episode=vconfig.EpisodeConfig(),
        desk_episode=vconfig.DeskEpisodeConfig(), cache=vconfig.CacheConfig(), youtube=vconfig.YouTubeConfig(),
        gcp_profiles=(vconfig.GcpProfile("sg", "p1", "p1", "SGD", 12.91, 8.0, "unused", enabled=True),),
    )
    missing = tmp_path / "missing.jsonl"
    gcp.VertexClientPool(cfg, ledger_path=missing, client_factory=lambda _p, _l: object(),
                         on_alert=lambda k, m: alerts.append((k, m)))
    assert any("missing" in m for _, m in alerts)

    bad = tmp_path / "bad.jsonl"
    bad.write_text("not json\n{}\n", encoding="utf-8")
    alerts2: list[tuple[str, str]] = []
    pool = gcp.VertexClientPool(cfg, ledger_path=bad, client_factory=lambda _p, _l: object(),
                                on_alert=lambda k, m: alerts2.append((k, m)))
    assert any("corrupt" in m for _, m in alerts2)
    res, _ = pool.run(kind="tts", model="m", location="us", est_cost=1.0, fn=lambda _c, _p: "ok")
    assert res == "ok"


def test_killed_upload_never_uploads_twice(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    video = tmp_path / "final.mp4"
    video.write_bytes(b"mp4")
    thumb = tmp_path / "thumb.jpg"
    thumb.write_bytes(b"jpg")
    srt = tmp_path / "captions.srt"
    srt.write_text("1\n00:00:00,000 --> 00:00:01,000\nhi\n", encoding="utf-8")
    manifest = tmp_path / "published.json"
    inserts: list[dict[str, Any]] = []
    captions_calls = 0

    class _InsertReq:
        def next_chunk(self):
            inserts.append({"ok": True})
            return None, {"id": "AbCdEfGhIj1", "status": {"privacyStatus": "public"}}

    class _CapReq:
        def execute(self):
            nonlocal captions_calls
            captions_calls += 1
            if captions_calls == 1:
                raise RuntimeError("caption boom")
            return {}

    class _FakeYT:
        def videos(self):
            return type("V", (), {"insert": lambda _s, **kw: _InsertReq()})()

        def thumbnails(self):
            return type("T", (), {"set": lambda _s, **kw: type("R", (), {"execute": lambda _r: {}})()})()

        def captions(self):
            return type("C", (), {"insert": lambda _s, **kw: _CapReq()})()

    monkeypatch.setattr(youtube, "_load_youtube_service", lambda _cfg: _FakeYT())
    monkeypatch.setattr(youtube, "_yt_retry", lambda fn, **_kw: fn())
    ycfg = vconfig.YouTubeConfig(default_privacy="public", contains_synthetic_media=True)
    pub1 = youtube.upload_episode(
        video_path=video, thumbnail_path=thumb, captions_path=srt, title="T", description="D",
        tags=["macro"], privacy="public", cfg=ycfg, out_manifest=manifest, week="2026-W52",
    )
    assert pub1["video_id"] == "AbCdEfGhIj1" and pub1["thumbnail_uploaded"] is True and pub1["captions_uploaded"] is False
    assert len(inserts) == 1

    # Re-run after crash/failure: NEVER inserts a second video; retries captions only!
    pub2 = youtube.upload_episode(
        video_path=video, thumbnail_path=thumb, captions_path=srt, title="T", description="D",
        tags=["macro"], privacy="public", cfg=ycfg, out_manifest=manifest, week="2026-W52",
    )
    assert len(inserts) == 1
    assert pub2["captions_uploaded"] is True
    assert "Compliance Audit" not in pub2.get("warning", "")


def test_expired_login_alerts_once_and_quota_waits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    alerts: list[tuple[str, str]] = []
    monkeypatch.setattr(ar.jobs, "JOBS", tmp_path)
    monkeypatch.setattr(ar.publish, "send_message", lambda subj, body, redact=True: alerts.append((subj, body)))

    dv = tmp_path / "2026-W52" / "video" / "desks" / "equities"
    dv.mkdir(parents=True)
    (tmp_path / "2026-W52" / "desks").mkdir(parents=True)
    (tmp_path / "2026-W52" / "desks" / "equities.json").write_text(
        json.dumps({"deck": "D", "video": {"selected_title": "T"}}), encoding="utf-8"
    )

    class _Ctx:
        def now(self):
            return datetime(2027, 1, 2, 10, 0, tzinfo=timezone.utc)

    work = ar.Work(datetime(2026, 12, 25).date(), tmp_path / "job", _Ctx(), reports_dir=tmp_path, shadow=False)
    monkeypatch.setattr(youtube, "upload_episode", lambda **_kw: (_ for _ in ()).throw(youtube.LoginExpired("expired")))
    for _ in range(2):
        with pytest.raises(ar.StageError, match="expired"):
            ar._run_publish_step(work, "upload", "equities")
    assert len(alerts) == 1  # send_once deduplicated!

    monkeypatch.setattr(youtube, "upload_episode", lambda **_kw: (_ for _ in ()).throw(youtube.QuotaExceeded("quotaExceeded")))
    with pytest.raises(Waiting, match="quota"):
        ar._run_publish_step(work, "upload", "equities")


def test_retakes_stop_at_max_takes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    dv = tmp_path / "2026-W52" / "video" / "desks" / "equities"
    dv.mkdir(parents=True)
    calls = 0

    def _fake_mr(args, timeout_s=1800, **_kw):
        nonlocal calls
        calls += 1
        (dv / "asr_qa.json").write_text(json.dumps({
            "flags": [],
            "lines": [{"beat_id": "b1", "turn_index": 0, "match": 0.4, "numbers_missing": ["#5"], "numbers_extra": []}],
        }), encoding="utf-8")
        return type("P", (), {"returncode": 0, "stdout": "", "stderr": ""})()

    monkeypatch.setattr(ar, "_run_mr", _fake_mr)
    work = ar.Work(datetime(2026, 12, 25).date(), tmp_path / "job", None, reports_dir=tmp_path, shadow=False)  # type: ignore[arg-type]
    info = ar._run_retakes(work, "equities", max_takes=3)
    assert calls == 4  # 3 synthesis attempts + 1 rebuild restoring winning take 1
    assert info["retakes"] == 2
    saved = json.loads((dv / "takes.json").read_text(encoding="utf-8"))
    assert saved["b1:t0"] == 1  # kept first tied best take


def test_one_failed_video_does_not_stop_others() -> None:
    stages = ap.build_stages(
        type("W", (), {"reads": lambda *a: (), "writes": lambda *a: (), "do": lambda *a: None})(),
        desks=ap.DESKS, min_desks=4, videos=True,
    )
    by_id = {s.id: s for s in stages}
    eq_key = next(k for k in by_id if "equities" in k and "upload" in k)
    rt_key = next(k for k in by_id if "rates" in k and "upload" in k)
    assert eq_key not in by_id[rt_key].needs
    assert rt_key not in by_id[eq_key].needs


def test_check_film_detects_bad_resolution_loudness_and_black(tmp_path: Path) -> None:
    mp4 = tmp_path / "final.mp4"
    mp4.write_bytes(b"mp4")

    def _fake_run(cmd, **_kw):
        if cmd[0] == "ffprobe":
            return type("P", (), {"returncode": 0, "stdout": json.dumps({"streams": [{"width": 1280, "height": 720, "duration": 10.0}]}), "stderr": ""})()
        return type("P", (), {"returncode": 0, "stdout": "", "stderr": "black_duration:4.0\nfreeze_duration:9.0\nI: -18.5 LUFS\n"})()

    errs = ar._check_film(mp4, 12.0, runner=_fake_run)
    assert any("1280x720" in e for e in errs)
    assert any("duration" in e for e in errs)
    assert any("black" in e for e in errs)
    assert any("frozen" in e for e in errs)
    assert any("loudness" in e for e in errs)


def test_cli_budget_and_video_thumbnail(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    cli.main(["budget"])
    out = capsys.readouterr().out
    assert "Billing month (PT):" in out and "never stops videos" in out

    # Test video-thumbnail delegates to vassets.render_thumbnail.
    from market_research.video import assets as vassets
    called: list[Path] = []
    veo_dir = tmp_path / "video" / "public" / "veo"
    veo_dir.mkdir(parents=True)
    (veo_dir / "equities_hall.mp4").write_bytes(b"mp4")
    monkeypatch.setattr(cli, "ROOT", tmp_path)
    monkeypatch.setattr(cli, "REPORTS", tmp_path / "reports")
    monkeypatch.setattr(ar, "ROOT", tmp_path)
    monkeypatch.setattr(cli.subprocess, "run", lambda cmd, **_kw: Path(cmd[-1]).write_bytes(b"jpg"))
    monkeypatch.setattr(vassets, "render_thumbnail", lambda frame, **kw: (called.append(frame) or (kw["out_png"], kw["out_jpg"])))
    rc = cli.cmd_video("thumbnail", cli.pd.Timestamp("2026-12-25"), args=type("A", (), {"desk": "equities"})())
    assert rc == 0 and len(called) == 1


def test_tts_reads_takes_json_with_take_key_stability() -> None:
    k1 = tts.line_cache_key("m", "Kore", "s", "hello", "h", take=1)
    k1_default = tts.line_cache_key("m", "Kore", "s", "hello", "h")
    k2 = tts.line_cache_key("m", "Kore", "s", "hello", "h", take=2)
    assert k1 == k1_default and k2 != k1
