import { z } from "zod";

export const CitedValueSchema = z.object({
  ref: z.string(),
  display: z.string(),
  value: z.number(),
  unit: z.string(),
});

export const TurnSchema = z.object({
  speaker: z.enum(["narrator", "strategist", "skeptic"]),
  display_text: z.string(),
  spoken_text: z.string(),
  cited_values: z.array(CitedValueSchema).default([]),
});

export const BeatSchema = z.object({
  beat_id: z.string(),
  visual_kind: z.string(),
  layout: z.enum(["A", "B", "C", "D"]),
  focus_keys: z.array(z.string()).default([]),
  highlight_series: z.array(z.string()).default([]),
  source_footnote: z.string().default(""),
  flags: z.array(z.enum(["P", "S", "inv"])).default([]),
  camera_cue: z.string().default("hold"),
  veo_theme: z.string().optional(),
  pause_after_ms: z.number().default(350),
  turns: z.array(TurnSchema).default([]),
});

export const ActSchema = z.object({
  act: z.union([z.number(), z.string()]),
  chapter_title: z.string(),
  layout_hint: z.string().optional(),
  veo_theme: z.string().optional(),
  beats: z.array(BeatSchema),
});

export const ScriptSchema = z.object({
  schema_version: z.literal("1.0"),
  week: z.string(),
  asof: z.string(),
  selected_title: z.string(),
  thumbnail_spec: z.object({
    backdrop_prompt: z.string().optional(),
    hook_words: z.string().optional(),
    badge_text: z.string().optional(),
  }).optional(),
  disclosure: z.object({
    educational_only: z.boolean(),
    synthetic_media: z.boolean(),
  }),
  acts: z.array(ActSchema),
});

export const WordTimingSchema = z.object({
  word: z.string(),
  start_s: z.number(),
  end_s: z.number(),
  speaker: z.string().optional(),
  act: z.union([z.number(), z.string()]).optional(),
  beat_id: z.string().optional(),
});

export const SeriesSchema = z.object({
  dates: z.array(z.string()),
  values: z.array(z.number().nullable()),
});

export const InstrumentSchema = z.object({
  key: z.string(),
  label: z.string().nullable().optional(),
  group: z.string().nullable().optional(),
  unit: z.string().nullable().optional(),
  last: z.number().nullable().optional(),
  last_date: z.string().nullable().optional(),
  chg_1w: z.number().nullable().optional(),
  chg_1m: z.number().nullable().optional(),
  chg_ytd: z.number().nullable().optional(),
  z_1w: z.number().nullable().optional(),
  vs_50d: z.number().nullable().optional(),
  vs_200d: z.number().nullable().optional(),
  rsi14: z.number().nullable().optional(),
  prelim: z.boolean().default(false),
});

export const EpisodeBundleSchema = z.object({
  schema_version: z.literal("1.0"),
  week: z.string(),
  asof: z.string(),
  warnings: z.array(z.string()).default([]),
  video: z.object({
    width: z.number().default(1920),
    height: z.number().default(1080),
    fps: z.number().default(24),
    sample_rate: z.number().default(48000),
    caption_safe_bottom_px: z.number().default(180),
  }),
  regime: z.record(z.string(), z.any()).nullable().optional(),
  prev_regime: z.record(z.string(), z.any()).nullable().optional(),
  prev_week: z.record(z.string(), z.any()).nullable().optional(),
  regime_history: z.any().optional(),
  wow_ledger: z.array(z.record(z.string(), z.any())).default([]),
  contradictions: z.array(z.record(z.string(), z.any())).default([]),
  z_dist: z.record(z.string(), z.any()).nullable().optional(),
  recent_daily: z.any().optional(),
  watch_scorecard: z.record(z.string(), z.any()).nullable().optional(),
  liquidity: z.record(z.string(), z.any()).nullable().optional(),
  sofr_rates: z.record(z.string(), z.any()).nullable().optional(),
  decomp_10y: z.record(z.string(), z.any()).nullable().optional(),
  fed_path: z.record(z.string(), z.any()).nullable().optional(),
  curve: z.record(z.string(), z.any()).nullable().optional(),
  vol: z.record(z.string(), z.any()).nullable().optional(),
  corr_breaks: z.record(z.string(), z.any()).nullable().optional(),
  breadth_internals: z.record(z.string(), z.any()).nullable().optional(),
  rotation_trails: z.any().optional(),
  diversification: z.any().optional(),
  miners_beta: z.record(z.string(), z.any()).nullable().optional(),
  gold_fv: z.record(z.string(), z.any()).nullable().optional(),
  positioning: z.object({
    price_contracts: z.array(z.record(z.string(), z.any())).default([]),
    yield_contracts: z.array(z.record(z.string(), z.any())).default([]),
  }),
  instruments: z.record(z.string(), InstrumentSchema),
  storymap: z.record(z.string(), z.any()).nullable().optional(),
  threads: z.any().optional(),
  script: ScriptSchema.nullable().optional(),
  words: z.array(WordTimingSchema).default([]),
});

export type EpisodeBundle = z.infer<typeof EpisodeBundleSchema>;
export type Beat = z.infer<typeof BeatSchema>;
export type WordTiming = z.infer<typeof WordTimingSchema>;
