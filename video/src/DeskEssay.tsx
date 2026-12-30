import React from "react";
import {
  AbsoluteFill,
  Easing,
  interpolate,
  Sequence,
  spring,
  staticFile,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";
import { scaleLinear } from "d3-scale";
import { curveMonotoneX, line as d3Line } from "d3-shape";
import { EDITORIAL_THEME } from "./editorialTheme";
import { useEditorialFonts } from "./fonts";
import {
  DeskSchematicSchema,
  type DeskBeat,
  type DeskBundle,
  type DeskChartKey,
  type DeskSchematic,
  type HeroFigure,
} from "./deskSchema";
import type { Beat, WordTiming } from "./schema";
import {
  buildDeskBeatWindows,
  CHAPTER_BREAK_FRAMES,
  deriveTotalFrames,
  filterWindowsByAct,
  MIN_CHAPTER_BREAK_FRAMES,
  resolveCueFrame,
  sliceWordsForBeat,
  type BeatWindow,
  type TimingBundleLike,
} from "./timing";
import { VeoBackdrop } from "./components/Shared";
import { EditorialSchematic } from "./components/EditorialSchematic";

export type DeskEssayProps = {
  bundle: DeskBundle;
  totalFrames?: number;
  onlyAct?: string;
  backdrops?: string[];
  availableVeo?: string[];
  veo_durations_frames?: Record<string, number>;
  veoDurationsFrames?: Record<string, number>;
};

const DESK_LABELS: Record<string, string> = {
  liquidity: "Liquidity & Funding",
  rates: "Rates",
  "credit-vol": "Credit & Vol",
  equities: "Equities",
  "gold-metals": "Gold & Metals",
  "global-macro": "Global & Macro",
};

function deskDisplayLabel(bundle: DeskBundle): string {
  if (bundle.desk_label) return bundle.desk_label;
  if (bundle.script?.desk_label) return bundle.script.desk_label;
  const id = bundle.desk_id ?? bundle.script?.desk_id ?? "liquidity";
  return DESK_LABELS[id] ?? id.replace(/-/g, " ");
}

function resolveDeskSchematic(bundle: DeskBundle): DeskSchematic | null {
  if (bundle.desk_schematic) return bundle.desk_schematic;
  const raw = bundle.desk?.desk_schematic;
  if (raw && typeof raw === "object") {
    const parsed = DeskSchematicSchema.safeParse(raw);
    if (parsed.success) return parsed.data;
  }
  return null;
}

function resolveThesis(bundle: DeskBundle): { headline: string; deck: string } {
  const headline =
    bundle.thesis_headline ??
    bundle.script?.thesis_headline ??
    (typeof bundle.desk?.thesis_headline === "string" ? bundle.desk.thesis_headline : undefined) ??
    bundle.script?.selected_title ??
    "Weekly Desk Briefing";
  const deck =
    bundle.deck ??
    bundle.script?.deck ??
    (typeof bundle.desk?.deck === "string" ? bundle.desk.deck : "");
  return { headline, deck };
}

function resolveDataDatesLine(bundle: DeskBundle): string {
  return (
    bundle.data_dates_line ??
    bundle.script?.data_dates_line ??
    (typeof bundle.desk?.data_dates_line === "string" ? bundle.desk.data_dates_line : "")
  ).trim();
}

function resolveSources(bundle: DeskBundle): { name: string; as_of?: string }[] {
  const raw = bundle.sources ?? bundle.desk?.sources;
  if (!Array.isArray(raw)) return [];
  return raw
    .filter((s): s is Record<string, unknown> => Boolean(s && typeof s === "object" && typeof s.name === "string"))
    .map((s) => ({
      name: String(s.name),
      as_of: typeof s.as_of === "string" ? s.as_of : undefined,
    }));
}

function resolveCitedValues(bundle: DeskBundle): Record<string, unknown>[] {
  const raw = bundle.cited_values ?? bundle.desk?.cited_values;
  return Array.isArray(raw) ? (raw as Record<string, unknown>[]) : [];
}

function formatSignoffUrl(bundle: DeskBundle): string {
  const deskId = bundle.desk_id ?? bundle.script?.desk_id ?? "liquidity";
  const week = bundle.week;
  const raw = bundle.script?.disclosure?.signoff_url?.trim();
  const base = raw ? raw.replace(/^https?:\/\//, "").replace(/\/+$/, "") : "weekly-market-dashboard.vercel.app";
  if (base.endsWith(".html")) return base;
  return `${base}/${week}/${deskId}.html`;
}

const PaperGrainOverlay: React.FC = () => (
  <div
    aria-hidden
    style={{
      position: "absolute",
      inset: 0,
      backgroundImage: `url(${staticFile("grain/paper_grain.png")})`,
      backgroundRepeat: "repeat",
      backgroundSize: "512px 512px",
      opacity: 0.025,
      mixBlendMode: "multiply",
      pointerEvents: "none",
      zIndex: 50,
    }}
  />
);

const EditorialMasthead: React.FC<{
  deskLabel: string;
  week: string;
  chapter?: string;
  sourceFootnote?: string;
  flags?: string[];
  onDark?: boolean;
}> = ({ deskLabel, week, chapter, sourceFootnote, flags = [], onDark = false }) => {
  const primary = onDark ? EDITORIAL_THEME.coldText : EDITORIAL_THEME.ink;
  const muted = onDark ? EDITORIAL_THEME.coldMuted : EDITORIAL_THEME.muted;
  const accent = onDark ? EDITORIAL_THEME.coldAccent : EDITORIAL_THEME.accent;
  const rule = onDark ? "rgba(250, 250, 248, 0.24)" : EDITORIAL_THEME.rule;

  return (
    <div
      style={{
        position: "absolute",
        top: EDITORIAL_THEME.topMargin,
        left: EDITORIAL_THEME.sideMargin,
        right: EDITORIAL_THEME.sideMargin,
        display: "flex",
        alignItems: "center",
        justifyContent: "space-between",
        gap: 24,
        paddingBottom: 14,
        borderBottom: `1px solid ${rule}`,
        zIndex: 10,
      }}
    >
      <div style={{ display: "flex", alignItems: "center", gap: 14, minWidth: 0, whiteSpace: "nowrap" }}>
        <span
          style={{
            fontFamily: EDITORIAL_THEME.sansFont,
            fontSize: EDITORIAL_THEME.kickerFont,
            fontWeight: 700,
            letterSpacing: "0.14em",
            textTransform: "uppercase",
            color: accent,
          }}
        >
          {deskLabel}
        </span>
        <span style={{ color: muted, fontSize: 18 }}>·</span>
        <span
          style={{
            fontFamily: EDITORIAL_THEME.sansFont,
            fontSize: EDITORIAL_THEME.metaFont,
            fontWeight: 700,
            color: primary,
            fontVariantNumeric: "tabular-nums",
          }}
        >
          {week}
        </span>
        {chapter ? (
          <>
            <span style={{ color: muted, fontSize: 18 }}>—</span>
            <span
              style={{
                fontFamily: EDITORIAL_THEME.serifFont,
                fontSize: 19,
                fontStyle: "italic",
                fontWeight: 400,
                color: muted,
                overflow: "hidden",
                textOverflow: "ellipsis",
              }}
            >
              {chapter}
            </span>
          </>
        ) : null}
      </div>

      <div
        style={{
          display: "flex",
          alignItems: "center",
          gap: 10,
          maxWidth: 780,
          whiteSpace: "nowrap",
          overflow: "hidden",
        }}
      >
        {flags.map((f) => {
          const isP = f === "P";
          const isS = f === "S";
          const color = onDark
            ? EDITORIAL_THEME.coldText
            : isP
              ? EDITORIAL_THEME.muted
              : isS
                ? EDITORIAL_THEME.deviation
                : EDITORIAL_THEME.accent;
          return (
            <span
              key={f}
              style={{
                flexShrink: 0,
                fontFamily: EDITORIAL_THEME.sansFont,
                fontSize: 14,
                fontWeight: 700,
                letterSpacing: "0.06em",
                textTransform: "uppercase",
                padding: "2px 8px",
                borderRadius: 3,
                color,
                border: `1px solid ${color}`,
              }}
            >
              {isP ? "P·prelim" : isS ? "S·stale" : "inv. quote"}
            </span>
          );
        })}
        {sourceFootnote ? (
          <span
            style={{
              fontFamily: EDITORIAL_THEME.sansFont,
              fontSize: 16,
              fontWeight: 400,
              color: muted,
              overflow: "hidden",
              textOverflow: "ellipsis",
              minWidth: 0,
            }}
          >
            {sourceFootnote}
          </span>
        ) : null}
      </div>
    </div>
  );
};

const ChapterBreakCard: React.FC<{
  deskLabel: string;
  chapterLabel: string;
  chapterTitle: string;
  durationFrames?: number;
}> = ({ deskLabel, chapterLabel, chapterTitle, durationFrames = CHAPTER_BREAK_FRAMES }) => {
  const frame = useCurrentFrame();
  const safeDur = Math.round(durationFrames);
  if (safeDur < MIN_CHAPTER_BREAK_FRAMES || frame >= safeDur) return null;
  const fadeIn = Math.max(1, Math.min(8, Math.floor((safeDur - 1) / 3)));
  const fadeOut = Math.min(
    safeDur - 1,
    Math.max(fadeIn + 1, safeDur - Math.min(10, Math.floor(safeDur / 3))),
  );
  const opacity = interpolate(
    frame,
    [0, fadeIn, fadeOut, safeDur],
    [0, 1, 1, 0],
    { extrapolateLeft: "clamp", extrapolateRight: "clamp" },
  );
  const shiftY = interpolate(frame, [0, Math.min(14, safeDur - 1)], [12, 0], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.out(Easing.cubic),
  });

  return (
    <AbsoluteFill
      style={{
        backgroundColor: EDITORIAL_THEME.paper,
        display: "flex",
        flexDirection: "column",
        alignItems: "center",
        justifyContent: "center",
        opacity,
        zIndex: 30,
      }}
    >
      <div
        style={{
          transform: `translateY(${shiftY}px)`,
          display: "flex",
          flexDirection: "column",
          alignItems: "center",
          textAlign: "center",
          maxWidth: 1180,
          padding: "0 96px",
        }}
      >
        <div
          style={{
            width: 56,
            height: 3,
            backgroundColor: EDITORIAL_THEME.accent,
            marginBottom: 28,
          }}
        />
        <div
          style={{
            fontFamily: EDITORIAL_THEME.sansFont,
            fontSize: 18,
            fontWeight: 700,
            letterSpacing: "0.18em",
            textTransform: "uppercase",
            color: EDITORIAL_THEME.muted,
            marginBottom: 18,
          }}
        >
          {`${deskLabel} · ${chapterLabel}`}
        </div>
        <div
          style={{
            fontFamily: EDITORIAL_THEME.displayFont,
            fontSize: EDITORIAL_THEME.chapterFont,
            fontWeight: 700,
            lineHeight: 1.12,
            letterSpacing: "-0.015em",
            color: EDITORIAL_THEME.ink,
          }}
        >
          {chapterTitle}
        </div>
        <div
          style={{
            width: 240,
            height: 1,
            backgroundColor: EDITORIAL_THEME.rule,
            marginTop: 36,
          }}
        />
      </div>
    </AbsoluteFill>
  );
};

const HeroStatCallout: React.FC<{
  hero: HeroFigure;
  cueFrame: number;
  compact?: boolean;
  onDark?: boolean;
}> = ({ hero, cueFrame, compact = false, onDark = false }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const sp = Math.max(
    0,
    Math.min(
      1,
      spring({
        frame: Math.max(0, frame - cueFrame),
        fps,
        config: { damping: 26, stiffness: 90, overshootClamping: true },
      }),
    ),
  );
  const shown = frame >= cueFrame ? sp : 0;

  if (compact) {
    return (
      <div
        style={{
          opacity: shown,
          transform: `translateY(${(1 - shown) * 14}px)`,
          backgroundColor: EDITORIAL_THEME.surface,
          borderLeft: `3px solid ${EDITORIAL_THEME.accent}`,
          padding: "14px 22px",
          display: "inline-flex",
          flexDirection: "column",
          gap: 4,
          maxWidth: 360,
        }}
      >
        <div
          style={{
            fontFamily: EDITORIAL_THEME.serifFont,
            fontSize: 42,
            fontWeight: 700,
            lineHeight: 1.12,
            color: EDITORIAL_THEME.ink,
            fontVariantNumeric: "tabular-nums",
          }}
        >
          {hero.value}
        </div>
        <div
          style={{
            fontFamily: EDITORIAL_THEME.sansFont,
            fontSize: 16,
            fontWeight: 700,
            color: EDITORIAL_THEME.muted,
            lineHeight: 1.3,
          }}
        >
          {hero.label}
        </div>
      </div>
    );
  }

  return (
    <div
      style={{
        opacity: shown,
        transform: `translateY(${(1 - shown) * 20}px)`,
        display: "flex",
        flexDirection: "column",
        gap: 10,
      }}
    >
      <div
        style={{
          fontFamily: EDITORIAL_THEME.displayFont,
          fontSize: EDITORIAL_THEME.heroNumFont,
          fontWeight: 700,
          lineHeight: 1.0,
          letterSpacing: "-0.02em",
          color: onDark ? EDITORIAL_THEME.coldText : EDITORIAL_THEME.ink,
          fontVariantNumeric: "tabular-nums",
        }}
      >
        {hero.value}
      </div>
      <div
        style={{
          fontFamily: EDITORIAL_THEME.sansFont,
          fontSize: 22,
          fontWeight: 700,
          letterSpacing: "0.04em",
          textTransform: "uppercase",
          color: onDark ? EDITORIAL_THEME.coldAccent : EDITORIAL_THEME.accent,
        }}
      >
        {hero.label}
      </div>
    </div>
  );
};

const TakeawayFooter: React.FC<{ text: string; onDark?: boolean }> = ({ text, onDark = false }) => {
  if (!text.trim()) return null;
  return (
    <div
      style={{
        position: "absolute",
        bottom: EDITORIAL_THEME.bottomMargin,
        left: EDITORIAL_THEME.sideMargin,
        right: EDITORIAL_THEME.sideMargin,
        borderTop: `1px solid ${onDark ? "rgba(250,250,248,0.24)" : EDITORIAL_THEME.rule}`,
        paddingTop: 18,
        display: "flex",
        alignItems: "baseline",
        gap: 16,
        zIndex: 10,
      }}
    >
      <span
        style={{
          flexShrink: 0,
          width: 28,
          height: 2,
          backgroundColor: onDark ? EDITORIAL_THEME.coldAccent : EDITORIAL_THEME.accent,
          display: "inline-block",
          transform: "translateY(-6px)",
        }}
      />
      <p
        style={{
          margin: 0,
          fontFamily: EDITORIAL_THEME.serifFont,
          fontSize: EDITORIAL_THEME.takeawayFont,
          fontWeight: 400,
          lineHeight: 1.32,
          color: onDark ? EDITORIAL_THEME.coldText : EDITORIAL_THEME.ink,
          maxWidth: 1600,
        }}
      >
        {text}
      </p>
    </div>
  );
};

// ---------------- Parameterized FT/Economist Liquidity Charts ----------------

const ChartShell: React.FC<{
  title: string;
  subtitle?: string;
  hero?: HeroFigure | null;
  heroCueFrame?: number;
  children: React.ReactNode;
}> = ({ title, subtitle, hero, heroCueFrame = 12, children }) => (
  <div style={{ width: "100%", display: "flex", flexDirection: "column", gap: 12 }}>
    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-end", gap: 32 }}>
      <div style={{ minWidth: 0 }}>
        <div
          style={{
            fontFamily: EDITORIAL_THEME.serifFont,
            fontSize: EDITORIAL_THEME.chartTitleFont,
            fontWeight: 700,
            color: EDITORIAL_THEME.ink,
            lineHeight: 1.22,
          }}
        >
          {title}
        </div>
        {subtitle ? (
          <div
            style={{
              marginTop: 6,
              fontFamily: EDITORIAL_THEME.sansFont,
              fontSize: 19,
              fontWeight: 400,
              color: EDITORIAL_THEME.muted,
            }}
          >
            {subtitle}
          </div>
        ) : null}
      </div>
      {hero ? <HeroStatCallout hero={hero} cueFrame={heroCueFrame} compact /> : null}
    </div>
    <div>{children}</div>
  </div>
);

function parseSeries(
  raw: unknown,
  valueField = "values",
): { dates: string[]; values: (number | null)[]; turns: (string | null)[] } {
  if (!raw || typeof raw !== "object") return { dates: [], values: [], turns: [] };
  const rec = raw as Record<string, unknown>;
  const dates = Array.isArray(rec.dates) ? rec.dates.map(String) : [];
  const rawVals = Array.isArray(rec[valueField]) ? (rec[valueField] as unknown[]) : [];
  const values = rawVals.map((v) =>
    typeof v === "number" && Number.isFinite(v) ? v : null,
  );
  const rawTurns = Array.isArray(rec.turns) ? (rec.turns as unknown[]) : [];
  const turns = dates.map((_, i) =>
    typeof rawTurns[i] === "string" && String(rawTurns[i]).trim() ? String(rawTurns[i]) : null,
  );
  return { dates, values, turns };
}

const DeskLiquidityChart: React.FC<{
  chartKey: DeskChartKey;
  bundle: DeskBundle;
  hero?: HeroFigure | null;
  heroCueFrame?: number;
  startDelayFrames?: number;
}> = ({ chartKey, bundle, hero, heroCueFrame = 12, startDelayFrames = 0 }) => {
  const frame = useCurrentFrame();
  const localFrame = Math.max(0, frame - startDelayFrames);
  const drawProg = interpolate(localFrame, [0, 38], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.out(Easing.cubic),
  });

  const W = 1728;
  const H = 560;
  const padL = 92;
  const padR = 160;
  const padT = 36;
  const padB = 58;

  const liqSeries = (bundle.liquidity?.series ?? {}) as Record<string, unknown>;
  const signals = Array.isArray(bundle.liquidity?.signals)
    ? (bundle.liquidity?.signals as Record<string, unknown>[])
    : [];

  if (chartKey === "sofr_iorb") {
    const { dates, values, turns } = parseSeries(liqSeries.sofr_iorb);
    const pts = values
      .map((v, i) => (v !== null ? { i, v, d: dates[i] ?? "", turn: turns[i] } : null))
      .filter((x): x is { i: number; v: number; d: string; turn: string | null } => x !== null);
    if (pts.length < 2) {
      return <ChartEmpty title="SOFR − IORB Spread (bp)" />;
    }
    const maxIdx = pts[pts.length - 1].i;
    const minIdx = pts[0].i;
    const x = scaleLinear().domain([minIdx, maxIdx]).range([padL, W - padR]);
    const lo = Math.min(-2, 0, ...pts.map((p) => p.v));
    const hi = Math.max(7, 5, ...pts.map((p) => p.v));
    const y = scaleLinear().domain([lo - 1, hi + 1.5]).range([H - padB, padT]);
    const lineGen = d3Line<{ i: number; v: number }>()
      .x((p) => x(p.i))
      .y((p) => y(p.v))
      .curve(curveMonotoneX);
    const last = pts[pts.length - 1];
    const sig0 = signals.find((s) => String(s.name ?? "").includes("SOFR")) ?? signals[0];
    const scoredBp = typeof sig0?.scored_bp === "number" ? sig0.scored_bp : null;

    return (
      <ChartShell
        title="SOFR minus IORB Floor (bp)"
        subtitle={
          scoredBp !== null
            ? `5-day ex-turn median ${scoredBp >= 0 ? "+" : ""}${scoredBp.toFixed(1)} bp · latest ${last.v >= 0 ? "+" : ""}${last.v.toFixed(1)} bp on ${last.d}`
            : `Latest ${last.v >= 0 ? "+" : ""}${last.v.toFixed(1)} bp on ${last.d}`
        }
        hero={hero}
        heroCueFrame={heroCueFrame}
      >
        <svg width={W} height={H} viewBox={`0 0 ${W} ${H}`} style={{ maxWidth: "100%", height: "auto" }}>
          {y.ticks(5).map((t) => (
            <g key={t}>
              <line x1={padL} x2={W - padR} y1={y(t)} y2={y(t)} stroke={EDITORIAL_THEME.rule} strokeWidth={1} />
              <text x={padL - 14} y={y(t) + 7} textAnchor="end" fill={EDITORIAL_THEME.muted} fontFamily={EDITORIAL_THEME.sansFont} fontSize={20} fontWeight={700} style={{ fontVariantNumeric: "tabular-nums" }}>
                {t > 0 ? `+${t}` : `${t}`}
              </text>
            </g>
          ))}
          {/* Reference regime lines with non-color dash encoding */}
          <line x1={padL} x2={W - padR} y1={y(5)} y2={y(5)} stroke={EDITORIAL_THEME.deviation} strokeWidth={2} strokeDasharray="10 6" />
          <text x={padL + 10} y={y(5) - 10} fill={EDITORIAL_THEME.deviation} fontFamily={EDITORIAL_THEME.sansFont} fontSize={17} fontWeight={700}>
            +5 bp stress threshold
          </text>
          <line x1={padL} x2={W - padR} y1={y(0)} y2={y(0)} stroke={EDITORIAL_THEME.accent} strokeWidth={2} strokeDasharray="4 4" />
          <text x={padL + 10} y={y(0) + 22} fill={EDITORIAL_THEME.accent} fontFamily={EDITORIAL_THEME.sansFont} fontSize={17} fontWeight={700}>
            0 bp ample floor
          </text>
          <path d={lineGen(pts) ?? ""} fill="none" stroke={EDITORIAL_THEME.accent} strokeWidth={4} pathLength={1} strokeDasharray="1" strokeDashoffset={1 - drawProg} />
          {/* Hollow diamond markers on turn dates */}
          {pts.filter((p) => p.turn).map((p) => (
            <rect
              key={`turn-${p.d}`}
              x={x(p.i) - 6}
              y={y(p.v) - 6}
              width={12}
              height={12}
              transform={`rotate(45 ${x(p.i)} ${y(p.v)})`}
              fill={EDITORIAL_THEME.paper}
              stroke={EDITORIAL_THEME.muted}
              strokeWidth={2.5}
              opacity={drawProg}
            />
          ))}
          {drawProg > 0.8 ? (
            <g>
              <circle cx={x(last.i)} cy={y(last.v)} r={8} fill={EDITORIAL_THEME.accent} />
              <text x={x(last.i) + 16} y={y(last.v) + 8} fill={EDITORIAL_THEME.ink} fontFamily={EDITORIAL_THEME.serifFont} fontSize={24} fontWeight={700} style={{ fontVariantNumeric: "tabular-nums" }}>
                {last.v >= 0 ? "+" : ""}{last.v.toFixed(1)} bp
              </text>
            </g>
          ) : null}
          <text x={padL} y={H - 16} fill={EDITORIAL_THEME.muted} fontFamily={EDITORIAL_THEME.sansFont} fontSize={19} fontWeight={700}>{pts[0].d}</text>
          <text x={W - padR} y={H - 16} textAnchor="end" fill={EDITORIAL_THEME.muted} fontFamily={EDITORIAL_THEME.sansFont} fontSize={19} fontWeight={700}>{last.d}</text>
        </svg>
      </ChartShell>
    );
  }

  if (chartKey === "reserves_gdp") {
    const { dates, values } = parseSeries(liqSeries.reserves_gdp);
    const pts = values
      .map((v, i) => (v !== null ? { i, v, d: dates[i] ?? "" } : null))
      .filter((x): x is { i: number; v: number; d: string } => x !== null);
    if (pts.length < 2) {
      return <ChartEmpty title="Bank Reserves / Nominal GDP (%)" />;
    }
    const x = scaleLinear().domain([pts[0].i, pts[pts.length - 1].i]).range([padL, W - padR]);
    const lo = Math.min(7.4, ...pts.map((p) => p.v));
    const hi = Math.max(10.6, ...pts.map((p) => p.v));
    const y = scaleLinear().domain([lo - 0.25, hi + 0.35]).range([H - padB, padT]);
    const lineGen = d3Line<{ i: number; v: number }>()
      .x((p) => x(p.i))
      .y((p) => y(p.v))
      .curve(curveMonotoneX);
    const last = pts[pts.length - 1];
    const recent3 = pts.slice(-3);

    return (
      <ChartShell
        title="Bank Reserves / Nominal GDP (%)"
        subtitle={
          recent3.length === 3
            ? `Recent H.4.1 uptick: ${recent3.map((p) => `${p.v.toFixed(2)}%`).join(" → ")} · Q3 2026 GDP stamped 2026-07-01`
            : `Latest ${last.v.toFixed(2)}% (${last.d})`
        }
        hero={hero}
        heroCueFrame={heroCueFrame}
      >
        <svg width={W} height={H} viewBox={`0 0 ${W} ${H}`} style={{ maxWidth: "100%", height: "auto" }}>
          {/* Transitional 8–10% band */}
          <rect x={padL} y={y(10)} width={W - padL - padR} height={y(8) - y(10)} fill="rgba(92,97,102,0.06)" />
          {y.ticks(5).map((t) => (
            <g key={t}>
              <line x1={padL} x2={W - padR} y1={y(t)} y2={y(t)} stroke={EDITORIAL_THEME.rule} strokeWidth={1} />
              <text x={padL - 14} y={y(t) + 7} textAnchor="end" fill={EDITORIAL_THEME.muted} fontFamily={EDITORIAL_THEME.sansFont} fontSize={20} fontWeight={700} style={{ fontVariantNumeric: "tabular-nums" }}>
                {t.toFixed(1)}%
              </text>
            </g>
          ))}
          <line x1={padL} x2={W - padR} y1={y(10)} y2={y(10)} stroke={EDITORIAL_THEME.accent} strokeWidth={2} strokeDasharray="4 5" />
          <text x={padL + 10} y={y(10) - 10} fill={EDITORIAL_THEME.accent} fontFamily={EDITORIAL_THEME.sansFont} fontSize={17} fontWeight={700}>
            10% ample threshold
          </text>
          <line x1={padL} x2={W - padR} y1={y(8)} y2={y(8)} stroke={EDITORIAL_THEME.deviation} strokeWidth={2} strokeDasharray="10 6" />
          <text x={padL + 10} y={y(8) + 22} fill={EDITORIAL_THEME.deviation} fontFamily={EDITORIAL_THEME.sansFont} fontSize={17} fontWeight={700}>
            8% scarce threshold (LCLoR watch)
          </text>
          <path d={lineGen(pts) ?? ""} fill="none" stroke={EDITORIAL_THEME.accent} strokeWidth={4.2} pathLength={1} strokeDasharray="1" strokeDashoffset={1 - drawProg} />
          {drawProg > 0.8 ? (
            <g>
              <circle cx={x(last.i)} cy={y(last.v)} r={8.5} fill={EDITORIAL_THEME.accent} />
              <text x={x(last.i) + 16} y={y(last.v) + 8} fill={EDITORIAL_THEME.ink} fontFamily={EDITORIAL_THEME.serifFont} fontSize={24} fontWeight={700} style={{ fontVariantNumeric: "tabular-nums" }}>
                {last.v.toFixed(2)}%
              </text>
            </g>
          ) : null}
          <text x={padL} y={H - 16} fill={EDITORIAL_THEME.muted} fontFamily={EDITORIAL_THEME.sansFont} fontSize={19} fontWeight={700}>{pts[0].d}</text>
          <text x={W - padR} y={H - 16} textAnchor="end" fill={EDITORIAL_THEME.muted} fontFamily={EDITORIAL_THEME.sansFont} fontSize={19} fontWeight={700}>{last.d}</text>
        </svg>
      </ChartShell>
    );
  }

  if (chartKey === "srf") {
    const rawSrf = (liqSeries.srf ?? {}) as Record<string, unknown>;
    const { dates, values, turns } = parseSeries(rawSrf, "accepted_b");
    const offeringRate = typeof rawSrf.latest_offering_rate === "number" ? rawSrf.latest_offering_rate : null;
    // Focus on trailing 32 sessions (or all available if shorter) so Dec 18 $1.00B and Nov 27–Dec 1 spikes read clearly.
    const startIdx = Math.max(0, dates.length - 32);
    const slice = dates.slice(startIdx).map((d, k) => ({
      d,
      v: values[startIdx + k] ?? 0,
      turn: turns[startIdx + k],
    }));
    if (slice.length === 0) {
      return <ChartEmpty title="Standing Repo Facility (SRF) Take-Up ($B)" />;
    }
    const maxV = Math.max(5, ...slice.map((p) => p.v)) * 1.16;
    const y = scaleLinear().domain([0, maxV]).range([H - padB, padT]);
    const slot = (W - padL - padR) / slice.length;
    const bw = Math.max(12, slot * 0.68);
    const last = slice[slice.length - 1];

    return (
      <ChartShell
        title="Standing Repo Facility (SRF) Accepted ($B)"
        subtitle={
          offeringRate !== null
            ? `Solid rust = ex-turn ≥$1B · Hatched dashed = turn date · Latest offering rate ${offeringRate.toFixed(2)}% (${last.d})`
            : `Solid rust = ex-turn ≥$1B · Hatched dashed = turn date · Latest ${last.d}`
        }
        hero={hero}
        heroCueFrame={heroCueFrame}
      >
        <svg width={W} height={H} viewBox={`0 0 ${W} ${H}`} style={{ maxWidth: "100%", height: "auto" }}>
          <defs>
            <pattern id="srf_turn_hatch" width="8" height="8" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
              <line x1="0" y1="0" x2="0" y2="8" stroke={EDITORIAL_THEME.muted} strokeWidth="2" opacity="0.55" />
            </pattern>
          </defs>
          {y.ticks(5).map((t) => (
            <g key={t}>
              <line x1={padL} x2={W - padR} y1={y(t)} y2={y(t)} stroke={EDITORIAL_THEME.rule} strokeWidth={1} />
              <text x={padL - 14} y={y(t) + 7} textAnchor="end" fill={EDITORIAL_THEME.muted} fontFamily={EDITORIAL_THEME.sansFont} fontSize={20} fontWeight={700} style={{ fontVariantNumeric: "tabular-nums" }}>
                ${t.toFixed(0)}B
              </text>
            </g>
          ))}
          {/* $1B ex-turn trigger threshold */}
          <line x1={padL} x2={W - padR} y1={y(1)} y2={y(1)} stroke={EDITORIAL_THEME.muted} strokeWidth={1.8} strokeDasharray="6 6" />
          <text x={W - padR + 12} y={y(1) + 6} fill={EDITORIAL_THEME.muted} fontFamily={EDITORIAL_THEME.sansFont} fontSize={16} fontWeight={700}>
            $1B trigger
          </text>
          {slice.map((p, idx) => {
            const xBar = padL + idx * slot + (slot - bw) / 2;
            const fullH = Math.max(0, y(0) - y(p.v));
            const h = fullH * drawProg;
            const isTurn = Boolean(p.turn);
            const barColor = p.v >= 1 ? EDITORIAL_THEME.deviation : EDITORIAL_THEME.accent;
            const showLbl = p.v >= 0.8 && drawProg > 0.72;
            return (
              <g key={`${p.d}-${idx}`}>
                {h > 0.5 ? (
                  <rect
                    x={xBar}
                    y={y(0) - h}
                    width={bw}
                    height={h}
                    rx={2}
                    fill={isTurn ? "url(#srf_turn_hatch)" : barColor}
                    stroke={isTurn ? EDITORIAL_THEME.muted : barColor}
                    strokeWidth={isTurn ? 2 : 0}
                    strokeDasharray={isTurn ? "4 3" : undefined}
                  />
                ) : (
                  <rect x={xBar} y={y(0) - 2} width={bw} height={2} fill={EDITORIAL_THEME.rule} />
                )}
                {showLbl ? (
                  <text
                    x={xBar + bw / 2}
                    y={y(0) - h - 10}
                    textAnchor="middle"
                    fill={EDITORIAL_THEME.ink}
                    fontFamily={EDITORIAL_THEME.sansFont}
                    fontSize={16}
                    fontWeight={700}
                    style={{ fontVariantNumeric: "tabular-nums" }}
                  >
                    {p.v >= 10 ? (Math.round(p.v * 10 + 1e-6) / 10).toFixed(1) : p.v.toFixed(2)}
                  </text>
                ) : null}
              </g>
            );
          })}
          <text x={padL} y={H - 16} fill={EDITORIAL_THEME.muted} fontFamily={EDITORIAL_THEME.sansFont} fontSize={19} fontWeight={700}>{slice[0].d}</text>
          <text x={W - padR} y={H - 16} textAnchor="end" fill={EDITORIAL_THEME.muted} fontFamily={EDITORIAL_THEME.sansFont} fontSize={19} fontWeight={700}>{last.d}</text>
        </svg>
      </ChartShell>
    );
  }

  if (chartKey === "net_liquidity") {
    const { dates, values } = parseSeries(liqSeries.net_liquidity);
    const pts = values
      .map((v, i) => (v !== null ? { i, v, d: dates[i] ?? "" } : null))
      .filter((x): x is { i: number; v: number; d: string } => x !== null);
    if (pts.length < 2) {
      return <ChartEmpty title="Fed Net Liquidity ($T)" />;
    }
    const x = scaleLinear().domain([pts[0].i, pts[pts.length - 1].i]).range([padL, W - padR]);
    const lo = Math.min(...pts.map((p) => p.v));
    const hi = Math.max(...pts.map((p) => p.v));
    const span = Math.max(0.15, hi - lo);
    const y = scaleLinear().domain([lo - span * 0.16, hi + span * 0.18]).range([H - padB, padT]);
    const lineGen = d3Line<{ i: number; v: number }>()
      .x((p) => x(p.i))
      .y((p) => y(p.v))
      .curve(curveMonotoneX);
    const last = pts[pts.length - 1];
    const prev = pts[pts.length - 2];
    const wowB = (last.v - prev.v) * 1000;

    return (
      <ChartShell
        title="Fed Net Liquidity ($T)"
        subtitle={`WALCL − TGA − ON RRP · Latest $${last.v.toFixed(3)}T (${last.d}) · WoW ${wowB >= 0 ? "+" : "−"}$${Math.abs(wowB).toFixed(0)}B`}
        hero={hero}
        heroCueFrame={heroCueFrame}
      >
        <svg width={W} height={H} viewBox={`0 0 ${W} ${H}`} style={{ maxWidth: "100%", height: "auto" }}>
          {y.ticks(5).map((t) => (
            <g key={t}>
              <line x1={padL} x2={W - padR} y1={y(t)} y2={y(t)} stroke={EDITORIAL_THEME.rule} strokeWidth={1} />
              <text x={padL - 14} y={y(t) + 7} textAnchor="end" fill={EDITORIAL_THEME.muted} fontFamily={EDITORIAL_THEME.sansFont} fontSize={20} fontWeight={700} style={{ fontVariantNumeric: "tabular-nums" }}>
                ${t.toFixed(2)}T
              </text>
            </g>
          ))}
          <path d={lineGen(pts) ?? ""} fill="none" stroke={EDITORIAL_THEME.accent} strokeWidth={4.2} pathLength={1} strokeDasharray="1" strokeDashoffset={1 - drawProg} />
          {drawProg > 0.8 ? (
            <g>
              <circle cx={x(last.i)} cy={y(last.v)} r={8.5} fill={EDITORIAL_THEME.accent} />
              <text x={x(last.i) + 16} y={y(last.v) + 8} fill={EDITORIAL_THEME.ink} fontFamily={EDITORIAL_THEME.serifFont} fontSize={24} fontWeight={700} style={{ fontVariantNumeric: "tabular-nums" }}>
                ${last.v.toFixed(2)}T
              </text>
            </g>
          ) : null}
          <text x={padL} y={H - 16} fill={EDITORIAL_THEME.muted} fontFamily={EDITORIAL_THEME.sansFont} fontSize={19} fontWeight={700}>{pts[0].d}</text>
          <text x={W - padR} y={H - 16} textAnchor="end" fill={EDITORIAL_THEME.muted} fontFamily={EDITORIAL_THEME.sansFont} fontSize={19} fontWeight={700}>{last.d}</text>
        </svg>
      </ChartShell>
    );
  }

  // `curve` — Treasury yield curve snapshot (with fallback to 2s10s spread history)
  const curveObj = (bundle.curve ?? {}) as {
    labels?: string[];
    series?: Record<string, (number | null)[]>;
  };
  const labels = Array.isArray(curveObj.labels) ? curveObj.labels : [];
  const curveSeries = curveObj.series ?? {};
  const cr = (bundle.liquidity?.curve_regime ?? {}) as Record<string, unknown>;
  const nowArr = Array.isArray(curveSeries.Now) ? curveSeries.Now : [];

  if (labels.length >= 2 && nowArr.length === labels.length) {
    const plotSeries = [
      { key: "Now", color: EDITORIAL_THEME.accent, width: 4.2, dash: undefined },
      { key: "1M ago", color: EDITORIAL_THEME.muted, width: 2.4, dash: "8 6" },
      { key: "1Y ago", color: EDITORIAL_THEME.ink, width: 2.2, dash: "2 6" },
    ].filter((s) => Array.isArray(curveSeries[s.key]) && curveSeries[s.key].length === labels.length);
    const allNums = plotSeries.flatMap((s) =>
      (curveSeries[s.key] ?? []).filter((v): v is number => typeof v === "number" && Number.isFinite(v)),
    );
    const lo = Math.min(...allNums);
    const hi = Math.max(...allNums);
    const x = scaleLinear().domain([0, labels.length - 1]).range([padL, W - padR]);
    const y = scaleLinear().domain([lo - 0.25, hi + 0.25]).range([H - padB, padT]);
    const lineGen = d3Line<{ i: number; v: number }>()
      .x((p) => x(p.i))
      .y((p) => y(p.v))
      .curve(curveMonotoneX);

    const spreadStr =
      typeof cr.spread_bp === "number" ? `2s10s ${cr.spread_bp.toFixed(0)} bp` : "US Treasury Yield Curve";
    const d3mStr =
      typeof cr.d3m_bp === "number" ? ` · Δ3M ${cr.d3m_bp >= 0 ? "+" : "−"}${Math.abs(cr.d3m_bp).toFixed(0)} bp` : "";

    return (
      <ChartShell
        title="US Treasury Yield Curve (%)"
        subtitle={`${spreadStr}${d3mStr} (${String(cr.label ?? "Term structure")}) · ${String(cr.asof ?? bundle.asof)}`}
        hero={hero}
        heroCueFrame={heroCueFrame}
      >
        <svg width={W} height={H} viewBox={`0 0 ${W} ${H}`} style={{ maxWidth: "100%", height: "auto" }}>
          {y.ticks(5).map((t) => (
            <g key={t}>
              <line x1={padL} x2={W - padR} y1={y(t)} y2={y(t)} stroke={EDITORIAL_THEME.rule} strokeWidth={1} />
              <text x={padL - 14} y={y(t) + 7} textAnchor="end" fill={EDITORIAL_THEME.muted} fontFamily={EDITORIAL_THEME.sansFont} fontSize={20} fontWeight={700} style={{ fontVariantNumeric: "tabular-nums" }}>
                {t.toFixed(1)}%
              </text>
            </g>
          ))}
          {plotSeries.map((s) => {
            const pts = (curveSeries[s.key] ?? [])
              .map((v, i) => (typeof v === "number" && Number.isFinite(v) ? { i, v } : null))
              .filter((p): p is { i: number; v: number } => p !== null);
            const lastPt = pts[pts.length - 1];
            return (
              <g key={s.key}>
                <path
                  d={lineGen(pts) ?? ""}
                  fill="none"
                  stroke={s.color}
                  strokeWidth={s.width}
                  opacity={s.dash ? drawProg * 0.85 : 1}
                  {...(s.dash
                    ? { strokeDasharray: s.dash }
                    : { pathLength: 1, strokeDasharray: "1", strokeDashoffset: 1 - drawProg })}
                />
                {drawProg > 0.78 && lastPt ? (
                  <g>
                    {s.key === "Now" ? <circle cx={x(lastPt.i)} cy={y(lastPt.v)} r={7} fill={s.color} /> : null}
                    <text x={x(lastPt.i) + 14} y={y(lastPt.v) + 7} fill={s.color} fontFamily={EDITORIAL_THEME.sansFont} fontSize={19} fontWeight={700} style={{ fontVariantNumeric: "tabular-nums" }}>
                      {`${s.key} ${lastPt.v.toFixed(2)}%`}
                    </text>
                  </g>
                ) : null}
              </g>
            );
          })}
          {labels.map((lbl, i) => (
            <text key={lbl} x={x(i)} y={H - 16} textAnchor="middle" fill={EDITORIAL_THEME.muted} fontFamily={EDITORIAL_THEME.sansFont} fontSize={19} fontWeight={700}>
              {lbl}
            </text>
          ))}
        </svg>
      </ChartShell>
    );
  }

  // Fallback to 2s10s spread history inside `curve_regime.history`
  const hist = parseSeries(cr.history);
  const pts = hist.values
    .map((v, i) => (v !== null ? { i, v, d: hist.dates[i] ?? "" } : null))
    .filter((p): p is { i: number; v: number; d: string } => p !== null);
  if (pts.length < 2) {
    return <ChartEmpty title="Treasury 2s10s Curve (bp)" />;
  }
  const x = scaleLinear().domain([pts[0].i, pts[pts.length - 1].i]).range([padL, W - padR]);
  const lo = Math.min(0, ...pts.map((p) => p.v));
  const hi = Math.max(20, ...pts.map((p) => p.v));
  const y = scaleLinear().domain([lo - 6, hi + 8]).range([H - padB, padT]);
  const lineGen = d3Line<{ i: number; v: number }>()
    .x((p) => x(p.i))
    .y((p) => y(p.v))
    .curve(curveMonotoneX);
  const last = pts[pts.length - 1];

  return (
    <ChartShell title="2s10s Treasury Spread (bp)" subtitle={`${String(cr.label ?? "")} · ${last.d}`} hero={hero} heroCueFrame={heroCueFrame}>
      <svg width={W} height={H} viewBox={`0 0 ${W} ${H}`} style={{ maxWidth: "100%", height: "auto" }}>
        <line x1={padL} x2={W - padR} y1={y(0)} y2={y(0)} stroke={EDITORIAL_THEME.deviation} strokeWidth={1.8} strokeDasharray="6 6" />
        <path d={lineGen(pts) ?? ""} fill="none" stroke={EDITORIAL_THEME.accent} strokeWidth={4} pathLength={1} strokeDasharray="1" strokeDashoffset={1 - drawProg} />
        <text x={padL} y={H - 16} fill={EDITORIAL_THEME.muted} fontFamily={EDITORIAL_THEME.sansFont} fontSize={19} fontWeight={700}>{pts[0].d}</text>
        <text x={W - padR} y={H - 16} textAnchor="end" fill={EDITORIAL_THEME.muted} fontFamily={EDITORIAL_THEME.sansFont} fontSize={19} fontWeight={700}>{last.d}</text>
      </svg>
    </ChartShell>
  );
};

const ChartEmpty: React.FC<{ title: string }> = ({ title }) => (
  <div
    style={{
      width: "100%",
      height: 360,
      backgroundColor: EDITORIAL_THEME.surface,
      borderTop: `1px solid ${EDITORIAL_THEME.rule}`,
      borderBottom: `1px solid ${EDITORIAL_THEME.rule}`,
      display: "flex",
      flexDirection: "column",
      alignItems: "center",
      justifyContent: "center",
      gap: 10,
    }}
  >
    <div style={{ fontFamily: EDITORIAL_THEME.displayFont, fontSize: 30, fontWeight: 700, color: EDITORIAL_THEME.ink }}>{title}</div>
    <div style={{ fontFamily: EDITORIAL_THEME.sansFont, fontSize: 20, color: EDITORIAL_THEME.muted }}>
      Insufficient observations in bundle to plot this series.
    </div>
  </div>
);

// ---------------- Editorial End Slate (v3.2: clean full-width Sources + URL, zero dashed boxes) ----------------

export const EditorialEndSlate: React.FC<{ bundle: DeskBundle }> = ({ bundle }) => {
  const deskLabel = deskDisplayLabel(bundle);
  const fullUrl = formatSignoffUrl(bundle);
  const sources = resolveSources(bundle).slice(0, 6);
  const fallbackDates = resolveDataDatesLine(bundle) || `Frozen edition as of ${bundle.asof}`;

  return (
    <AbsoluteFill
      style={{
        backgroundColor: EDITORIAL_THEME.paper,
        padding: "96px 120px",
        display: "flex",
        flexDirection: "column",
        justifyContent: "center",
      }}
    >
      <div
        style={{
          width: "100%",
          maxWidth: 1280,
          display: "flex",
          flexDirection: "column",
        }}
      >
        <div
          style={{
            fontFamily: EDITORIAL_THEME.sansFont,
            fontSize: 18,
            fontWeight: 700,
            letterSpacing: "0.16em",
            textTransform: "uppercase",
            color: EDITORIAL_THEME.accent,
            marginBottom: 18,
          }}
        >
          {`${deskLabel} · ${bundle.week}`}
        </div>
        <div
          style={{
            width: 48,
            height: 2,
            backgroundColor: EDITORIAL_THEME.accent,
            marginBottom: 34,
          }}
        />
        <div
          style={{
            fontFamily: EDITORIAL_THEME.serifFont,
            fontSize: 48,
            fontWeight: 700,
            lineHeight: 1.24,
            letterSpacing: "-0.015em",
            color: EDITORIAL_THEME.ink,
          }}
        >
          {(() => {
            const slashIdx = fullUrl.indexOf("/");
            if (slashIdx <= 0) return fullUrl;
            return (
              <>
                <span>{fullUrl.slice(0, slashIdx)}</span>
                <br />
                <span style={{ color: EDITORIAL_THEME.accent }}>{fullUrl.slice(slashIdx)}</span>
              </>
            );
          })()}
        </div>
        <p
          style={{
            fontFamily: EDITORIAL_THEME.sansFont,
            fontSize: 22,
            fontWeight: 400,
            lineHeight: 1.48,
            color: EDITORIAL_THEME.muted,
            marginTop: 22,
            marginBottom: 0,
          }}
        >
          {`Full essay, diagram & reference tables · frozen ${bundle.asof}`}
        </p>

        <div
          style={{
            marginTop: 52,
            borderTop: `1px solid ${EDITORIAL_THEME.rule}`,
            paddingTop: 28,
          }}
        >
          <div
            style={{
              fontFamily: EDITORIAL_THEME.sansFont,
              fontSize: 14,
              fontWeight: 700,
              letterSpacing: "0.14em",
              textTransform: "uppercase",
              color: EDITORIAL_THEME.muted,
              marginBottom: 18,
            }}
          >
            Sources
          </div>
          {sources.length > 0 ? (
            <div
              style={{
                display: "grid",
                gridTemplateColumns: "repeat(2, minmax(0, 1fr))",
                columnGap: 64,
                rowGap: 16,
                fontFamily: EDITORIAL_THEME.sansFont,
                fontSize: 18,
                lineHeight: 1.42,
                color: EDITORIAL_THEME.ink,
              }}
            >
              {sources.map((s) => (
                <div key={s.name} style={{ minWidth: 0 }}>
                  <span>{s.name}</span>
                  {s.as_of ? <span style={{ color: EDITORIAL_THEME.muted }}>{` (${s.as_of})`}</span> : null}
                </div>
              ))}
            </div>
          ) : (
            <div
              style={{
                fontFamily: EDITORIAL_THEME.sansFont,
                fontSize: 18,
                color: EDITORIAL_THEME.muted,
              }}
            >
              {fallbackDates}
            </div>
          )}
        </div>

        <div
          style={{
            marginTop: 40,
            fontFamily: EDITORIAL_THEME.sansFont,
            fontSize: 15,
            fontWeight: 400,
            letterSpacing: "0.06em",
            color: EDITORIAL_THEME.muted,
          }}
        >
          {`Archive · ${bundle.week}`}
        </div>
      </div>
    </AbsoluteFill>
  );
};

const MutedFootnoteStrip: React.FC<{ text?: string; maxWidth?: number }> = ({ text, maxWidth }) => {
  const cleaned = text?.trim() ?? "";
  if (!cleaned) return null;
  return (
    <div
      style={{
        marginTop: 14,
        width: "100%",
        maxWidth,
        fontFamily: EDITORIAL_THEME.sansFont,
        fontSize: 16,
        fontWeight: 400,
        lineHeight: 1.38,
        color: EDITORIAL_THEME.muted,
        fontVariantNumeric: "tabular-nums",
        textAlign: "left",
      }}
    >
      {cleaned}
    </div>
  );
};

// ---------------- Beat Canvas ----------------

const DeskBeatCanvas: React.FC<{
  bundle: DeskBundle;
  win: BeatWindow;
  words: WordTiming[];
  availableVeo: Set<string>;
  veoDurations: Record<string, number>;
  skipSchematicEntrance?: boolean;
}> = ({ bundle, win, words, availableVeo, veoDurations, skipSchematicEntrance = false }) => {
  const { fps } = useVideoConfig();
  const beat = win.beat as unknown as DeskBeat;
  const deskLabel = deskDisplayLabel(bundle);
  const schematic = resolveDeskSchematic(bundle);
  const { headline, deck } = resolveThesis(bundle);
  const dataDatesLine = resolveDataDatesLine(bundle);
  const citedValues = resolveCitedValues(bundle);

  const isSlate =
    beat.visual_kind === "EditorialEndSlate" ||
    beat.visual_kind === "EndSlate" ||
    String(win.act).toLowerCase() === "slate";

  if (isSlate) {
    return <EditorialEndSlate bundle={bundle} />;
  }

  const hasLiveVeo = Boolean(win.veoTheme && availableVeo.has(win.veoTheme));
  const isColdOpen =
    hasLiveVeo ||
    beat.visual_kind === "VeoBackdrop" ||
    (beat.layout === "D" && Boolean(win.veoTheme));

  const heroCueFrame = beat.hero_figure
    ? resolveCueFrame(words, win.startS, win.endS, beat.hero_figure.cue_word, 0.15, fps)
    : 0;

  const hasAlignedWords = bundle.words.length > 0;
  const preRollFrames = win.chapterPreRollFrames ?? 0;
  const showChapterBreak =
    Boolean(beat.is_chapter_break) &&
    !isColdOpen &&
    win.durationFrames >= 104 &&
    (hasAlignedWords ? preRollFrames >= MIN_CHAPTER_BREAK_FRAMES : true);
  const chapterCardDur = hasAlignedWords ? preRollFrames : CHAPTER_BREAK_FRAMES;
  const contentDelay = showChapterBreak && preRollFrames > 0 ? preRollFrames : 0;
  const chapterLabel =
    String(win.act).toLowerCase() === "slate"
      ? "Close"
      : beat.chapter || `Section ${win.act}`;

  const renderFocalVisual = (): React.ReactNode => {
    // 1. Editorial Schematic beat
    if (beat.visual_kind === "EditorialSchematic" && schematic) {
      return (
        <div style={{ width: "100%", display: "flex", flexDirection: "column", alignItems: "center" }}>
          <EditorialSchematic
            schematic={schematic}
            words={words}
            beatStartS={win.startS}
            beatEndS={win.endS}
            activeStepId={beat.schematic_step ?? null}
            dataRoot={bundle as unknown as Record<string, unknown>}
            citedValues={citedValues}
            width={1680}
            height={beat.footnote?.trim() ? 592 : 620}
            startDelayFrames={contentDelay}
            skipEntranceFade={skipSchematicEntrance}
          />
          <MutedFootnoteStrip text={beat.footnote} maxWidth={1680} />
        </div>
      );
    }

    // 2. Parameterized single-focus liquidity chart beat
    if (beat.chart_key) {
      return (
        <div style={{ width: "100%", display: "flex", flexDirection: "column" }}>
          <DeskLiquidityChart
            chartKey={beat.chart_key}
            bundle={bundle}
            hero={beat.hero_figure}
            heroCueFrame={heroCueFrame}
            startDelayFrames={contentDelay}
          />
          <MutedFootnoteStrip text={beat.footnote} />
        </div>
      );
    }

    // 3. Dedicated Hero Figure / thesis beat on calm surface
    if (beat.hero_figure) {
      return (
        <div
          style={{
            width: "100%",
            maxWidth: 1440,
            display: "flex",
            flexDirection: "column",
            alignItems: "flex-start",
            gap: 28,
            padding: "48px 64px",
            backgroundColor: EDITORIAL_THEME.surface,
            borderTop: `3px solid ${EDITORIAL_THEME.accent}`,
            borderBottom: `1px solid ${EDITORIAL_THEME.rule}`,
          }}
        >
          <HeroStatCallout hero={beat.hero_figure} cueFrame={heroCueFrame} />
          {beat.turns[0]?.display_text ? (
            <p
              style={{
                margin: 0,
                fontFamily: EDITORIAL_THEME.serifFont,
                fontSize: 34,
                fontWeight: 400,
                lineHeight: 1.38,
                color: EDITORIAL_THEME.ink,
                maxWidth: 1180,
              }}
            >
              {beat.turns[0].display_text}
            </p>
          ) : null}
        </div>
      );
    }

    // 4. Clean editorial pull-quote / statement fallback
    const quoteText = beat.turns[0]?.display_text ?? beat.takeaway ?? headline;
    return (
      <div style={{ maxWidth: 1280, padding: "0 48px", textAlign: "left" }}>
        <div style={{ width: 56, height: 3, backgroundColor: EDITORIAL_THEME.accent, marginBottom: 32 }} />
        <p
          style={{
            margin: 0,
            fontFamily: EDITORIAL_THEME.displayFont,
            fontSize: 52,
            fontWeight: 400,
            lineHeight: 1.24,
            color: EDITORIAL_THEME.ink,
          }}
        >
          {quoteText}
        </p>
      </div>
    );
  };

  if (isColdOpen) {
    const clipFrames = win.veoTheme ? veoDurations[win.veoTheme] ?? 96 : 96;
    const coldScrim =
      "linear-gradient(125deg, rgba(30,32,34,0.90) 0%, rgba(36,42,38,0.72) 54%, rgba(30,32,34,0.88) 100%)";

    return (
      <VeoBackdrop
        srcFile={hasLiveVeo && win.veoTheme ? `veo/${win.veoTheme}.mp4` : undefined}
        clipFrames={clipFrames}
        beatDurationFrames={win.durationFrames}
        videoOpacity={0.62}
        baseBg={EDITORIAL_THEME.coldBg}
        scrimStyle={coldScrim}
      >
        {/* Calm dark charcoal-sage fallback gradient when clip is not yet staged */}
        {!hasLiveVeo ? (
          <div
            aria-hidden
            style={{
              position: "absolute",
              inset: 0,
              background:
                "radial-gradient(ellipse 68% 85% at 80% 18%, rgba(200,209,202,0.16) 0%, rgba(61,79,68,0.14) 40%, rgba(30,32,34,0) 72%), linear-gradient(160deg, #1E2022 0%, #272D2A 52%, #181A1C 100%)",
            }}
          />
        ) : null}

        <EditorialMasthead
          deskLabel={deskLabel}
          week={bundle.week}
          chapter={beat.chapter ?? win.chapterTitle}
          sourceFootnote={dataDatesLine ? "" : beat.source_footnote}
          flags={beat.flags}
          onDark
        />

        <div
          style={{
            position: "absolute",
            top: 162,
            bottom: 166,
            left: EDITORIAL_THEME.sideMargin,
            right: EDITORIAL_THEME.sideMargin,
            display: "flex",
            flexDirection: "column",
            justifyContent: "center",
            gap: 28,
          }}
        >
          <div
            style={{
              width: 56,
              height: 3,
              backgroundColor: EDITORIAL_THEME.coldAccent,
            }}
          />
          <h1
            style={{
              margin: 0,
              fontFamily: EDITORIAL_THEME.displayFont,
              fontSize: 66,
              fontWeight: 700,
              lineHeight: 1.12,
              letterSpacing: "-0.015em",
              color: EDITORIAL_THEME.coldText,
              maxWidth: 1380,
            }}
          >
            {headline}
          </h1>
          {deck ? (
            <p
              style={{
                margin: 0,
                fontFamily: EDITORIAL_THEME.serifFont,
                fontSize: 28,
                fontWeight: 400,
                fontStyle: "italic",
                lineHeight: 1.44,
                color: EDITORIAL_THEME.coldMuted,
                maxWidth: 1200,
              }}
            >
              {deck}
            </p>
          ) : null}
          {dataDatesLine ? (
            <div
              style={{
                marginTop: 8,
                fontFamily: EDITORIAL_THEME.sansFont,
                fontSize: 18,
                fontWeight: 400,
                letterSpacing: "0.03em",
                color: EDITORIAL_THEME.coldAccent,
              }}
            >
              {dataDatesLine}
            </div>
          ) : null}
        </div>

        {beat.takeaway ? <TakeawayFooter text={beat.takeaway} onDark /> : null}
      </VeoBackdrop>
    );
  }

  return (
    <AbsoluteFill style={{ backgroundColor: EDITORIAL_THEME.paper }}>
      <EditorialMasthead
        deskLabel={deskLabel}
        week={bundle.week}
        chapter={beat.chapter ?? win.chapterTitle}
        sourceFootnote={beat.source_footnote}
        flags={beat.flags}
      />

      <div
        style={{
          position: "absolute",
          top: EDITORIAL_THEME.contentTop,
          bottom: EDITORIAL_THEME.contentBottom,
          left: EDITORIAL_THEME.sideMargin,
          right: EDITORIAL_THEME.sideMargin,
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
        }}
      >
        {renderFocalVisual()}
      </div>

      {beat.takeaway ? <TakeawayFooter text={beat.takeaway} /> : null}

      {showChapterBreak ? (
        <ChapterBreakCard
          deskLabel={deskLabel}
          chapterLabel={chapterLabel}
          chapterTitle={win.chapterTitle}
          durationFrames={chapterCardDur}
        />
      ) : null}
    </AbsoluteFill>
  );
};

// ---------------- Root DeskEssay Composition ----------------

export const DeskEssay: React.FC<DeskEssayProps> = ({
  bundle,
  totalFrames,
  onlyAct,
  availableVeo,
  veo_durations_frames,
  veoDurationsFrames,
}) => {
  useEditorialFonts();

  const veoList = availableVeo ?? bundle.available_veo ?? bundle.video.available_veo ?? [];
  const veoSet = new Set<string>(veoList);
  const veoDurations: Record<string, number> = {
    ...(bundle.video.veo_durations_frames ?? {}),
    ...(bundle.veo_durations_frames ?? {}),
    ...(veoDurationsFrames ?? {}),
    ...(veo_durations_frames ?? {}),
  };

  const timingBundle = bundle as unknown as TimingBundleLike;
  const derivedTotal = deriveTotalFrames(timingBundle, totalFrames);
  const allWindows = buildDeskBeatWindows(timingBundle, derivedTotal, CHAPTER_BREAK_FRAMES, veoSet);
  const windows = filterWindowsByAct(allWindows, onlyAct);
  const offset = windows.length > 0 ? windows[0].startFrame : 0;
  const hasSimpleFlow = resolveDeskSchematic(bundle)?.archetype === "simple_flow";
  const firstSchematicBeatId = hasSimpleFlow
    ? windows.find((w) => w.beat.visual_kind === "EditorialSchematic")?.beat.beat_id ?? null
    : null;

  return (
    <AbsoluteFill
      style={{
        backgroundColor: EDITORIAL_THEME.paper,
        color: EDITORIAL_THEME.ink,
        fontFamily: EDITORIAL_THEME.sansFont,
      }}
    >
      {windows.map((win) => (
        <Sequence
          key={win.beat.beat_id}
          from={win.startFrame - offset}
          durationInFrames={win.durationFrames}
        >
          <DeskBeatCanvas
            bundle={bundle}
            win={win}
            words={sliceWordsForBeat(bundle.words, win.beat.beat_id, win.startS, win.endS)}
            availableVeo={veoSet}
            veoDurations={veoDurations}
            skipSchematicEntrance={
              hasSimpleFlow &&
              firstSchematicBeatId !== null &&
              win.beat.visual_kind === "EditorialSchematic" &&
              win.beat.beat_id !== firstSchematicBeatId
            }
          />
        </Sequence>
      ))}
      {/* Pre-baked 512x512 seamless PNG paper grain tile — ZERO live <feTurbulence> */}
      <PaperGrainOverlay />
    </AbsoluteFill>
  );
};

// Re-export Beat type guard unused warning silence not needed; helper kept for external metadata callers
export type { Beat };
