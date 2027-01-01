import React from "react";
import { Composition } from "remotion";
import {
  buildStoryboardWindows,
  DeskStoryboard,
  type DeskStoryboardProps,
} from "./DeskStoryboard";
import { DeskBundleSchema, FALLBACK_DESK_BUNDLE } from "./deskSchema";
import { StoryboardSchema, type Storyboard } from "./storyboardSchema";

export const RemotionRoot: React.FC = () => (
  <>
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
            url: "weekly-market-dashboard.vercel.app/<week>/liquidity.html",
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
