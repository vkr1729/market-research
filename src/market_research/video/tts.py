"""Single-turn Vertex AI TTS synthesis (`gemini-3.8-flash-tts`) with SHA-256 line caching."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import time
import wave
from pathlib import Path
from typing import Any

from .config import ROOT, DeskEpisodeConfig, VideoConfig
from .gcp import VertexClientPool, convert_usd

_log = logging.getLogger(__name__)

AUDITION_LINE = (
    "SOFR minus IORB held near zero while 2s10s steepened three basis points. "
    "Hold on — GDX, GDXJ, Nifty fifty, VVIX, MOVE, TGCR, SRF, and Δ26w gold tell a different story."
)


def _hints_hash(hints: dict[str, str]) -> str:
    payload = json.dumps(sorted(hints.items()), ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:12]


def _validate_atempo(atempo: float) -> float:
    val = float(atempo)
    if not (0.75 <= val <= 1.25):
        raise ValueError(f"atempo must be within [0.75, 1.25], got {atempo!r}")
    return val


def line_cache_key(
    model: str,
    voice: str,
    style: str,
    spoken_text: str,
    hints_hash: str,
    *,
    atempo: float = 1.0,
    language_code: str = "",
    take: int = 1,
) -> str:
    payload: list[Any] = [model, voice, style, spoken_text, hints_hash]
    tempo = _validate_atempo(atempo)
    if abs(tempo - 1.0) > 1e-6:
        payload.append(round(tempo, 4))
    lang = language_code.strip()
    if lang:
        payload.append(f"lang={lang}")
    if hints_hash != _hints_hash({}):
        payload.append("hints=spoken")  # older files were made without the hints, so do not reuse them
    if take > 1:
        payload.append(f"take={take}")
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _apply_hints(text: str, hints: dict[str, str]) -> str:
    if not hints:
        return text
    unit_keys = sorted((k for k in hints if k in ("bp", "bps", "pp")), key=len, reverse=True)
    other_keys = sorted((k for k in hints if k not in ("bp", "bps", "pp")), key=len, reverse=True)
    out = text
    if other_keys:
        rx = re.compile(r"(?<![A-Za-z0-9])(?:" + "|".join(map(re.escape, other_keys)) + r")(?![A-Za-z0-9])")
        out = rx.sub(lambda m: hints[m.group(0)], out)
    if unit_keys:
        urx = re.compile(r"(?<![A-Za-z])(?:" + "|".join(map(re.escape, unit_keys)) + r")(?![A-Za-z0-9])")
        out = urx.sub(
            lambda m: (" " if m.start() > 0 and m.string[m.start() - 1].isdigit() else "") + hints[m.group(0)],
            out,
        )
    return out


def estimate_tts_cost_usd(spoken_text: str) -> float:
    """Calibrated Jan 2027+ USD estimate (`122 WPM`, `1.6` prompt tok/w, `25 tok/s`, `$1/$18` per 1M)."""
    words = max(1, len(spoken_text.split()))
    est_s = max(2.0, words / (122.0 / 60.0))
    usd = (words * 1.6 * 1.0 + est_s * 25.0 * 18.0) / 1_000_000.0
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


def _normalize_line_wav(
    raw_wav: Path,
    out_wav: Path,
    sample_rate: int = 48000,
    *,
    atempo: float = 1.0,
) -> float:
    """Resample 24 kHz mono WAV → 48 kHz stereo PCM atomically with optional `atempo` and micro-fades."""
    tempo = _validate_atempo(atempo)
    use_atempo = abs(tempo - 1.0) > 1e-6
    dur = wav_duration_s(raw_wav)
    eff_dur = dur / tempo if use_atempo else dur
    parts = [f"aresample={sample_rate}"]
    if use_atempo:
        parts.append(f"atempo={tempo:.4f}")
    if eff_dur > 0.001:
        fade_d = min(0.008, eff_dur / 2.0)
        fade_out_st = max(fade_d, eff_dur - fade_d)
        parts.append(f"afade=t=in:st=0:d={fade_d:.6f}")
        parts.append(f"afade=t=out:st={fade_out_st:.6f}:d={fade_d:.6f}")
    af = ",".join(parts)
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
    language_code: str = "",
) -> tuple[bytes, dict[str, int] | None]:
    from google.genai import types

    speech_kwargs: dict[str, Any] = {
        "voice_config": types.VoiceConfig(
            prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=voice)
        )
    }
    lang = language_code.strip()
    if lang:
        speech_kwargs["language_code"] = lang
    cfg = types.GenerateContentConfig(
        response_modalities=["AUDIO"],
        speech_config=types.SpeechConfig(**speech_kwargs),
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


def _resolve_voice_and_style(cfg: VideoConfig, speaker: str) -> tuple[str, str]:
    spk = (speaker or "").strip().lower()
    if spk == "narrator":
        return cfg.voices.narrator, cfg.voices.narrator_style
    if spk == "strategist":
        return cfg.voices.strategist, cfg.voices.strategist_style
    if spk == "skeptic":
        return cfg.voices.skeptic, cfg.voices.skeptic_style
    raise ValueError(f"Unknown TTS speaker {speaker!r}; expected narrator|strategist|skeptic.")


def prune_tts_cache(
    cache_dir: Path,
    *,
    max_age_days: int = 28,
    max_bytes: int = 2 * 1024**3,
    now_ts: float | None = None,
) -> tuple[int, int]:
    """Evict cached TTS WAVs older than `max_age_days` or exceeding `max_bytes` (oldest first)."""
    if not cache_dir.exists():
        return 0, 0
    cutoff = (time.time() if now_ts is None else now_ts) - max_age_days * 86400.0
    files: list[tuple[float, int, Path]] = []
    for p in cache_dir.glob("*.wav"):
        if p.name.startswith("."):
            continue
        try:
            st = p.stat()
        except OSError:
            continue
        files.append((st.st_mtime, st.st_size, p))

    removed = 0
    freed = 0
    kept: list[tuple[float, int, Path]] = []
    for mtime, size, p in sorted(files, key=lambda row: row[0]):
        if mtime < cutoff:
            try:
                p.unlink()
                removed += 1
                freed += size
            except OSError:
                kept.append((mtime, size, p))
        else:
            kept.append((mtime, size, p))

    total_bytes = sum(size for _mt, size, _p in kept)
    for _mtime, size, p in kept:
        if total_bytes <= max_bytes:
            break
        try:
            p.unlink()
            removed += 1
            freed += size
            total_bytes -= size
        except OSError:
            continue
    return removed, freed


def _synthesize_turn_with_usage(
    pool: VertexClientPool,
    cfg: VideoConfig,
    *,
    speaker: str,
    spoken_text: str,
    week: str,
    cache_dir: Path | None = None,
    pronounce_overrides: dict[str, str] | None = None,
    before_miss: Any = None,
    atempo: float = 1.0,
    take: int = 1,
) -> tuple[Path, float, bool, dict[str, int] | None]:
    tempo = _validate_atempo(atempo)
    voice, style = _resolve_voice_and_style(cfg, speaker)
    lang = cfg.voices.narrator_language_code.strip() if (speaker or "").strip().lower() == "narrator" else ""
    hints = (
        {**cfg.episode.pronounce_hints, **pronounce_overrides}
        if pronounce_overrides
        else cfg.episode.pronounce_hints
    )
    h_hints = _hints_hash(hints)
    key = line_cache_key(cfg.models.tts, voice, style, spoken_text, h_hints, atempo=tempo, language_code=lang, take=take)
    cdir = cache_dir if cache_dir is not None else (ROOT / cfg.cache.tts_cache_dir)
    out_wav = cdir / f"{key}.wav"
    cached_dur = _is_valid_cached_wav(out_wav, cfg.episode.sample_rate)
    if cached_dur is not None:
        return out_wav, cached_dur, True, None

    if callable(before_miss):
        before_miss(spoken_text)

    cdir.mkdir(parents=True, exist_ok=True)
    raw_wav = cdir / f"{key}.{os.getpid()}.raw.wav"
    est_cost_usd = estimate_tts_cost_usd(spoken_text)

    def _call(client: Any, _profile: Any) -> tuple[bytes, dict[str, int] | None]:
        return _synth_one_vertex(
            client, cfg.models.tts, voice, style, _apply_hints(spoken_text, hints), speaker=speaker, language_code=lang
        )

    meta: dict[str, Any] = {"speaker": speaker, "voice": voice, "chars": len(spoken_text), "has_style": bool(style)}
    if abs(tempo - 1.0) > 1e-6:
        meta["atempo"] = round(tempo, 4)
    if lang:
        meta["language_code"] = lang
    (audio_bytes, usage_meta), _prof = pool.run(
        kind="tts",
        model=cfg.models.tts,
        location=cfg.models.tts_location,
        est_cost_usd=est_cost_usd,
        fn=_call,
        week=week,
        meta=meta,
    )
    raw_wav.write_bytes(audio_bytes)
    try:
        dur = _normalize_line_wav(raw_wav, out_wav, sample_rate=cfg.episode.sample_rate, atempo=tempo)
    finally:
        raw_wav.unlink(missing_ok=True)
    return out_wav, dur, False, usage_meta


def synthesize_script_turns(
    script: dict[str, Any],
    cfg: VideoConfig,
    out_dir: Path,
    *,
    pool: VertexClientPool | None = None,
    max_calls: int | None = None,
    max_chars: int | None = None,
    desk_cfg: DeskEpisodeConfig | None = None,
    atempo: float | None = None,
) -> dict[str, Any]:
    """Synthesize every turn in `video_script.json` into cached 48 kHz WAVs + manifest."""
    default_act_pause = desk_cfg.pause_act_break_ms if desk_cfg is not None else cfg.episode.pause_act_break_ms
    same_spk_pause = desk_cfg.pause_same_speaker_ms if desk_cfg is not None else cfg.episode.pause_same_speaker_ms
    handoff_pause = desk_cfg.pause_turn_handoff_ms if desk_cfg is not None else cfg.episode.pause_turn_handoff_ms
    eff_atempo = _validate_atempo(
        atempo if atempo is not None else (desk_cfg.atempo if desk_cfg is not None else 1.0)
    )

    active_pool = VertexClientPool(cfg) if pool is None else pool
    week = str(script.get("week", ""))
    lines_dir = out_dir / "lines"
    lines_dir.mkdir(parents=True, exist_ok=True)
    takes_path = out_dir / "takes.json"
    takes_map: dict[str, int] = {}
    if takes_path.is_file():
        try:
            raw_takes = json.loads(takes_path.read_text(encoding="utf-8"))
            if isinstance(raw_takes, dict):
                from ..spend import MAX_TAKES
                for k, v in raw_takes.items():
                    if isinstance(v, int) and v >= 1:
                        takes_map[str(k)] = min(v, MAX_TAKES)
        except (OSError, json.JSONDecodeError):
            pass
    manifest: list[dict[str, Any]] = []
    usage_totals: dict[str, int] = {}
    hits = 0
    misses = 0
    synth_chars = 0

    def _guard_miss(text: str) -> None:
        if max_calls is not None and misses >= max_calls:
            raise RuntimeError(f"Per-run TTS call cap exceeded (max_calls={max_calls}).")
        if max_chars is not None and synth_chars + len(text) > max_chars:
            raise RuntimeError(
                f"Per-run TTS character cap exceeded ({synth_chars + len(text)} > {max_chars})."
            )

    for act in script.get("acts", []):
        act_id = act.get("act")
        chapter_title = str(act.get("chapter_title", ""))
        for beat in act.get("beats", []):
            bid = str(beat["beat_id"])
            pause_after_ms = int(beat.get("pause_after_ms", default_act_pause))
            beat_overrides = beat.get("pronounce_overrides") if isinstance(beat.get("pronounce_overrides"), dict) else None
            turns = beat.get("turns") or []
            for ti, turn in enumerate(turns):
                speaker = str(turn["speaker"]).lower()
                spoken_text = str(turn["spoken_text"])
                display_text = str(turn["display_text"])
                turn_overrides = turn.get("pronounce_overrides") if isinstance(turn.get("pronounce_overrides"), dict) else None
                merged_overrides = None
                if beat_overrides or turn_overrides:
                    merged_overrides = {**(beat_overrides or {}), **(turn_overrides or {})}
                take_num = takes_map.get(f"{bid}:t{ti}", 1)
                cached_wav, dur_s, is_hit, usage_meta = _synthesize_turn_with_usage(
                    active_pool,
                    cfg,
                    speaker=speaker,
                    spoken_text=spoken_text,
                    week=week,
                    pronounce_overrides=merged_overrides,
                    before_miss=_guard_miss,
                    atempo=eff_atempo,
                    take=take_num,
                )
                if is_hit:
                    hits += 1
                else:
                    misses += 1
                    synth_chars += len(spoken_text)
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
                    gap_ms = same_spk_pause if next_spk == speaker else handoff_pause
                manifest.append({
                    "act": act_id,
                    "chapter_title": chapter_title,
                    "beat_id": bid,
                    "turn_index": ti,
                    "speaker": speaker,
                    "display_text": display_text,
                    "spoken_text": spoken_text,
                    "wav": local_wav.name,
                    "take": take_num,
                    "duration_s": round(dur_s, 6),
                    "gap_after_ms": gap_ms,
                    "usage_metadata": usage_meta,
                })

    payload: dict[str, Any] = {
        "week": week,
        "model": cfg.models.tts,
        "sample_rate": cfg.episode.sample_rate,
        "cache_hits": hits,
        "cache_misses": misses,
        "usage_totals": usage_totals,
        "turns": manifest,
    }
    if abs(eff_atempo - 1.0) > 1e-6:
        payload["atempo"] = round(eff_atempo, 4)
    manifest_path = out_dir / "tts_manifest.json"
    tmp_manifest = manifest_path.with_name(f".{manifest_path.stem}.{os.getpid()}.tmp.json")
    try:
        tmp_manifest.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        os.replace(tmp_manifest, manifest_path)
    finally:
        tmp_manifest.unlink(missing_ok=True)
    return payload
