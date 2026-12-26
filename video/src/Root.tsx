import React from "react";
import { Composition } from "remotion";
import { Episode, type EpisodeProps } from "./Episode";
import { EpisodeBundleSchema, type EpisodeBundle } from "./schema";
import { buildBeatWindows, deriveTotalFrames, filterWindowsByAct } from "./timing";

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
  </>
);
