import type { WordTiming } from "./schema";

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
