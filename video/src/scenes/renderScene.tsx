// Pure React+SVG scene dispatcher — ZERO `remotion` imports.
// Shared identically by `DeskStoryboard.tsx` (animated) and `export_blog_svgs.tsx` (static inline SVG).
import React from "react";
import type { StoryboardScene } from "../storyboardSchema";
import { HookTitle } from "./HookTitle";
import { FlowWaterfall } from "./FlowWaterfall";
import { CorridorWhisker } from "./CorridorWhisker";
import { AnnotatedSeries } from "./AnnotatedSeries";
import { ReleaseTimeline } from "./ReleaseTimeline";
import { ThresholdScorecard } from "./ThresholdScorecard";
import { ShiftBars } from "./ShiftBars";

export function renderStoryboardScene(
  scene: StoryboardScene,
  progress = 1,
  idPrefixOverride?: string,
  hookTransparentBg = false,
): React.ReactElement {
  const idPrefix = idPrefixOverride ?? scene.id;
  switch (scene.archetype) {
    case "hook_title":
      return (
        <HookTitle
          idPrefix={idPrefix}
          props={scene.props}
          progress={progress}
          transparentBg={hookTransparentBg}
        />
      );
    case "flow_waterfall":
      return (
        <FlowWaterfall
          idPrefix={idPrefix}
          headline={scene.headline}
          props={scene.props}
          progress={progress}
        />
      );
    case "corridor_whisker":
      return (
        <CorridorWhisker
          idPrefix={idPrefix}
          headline={scene.headline}
          props={scene.props}
          progress={progress}
        />
      );
    case "annotated_series":
      return (
        <AnnotatedSeries
          idPrefix={idPrefix}
          headline={scene.headline}
          props={scene.props}
          progress={progress}
        />
      );
    case "release_timeline":
      return (
        <ReleaseTimeline
          idPrefix={idPrefix}
          headline={scene.headline}
          props={scene.props}
          progress={progress}
        />
      );
    case "threshold_scorecard":
      return (
        <ThresholdScorecard
          idPrefix={idPrefix}
          headline={scene.headline}
          props={scene.props}
          progress={progress}
        />
      );
    case "shift_bars":
      return (
        <ShiftBars
          idPrefix={idPrefix}
          headline={scene.headline}
          props={scene.props}
          progress={progress}
        />
      );
  }
}
