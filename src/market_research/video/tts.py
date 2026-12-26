"""Single-turn Vertex AI TTS synthesis (`gemini-3.8-flash-tts`) with SHA-256 line caching."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import subprocess
import wave
from pathlib import Path
from typing import Any

from .config import ROOT, VideoConfig
from .gcp import VertexClientPool, convert_usd

_log = logging.getLogger(__name__)

AUDITION_LINE = (
    "SOFR minus IORB held near zero while 2s10s steepened three basis points. "
    "Hold on — GDX, GDXJ, Nifty fifty, VVIX, MOVE, TGCR, SRF, and Δ26w gold tell a different story."
)


def _hints_hash(hints: dict[str, str]) -> str:
    payload = json.dumps(sorted(hints.items()), ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:12]


def line_cache_key(model: str, voice: str, style: str, spoken_text: str, hints_hash: str) -> str:
    raw = json.dumps([model, voice, style, spoken_text, hints_hash], ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def estimate_tts_cost_usd(spoken_text: str) -> float:
    """Conservative Jan 2027+ USD estimate calibrated on `spoken_text` ($1/1M in, $18/1M out)."""
    words = max(1, len(spoken_text.split()))
    est_s = max(2.0, words / (145.0 / 60.0) * 1.15)
    usd = (words * 1.4 * 1.0 + est_s * 25.0 * 18.0) / 1_000_000.0
    return round(usd, 6)


def estimate_tts_cost_sgd(spoken_text: str, currency: str = "SGD") -> float:
    """Convert `estimate_tts_cost_usd(spoken_text)` into `currency` (`SGD`, `INR`, `USD`)."""
    return round(convert_usd(estimate_tts_cost_usd(spoken_text), currency), 5)


def wav_duration_s(path: Path) -> float:
    with wave.open(str(path), "rb") as wf:
        return wf.getnframes() / float(wf.getframerate())


def _is_valid_cached_wav(path: Path, sample_rate: int) -> float | None:
    if not path.exists() or path.stat().st_size <= 256:
        return None
    try:
        with wave.open(str(path), "rb") as wf:
            if (
                wf.getnchannels() != 2
                or wf.getsampwidth() != 2
                or wf.getframerate() != sample_rate
                or wf.getnframes() <= 0
            ):
                return None
            return wf.getnframes() / float(wf.getframerate())
    except (wave.Error, EOFError, OSError):
        return None


def _normalize_line_wav(raw_wav: Path, out_wav: Path, sample_rate: int = 48000) -> float:
    """Resample 24 kHz mono WAV → 48 kHz stereo PCM atomically with non-overlapping micro-fades."""
    dur = wav_duration_s(raw_wav)
    if dur <= 0.001:
        af = f"aresample={sample_rate}"
    else:
        fade_d = min(0.008, dur / 2.0)
        fade_out_st = max(fade_d, dur - fade_d)
        af = (
            f"aresample={sample_rate},"
            f"afade=t=in:st=0:d={fade_d:.6f},"
            f"afade=t=out:st={fade_out_st:.6f}:d={fade_d:.6f}"
        )
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    tmp_wav = out_wav.with_name(f".{out_wav.stem}.{os.getpid()}.tmp.wav")
    try:
        subprocess.run(
            [
                "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                "-i", str(raw_wav),
                "-af", af,
                "-ac", "2", "-ar", str(sample_rate), "-c:a", "pcm_s16le",
                str(tmp_wav),
            ],
            check=True,
        )
        out_dur = wav_duration_s(tmp_wav)
        os.replace(tmp_wav, out_wav)
        return out_dur
    finally:
        tmp_wav.unlink(missing_ok=True)


def _extract_usage_metadata(resp: Any) -> dict[str, int] | None:
    um = getattr(resp, "usage_metadata", None)
    if um is None:
        return None
    out: dict[str, int] = {}
    for field in (
        "prompt_token_count",
        "candidates_token_count",
        "total_token_count",
        "cached_content_token_count",
        "thoughts_token_count",
    ):
        val = getattr(um, field, None)
        if isinstance(val, int) and not isinstance(val, bool):
            out[field] = val
    return out or None


def _synth_one_vertex(
    client: Any,
    model: str,
    voice: str,
    style: str,
    spoken_text: str,
    *,
    speaker: str = "",
) -> tuple[bytes, dict[str, int] | None]:
    from google.genai import types

    cfg = types.GenerateContentConfig(
        response_modalities=["AUDIO"],
        speech_config=types.SpeechConfig(
            voice_config=types.VoiceConfig(
                prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=voice)
            )
        ),
    )
    contents: Any = spoken_text
    if style:
        speech_meta_cls = getattr(types, "SpeechMetadata", None)
        part_fields = getattr(types.Part, "model_fields", {})
        if speech_meta_cls is not None and "speech_metadata" in part_fields:
            part = types.Part(
                text=spoken_text,
                speech_metadata=speech_meta_cls(speaker=speaker or None, style=style),
            )
            contents = [types.Content(role="user", parts=[part])]
        else:
            _log.warning("Installed google-genai lacks Part.speech_metadata; sending spoken_text without style.")

    resp = client.models.generate_content(model=model, contents=contents, config=cfg)
    candidates = getattr(resp, "candidates", None) or []
    if not candidates:
        raise RuntimeError(f"TTS response missing candidates for model={model}, voice={voice}")
    content = getattr(candidates[0], "content", None)
    parts = getattr(content, "parts", None) or []
    if not parts:
        raise RuntimeError(f"TTS response missing content parts for model={model}, voice={voice}")

    data = None
    for part in parts:
        inline = getattr(part, "inline_data", None)
        raw_bytes = getattr(inline, "data", None)
        if raw_bytes:
            data = raw_bytes
            break
    if not data:
        raise RuntimeError(f"TTS response missing inline audio bytes for model={model}, voice={voice}")
    return bytes(data), _extract_usage_metadata(resp)


def _synthesize_turn_with_usage(
    pool: VertexClientPool,
    cfg: VideoConfig,
    *,
    speaker: str,
    spoken_text: str,
    week: str,
    cache_dir: Path | None = None,
) -> tuple[Path, float, bool, dict[str, int] | None]:
    voice = cfg.voices.strategist if speaker == "strategist" else cfg.voices.skeptic
    style = cfg.voices.strategist_style if speaker == "strategist" else cfg.voices.skeptic_style
    h_hints = _hints_hash(cfg.episode.pronounce_hints)
    key = line_cache_key(cfg.models.tts, voice, style, spoken_text, h_hints)
    cdir = cache_dir if cache_dir is not None else (ROOT / cfg.cache.tts_cache_dir)
    out_wav = cdir / f"{key}.wav"
    cached_dur = _is_valid_cached_wav(out_wav, cfg.episode.sample_rate)
    if cached_dur is not None:
        return out_wav, cached_dur, True, None

    cdir.mkdir(parents=True, exist_ok=True)
    raw_wav = cdir / f"{key}.{os.getpid()}.raw.wav"
    est_cost_usd = estimate_tts_cost_usd(spoken_text)

    def _call(client: Any, _profile: Any) -> tuple[bytes, dict[str, int] | None]:
        return _synth_one_vertex(client, cfg.models.tts, voice, style, spoken_text, speaker=speaker)

    (audio_bytes, usage_meta), _prof = pool.run(
        kind="tts",
        model=cfg.models.tts,
        location=cfg.models.tts_location,
        est_cost_usd=est_cost_usd,
        fn=_call,
        week=week,
        meta={"speaker": speaker, "voice": voice, "chars": len(spoken_text), "has_style": bool(style)},
    )
    raw_wav.write_bytes(audio_bytes)
    try:
        dur = _normalize_line_wav(raw_wav, out_wav, sample_rate=cfg.episode.sample_rate)
    finally:
        raw_wav.unlink(missing_ok=True)
    return out_wav, dur, False, usage_meta


def synthesize_turn(
    pool: VertexClientPool,
    cfg: VideoConfig,
    *,
    speaker: str,
    spoken_text: str,
    week: str,
    cache_dir: Path | None = None,
) -> tuple[Path, float, bool]:
    """Return `(wav_48k_path, duration_s, cache_hit)` for one dialogue turn."""
    out_wav, dur, is_hit, _usage = _synthesize_turn_with_usage(
        pool,
        cfg,
        speaker=speaker,
        spoken_text=spoken_text,
        week=week,
        cache_dir=cache_dir,
    )
    return out_wav, dur, is_hit


def synthesize_script_turns(
    script: dict[str, Any],
    cfg: VideoConfig,
    out_dir: Path,
    *,
    pool: VertexClientPool | None = None,
) -> dict[str, Any]:
    """Synthesize every turn in `video_script.json` into cached 48 kHz WAVs + manifest."""
    active_pool = VertexClientPool(cfg) if pool is None else pool
    week = str(script.get("week", ""))
    lines_dir = out_dir / "lines"
    lines_dir.mkdir(parents=True, exist_ok=True)
    manifest: list[dict[str, Any]] = []
    usage_totals: dict[str, int] = {}
    hits = 0
    misses = 0

    for act in script.get("acts", []):
        act_id = act.get("act")
        chapter_title = str(act.get("chapter_title", ""))
        for beat in act.get("beats", []):
            bid = str(beat["beat_id"])
            pause_after_ms = int(beat.get("pause_after_ms", cfg.episode.pause_act_break_ms))
            turns = beat.get("turns") or []
            for ti, turn in enumerate(turns):
                speaker = str(turn["speaker"]).lower()
                spoken_text = str(turn["spoken_text"])
                display_text = str(turn["display_text"])
                cached_wav, dur_s, is_hit, usage_meta = _synthesize_turn_with_usage(
                    active_pool,
                    cfg,
                    speaker=speaker,
                    spoken_text=spoken_text,
                    week=week,
                )
                if is_hit:
                    hits += 1
                else:
                    misses += 1
                if usage_meta:
                    for uk, uv in usage_meta.items():
                        usage_totals[uk] = usage_totals.get(uk, 0) + uv
                local_wav = lines_dir / f"{bid}_t{ti}_{speaker}.wav"
                shutil.copy2(cached_wav, local_wav)
                # Gap after turn: beat pause on final turn of beat, else same/handoff pause.
                if ti == len(turns) - 1:
                    gap_ms = pause_after_ms
                else:
                    next_spk = str(turns[ti + 1]["speaker"]).lower()
                    gap_ms = cfg.episode.pause_same_speaker_ms if next_spk == speaker else cfg.episode.pause_turn_handoff_ms
                manifest.append({
                    "act": act_id,
                    "chapter_title": chapter_title,
                    "beat_id": bid,
                    "turn_index": ti,
                    "speaker": speaker,
                    "display_text": display_text,
                    "spoken_text": spoken_text,
                    "wav": local_wav.name,
                    "duration_s": round(dur_s, 6),
                    "gap_after_ms": gap_ms,
                    "usage_metadata": usage_meta,
                })

    payload = {
        "week": week,
        "model": cfg.models.tts,
        "sample_rate": cfg.episode.sample_rate,
        "cache_hits": hits,
        "cache_misses": misses,
        "usage_totals": usage_totals,
        "turns": manifest,
    }
    manifest_path = out_dir / "tts_manifest.json"
    tmp_manifest = manifest_path.with_name(f".{manifest_path.stem}.{os.getpid()}.tmp.json")
    try:
        tmp_manifest.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        os.replace(tmp_manifest, manifest_path)
    finally:
        tmp_manifest.unlink(missing_ok=True)
    return payload
