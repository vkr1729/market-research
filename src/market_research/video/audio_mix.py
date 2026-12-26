"""Sample-exact 48 kHz speech stitch, subtle SFX, optional YT Audio Library bed, 2-pass linear loudnorm."""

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

_log = logging.getLogger(__name__)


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


def stitch_speech_bus(timeline: dict[str, Any], lines_dir: Path, out_wav: Path) -> Path:
    """Stitch per-turn 48 kHz stereo WAVs to exact `total_samples` (`durationInFrames × 2,000`)."""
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

    # Mix subtle act-transition whoosh cues strictly inside actual inter-act gaps.
    sfx_path = out_wav.parent / f"_whoosh_{os.getpid()}.wav"
    try:
        seen_acts: set[str] = set()
        prev_end = 0
        min_gap_samples = int(0.05 * sr)
        for start, end, row in ordered_turns:
            ak = str(row["act"])
            if ak not in seen_acts:
                seen_acts.add(ak)
                if len(seen_acts) > 1:
                    gap_start = prev_end
                    gap_end = start
                    gap_len = gap_end - gap_start
                    if gap_len >= min_gap_samples:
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
    ambient_bed: Path | None = None,
) -> Path:
    """Produce final 48 kHz `-14 LUFS` stereo `mix.wav`, optionally ducking a YT Audio Library bed."""
    sr = int(timeline["sample_rate"])
    total_samples = int(timeline["total_samples"])
    speech_wav = video_dir / f"_speech_bus_{os.getpid()}.wav"
    pre_master = video_dir / f"_pre_master_{os.getpid()}.wav"
    mix_wav = video_dir / "mix.wav"

    try:
        stitch_speech_bus(timeline, video_dir / "lines", speech_wav)
        if ambient_bed is not None and ambient_bed.exists():
            # Loop bed via demuxer, conform to target sr/stereo, lower base, sidechain-duck beneath speech.
            fc = (
                f"[1:a]aformat=sample_rates={sr}:channel_layouts=stereo,volume=0.06[bed];"
                "[bed][0:a]sidechaincompress=threshold=0.02:ratio=4:attack=40:release=400[ducked];"
                "[0:a][ducked]amix=inputs=2:duration=first:normalize=0[out]"
            )
            subprocess.run(
                [
                    "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                    "-i", str(speech_wav),
                    "-stream_loop", "-1", "-i", str(ambient_bed),
                    "-filter_complex", fc,
                    "-map", "[out]",
                    "-ar", str(sr), "-ac", "2", "-c:a", "pcm_s16le",
                    str(pre_master),
                ],
                check=True,
            )
            norm_src = pre_master
        else:
            norm_src = speech_wav

        _two_pass_loudnorm(norm_src, mix_wav, sample_rate=sr, target_samples=total_samples)
        return mix_wav
    finally:
        speech_wav.unlink(missing_ok=True)
        pre_master.unlink(missing_ok=True)
