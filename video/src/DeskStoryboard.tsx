import React from "react";
import {
  AbsoluteFill,
  interpolate,
  OffthreadVideo,
  Sequence,
  staticFile,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";
import { useEditorialFonts } from "./fonts";
import type { DeskBundle } from "./deskSchema";
import type { WordTiming } from "./schema";
import { resolveCueFrame } from "./timing";
import { SCENE_COLORS, SCENE_FONTS } from "./scenes/sceneTheme";
import { renderStoryboardScene } from "./scenes/renderScene";
import { EndSlate } from "./scenes/EndSlate";
import {
  StoryboardSchema,
  type Storyboard,
  type StoryboardScene,
} from "./storyboardSchema";

export type DeskStoryboardProps = {
  bundle: Omit<DeskBundle, "storyboard"> & {
    storyboard?: Storyboard | Record<string, unknown> | null;
  };
  storyboard?: Storyboard;
  totalFrames?: number;
  onlySceneId?: string;
  availableVeo?: string[];
  veoDurationsFrames?: Record<string, number>;
  veo_durations_frames?: Record<string, number>;
};

export type StoryboardWindow = {
  kind: "scene" | "end_slate";
  id: string;
  chapter: string;
  startFrame: number;
  durationFrames: number;
  startS: number;
  endS: number;
  scene?: StoryboardScene;
};

const DESK_LABELS: Record<string, string> = {
  liquidity: "Liquidity & Funding",
  rates: "Rates",
  "credit-vol": "Credit & Vol",
  equities: "Equities",
  "gold-metals": "Gold & Metals",
  "global-macro": "Global & Macro",
};

function resolveStoryboard(
  bundle: DeskStoryboardProps["bundle"],
  explicit?: Storyboard,
): Storyboard {
  if (explicit) return explicit;
  const fromBundle = bundle.storyboard ?? (bundle as Record<string, unknown>).storyboard;
  if (fromBundle && typeof fromBundle === "object") {
    const parsed = StoryboardSchema.safeParse(fromBundle);
    if (parsed.success) return parsed.data;
  }
  throw new Error("DeskStoryboard requires a valid v4.0 `storyboard` prop or `bundle.storyboard`.");
}

function findCueFrameGlobal(
  words: WordTiming[],
  minWordIdx: number,
  cuePhrase: string,
  fps: number,
): { wordIdx: number; frame: number } | null {
  if (!cuePhrase.trim() || words.length === 0) return null;
  const norm = (raw: string) =>
    raw
      .toLowerCase()
      .replace(/[’']/g, "")
      .replace(/[^a-z0-9.+-]+/g, "")
      .replace(/^[.+-]+|[.+-]+$/g, "");
  const target = cuePhrase.split(/\s+/).map(norm).filter(Boolean);
  if (target.length === 0) return null;
  const nw = words.map((w) => norm(w.word));

  for (let i = Math.max(0, minWordIdx); i <= nw.length - target.length; i++) {
    let ok = true;
    for (let j = 0; j < target.length; j++) {
      if (nw[i + j] !== target[j]) {
        ok = false;
        break;
      }
    }
    if (ok) {
      return { wordIdx: i, frame: Math.max(0, Math.round(words[i].start_s * fps)) };
    }
  }
  // Substring fallback for hyphenated tokens
  if (target.length === 1 && target[0].length >= 3) {
    for (let i = Math.max(0, minWordIdx); i < nw.length; i++) {
      if (nw[i].includes(target[0])) {
        return { wordIdx: i, frame: Math.max(0, Math.round(words[i].start_s * fps)) };
      }
    }
  }
  return null;
}

export function buildStoryboardWindows(
  storyboard: Storyboard,
  words: WordTiming[],
  totalFramesOverride?: number,
  endSlateHoldMs = 6000,
): StoryboardWindow[] {
  const fps = storyboard.fps || 24;
  const scenes = storyboard.scenes;
  const slateFrames = Math.max(48, Math.round((endSlateHoldMs / 1000) * fps));

  if (words.length === 0) {
    // Unaligned preview mode: balanced durations (hook=8s, scenes=12s, slate=6s) unless overridden.
    const rawDurs = scenes.map((s) =>
      s.archetype === "hook_title"
        ? Math.round((s.props.duration_s ?? 8) * fps)
        : 12 * fps,
    );
    const totalRaw = rawDurs.reduce((a, b) => a + b, 0) + slateFrames;
    const scale = totalFramesOverride && totalFramesOverride > slateFrames + scenes.length * 24
      ? (totalFramesOverride - slateFrames) / Math.max(1, totalRaw - slateFrames)
      : 1;
    let cursor = 0;
    const out: StoryboardWindow[] = scenes.map((s, i) => {
      const dur = Math.max(24, Math.round(rawDurs[i] * scale));
      const w: StoryboardWindow = {
        kind: "scene",
        id: s.id,
        chapter: s.chapter,
        startFrame: cursor,
        durationFrames: dur,
        startS: cursor / fps,
        endS: (cursor + dur) / fps,
        scene: s,
      };
      cursor += dur;
      return w;
    });
    const endDur = totalFramesOverride ? Math.max(48, totalFramesOverride - cursor) : slateFrames;
    out.push({
      kind: "end_slate",
      id: "end_slate",
      chapter: "Sources",
      startFrame: cursor,
      durationFrames: endDur,
      startS: cursor / fps,
      endS: (cursor + endDur) / fps,
    });
    return out;
  }

  // Word-aligned mode: resolve monotonic scene start_cue timestamps directly from Whisper output.
  const lastEndS = words[words.length - 1].end_s;
  const derivedTotal =
    typeof totalFramesOverride === "number" && totalFramesOverride > 0
      ? Math.round(totalFramesOverride)
      : Math.ceil((lastEndS + endSlateHoldMs / 1000) * fps);
  const contentEndFrame = Math.max(scenes.length * 24, derivedTotal - slateFrames);

  const starts: number[] = new Array(scenes.length).fill(0);
  let wordCursor = 0;
  for (let i = 0; i < scenes.length; i++) {
    const s = scenes[i];
    if (i === 0) {
      starts[0] = 0;
      continue;
    }
    const cue = s.start_cue;
    const hit = cue ? findCueFrameGlobal(words, wordCursor, cue, fps) : null;
    if (hit) {
      starts[i] = Math.max(starts[i - 1] + 24, Math.min(contentEndFrame - (scenes.length - i) * 24, hit.frame));
      wordCursor = hit.wordIdx + 1;
    } else {
      if (cue && cue.trim()) {
        console.warn(
          `[DeskStoryboard] Unmatched start_cue "${cue}" for scene "${s.id}" (wordCursor=${wordCursor}/${words.length}); falling back to even split.`,
        );
      }
      const rem = contentEndFrame - starts[i - 1];
      const step = Math.max(24, Math.round(rem / (scenes.length - i + 1)));
      starts[i] = Math.min(contentEndFrame - (scenes.length - i) * 24, starts[i - 1] + step);
    }
  }

  const out: StoryboardWindow[] = scenes.map((s, i) => {
    const st = starts[i];
    const en = i < scenes.length - 1 ? starts[i + 1] : contentEndFrame;
    const dur = Math.max(24, en - st);
    return {
      kind: "scene",
      id: s.id,
      chapter: s.chapter,
      startFrame: st,
      durationFrames: dur,
      startS: st / fps,
      endS: (st + dur) / fps,
      scene: s,
    };
  });
  const slateStart = out[out.length - 1].startFrame + out[out.length - 1].durationFrames;
  out.push({
    kind: "end_slate",
    id: "end_slate",
    chapter: "Sources",
    startFrame: slateStart,
    durationFrames: Math.max(24, derivedTotal - slateStart),
    startS: slateStart / fps,
    endS: derivedTotal / fps,
  });
  return out;
}

const HookVeoLoopLayer: React.FC<{
  srcFile: string;
  clipFrames: number;
  fadeFrames: number;
  fadeIn: boolean;
  fadeOut: boolean;
  playbackRate: number;
}> = ({ srcFile, clipFrames, fadeFrames, fadeIn, fadeOut, playbackRate }) => {
  const localFrame = useCurrentFrame();
  let env = 1;
  if (fadeFrames > 0) {
    if (fadeIn && localFrame < fadeFrames) {
      env = Math.min(env, interpolate(localFrame, [0, fadeFrames], [0, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp" }));
    }
    if (fadeOut && localFrame >= clipFrames - fadeFrames) {
      env = Math.min(env, interpolate(localFrame, [clipFrames - fadeFrames, clipFrames], [1, 0], { extrapolateLeft: "clamp", extrapolateRight: "clamp" }));
    }
  }
  return (
    <OffthreadVideo
      src={staticFile(srcFile)}
      playbackRate={playbackRate}
      muted
      style={{
        position: "absolute",
        inset: 0,
        width: "100%",
        height: "100%",
        objectFit: "cover",
        opacity: 0.92 * env,
      }}
    />
  );
};

const SceneStage: React.FC<{
  win: StoryboardWindow;
  deskLabel: string;
  week: string;
  words: WordTiming[];
  availableVeo: Set<string>;
  veoDurations: Record<string, number>;
  slate: Storyboard["end_slate"];
}> = ({ win, deskLabel, week, words, availableVeo, veoDurations, slate }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const dur = Math.max(1, win.durationFrames);

  // Clean fade-in / fade-out inside each non-overlapping Sequence — ZERO ghost cross-fade!
  const fadeIn = Math.min(8, Math.floor((dur - 1) / 4));
  const fadeOut = Math.min(6, Math.floor((dur - 1) / 4));
  const stageOp = interpolate(
    frame,
    [0, Math.max(1, fadeIn), Math.max(Math.max(1, fadeIn) + 1, dur - Math.max(1, fadeOut)), dur],
    [0, 1, 1, 0],
    { extrapolateLeft: "clamp", extrapolateRight: "clamp" },
  );

  if (win.kind === "end_slate") {
    return (
      <AbsoluteFill style={{ backgroundColor: SCENE_COLORS.paper, opacity: stageOp }}>
        <div
          style={{
            position: "absolute",
            inset: 0,
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            padding: "24px 64px",
          }}
        >
          <div style={{ width: "100%", maxWidth: 1680 }}>
            <EndSlate
              idPrefix="end_slate"
              deskLabel={deskLabel}
              week={week}
              slate={slate}
              progress={Math.min(1, frame / 20)}
            />
          </div>
        </div>
      </AbsoluteFill>
    );
  }

  const scene = win.scene!;
  const isHook = scene.archetype === "hook_title";

  // Drive progressive reveal `progress` (0..1) cleanly from word-level cue timestamps or calm ramp.
  const sceneWords = words.filter((w) => w.end_s >= win.startS - 0.05 && w.start_s <= win.endS + 0.05);
  let lastRevealFrame = Math.min(dur - 12, Math.max(24, Math.round(fps * 1.6)));
  if (scene.reveals.length > 0 && sceneWords.length > 0) {
    const lastCue = scene.reveals[scene.reveals.length - 1].cue_word;
    const resolved = resolveCueFrame(sceneWords, win.startS, win.endS, lastCue, 0.55, fps);
    lastRevealFrame = Math.max(24, Math.min(dur - 8, resolved + 18));
  }
  const progress = Math.max(0, Math.min(1, frame / Math.max(1, lastRevealFrame)));

  if (isHook) {
    const veoName = scene.props.veo_theme ?? "atrium_dawn";
    const hasVeo = Boolean(veoName && availableVeo.has(veoName));
    const playbackRate = 0.5;
    const rawClipFrames = veoName ? veoDurations[veoName] ?? 96 : 96;
    const slowClipFrames = Math.max(24, Math.round(rawClipFrames / playbackRate));
    const effFade =
      dur <= slowClipFrames || slowClipFrames < 24
        ? 0
        : Math.max(12, Math.min(24, Math.floor(slowClipFrames / 4)));
    const stride = Math.max(1, slowClipFrames - effFade);
    const segCount =
      effFade === 0 ? 1 : Math.min(12, Math.max(1, Math.ceil((dur - effFade) / stride)));
    const scale = interpolate(frame, [0, dur], [1.0, 1.04], {
      extrapolateLeft: "clamp",
      extrapolateRight: "clamp",
    });

    return (
      <AbsoluteFill style={{ backgroundColor: SCENE_COLORS.coldBg, opacity: stageOp, overflow: "hidden" }}>
        {hasVeo ? (
          <div style={{ position: "absolute", inset: 0, transform: `scale(${scale})`, transformOrigin: "center center" }}>
            {Array.from({ length: segCount }, (_, idx) => (
              <Sequence
                key={`hook_veo_${idx}`}
                from={idx * stride}
                durationInFrames={slowClipFrames}
                layout="none"
              >
                <HookVeoLoopLayer
                  srcFile={`veo/${veoName}.mp4`}
                  clipFrames={slowClipFrames}
                  fadeFrames={effFade}
                  fadeIn={idx > 0}
                  fadeOut={idx < segCount - 1}
                  playbackRate={playbackRate}
                />
              </Sequence>
            ))}
          </div>
        ) : null}
        {/* Sunlit warm left-gradient scrim (0.72 -> 0.18) matching video_thumb.jpg warmth */}
        <AbsoluteFill
          style={{
            background:
              "linear-gradient(95deg, rgba(24,26,28,0.72) 0%, rgba(24,26,28,0.42) 48%, rgba(24,26,28,0.18) 100%)",
          }}
        />
        <div
          style={{
            position: "absolute",
            inset: 0,
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
          }}
        >
          <div style={{ width: "100%", height: "100%" }}>
            {renderStoryboardScene(scene, progress, scene.id, hasVeo)}
          </div>
        </div>
      </AbsoluteFill>
    );
  }

  // Content scenes: minimal single-line header synced 100% with active scene (ZERO bottom tickers / stale captions!)
  return (
    <AbsoluteFill style={{ backgroundColor: SCENE_COLORS.paper, opacity: stageOp }}>
      <div
        style={{
          position: "absolute",
          top: 34,
          left: 88,
          right: 88,
          paddingBottom: 12,
          borderBottom: `1px solid ${SCENE_COLORS.rule}`,
          display: "flex",
          alignItems: "center",
          gap: 12,
          fontFamily: SCENE_FONTS.sans,
          whiteSpace: "nowrap",
          overflow: "hidden",
        }}
      >
        <span
          style={{
            fontSize: 17,
            fontWeight: 700,
            letterSpacing: "0.14em",
            textTransform: "uppercase",
            color: SCENE_COLORS.accent,
          }}
        >
          {deskLabel}
        </span>
        <span style={{ color: SCENE_COLORS.muted, fontSize: 17 }}>·</span>
        <span
          style={{
            fontSize: 17,
            fontWeight: 700,
            color: SCENE_COLORS.ink,
            fontVariantNumeric: "tabular-nums",
          }}
        >
          {week}
        </span>
        {scene.chapter ? (
          <>
            <span style={{ color: SCENE_COLORS.muted, fontSize: 17 }}>—</span>
            <span
              style={{
                fontFamily: SCENE_FONTS.serif,
                fontSize: 18,
                fontStyle: "italic",
                color: SCENE_COLORS.muted,
                overflow: "hidden",
                textOverflow: "ellipsis",
              }}
            >
              {scene.chapter}
            </span>
          </>
        ) : null}
      </div>

      <div
        style={{
          position: "absolute",
          top: 86,
          bottom: 34,
          left: 80,
          right: 80,
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
        }}
      >
        <div style={{ width: "100%", maxWidth: 1720 }}>
          {renderStoryboardScene(scene, progress, scene.id)}
        </div>
      </div>
    </AbsoluteFill>
  );
};

export const DeskStoryboard: React.FC<DeskStoryboardProps> = ({
  bundle,
  storyboard: explicitStoryboard,
  totalFrames,
  onlySceneId,
  availableVeo,
  veoDurationsFrames,
  veo_durations_frames,
}) => {
  useEditorialFonts();

  const sb = resolveStoryboard(bundle, explicitStoryboard);
  const deskLabel = sb.desk_label ?? bundle.desk_label ?? DESK_LABELS[sb.desk_id] ?? sb.desk_id;
  const veoSet = new Set<string>(availableVeo ?? bundle.available_veo ?? bundle.video?.available_veo ?? []);
  const veoDurations: Record<string, number> = {
    ...(bundle.video?.veo_durations_frames ?? {}),
    ...(bundle.veo_durations_frames ?? {}),
    ...(veoDurationsFrames ?? {}),
    ...(veo_durations_frames ?? {}),
  };
  const endSlateHoldMs = bundle.video?.end_slate_hold_ms ?? bundle.script?.end_slate_hold_ms ?? 6000;

  const cueWords =
    bundle.spoken_words && bundle.spoken_words.length > 0
      ? bundle.spoken_words
      : bundle.words ?? [];
  const allWindows = buildStoryboardWindows(sb, cueWords, totalFrames, endSlateHoldMs);
  const windows = onlySceneId ? allWindows.filter((w) => w.id === onlySceneId) : allWindows;
  const offset = windows.length > 0 ? windows[0].startFrame : 0;

  return (
    <AbsoluteFill style={{ backgroundColor: SCENE_COLORS.paper, fontFamily: SCENE_FONTS.sans }}>
      {windows.map((win) => (
        <Sequence
          key={win.id}
          from={win.startFrame - offset}
          durationInFrames={win.durationFrames}
        >
          <SceneStage
            win={win}
            deskLabel={deskLabel}
            week={sb.week}
            words={cueWords}
            availableVeo={veoSet}
            veoDurations={veoDurations}
            slate={sb.end_slate}
          />
        </Sequence>
      ))}
    </AbsoluteFill>
  );
};
