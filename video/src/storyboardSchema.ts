import { z } from "zod";

export const StoryboardStateSchema = z.enum(["normal", "drift", "deviation"]);
export type StoryboardState = z.infer<typeof StoryboardStateSchema>;

export const StoryboardToneSchema = z.enum(["accent", "muted", "deviation", "ink", "inactive"]);
export type StoryboardTone = z.infer<typeof StoryboardToneSchema>;

export const StoryboardRevealSchema = z.object({
  cue_word: z.string(),
  target: z.string(),
});
export type StoryboardReveal = z.infer<typeof StoryboardRevealSchema>;

export const StoryboardSourceSchema = z.object({
  name: z.string(),
  as_of: z.string().optional(),
});
export type StoryboardSource = z.infer<typeof StoryboardSourceSchema>;

// 1. hook_title
export const HookTitlePropsSchema = z.object({
  kicker: z.string().optional(),
  headline: z.string(),
  veo_theme: z.string().nullable().optional(),
  duration_s: z.number().positive().optional(),
  aria_desc: z.string().optional(),
});
export type HookTitleProps = z.infer<typeof HookTitlePropsSchema>;

// 2. flow_waterfall
export const FlowWaterfallStepSchema = z.object({
  id: z.string(),
  label: z.string(),
  value: z.number(),
  display: z.string(),
  kind: z.enum(["start", "subtract", "add", "subtotal", "wedge", "end"]),
  sublabel: z.string().optional(),
  highlight: z.boolean().optional(),
  note: z.string().optional(),
});
export type FlowWaterfallStep = z.infer<typeof FlowWaterfallStepSchema>;

export const FlowWaterfallPropsSchema = z.object({
  steps: z.array(FlowWaterfallStepSchema).min(2).max(8),
  unit: z.string().optional(),
  floor_line: z
    .object({
      value: z.number(),
      label: z.string(),
      bar_index: z.number().int().nonnegative().optional(),
    })
    .optional(),
  callout: z.string().optional(),
  aria_desc: z.string().optional(),
});
export type FlowWaterfallProps = z.infer<typeof FlowWaterfallPropsSchema>;

// 3. corridor_whisker
export const CorridorWhiskerPropsSchema = z.object({
  orientation: z.enum(["horizontal", "vertical"]).default("horizontal"),
  unit: z.string().default("%"),
  domain: z.tuple([z.number(), z.number()]),
  floor: z.object({ value: z.number(), label: z.string() }),
  ceiling: z.object({ value: z.number(), label: z.string() }),
  median: z.object({ value: z.number(), label: z.string() }),
  whisker: z
    .object({
      low: z.number(),
      high: z.number(),
      low_label: z.string(),
      high_label: z.string(),
      iqr_low: z.number().optional(),
      iqr_high: z.number().optional(),
      iqr_label: z.string().optional(),
    })
    .optional(),
  scored_marker: z.object({ value: z.number(), label: z.string() }).optional(),
  overhang_label: z.string().optional(),
  note: z.string().optional(),
  aria_desc: z.string().optional(),
});
export type CorridorWhiskerProps = z.infer<typeof CorridorWhiskerPropsSchema>;

// 4. annotated_series
export const AnnotatedSeriesLineSchema = z.object({
  id: z.string(),
  label: z.string(),
  values: z.array(z.number().nullable()),
  color_role: StoryboardToneSchema.default("accent"),
  dash: z.string().optional(),
  highlight_indices: z.array(z.number().int().nonnegative()).optional(),
  muted_indices: z.array(z.number().int().nonnegative()).optional(),
  end_label: z.string().optional(),
});
export type AnnotatedSeriesLine = z.infer<typeof AnnotatedSeriesLineSchema>;

export const AnnotatedSeriesPropsSchema = z.object({
  kind: z.enum(["bar", "line"]).default("line"),
  x_mode: z.enum(["date", "tenor", "category"]).default("date"),
  unit: z.string().optional(),
  y_domain: z.tuple([z.number(), z.number()]).optional(),
  x_labels: z.array(z.string()).min(2),
  series: z.array(AnnotatedSeriesLineSchema).min(1).max(4),
  thresholds: z
    .array(
      z.object({
        value: z.number(),
        label: z.string(),
        tone: z.enum(["accent", "muted", "deviation"]).default("muted"),
        dash: z.string().optional(),
      }),
    )
    .default([]),
  annotations: z
    .array(
      z.object({
        index: z.number().int().nonnegative(),
        value: z.number().optional(),
        label: z.string(),
        sublabel: z.string().optional(),
        tone: z.enum(["accent", "muted", "deviation", "ink"]).default("ink"),
        align: z.enum(["left", "center", "right"]).optional(),
        offset_y: z.number().optional(),
      }),
    )
    .default([]),
  drift_line: z
    .object({
      start_index: z.number().int().nonnegative(),
      start_value: z.number(),
      end_index: z.number().int().nonnegative(),
      end_value: z.number(),
      label: z.string(),
    })
    .optional(),
  aria_desc: z.string().optional(),
});
export type AnnotatedSeriesProps = z.infer<typeof AnnotatedSeriesPropsSchema>;

// 5. release_timeline
export const TimelineEntrySchema = z.object({
  date: z.string(),
  label: z.string(),
  detail: z.string().optional(),
  tone: z.enum(["accent", "muted", "deviation", "ink"]).optional(),
});
export type TimelineEntry = z.infer<typeof TimelineEntrySchema>;

export const ReleaseTimelinePropsSchema = z.object({
  past: z.array(TimelineEntrySchema).min(1).max(6),
  upcoming: z.array(TimelineEntrySchema).max(5).default([]),
  divider_label: z.string().default("Today"),
  note: z.string().optional(),
  aria_desc: z.string().optional(),
});
export type ReleaseTimelineProps = z.infer<typeof ReleaseTimelinePropsSchema>;

// 6. threshold_scorecard
export const ScorecardRowSchema = z.object({
  metric: z.string(),
  current: z.string(),
  trigger: z.string(),
  state: StoryboardStateSchema,
  status_label: z.string().optional(),
  detail: z.string().optional(),
});
export type ScorecardRow = z.infer<typeof ScorecardRowSchema>;

export const ThresholdScorecardPropsSchema = z.object({
  rows: z.array(ScorecardRowSchema).min(1).max(4),
  banner: z.string().optional(),
  verdict: z.string().optional(),
  aria_desc: z.string().optional(),
});
export type ThresholdScorecardProps = z.infer<typeof ThresholdScorecardPropsSchema>;

// 7. shift_bars
export const ShiftBarItemSchema = z.object({
  label: z.string(),
  from: z.number(),
  to: z.number(),
  from_display: z.string().optional(),
  to_display: z.string().optional(),
  delta_label: z.string().optional(),
  state: StoryboardStateSchema.optional(),
  note: z.string().optional(),
});
export type ShiftBarItem = z.infer<typeof ShiftBarItemSchema>;

export const ShiftBarsPropsSchema = z.object({
  mode: z.enum(["dumbbell", "bars"]).default("dumbbell"),
  domain: z.tuple([z.number(), z.number()]),
  unit: z.string().optional(),
  zero_line: z.boolean().default(false),
  from_label: z.string().default("Prior"),
  to_label: z.string().default("Now"),
  items: z.array(ShiftBarItemSchema).min(1).max(5),
  aria_desc: z.string().optional(),
});
export type ShiftBarsProps = z.infer<typeof ShiftBarsPropsSchema>;

// Shared scene envelope (discriminated union ensures strict typed props per archetype)
const SceneBaseShape = {
  id: z.string().regex(/^[a-z0-9_]+$/),
  chapter: z.string(),
  start_cue: z.string().nullable().optional(),
  headline: z.string(),
  reveals: z.array(StoryboardRevealSchema).default([]),
  blog_embed: z.boolean().default(false),
};

export const StoryboardSceneSchema = z.discriminatedUnion("archetype", [
  z.object({ ...SceneBaseShape, archetype: z.literal("hook_title"), props: HookTitlePropsSchema }),
  z.object({ ...SceneBaseShape, archetype: z.literal("flow_waterfall"), props: FlowWaterfallPropsSchema }),
  z.object({ ...SceneBaseShape, archetype: z.literal("corridor_whisker"), props: CorridorWhiskerPropsSchema }),
  z.object({ ...SceneBaseShape, archetype: z.literal("annotated_series"), props: AnnotatedSeriesPropsSchema }),
  z.object({ ...SceneBaseShape, archetype: z.literal("release_timeline"), props: ReleaseTimelinePropsSchema }),
  z.object({ ...SceneBaseShape, archetype: z.literal("threshold_scorecard"), props: ThresholdScorecardPropsSchema }),
  z.object({ ...SceneBaseShape, archetype: z.literal("shift_bars"), props: ShiftBarsPropsSchema }),
]);
export type StoryboardScene = z.infer<typeof StoryboardSceneSchema>;

export const StoryboardEndSlateSchema = z.object({
  kicker: z.string().optional(),
  title: z.string().optional(),
  url: z.string(),
  data_dates_summary: z.string(),
  sources: z.array(StoryboardSourceSchema).default([]),
});
export type StoryboardEndSlate = z.infer<typeof StoryboardEndSlateSchema>;

export const StoryboardSchema = z.object({
  schema_version: z.literal("4.0"),
  desk_id: z.string(),
  desk_label: z.string().optional(),
  week: z.string(),
  fps: z.number().positive().default(24),
  scenes: z.array(StoryboardSceneSchema).min(1),
  end_slate: StoryboardEndSlateSchema,
});
export type Storyboard = z.infer<typeof StoryboardSchema>;
