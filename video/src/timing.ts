import type { Beat, EpisodeBundle, WordTiming } from "./schema";

export type BeatWindow = {
  act: number | string;
  chapterTitle: string;
  beat: Beat;
  startFrame: number;
  durationFrames: number;
  startS: number;
  endS: number;
  veoTheme?: string;
  /** Frames of a chapter-break card anchored inside the preceding silent gap (zero narration covered). */
  chapterPreRollFrames?: number;
};

export const MIN_BEAT_FRAMES = 24;
/** 2.00s chapter break card @ 24fps — anchored inside the preceding `pause_act_break_ms` (2000ms) silent gap. */
export const CHAPTER_BREAK_FRAMES = 48;
/** Minimum silent-gap frames required before showing a chapter-break card (avoids flashes & non-monotonic fades). */
export const MIN_CHAPTER_BREAK_FRAMES = 18;

export function sliceWordsForBeat(
  words: WordTiming[],
  beatId: string,
  startS: number,
  endS: number,
): WordTiming[] {
  const exact = words.filter((w) => w.beat_id === beatId);
  if (exact.length > 0) return exact;
  // Fallback to time-window slicing only when word timings carry no beat_id tags.
  const hasAnyBeatId = words.some((w) => typeof w.beat_id === "string" && w.beat_id.length > 0);
  if (hasAnyBeatId) return [];
  return words.filter((w) => w.start_s >= startS - 0.01 && w.start_s < endS + 0.01);
}

export type TimingBundleLike = {
  available_veo?: string[];
  video?: { fps?: number; end_slate_hold_ms?: number; available_veo?: string[] } | null;
  script?: {
    end_slate_hold_ms?: number;
    acts?: {
      act: number | string;
      chapter_title: string;
      veo_theme?: string;
      beats: Beat[];
    }[];
  } | null;
  words?: WordTiming[];
};

export function deriveTotalFrames(bundle: TimingBundleLike | EpisodeBundle, overrideFrames?: number): number {
  const fps = bundle.video?.fps || 24;
  if (typeof overrideFrames === "number" && Number.isFinite(overrideFrames) && overrideFrames > 0) {
    return Math.max(MIN_BEAT_FRAMES, Math.round(overrideFrames));
  }
  const words = bundle.words ?? [];
  if (words.length > 0) {
    const lastEnd = words[words.length - 1].end_s;
    if (Number.isFinite(lastEnd) && lastEnd >= 0) {
      const videoMeta = bundle.video as { end_slate_hold_ms?: number } | null | undefined;
      const scriptMeta = bundle.script as { end_slate_hold_ms?: number } | null | undefined;
      const rawHoldMs = videoMeta?.end_slate_hold_ms ?? scriptMeta?.end_slate_hold_ms;
      const tailS =
        typeof rawHoldMs === "number" && Number.isFinite(rawHoldMs) && rawHoldMs >= 0
          ? rawHoldMs / 1000
          : 16;
      return Math.max(MIN_BEAT_FRAMES, Math.ceil((lastEnd + tailS) * fps));
    }
  }
  return Math.max(MIN_BEAT_FRAMES, Math.round(fps * 60));
}

function normalizeToken(raw: string): string {
  return raw
    .toLowerCase()
    .replace(/[’']/g, "")
    .replace(/[^a-z0-9.+-]+/g, "")
    .replace(/^[.+-]+|[.+-]+$/g, "");
}

function tokenizePhrase(phrase: string): string[] {
  return phrase
    .split(/\s+/)
    .map(normalizeToken)
    .filter((t) => t.length > 0);
}

/**
 * Resolve a cue word or multi-word phrase inside a beat's word timings to a beat-local frame index.
 * Falls back to `fallbackFrac` of the beat duration when `--no-whisper` leaves `words` empty or unmatched.
 */
export function resolveCueFrame(
  words: WordTiming[],
  beatStartS: number,
  beatEndS: number,
  cuePhrase: string | null | undefined,
  fallbackFrac: number,
  fps: number,
): number {
  const safeFps = fps > 0 ? fps : 24;
  const durS = Math.max(0, beatEndS - beatStartS);
  const durFrames = Math.max(1, Math.round(durS * safeFps));
  const clampedFrac = Math.max(0, Math.min(1, Number.isFinite(fallbackFrac) ? fallbackFrac : 0));
  const fallbackFrame = Math.min(durFrames - 1, Math.round(clampedFrac * durFrames));

  if (!cuePhrase || !cuePhrase.trim() || words.length === 0) {
    return fallbackFrame;
  }

  const targetTokens = tokenizePhrase(cuePhrase);
  if (targetTokens.length === 0) {
    return fallbackFrame;
  }

  const scoped = words.filter((w) => w.end_s >= beatStartS - 0.05 && w.start_s <= beatEndS + 0.05);
  const pool = scoped.length > 0 ? scoped : words;
  const normWords = pool.map((w) => normalizeToken(w.word));

  let matchIdx = -1;
  // Exact sliding-window token match (supports single-word and multi-word phrases).
  for (let i = 0; i <= normWords.length - targetTokens.length; i++) {
    let ok = true;
    for (let j = 0; j < targetTokens.length; j++) {
      if (normWords[i + j] !== targetTokens[j]) {
        ok = false;
        break;
      }
    }
    if (ok) {
      matchIdx = i;
      break;
    }
  }

  // Fallback substring match for hyphenated/joined words when exact token match misses.
  if (matchIdx === -1 && targetTokens.length === 1 && targetTokens[0].length >= 3) {
    matchIdx = normWords.findIndex((nw) => nw.includes(targetTokens[0]));
  } else if (matchIdx === -1) {
    const joined = targetTokens.join(" ");
    const normJoined = normWords.join(" ");
    const pos = normJoined.indexOf(joined);
    if (pos >= 0) {
      const prefix = normJoined.slice(0, pos).trim();
      matchIdx = prefix ? prefix.split(/\s+/).length : 0;
    }
  }

  if (matchIdx < 0 || matchIdx >= pool.length) {
    return fallbackFrame;
  }
  const relS = pool[matchIdx].start_s - beatStartS;
  return Math.max(0, Math.min(durFrames - 1, Math.round(relS * safeFps)));
}

/**
 * Resolve monotonic start frames for `EditorialSchematic` `steps[]`, ensuring strictly non-decreasing transitions.
 */
export function resolveMonotonicStepFrames(
  words: WordTiming[],
  beatStartS: number,
  beatEndS: number,
  steps: { step_id: string; cue_phrase?: string | null }[],
  fps: number,
): number[] {
  const n = steps.length;
  if (n === 0) return [];
  const durFrames = Math.max(1, Math.round(Math.max(0, beatEndS - beatStartS) * (fps > 0 ? fps : 24)));
  const out: number[] = [];
  let prev = 0;
  for (let i = 0; i < n; i++) {
    const fallbackFrac = n === 1 ? 0 : i / n;
    const raw =
      i === 0 && !steps[i].cue_phrase
        ? 0
        : resolveCueFrame(words, beatStartS, beatEndS, steps[i].cue_phrase, fallbackFrac, fps);
    const clamped = Math.max(prev, Math.min(durFrames - 1, raw));
    out.push(clamped);
    prev = clamped;
  }
  return out;
}

export function buildBeatWindows(bundle: TimingBundleLike | EpisodeBundle, totalFrames: number): BeatWindow[] {
  const fps = bundle.video?.fps || 24;
  const acts = bundle.script?.acts ?? [];
  const words = bundle.words ?? [];
  const flat: { act: number | string; chapterTitle: string; beat: Beat; veoTheme?: string }[] = [];
  for (const a of acts) {
    for (const b of a.beats) {
      flat.push({
        act: a.act,
        chapterTitle: a.chapter_title,
        beat: b,
        veoTheme: b.veo_theme ?? a.veo_theme,
      });
    }
  }
  const n = flat.length;
  if (n === 0) return [];

  const safeTotal = Math.max(n, Math.round(totalFrames));

  // Precompute word arrays per beat_id when beat_id annotations are present.
  const wordsByBeat = new Map<string, WordTiming[]>();
  let alignedCount = 0;
  for (const item of flat) {
    const bw = words.filter((w) => w.beat_id === item.beat.beat_id);
    if (bw.length > 0) {
      alignedCount += 1;
      wordsByBeat.set(item.beat.beat_id, bw);
    }
  }

  // Uniform distribution when no word timings carry beat_id (preview mode / unaligned words).
  if (alignedCount === 0) {
    return flat.map((item, idx) => {
      const st = Math.floor((idx * safeTotal) / n);
      const en = Math.floor(((idx + 1) * safeTotal) / n);
      const dur = Math.max(1, en - st);
      return {
        ...item,
        startFrame: st,
        durationFrames: dur,
        startS: st / fps,
        endS: (st + dur) / fps,
      };
    });
  }

  // Word-aligned mode: scan forward to the next beat with aligned words; never jump cursor to totalFrames mid-episode.
  const windows: BeatWindow[] = [];
  let cursor = 0;

  for (let idx = 0; idx < n; idx++) {
    const item = flat[idx];
    const bw = wordsByBeat.get(item.beat.beat_id) ?? [];

    let nextAlignedIdx = -1;
    for (let j = idx + 1; j < n; j++) {
      if ((wordsByBeat.get(flat[j].beat.beat_id)?.length ?? 0) > 0) {
        nextAlignedIdx = j;
        break;
      }
    }

    const rawStart = bw.length > 0 ? Math.round(bw[0].start_s * fps) : cursor;
    const maxStart = Math.max(cursor, safeTotal - Math.max(1, n - idx));
    const st = Math.min(Math.max(cursor, rawStart), maxStart);

    const remainingAfterThis = n - 1 - idx;
    const pauseS = (item.beat.pause_after_ms ?? 350) / 1000;
    let en: number;

    if (idx === n - 1) {
      en = safeTotal;
    } else if (nextAlignedIdx === idx + 1) {
      const nextFirst = wordsByBeat.get(flat[nextAlignedIdx].beat.beat_id)![0];
      const targetEn = Math.round(nextFirst.start_s * fps);
      en = Math.max(st + 1, Math.min(targetEn, safeTotal - remainingAfterThis));
    } else if (nextAlignedIdx > idx + 1) {
      const nextFirst = wordsByBeat.get(flat[nextAlignedIdx].beat.beat_id)![0];
      const unalignedBetween = nextAlignedIdx - idx - 1;
      const anchorEnd = Math.max(
        st + unalignedBetween + 1,
        Math.min(Math.round(nextFirst.start_s * fps), safeTotal - (n - 1 - nextAlignedIdx)),
      );
      if (bw.length > 0) {
        // Keep all spoken words of this beat intact, leaving at least 1 frame per unaligned gap beat.
        const speechEnd = Math.round((bw[bw.length - 1].end_s + pauseS) * fps);
        en = Math.max(st + 1, Math.min(speechEnd, anchorEnd - unalignedBetween));
      } else {
        // Split the remaining unaligned gap evenly without overwriting nextAlignedIdx's start_s.
        const gapBeats = nextAlignedIdx - idx;
        en = st + Math.max(1, Math.round((anchorEnd - st) / gapBeats));
      }
    } else {
      // No later beat has aligned words (e.g. trailing unaligned beats such as EndSlate).
      const remainingBeats = n - idx;
      const remainingFrames = safeTotal - st;
      if (bw.length > 0) {
        const speechEnd = Math.round((bw[bw.length - 1].end_s + pauseS) * fps);
        en = Math.max(st + 1, Math.min(speechEnd, safeTotal - remainingAfterThis));
      } else {
        en = st + Math.max(1, Math.round(remainingFrames / remainingBeats));
      }
    }

    en = Math.max(st + 1, Math.min(en, safeTotal - remainingAfterThis));
    windows.push({
      ...item,
      startFrame: st,
      durationFrames: Math.max(1, en - st),
      startS: st / fps,
      endS: en / fps,
    });
    cursor = en;
  }

  return windows;
}

export function filterWindowsByAct(windows: BeatWindow[], onlyAct?: string): BeatWindow[] {
  if (!onlyAct) return windows;
  return windows.filter((w) => String(w.act) === onlyAct);
}

/**
 * Desk-essay beat window builder that keeps `Episode.tsx` timing 100% untouched.
 *
 * Shifts chapter-break beat starts earlier into the preceding `pause_act_break_ms`
 * silent gap (without ever clipping the previous beat's last spoken word) so
 * chapter-break title cards finish before the new section's narration begins.
 * Also preserves the silent End Slate beat (`turns: []`) cleanly across `end_slate_hold_ms`.
 */
export function buildDeskBeatWindows(
  bundle: TimingBundleLike | EpisodeBundle,
  totalFrames: number,
  chapterBreakFrames: number = CHAPTER_BREAK_FRAMES,
  availableVeo?: Set<string>,
): BeatWindow[] {
  const base = buildBeatWindows(bundle, totalFrames);
  if (base.length === 0) return base;

  const fps = bundle.video?.fps || 24;
  const words = bundle.words ?? [];
  const bundleVeo = (bundle as TimingBundleLike).available_veo ?? (bundle as TimingBundleLike).video?.available_veo ?? [];
  const veoSet = availableVeo ?? new Set<string>(bundleVeo);
  const windows: BeatWindow[] = base.map((w) => ({ ...w, chapterPreRollFrames: 0 }));

  const wordsByBeat = new Map<string, WordTiming[]>();
  for (const w of windows) {
    const bw = words.filter((tok) => tok.beat_id === w.beat.beat_id);
    if (bw.length > 0) wordsByBeat.set(w.beat.beat_id, bw);
  }

  for (let i = 1; i < windows.length; i++) {
    const cur = windows[i];
    const prev = windows[i - 1];
    const rawBeat = cur.beat as unknown as {
      is_chapter_break?: boolean;
      visual_kind?: string;
      layout?: string;
    };
    const hasLiveVeo = Boolean(cur.veoTheme && veoSet.has(cur.veoTheme));
    const isColdOpen =
      hasLiveVeo ||
      rawBeat.visual_kind === "VeoBackdrop" ||
      (rawBeat.layout === "D" && Boolean(cur.veoTheme));
    const isSlate =
      rawBeat.visual_kind === "EndSlate" ||
      rawBeat.visual_kind === "EditorialEndSlate" ||
      String(cur.act).toLowerCase() === "slate";

    if (!rawBeat.is_chapter_break || isColdOpen || isSlate) continue;

    const curWords = wordsByBeat.get(cur.beat.beat_id) ?? [];
    if (curWords.length === 0) continue; // Preview / unaligned mode keeps uniform windows untouched.

    const prevWords = wordsByBeat.get(prev.beat.beat_id) ?? [];
    const wordStartFrame = Math.round(curWords[0].start_s * fps);
    const prevSpeechEnd =
      prevWords.length > 0
        ? Math.ceil(prevWords[prevWords.length - 1].end_s * fps)
        : prev.startFrame + MIN_BEAT_FRAMES;

    // Leave at least MIN_BEAT_FRAMES or through the previous beat's last spoken syllable.
    const earliest = Math.max(prev.startFrame + MIN_BEAT_FRAMES, prevSpeechEnd);
    const desiredStart = cur.startFrame - Math.max(0, Math.round(chapterBreakFrames));
    const newStart = Math.max(earliest, Math.min(cur.startFrame, desiredStart));
    const shift = cur.startFrame - newStart;

    if (shift < MIN_CHAPTER_BREAK_FRAMES) continue;

    // Ensure the chapter break card ends cleanly before `wordStartFrame` (zero narration covered).
    const maxCardFrames = Math.max(0, wordStartFrame - newStart);
    const preRoll = Math.min(shift, Math.round(chapterBreakFrames), maxCardFrames);
    if (preRoll < MIN_CHAPTER_BREAK_FRAMES) continue;

    prev.durationFrames = Math.max(1, newStart - prev.startFrame);
    prev.endS = newStart / fps;

    cur.startFrame = newStart;
    cur.durationFrames = cur.durationFrames + shift;
    cur.startS = newStart / fps;
    cur.endS = (newStart + cur.durationFrames) / fps;
    cur.chapterPreRollFrames = preRoll;
  }

  return windows;
}
