"""Offline unit tests for Phase 2–4 video modules (TTS cache, alignment, thumb, audio mix, YT, embed)."""

from __future__ import annotations

import json
import wave
from pathlib import Path

from market_research.video import align, assets, audio_mix, config as vconfig, tts, youtube


def test_tts_cache_key_changes_with_hints_and_spoken_text():
    k1 = tts.line_cache_key("gemini-3.8-flash-tts", "Charon", "calm", "SOFR is steady.", "h1")
    k2 = tts.line_cache_key("gemini-3.8-flash-tts", "Charon", "calm", "SOFR is steady.", "h2")
    k3 = tts.line_cache_key("gemini-3.8-flash-tts", "Charon", "calm", "So-fur is steady.", "h1")
    assert len({k1, k2, k3}) == 3
    assert tts.estimate_tts_cost_sgd("hello world " * 20, "SGD") > 0


def test_align_projection_srt_and_chapters(tmp_path: Path):
    asr = [
        {"word": "Sofer", "start": 0.1, "end": 0.5},
        {"word": "hit", "start": 0.5, "end": 0.7},
        {"word": "15", "start": 0.7, "end": 1.0},
        {"word": "bps", "start": 1.0, "end": 1.3},
    ]
    projected, mismatches = align.project_word_timings(
        asr, "SOFR hit 15 bp", line_start_s=2.0, line_duration_s=1.5
    )
    assert [w["word"] for w in projected] == ["SOFR", "hit", "15", "bp"]
    assert projected[0]["start_s"] == 2.1
    assert mismatches

    srt = align.build_srt([
        {"word": "SOFR", "start_s": 0.0, "end_s": 0.4, "beat_id": "b1"},
        {"word": "spread", "start_s": 0.4, "end_s": 0.8, "beat_id": "b1"},
    ])
    assert "00:00:00,000 --> 00:00:00,800" in srt
    assert "SOFR spread" in srt

    ch = align.build_chapters([
        {"act": 1, "chapter_title": "Hook <1>", "start_s": 0.0},
        {"act": 2, "chapter_title": "Too Close", "start_s": 5.0},
        {"act": 3, "chapter_title": "Rates & Vol", "start_s": 42.0},
    ])
    assert ch == "00:00 Hook 1\n00:42 Rates & Vol\n"


def test_render_thumbnail_outputs_png_and_small_jpg(tmp_path: Path):
    from PIL import Image

    bg = tmp_path / "bg.jpg"
    Image.new("RGB", (1920, 1080), (16, 22, 36)).save(bg, "JPEG")
    png, jpg = assets.render_thumbnail(
        bg, hook_words="5% VS RISK-ON", badge_text="+5/8",
        out_png=tmp_path / "thumbnail.png", out_jpg=tmp_path / "video_thumb.jpg",
    )
    assert png.exists() and jpg is not None and jpg.exists()
    assert jpg.stat().st_size <= 200_000


def test_audio_mix_produces_exact_frame_aligned_samples(tmp_path: Path):
    lines = tmp_path / "lines"
    lines.mkdir()
    sr = 48000
    n_s = 24000  # 0.5s
    wav_p = lines / "a1_b1_t0_strategist.wav"
    with wave.open(str(wav_p), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(bytes(n_s * 4))

    total_samples = 48000 * 2  # exactly 48 frames @ 24fps
    tl = {
        "sample_rate": sr,
        "total_samples": total_samples,
        "turns": [
            {"act": 1, "start_sample": 0, "wav": wav_p.name},
            {"act": 2, "start_sample": 26000, "wav": wav_p.name},
        ],
    }
    mix = audio_mix.build_final_mix(tl, tmp_path)
    with wave.open(str(mix), "rb") as wf:
        assert wf.getframerate() == 48000
        assert wf.getnchannels() == 2
        assert wf.getnframes() == total_samples


def test_youtube_sanitization_and_dry_run(tmp_path: Path):
    assert youtube.sanitize_text("Bad <tag> Title", 100) == "Bad tag Title"
    tags = youtube.trim_tags(["a", "macro", "Macro", "multi word tag", "x" * 120])
    assert tags == ["macro", "multi word tag"]
    desc = youtube.build_description(
        summary="Test <summary>", chapters_text="00:00 Hook", dashboard_url="https://example.com", week="2026-W52"
    )
    assert "<" not in desc and ">" not in desc
    res = youtube.upload_episode(
        video_path=tmp_path / "missing.mp4", thumbnail_path=None, captions_path=None,
        title="5% Yields <vs> +5", description=desc, tags=tags, privacy="unlisted",
        cfg=vconfig.YouTubeConfig(), out_manifest=tmp_path / "published.json", week="2026-W52", dry_run=True,
    )
    assert res["dry_run"] is True
    assert res["contains_synthetic_media"] is True
    assert "<" not in res["title"]
    assert not (tmp_path / "published.json").exists()
    assert json.dumps(res)


def test_tts_style_passthrough_usage_metadata_and_short_fade(tmp_path: Path, monkeypatch):
    import io
    import pytest
    from market_research.video import gcp

    # Build a tiny valid 10ms mono 24kHz WAV (triggers dur < 0.016s fade guard)
    raw_buf = io.BytesIO()
    with wave.open(raw_buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(24000)
        wf.writeframes(bytes(240 * 2))
    raw_wav_bytes = raw_buf.getvalue()

    captured: dict = {}

    class FakeInline:
        data = raw_wav_bytes

    class FakePart:
        inline_data = FakeInline()

    class FakeContent:
        parts = [FakePart()]

    class FakeCandidate:
        content = FakeContent()

    class FakeUsage:
        prompt_token_count = 12
        candidates_token_count = 40
        total_token_count = 52

    class FakeResp:
        candidates = [FakeCandidate()]
        usage_metadata = FakeUsage()

    class FakeModels:
        def generate_content(self, *, model, contents, config):
            captured["model"] = model
            captured["contents"] = contents
            captured["config"] = config
            return FakeResp()

    class FakeClient:
        models = FakeModels()

    cfg = vconfig.VideoConfig(
        models=vconfig.ModelsConfig(),
        voices=vconfig.VoicesConfig(strategist="Charon", strategist_style="measured institutional tone"),
        episode=vconfig.EpisodeConfig(),
        cache=vconfig.CacheConfig(tts_cache_dir=str(tmp_path / "tts_cache")),
        youtube=vconfig.YouTubeConfig(),
        gcp_profiles=(
            vconfig.GcpProfile("acct2_sg", "p2", "p2", "SGD", 12.91, 8.0, "unused", enabled=True),
        ),
    )
    pool = gcp.VertexClientPool(
        cfg, ledger_path=tmp_path / "ledger.jsonl", client_factory=lambda _p, _l: FakeClient(), env={}
    )
    script = {
        "week": "2026-W52",
        "acts": [{
            "act": 1,
            "chapter_title": "Hook",
            "beats": [{
                "beat_id": "a1_b1",
                "turns": [{
                    "speaker": "strategist",
                    "display_text": "10Y 5.04%",
                    "spoken_text": "ten year yield hit five point zero four percent",
                }],
            }],
        }],
    }
    monkeypatch.setattr(tts, "ROOT", Path("/"))
    manifest = tts.synthesize_script_turns(script, cfg, tmp_path / "out", pool=pool)
    sent_contents = captured["contents"]
    assert isinstance(sent_contents, list)
    sm = sent_contents[0].parts[0].speech_metadata
    assert sm.speaker == "strategist"
    assert sm.style == "measured institutional tone"
    assert manifest["turns"][0]["usage_metadata"]["total_token_count"] == 52
    assert manifest["usage_totals"]["total_token_count"] == 52
    # Cost recorded using spoken_text USD -> SGD conversion
    ledger_row = json.loads((tmp_path / "ledger.jsonl").read_text().splitlines()[0])
    assert ledger_row["est_cost"] == pytest.approx(
        gcp.convert_usd(tts.estimate_tts_cost_usd("ten year yield hit five point zero four percent"), "SGD")
    )

    # Empty candidates raises clearly instead of IndexError
    class EmptyResp:
        candidates = []

    class EmptyModels:
        def generate_content(self, **_kw):
            return EmptyResp()

    with pytest.raises(RuntimeError, match="missing candidates"):
        tts._synth_one_vertex(type("C", (), {"models": EmptyModels()})(), "m", "Charon", "", "hi")


def test_align_srt_wrapping_and_chapters_sorting(caplog):
    # First line breaks early at 35 chars, leaving a 12-char word that must wrap onto cue 2 (never >42 chars).
    words = [
        {"word": "a" * 20, "start_s": 0.0, "end_s": 0.3, "beat_id": "b1"},
        {"word": "b" * 14, "start_s": 0.3, "end_s": 0.6, "beat_id": "b1"},
        {"word": "c" * 20, "start_s": 0.6, "end_s": 0.9, "beat_id": "b1"},
        {"word": "d" * 18, "start_s": 0.9, "end_s": 1.2, "beat_id": "b1"},
        {"word": "e" * 12, "start_s": 1.2, "end_s": 1.5, "beat_id": "b1"},
    ]
    srt = align.build_srt(words, max_chars=42, max_lines=2)
    for block in srt.strip().split("\n\n"):
        lines = block.splitlines()[2:]
        assert len(lines) <= 2
        assert all(len(ln) <= 42 for ln in lines)

    with caplog.at_level("WARNING"):
        ch = align.build_chapters([
            {"act": 3, "chapter_title": "Third", "start_s": 40.0},
            {"act": 1, "chapter_title": "First", "start_s": 0.0},
            {"act": 2, "chapter_title": "Second", "start_s": 20.0},
        ])
    assert ch == "00:00 First\n00:20 Second\n00:40 Third\n"
    caplog.clear()
    with caplog.at_level("WARNING"):
        ch2 = align.build_chapters([
            {"act": 1, "chapter_title": "Only One", "start_s": 0.0},
            {"act": 2, "chapter_title": "Too Early", "start_s": 5.0},
        ])
    assert ch2 == "00:00 Only One\n"
    assert any(">= 3 chapters" in r.message for r in caplog.records)


def test_veo_cache_key_includes_dur_resolution_and_thumbnail_long_word(tmp_path: Path, monkeypatch):
    from market_research.video import gcp

    calls: list[dict] = []

    class FakeVid:
        video_bytes = b""

    class FakeOp:
        done = True
        error = None

    monkeypatch.setattr(assets, "ROOT", tmp_path)
    monkeypatch.setattr(assets, "transcode_veo_clip", lambda src, dst, **_kw: (dst.parent.mkdir(parents=True, exist_ok=True), dst.write_bytes(src.read_bytes()), dst)[2])

    cfg = vconfig.VideoConfig(
        models=vconfig.ModelsConfig(veo="veo-3.1-fast-generate-001"),
        voices=vconfig.VoicesConfig(),
        episode=vconfig.EpisodeConfig(),
        cache=vconfig.CacheConfig(veo_cache_dir="cache/veo"),
        youtube=vconfig.YouTubeConfig(),
        gcp_profiles=(vconfig.GcpProfile("acct2_sg", "p2", "p2", "SGD", 12.91, 8.0, "unused", enabled=True),),
    )

    class FakePool(gcp.VertexClientPool):
        def run(self, **kw):
            calls.append(kw)
            return b"fake-mp4", cfg.gcp_profiles[0]

    pool = FakePool(cfg, ledger_path=tmp_path / "ledger.jsonl", env={})
    p720 = assets.ensure_veo_clip("opening_horizon", pool, cfg, duration_seconds=6, resolution="720p")
    p1080 = assets.ensure_veo_clip("opening_horizon", pool, cfg, duration_seconds=8, resolution="1080p")
    assert p720 != p1080
    assert "6s_720p" in p720.name
    assert "8s_1080p" in p1080.name
    assert calls[0]["est_cost_usd"] == 0.6
    assert calls[1]["est_cost_usd"] == 0.8

    from PIL import Image

    bg = tmp_path / "bg.jpg"
    Image.new("RGB", (1920, 1080), (16, 22, 36)).save(bg, "JPEG")
    png, _ = assets.render_thumbnail(
        bg, hook_words="SUPERCALIFRAGILISTICEXPIALIDOCIOUS RISK-ON", badge_text="EXTRAORDINARY+5/8",
        out_png=tmp_path / "long.png",
    )
    assert png.exists()


def test_audio_mix_silent_loudnorm_bypass_and_format_guard(tmp_path: Path):
    import pytest

    lines = tmp_path / "lines"
    lines.mkdir()
    sr = 48000
    silent_wav = lines / "silent.wav"
    with wave.open(str(silent_wav), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(bytes(sr * 4))  # 1s pure silence -> loudnorm prints -inf / inf

    tl = {
        "sample_rate": sr,
        "total_samples": sr * 2,
        "turns": [{"act": 1, "start_sample": 0, "wav": silent_wav.name}],
    }
    mix = audio_mix.build_final_mix(tl, tmp_path)
    with wave.open(str(mix), "rb") as wf:
        assert (wf.getnchannels(), wf.getsampwidth(), wf.getframerate()) == (2, 2, sr)
        assert wf.getnframes() == sr * 2
    assert not list(tmp_path.glob("_speech_bus_*.wav"))
    assert not list(tmp_path.glob("_pre_master_*.wav"))

    mono_wav = lines / "mono.wav"
    with wave.open(str(mono_wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(bytes(24000 * 2))
    with pytest.raises(ValueError, match="Expected stereo 16-bit"):
        audio_mix.stitch_speech_bus(
            {"sample_rate": sr, "total_samples": sr, "turns": [{"act": 1, "start_sample": 0, "wav": mono_wav.name}]},
            lines,
            tmp_path / "bus.wav",
        )


def test_youtube_trim_tags_non_string_thumb_limit_and_partial_upload_safety(tmp_path: Path, monkeypatch):
    import pytest

    assert youtube.trim_tags([None, True, False, 42, "a", "x" * 101, "macro", "Macro", "  <rates>  "]) == [
        "42", "macro", "rates"
    ]

    big_thumb = tmp_path / "big.png"
    big_thumb.write_bytes(b"\x00" * (youtube.MAX_THUMBNAIL_BYTES + 1))
    with pytest.raises(ValueError, match="2 MB limit"):
        youtube.upload_episode(
            video_path=tmp_path / "v.mp4", thumbnail_path=big_thumb, captions_path=None,
            title="Test", description="Desc", tags=["macro"], privacy="unlisted",
            cfg=vconfig.YouTubeConfig(), out_manifest=tmp_path / "published.json", week="2026-W52", dry_run=True,
        )

    # Thumbnail failure after videos.insert must STILL persist published.json
    vid_file = tmp_path / "v.mp4"
    vid_file.write_bytes(b"mp4")
    small_thumb = tmp_path / "ok.jpg"
    small_thumb.write_bytes(b"jpg")

    class FakeInsertReq:
        def next_chunk(self):
            return None, {"id": "dQw4w9WgXcQ", "status": {"privacyStatus": "unlisted"}}

    class FakeVideos:
        def insert(self, **_kw):
            return FakeInsertReq()

    class FakeThumbs:
        def set(self, **_kw):
            raise RuntimeError("thumb boom")

    class FakeYT:
        def videos(self):
            return FakeVideos()

        def thumbnails(self):
            return FakeThumbs()

    monkeypatch.setattr(youtube, "_load_youtube_service", lambda _cfg: FakeYT())
    out_manifest = tmp_path / "published.json"
    res = youtube.upload_episode(
        video_path=vid_file, thumbnail_path=small_thumb, captions_path=None,
        title="Test", description="Desc", tags=["macro"], privacy="unlisted",
        cfg=vconfig.YouTubeConfig(), out_manifest=out_manifest, week="2026-W52", dry_run=False,
    )
    assert out_manifest.exists()
    saved = json.loads(out_manifest.read_text())
    assert saved["video_id"] == "dQw4w9WgXcQ"
    assert saved["thumbnail_uploaded"] is False
    assert "thumb boom" in saved["warning"]
    assert res["video_id"] == "dQw4w9WgXcQ"


def test_align_spoken_to_display_expansion_qa_and_edge_cases():
    # ASR matches spoken_text verbatim -> zero QA noise, and 1:N expansion maps full span to "2.5%".
    asr = [
        {"word": "Yields", "start": 0.0, "end": 0.3},
        {"word": "hit", "start": 0.3, "end": 0.5},
        {"word": "two", "start": 0.5, "end": 0.7},
        {"word": "point", "start": 0.7, "end": 0.9},
        {"word": "five", "start": 0.9, "end": 1.1},
        {"word": "percent", "start": 1.1, "end": 1.5},
        {"word": "today", "start": 1.5, "end": 1.9},
    ]
    projected, mismatches = align.align_turn_words(
        asr,
        "Yields hit 2.5% today",
        "Yields hit two point five percent today",
        line_start_s=10.0,
        line_duration_s=2.0,
    )
    assert mismatches == []
    assert [w["word"] for w in projected] == ["Yields", "hit", "2.5%", "today"]
    assert projected[2]["start_s"] == 10.5
    assert projected[2]["end_s"] == 11.5
    assert all(projected[i]["start_s"] <= projected[i + 1]["start_s"] for i in range(len(projected) - 1))

    # Genuine mispronunciation against spoken_text IS flagged.
    _proj2, mm2 = align.align_turn_words(
        [{"word": "Sofer", "start": 0.0, "end": 0.4}, {"word": "moved", "start": 0.4, "end": 0.8}],
        "SOFR moved",
        "SOFR moved",
        line_start_s=0.0,
        line_duration_s=1.0,
    )
    assert mm2 and "SOFR -> Sofer" in mm2[0]

    # Empty spoken_text / empty display_text / 1:1 exact match / punctuation delete interpolation.
    empty_disp, _ = align.align_turn_words(asr, "", "Yields hit two", line_start_s=0.0, line_duration_s=1.0)
    assert empty_disp == []
    punct_proj, _ = align.align_turn_words(
        [{"word": "Hold", "start": 0.0, "end": 0.3}, {"word": "on", "start": 0.3, "end": 0.5}, {"word": "tight", "start": 0.6, "end": 1.0}],
        "Hold on — tight",
        "Hold on tight",
        line_start_s=0.0,
        line_duration_s=1.0,
    )
    assert [w["word"] for w in punct_proj] == ["Hold", "on", "—", "tight"]
    assert 0.5 <= punct_proj[2]["start_s"] <= punct_proj[2]["end_s"] <= 0.6

    no_spk, _ = align.align_turn_words([], "Alpha beta", "", line_start_s=2.0, line_duration_s=1.0)
    assert [w["word"] for w in no_spk] == ["Alpha", "beta"]
    assert no_spk[0]["start_s"] == 2.0 and no_spk[1]["end_s"] == 3.0


def test_is_failover_error_tight_http_regex_and_billing_not_enabled():
    from market_research.video import gcp

    # Plain digits inside unrelated messages must NOT mimic HTTP 400/402/403/404 status codes.
    assert gcp.is_failover_error(RuntimeError("failed after 400 ms, RESOURCE_EXHAUSTED")) is True
    assert gcp.is_failover_error(RuntimeError("row 402 overflow while parsing")) is False
    assert gcp.is_failover_error(RuntimeError("HTTP 403: billing not enabled on project")) is True
    assert gcp.is_failover_error(RuntimeError("status=402 payment required")) is True
    assert gcp.is_failover_error(RuntimeError("HTTP 400 bad request")) is False
