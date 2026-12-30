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
  hero_figure: HeroFigureSchema.nullable().optional(),
  schematic_step: z.string().nullable().optional(),
  chart_key: DeskChartKeySchema.nullable().optional(),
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

// Verified 2026-W52 Liquidity & Funding fallback preview bundle (desk_redesign_v3_plan.md v3.1)
export const FALLBACK_DESK_BUNDLE: DeskBundle = {
  schema_version: "1.0",
  week: "2026-W52",
  asof: "2026-12-25",
  desk_id: "liquidity",
  desk_label: "Liquidity & Funding",
  thesis_headline: "Cash Still Clears, Even as Year-End Repo Quotes Pull Apart",
  deck: "Overnight funding clears near the Fed's floor with the backstop unused, while upper-tail repo quotes widened to 15 bp.",
  data_dates_line: "NY Fed Dec 23–24 · H.4.1 Dec 16 · BEA Q3 2026 (2026-07-01 stamp)",
  meta_badges: [
    { label: "SRF", value: "$0.00B", as_of: "2026-12-24" },
    { label: "SOFR Disp", value: "15 bp (p73)", as_of: "2026-12-23" },
    { label: "2s10s", value: "19 bp", as_of: "2026-12-24", is_prelim: true },
    { label: "H.4.1 / GDP", value: "9.06%", as_of: "Dec 16 / Q3 2026" },
  ],
  sources: [
    { name: "NY Fed SOFR & SRF", as_of: "Dec 23–24" },
    { name: "Fed H.4.1 Balance Sheet", as_of: "Dec 16" },
    { name: "BEA Nominal GDP", as_of: "Q3 2026" },
    { name: "US Treasury Curve", as_of: "Dec 24" },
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
    label: "Mixed / transitional",
    signals: [
      { name: "SOFR − IORB", raw_bp: 4.0, scored_bp: 2.0, raw_date: "2026-12-23", status: "neutral" },
      { name: "SRF usage", raw_b: 0.0, scored_b: 0.0, raw_date: "2026-12-24", status: "supportive" },
      { name: "Reserves / GDP", pct: 9.0593, reserves_date: "2026-12-16", gdp_date: "2026-07-01", status: "neutral" },
      { name: "Fed Net Liquidity", chg_13w_b: 54.785, band_b: 165, status: "neutral" },
    ],
    curve_regime: {
      label: "Bull flattening",
      spread_bp: 19.0,
      d3m_bp: -12.0,
      asof: "2026-12-24",
    },
    series: {
      sofr_iorb: {
        dates: ["2026-11-25", "2026-12-02", "2026-12-09", "2026-12-16", "2026-12-18", "2026-12-21", "2026-12-22", "2026-12-23"],
        values: [1.0, 2.0, 1.0, 2.0, 3.0, 2.0, 2.0, 4.0],
        turns: [null, null, null, null, null, null, null, null],
      },
      reserves_gdp: {
        dates: ["2026-11-04", "2026-11-11", "2026-11-18", "2026-11-25", "2026-12-02", "2026-12-09", "2026-12-16"],
        values: [9.14, 9.09, 9.01, 8.95, 8.79, 9.05, 9.06],
      },
      srf: {
        dates: ["2026-11-25", "2026-11-27", "2026-11-30", "2026-12-01", "2026-12-02", "2026-12-03", "2026-12-17", "2026-12-18", "2026-12-22", "2026-12-23", "2026-12-24"],
        accepted_b: [0.0, 23.15, 41.67, 34.01, 2.6, 1.01, 0.0, 1.0, 0.0, 0.0, 0.0],
        turns: [null, null, "month-end", "month-end", null, null, null, null, null, null, null],
        latest_offering_rate: 4.25,
      },
      net_liquidity: {
        dates: ["2026-09-23", "2026-10-14", "2026-11-04", "2026-11-25", "2026-12-09", "2026-12-16"],
        values: [5.431, 5.472, 5.518, 5.545, 5.59, 5.486],
      },
    },
  },
  sofr_rates: {
    latest_date: "2026-12-23",
    latest: {
      sofr: 4.19,
      sofr_p1: 4.12,
      sofr_p99: 4.27,
      sofr_vol_b: 3241.0,
      tgcr: 4.17,
      sofr_disp_bp: 15.0,
      sofr_tgcr_bp: 2.0,
      disp_pctile_1y: 73.3871,
    },
  },
  curve: {
    tenors: [0.25, 0.5, 1, 2, 5, 7, 10, 20, 30],
    labels: ["3M", "6M", "1Y", "2Y", "5Y", "7Y", "10Y", "20Y", "30Y"],
    series: {
      Now: [4.46, 4.66, 4.77, 4.85, 4.86, 4.93, 5.04, 5.46, 5.43],
      "1M ago": [4.34, 4.44, 4.56, 4.61, 4.65, 4.74, 4.85, 5.28, 5.24],
      "1Y ago": [3.69, 3.59, 3.5, 3.47, 3.7, 3.91, 4.15, 4.75, 4.79],
    },
  },
  instruments: {},
  desk_schematic: {
    schema_version: "1.0",
    id: "liq_flow_w52",
    archetype: "simple_flow",
    alt: "Four-step funding flow showing Bank Reserves normal at 9.06%, Repo Floor in mild drift at +4 bp, Price Tails deviating at 15 bp, and the Fed Backstop normal at $0.00B.",
    aria_label: "US dollar overnight funding flow for Week 52, 2026",
    caption: "Normal mechanism versus this week's clearing state across bank reserves, overnight repo, price tails, and the Fed backstop.",
    source_note: "NY Fed Dec 23–24 · H.4.1 Dec 16 · BEA Q3 2026",
    grid: { cols: 4, rows: 1 },
    nodes: [
      {
        id: "reserves",
        shape: "reservoir",
        label: "01 · Bank Reserves",
        mechanism: "Banks hold cash above the 8% scarce line.",
        sublabel: "H.4.1 Dec 16 · Q3 GDP · 26w drift",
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
        mechanism: "Overnight repo clears near the Fed's floor (4.15%).",
        sublabel: "Dec 23 · 5d ex-turn med +2 bp",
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
        mechanism: "Most overnight trades cluster near the median.",
        sublabel: "p99−p1 · 73rd pct (clustered) · Dec 23",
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
        mechanism: "Standing Repo offers cash at 4.25%.",
        sublabel: "Dec 24 · last draw $1.0B (Dec 18)",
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
    week: "2026-W52",
    asof: "2026-12-25",
    selected_title: "Repo Tails Pull Apart at Year-End | Liquidity · W52",
    desk_id: "liquidity",
    desk_label: "Liquidity & Funding",
    thesis_headline: "Cash Still Clears, Even as Year-End Repo Quotes Pull Apart",
    deck: "Overnight funding clears near the Fed's floor with the backstop unused, while upper-tail repo quotes widened to 15 bp.",
    data_dates_line: "NY Fed Dec 23–24 · H.4.1 Dec 16 · BEA Q3 2026 (2026-07-01 stamp)",
    end_slate_hold_ms: 6000,
    disclosure: {
      signoff_url: "weekly-market-dashboard.vercel.app",
      spoken_line: "",
    },
    acts: [
      {
        act: 1,
        chapter_title: "Cash Still Clears",
        beats: [
          {
            beat_id: "desk_b1",
            visual_kind: "VeoBackdrop",
            layout: "D",
            focus_keys: [],
            highlight_series: [],
            source_footnote: "NY Fed Dec 23–24 · H.4.1 Dec 16 · BEA Q3 2026",
            flags: ["P"],
            camera_cue: "hold",
            veo_theme: "atrium_dawn",
            pause_after_ms: 2200,
            is_chapter_break: false,
            chapter: "Cold Open",
            hero_figure: null,
            takeaway: "Overnight funding cleared near the Fed's floor, while upper-tail repo quotes widened to 15 bp.",
            turns: [
              {
                speaker: "narrator",
                display_text: "Cash still clears near the floor, even as year-end repo quotes pull apart.",
                spoken_text: "Cash still clears near the floor, even as year-end repo quotes pull apart.",
                cited_values: [],
              },
            ],
          },
        ],
      },
      {
        act: 2,
        chapter_title: "How Overnight Cash Clears",
        beats: [
          {
            beat_id: "desk_b2",
            visual_kind: "EditorialSchematic",
            layout: "B",
            focus_keys: [],
            highlight_series: [],
            source_footnote: "NY Fed Dec 23–24 · H.4.1 Dec 16 · Q3 2026 stamp 2026-07-01",
            footnote: "p1 4.12% · p99 4.27% · SRF 4.25% (Dec 24, 1d offset)",
            flags: [],
            camera_cue: "hold",
            pause_after_ms: 2200,
            is_chapter_break: true,
            chapter: "The Mechanics",
            schematic_step: "s3",
            takeaway: "SRF offered 4.25% on Dec 24 — 2 bp below Dec 23 SOFR p99 at 4.27% (1-day offset).",
            turns: [],
          },
        ],
      },
      {
        act: 3,
        chapter_title: "SRF Roll-Off",
        beats: [
          {
            beat_id: "desk_b3",
            visual_kind: "DeskChart",
            layout: "B",
            focus_keys: [],
            highlight_series: [],
            source_footnote: "NY Fed SRF · Dec 24",
            flags: [],
            camera_cue: "hold",
            pause_after_ms: 800,
            is_chapter_break: false,
            chart_key: "srf",
            hero_figure: { value: "$1.00B", label: "Dec 18 ex-turn SRF draw" },
            takeaway: "Dec 18's $1.00B non-turn draw returned to $0.00B across the next four holiday-shortened sessions.",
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
