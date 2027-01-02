import { z } from "zod";
import { CitedValueSchema, InstrumentSchema, WordTimingSchema } from "./schema";

export const DeskChartKeySchema = z.enum([
  "sofr_iorb",
  "reserves_gdp",
  "srf",
  "net_liquidity",
  "curve",
]);
export type DeskChartKey = z.infer<typeof DeskChartKeySchema>;

export const DeskSchematicArchetypeSchema = z.enum([
  "simple_flow",
  "plumbing_flow",
  "transmission_chain",
  "tension_scale",
  "regime_ladder",
  "causal_loop",
]);
export type DeskSchematicArchetype = z.infer<typeof DeskSchematicArchetypeSchema>;

export const DeskSchematicShapeSchema = z.enum(["reservoir", "pipe", "gate", "gauge"]);
export type DeskSchematicShape = z.infer<typeof DeskSchematicShapeSchema>;

export const DeskSchematicToneSchema = z.enum([
  "ink",
  "teal",
  "amber",
  "terracotta",
  "muted",
  "accent",
  "deviation",
]);
export type DeskSchematicTone = z.infer<typeof DeskSchematicToneSchema>;

export const DeskSchematicStateSchema = z.enum(["normal", "drift", "deviation"]);
export type DeskSchematicState = z.infer<typeof DeskSchematicStateSchema>;

export const DeskSchematicNodeSchema = z.object({
  id: z.string(),
  shape: DeskSchematicShapeSchema.optional().default("reservoir"),
  label: z.string(),
  sublabel: z.string().optional(),
  mechanism: z.string().optional(),
  status_label: z.string().optional(),
  state: DeskSchematicStateSchema.optional(),
  value_snapshot_key: z.string().optional(),
  value_format: z.string().optional(),
  value_prefix: z.string().optional(),
  value_suffix: z.string().optional(),
  value_display: z.string().optional(),
  display_value: z.string().optional(),
  value: z.string().optional(),
  tone: DeskSchematicToneSchema.default("ink"),
  column: z.number().int().nonnegative().default(0),
  row: z.number().int().nonnegative().default(0),
  max_chars: z.number().int().positive().default(16),
  max_chars_total: z.number().int().positive().default(48),
  max_lines: z.number().int().positive().default(3),
});
export type DeskSchematicNode = z.infer<typeof DeskSchematicNodeSchema>;

export const DeskSchematicEdgeSchema = z.object({
  id: z.string().optional(),
  from: z.string(),
  to: z.string(),
  label: z.string().optional(),
  polarity: z.enum(["positive", "negative", "neutral"]).default("neutral"),
  weight: z.union([z.literal(1), z.literal(2), z.literal(3)]).default(2),
  routing: z.enum(["orthogonal", "straight", "curved", "direct"]).default("orthogonal"),
});
export type DeskSchematicEdge = z.infer<typeof DeskSchematicEdgeSchema>;

export const DeskSchematicStepSchema = z.object({
  step_id: z.string(),
  highlight_nodes: z.array(z.string()).default([]),
  highlight_edges: z.array(z.string()).default([]),
  cue_phrase: z.string().nullable().optional(),
  caption: z.string().optional(),
});
export type DeskSchematicStep = z.infer<typeof DeskSchematicStepSchema>;

export const DeskSchematicSchema = z.object({
  schema_version: z.literal("1.0"),
  id: z.string().regex(/^[a-z0-9_]+$/),
  archetype: DeskSchematicArchetypeSchema,
  alt: z.string(),
  aria_label: z.string(),
  caption: z.string(),
  source_note: z.string(),
  grid: z.object({
    cols: z.number().int().positive(),
    rows: z.number().int().positive(),
  }),
  nodes: z.array(DeskSchematicNodeSchema),
  edges: z.array(DeskSchematicEdgeSchema).default([]),
  steps: z.array(DeskSchematicStepSchema).default([]),
});
export type DeskSchematic = z.infer<typeof DeskSchematicSchema>;

export const HeroFigureSchema = z.object({
  value: z.string(),
  label: z.string(),
  cue_word: z.string().nullable().optional(),
});
export type HeroFigure = z.infer<typeof HeroFigureSchema>;

export const DeskMetaBadgeSchema = z.object({
  label: z.string(),
  value: z.string(),
  as_of: z.string().optional(),
  is_prelim: z.boolean().optional(),
  is_stale: z.boolean().optional(),
});
export type DeskMetaBadge = z.infer<typeof DeskMetaBadgeSchema>;

export const DeskDisclosureSchema = z.object({
  educational_only: z.boolean().optional(),
  synthetic_media: z.boolean().optional(),
  signoff_url: z.string().optional(),
  spoken_line: z.string().optional(),
});

export const DeskTurnSchema = z.object({
  speaker: z.enum(["narrator", "strategist", "skeptic"]),
  display_text: z.string(),
  spoken_text: z.string(),
  cited_values: z.array(CitedValueSchema).default([]),
});

export const DeskBeatSchema = z.object({
  beat_id: z.string(),
  visual_kind: z.string(),
  layout: z.enum(["A", "B", "C", "D"]).default("B"),
  focus_keys: z.array(z.string()).default([]),
  highlight_series: z.array(z.string()).default([]),
  source_footnote: z.string().default(""),
  footnote: z.string().optional(),
  flags: z.array(z.enum(["P", "S", "inv"])).default([]),
  camera_cue: z.string().default("hold"),
  veo_theme: z.string().nullable().optional(),
  pause_after_ms: z.number().default(1500),
  turns: z.array(DeskTurnSchema).default([]),
  is_chapter_break: z.boolean().default(false),
  chapter: z.string().optional(),
  takeaway: z.string().optional(),
  hero_figure: z.preprocess(
    (v) => (v === "" ? null : typeof v === "string" ? { value: v, label: "" } : v),
    HeroFigureSchema.nullable().optional(),
  ),
  schematic_step: z.string().nullable().optional(),
  chart_key: z.preprocess((v) => (v === "" ? null : v), z.string().nullable().optional()),
});
export type DeskBeat = z.infer<typeof DeskBeatSchema>;

export const DeskActSchema = z.object({
  act: z.union([z.number(), z.string()]),
  chapter_title: z.string(),
  layout_hint: z.string().optional(),
  veo_theme: z.string().nullable().optional(),
  beats: z.array(DeskBeatSchema),
});

export const DeskScriptSchema = z.object({
  schema_version: z.literal("1.0"),
  week: z.string(),
  asof: z.string(),
  selected_title: z.string(),
  desk_id: z.string().optional(),
  desk_label: z.string().optional(),
  thesis_headline: z.string().optional(),
  deck: z.string().optional(),
  data_dates_line: z.string().optional(),
  end_slate_hold_ms: z.number().optional(),
  disclosure: DeskDisclosureSchema.default({}),
  acts: z.array(DeskActSchema),
});

export const DeskBundleSchema = z.object({
  schema_version: z.literal("1.0"),
  week: z.string(),
  asof: z.string(),
  desk_id: z.string().optional(),
  mode: z.string().optional(),
  desk_label: z.string().optional(),
  thesis_headline: z.string().optional(),
  deck: z.string().optional(),
  data_dates_line: z.string().optional(),
  desk: z.record(z.string(), z.any()).nullable().optional(),
  meta_badges: z.array(DeskMetaBadgeSchema).optional(),
  sources: z.array(z.object({ name: z.string(), url: z.string().optional(), as_of: z.string().optional() })).optional(),
  cited_values: z.array(z.record(z.string(), z.any())).optional(),
  warnings: z.array(z.string()).default([]),
  backdrops: z.array(z.string()).optional(),
  available_veo: z.array(z.string()).optional(),
  veo_durations_frames: z.record(z.string(), z.number()).optional(),
  video: z.object({
    width: z.number().default(1920),
    height: z.number().default(1080),
    fps: z.number().default(24),
    sample_rate: z.number().default(48000),
    caption_safe_bottom_px: z.number().default(180),
    end_slate_hold_ms: z.number().optional(),
    backdrops: z.array(z.string()).optional(),
    available_veo: z.array(z.string()).optional(),
    veo_durations_frames: z.record(z.string(), z.number()).optional(),
  }),
  liquidity: z.record(z.string(), z.any()).nullable().optional(),
  sofr_rates: z.record(z.string(), z.any()).nullable().optional(),
  curve: z.record(z.string(), z.any()).nullable().optional(),
  instruments: z.record(z.string(), InstrumentSchema).default({}),
  desk_schematic: DeskSchematicSchema.nullable().optional(),
  script: DeskScriptSchema.nullable().optional(),
  storyboard: z.record(z.string(), z.any()).nullable().optional(),
  words: z.array(WordTimingSchema).default([]),
  spoken_words: z.array(WordTimingSchema).optional(),
});
export type DeskBundle = z.infer<typeof DeskBundleSchema>;

// Synthetic sample Liquidity & Funding preview bundle (fake placeholder figures for Remotion Studio only).
export const FALLBACK_DESK_BUNDLE: DeskBundle = {
  schema_version: "1.0",
  week: "2099-W01",
  asof: "2099-01-02",
  desk_id: "liquidity",
  desk_label: "Liquidity & Funding",
  thesis_headline: "Sample Liquidity Headline for Studio Preview",
  deck: "Placeholder sample figures used only for local Remotion Studio layout checks.",
  data_dates_line: "Sample Data · Synthetic Dates",
  meta_badges: [
    { label: "SRF", value: "$1.00B", as_of: "2099-01-02" },
    { label: "SOFR Disp", value: "10 bp (p50)", as_of: "2099-01-02" },
    { label: "2s10s", value: "25 bp", as_of: "2099-01-02", is_prelim: true },
    { label: "H.4.1 / GDP", value: "10.00%", as_of: "Sample Q1 2099" },
  ],
  sources: [
    { name: "Sample Source A", as_of: "Jan 02" },
    { name: "Sample Source B", as_of: "Jan 02" },
  ],
  warnings: [],
  video: {
    width: 1920,
    height: 1080,
    fps: 24,
    sample_rate: 48000,
    caption_safe_bottom_px: 180,
    end_slate_hold_ms: 6000,
    backdrops: [],
    available_veo: [],
    veo_durations_frames: {},
  },
  liquidity: {
    label: "Sample / neutral",
    signals: [
      { name: "SOFR − IORB", raw_bp: 1.0, scored_bp: 1.0, raw_date: "2099-01-02", status: "neutral" },
      { name: "SRF usage", raw_b: 1.0, scored_b: 1.0, raw_date: "2099-01-02", status: "supportive" },
      { name: "Reserves / GDP", pct: 10.0, reserves_date: "2099-01-02", gdp_date: "2098-10-01", status: "neutral" },
      { name: "Fed Net Liquidity", chg_13w_b: 50.0, band_b: 150, status: "neutral" },
    ],
    curve_regime: {
      label: "Flat / sideways",
      spread_bp: 25.0,
      d3m_bp: 0.0,
      asof: "2099-01-02",
    },
    series: {
      sofr_iorb: {
        dates: ["2098-12-12", "2098-12-19", "2098-12-26", "2099-01-02"],
        values: [1.0, 2.0, 1.0, 1.0],
        turns: [null, null, null, null],
      },
      reserves_gdp: {
        dates: ["2098-12-12", "2098-12-19", "2098-12-26", "2099-01-02"],
        values: [10.0, 10.1, 9.9, 10.0],
      },
      srf: {
        dates: ["2098-12-12", "2098-12-19", "2098-12-26", "2099-01-02"],
        accepted_b: [0.0, 2.0, 0.0, 1.0],
        turns: [null, null, null, null],
        latest_offering_rate: 4.0,
      },
      net_liquidity: {
        dates: ["2098-10-03", "2098-11-07", "2098-12-05", "2099-01-02"],
        values: [5.0, 5.1, 5.05, 5.1],
      },
    },
  },
  sofr_rates: {
    latest_date: "2099-01-02",
    latest: {
      sofr: 4.0,
      sofr_p1: 3.95,
      sofr_p99: 4.05,
      sofr_vol_b: 1000.0,
      tgcr: 3.99,
      sofr_disp_bp: 10.0,
      sofr_tgcr_bp: 1.0,
      disp_pctile_1y: 50.0,
    },
  },
  curve: {
    tenors: [0.25, 0.5, 1, 2, 5, 7, 10, 20, 30],
    labels: ["3M", "6M", "1Y", "2Y", "5Y", "7Y", "10Y", "20Y", "30Y"],
    series: {
      Now: [4.0, 4.05, 4.1, 4.2, 4.3, 4.35, 4.45, 4.6, 4.65],
      "1M ago": [3.95, 4.0, 4.05, 4.15, 4.25, 4.3, 4.4, 4.55, 4.6],
      "1Y ago": [3.5, 3.55, 3.6, 3.7, 3.8, 3.85, 3.95, 4.1, 4.15],
    },
  },
  instruments: {},
  desk_schematic: {
    schema_version: "1.0",
    id: "liq_flow_sample",
    archetype: "simple_flow",
    alt: "Sample four-step liquidity preview flow using placeholder numbers.",
    aria_label: "Sample liquidity flow",
    caption: "Placeholder sample schematic for local preview only.",
    source_note: "Sample Data · 2099-01-02",
    grid: { cols: 4, rows: 1 },
    nodes: [
      {
        id: "reserves",
        shape: "reservoir",
        label: "01 · Bank Reserves",
        mechanism: "Sample reserve cushion.",
        sublabel: "Sample date",
        state: "normal",
        status_label: "Normal",
        value_snapshot_key: "liquidity.signals[2].pct",
        value_format: "pct_2",
        tone: "accent",
        column: 0,
        row: 0,
        max_chars: 20,
        max_chars_total: 48,
        max_lines: 2,
      },
      {
        id: "repo_floor",
        shape: "pipe",
        label: "02 · Repo Floor",
        mechanism: "Sample overnight rate spread.",
        sublabel: "Sample date",
        state: "drift",
        status_label: "Mild drift",
        value_snapshot_key: "liquidity.signals[0].raw_bp",
        value_format: "bp_signed",
        tone: "muted",
        column: 1,
        row: 0,
        max_chars: 20,
        max_chars_total: 48,
        max_lines: 2,
      },
      {
        id: "price_tails",
        shape: "gauge",
        label: "03 · Price Tails",
        mechanism: "Sample dispersion reading.",
        sublabel: "Sample percentile",
        state: "deviation",
        status_label: "Deviation",
        value_snapshot_key: "sofr_rates.latest.sofr_disp_bp",
        value_format: "bp",
        tone: "deviation",
        column: 2,
        row: 0,
        max_chars: 20,
        max_chars_total: 48,
        max_lines: 2,
      },
      {
        id: "fed_backstop",
        shape: "gate",
        label: "04 · Fed Backstop",
        mechanism: "Sample backstop draw.",
        sublabel: "Sample date",
        state: "normal",
        status_label: "Normal",
        value_snapshot_key: "liquidity.signals[1].raw_b",
        value_format: "b_usd",
        tone: "accent",
        column: 3,
        row: 0,
        max_chars: 20,
        max_chars_total: 48,
        max_lines: 2,
      },
    ],
    edges: [
      { id: "e_res_repo", from: "reserves", to: "repo_floor", polarity: "neutral", weight: 2, routing: "straight" },
      { id: "e_repo_tails", from: "repo_floor", to: "price_tails", polarity: "neutral", weight: 2, routing: "straight" },
      { id: "e_tails_backstop", from: "price_tails", to: "fed_backstop", polarity: "neutral", weight: 2, routing: "straight" },
    ],
    steps: [
      { step_id: "s1", highlight_nodes: ["reserves"], highlight_edges: [], cue_phrase: "reserves" },
      { step_id: "s2", highlight_nodes: ["repo_floor"], highlight_edges: ["e_res_repo"], cue_phrase: "floor" },
      { step_id: "s3", highlight_nodes: ["price_tails"], highlight_edges: ["e_repo_tails"], cue_phrase: "tails" },
      { step_id: "s4", highlight_nodes: ["fed_backstop"], highlight_edges: ["e_tails_backstop"], cue_phrase: "backstop" },
    ],
  },
  script: {
    schema_version: "1.0",
    week: "2099-W01",
    asof: "2099-01-02",
    selected_title: "Sample Liquidity Preview | W01",
    desk_id: "liquidity",
    desk_label: "Liquidity & Funding",
    thesis_headline: "Sample Liquidity Headline for Studio Preview",
    deck: "Placeholder sample figures used only for local Remotion Studio layout checks.",
    data_dates_line: "Sample Data · Synthetic Dates",
    end_slate_hold_ms: 6000,
    disclosure: {
      signoff_url: "weekly-market-dashboard.vercel.app",
      spoken_line: "",
    },
    acts: [
      {
        act: 1,
        chapter_title: "Sample Opening",
        beats: [
          {
            beat_id: "desk_b1",
            visual_kind: "VeoBackdrop",
            layout: "D",
            focus_keys: [],
            highlight_series: [],
            source_footnote: "Sample source note",
            flags: ["P"],
            camera_cue: "hold",
            veo_theme: "atrium_dawn",
            pause_after_ms: 2200,
            is_chapter_break: false,
            chapter: "Cold Open",
            hero_figure: null,
            takeaway: "Sample takeaway line for layout preview.",
            turns: [
              {
                speaker: "narrator",
                display_text: "Sample narration for Remotion Studio preview.",
                spoken_text: "Sample narration for Remotion Studio preview.",
                cited_values: [],
              },
            ],
          },
        ],
      },
      {
        act: 2,
        chapter_title: "Sample Mechanics",
        beats: [
          {
            beat_id: "desk_b2",
            visual_kind: "EditorialSchematic",
            layout: "B",
            focus_keys: [],
            highlight_series: [],
            source_footnote: "Sample source note",
            footnote: "Sample footnote",
            flags: [],
            camera_cue: "hold",
            pause_after_ms: 2200,
            is_chapter_break: true,
            chapter: "The Mechanics",
            schematic_step: "s3",
            takeaway: "Sample schematic step.",
            turns: [],
          },
        ],
      },
      {
        act: 3,
        chapter_title: "Sample Chart",
        beats: [
          {
            beat_id: "desk_b3",
            visual_kind: "DeskChart",
            layout: "B",
            focus_keys: [],
            highlight_series: [],
            source_footnote: "Sample source note",
            flags: [],
            camera_cue: "hold",
            pause_after_ms: 800,
            is_chapter_break: false,
            chart_key: "srf",
            hero_figure: { value: "$1.00B", label: "Sample SRF draw" },
            takeaway: "Sample chart takeaway.",
            turns: [],
          },
        ],
      },
      {
        act: "slate",
        chapter_title: "Sources",
        beats: [
          {
            beat_id: "desk_slate",
            visual_kind: "EndSlate",
            layout: "B",
            focus_keys: [],
            highlight_series: [],
            source_footnote: "",
            flags: [],
            camera_cue: "hold",
            pause_after_ms: 0,
            is_chapter_break: false,
            turns: [],
          },
        ],
      },
    ],
  },
  words: [],
};
