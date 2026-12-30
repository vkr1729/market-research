import React from "react";
import { Composition } from "remotion";
import { Episode, type EpisodeProps } from "./Episode";
import { DeskEssay, type DeskEssayProps } from "./DeskEssay";
import {
  buildStoryboardWindows,
  DeskStoryboard,
  type DeskStoryboardProps,
} from "./DeskStoryboard";
import { DeskBundleSchema, FALLBACK_DESK_BUNDLE } from "./deskSchema";
import { EpisodeBundleSchema, type EpisodeBundle } from "./schema";
import { StoryboardSchema, type Storyboard } from "./storyboardSchema";
import {
  buildBeatWindows,
  buildDeskBeatWindows,
  CHAPTER_BREAK_FRAMES,
  deriveTotalFrames,
  filterWindowsByAct,
  type TimingBundleLike,
} from "./timing";

const FALLBACK_BUNDLE: EpisodeBundle = {
  schema_version: "1.0",
  week: "2026-W52",
  asof: "2026-12-25",
  warnings: [],
  video: { width: 1920, height: 1080, fps: 24, sample_rate: 48000, caption_safe_bottom_px: 180 },
  regime: { score: 5, label: "Risk-on" },
  prev_week: { regime_score: 0 },
  wow_ledger: [],
  contradictions: [],
  liquidity: { score: 1, max: 4, label: "Mixed / transitional" },
  positioning: { price_contracts: [], yield_contracts: [] },
  instruments: {},
  script: {
    schema_version: "1.0",
    week: "2026-W52",
    asof: "2026-12-25",
    selected_title: "Cross-Asset Weekly Briefing",
    disclosure: { educational_only: true, synthetic_media: true },
    acts: [
      {
        act: 1,
        chapter_title: "Weekly Macro Preview",
        layout_hint: "A",
        beats: [
          {
            beat_id: "fallback_b1",
            visual_kind: "RegimeGauge",
            layout: "A",
            focus_keys: [],
            highlight_series: [],
            source_footnote: "Fallback preview bundle — pass --props with episode_bundle.json",
            flags: [],
            camera_cue: "hold",
            pause_after_ms: 350,
            turns: [],
          },
        ],
      },
    ],
  },
  words: [],
};

export const RemotionRoot: React.FC = () => (
  <>
    <Composition<any, EpisodeProps>
      id="Episode"
      component={Episode}
      durationInFrames={1440}
      fps={24}
      width={1920}
      height={1080}
      defaultProps={{ bundle: FALLBACK_BUNDLE }}
      calculateMetadata={({ props }) => {
        const b = EpisodeBundleSchema.parse(props.bundle);
        const fps = b.video.fps;
        const fullTotal = deriveTotalFrames(b, props.totalFrames);
        const windows = filterWindowsByAct(buildBeatWindows(b, fullTotal), props.onlyAct);
        const spanned =
          windows.length > 0
            ? windows[windows.length - 1].startFrame +
              windows[windows.length - 1].durationFrames -
              windows[0].startFrame
            : fullTotal;
        return {
          width: b.video.width,
          height: b.video.height,
          fps,
          durationInFrames: Math.max(24, spanned),
        };
      }}
    />
    <Composition<any, DeskEssayProps>
      id="DeskEssay"
      component={DeskEssay}
      durationInFrames={1440}
      fps={24}
      width={1920}
      height={1080}
      defaultProps={{ bundle: FALLBACK_DESK_BUNDLE }}
      calculateMetadata={({ props }) => {
        const b = DeskBundleSchema.parse(props.bundle);
        const fps = b.video.fps;
        const timingBundle = b as unknown as TimingBundleLike;
        const fullTotal = deriveTotalFrames(timingBundle, props.totalFrames);
        const veoSet = new Set<string>(
          props.availableVeo ?? b.available_veo ?? b.video.available_veo ?? [],
        );
        const windows = filterWindowsByAct(
          buildDeskBeatWindows(timingBundle, fullTotal, CHAPTER_BREAK_FRAMES, veoSet),
          props.onlyAct,
        );
        const spanned =
          windows.length > 0
            ? windows[windows.length - 1].startFrame +
              windows[windows.length - 1].durationFrames -
              windows[0].startFrame
            : fullTotal;
        return {
          width: b.video.width,
          height: b.video.height,
          fps,
          durationInFrames: Math.max(24, spanned),
        };
      }}
    />
    <Composition<any, DeskStoryboardProps>
      id="DeskStoryboard"
      component={DeskStoryboard}
      durationInFrames={1440}
      fps={24}
      width={1920}
      height={1080}
      defaultProps={{
        bundle: FALLBACK_DESK_BUNDLE,
        storyboard: {
          schema_version: "4.0",
          desk_id: "liquidity",
          desk_label: "Liquidity & Funding",
          week: "2026-W52",
          fps: 24,
          scenes: [
            {
              id: "hook",
              archetype: "hook_title",
              chapter: "",
              start_cue: null,
              headline: "Repo Tails Widened. Did Cash Freeze?",
              reveals: [],
              blog_embed: false,
              props: {
                kicker: "Liquidity & Funding",
                headline: "Repo Tails Widened. Did Cash Freeze?",
                veo_theme: "atrium_dawn",
                duration_s: 8,
              },
            },
          ],
          end_slate: {
            url: "weekly-market-dashboard.vercel.app/2026-W52/liquidity.html",
            data_dates_summary: "NY Fed Dec 23–24 · H.4.1 Dec 16 · Q3 2026 GDP",
            sources: [],
          },
        } satisfies Storyboard,
      }}
      calculateMetadata={({ props }) => {
        const b = DeskBundleSchema.parse(props.bundle);
        const rawSb = props.storyboard ?? (props.bundle as Record<string, unknown>).storyboard;
        const sb = StoryboardSchema.parse(rawSb);
        const fps = sb.fps || b.video.fps;
        const endSlateHoldMs = b.video.end_slate_hold_ms ?? b.script?.end_slate_hold_ms ?? 6000;
        const cueWords =
          b.spoken_words && b.spoken_words.length > 0 ? b.spoken_words : b.words ?? [];
        const allWins = buildStoryboardWindows(sb, cueWords, props.totalFrames, endSlateHoldMs);
        const wins = props.onlySceneId ? allWins.filter((w) => w.id === props.onlySceneId) : allWins;
        const spanned =
          wins.length > 0
            ? wins[wins.length - 1].startFrame + wins[wins.length - 1].durationFrames - wins[0].startFrame
            : 240;
        return {
          width: b.video.width,
          height: b.video.height,
          fps,
          durationInFrames: Math.max(24, spanned),
        };
      }}
    />
  </>
);
