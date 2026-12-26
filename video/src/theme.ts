export const THEME = {
  // 4-layout palette (dark editorial + warm paper reset matching dashboard light --bg)
  darkBg: "#0b0e14",
  darkBg2: "#101624",
  darkPanel: "rgba(17, 24, 39, 0.88)",
  darkBorder: "rgba(148, 163, 184, 0.22)",
  darkText: "#f1f5f9",
  darkMuted: "#94a3b8", // >= 4.5:1 on #0b0e14

  paperBg: "#f3f4f1",
  paperCard: "#ffffff",
  paperBorder: "rgba(15, 23, 42, 0.14)",
  paperText: "#0f172a",
  paperMuted: "#475569",

  // Okabe-Ito-shifted colorblind-safe data pairs (+ shape/sign/dash redundancy)
  teal: "#2dd4bf",
  blue: "#60a5fa",
  amber: "#fb923c",
  vermilion: "#f87171",
  gold: "#eab308",
  slate: "#cbd5e1",

  // WCAG >= 4.5:1 darkened semantic tokens for warm paper (layout B: #f3f4f1 / #ffffff)
  paperTeal: "#0f766e",
  paperBlue: "#1d4ed8",
  paperAmber: "#c2410c",
  paperVermilion: "#b91c1c",
  paperGold: "#92400e",

  // Safe zones (1920x1080 @ 24fps)
  width: 1920,
  height: 1080,
  topMargin: 80,
  sideMargin: 72,
  captionSafeBottom: 180,
  captionBottom: 52,
  captionFontSize: 34,

  // Legibility floors
  tickFont: 20,
  labelFont: 26,
  heroFont: 68,
  fontFamily: '"Lato", system-ui, sans-serif',
} as const;
