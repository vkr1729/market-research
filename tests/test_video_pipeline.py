"""Offline unit tests for Phase 2–4 video modules (TTS cache, alignment, thumb, audio mix, YT, embed)."""

from __future__ import annotations

import json
import wave
from pathlib import Path

import pytest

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
    assert calls[0]["est_cost_usd"] == 0.48
    assert calls[1]["est_cost_usd"] == 0.8
    assert assets.veo_rate_usd("veo-3.1-lite-generate-001", "720p", has_audio=False) == 0.03
    assert assets.veo_rate_usd("veo-3.1-lite-generate-001", "1080p", has_audio=False) == 0.05
    assert "atrium_dawn" in assets.VEO_PROMPTS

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


def test_tts_narrator_slot_call_cap_and_cache_prune(tmp_path: Path, monkeypatch):
    import io
    import os
    import pytest
    from market_research.video import gcp

    raw_buf = io.BytesIO()
    with wave.open(raw_buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(24000)
        wf.writeframes(bytes(2400 * 2))
    raw_bytes = raw_buf.getvalue()

    class FakeResp:
        candidates = [type("Cand", (), {"content": type("Cont", (), {"parts": [type("P", (), {"inline_data": type("I", (), {"data": raw_bytes})()})()]})()})()]
        usage_metadata = None

    class FakeClient:
        models = type("M", (), {"generate_content": lambda self, **_kw: FakeResp()})()

    cdir = tmp_path / "tts_cache"
    cfg = vconfig.VideoConfig(
        models=vconfig.ModelsConfig(),
        voices=vconfig.VoicesConfig(narrator="Charon", narrator_style="editorial essayist"),
        episode=vconfig.EpisodeConfig(),
        cache=vconfig.CacheConfig(tts_cache_dir=str(cdir)),
        youtube=vconfig.YouTubeConfig(),
        gcp_profiles=(vconfig.GcpProfile("acct2_sg", "p2", "p2", "SGD", 12.91, 8.0, "unused", enabled=True),),
    )
    pool = gcp.VertexClientPool(cfg, ledger_path=tmp_path / "ledger.jsonl", client_factory=lambda _p, _l: FakeClient(), env={})
    monkeypatch.setattr(tts, "ROOT", Path("/"))
    assert tts._resolve_voice_and_style(cfg, "narrator") == ("Charon", "editorial essayist")

    script = {
        "week": "2026-W52",
        "acts": [{
            "act": 1,
            "chapter_title": "Open",
            "beats": [
                {"beat_id": "b1", "turns": [{"speaker": "narrator", "display_text": "One.", "spoken_text": "One."}]},
                {"beat_id": "b2", "turns": [{"speaker": "narrator", "display_text": "Two.", "spoken_text": "Two."}]},
            ],
        }],
    }
    with pytest.raises(RuntimeError, match="max_calls=1"):
        tts.synthesize_script_turns(script, cfg, tmp_path / "out", pool=pool, max_calls=1)

    old_wav = cdir / "old.wav"
    old_wav.write_bytes(b"0" * 500)
    os.utime(old_wav, (1_000_000, 1_000_000))
    removed, freed = tts.prune_tts_cache(cdir, max_age_days=28, max_bytes=10_000_000)
    assert removed == 1 and freed == 500 and not old_wav.exists()


def test_audio_mix_numpy_bed_envelope_paper_tick_and_true_peak(tmp_path: Path):
    import numpy as np

    sr = 48000
    lines = tmp_path / "lines"
    lines.mkdir()
    # 1.0 s loud sine turn to exercise 2-pass loudnorm + alimiter + ebur128 TP check.
    t = np.arange(sr, dtype=np.float64) / float(sr)
    tone = (0.75 * np.sin(2.0 * np.pi * 440.0 * t) * 32767.0).astype("<i2")
    stereo = np.column_stack((tone, tone))
    turn_wav = lines / "b1_t0_narrator.wav"
    with wave.open(str(turn_wav), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(stereo.tobytes())

    total_samples = sr * 12
    tl = {
        "sample_rate": sr,
        "total_samples": total_samples,
        "turns": [
            {"act": 1, "start_sample": sr * 2, "end_sample": sr * 3, "wav": turn_wav.name},
            {"act": 2, "start_sample": int(sr * 4.5), "end_sample": int(sr * 5.5), "wav": turn_wav.name},
            {"act": "slate", "start_sample": sr * 7, "end_sample": sr * 8, "wav": turn_wav.name},
        ],
    }
    env = audio_mix.build_bed_envelope(tl, total_samples=total_samples, sample_rate=sr)
    # 1.5 s fade-in starts at 0, speech center (2.5 s) sits at -24 dB (0.0631),
    # 1.5 s chapter break center (3.75 s) rises to -17 dB (0.1413), 3.5 s fade-out ends at 0.
    assert float(env[0]) < 1e-4
    assert float(env[-1]) < 1e-4
    assert abs(float(env[int(sr * 2.5)]) - 10.0 ** (-24.0 / 20.0)) < 0.005
    assert abs(float(env[int(sr * 3.75)]) - 10.0 ** (-17.0 / 20.0)) < 0.005

    mix = audio_mix.build_final_mix(tl, tmp_path, ambient_bed=True, sfx_style="paper_tick")
    with wave.open(str(mix), "rb") as wf:
        assert wf.getnframes() == total_samples
    stats = audio_mix.measure_ebur128(mix)
    assert stats["true_peak_dbtp"] is not None and stats["true_peak_dbtp"] <= -1.5


def test_youtube_idempotency_playlists_privacy_flip_and_prune(tmp_path: Path):
    calls: list[str] = []

    class FakeInsertReq:
        def next_chunk(self):
            calls.append("videos.insert")
            return None, {"id": "abcDEF12345", "status": {"privacyStatus": "unlisted"}}

    class FakeExec:
        def __init__(self, payload, tag: str):
            self._payload = payload
            self._tag = tag

        def execute(self):
            calls.append(self._tag)
            return self._payload

    class FakeVideos:
        def insert(self, **_kw):
            return FakeInsertReq()

        def list(self, **_kw):
            return FakeExec(
                {
                    "items": [
                        {
                            "status": {
                                "privacyStatus": "unlisted",
                                "selfDeclaredMadeForKids": False,
                                "containsSyntheticMedia": True,
                            }
                        }
                    ]
                },
                "videos.list",
            )

        def update(self, *, body, **_kw):
            assert body["status"]["privacyStatus"] == "public"
            assert body["status"]["containsSyntheticMedia"] is True
            assert body["status"]["selfDeclaredMadeForKids"] is False
            return FakeExec({"status": body["status"]}, "videos.update")

    class FakeThumbs:
        def set(self, **_kw):
            return FakeExec({}, "thumbnails.set")

    class FakeCaptions:
        def insert(self, **_kw):
            return FakeExec({}, "captions.insert")

    class FakePlaylists:
        def list(self, **_kw):
            return FakeExec(
                {"items": [{"id": "PL_EXIST_1", "snippet": {"title": "Liquidity & Funding This Week"}}]},
                "playlists.list",
            )

        def insert(self, **_kw):
            raise AssertionError("Should reuse existing playlist rather than calling playlists.insert")

    class FakePlaylistItems:
        def list(self, **_kw):
            return FakeExec({"items": []}, "playlistItems.list")

        def insert(self, **_kw):
            return FakeExec({}, "playlistItems.insert")

    class FakeYT:
        def videos(self):
            return FakeVideos()

        def thumbnails(self):
            return FakeThumbs()

        def captions(self):
            return FakeCaptions()

        def playlists(self):
            return FakePlaylists()

        def playlistItems(self):
            return FakePlaylistItems()

    vdir = tmp_path / "video"
    vdir.mkdir()
    (vdir / "final.mp4").write_bytes(b"mp4")
    (vdir / "captions.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nHi\n", encoding="utf-8")
    (vdir / "lines").mkdir()
    (vdir / "lines" / "b1.wav").write_bytes(b"wav")
    (vdir / "mix.wav").write_bytes(b"mix")
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    (out_dir / "raw_video.mp4").write_bytes(b"raw")
    manifest = vdir / "published.json"
    registry = tmp_path / "youtube_playlists.json"

    # Pre-seed published.json missing only captions & playlist -> must SKIP videos.insert and thumbnails.set.
    manifest.write_text(json.dumps({
        "week": "2026-W52",
        "video_id": "abcDEF12345",
        "url": "https://www.youtube.com/watch?v=abcDEF12345",
        "title": "Liquidity",
        "privacy_requested": "unlisted",
        "privacy_actual": "unlisted",
        "thumbnail_uploaded": True,
        "captions_uploaded": False,
        "playlist_added": False,
        "warning": "",
    }), encoding="utf-8")

    # Monkeypatch loader via flip/upload
    import market_research.video.youtube as ytmod
    orig_loader = ytmod._load_youtube_service
    ytmod._load_youtube_service = lambda _cfg: FakeYT()
    try:
        res = youtube.upload_episode(
            video_path=vdir / "final.mp4",
            thumbnail_path=vdir / "thumb.jpg",
            captions_path=vdir / "captions.srt",
            title="Liquidity",
            description=youtube.build_description(
                summary="Summary",
                chapters_text="00:00 Open",
                dashboard_url="https://weekly-market-dashboard.vercel.app",
                week="2026-W52",
                page_url="https://weekly-market-dashboard.vercel.app/2026-W52/liquidity.html",
            ),
            tags=["liquidity", "sofr"],
            privacy="unlisted",
            cfg=vconfig.YouTubeConfig(),
            out_manifest=manifest,
            week="2026-W52",
            desk_id="liquidity",
            playlist_title="Liquidity & Funding This Week",
            playlist_registry_path=registry,
        )
        assert "videos.insert" not in calls
        assert "thumbnails.set" not in calls
        assert "captions.insert" in calls
        assert "playlists.list" in calls
        assert "playlistItems.list" in calls
        assert "playlistItems.insert" in calls
        assert res["playlist_id"] == "PL_EXIST_1"
        assert res["playlist_added"] is True
        assert json.loads(registry.read_text(encoding="utf-8"))["liquidity"] == "PL_EXIST_1"

        flipped = youtube.flip_video_privacy(
            manifest_path=manifest,
            target_privacy="public",
            cfg=vconfig.YouTubeConfig(),
        )
        assert flipped["privacy_actual"] == "public"
        assert calls[-2:] == ["videos.list", "videos.update"]
    finally:
        ytmod._load_youtube_service = orig_loader

    desc = youtube.build_description(
        summary="Summary",
        chapters_text="00:00 Open",
        dashboard_url="https://weekly-market-dashboard.vercel.app",
        week="2026-W52",
        page_url="https://weekly-market-dashboard.vercel.app/2026-W52/liquidity.html",
    )
    assert "2026-W52/liquidity.html" in desc
    assert "106-series appendix" not in desc

    pruned = youtube.prune_desk_intermediates(vdir, out_dir=out_dir)
    assert pruned["freed_bytes"] > 0
    assert not (vdir / "lines").exists()
    assert not (vdir / "mix.wav").exists()
    assert not (out_dir / "raw_video.mp4").exists()
    assert (vdir / "final.mp4").exists()


def test_build_desk_bundle_exports_metadata_and_veo_durations(tmp_path: Path):
    from market_research.video import bundle

    wd = tmp_path / "2026-W52"
    wd.mkdir()
    (wd / "snapshot.json").write_text(json.dumps({
        "week": "2026-W52",
        "asof": "2026-12-25",
        "liquidity": {"score": 1, "max": 4, "series": {}},
        "instruments": [],
    }), encoding="utf-8")
    desk_json = {
        "schema_version": "1.0",
        "desk_id": "liquidity",
        "week": "2026-W52",
        "mode": "active",
        "video": {"selected_title": "Liquidity", "beats": [], "disclosure": {"educational_only": True, "synthetic_media": True}},
    }
    out = bundle.build_desk_bundle(
        wd,
        "liquidity",
        desk_json=desk_json,
        veo_durations_frames={"atrium_dawn": 96},
        available_veo=["atrium_dawn"],
        backdrops=[],
    )
    assert out["desk_id"] == "liquidity"
    assert out["veo_durations_frames"] == {"atrium_dawn": 96}
    assert out["available_veo"] == ["atrium_dawn"]
    assert out["video"]["end_slate_hold_ms"] == 6000
    assert out["script"]["acts"][-1]["act"] == "slate"
    assert out["script"]["acts"][-1]["chapter_title"] == "Sources"
    assert out["script"]["acts"][-1]["beats"][0]["turns"] == []


def test_build_desk_bundle_passes_beat_footnote(tmp_path: Path):
    from market_research.video import bundle

    wd = tmp_path / "2026-W52"
    wd.mkdir()
    (wd / "snapshot.json").write_text(json.dumps({
        "week": "2026-W52",
        "asof": "2026-12-25",
        "liquidity": {"score": 1, "max": 4, "series": {}},
        "instruments": [],
    }), encoding="utf-8")
    desk_json = {
        "schema_version": "1.0",
        "desk_id": "liquidity",
        "week": "2026-W52",
        "mode": "active",
        "video": {
            "selected_title": "Liquidity",
            "beats": [
                {
                    "id": "b1",
                    "display_text": "Line.",
                    "spoken_text": "Line.",
                    "footnote": "p1 4.12% · p99 4.27% · SRF 4.25%",
                }
            ],
        },
    }
    out = bundle.build_desk_bundle(wd, "liquidity", desk_json=desk_json)
    assert out["script"]["acts"][0]["beats"][0]["footnote"] == "p1 4.12% · p99 4.27% · SRF 4.25%"

    # Even if pre-compiled script omitted footnote, build_desk_bundle syncs it without mutating caller input.
    pre_script = {"acts": [{"act": 1, "beats": [{"beat_id": "b1"}]}]}
    out2 = bundle.build_desk_bundle(wd, "liquidity", desk_json=desk_json, script=pre_script)
    assert out2["script"]["acts"][0]["beats"][0]["footnote"] == "p1 4.12% · p99 4.27% · SRF 4.25%"
    assert "footnote" not in pre_script["acts"][0]["beats"][0]


def test_youtube_build_description_include_disclaimer_flag():
    default_desc = youtube.build_description(
        summary="Weekly summary",
        chapters_text="00:00 Open",
        dashboard_url="https://weekly-market-dashboard.vercel.app",
        week="2026-W52",
    )
    assert "Disclosure:" in default_desc
    assert "not investment advice" in default_desc

    desk_desc = youtube.build_description(
        summary="Desk summary",
        chapters_text="00:00 Open",
        dashboard_url="https://weekly-market-dashboard.vercel.app",
        week="2026-W52",
        page_url="https://weekly-market-dashboard.vercel.app/2026-W52/liquidity.html",
        include_disclaimer=False,
    )
    assert "Disclosure:" not in desk_desc
    assert "not investment advice" not in desk_desc
    assert "2026-W52/liquidity.html" in desk_desc


def test_tts_atempo_cache_key_ffmpeg_smoke_desk_pauses_and_cost(tmp_path: Path, monkeypatch):
    import io
    import pytest
    from market_research.video import gcp

    k_default = tts.line_cache_key("m", "Charon", "calm", "hello", "h1")
    k_one = tts.line_cache_key("m", "Charon", "calm", "hello", "h1", atempo=1.0)
    k_slow = tts.line_cache_key("m", "Charon", "calm", "hello", "h1", atempo=0.90)
    assert k_default == k_one
    assert k_slow != k_one

    for bad in (0.70, 1.30, float("nan")):
        with pytest.raises(ValueError, match="atempo"):
            tts.line_cache_key("m", "Charon", "calm", "hello", "h1", atempo=bad)

    # Calibrated 122 WPM / 1.6 prompt tok/w cost formula.
    text = " ".join(["word"] * 550)
    expected_est_s = 550 / (122.0 / 60.0)
    expected_usd = round((550 * 1.6 * 1.0 + expected_est_s * 25.0 * 18.0) / 1_000_000.0, 6)
    assert tts.estimate_tts_cost_usd(text) == pytest.approx(expected_usd)

    # Real ffmpeg smoke test for pitch-preserving atempo=0.90 (duration expands ~1 / 0.90 = 1.111x).
    raw_wav = tmp_path / "raw.wav"
    out_norm = tmp_path / "norm.wav"
    out_slow = tmp_path / "slow.wav"
    with wave.open(str(raw_wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(24000)
        wf.writeframes(bytes(24000 * 2))  # 1.0s mono

    d_norm = tts._normalize_line_wav(raw_wav, out_norm, sample_rate=48000, atempo=1.0)
    captured_cmds: list[list[str]] = []
    real_run = tts.subprocess.run

    def spy_run(cmd, *args, **kwargs):
        captured_cmds.append(list(cmd))
        return real_run(cmd, *args, **kwargs)

    monkeypatch.setattr(tts.subprocess, "run", spy_run)
    d_slow = tts._normalize_line_wav(raw_wav, out_slow, sample_rate=48000, atempo=0.90)
    assert any("atempo=0.9000" in arg for arg in captured_cmds[0])
    assert d_norm == pytest.approx(1.0, abs=0.02)
    assert d_slow == pytest.approx(1.0 / 0.90, abs=0.03)

    # desk_cfg pauses apply and silent slate beat (turns: []) is skipped cleanly.
    raw_buf = io.BytesIO()
    with wave.open(raw_buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(24000)
        wf.writeframes(bytes(2400 * 2))
    raw_bytes = raw_buf.getvalue()

    class FakeResp:
        candidates = [type("Cand", (), {"content": type("Cont", (), {"parts": [type("P", (), {"inline_data": type("I", (), {"data": raw_bytes})()})()]})()})()]
        usage_metadata = None

    class FakeClient:
        models = type("M", (), {"generate_content": lambda self, **_kw: FakeResp()})()

    cfg = vconfig.VideoConfig(
        models=vconfig.ModelsConfig(),
        voices=vconfig.VoicesConfig(narrator="Charon", narrator_style="calm"),
        episode=vconfig.EpisodeConfig(),
        cache=vconfig.CacheConfig(tts_cache_dir=str(tmp_path / "tts_cache")),
        youtube=vconfig.YouTubeConfig(),
        gcp_profiles=(vconfig.GcpProfile("acct2_sg", "p2", "p2", "SGD", 12.91, 8.0, "unused", enabled=True),),
        desk_episode=vconfig.DeskEpisodeConfig(atempo=0.90),
    )
    pool = gcp.VertexClientPool(cfg, ledger_path=tmp_path / "ledger.jsonl", client_factory=lambda _p, _l: FakeClient(), env={})
    monkeypatch.setattr(tts, "ROOT", Path("/"))
    monkeypatch.setattr(tts.subprocess, "run", real_run)
    script = {
        "week": "2026-W52",
        "acts": [
            {
                "act": 1,
                "chapter_title": "Open",
                "beats": [
                    {
                        "beat_id": "b1",
                        "turns": [
                            {"speaker": "narrator", "display_text": "One.", "spoken_text": "One."},
                            {"speaker": "narrator", "display_text": "Two.", "spoken_text": "Two."},
                            {"speaker": "skeptic", "display_text": "Three.", "spoken_text": "Three."},
                        ],
                    }
                ],
            },
            {
                "act": "slate",
                "chapter_title": "Sources",
                "beats": [{"beat_id": "slate_b1", "turns": []}],
            },
        ],
    }
    manifest = tts.synthesize_script_turns(script, cfg, tmp_path / "out", pool=pool, desk_cfg=cfg.desk_episode)
    assert manifest["atempo"] == 0.9
    assert [t["gap_after_ms"] for t in manifest["turns"]] == [600, 800, 1500]


def test_tts_language_code_cache_key_and_speech_config(monkeypatch):
    import io

    k_base = tts.line_cache_key("m", "Kore", "calm", "hello", "h1")
    k_empty = tts.line_cache_key("m", "Kore", "calm", "hello", "h1", language_code="")
    k_in = tts.line_cache_key("m", "Kore", "calm", "hello", "h1", language_code="en-IN")
    k_tempo = tts.line_cache_key("m", "Kore", "calm", "hello", "h1", atempo=0.90)
    assert k_base == k_empty
    assert k_in not in (k_base, k_tempo)

    raw_buf = io.BytesIO()
    with wave.open(raw_buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(24000)
        wf.writeframes(bytes(240 * 2))
    raw_bytes = raw_buf.getvalue()
    captured: list[object] = []

    class FakeResp:
        candidates = [type("Cand", (), {"content": type("Cont", (), {"parts": [type("P", (), {"inline_data": type("I", (), {"data": raw_bytes})()})()]})()})()]
        usage_metadata = None

    class FakeModels:
        def generate_content(self, *, config, **_kw):
            captured.append(config)
            return FakeResp()

    fake_client = type("C", (), {"models": FakeModels()})()
    tts._synth_one_vertex(fake_client, "m", "Kore", "", "hi", speaker="narrator", language_code="")
    tts._synth_one_vertex(fake_client, "m", "Kore", "", "hi", speaker="narrator", language_code="en-IN")
    assert getattr(captured[0].speech_config, "language_code", None) is None
    assert captured[1].speech_config.language_code == "en-IN"


def test_youtube_resume_preserves_privacy_mismatch_warning_and_clears_fixed_step(tmp_path: Path, monkeypatch):
    class FakeExec:
        def __init__(self, payload):
            self._payload = payload

        def execute(self):
            return self._payload

    class FakeCaptions:
        def insert(self, **_kw):
            return FakeExec({})

    class FakeYT:
        def captions(self):
            return FakeCaptions()

    vdir = tmp_path / "video"
    vdir.mkdir()
    (vdir / "final.mp4").write_bytes(b"mp4")
    (vdir / "captions.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nHi\n", encoding="utf-8")
    manifest = vdir / "published.json"
    manifest.write_text(json.dumps({
        "week": "2026-W52",
        "video_id": "abcDEF12345",
        "url": "https://www.youtube.com/watch?v=abcDEF12345",
        "title": "Liquidity",
        "privacy_requested": "unlisted",
        "privacy_actual": "private",
        "thumbnail_uploaded": True,
        "captions_uploaded": False,
        "playlist_added": True,
        "warning": (
            "YouTube returned privacyStatus='private' (requested 'unlisted'). "
            "Unverified API projects may lock uploads to 'private'. | "
            "captions upload failed: RuntimeError: transient"
        ),
    }), encoding="utf-8")

    monkeypatch.setattr(youtube, "_load_youtube_service", lambda _cfg: FakeYT())
    res = youtube.upload_episode(
        video_path=vdir / "final.mp4",
        thumbnail_path=None,
        captions_path=vdir / "captions.srt",
        title="Liquidity",
        description="Summary",
        tags=["liquidity"],
        privacy="unlisted",
        cfg=vconfig.YouTubeConfig(),
        out_manifest=manifest,
        week="2026-W52",
    )
    assert res["captions_uploaded"] is True
    assert "privacyStatus='private'" in res["warning"]
    assert "captions upload failed" not in res["warning"]

    # Even if warning was cleared externally while privacy still mismatches, resume re-emits it.
    saved = json.loads(manifest.read_text(encoding="utf-8"))
    saved["warning"] = ""
    manifest.write_text(json.dumps(saved), encoding="utf-8")
    res2 = youtube.upload_episode(
        video_path=vdir / "final.mp4",
        thumbnail_path=None,
        captions_path=vdir / "captions.srt",
        title="Liquidity",
        description="Summary",
        tags=["liquidity"],
        privacy="unlisted",
        cfg=vconfig.YouTubeConfig(),
        out_manifest=manifest,
        week="2026-W52",
    )
    assert "privacyStatus='private'" in res2["warning"]


def test_cli_publish_passes_include_disclaimer_by_mode(tmp_path: Path, monkeypatch):
    import argparse
    import pandas as pd
    from market_research import cli

    wd = tmp_path / "reports" / "2026-W52"
    (wd / "desks").mkdir(parents=True)
    (wd / "desks" / "liquidity.json").write_text(json.dumps({
        "deck": "Repo spread update.",
        "video": {"selected_title": "Liquidity W52"},
    }), encoding="utf-8")
    monkeypatch.setattr(cli, "ROOT", tmp_path)
    monkeypatch.setattr(cli, "week_dir", lambda _asof: wd)

    calls: list[dict] = []
    real_build_desc = youtube.build_description

    def spy_build_desc(**kw):
        calls.append(dict(kw))
        return real_build_desc(**kw)

    monkeypatch.setattr(youtube, "build_description", spy_build_desc)
    monkeypatch.setattr(youtube, "upload_episode", lambda **kw: {"dry_run": True, "description": kw["description"]})

    asof = pd.Timestamp("2026-12-25")
    assert cli.cmd_video("publish", asof, args=argparse.Namespace(desk="liquidity", dry_run=True)) == 0
    assert cli.cmd_video("publish", asof, args=argparse.Namespace(desk=None, dry_run=True)) == 0
    assert len(calls) == 2
    assert calls[0]["include_disclaimer"] is False
    assert calls[1]["include_disclaimer"] is True


def test_add_to_playlist_dedup_position_and_weekly_playlist_cli(tmp_path: Path, monkeypatch):
    import argparse
    import pandas as pd
    import pytest
    from market_research import cli

    inserted_bodies: list[dict] = []
    playlist_state: dict[str, list[str]] = {"PL_WEEK": ["exist111111"]}

    class FakeExec:
        def __init__(self, payload):
            self._payload = payload

        def execute(self):
            return self._payload

    class FakePlaylists:
        def list(self, **_kw):
            return FakeExec({"items": []})

        def insert(self, *, body, **_kw):
            assert body["snippet"]["title"] == "Weekly Desks · 2026-W52"
            return FakeExec({"id": "PL_WEEK"})

    class FakePlaylistItems:
        def list(self, *, playlistId, **_kw):
            items = [{"contentDetails": {"videoId": v}} for v in playlist_state.get(playlistId, [])]
            return FakeExec({"items": items})

        def insert(self, *, body, **_kw):
            inserted_bodies.append(body)
            pid = body["snippet"]["playlistId"]
            vid = body["snippet"]["resourceId"]["videoId"]
            pos = body["snippet"].get("position")
            arr = playlist_state.setdefault(pid, [])
            if pos is not None:
                arr.insert(pos, vid)
            else:
                arr.append(vid)
            return FakeExec({})

    class FakeYT:
        def playlists(self):
            return FakePlaylists()

        def playlistItems(self):
            return FakePlaylistItems()

    yt = FakeYT()
    # Duplicate skipped cleanly.
    assert youtube.add_to_playlist(yt, playlist_id="PL_WEEK", video_id="exist111111", position=0) is False
    assert inserted_bodies == []
    # Out-of-range position clamps to current length (1).
    assert youtube.add_to_playlist(yt, playlist_id="PL_WEEK", video_id="second22222", position=9) is True
    assert inserted_bodies[-1]["snippet"]["position"] == 1

    # sync_weekly_playlist respects DESK_IDS order, skips private/unlisted/invalid, deduplicates on re-run.
    wd = tmp_path / "reports" / "2026-W52"
    desks_root = wd / "video" / "desks"
    for slug, vid, priv in (
        ("liquidity", "liqVid11111", "public"),
        ("equities", "eqVid222222", "public"),
        ("credit-vol", "unlVid44444", "unlisted"),
        ("rates", "privVid3333", "private"),
        ("gold-metals", "bad", "public"),
    ):
        d = desks_root / slug
        d.mkdir(parents=True)
        (d / "published.json").write_text(
            json.dumps({"video_id": vid, "privacy_actual": priv}), encoding="utf-8"
        )
    reg = tmp_path / "youtube_playlists.json"
    out_m = wd / "video" / "weekly_playlist.json"

    dry = youtube.sync_weekly_playlist(
        week_dir=wd, week="2026-W52", cfg=vconfig.YouTubeConfig(), registry_path=reg, out_manifest=out_m, dry_run=True
    )
    assert dry["dry_run"] is True
    assert dry["desks"] == ["equities", "liquidity"]
    assert dry["video_ids"] == ["eqVid222222", "liqVid11111"]
    assert dry["skipped_private"] == ["rates"]
    assert dry["skipped_unlisted"] == ["credit-vol"]
    assert not out_m.exists()

    dry_unl = youtube.sync_weekly_playlist(
        week_dir=wd,
        week="2026-W52",
        cfg=vconfig.YouTubeConfig(),
        registry_path=reg,
        out_manifest=out_m,
        dry_run=True,
        include_unlisted=True,
    )
    assert dry_unl["desks"] == ["equities", "credit-vol", "liquidity"]
    assert dry_unl["skipped_unlisted"] == []

    playlist_state["PL_WEEK"] = []
    inserted_bodies.clear()
    live = youtube.sync_weekly_playlist(
        week_dir=wd, week="2026-W52", cfg=vconfig.YouTubeConfig(), yt=yt, registry_path=reg, out_manifest=out_m
    )
    assert live["playlist_id"] == "PL_WEEK"
    assert live["url"] == "https://www.youtube.com/playlist?list=PL_WEEK"
    assert live["video_ids"] == ["eqVid222222", "liqVid11111"]
    assert live["desk_count"] == 2
    assert live["expected_count"] == 6
    assert live["added"] == 2 and live["already_present"] == 0
    assert json.loads(reg.read_text(encoding="utf-8"))["all-desks:2026-W52"] == "PL_WEEK"
    assert json.loads(out_m.read_text(encoding="utf-8"))["video_ids"] == ["eqVid222222", "liqVid11111"]

    # Second run is 100% idempotent (0 inserts).
    inserted_bodies.clear()
    live2 = youtube.sync_weekly_playlist(
        week_dir=wd, week="2026-W52", cfg=vconfig.YouTubeConfig(), yt=yt, registry_path=reg, out_manifest=out_m
    )
    assert live2["added"] == 0 and live2["already_present"] == 2
    assert inserted_bodies == []

    # CLI defaults to dry-run without --approve and blocks during MR_AGENT_RUN=1.
    monkeypatch.setattr(cli, "ROOT", tmp_path)
    monkeypatch.setattr(cli, "week_dir", lambda _asof: wd)
    asof = pd.Timestamp("2026-12-25")
    assert cli.cmd_video("weekly-playlist", asof, args=argparse.Namespace(approve=False, dry_run=False)) == 0
    monkeypatch.setenv("MR_AGENT_RUN", "1")
    with pytest.raises(SystemExit, match="blocked"):
        cli.cmd_video("weekly-playlist", asof, args=argparse.Namespace(approve=True, dry_run=False))


def test_add_to_playlist_retries_only_playlist_not_found_404(monkeypatch):
    class _FakeResp:
        def __init__(self, status: int):
            self.status = status

    class _FakeHttpError(Exception):
        def __init__(self, status: int, content: bytes):
            super().__init__(f"HttpError {status}: {content.decode('utf-8', 'replace')}")
            self.resp = _FakeResp(status)
            self.content = content

    sleeps: list[float] = []
    monkeypatch.setattr(youtube.time, "sleep", lambda s: sleeps.append(s))

    # Case 1: list() hits 404 playlistNotFound twice, insert() hits it once -> succeeds.
    list_calls = 0
    insert_calls = 0

    class _Call:
        def __init__(self, fn):
            self._fn = fn

        def execute(self):
            return self._fn()

    class _FakeItems:
        def list(self, **kwargs):
            nonlocal list_calls

            def _run():
                nonlocal list_calls
                list_calls += 1
                if list_calls <= 2:
                    raise _FakeHttpError(404, b'{"error":{"errors":[{"reason":"playlistNotFound"}]}}')
                return {"items": []}

            return _Call(_run)

        def insert(self, **kwargs):
            nonlocal insert_calls

            def _run():
                nonlocal insert_calls
                insert_calls += 1
                if insert_calls == 1:
                    raise _FakeHttpError(404, b'{"error":{"errors":[{"reason":"playlistNotFound"}]}}')
                return {"id": "item1"}

            return _Call(_run)

    class _FakeYT:
        def playlistItems(self):
            return _FakeItems()

    assert youtube.add_to_playlist(_FakeYT(), playlist_id="PL_NEW", video_id="vid1") is True
    assert list_calls == 3 and insert_calls == 2
    assert sleeps == [3.0, 6.0, 3.0]

    # Case 2: 403 quotaExceeded MUST fail immediately with zero retries/sleeps.
    sleeps.clear()
    quota_calls = 0

    class _QuotaItems:
        def list(self, **kwargs):
            def _run():
                nonlocal quota_calls
                quota_calls += 1
                raise _FakeHttpError(403, b'{"error":{"errors":[{"reason":"quotaExceeded"}]}}')

            return _Call(_run)

    class _QuotaYT:
        def playlistItems(self):
            return _QuotaItems()

    with pytest.raises(youtube.QuotaExceeded, match="quotaExceeded"):
        youtube.add_to_playlist(_QuotaYT(), playlist_id="PL_NEW", video_id="vid1")
    assert quota_calls == 1 and sleeps == []

    # Case 3: unrelated 404 (e.g. videoNotFound) MUST NOT retry.
    sleeps.clear()
    other404_calls = 0

    class _Other404Items:
        def list(self, **kwargs):
            def _run():
                nonlocal other404_calls
                other404_calls += 1
                raise _FakeHttpError(404, b'{"error":{"errors":[{"reason":"videoNotFound"}]}}')

            return _Call(_run)

    class _Other404YT:
        def playlistItems(self):
            return _Other404Items()

    with pytest.raises(_FakeHttpError, match="videoNotFound"):
        youtube.add_to_playlist(_Other404YT(), playlist_id="PL_NEW", video_id="vid1")
    assert other404_calls == 1 and sleeps == []
