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
};

export const MIN_BEAT_FRAMES = 24;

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

export function deriveTotalFrames(bundle: EpisodeBundle, overrideFrames?: number): number {
  const fps = bundle.video.fps || 24;
  if (typeof overrideFrames === "number" && Number.isFinite(overrideFrames) && overrideFrames > 0) {
    return Math.max(MIN_BEAT_FRAMES, Math.round(overrideFrames));
  }
  const words = bundle.words ?? [];
  if (words.length > 0) {
    const lastEnd = words[words.length - 1].end_s;
    if (Number.isFinite(lastEnd) && lastEnd >= 0) {
      return Math.max(MIN_BEAT_FRAMES, Math.ceil((lastEnd + 16) * fps));
    }
  }
  return Math.max(MIN_BEAT_FRAMES, Math.round(fps * 60));
}

export function buildBeatWindows(bundle: EpisodeBundle, totalFrames: number): BeatWindow[] {
  const fps = bundle.video.fps || 24;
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
