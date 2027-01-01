"""Targeted regression tests for Round 1 final code-review fixes."""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd
import pytest

from market_research import (
    autopilot as ap,
    autopilot_runner as ar,
    check as check_mod,
    cli,
    evidence,
    history_setups,
    jobs,
    links,
    publish,
    render,
    verify,
    voice_check,
    week_ahead,
)
from market_research.agent_io import AgentResult
from market_research.video import config as vcfg, gcp, tts, youtube


def test_republish_passes_out_dir_and_checks_only_public_embeds(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    reports = tmp_path / "reports"
    wdir = reports / "2026-W52"
    eq_pub = wdir / "video" / "desks" / "equities" / "published.json"
    rt_pub = wdir / "video" / "desks" / "rates" / "published.json"
    eq_pub.parent.mkdir(parents=True)
    rt_pub.parent.mkdir(parents=True)
    eq_pub.write_text(json.dumps({"video_id": "PUBVID12345", "privacy_actual": "public"}), encoding="utf-8")
    rt_pub.write_text(json.dumps({"video_id": "UNLVID12345", "privacy_actual": "unlisted"}), encoding="utf-8")
    jdir = tmp_path / "job"
    jdir.mkdir()

    seen_prune: list[tuple[Path, Path | None]] = []
    seen_gets: list[str] = []

    monkeypatch.setattr(publish, "SITE_DIR", tmp_path / "site")
    monkeypatch.setattr(publish, "build_site", lambda **_kw: ([tmp_path / "site" / "index.html"], "2026-W52"))
    monkeypatch.setattr(publish, "deploy_vercel", lambda *_a, **_kw: {"url": "https://site.example"})
    monkeypatch.setattr(
        youtube,
        "prune_desk_intermediates",
        lambda dv, *, out_dir=None: seen_prune.append((dv, out_dir)) or [],
    )
    monkeypatch.setattr(tts, "prune_tts_cache", lambda _p: [])

    class _FakeResp:
        ok = True
        text = '<iframe src="https://www.youtube-nocookie.com/embed/PUBVID12345"></iframe>'

    import requests

    monkeypatch.setattr(requests, "get", lambda url, **_kw: (seen_gets.append(url), _FakeResp())[1])
    monkeypatch.setattr(
        vcfg,
        "load_video_config",
        lambda: vcfg.VideoConfig(
            models=vcfg.ModelsConfig(),
            voices=vcfg.VoicesConfig(),
            episode=vcfg.EpisodeConfig(),
            cache=vcfg.CacheConfig(),
            youtube=vcfg.YouTubeConfig(),
            gcp_profiles=(),
        ),
    )

    work = ar.Work(date(2026, 12, 25), jdir, None, reports_dir=reports, shadow=False, desks=("equities", "rates"))  # type: ignore[arg-type]
    out = ar._run_publish_step(work, "republish", None)
    assert out["desks"] == ["equities", "rates"]
    assert seen_gets == ["https://site.example/2026-W52/equities.html"]
    assert len(seen_prune) == 2 and all(out_dir is not None for _, out_dir in seen_prune)


def test_review_zero_news_creates_links_json(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wdir = tmp_path / "2026-W52"
    (wdir / "desks").mkdir(parents=True)
    (wdir / "evidence").mkdir(parents=True)
    (wdir / "desks" / "rates.json").write_text("{}", encoding="utf-8")
    (wdir / "evidence" / "rates.json").write_text('{"claims":[]}', encoding="utf-8")
    monkeypatch.setattr(ar.desks_mod, "check_desk", lambda _w, _d: ([], []))
    monkeypatch.setattr(ar.desks_mod, "audit_desk_file", lambda _w, _d: ([], []))
    monkeypatch.setattr(ar.desks_mod, "check_desk_links", lambda _w, _d: ([], []))

    class _Ctx:
        notes: list[Any] = []

        def agent(self, _p: str, **_kw: Any) -> AgentResult:
            return AgentResult(
                ok=True,
                reason="ok",
                structured={"verdicts": [], "missing_items": []},
                conversation_id="c1",
            )

        def note(self, *_a: Any, **_kw: Any) -> None:
            pass

    ar._review_desk_evidence(_Ctx(), wdir, "rates", writer_model=None, reviewer_model=None)  # type: ignore[arg-type]
    assert (wdir / "evidence" / "rates.links.json").is_file()
    assert (wdir / "evidence" / "rates.review.json").is_file()


def test_deploy_vercel_preserves_emailed_week(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state_file = tmp_path / "publish.json"
    state_file.write_text(json.dumps({"emailed_week": "2026-W52"}), encoding="utf-8")
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text("ok", encoding="utf-8")

    class _Resp:
        ok = True

        def raise_for_status(self) -> None:
            pass

        def json(self) -> dict[str, Any]:
            return {"id": "dep1", "url": "dep.vercel.app", "readyState": "READY", "alias": ["site.example"]}

    class _Sess:
        headers: dict[str, str] = {}

        def __enter__(self) -> _Sess:
            return self

        def __exit__(self, *_a: Any) -> None:
            pass

        def post(self, *_a: Any, **_kw: Any) -> _Resp:
            return _Resp()

        def get(self, *_a: Any, **_kw: Any) -> _Resp:
            return _Resp()

    monkeypatch.setenv("VERCEL_TOKEN", "tok")
    monkeypatch.setattr(publish.requests, "Session", lambda: _Sess())
    monkeypatch.setattr(publish, "_clear_sso_protection", lambda *_a, **_kw: False)
    out = publish.deploy_vercel(site, latest_week="2026-W53", state_path=state_file, env_file=None)
    saved = json.loads(state_file.read_text(encoding="utf-8"))
    assert saved["emailed_week"] == "2026-W52"
    assert out["emailed_week"] == "2026-W52"
    assert out["latest_week"] == "2026-W53"


def test_publish_blockers_and_render_respect_excluded_desks(tmp_path: Path) -> None:
    wdir = tmp_path / "2026-W52"
    (wdir / "desks").mkdir(parents=True)
    (wdir / "snapshot.json").write_text("{}", encoding="utf-8")
    (wdir / "narrative.md").write_text("ok", encoding="utf-8")
    (wdir / "overview.json").write_text("{}", encoding="utf-8")
    (wdir / "desks" / "rates.json").write_text("{}", encoding="utf-8")
    blockers = check_mod.publish_blockers(wdir, strict=False, min_desks=4, excluded_desks=["rates", "equities"])
    assert any("only 0 desk(s) ready (need >= 4)" in b for b in blockers)


def test_history_daily_partial_fetch_and_empty_outage_preserve_cache(tmp_path: Path) -> None:
    cache = tmp_path / "history"
    all_syms = tuple(history_setups.SYMBOLS)
    idx_full = pd.to_datetime(["2026-12-10", "2026-12-18"])
    full_df = pd.DataFrame({k: [100.0, 101.0] for k in all_syms}, index=idx_full)

    # Partial full fetch does NOT stamp last_full_month.
    partial = cli._load_history_daily(
        pd.Timestamp("2026-12-18"),
        cache,
        fetcher=lambda _i, _s, _e: pd.DataFrame({"spx": [100.0]}, index=pd.to_datetime(["2026-12-18"])),
    )
    assert len(partial) == 1
    meta = json.loads((cache / "meta.json").read_text(encoding="utf-8"))
    assert "last_full_month" not in meta

    # Complete full fetch stamps last_full_month and backfill does not truncate newer rows.
    df = cli._load_history_daily(pd.Timestamp("2026-12-18"), cache, fetcher=lambda _i, _s, _e: full_df)
    assert len(df) == 2
    backfill = cli._load_history_daily(pd.Timestamp("2026-12-11"), cache, fetcher=lambda _i, _s, _e: pd.DataFrame())
    assert backfill.index.max() == pd.Timestamp("2026-12-10")
    persisted = pd.read_csv(cache / "yahoo_daily.csv", index_col=0, parse_dates=True)
    assert persisted.index.max() == pd.Timestamp("2026-12-18")

    # Next month empty full fetch keeps existing cache intact.
    kept = cli._load_history_daily(pd.Timestamp("2027-01-01"), cache, fetcher=lambda _i, _s, _e: pd.DataFrame())
    assert len(kept) == 2

    # Backfill full fetch for an earlier month must not truncate newer cached rows or regress last_full_month.
    back_df = pd.DataFrame({k: [90.0] for k in all_syms}, index=pd.to_datetime(["2026-11-20"]))
    cli._load_history_daily(pd.Timestamp("2026-11-27"), cache, fetcher=lambda _i, _s, _e: back_df)
    persisted2 = pd.read_csv(cache / "yahoo_daily.csv", index_col=0, parse_dates=True)
    assert persisted2.index.max() == pd.Timestamp("2026-12-18")
    assert json.loads((cache / "meta.json").read_text(encoding="utf-8"))["last_full_month"] == "2026-12"


def test_fetch_history_context_maps_lowercase_fred_liq_and_scales_wlrral(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, list[tuple[str, float]]] = {}
    all_syms = tuple(history_setups.SYMBOLS)
    idx = pd.to_datetime(["2026-12-18", "2026-12-25"])
    daily = pd.DataFrame({k: [100.0, 101.0] for k in all_syms}, index=idx)
    monkeypatch.setattr(cli, "_load_history_daily", lambda *_a, **_kw: daily)
    monkeypatch.setattr(
        "market_research.history.align",
        lambda ws: (seen.update(ws) or (["2026-12-18", "2026-12-25"], ws)),
    )
    monkeypatch.setattr(history_setups, "build", lambda _w, _a: [])
    fred_liq = pd.DataFrame(
        {"walcl": [7000000.0, 7001000.0], "wdtgal": [800000.0, 810000.0], "wlrral": [150000.0, 140000.0]},
        index=idx,
    )
    cli._fetch_history_context(pd.Timestamp("2026-12-25"), tmp_path, fred_liq=fred_liq)
    assert seen["tga"][-1][1] == pytest.approx(810000.0)
    assert seen["rrp"][-1][1] == pytest.approx(140.0)


def test_gcp_pacific_billing_month_and_factory_error_no_phantom_spend(tmp_path: Path) -> None:
    ledger = tmp_path / "ledger.jsonl"
    prof = vcfg.GcpProfile("sg", "proj", "proj", "SGD", 10.0, 20.0, "unused", enabled=True, stop_at_limit=True)
    # 2027-05-01T04:00:00Z is 2027-04-30 21:00 PDT -> belongs to April (2027-04), not May (2027-05).
    ts = datetime(2027, 5, 1, 4, 0, tzinfo=timezone.utc)
    gcp.record_usage(ledger, profile=prof, kind="tts", model="m", location="global", est_cost=1.5, ts=ts)
    assert gcp.monthly_spend(ledger, "sg", "2027-04", currency="SGD") == pytest.approx(1.5)
    assert gcp.monthly_spend(ledger, "sg", "2027-05", currency="SGD") == pytest.approx(0.0)

    # Factory error must not leave a reservation row on the ledger.
    alerts: list[str] = []
    cfg = vcfg.VideoConfig(
        models=vcfg.ModelsConfig(), voices=vcfg.VoicesConfig(), episode=vcfg.EpisodeConfig(),
        cache=vcfg.CacheConfig(), youtube=vcfg.YouTubeConfig(), gcp_profiles=(prof,),
    )
    pool = gcp.VertexClientPool(
        cfg,
        ledger_path=ledger,
        client_factory=lambda _p, _l: (_ for _ in ()).throw(RuntimeError("missing ADC")),
        env={},
        on_alert=lambda k, _m: alerts.append(k),
    )
    with pytest.raises(RuntimeError, match="missing ADC"):
        pool.run(kind="tts", model="m", location="global", est_cost=2.0, fn=lambda _c, _p: "x", month="2027-04")
    assert len(ledger.read_text(encoding="utf-8").splitlines()) == 1

    # TimeoutError stays committed on the ledger (may still be billed).
    pool2 = gcp.VertexClientPool(cfg, ledger_path=ledger, client_factory=lambda _p, _l: "c", env={})
    with pytest.raises(TimeoutError):
        pool2.run(
            kind="tts",
            model="m",
            location="global",
            est_cost=2.0,
            fn=lambda _c, _p: (_ for _ in ()).throw(TimeoutError("deadline")),
            month="2027-04",
        )
    assert gcp.monthly_spend(ledger, "sg", "2027-04", currency="SGD") == pytest.approx(3.5)


def test_tts_hints_and_voice_check_sign_flip() -> None:
    hints = {"bp": "basis point", "bps": "basis points", "pp": "percentage point"}
    out = tts._apply_hints("moved 12bp, 3.5bps, and 0.5pp", hints)
    assert out == "moved 12 basis point, 3.5 basis points, and 0.5 percentage point"
    sc = voice_check.score("down -1.8%", "up 1.8%")
    assert sc["numbers_missing"] or sc["numbers_extra"] or sc["match"] < 1.0
    # Round 2 regressions: post-BIG "point" must not crash with ':g' sci-notation, and ranges stay split.
    assert voice_check.tokens("two million point five")
    assert voice_check.tokens("one point two billion point three")
    assert "percentminus" not in voice_check.tokens("10%-12%")


def test_round2_spend_evidence_jobs_and_svg_regressions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from market_research import spend

    class _StrCodeErr(Exception):
        code = "RESOURCE_EXHAUSTED"

    class _Code402Err(Exception):
        code = 402

    assert spend.http_code(_StrCodeErr()) == 429
    assert spend.surely_unbilled(_StrCodeErr())
    assert spend.surely_unbilled(_Code402Err())

    assert [f.text for f in evidence.figures("May 5 percent rally")] == ["5 percent"]
    assert [f.text for f in evidence.figures("Spent $5.2m")] == ["$5.2m"]
    ap_figs = evidence.figures("April 10-12% move")
    assert len(ap_figs) == 1 and ap_figs[0].value == 12.0 and not ap_figs[0].signed
    # Malformed URL must not crash annotate().
    html_out = evidence.annotate(
        "Read more.", "p1", "rates",
        [{"id": "c1", "kind": "news", "where": "p1", "span": "more", "url": "https://[invalid"}],
    )
    assert "more" in html_out

    assert not render._is_safe_svg('<svg><rect style="fill:\\75rl(https://evil.example)"/></svg>')

    # Shadow autopilot jobs must never block live is_busy().
    monkeypatch.setattr(
        jobs,
        "list_jobs",
        lambda: [{"id": "autopilot-2026-W53-shadow", "kind": "autopilot", "shadow": True, "state": "waiting", "pid": None}],
    )
    assert not jobs.is_busy()

    # External HTTP >= 400 responses from preflight.py are warnings, not hard browser faults.
    site = tmp_path / "site"
    (site / "2026-W53").mkdir(parents=True)
    (site / "index.html").write_text("ok", encoding="utf-8")
    (site / "2026-W53" / "dashboard.html").write_text("ok", encoding="utf-8")
    res = ar._check_browser(
        tmp_path / "job", tmp_path / "reports", site, "2026-W53",
        checker=lambda _s, pages, _sh: {
            p: (["1280px: outside file failed (404): https://cdn.example/x"] if p == "index.html" else []) for p in pages
        },
    )
    assert res["ok"] is True and res["warnings"]


def test_evidence_and_links_edge_cases() -> None:
    figs = evidence.figures("Raised $50M, March 5%, rose .5% or 3.2 percent.")
    texts = [f.text for f in figs]
    assert "$50M" in texts
    assert "5%" in texts
    assert ".5%" in texts
    assert "3.2 percent" in texts

    # Info/userinfo URLs and NAT64 IPv6 must be refused.
    assert links.check_link("https://user:pass@example.com/a", "q", get=lambda *_a, **_k: None, resolve=lambda _h: ["93.184.216.34"])[0] == "refused"
    assert not links.public_url("https://example.com/a", resolve=lambda _h: ["64:ff9b::127.0.0.1"])

    class _Resp:
        status_code = 200
        encoding = "ISO-8859-1"
        headers = {"Content-Type": "text/html"}

        def __enter__(self) -> _Resp:
            return self

        def __exit__(self, *_a: Any) -> None:
            pass

        def iter_content(self, _n: int):
            yield "S&P fell −1.5%".encode("utf-8")

    st, _ = links.check_link("https://example.com/a", "fell −1.5%", get=lambda *_a, **_k: _Resp(), resolve=lambda _h: ["93.184.216.34"])
    assert st == "verified"


def test_week_ahead_edge_cases() -> None:
    up = week_ahead.treasury_upcoming(
        [
            {"competitiveAuctionCloseDate": None, "securityTerm": "10-Year", "securityType": "Note"},
            {"competitiveAuctionCloseDate": "2027-01-05", "securityTerm": "20-Year", "securityType": "Bond", "offeringAmount": 0},
        ],
        date(2027, 1, 1),
        date(2027, 1, 10),
    )
    assert len(up) == 1 and up[0]["importance"] == 3 and "size_bn" not in up[0]["details"]

    res = week_ahead.treasury_results(
        [
            {
                "competitiveAuctionCloseDate": "2027-01-02",
                "securityTerm": "2-Year",
                "securityType": "FRN",
                "subtotalCompetitiveParAwardedInsideOfOfferingAmount": 100,
                "highDiscountMargin": 0.12,
            },
            {
                "competitiveAuctionCloseDate": "2027-01-02",
                "securityTerm": "10-Year",
                "securityType": "Note",
                "subtotalCompetitiveParAwardedInsideOfOfferingAmount": 100,
                "highYield": 0.0,
                "offeringAmount": 39e9,
            },
        ],
        date(2027, 1, 1),
        date(2027, 1, 5),
    )
    assert len(res) == 1 and res[0]["high_yield_pct"] == 0.0

    ics = (
        "BEGIN:VEVENT\nDTSTART:20270105T133000Z\nSUMMARY:GDP by County, 2025\nEND:VEVENT\n"
    )
    evs = week_ahead.bea_events(ics, date(2027, 1, 1), date(2027, 1, 10))
    assert evs and evs[0]["importance"] == 1


def test_render_svg_safety_and_history_svg_finite() -> None:
    assert render._is_safe_svg('<svg viewBox="0 0 10 10"><rect width="10" height="10" fill="url(#g1)"/></svg>')
    assert not render._is_safe_svg('<svg:svg xmlns:svg="http://www.w3.org/2000/svg"><svg:script>x</svg:script></svg:svg>')
    assert not render._is_safe_svg('<svg><animate attributeName="x"/></svg>')
    assert not render._is_safe_svg('<svg><rect fill="url(//evil.example/x.svg)"/></svg>')
    assert not render._is_safe_svg('<!DOCTYPE svg><svg></svg>')
    svg = render._history_svg({
        "enough": True,
        "median": 2.0,
        "outcome_kind": "pct",
        "cases": [{"week": "bad", "move": float("nan")}, {"week": "good", "move": True}, {"week": "2020-W12", "move": 4.0}],
    })
    assert "2020-W12" in svg and "bad" not in svg and "good" not in svg


def test_jobs_guard_symlink_and_verify_rename_copy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Verify rename emits deletion for source path, while copy does not.
    class _CP:
        stdout = "R  new.md\0old.md\0C  copy.md\0orig.md\0"

    monkeypatch.setattr(verify.subprocess, "run", lambda *_a, **_kw: _CP())
    ch = verify.git_changes(tmp_path)
    assert ("D", "old.md") in ch
    assert ("D", "orig.md") not in ch

    # Guard._is_allowed rejects symlinks pointing outside allowed writable set.
    allowed_dir = tmp_path / "allowed"
    secret = tmp_path / "secret.txt"
    allowed_dir.mkdir()
    secret.write_text("nope", encoding="utf-8")
    link = allowed_dir / "escape.txt"
    link.symlink_to(secret)
    g = jobs.Guard(tmp_path, [allowed_dir])
    assert not g._is_allowed(link)


def test_check_film_handles_na_duration_and_missing_lufs(tmp_path: Path) -> None:
    mp4 = tmp_path / "final.mp4"
    mp4.write_bytes(b"mp4")

    def _runner(cmd: list[str], **_kw: Any) -> Any:
        if cmd[0] == "ffprobe" and "stream=width" in " ".join(cmd):
            return type("P", (), {"returncode": 0, "stdout": json.dumps({"streams": [{"width": 1920, "height": 1080, "duration": "N/A"}]}), "stderr": ""})()
        if cmd[0] == "ffprobe":
            return type("P", (), {"returncode": 0, "stdout": json.dumps({"format": {"duration": "10.0"}}), "stderr": ""})()
        return type("P", (), {"returncode": 0, "stdout": "", "stderr": "no loudness here"})()

    errs = ar._check_film(mp4, 10.0, runner=_runner)
    assert errs == ["could not measure integrated loudness (LUFS)"]


def test_tick_sets_terminal_state_when_not_waiting(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    reports = tmp_path / "reports"
    reports.mkdir()
    monkeypatch.setattr(ar, "REPORTS", reports)
    monkeypatch.setattr(ar, "load_config", lambda: {
        "autopilot": {"mode": "shadow", "min_quota_pct": 15, "min_desks": 1, "max_hours": 1},
        "models": {"writer": "", "reviewer": ""},
        "video": {"enabled": False},
    })
    monkeypatch.setattr(jobs, "JOBS", tmp_path / "jobs")
    monkeypatch.setattr(jobs, "current", lambda: None)
    monkeypatch.setattr(jobs, "load_settings", lambda: {"agy": {"accounts": ["a1"]}})
    monkeypatch.setattr(jobs, "write_status", lambda *_a, **_kw: None)
    monkeypatch.setattr(ar, "_send_alert", lambda *_a, **_kw: None)
    monkeypatch.setattr(ap, "build_stages", lambda *_a, **_kw: [])
    monkeypatch.setattr(ap, "alerts", lambda *_a, **_kw: [])

    class _FakeRunner:
        def __init__(self, *_a: Any, **_kw: Any) -> None:
            pass

        def run(self) -> Any:
            return type("O", (), {
                "done": ["publish"],
                "waiting": {},
                "failed": {},
                "blocked": [],
                "gone": {},
                "resume_after": None,
                "finished": lambda *_a: True,
            })()

    monkeypatch.setattr(ar, "Runner", _FakeRunner)
    res = ar.tick(asof=date(2026, 12, 25), shadow=True, reports_dir=reports)
    assert res["status"] == "done"


def test_align_manifest_whisper_enabled_and_acronym_scoring(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import sys
    import types
    import wave

    from market_research.video import align

    lines_dir = tmp_path / "lines"
    lines_dir.mkdir()
    wav_path = lines_dir / "line.wav"
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(48000)
        wf.writeframes(b"\x00\x00" * 4800)

    manifest = {
        "week": "2026-W52",
        "turns": [{
            "act": 1,
            "beat_id": "b1",
            "turn_index": 0,
            "speaker": "narrator",
            "display_text": "SOFR held near IORB at 4.30%.",
            "spoken_text": "SOFR held near IORB at 4.30%.",
            "wav": "line.wav",
            "gap_after_ms": 0,
        }],
    }

    class _W:
        def __init__(self, word: str, start: float, end: float) -> None:
            self.word, self.start, self.end = word, start, end

    class _Seg:
        words = [
            _W("SOFR", 0.0, 0.02),
            _W("held", 0.02, 0.04),
            _W("near", 0.04, 0.06),
            _W("IORB", 0.06, 0.07),
            _W("at", 0.07, 0.08),
            _W("4.30%.", 0.08, 0.1),
        ]

    class _FakeModel:
        def __init__(self, *_a: Any, **_kw: Any) -> None:
            pass

        def transcribe(self, *_a: Any, **_kw: Any) -> tuple[list[_Seg], None]:
            return [_Seg()], None

    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=_FakeModel))
    ep_cfg = vcfg.EpisodeConfig(pronounce_hints={"SOFR": "so-fur", "IORB": "I-O-R-B"})
    align.align_manifest(manifest, tmp_path, ep_cfg, use_whisper=True)
    qa = json.loads((tmp_path / "asr_qa.json").read_text(encoding="utf-8"))
    assert qa["whisper_enabled"] is True
    assert qa["lines"][0]["match"] == 1.0
