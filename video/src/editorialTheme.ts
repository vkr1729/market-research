export type EditorialTone =
  | "ink"
  | "teal"
  | "amber"
  | "terracotta"
  | "muted"
  | "accent"
  | "deviation";

export const EDITORIAL_THEME = {
  // v3.1 Quiet Modern-Minimal Palette (desk_redesign_v3_plan.md v3.1 — WCAG AA verified vs #FAFAF8 / #F3F2EF / #FFFFFF)
  paper: "#FAFAF8",
  surface: "#F3F2EF",
  cardWhite: "#FFFFFF",
  rule: "#E2E0DB", // Decorative hairline rules only (never sole UI meaning)
  ink: "#1E2022", // Primary ink (15.64:1 paper / 14.60:1 surface / 16.34:1 cardWhite)
  muted: "#5C6166", // Secondary text, connectors, mild drift (5.99:1 paper / 5.59:1 surface)
  accent: "#3D4F44", // Calm sage-graphite accent (8.37:1 paper / 8.75:1 cardWhite)
  deviation: "#8C3B2B", // Muted rust strictly for deviations (7.24:1 paper / 7.57:1 cardWhite)
  deviationTint: "#F6ECE9", // ~8% rust tint used strictly on Deviation cards

  // Cold-open calm dark charcoal-sage scrim palette
  coldBg: "#1E2022",
  coldAccent: "#C8D1CA",
  coldText: "#FAFAF8",
  coldMuted: "#D6D8D4",

  // Legacy aliases mapped cleanly to v3.1 tokens so zero unrelated callers break
  paperBg: "#FAFAF8",
  cardBg: "#F3F2EF",
  teal: "#3D4F44",
  terracotta: "#8C3B2B",
  gold: "#5C6166",
  slate: "#5C6166",
  veoScrimDark: "#1E2022",
  veoTextLight: "#FAFAF8",
  veoMutedLight: "#D6D8D4",

  // Typography (strictly weights 400 and 700 — zero faux-bold!)
  displayFont: '"Noto Serif Display", Georgia, "Iowan Old Style", serif',
  serifFont: '"Noto Serif", Georgia, "Iowan Old Style", serif',
  sansFont: '"Lato", system-ui, sans-serif',

  // Canvas & layout safe zones (1920x1080 @ 24fps; zero burned-in subtitles)
  width: 1920,
  height: 1080,
  sideMargin: 96,
  topMargin: 44,
  contentTop: 132,
  contentBottom: 176,
  bottomMargin: 56,

  // Legibility floors
  kickerFont: 18,
  metaFont: 18,
  tickFont: 20,
  labelFont: 24,
  takeawayFont: 28,
  chartTitleFont: 34,
  chapterFont: 68,
  heroNumFont: 136,
  heroNumCompactFont: 88,
} as const;

export const TONE_HEX: Record<EditorialTone, string> = {
  ink: EDITORIAL_THEME.ink,
  teal: EDITORIAL_THEME.accent,
  accent: EDITORIAL_THEME.accent,
  amber: EDITORIAL_THEME.muted,
  terracotta: EDITORIAL_THEME.deviation,
  deviation: EDITORIAL_THEME.deviation,
  muted: EDITORIAL_THEME.muted,
};

const TONE_RGB: Record<EditorialTone, [number, number, number]> = {
  ink: [30, 32, 34],
  teal: [61, 79, 68],
  accent: [61, 79, 68],
  amber: [92, 97, 102],
  terracotta: [140, 59, 43],
  deviation: [140, 59, 43],
  muted: [92, 97, 102],
};

export function toneHex(tone: EditorialTone | string | undefined): string {
  if (tone && tone in TONE_HEX) {
    return TONE_HEX[tone as EditorialTone];
  }
  return EDITORIAL_THEME.ink;
}

export function toneTint(tone: EditorialTone | string | undefined, alpha = 0.09): string {
  const key: EditorialTone = tone && tone in TONE_RGB ? (tone as EditorialTone) : "muted";
  const [r, g, b] = TONE_RGB[key];
  const clamped = Math.max(0, Math.min(1, alpha));
  return `rgba(${r}, ${g}, ${b}, ${clamped})`;
}
