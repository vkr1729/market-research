"""Per-line `faster-whisper` word alignment projected onto ground-truth `display_text`.

Uses normalized `SequenceMatcher` alignment (`spoken_text` tokens → `display_text` tokens) so
captions never show raw ASR typos like 'SOFER' while flagging genuine TTS mispronunciations.
Sample-locked at `48 kHz` for zero drift over 10+ minutes.
"""

from __future__ import annotations

import difflib
import gc
import json
import logging
import re
import wave
from pathlib import Path
from typing import Any

from ..voice_check import score
from .config import EpisodeConfig

_log = logging.getLogger(__name__)

GLOSSARY_PROMPT = (
    "SOFR, IORB, TGCR, SRF, WALCL, WDTGAL, WLRRAL, ON RRP, LCLoR, TGA, bull flattening, "
    "HY OAS, BB OAS, CCC OAS, IG OAS, VIX, VVIX, VIX3M, VIX9D, VRP, "
    "MOVE, 2s10s, EFFR, GDX, GDXJ, GLD, SPX, RUT, SMH, XLC, XLRE, XLE, XLK, KRE, ITB, "
    "Nifty 50, KOSPI, Hang Seng, DAX, FTSE, USD/INR, USD/JPY, CFTC, COT, RRG, PCE, GDP, "
    "FOMC, BoJ, TSMC, Nvidia, Alphabet, AMD, WGC."
)


def _norm_token(tok: str) -> str:
    return re.sub(r"[^a-z0-9]", "", tok.lower())


def _split_tokens(text: str) -> list[str]:
    return [t for t in text.split() if t.strip()]


def project_word_timings(
    asr_words: list[dict[str, Any]],
    display_text: str,
    *,
    line_start_s: float,
    line_duration_s: float,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Map ASR timestamps onto clean `display_text` tokens with linear gap interpolation."""
    disp_tokens = _split_tokens(display_text)
    if not disp_tokens:
        return [], []
    if not asr_words:
        # Pure uniform fallback when ASR returns nothing (keeps timeline intact).
        step = line_duration_s / len(disp_tokens)
        return [
            {
                "word": tok,
                "start_s": round(line_start_s + i * step, 4),
                "end_s": round(line_start_s + (i + 1) * step, 4),
            }
            for i, tok in enumerate(disp_tokens)
        ], ["asr_empty_fallback"]

    norm_disp = [_norm_token(t) for t in disp_tokens]
    norm_asr = [_norm_token(w["word"]) for w in asr_words]
    sm = difflib.SequenceMatcher(a=norm_disp, b=norm_asr, autojunk=False)

    anchors: dict[int, tuple[float, float]] = {}
    mismatches: list[str] = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            for off in range(i2 - i1):
                w = asr_words[j1 + off]
                anchors[i1 + off] = (float(w["start"]), float(w["end"]))
        elif tag == "replace":
            span_start = float(asr_words[j1]["start"])
            span_end = float(asr_words[j2 - 1]["end"])
            n_d = max(1, i2 - i1)
            step = max(0.02, (span_end - span_start) / n_d)
            for off in range(i2 - i1):
                anchors[i1 + off] = (span_start + off * step, min(span_end, span_start + (off + 1) * step))
            if "".join(norm_disp[i1:i2]) != "".join(norm_asr[j1:j2]):
                mismatches.append(f"{' '.join(disp_tokens[i1:i2])} -> {' '.join(w['word'] for w in asr_words[j1:j2])}")

    out: list[dict[str, Any]] = []
    n = len(disp_tokens)
    for i, tok in enumerate(disp_tokens):
        if i in anchors:
            st, en = anchors[i]
        else:
            prev_i = max((k for k in anchors if k < i), default=None)
            next_i = min((k for k in anchors if k > i), default=None)
            lo = anchors[prev_i][1] if prev_i is not None else 0.0
            hi = anchors[next_i][0] if next_i is not None else line_duration_s
            span_n = (next_i if next_i is not None else n) - (prev_i + 1 if prev_i is not None else 0)
            pos = i - (prev_i + 1 if prev_i is not None else 0)
            step = max(0.02, (hi - lo) / max(1, span_n))
            st = lo + pos * step
            en = min(line_duration_s, st + step)
        st = max(0.0, min(line_duration_s, st))
        en = max(st + 0.01, min(line_duration_s, en))
        out.append({
            "word": tok,
            "start_s": round(line_start_s + st, 4),
            "end_s": round(line_start_s + en, 4),
        })
    return out, mismatches


def map_spoken_to_display(
    spoken_aligned: list[dict[str, Any]],
    display_text: str,
    *,
    line_start_s: float,
    line_duration_s: float,
) -> list[dict[str, Any]]:
    """Monotonically map aligned `spoken_text` word timings onto `display_text` tokens."""
    disp_tokens = _split_tokens(display_text)
    if not disp_tokens:
        return []
    line_end_s = line_start_s + max(0.0, line_duration_s)
    if not spoken_aligned:
        step = max(0.0, line_duration_s) / len(disp_tokens)
        return [
            {
                "word": tok,
                "start_s": round(line_start_s + i * step, 4),
                "end_s": round(min(line_end_s, line_start_s + (i + 1) * step), 4),
            }
            for i, tok in enumerate(disp_tokens)
        ]

    norm_disp = [_norm_token(t) for t in disp_tokens]
    norm_spk = [_norm_token(str(w["word"])) for w in spoken_aligned]
    if norm_disp == norm_spk:
        return [
            {
                "word": tok,
                "start_s": round(max(line_start_s, min(line_end_s, float(w["start_s"]))), 4),
                "end_s": round(max(line_start_s, min(line_end_s, float(w["end_s"]))), 4),
            }
            for tok, w in zip(disp_tokens, spoken_aligned)
        ]

    sm = difflib.SequenceMatcher(a=norm_disp, b=norm_spk, autojunk=False)
    anchors: dict[int, tuple[float, float]] = {}
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            for off in range(i2 - i1):
                w = spoken_aligned[j1 + off]
                anchors[i1 + off] = (float(w["start_s"]), float(w["end_s"]))
        elif tag == "replace":
            span_start = float(spoken_aligned[j1]["start_s"])
            span_end = max(span_start, float(spoken_aligned[j2 - 1]["end_s"]))
            n_d = max(1, i2 - i1)
            step = (span_end - span_start) / n_d
            for off in range(i2 - i1):
                st = span_start + off * step
                en = span_end if off == n_d - 1 else span_start + (off + 1) * step
                anchors[i1 + off] = (st, max(st, en))

    out: list[dict[str, Any]] = []
    n = len(disp_tokens)
    prev_st = line_start_s
    for i, tok in enumerate(disp_tokens):
        if i in anchors:
            st, en = anchors[i]
        else:
            prev_i = max((k for k in anchors if k < i), default=None)
            next_i = min((k for k in anchors if k > i), default=None)
            lo = anchors[prev_i][1] if prev_i is not None else line_start_s
            hi = anchors[next_i][0] if next_i is not None else line_end_s
            lo = max(line_start_s, min(line_end_s, lo))
            hi = max(lo, min(line_end_s, hi))
            span_n = (next_i if next_i is not None else n) - (prev_i + 1 if prev_i is not None else 0)
            pos = i - (prev_i + 1 if prev_i is not None else 0)
            step = (hi - lo) / max(1, span_n)
            st = lo + pos * step
            en = st + step
        st = max(prev_st, max(line_start_s, min(line_end_s, st)))
        en = max(st, min(line_end_s, en))
        prev_st = st
        out.append({
            "word": tok,
            "start_s": round(st, 4),
            "end_s": round(en, 4),
        })
    return out


def _align_turn_words_both(
    asr_words: list[dict[str, Any]],
    display_text: str,
    spoken_text: str | None = None,
    *,
    line_start_s: float,
    line_duration_s: float,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    """Align ASR against `spoken_text`, returning `(display_words, spoken_words, mismatches)`."""
    spk = (spoken_text or "").strip()
    if not spk:
        projected, mismatches = project_word_timings(
            asr_words,
            display_text,
            line_start_s=line_start_s,
            line_duration_s=line_duration_s,
        )
        return projected, [dict(w) for w in projected], mismatches
    spoken_aligned, mismatches = project_word_timings(
        asr_words,
        spk,
        line_start_s=line_start_s,
        line_duration_s=line_duration_s,
    )
    projected = map_spoken_to_display(
        spoken_aligned,
        display_text,
        line_start_s=line_start_s,
        line_duration_s=line_duration_s,
    )
    return projected, spoken_aligned, mismatches


def align_turn_words(
    asr_words: list[dict[str, Any]],
    display_text: str,
    spoken_text: str | None = None,
    *,
    line_start_s: float,
    line_duration_s: float,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Align ASR against `spoken_text` for QA, then project timings onto `display_text`."""
    projected, _spoken_aligned, mismatches = _align_turn_words_both(
        asr_words,
        display_text,
        spoken_text,
        line_start_s=line_start_s,
        line_duration_s=line_duration_s,
    )
    return projected, mismatches


def _wav_frames(path: Path) -> tuple[int, int]:
    with wave.open(str(path), "rb") as wf:
        return wf.getnframes(), wf.getframerate()


def format_srt_ts(seconds: float) -> str:
    ms_total = max(0, round(seconds * 1000))
    hrs, rem = divmod(ms_total, 3_600_000)
    mins, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hrs:02d}:{mins:02d}:{secs:02d},{ms:03d}"


def format_chapter_ts(seconds: float) -> str:
    total = max(0, int(seconds))
    hrs, rem = divmod(total, 3600)
    mins, secs = divmod(rem, 60)
    return f"{hrs}:{mins:02d}:{secs:02d}" if hrs else f"{mins:02d}:{secs:02d}"


def _wrap_words_to_lines(items: list[dict[str, Any]], max_chars: int) -> list[str]:
    """Greedily wrap word items so each line stays `<= max_chars` (unless a single token exceeds it)."""
    lines: list[str] = []
    cur = ""
    for item in items:
        w = str(item["word"])
        cand = f"{cur} {w}".strip()
        if cur and len(cand) > max_chars:
            lines.append(cur)
            cur = w
        else:
            cur = cand
    if cur:
        lines.append(cur)
    return lines


def build_srt(words: list[dict[str, Any]], *, max_chars: int = 42, max_lines: int = 2) -> str:
    """Group aligned words into clean 2-line captions strictly capped at `max_chars` per line."""
    cues: list[str] = []
    bucket: list[dict[str, Any]] = []

    def _flush() -> None:
        if not bucket:
            return
        lines = _wrap_words_to_lines(bucket, max_chars)
        idx = len(cues) + 1
        cues.append(
            f"{idx}\n{format_srt_ts(bucket[0]['start_s'])} --> {format_srt_ts(bucket[-1]['end_s'])}\n"
            + "\n".join(lines)
        )
        bucket.clear()

    for w in words:
        same_beat = (not bucket) or (bucket[-1].get("beat_id") == w.get("beat_id"))
        if bucket and (not same_beat or len(_wrap_words_to_lines(bucket + [w], max_chars)) > max_lines):
            _flush()
        bucket.append(w)
    _flush()
    return "\n\n".join(cues) + ("\n" if cues else "")


def build_chapters(timeline_turns: list[dict[str, Any]]) -> str:
    """Emit YouTube chapter lines (`00:00` first, strictly ascending, enforcing >=10s gaps).

    Handles Act 1 `<10s` by keeping `00:00` as the first chapter and skipping any too-close
    follow-up act start (with a warning), and warns when fewer than 3 YouTube chapters remain.
    """
    act_first: dict[str, tuple[float, str]] = {}
    for row in timeline_turns:
        ak = str(row["act"])
        st = max(0.0, float(row["start_s"]))
        title = str(row.get("chapter_title", f"Act {ak}")).replace("<", "").replace(">", "").strip()
        if ak not in act_first or st < act_first[ak][0]:
            act_first[ak] = (st, title)

    ordered = sorted(act_first.values(), key=lambda pair: pair[0])
    seen: list[tuple[float, str]] = []
    for raw_st, title in ordered:
        st = 0.0 if not seen else raw_st
        if seen and st - seen[-1][0] < 10.0:
            _log.warning(
                "Skipping chapter %r at %.1fs (<10s after %r at %.1fs)",
                title, st, seen[-1][1], seen[-1][0],
            )
            continue
        seen.append((st, title))
    if 0 < len(seen) < 3:
        _log.warning("YouTube requires >= 3 chapters for chapter navigation (got %d).", len(seen))
    return "\n".join(f"{format_chapter_ts(t)} {title}" for t, title in seen) + ("\n" if seen else "")


def align_manifest(
    manifest: dict[str, Any],
    video_dir: Path,
    cfg: EpisodeConfig,
    *,
    whisper_model_name: str = "small.en",
    use_whisper: bool = True,
) -> dict[str, Any]:
    """Build sample-locked `timeline.json`, `words.json`, `captions.srt`, `chapters.txt`, and `asr_qa.json`."""
    sr = cfg.sample_rate
    fps = cfg.fps
    samples_per_frame = sr // fps
    model = None
    if use_whisper:
        from faster_whisper import WhisperModel

        model = WhisperModel(whisper_model_name, device="cpu", compute_type="int8")

    lines_dir = video_dir / "lines"
    cursor_samples = 0
    timeline_turns: list[dict[str, Any]] = []
    all_words: list[dict[str, Any]] = []
    all_spoken_words: list[dict[str, Any]] = []
    qa_flags: list[dict[str, Any]] = []
    qa_lines: list[dict[str, Any]] = []

    whisper_enabled = model is not None
    try:
        for row in manifest.get("turns", []):
            wav_path = lines_dir / row["wav"]
            n_frames, file_sr = _wav_frames(wav_path)
            if file_sr != sr:
                raise ValueError(f"Expected {sr} Hz WAV, got {file_sr} Hz for {wav_path}")
            line_start_s = cursor_samples / float(sr)
            line_dur_s = n_frames / float(sr)

            asr_words: list[dict[str, Any]] = []
            if model is not None:
                segments, _info = model.transcribe(
                    str(wav_path),
                    language="en",
                    word_timestamps=True,
                    initial_prompt=GLOSSARY_PROMPT,
                    vad_filter=False,
                )
                for seg in segments:
                    for w in getattr(seg, "words", None) or []:
                        asr_words.append({"word": w.word.strip(), "start": w.start, "end": w.end})

            projected, spoken_aligned, mismatches = _align_turn_words_both(
                asr_words,
                row["display_text"],
                row.get("spoken_text"),
                line_start_s=line_start_s,
                line_duration_s=line_dur_s,
            )
            for pw in projected:
                pw["speaker"] = row["speaker"]
                pw["act"] = row["act"]
                pw["beat_id"] = row["beat_id"]
                all_words.append(pw)
            for sw in spoken_aligned:
                sw["speaker"] = row["speaker"]
                sw["act"] = row["act"]
                sw["beat_id"] = row["beat_id"]
                all_spoken_words.append(sw)
            if model is not None:
                from .tts import _apply_hints
                heard = " ".join(w["word"] for w in asr_words)
                raw_spoken = row.get("spoken_text") or row["display_text"]
                sc = score(raw_spoken, heard)
                expected_spoken = _apply_hints(raw_spoken, cfg.pronounce_hints)
                if expected_spoken != raw_spoken:
                    sc_hint = score(expected_spoken, heard)
                    sc = max((sc, sc_hint), key=lambda s: (s["match"], -len(s["numbers_missing"])))
                qa_lines.append({"beat_id": row["beat_id"], "turn_index": row["turn_index"], "heard": heard, **sc})
            if mismatches:
                qa_flags.append({"beat_id": row["beat_id"], "turn_index": row["turn_index"], "diffs": mismatches[:6]})

            gap_samples = round((int(row.get("gap_after_ms", 0)) / 1000.0) * sr)
            timeline_turns.append({
                **row,
                "start_sample": cursor_samples,
                "end_sample": cursor_samples + n_frames,
                "gap_samples": gap_samples,
                "start_s": round(line_start_s, 4),
                "end_s": round((cursor_samples + n_frames) / float(sr), 4),
                "start_frame": round((cursor_samples / float(sr)) * fps),
                "end_frame": round(((cursor_samples + n_frames) / float(sr)) * fps),
            })
            cursor_samples += n_frames + gap_samples
    finally:
        if model is not None:
            del model
            gc.collect()

    # Add trailing End Slate hold and round up to whole video frames.
    total_samples = cursor_samples + round((cfg.end_slate_hold_ms / 1000.0) * sr)
    duration_in_frames = (total_samples + samples_per_frame - 1) // samples_per_frame
    padded_samples = duration_in_frames * samples_per_frame

    timeline = {
        "week": manifest.get("week"),
        "sample_rate": sr,
        "fps": fps,
        "duration_in_frames": duration_in_frames,
        "total_samples": padded_samples,
        "total_duration_s": round(padded_samples / float(sr), 4),
        "turns": timeline_turns,
    }
    (video_dir / "timeline.json").write_text(json.dumps(timeline, indent=2), encoding="utf-8")
    (video_dir / "words.json").write_text(json.dumps(all_words, separators=(",", ":")), encoding="utf-8")
    (video_dir / "spoken_words.json").write_text(json.dumps(all_spoken_words, separators=(",", ":")), encoding="utf-8")
    (video_dir / "captions.srt").write_text(
        build_srt(all_words, max_chars=cfg.caption_max_chars_per_line, max_lines=cfg.caption_max_lines),
        encoding="utf-8",
    )
    (video_dir / "chapters.txt").write_text(build_chapters(timeline_turns), encoding="utf-8")
    (video_dir / "asr_qa.json").write_text(
        json.dumps({"whisper_enabled": whisper_enabled, "flags": qa_flags, "lines": qa_lines}, indent=2),
        encoding="utf-8",
    )
    return timeline
