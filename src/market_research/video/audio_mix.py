"""Sample-exact 48 kHz speech stitch, tactile SFX, offline numpy ambient bed, speech-first 2-pass loudnorm."""

from __future__ import annotations

import json
import logging
import math
import os
import re
import shutil
import struct
import subprocess
import wave
from pathlib import Path
from typing import Any

import numpy as np

_log = logging.getLogger(__name__)
VALID_SFX_STYLES = frozenset({"whoosh", "paper_tick"})


def _make_whoosh_sfx(out_wav: Path, *, sample_rate: int = 48000, duration_s: float = 0.28) -> Path:
    """Gentle low-amplitude band-shaped sine sweep for act transitions (zero harsh noise)."""
    n = max(1, int(sample_rate * duration_s))
    frames = bytearray()
    for i in range(n):
        t = i / float(sample_rate)
        env = math.sin(math.pi * t / duration_s) ** 2
        freq = 120.0 + 180.0 * (t / duration_s)
        sample = int(32767 * 0.045 * env * math.sin(2.0 * math.pi * freq * t))
        frames.extend(struct.pack("<hh", sample, sample))
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(frames))
    return out_wav


def _make_paper_tick_sfx(out_wav: Path, *, sample_rate: int = 48000, duration_s: float = 0.085) -> Path:
    """Warm low-pass tactile paper/folio cue generated deterministically with numpy."""
    n = max(1, int(sample_rate * duration_s))
    t = np.arange(n, dtype=np.float64) / float(sample_rate)
    rng = np.random.default_rng(202652)
    attack = np.minimum(1.0, t / 0.004)
    decay = np.exp(-t / 0.018)
    env = attack * decay
    body = 0.55 * np.sin(2.0 * np.pi * 240.0 * t) + 0.30 * np.sin(2.0 * np.pi * 430.0 * t)
    noise = rng.standard_normal(n)
    # Two-stage low-pass smoothing keeps the tick warm and paper-like (no harsh hiss).
    kernel = np.hanning(31)
    kernel /= kernel.sum()
    soft_noise = np.convolve(noise, kernel, mode="same")
    mono = (0.72 * body + 0.28 * soft_noise) * env
    peak = float(np.max(np.abs(mono))) if n else 0.0
    if peak > 0:
        mono = mono / peak * 0.038
    pcm = np.clip(np.round(mono * 32767.0), -32768, 32767).astype("<i2")
    stereo = np.column_stack((pcm, pcm))
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(stereo.tobytes())
    return out_wav


def _generate_ambient_pad_array(total_samples: int, *, sample_rate: int = 48000) -> np.ndarray:
    """Synthesize a deterministic warm editorial ambient pad (`(N, 2)` float32, peak `-3 dBFS`)."""
    if total_samples <= 0:
        return np.zeros((0, 2), dtype=np.float32)
    # Soft Dmaj7 -> Bm7 -> Gmaj7 -> A6sus4 progression (16 s per bar, slow cosine crossfades).
    chords: tuple[tuple[float, ...], ...] = (
        (146.83, 220.00, 277.18, 369.99),  # Dmaj7
        (123.47, 185.00, 220.00, 293.66),  # Bm7
        (98.00, 146.83, 185.00, 246.94),   # Gmaj7
        (110.00, 164.81, 220.00, 293.66),  # A6sus4
    )
    bar_s = 16.0
    xfade_s = 4.0
    cycle_s = bar_s * len(chords)
    bar_n = max(1, int(bar_s * sample_rate))
    xfade_n = min(bar_n // 2, int(xfade_s * sample_rate))

    t = np.arange(total_samples, dtype=np.float64) / float(sample_rate)
    bar_idx = np.floor((t % cycle_s) / bar_s).astype(np.int64) % len(chords)
    pos_in_bar = np.floor((t % bar_s) * sample_rate).astype(np.int64)

    left = np.zeros(total_samples, dtype=np.float64)
    right = np.zeros(total_samples, dtype=np.float64)
    lfo_l = 0.90 + 0.10 * np.sin(2.0 * np.pi * t / 19.0)
    lfo_r = 0.90 + 0.10 * np.sin(2.0 * np.pi * t / 23.0 + 1.1)

    for ci, freqs in enumerate(chords):
        # Smooth chord weight with raised-cosine crossfade across bar boundaries.
        mask = bar_idx == ci
        next_mask = (bar_idx == (ci - 1) % len(chords)) & (pos_in_bar >= bar_n - xfade_n)
        active = mask | next_mask
        if not np.any(active):
            continue
        ta = t[active]
        w = np.ones(ta.shape[0], dtype=np.float64)
        cur_local = mask[active]
        # Fade out trailing xfade_n samples of this bar.
        if xfade_n > 0:
            tail = cur_local & (pos_in_bar[active] >= bar_n - xfade_n)
            if np.any(tail):
                u = (pos_in_bar[active][tail] - (bar_n - xfade_n)) / float(xfade_n)
                w[tail] = 0.5 * (1.0 + np.cos(np.pi * u))
            lead = next_mask[active]
            if np.any(lead):
                u = (pos_in_bar[active][lead] - (bar_n - xfade_n)) / float(xfade_n)
                w[lead] = 0.5 * (1.0 - np.cos(np.pi * u))

        sig_l = np.zeros(ta.shape[0], dtype=np.float64)
        sig_r = np.zeros(ta.shape[0], dtype=np.float64)
        for fi, f0 in enumerate(freqs):
            gain = 1.0 / (1.0 + 0.55 * fi)
            detune = 0.18 if (fi % 2 == 0) else -0.18
            sig_l += gain * np.sin(2.0 * np.pi * (f0 - detune * 0.5) * ta)
            sig_r += gain * np.sin(2.0 * np.pi * (f0 + detune * 0.5) * ta)
            # Gentle octave-up warmth kept quiet so speech frequencies stay unobstructed.
            sig_l += 0.10 * gain * np.sin(2.0 * np.pi * (f0 * 2.0) * ta + 0.3 * fi)
            sig_r += 0.10 * gain * np.sin(2.0 * np.pi * (f0 * 2.0) * ta - 0.3 * fi)
        left[active] += w * sig_l
        right[active] += w * sig_r

    stereo = np.column_stack((left * lfo_l, right * lfo_r))
    peak = float(np.max(np.abs(stereo)))
    target_peak = 10.0 ** (-3.0 / 20.0)
    if peak > 0:
        stereo *= target_peak / peak
    return stereo.astype(np.float32)


def generate_ambient_bed(out_wav: Path, *, total_samples: int, sample_rate: int = 48000) -> Path:
    """Write a deterministic offline numpy warm ambient pad bed (zero network, zero Content ID)."""
    pad = _generate_ambient_pad_array(total_samples, sample_rate=sample_rate)
    pcm = np.clip(np.round(pad * 32767.0), -32768, 32767).astype("<i2")
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    tmp_wav = out_wav.with_name(f".{out_wav.stem}.{os.getpid()}.bed.tmp.wav")
    try:
        with wave.open(str(tmp_wav), "wb") as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(pcm.tobytes())
        os.replace(tmp_wav, out_wav)
        return out_wav
    finally:
        tmp_wav.unlink(missing_ok=True)


def build_bed_envelope(
    timeline: dict[str, Any],
    *,
    total_samples: int,
    sample_rate: int = 48000,
    speech_db: float = -24.0,
    break_db: float = -17.0,
    fade_in_s: float = 1.5,
    fade_out_s: float = 3.5,
    ramp_s: float = 0.30,
) -> np.ndarray:
    """Timeline-driven bed envelope: `-24 dB` under speech, `-17 dB` in breaks/End Slate, smooth fades."""
    if total_samples <= 0:
        return np.zeros(0, dtype=np.float32)
    speech_gain = 10.0 ** (speech_db / 20.0)
    break_gain = 10.0 ** (break_db / 20.0)
    env = np.full(total_samples, break_gain, dtype=np.float64)

    for row in timeline.get("turns", []):
        st = max(0, int(row.get("start_sample", 0)))
        en = row.get("end_sample")
        if en is None:
            dur = float(row.get("duration_s", 0.0))
            en = st + int(round(dur * sample_rate))
        en = min(total_samples, max(st, int(en)))
        if en > st:
            env[st:en] = speech_gain

    # Smooth transitions around chapter breaks and the trailing End Slate hold.
    win = max(1, min(total_samples, int(round(ramp_s * sample_rate))))
    if win > 1:
        kernel = np.hanning(win * 2 + 1)
        kernel /= kernel.sum()
        env = np.convolve(np.pad(env, win, mode="edge"), kernel, mode="valid")
    env = np.clip(env, 0.0, max(speech_gain, break_gain))

    # Clamp fades gracefully on ultra-short test timelines so audio isn't completely muted.
    dur_s = total_samples / float(sample_rate)
    fi_n = min(int(round(min(fade_in_s, dur_s * 0.4) * sample_rate)), total_samples)
    fo_n = min(int(round(min(fade_out_s, dur_s * 0.45) * sample_rate)), total_samples)
    if fi_n > 1:
        env[:fi_n] *= 0.5 * (1.0 - np.cos(np.pi * np.linspace(0.0, 1.0, fi_n)))
    if fo_n > 1:
        env[-fo_n:] *= 0.5 * (1.0 + np.cos(np.pi * np.linspace(0.0, 1.0, fo_n)))
    return env.astype(np.float32)


def _load_wav_float32(wav_path: Path, *, sample_rate: int, total_samples: int, loop: bool = False) -> np.ndarray:
    with wave.open(str(wav_path), "rb") as wf:
        if (wf.getnchannels(), wf.getsampwidth(), wf.getframerate()) != (2, 2, sample_rate):
            raise ValueError(
                f"Expected stereo 16-bit {sample_rate} Hz WAV for {wav_path}, "
                f"got {(wf.getnchannels(), wf.getsampwidth(), wf.getframerate())}"
            )
        raw = wf.readframes(wf.getnframes())
    arr = np.frombuffer(raw, dtype="<i2").reshape(-1, 2).astype(np.float32) / 32768.0
    if arr.shape[0] == 0:
        return np.zeros((total_samples, 2), dtype=np.float32)
    if loop and arr.shape[0] < total_samples:
        reps = (total_samples + arr.shape[0] - 1) // arr.shape[0]
        arr = np.tile(arr, (reps, 1))[:total_samples]
    elif arr.shape[0] > total_samples:
        arr = arr[:total_samples]
    elif arr.shape[0] < total_samples:
        pad = np.zeros((total_samples - arr.shape[0], 2), dtype=np.float32)
        arr = np.vstack((arr, pad))
    return arr


def _write_wav_float32(path: Path, data: np.ndarray, *, sample_rate: int) -> Path:
    pcm = np.clip(np.round(data * 32767.0), -32768, 32767).astype("<i2")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_wav = path.with_name(f".{path.stem}.{os.getpid()}.f32.tmp.wav")
    try:
        with wave.open(str(tmp_wav), "wb") as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(pcm.tobytes())
        os.replace(tmp_wav, path)
        return path
    finally:
        tmp_wav.unlink(missing_ok=True)


def _conform_bed_to_wav(src_bed: Path, dst_wav: Path, *, sample_rate: int, total_samples: int) -> Path:
    dur_s = total_samples / float(sample_rate)
    subprocess.run(
        [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-stream_loop", "-1", "-i", str(src_bed),
            "-t", f"{dur_s:.4f}",
            "-ar", str(sample_rate), "-ac", "2", "-c:a", "pcm_s16le",
            str(dst_wav),
        ],
        check=True,
    )
    return dst_wav


def _is_finite_loudnorm(stats: dict[str, Any]) -> bool:
    keys = ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")
    try:
        return all(k in stats and math.isfinite(float(stats[k])) for k in keys)
    except (TypeError, ValueError):
        return False


def _enforce_sample_length(wav_path: Path, *, sample_rate: int, target_samples: int) -> None:
    """Trim or zero-pad a 48 kHz stereo PCM16 WAV to exact `target_samples` frames."""
    with wave.open(str(wav_path), "rb") as wf:
        raw = wf.readframes(wf.getnframes())
    want_bytes = target_samples * 4
    if len(raw) > want_bytes:
        raw = raw[:want_bytes]
    elif len(raw) < want_bytes:
        raw = raw + bytes(want_bytes - len(raw))
    tmp_wav = wav_path.with_name(f".{wav_path.stem}.{os.getpid()}.len.tmp.wav")
    try:
        with wave.open(str(tmp_wav), "wb") as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(raw)
        os.replace(tmp_wav, wav_path)
    finally:
        tmp_wav.unlink(missing_ok=True)


def measure_ebur128(wav_path: Path) -> dict[str, float | None]:
    """Measure integrated loudness (LUFS) and True Peak (dBTP/dBFS) via ffmpeg `ebur128=peak=true`."""
    probe = subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-i", str(wav_path),
            "-af", "ebur128=peak=true",
            "-f", "null", "-",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    tp_match = re.search(r"True peak:\s*Peak:\s*([+-]?(?:\d+(?:\.\d+)?|inf))\s*dBFS", probe.stderr, re.I)
    i_match = re.search(r"Integrated loudness:\s*I:\s*([+-]?(?:\d+(?:\.\d+)?|inf))\s*LUFS", probe.stderr, re.I)
    tp = float(tp_match.group(1)) if tp_match else None
    integ = float(i_match.group(1)) if i_match else None
    return {
        "integrated_lufs": integ if (integ is not None and math.isfinite(integ)) else None,
        "true_peak_dbtp": tp if (tp is not None and math.isfinite(tp)) else None,
    }


def _apply_true_peak_limiter(src_wav: Path, dst_wav: Path, *, sample_rate: int, target_samples: int) -> None:
    """Apply 4x-oversampled `alimiter=limit=-1.8dB:level=false` for true-peak control without auto-gain."""
    tmp_dst = dst_wav.with_name(f".{dst_wav.stem}.{os.getpid()}.lim.tmp.wav")
    oversample_rate = sample_rate * 4
    try:
        subprocess.run(
            [
                "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                "-i", str(src_wav),
                "-af", f"aresample={oversample_rate},alimiter=limit=-1.8dB:level=false,aresample={sample_rate}",
                "-ar", str(sample_rate), "-ac", "2", "-c:a", "pcm_s16le",
                str(tmp_dst),
            ],
            check=True,
        )
        os.replace(tmp_dst, dst_wav)
    finally:
        tmp_dst.unlink(missing_ok=True)
    _enforce_sample_length(dst_wav, sample_rate=sample_rate, target_samples=target_samples)


def _mix_act_sfx_into_buffer(
    buf: bytearray,
    ordered_turns: list[tuple[int, int, dict[str, Any]]],
    *,
    sr: int,
    tmp_dir: Path,
    sfx_style: str,
) -> None:
    if sfx_style not in VALID_SFX_STYLES:
        raise ValueError(f"Unsupported sfx_style {sfx_style!r}; expected one of {sorted(VALID_SFX_STYLES)}")
    sfx_path = tmp_dir / f"_{sfx_style}_{os.getpid()}.wav"
    try:
        seen_acts: set[str] = set()
        prev_end = 0
        min_gap_samples = int(0.05 * sr)
        for start, end, row in ordered_turns:
            ak = str(row["act"])
            if ak not in seen_acts:
                seen_acts.add(ak)
                if len(seen_acts) > 1:
                    if sfx_style == "paper_tick" and ak.lower() == "slate":
                        prev_end = max(prev_end, end)
                        continue
                    gap_start = prev_end
                    gap_end = start
                    gap_len = gap_end - gap_start
                    if gap_len >= min_gap_samples:
                        if sfx_style == "paper_tick":
                            cue_len = min(int(0.085 * sr), gap_len)
                            cue_start = gap_start + (gap_len - cue_len) // 2
                            _make_paper_tick_sfx(sfx_path, sample_rate=sr, duration_s=cue_len / float(sr))
                        else:
                            cue_len = min(int(0.28 * sr), gap_len)
                            cue_start = gap_end - cue_len
                            _make_whoosh_sfx(sfx_path, sample_rate=sr, duration_s=cue_len / float(sr))
                        with wave.open(str(sfx_path), "rb") as wf:
                            sfx_raw = wf.readframes(wf.getnframes())
                        sfx_samples = struct.unpack(f"<{len(sfx_raw) // 2}h", sfx_raw)
                        max_bytes = min(len(buf), gap_end * 4)
                        for j in range(len(sfx_samples)):
                            b_idx = cue_start * 4 + j * 2
                            if b_idx + 2 > max_bytes or b_idx < gap_start * 4:
                                break
                            cur = struct.unpack_from("<h", buf, b_idx)[0]
                            mixed = max(-32768, min(32767, cur + sfx_samples[j]))
                            struct.pack_into("<h", buf, b_idx, mixed)
            prev_end = max(prev_end, end)
    finally:
        sfx_path.unlink(missing_ok=True)


def stitch_speech_bus(
    timeline: dict[str, Any],
    lines_dir: Path,
    out_wav: Path,
    *,
    sfx_style: str = "whoosh",
    include_sfx: bool = True,
) -> Path:
    """Stitch per-turn 48 kHz stereo WAVs to exact `total_samples` (`durationInFrames × 2,000`)."""
    if sfx_style not in VALID_SFX_STYLES:
        raise ValueError(f"Unsupported sfx_style {sfx_style!r}; expected one of {sorted(VALID_SFX_STYLES)}")
    sr = int(timeline["sample_rate"])
    total_samples = int(timeline["total_samples"])
    out_wav.parent.mkdir(parents=True, exist_ok=True)

    # 2 channels × 2 bytes (int16) = 4 bytes per sample frame
    buf = bytearray(total_samples * 4)
    ordered_turns: list[tuple[int, int, dict[str, Any]]] = []
    for row in timeline.get("turns", []):
        wav_path = lines_dir / row["wav"]
        start = int(row["start_sample"])
        with wave.open(str(wav_path), "rb") as wf:
            fmt = (wf.getnchannels(), wf.getsampwidth(), wf.getframerate())
            if fmt != (2, 2, sr):
                raise ValueError(
                    f"Expected stereo 16-bit {sr} Hz WAV (2, 2, {sr}) for {wav_path}, got {fmt}"
                )
            n_frames = wf.getnframes()
            raw = wf.readframes(n_frames)
        byte_off = start * 4
        end = min(len(buf), byte_off + len(raw))
        if end > byte_off >= 0:
            buf[byte_off:end] = raw[: end - byte_off]
        ordered_turns.append((start, start + n_frames, row))

    if include_sfx:
        _mix_act_sfx_into_buffer(buf, ordered_turns, sr=sr, tmp_dir=out_wav.parent, sfx_style=sfx_style)

    tmp_wav = out_wav.with_name(f".{out_wav.stem}.{os.getpid()}.tmp.wav")
    try:
        with wave.open(str(tmp_wav), "wb") as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            wf.writeframes(bytes(buf))
        os.replace(tmp_wav, out_wav)
    finally:
        tmp_wav.unlink(missing_ok=True)
    return out_wav


def _two_pass_loudnorm(src_wav: Path, dst_wav: Path, *, sample_rate: int = 48000, target_samples: int | None = None) -> None:
    """Apply 2-pass linear YouTube loudness normalization (`-14 LUFS`, `-1.5 dBTP`).

    Bypasses pass 2 cleanly when pass-1 stats are non-finite (e.g. silent/near-silent audio).
    """
    dst_wav.parent.mkdir(parents=True, exist_ok=True)
    probe = subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-i", str(src_wav),
            "-af", "loudnorm=I=-14:TP=-1.5:LRA=11:print_format=json",
            "-f", "null", "-",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", probe.stderr, re.S)
    if not m:
        raise RuntimeError("Could not parse ffmpeg loudnorm JSON stats.")
    st = json.loads(m.group(0))
    if not _is_finite_loudnorm(st):
        _log.warning("Loudnorm pass-1 stats non-finite (silent audio?); bypassing pass 2 for %s", src_wav)
        if src_wav.resolve() != dst_wav.resolve():
            tmp_copy = dst_wav.with_name(f".{dst_wav.stem}.{os.getpid()}.copy.tmp.wav")
            try:
                shutil.copy2(src_wav, tmp_copy)
                os.replace(tmp_copy, dst_wav)
            finally:
                tmp_copy.unlink(missing_ok=True)
    else:
        af = (
            f"loudnorm=I=-14:TP=-1.5:LRA=11:linear=true"
            f":measured_I={st['input_i']}:measured_TP={st['input_tp']}"
            f":measured_LRA={st['input_lra']}:measured_thresh={st['input_thresh']}"
            f":offset={st['target_offset']}"
        )
        tmp_dst = dst_wav.with_name(f".{dst_wav.stem}.{os.getpid()}.ln.tmp.wav")
        try:
            cmd = [
                "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                "-i", str(src_wav),
                "-af", af,
                "-ar", str(sample_rate), "-ac", "2", "-c:a", "pcm_s16le",
                str(tmp_dst),
            ]
            subprocess.run(cmd, check=True)
            os.replace(tmp_dst, dst_wav)
        finally:
            tmp_dst.unlink(missing_ok=True)

    if target_samples is not None:
        # Ensure exact frame-aligned sample length (`durationInFrames × 2,000` @ 48 kHz / 24 fps).
        _enforce_sample_length(dst_wav, sample_rate=sample_rate, target_samples=target_samples)


def build_final_mix(
    timeline: dict[str, Any],
    video_dir: Path,
    *,
    ambient_bed: Path | bool | None = None,
    sfx_style: str = "whoosh",
    max_true_peak_dbtp: float = -1.5,
) -> Path:
    """Produce final 48 kHz `-14 LUFS` stereo `mix.wav` with speech-first loudnorm and bed envelope.

    When `ambient_bed=True`, generates a deterministic offline numpy warm pad bed (zero network,
    zero Content ID). When `ambient_bed` is a `Path`, loops and shapes it with the same explicit
    timeline envelope (`-24 dB` under speech, `-17 dB` in breaks/End Slate, `1.5s` in / `3.5s` out).
    """
    if sfx_style not in VALID_SFX_STYLES:
        raise ValueError(f"Unsupported sfx_style {sfx_style!r}; expected one of {sorted(VALID_SFX_STYLES)}")
    sr = int(timeline["sample_rate"])
    total_samples = int(timeline["total_samples"])
    pid = os.getpid()
    speech_wav = video_dir / f"_speech_bus_{pid}.wav"
    speech_norm = video_dir / f"_speech_norm_{pid}.wav"
    bed_wav = video_dir / f"_bed_bus_{pid}.wav"
    pre_master = video_dir / f"_pre_master_{pid}.wav"
    mix_wav = video_dir / "mix.wav"

    use_bed = ambient_bed is True or (isinstance(ambient_bed, Path) and ambient_bed.exists())
    post_mix_sfx = sfx_style == "paper_tick"

    try:
        # Speech-first 2-pass loudnorm (`-14 LUFS`, `-1.5 dBTP`) strictly on the speech bus.
        stitch_speech_bus(
            timeline,
            video_dir / "lines",
            speech_wav,
            sfx_style=sfx_style,
            include_sfx=not post_mix_sfx,
        )
        _two_pass_loudnorm(speech_wav, speech_norm, sample_rate=sr, target_samples=total_samples)

        if use_bed or post_mix_sfx:
            mixed = _load_wav_float32(speech_norm, sample_rate=sr, total_samples=total_samples)
            if use_bed:
                if ambient_bed is True:
                    bed = _generate_ambient_pad_array(total_samples, sample_rate=sr)
                else:
                    assert isinstance(ambient_bed, Path)
                    _conform_bed_to_wav(ambient_bed, bed_wav, sample_rate=sr, total_samples=total_samples)
                    bed = _load_wav_float32(bed_wav, sample_rate=sr, total_samples=total_samples, loop=True)
                env = build_bed_envelope(timeline, total_samples=total_samples, sample_rate=sr)
                mixed = mixed + bed * env[:, None]

            if post_mix_sfx:
                sfx_buf = bytearray(total_samples * 4)
                ordered_turns: list[tuple[int, int, dict[str, Any]]] = []
                for row in timeline.get("turns", []):
                    st = int(row["start_sample"])
                    en = row.get("end_sample")
                    if en is None:
                        with wave.open(str(video_dir / "lines" / row["wav"]), "rb") as wf:
                            en = st + wf.getnframes()
                    ordered_turns.append((st, int(en), row))
                _mix_act_sfx_into_buffer(sfx_buf, ordered_turns, sr=sr, tmp_dir=video_dir, sfx_style=sfx_style)
                sfx_arr = np.frombuffer(bytes(sfx_buf), dtype="<i2").reshape(-1, 2).astype(np.float32) / 32768.0
                mixed = mixed + sfx_arr[:total_samples]

            np.clip(mixed, -1.0, 1.0, out=mixed)
            _write_wav_float32(pre_master, mixed, sample_rate=sr)
            _apply_true_peak_limiter(pre_master, mix_wav, sample_rate=sr, target_samples=total_samples)
        else:
            _apply_true_peak_limiter(speech_norm, mix_wav, sample_rate=sr, target_samples=total_samples)

        stats = measure_ebur128(mix_wav)
        tp = stats["true_peak_dbtp"]
        if tp is not None and tp > max_true_peak_dbtp:
            raise RuntimeError(
                f"Post-mix true peak {tp:.2f} dBTP exceeds limit {max_true_peak_dbtp:.2f} dBTP for {mix_wav}"
            )
        return mix_wav
    finally:
        for tmp_p in (speech_wav, speech_norm, bed_wav, pre_master):
            tmp_p.unlink(missing_ok=True)
