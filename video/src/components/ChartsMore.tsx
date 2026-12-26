import React from "react";
import { interpolate, spring, useCurrentFrame, useVideoConfig } from "remotion";
import { scaleLinear } from "d3-scale";
import { line as d3Line } from "d3-shape";
import { THEME } from "../theme";

type InstrumentLike = {
  key: string;
  label?: string | null;
  unit?: string | null;
  last?: number | null;
  last_date?: string | null;
  chg_1w?: number | null;
  chg_1m?: number | null;
  chg_ytd?: number | null;
  z_1w?: number | null;
  rsi14?: number | null;
  prelim?: boolean;
};

type SeriesLike = {
  dates?: unknown;
  values?: unknown;
};

type PanelPalette = {
  fg: string;
  muted: string;
  panelBg: string;
  panelBorder: string;
  grid: string;
  halo: string;
  subBg: string;
  teal: string;
  blue: string;
  amber: string;
  vermilion: string;
  gold: string;
};

function getPalette(light: boolean): PanelPalette {
  return light
    ? {
        fg: THEME.paperText,
        muted: THEME.paperMuted,
        panelBg: THEME.paperCard,
        panelBorder: THEME.paperBorder,
        grid: "rgba(15, 23, 42, 0.12)",
        halo: THEME.paperCard,
        subBg: "rgba(15, 23, 42, 0.05)",
        // Darker contrast-safe variants (>= 4.5:1 on white paper)
        teal: THEME.paperTeal,
        blue: THEME.paperBlue,
        amber: THEME.paperAmber,
        vermilion: THEME.paperVermilion,
        gold: THEME.paperGold,
      }
    : {
        fg: THEME.darkText,
        muted: THEME.darkMuted,
        panelBg: THEME.darkPanel,
        panelBorder: THEME.darkBorder,
        grid: "rgba(148, 163, 184, 0.16)",
        halo: THEME.darkBg,
        subBg: "rgba(148, 163, 184, 0.1)",
        teal: THEME.teal,
        blue: THEME.blue,
        amber: THEME.amber,
        vermilion: THEME.vermilion,
        gold: THEME.gold,
      };
}

function isNum(v: unknown): v is number {
  return typeof v === "number" && Number.isFinite(v);
}

function toNum(v: unknown): number | null {
  return isNum(v) ? v : null;
}

function shortDate(d: string | undefined | null): string {
  if (!d || typeof d !== "string") return "";
  const m = d.match(/^\d{4}-(\d{2})-(\d{2})/);
  if (!m) return d;
  const months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const mi = Number(m[1]) - 1;
  return `${months[mi] ?? m[1]} ${Number(m[2])}`;
}

function shortWeek(w: string | undefined | null): string {
  if (!w || typeof w !== "string") return "";
  const m = w.match(/(W\d{2})$/);
  return m ? m[1] : w;
}

function fmtSigned(v: number, decimals = 1, suffix = ""): string {
  const abs = Math.abs(v).toFixed(decimals);
  return `${v > 0 ? "+" : v < 0 ? "−" : ""}${abs}${suffix}`;
}

function fmtPct(v: number | null | undefined, decimals = 1): string {
  return isNum(v) ? `${fmtSigned(v, decimals, "%")}` : "–";
}

function fmtBp(v: number | null | undefined, signed = true): string {
  if (!isNum(v)) return "–";
  const r = Math.round(v);
  if (!signed) return `${r.toLocaleString("en-US")} bp`;
  return `${r > 0 ? "+" : r < 0 ? "−" : ""}${Math.abs(r).toLocaleString("en-US")} bp`;
}

function oasToBp(inst: InstrumentLike | undefined): number | null {
  const last = toNum(inst?.last);
  if (last === null) return null;
  // Bundle stores FRED OAS levels in % (e.g. 0.96 -> 96 bp, 13.32 -> 1,332 bp).
  if (inst?.unit === "spread" || Math.abs(last) < 40) {
    return last * 100;
  }
  return last;
}

function lookupOnOrBefore(series: SeriesLike | undefined | null, targetDate: string): number | null {
  if (!series || !Array.isArray(series.dates) || !Array.isArray(series.values)) return null;
  let best: number | null = null;
  const n = Math.min(series.dates.length, series.values.length);
  for (let i = 0; i < n; i++) {
    const dt = series.dates[i];
    const val = series.values[i];
    if (typeof dt === "string" && dt <= targetDate && isNum(val)) {
      best = val;
    }
  }
  return best;
}

const EmptyCard: React.FC<{ title: string; subtitle: string; light?: boolean }> = ({
  title,
  subtitle,
  light = false,
}) => {
  const p = getPalette(light);
  return (
    <div
      style={{
        width: "100%",
        maxWidth: 1120,
        backgroundColor: p.panelBg,
        border: `1px solid ${p.panelBorder}`,
        borderRadius: 16,
        padding: "44px 48px",
        textAlign: "center",
      }}
    >
      <div style={{ fontSize: 30, fontWeight: 900, color: p.fg }}>{title}</div>
      <div style={{ fontSize: 22, fontWeight: 600, color: p.muted, marginTop: 10 }}>{subtitle}</div>
    </div>
  );
};

// ─────────────────────────────────────────────────────────────────────────────
// 1. RegimeHeatmapStrip — 12w Regime × Liquidity matrix
// ─────────────────────────────────────────────────────────────────────────────

type RegimeHistoryRow = {
  week_end?: string;
  score?: number;
  label?: string;
  max?: number;
  statuses?: Record<string, string>;
};

const SIGNAL_SHORT_LABELS: Record<string, string> = {
  "Long-term trend": "Long-term trend",
  "Short-term trend": "Short-term trend",
  Drawdown: "Drawdown",
  Breadth: "Breadth",
  Volatility: "Volatility",
  "Vol term structure": "Vol term curve",
  Credit: "Credit (HY OAS)",
  "Monetary policy": "Monetary policy",
};

export const RegimeHeatmapStrip: React.FC<{
  regimeHistory?: unknown;
  liquidity?: Record<string, unknown> | null;
  breadthHistory12w?: Record<string, unknown> | null;
  light?: boolean;
}> = ({ regimeHistory, liquidity, breadthHistory12w, light = false }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const p = getPalette(light);

  const rawRows = Array.isArray(regimeHistory) ? (regimeHistory as RegimeHistoryRow[]) : [];
  const rows = rawRows
    .filter((r) => r && typeof r === "object" && typeof r.week_end === "string")
    .slice(-12);

  if (rows.length === 0) {
    return (
      <EmptyCard
        title="12-Week Regime & Liquidity Matrix"
        subtitle="No regime history available for this episode."
        light={light}
      />
    );
  }

  const latestStatuses = rows[rows.length - 1]?.statuses ?? {};
  const signalNames = Object.keys(latestStatuses);
  const liqSeries = (liquidity?.series ?? {}) as Record<string, SeriesLike>;
  const liqScore = toNum(liquidity?.score);
  const liqMax = toNum(liquidity?.max) ?? 4;
  const liqLabel = typeof liquidity?.label === "string" ? liquidity.label : "";

  const bDates = Array.isArray(breadthHistory12w?.dates) ? (breadthHistory12w.dates as string[]) : [];
  const bPct200 = Array.isArray(breadthHistory12w?.pct_200d)
    ? (breadthHistory12w.pct_200d as (number | null)[])
    : [];
  const breadthSeries: SeriesLike = { dates: bDates, values: bPct200 };

  const statusVisual = (st: string | undefined) => {
    if (st === "supportive") {
      return {
        bg: light ? "rgba(15, 118, 110, 0.16)" : "rgba(45, 212, 191, 0.22)",
        border: p.teal,
        fg: p.teal,
        glyph: "▲",
      };
    }
    if (st === "caution") {
      return {
        bg: light ? "rgba(194, 65, 12, 0.14)" : "rgba(251, 146, 60, 0.22)",
        border: p.amber,
        fg: p.amber,
        glyph: "▼",
      };
    }
    return {
      bg: p.subBg,
      border: light ? "rgba(15, 23, 42, 0.2)" : "rgba(148, 163, 184, 0.3)",
      fg: p.muted,
      glyph: "●",
    };
  };

  const scoreTint = (s: number) => {
    if (s >= 3) return { bg: light ? "rgba(15,118,110,0.18)" : "rgba(45,212,191,0.24)", fg: p.teal };
    if (s <= -3) return { bg: light ? "rgba(185,28,28,0.16)" : "rgba(248,113,113,0.24)", fg: p.vermilion };
    return { bg: light ? "rgba(194,65,12,0.14)" : "rgba(251,146,60,0.18)", fg: p.amber };
  };

  const cols = `260px repeat(${rows.length}, minmax(0, 1fr))`;

  return (
    <div
      style={{
        width: "100%",
        maxWidth: 1700,
        backgroundColor: p.panelBg,
        border: `1px solid ${p.panelBorder}`,
        borderRadius: 18,
        padding: "22px 26px",
        display: "flex",
        flexDirection: "column",
        gap: 10,
      }}
    >
      {/* Top header */}
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 4 }}>
        <div style={{ fontSize: THEME.labelFont, fontWeight: 900, color: p.fg }}>
          12-Week Regime Signal &amp; Liquidity Matrix
        </div>
        <div
          style={{
            display: "flex",
            alignItems: "center",
            gap: 14,
            fontSize: 20,
            fontWeight: 700,
            color: p.blue,
            backgroundColor: light ? "rgba(29,78,216,0.08)" : "rgba(96,165,250,0.14)",
            border: `1px solid ${p.blue}`,
            borderRadius: 999,
            padding: "5px 16px",
          }}
        >
          <span>
            Liquidity {liqScore !== null ? `${liqScore >= 0 ? "+" : ""}${liqScore}/${liqMax}` : "–"}
          </span>
          {liqLabel ? <span style={{ color: p.muted }}>· {liqLabel}</span> : null}
        </div>
      </div>

      {/* Week headers + score pill row */}
      <div style={{ display: "grid", gridTemplateColumns: cols, gap: 6, alignItems: "center" }}>
        <div style={{ fontSize: 20, fontWeight: 900, color: p.muted, textTransform: "uppercase", letterSpacing: "0.06em" }}>
          Score (−8..+8)
        </div>
        {rows.map((r, ci) => {
          const sp = spring({ frame: frame - ci * 1.5, fps, config: { damping: 18, stiffness: 140, overshootClamping: true } });
          const sc = toNum(r.score) ?? 0;
          const tint = scoreTint(sc);
          const isLast = ci === rows.length - 1;
          return (
            <div
              key={r.week_end}
              style={{
                opacity: sp,
                transform: `translateY(${(1 - sp) * 10}px)`,
                display: "flex",
                flexDirection: "column",
                alignItems: "center",
                gap: 4,
              }}
            >
              <span style={{ fontSize: 20, fontWeight: isLast ? 900 : 700, color: isLast ? p.fg : p.muted }}>
                {shortDate(r.week_end)}
              </span>
              <div
                style={{
                  width: "100%",
                  textAlign: "center",
                  padding: "4px 0",
                  borderRadius: 8,
                  backgroundColor: tint.bg,
                  border: `${isLast ? 2.5 : 1}px solid ${isLast ? tint.fg : "transparent"}`,
                  fontSize: 22,
                  fontWeight: 900,
                  color: tint.fg,
                }}
              >
                {sc > 0 ? `+${sc}` : `${sc}`}
              </div>
            </div>
          );
        })}
      </div>

      {/* 8 regime signal rows */}
      <div style={{ display: "flex", flexDirection: "column", gap: 5 }}>
        {signalNames.map((sig, ri) => (
          <div key={sig} style={{ display: "grid", gridTemplateColumns: cols, gap: 6, alignItems: "center" }}>
            <div style={{ fontSize: 20, fontWeight: 700, color: p.fg, whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
              {SIGNAL_SHORT_LABELS[sig] ?? sig}
            </div>
            {rows.map((r, ci) => {
              const sp = interpolate(frame, [ci * 1.5 + ri * 0.6, ci * 1.5 + ri * 0.6 + 8], [0, 1], {
                extrapolateLeft: "clamp",
                extrapolateRight: "clamp",
              });
              const v = statusVisual(r.statuses?.[sig]);
              const isLast = ci === rows.length - 1;
              return (
                <div
                  key={`${sig}-${r.week_end}`}
                  style={{
                    height: 36,
                    borderRadius: 7,
                    backgroundColor: v.bg,
                    border: `${isLast ? 2 : 1}px solid ${isLast ? v.border : "transparent"}`,
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "center",
                    color: v.fg,
                    fontSize: 20,
                    fontWeight: 900,
                    opacity: sp,
                  }}
                >
                  {v.glyph}
                </div>
              );
            })}
          </div>
        ))}
      </div>

      {/* Divider */}
      <div style={{ height: 1, backgroundColor: p.panelBorder, margin: "4px 0" }} />

      {/* 3 aligned Breadth + Liquidity context rows */}
      <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
        {[
          {
            label: "Breadth >200d (%)",
            series: breadthSeries,
            fmt: (v: number) => `${v.toFixed(0)}%`,
            tone: (v: number) => (v >= 60 ? p.teal : v < 40 ? p.amber : p.fg),
          },
          {
            label: "SOFR−IORB (bp)",
            series: liqSeries.sofr_iorb,
            fmt: (v: number) => `${v > 0 ? "+" : ""}${v.toFixed(0)}`,
            tone: (v: number) => (v > 5 ? p.vermilion : v <= 0 ? p.teal : p.amber),
          },
          {
            label: "Reserves / GDP",
            series: liqSeries.reserves_gdp,
            fmt: (v: number) => `${v.toFixed(1)}%`,
            tone: (v: number) => (v >= 10 ? p.teal : v < 8 ? p.vermilion : p.blue),
          },
        ].map((ctx) => (
          <div key={ctx.label} style={{ display: "grid", gridTemplateColumns: cols, gap: 6, alignItems: "center" }}>
            <div style={{ fontSize: 20, fontWeight: 700, color: p.muted }}>{ctx.label}</div>
            {rows.map((r, ci) => {
              const val = r.week_end ? lookupOnOrBefore(ctx.series, r.week_end) : null;
              const op = interpolate(frame, [ci * 1.5 + 8, ci * 1.5 + 16], [0, 1], {
                extrapolateLeft: "clamp",
                extrapolateRight: "clamp",
              });
              const isLast = ci === rows.length - 1;
              return (
                <div
                  key={`${ctx.label}-${r.week_end}`}
                  style={{
                    height: 36,
                    borderRadius: 7,
                    backgroundColor: p.subBg,
                    border: isLast ? `1.5px solid ${p.blue}` : "1px solid transparent",
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "center",
                    fontSize: 20,
                    fontWeight: isLast ? 900 : 700,
                    color: val !== null ? ctx.tone(val) : p.muted,
                    opacity: op,
                  }}
                >
                  {val !== null ? ctx.fmt(val) : "–"}
                </div>
              );
            })}
          </div>
        ))}
      </div>

      {/* Legend */}
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginTop: 4, fontSize: 20, fontWeight: 700, color: p.muted }}>
        <div style={{ display: "flex", gap: 24 }}>
          <span style={{ color: p.teal }}>▲ Supportive</span>
          <span>● Neutral</span>
          <span style={{ color: p.amber }}>▼ Caution</span>
        </div>
        <span>Latest column highlighted · nearest observation ≤ week-end</span>
      </div>
    </div>
  );
};

// ─────────────────────────────────────────────────────────────────────────────
// 2. SyncedTape3Row — 3 synchronized sparklines (SPX, VIX, 10Y)
// ─────────────────────────────────────────────────────────────────────────────

export const SyncedTape3Row: React.FC<{
  recentDaily?: Record<string, unknown> | null;
  instruments?: Record<string, InstrumentLike>;
  focusKeys?: string[];
  light?: boolean;
}> = ({ recentDaily, instruments = {}, focusKeys = [], light = false }) => {
  const frame = useCurrentFrame();
  const p = getPalette(light);

  const dates = Array.isArray(recentDaily?.dates) ? (recentDaily.dates as string[]) : [];
  const requested = focusKeys.filter((k) => Array.isArray(recentDaily?.[k]));
  const keys = (requested.length >= 3 ? requested : ["spx", "vix", "ust10"]).slice(0, 3);

  const rows = keys
    .map((key, idx) => {
      const rawArr = Array.isArray(recentDaily?.[key]) ? (recentDaily[key] as unknown[]) : [];
      const pts = rawArr
        .map((val, i) => (isNum(val) ? { i, v: val, d: dates[i] ?? "" } : null))
        .filter((x): x is { i: number; v: number; d: string } => x !== null);
      if (pts.length < 2) return null;
      const inst = instruments[key];
      const unit = inst?.unit ?? (key.startsWith("ust") || key.includes("oas") ? "yield" : "price");
      const color = idx === 0 ? p.teal : idx === 1 ? p.amber : p.blue;
      const label =
        key === "spx"
          ? "S&P 500"
          : key === "vix"
            ? "VIX"
            : key === "ust10"
              ? "10Y UST"
              : inst?.label ?? key.toUpperCase();
      return { key, label, pts, inst, unit, color };
    })
    .filter((x): x is NonNullable<typeof x> => x !== null);

  if (rows.length === 0 || dates.length < 2) {
    return (
      <EmptyCard
        title="Synchronized Daily Tape"
        subtitle="Recent daily series unavailable for SPX / VIX / 10Y."
        light={light}
      />
    );
  }

  const drawProg = interpolate(frame, [0, 36], [0, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  const W = 1660;
  const rowH = 168;
  const padL = 140;
  const padR = 320;
  const totalH = rows.length * rowH + 64;
  const x = scaleLinear().domain([0, dates.length - 1]).range([padL, W - padR]);
  const cursorIdx = Math.min(dates.length - 1, Math.round(drawProg * (dates.length - 1)));
  const midIdx = Math.floor((dates.length - 1) / 2);

  const fmtSeries = (v: number, unit: string) => {
    if (unit === "yield") return `${v.toFixed(2)}%`;
    if (v >= 1000) return v.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    return v.toFixed(2);
  };

  return (
    <div
      style={{
        width: "100%",
        maxWidth: 1700,
        backgroundColor: p.panelBg,
        border: `1px solid ${p.panelBorder}`,
        borderRadius: 18,
        padding: "18px 24px 12px",
      }}
    >
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 8 }}>
        <div style={{ fontSize: THEME.labelFont, fontWeight: 900, color: p.fg }}>
          Synchronized 30-Session Tape · {shortDate(dates[0])} → {shortDate(dates[dates.length - 1])}
        </div>
        <div style={{ fontSize: 20, fontWeight: 700, color: p.muted }}>Aligned trading days</div>
      </div>

      <svg width={W} height={totalH} viewBox={`0 0 ${W} ${totalH}`} style={{ width: "100%", height: "auto" }}>
        {/* Vertical synced crosshair */}
        <line
          x1={x(cursorIdx)}
          x2={x(cursorIdx)}
          y1={16}
          y2={rows.length * rowH}
          stroke={p.muted}
          strokeWidth={1.8}
          strokeDasharray="6 6"
          opacity={0.55}
        />

        {rows.map((row, ri) => {
          const yTop = ri * rowH + 20;
          const yBot = (ri + 1) * rowH - 22;
          const vals = row.pts.map((pt) => pt.v);
          const lo = Math.min(...vals);
          const hi = Math.max(...vals);
          const span = Math.max(0.01, hi - lo);
          const y = scaleLinear()
            .domain([lo - span * 0.14, hi + span * 0.14])
            .range([yBot, yTop]);
          const pathGen = d3Line<{ i: number; v: number }>()
            .x((d) => x(d.i))
            .y((d) => y(d.v));
          const dStr = pathGen(row.pts) ?? "";
          const last = row.pts[row.pts.length - 1];
          const first = row.pts[0];
          const delta1w = toNum(row.inst?.chg_1w);
          const isBpUnit = row.unit === "yield" || row.unit === "spread";
          const deltaFallback = isBpUnit ? (last.v - first.v) * 100 : ((last.v - first.v) / Math.max(0.001, Math.abs(first.v))) * 100;
          const deltaText =
            delta1w !== null
              ? isBpUnit
                ? `${fmtBp(delta1w)} 1W`
                : `${fmtSigned(delta1w, 2, "%")} 1W`
              : isBpUnit
                ? `${fmtBp(deltaFallback)} 30d`
                : `${fmtSigned(deltaFallback, 1, "%")} 30d`;
          const deltaColor =
            (delta1w ?? deltaFallback) >= 0 ? (row.key === "vix" ? p.amber : p.teal) : row.key === "vix" ? p.teal : p.amber;
          const isPrelim = Boolean(row.inst?.prelim);

          return (
            <g key={row.key}>
              {/* Separator */}
              {ri > 0 ? <line x1={padL} x2={W - 10} y1={ri * rowH} y2={ri * rowH} stroke={p.grid} strokeWidth={1.5} /> : null}
              {/* Min / Max ticks */}
              <text x={padL - 16} y={y(hi) + 7} textAnchor="end" fill={p.muted} fontSize={THEME.tickFont} fontWeight={700}>
                {hi >= 1000 ? `${(hi / 1000).toFixed(2)}k` : hi.toFixed(row.unit === "yield" ? 2 : 1)}
              </text>
              <text x={padL - 16} y={y(lo) + 7} textAnchor="end" fill={p.muted} fontSize={THEME.tickFont} fontWeight={700}>
                {lo >= 1000 ? `${(lo / 1000).toFixed(2)}k` : lo.toFixed(row.unit === "yield" ? 2 : 1)}
              </text>

              {/* Soft baseline */}
              <line x1={padL} x2={W - padR} y1={y(first.v)} y2={y(first.v)} stroke={p.grid} strokeDasharray="4 6" strokeWidth={1.5} />

              {/* Animated sparkline */}
              <path
                d={dStr}
                fill="none"
                stroke={row.color}
                strokeWidth={4}
                strokeLinecap="round"
                strokeLinejoin="round"
                pathLength={1}
                strokeDasharray="1"
                strokeDashoffset={1 - drawProg}
              />

              {/* End marker with redundant shape per row */}
              {drawProg > 0.7 ? (
                ri === 0 ? (
                  <circle cx={x(last.i)} cy={y(last.v)} r={9} fill={row.color} stroke={p.halo} strokeWidth={2.5} />
                ) : ri === 1 ? (
                  <polygon
                    points={`${x(last.i)},${y(last.v) - 10} ${x(last.i) + 10},${y(last.v)} ${x(last.i)},${y(last.v) + 10} ${x(last.i) - 10},${y(last.v)}`}
                    fill={row.color}
                    stroke={p.halo}
                    strokeWidth={2.5}
                  />
                ) : (
                  <rect
                    x={x(last.i) - 8}
                    y={y(last.v) - 8}
                    width={16}
                    height={16}
                    rx={2}
                    fill={row.color}
                    stroke={p.halo}
                    strokeWidth={2.5}
                  />
                )
              ) : null}

              {/* Right readout column */}
              <text x={W - padR + 28} y={ri * rowH + 56} fill={row.color} fontSize={THEME.labelFont} fontWeight={900}>
                {row.label}
                {isPrelim ? " (P)" : ""}
              </text>
              <text x={W - padR + 28} y={ri * rowH + 104} fill={p.fg} fontSize={40} fontWeight={900}>
                {fmtSeries(last.v, row.unit)}
              </text>
              <text x={W - padR + 28} y={ri * rowH + 136} fill={deltaColor} fontSize={22} fontWeight={800}>
                {deltaText}
              </text>
            </g>
          );
        })}

        {/* Shared date axis ticks */}
        {[0, midIdx, dates.length - 1].map((idx, ti) => (
          <text
            key={idx}
            x={x(idx)}
            y={totalH - 16}
            textAnchor={ti === 0 ? "start" : ti === 2 ? "end" : "middle"}
            fill={p.muted}
            fontSize={THEME.tickFont}
            fontWeight={700}
          >
            {shortDate(dates[idx])}
          </text>
        ))}
      </svg>
    </div>
  );
};

// ─────────────────────────────────────────────────────────────────────────────
// 3. TermStructureCurve — Yield curve (2Y/5Y/10Y/30Y) & VIX term curve
// ─────────────────────────────────────────────────────────────────────────────

function decollideY(items: { id: string; rawY: number; text: string; color: string }[], minGap: number, minY: number, maxY: number) {
  const sorted = [...items].sort((a, b) => a.rawY - b.rawY);
  const out = sorted.map((it) => ({ ...it, y: Math.max(minY, Math.min(maxY, it.rawY)) }));
  for (let i = 1; i < out.length; i++) {
    if (out[i].y - out[i - 1].y < minGap) {
      out[i].y = out[i - 1].y + minGap;
    }
  }
  if (out.length > 0 && out[out.length - 1].y > maxY) {
    out[out.length - 1].y = maxY;
    for (let i = out.length - 2; i >= 0; i--) {
      if (out[i + 1].y - out[i].y < minGap) {
        out[i].y = out[i + 1].y - minGap;
      }
    }
  }
  return out;
}

const TENOR_SHORT: Record<string, string> = {
  "3-month": "3M",
  "6-month": "6M",
  "1-year": "1Y",
  "2-year": "2Y",
  "3-year": "3Y",
  "5-year": "5Y",
  "7-year": "7Y",
  "10-year": "10Y",
  "20-year": "20Y",
  "30-year": "30Y",
};

export const TermStructureCurve: React.FC<{
  curve?: Record<string, unknown> | null;
  vol?: Record<string, unknown> | null;
  curveRegime?: Record<string, unknown> | null;
  instruments?: Record<string, InstrumentLike>;
  focusKeys?: string[];
  highlightSeries?: string[];
  light?: boolean;
}> = ({ curve, vol, curveRegime, instruments = {}, focusKeys = [], highlightSeries = [], light = false }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const p = getPalette(light);

  const allKeys = [...focusKeys, ...highlightSeries].map((k) => k.toLowerCase());
  const isVixMode = allKeys.some((k) =>
    ["vix", "vix9d", "vix3m", "vix6m", "vix_vix3m", "vvix", "move"].includes(k),
  );

  const morph = spring({ frame, fps, config: { damping: 18, stiffness: 85, overshootClamping: true } });

  if (isVixMode) {
    const gauges = (vol?.gauges ?? {}) as Record<string, Record<string, unknown>>;
    const csvHistory = (vol?.csv_history ?? {}) as Record<string, SeriesLike>;
    const tenorDefs = [
      { key: "vix9d", label: "9D" },
      { key: "vix", label: "30D (VIX)" },
      { key: "vix3m", label: "3M" },
      { key: "vix6m", label: "6M" },
    ];
    const points = tenorDefs
      .map((td) => {
        const g = gauges[td.key];
        const inst = instruments[td.key];
        const now = toNum(g?.last) ?? toNum(inst?.last);
        const chg1w = toNum(g?.chg_1w_pts);
        const chg1m = toNum(g?.chg_1m_pts);
        let w1 = now !== null && chg1w !== null ? now - chg1w : null;
        if (w1 === null && Array.isArray(csvHistory[td.key]?.values)) {
          const vals = (csvHistory[td.key].values as unknown[]).filter(isNum);
          if (vals.length >= 2) w1 = vals[vals.length - 2];
        }
        let m1 = now !== null && chg1m !== null ? now - chg1m : null;
        if (m1 === null && Array.isArray(csvHistory[td.key]?.values)) {
          const vals = (csvHistory[td.key].values as unknown[]).filter(isNum);
          if (vals.length >= 5) m1 = vals[vals.length - 5];
        }
        return {
          ...td,
          now,
          w1: w1 ?? now,
          m1: m1 ?? w1 ?? now,
          pctile: toNum(g?.pctile_52w),
        };
      })
      .filter((pt) => pt.now !== null);

    if (points.length < 2) {
      return <EmptyCard title="VIX Term Structure" subtitle="Volatility term curve data unavailable." light={light} />;
    }

    const allVals = points.flatMap((pt) => [pt.now, pt.w1, pt.m1].filter(isNum));
    const lo = Math.floor(Math.min(...allVals) - 2);
    const hi = Math.ceil(Math.max(...allVals) + 2);
    const W = 1140;
    const H = 560;
    const padL = 82;
    const padR = 190;
    const padT = 66;
    const padB = 72;
    const x = scaleLinear().domain([0, points.length - 1]).range([padL, W - padR]);
    const y = scaleLinear().domain([lo, hi]).range([H - padB, padT]);

    const mkPath = (vals: (number | null)[]) =>
      vals
        .map((v, i) => (isNum(v) ? `${i === 0 ? "M" : "L"} ${x(i)} ${y(v)}` : ""))
        .filter(Boolean)
        .join(" ");

    const morphedNow = points.map((pt) => interpolate(morph, [0, 1], [pt.w1 as number, pt.now as number]));
    const lastIdx = points.length - 1;
    const endLabels = decollideY(
      [
        { id: "now", rawY: y(morphedNow[lastIdx]), text: `Now ${(points[lastIdx].now as number).toFixed(1)}`, color: p.teal },
        { id: "1w", rawY: y(points[lastIdx].w1 as number), text: `1W ${(points[lastIdx].w1 as number).toFixed(1)}`, color: p.amber },
        { id: "1m", rawY: y(points[lastIdx].m1 as number), text: `1M ${(points[lastIdx].m1 as number).toFixed(1)}`, color: p.blue },
      ],
      34,
      padT + 10,
      H - padB - 4,
    );

    const ratio = toNum(vol?.vix_vix3m_last);
    const rv20 = toNum(vol?.rv20);
    const vrp = toNum(vol?.vrp);
    const vvix = toNum(gauges.vvix?.last) ?? toNum(instruments.vvix?.last);
    const vvixPct = toNum(gauges.vvix?.pctile_52w);
    const move = toNum(gauges.move?.last) ?? toNum(instruments.move?.last);
    const movePct = toNum(gauges.move?.pctile_52w);
    const ratioHist = ((vol?.vix_vix3m as SeriesLike)?.values ?? []) as unknown[];
    const ratioClean = ratioHist.filter(isNum).slice(-26);

    return (
      <div style={{ display: "flex", gap: 28, width: "100%", maxWidth: 1700, alignItems: "stretch" }}>
        <div
          style={{
            flex: 1.55,
            backgroundColor: p.panelBg,
            border: `1px solid ${p.panelBorder}`,
            borderRadius: 18,
            padding: "20px 24px",
          }}
        >
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 4 }}>
            <span style={{ fontSize: THEME.labelFont, fontWeight: 900, color: p.fg }}>
              VIX Term Structure (Morph: 1W → Now)
            </span>
            <span style={{ fontSize: 20, fontWeight: 800, color: ratio === null ? p.muted : ratio < 1 ? p.teal : p.vermilion }}>
              {ratio === null ? "–" : ratio < 1 ? "Contango" : "Backwardation"}
            </span>
          </div>
          <svg width={W} height={H} viewBox={`0 0 ${W} ${H}`} style={{ width: "100%", height: "auto" }}>
            {y.ticks(5).map((t) => (
              <g key={t}>
                <line x1={padL} x2={W - padR} y1={y(t)} y2={y(t)} stroke={p.grid} strokeWidth={1.4} />
                <text x={padL - 14} y={y(t) + 7} textAnchor="end" fill={p.muted} fontSize={THEME.tickFont} fontWeight={700}>
                  {t.toFixed(0)}
                </text>
              </g>
            ))}
            <path d={mkPath(points.map((pt) => pt.m1))} fill="none" stroke={p.blue} strokeWidth={2.5} strokeDasharray="4 6" opacity={0.7} />
            <path d={mkPath(points.map((pt) => pt.w1))} fill="none" stroke={p.amber} strokeWidth={3} strokeDasharray="10 7" opacity={0.85} />
            <path d={mkPath(morphedNow)} fill="none" stroke={p.teal} strokeWidth={5} strokeLinecap="round" strokeLinejoin="round" />

            {points.map((pt, i) => (
              <g key={pt.key}>
                <circle cx={x(i)} cy={y(morphedNow[i])} r={9} fill={p.teal} stroke={p.halo} strokeWidth={2.5} />
                {i < lastIdx ? (
                  <text
                    x={x(i)}
                    y={y(morphedNow[i]) - 18}
                    textAnchor="middle"
                    fill={p.fg}
                    fontSize={22}
                    fontWeight={900}
                    style={{ paintOrder: "stroke", stroke: p.halo, strokeWidth: 5 }}
                  >
                    {morphedNow[i].toFixed(1)}
                  </text>
                ) : null}
                {pt.pctile !== null ? (
                  <text x={x(i)} y={H - 12} textAnchor="middle" fill={p.muted} fontSize={20} fontWeight={700}>
                    {pt.pctile.toFixed(0)}th %ile
                  </text>
                ) : null}
                <text x={x(i)} y={H - 38} textAnchor="middle" fill={p.fg} fontSize={22} fontWeight={900}>
                  {pt.label}
                </text>
              </g>
            ))}

            {endLabels.map((lbl) => (
              <text key={lbl.id} x={W - padR + 18} y={lbl.y + 8} fill={lbl.color} fontSize={THEME.labelFont - 2} fontWeight={900}>
                {lbl.text}
              </text>
            ))}
          </svg>
        </div>

        {/* Right volatility metrics strip */}
        <div
          style={{
            flex: 0.72,
            backgroundColor: p.panelBg,
            border: `1px solid ${p.panelBorder}`,
            borderRadius: 18,
            padding: "24px 26px",
            display: "flex",
            flexDirection: "column",
            justifyContent: "space-between",
            gap: 16,
          }}
        >
          <div>
            <div style={{ fontSize: 20, fontWeight: 700, color: p.muted }}>VIX / VIX3M Ratio</div>
            <div style={{ fontSize: 48, fontWeight: 900, color: ratio === null ? p.muted : ratio < 1 ? p.teal : p.vermilion, marginTop: 2 }}>
              {ratio !== null ? ratio.toFixed(2) : "–"}
            </div>
            {ratioClean.length >= 2 ? (
              <svg width={320} height={58} viewBox="0 0 320 58" style={{ marginTop: 6 }}>
                <line
                  x1={0}
                  x2={320}
                  y1={scaleLinear().domain([Math.min(0.75, ...ratioClean), Math.max(1.18, ...ratioClean)]).range([50, 8])(1.0)}
                  y2={scaleLinear().domain([Math.min(0.75, ...ratioClean), Math.max(1.18, ...ratioClean)]).range([50, 8])(1.0)}
                  stroke={p.amber}
                  strokeDasharray="4 4"
                  strokeWidth={1.5}
                />
                <path
                  d={ratioClean
                    .map((val, i) => {
                      const sx = (i / (ratioClean.length - 1)) * 312 + 4;
                      const sy = scaleLinear().domain([Math.min(0.75, ...ratioClean), Math.max(1.18, ...ratioClean)]).range([50, 8])(val);
                      return `${i === 0 ? "M" : "L"} ${sx} ${sy}`;
                    })
                    .join(" ")}
                  fill="none"
                  stroke={p.teal}
                  strokeWidth={3}
                />
              </svg>
            ) : null}
          </div>

          {[
            {
              label: "VRP (VIX − RV20)",
              val: vrp !== null ? fmtSigned(vrp, 1, " pts") : "–",
              sub: rv20 !== null ? `RV20 ${rv20.toFixed(1)}` : "",
              color: (vrp ?? 0) < 0 ? p.amber : p.teal,
            },
            {
              label: "VVIX (Vol-of-Vol)",
              val: vvix !== null ? vvix.toFixed(1) : "–",
              sub: vvixPct !== null ? `${vvixPct.toFixed(1)}th 52w %ile` : "",
              color: p.blue,
            },
            {
              label: "MOVE (Rates Vol)",
              val: move !== null ? move.toFixed(1) : "–",
              sub: movePct !== null ? `${movePct.toFixed(0)}th 52w %ile` : "",
              color: (movePct ?? 50) >= 60 ? p.amber : p.fg,
            },
          ].map((stat) => (
            <div key={stat.label} style={{ borderTop: `1px solid ${p.panelBorder}`, paddingTop: 14 }}>
              <div style={{ fontSize: 20, fontWeight: 700, color: p.muted }}>{stat.label}</div>
              <div style={{ display: "flex", alignItems: "baseline", justifyContent: "space-between", marginTop: 4 }}>
                <span style={{ fontSize: 36, fontWeight: 900, color: stat.color }}>{stat.val}</span>
                <span style={{ fontSize: 20, fontWeight: 700, color: p.muted }}>{stat.sub}</span>
              </div>
            </div>
          ))}
        </div>
      </div>
    );
  }

  // Default: US Treasury Yield Curve mode
  const rawSeries = (curve?.series ?? {}) as Record<string, (number | null)[]>;
  const rawLabels = Array.isArray(curve?.labels) ? (curve.labels as string[]) : [];
  let labels = rawLabels.map((l) => TENOR_SHORT[l] ?? l);
  let seriesNow = Array.isArray(rawSeries.Now) ? rawSeries.Now : [];
  let series1w = Array.isArray(rawSeries["1W ago"]) ? rawSeries["1W ago"] : [];
  let series1m = Array.isArray(rawSeries["1M ago"]) ? rawSeries["1M ago"] : [];
  let series1y = Array.isArray(rawSeries["1Y ago"]) ? rawSeries["1Y ago"] : [];

  // Graceful fallback to bundle.instruments 2Y/5Y/10Y/30Y
  if (seriesNow.length < 2) {
    const fallbackKeys = [
      { k: "ust2", l: "2Y" },
      { k: "ust5", l: "5Y" },
      { k: "ust10", l: "10Y" },
      { k: "ust30", l: "30Y" },
    ];
    labels = fallbackKeys.map((fk) => fk.l);
    seriesNow = fallbackKeys.map((fk) => toNum(instruments[fk.k]?.last));
    series1w = fallbackKeys.map((fk) => {
      const last = toNum(instruments[fk.k]?.last);
      const d = toNum(instruments[fk.k]?.chg_1w);
      return last !== null && d !== null ? last - d / 100 : null;
    });
    series1m = [];
    series1y = [];
  }

  const allVals = [...seriesNow, ...series1w, ...series1m, ...series1y].filter(isNum);
  if (allVals.length < 2) {
    return <EmptyCard title="Treasury Yield Curve" subtitle="Yield curve observations unavailable." light={light} />;
  }

  const lo = Math.floor((Math.min(...allVals) - 0.15) * 4) / 4;
  const hi = Math.ceil((Math.max(...allVals) + 0.15) * 4) / 4;
  const n = labels.length;
  const W = 1220;
  const H = 560;
  const padL = 90;
  const padR = 200;
  const padT = 62;
  const padB = 64;
  const x = scaleLinear().domain([0, Math.max(1, n - 1)]).range([padL, W - padR]);
  const y = scaleLinear().domain([lo, hi]).range([H - padB, padT]);

  const morphedNow = seriesNow.map((v, i) => {
    const target = toNum(v);
    const prev = toNum(series1w[i]) ?? target;
    if (target === null || prev === null) return null;
    return interpolate(morph, [0, 1], [prev, target]);
  });

  const mkPath = (vals: (number | null)[]) => {
    let started = false;
    return vals
      .map((v, i) => {
        if (!isNum(v)) return "";
        const cmd = started ? "L" : "M";
        started = true;
        return `${cmd} ${x(i)} ${y(v)}`;
      })
      .filter(Boolean)
      .join(" ");
  };

  const lastIdx = n - 1;
  const endItems: { id: string; rawY: number; text: string; color: string }[] = [];
  if (isNum(seriesNow[lastIdx])) endItems.push({ id: "now", rawY: y(seriesNow[lastIdx] as number), text: `Now ${(seriesNow[lastIdx] as number).toFixed(2)}%`, color: p.teal });
  if (isNum(series1w[lastIdx])) endItems.push({ id: "1w", rawY: y(series1w[lastIdx] as number), text: `1W ${(series1w[lastIdx] as number).toFixed(2)}%`, color: p.muted });
  if (isNum(series1m[lastIdx])) endItems.push({ id: "1m", rawY: y(series1m[lastIdx] as number), text: `1M ${(series1m[lastIdx] as number).toFixed(2)}%`, color: p.blue });
  if (isNum(series1y[lastIdx])) endItems.push({ id: "1y", rawY: y(series1y[lastIdx] as number), text: `1Y ${(series1y[lastIdx] as number).toFixed(2)}%`, color: p.amber });
  const placedLabels = decollideY(endItems, 32, padT + 8, H - padB - 6);

  const cr = curveRegime ?? {};
  const crLabel = typeof cr.label === "string" ? cr.label : "Yield Curve";
  const spread2s10s = toNum(cr.spread_bp);
  const d2y = toNum(cr.d2y_bp);
  const d10y = toNum(cr.d10y_bp);
  const d3m = toNum(cr.d3m_bp);

  return (
    <div style={{ display: "flex", gap: 28, width: "100%", maxWidth: 1700, alignItems: "stretch" }}>
      <div
        style={{
          flex: 1.75,
          backgroundColor: p.panelBg,
          border: `1px solid ${p.panelBorder}`,
          borderRadius: 18,
          padding: "20px 24px",
        }}
      >
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 4 }}>
          <span style={{ fontSize: THEME.labelFont, fontWeight: 900, color: p.fg }}>
            U.S. Treasury Yield Curve (Morph: 1W → Now)
          </span>
          <span style={{ fontSize: 20, fontWeight: 700, color: p.muted }}>Evenly spaced tenors</span>
        </div>
        <svg width={W} height={H} viewBox={`0 0 ${W} ${H}`} style={{ width: "100%", height: "auto" }}>
          {y.ticks(5).map((t) => (
            <g key={t}>
              <line x1={padL} x2={W - padR} y1={y(t)} y2={y(t)} stroke={p.grid} strokeWidth={1.4} />
              <text x={padL - 14} y={y(t) + 7} textAnchor="end" fill={p.muted} fontSize={THEME.tickFont} fontWeight={700}>
                {t.toFixed(2)}%
              </text>
            </g>
          ))}
          {series1y.length >= 2 ? (
            <path d={mkPath(series1y)} fill="none" stroke={p.amber} strokeWidth={2.5} strokeDasharray="8 7" opacity={0.78} />
          ) : null}
          {series1m.length >= 2 ? (
            <path d={mkPath(series1m)} fill="none" stroke={p.blue} strokeWidth={2.6} strokeDasharray="3 6" opacity={0.85} />
          ) : null}
          {series1w.length >= 2 ? (
            <path d={mkPath(series1w)} fill="none" stroke={p.muted} strokeWidth={2.4} strokeDasharray="6 6" opacity={0.75} />
          ) : null}
          <path d={mkPath(morphedNow)} fill="none" stroke={p.teal} strokeWidth={5} strokeLinecap="round" strokeLinejoin="round" />

          {labels.map((lbl, i) => {
            const val = morphedNow[i];
            const hl = ["2Y", "10Y", "30Y"].includes(lbl);
            return (
              <g key={lbl}>
                {isNum(val) ? (
                  <circle cx={x(i)} cy={y(val)} r={hl ? 8 : 5} fill={hl ? p.teal : p.halo} stroke={p.teal} strokeWidth={3} />
                ) : null}
                {hl && i < lastIdx && isNum(val) ? (
                  <text
                    x={x(i)}
                    y={y(val) - 18}
                    textAnchor="middle"
                    fill={p.fg}
                    fontSize={22}
                    fontWeight={900}
                    style={{ paintOrder: "stroke", stroke: p.halo, strokeWidth: 5 }}
                  >
                    {val.toFixed(2)}%
                  </text>
                ) : null}
                <text x={x(i)} y={H - 22} textAnchor="middle" fill={hl ? p.fg : p.muted} fontSize={THEME.tickFont} fontWeight={hl ? 900 : 700}>
                  {lbl}
                </text>
              </g>
            );
          })}

          {placedLabels.map((lbl) => (
            <text key={lbl.id} x={W - padR + 18} y={lbl.y + 8} fill={lbl.color} fontSize={22} fontWeight={900}>
              {lbl.text}
            </text>
          ))}
        </svg>
      </div>

      {/* Right curve-regime panel */}
      <div
        style={{
          flex: 0.65,
          backgroundColor: p.panelBg,
          border: `1px solid ${p.panelBorder}`,
          borderRadius: 18,
          padding: "24px 26px",
          display: "flex",
          flexDirection: "column",
          justifyContent: "space-between",
        }}
      >
        <div>
          <div style={{ fontSize: 20, fontWeight: 700, color: p.muted, textTransform: "uppercase", letterSpacing: "0.06em" }}>
            Curve Regime
          </div>
          <div style={{ fontSize: 34, fontWeight: 900, color: p.teal, marginTop: 8, lineHeight: 1.15 }}>
            {crLabel}
          </div>
        </div>
        <div style={{ borderTop: `1px solid ${p.panelBorder}`, paddingTop: 16 }}>
          <div style={{ fontSize: 20, fontWeight: 700, color: p.muted }}>2s10s Spread</div>
          <div style={{ fontSize: 48, fontWeight: 900, color: (spread2s10s ?? 0) >= 0 ? p.fg : p.vermilion, marginTop: 4 }}>
            {fmtBp(spread2s10s)}
          </div>
        </div>
        <div style={{ borderTop: `1px solid ${p.panelBorder}`, paddingTop: 16, display: "flex", flexDirection: "column", gap: 10 }}>
          {[
            { k: "Δ 3M", v: d3m },
            { k: "Δ 2Y", v: d2y },
            { k: "Δ 10Y", v: d10y },
          ].map((row) => (
            <div key={row.k} style={{ display: "flex", justifyContent: "space-between", fontSize: 24, fontWeight: 800 }}>
              <span style={{ color: p.muted }}>{row.k}</span>
              <span style={{ color: (row.v ?? 0) <= 0 ? p.teal : p.amber }}>{fmtBp(row.v)}</span>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
};

// ─────────────────────────────────────────────────────────────────────────────
// 4. DecompBar — Act 3 10Y decomposition OR Act 6 metals comparison
// ─────────────────────────────────────────────────────────────────────────────

const METAL_KEYS = ["gold", "gdx", "gdxj", "silver", "copper", "aluminum"];
const METAL_LABELS: Record<string, string> = {
  gold: "Gold",
  gdx: "GDX",
  gdxj: "GDXJ",
  silver: "Silver",
  copper: "Copper",
  aluminum: "Aluminum",
};

export const DecompBar: React.FC<{
  decomp10y?: Record<string, unknown> | null;
  minersBeta?: Record<string, unknown> | null;
  instruments?: Record<string, InstrumentLike>;
  focusKeys?: string[];
  highlightSeries?: string[];
  light?: boolean;
}> = ({ decomp10y, minersBeta, instruments = {}, focusKeys = [], highlightSeries = [], light = false }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const p = getPalette(light);
  const sp = spring({ frame, fps, config: { damping: 16, stiffness: 95, overshootClamping: true } });

  const allKeys = [...focusKeys, ...highlightSeries].map((k) => k.toLowerCase());
  const isMetalsMode = allKeys.some((k) => METAL_KEYS.includes(k));

  if (isMetalsMode) {
    const chosen = focusKeys.filter((k) => METAL_KEYS.includes(k) && instruments[k]);
    const keys = chosen.length > 0 ? chosen : METAL_KEYS.filter((k) => instruments[k]);
    const rows = keys
      .map((k) => {
        const inst = instruments[k];
        return {
          key: k,
          label: METAL_LABELS[k] ?? inst?.label ?? k.toUpperCase(),
          last: toNum(inst?.last),
          chg1w: toNum(inst?.chg_1w) ?? 0,
          chgYtd: toNum(inst?.chg_ytd),
          rsi14: toNum(inst?.rsi14),
          beta: toNum(minersBeta?.[k]),
        };
      })
      .filter((r) => r.last !== null || Number.isFinite(r.chg1w));

    if (rows.length === 0) {
      return <EmptyCard title="Metals & Miners Comparison" subtitle="Metal price series unavailable." light={light} />;
    }

    const maxAbs = Math.max(8, ...rows.map((r) => Math.abs(r.chg1w))) * 1.18;
    const W = 1640;
    const barL = 440;
    const barR = 1130;
    const x = scaleLinear().domain([-maxAbs, maxAbs]).range([barL, barR]);
    const x0 = x(0);

    return (
      <div
        style={{
          width: "100%",
          maxWidth: 1700,
          backgroundColor: p.panelBg,
          border: `1px solid ${p.panelBorder}`,
          borderRadius: 18,
          padding: "24px 30px",
          display: "flex",
          flexDirection: "column",
          gap: 14,
        }}
      >
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <div style={{ fontSize: THEME.labelFont, fontWeight: 900, color: p.fg }}>
            Precious, Miners &amp; Industrial Metals · 1W Performance &amp; YTD
          </div>
          <div style={{ fontSize: 20, fontWeight: 700, color: p.muted }}>β = realized sensitivity vs Gold</div>
        </div>

        <svg width={W} height={rows.length * 76 + 52} viewBox={`0 0 ${W} ${rows.length * 76 + 52}`} style={{ width: "100%", height: "auto" }}>
          {/* Axis ticks */}
          {x.ticks(5).map((t) => (
            <g key={t}>
              <line x1={x(t)} x2={x(t)} y1={14} y2={rows.length * 76 + 6} stroke={t === 0 ? p.muted : p.grid} strokeWidth={t === 0 ? 2.4 : 1.3} strokeDasharray={t === 0 ? "none" : "4 5"} />
              <text x={x(t)} y={rows.length * 76 + 38} textAnchor="middle" fill={p.muted} fontSize={THEME.tickFont} fontWeight={700}>
                {t > 0 ? `+${t}%` : `${t}%`}
              </text>
            </g>
          ))}

          {rows.map((r, i) => {
            const rsp = Math.max(0, spring({ frame: frame - i * 4, fps, config: { damping: 16, stiffness: 110, overshootClamping: true } }));
            const yMid = 44 + i * 76;
            const endX = x(r.chg1w * rsp);
            const left = Math.min(x0, endX);
            const width = Math.max(4, Math.abs(endX - x0));
            const color = r.chg1w >= 0 ? p.teal : p.amber;
            const isHighlighted = highlightSeries.includes(r.key);

            return (
              <g key={r.key}>
                {/* Label + optional beta badge */}
                <text x={24} y={yMid + 8} fill={isHighlighted ? p.teal : p.fg} fontSize={THEME.labelFont} fontWeight={900}>
                  {r.label}
                </text>
                {r.beta !== null ? (
                  <g>
                    <rect x={238} y={yMid - 18} width={118} height={34} rx={8} fill={light ? "rgba(29,78,216,0.12)" : "rgba(96,165,250,0.18)"} stroke={p.blue} strokeWidth={1.6} />
                    <text x={297} y={yMid + 6} textAnchor="middle" fill={p.blue} fontSize={20} fontWeight={900}>
                      β {r.beta.toFixed(2)}×
                    </text>
                  </g>
                ) : null}

                {/* 1W bar */}
                <rect x={left} y={yMid - 20} width={width} height={40} rx={8} fill={color} opacity={0.92} />

                {/* 1W direct label */}
                <text
                  x={r.chg1w >= 0 ? endX + 12 : endX - 12}
                  y={yMid + 8}
                  textAnchor={r.chg1w >= 0 ? "start" : "end"}
                  fill={color}
                  fontSize={22}
                  fontWeight={900}
                  style={{ paintOrder: "stroke", stroke: p.halo, strokeWidth: 5 }}
                >
                  {r.chg1w >= 0 ? "▲ " : "▼ "}
                  {fmtSigned(r.chg1w, 2, "%")}
                </text>

                {/* Right stats: last price, YTD, RSI */}
                <text x={1180} y={yMid + 8} fill={p.fg} fontSize={24} fontWeight={800}>
                  {r.last !== null ? `$${r.last.toLocaleString("en-US", { minimumFractionDigits: r.last >= 100 ? 1 : 2, maximumFractionDigits: r.last >= 100 ? 1 : 2 })}` : "–"}
                </text>
                <text x={1350} y={yMid + 8} fill={(r.chgYtd ?? 0) >= 0 ? p.teal : p.vermilion} fontSize={23} fontWeight={900}>
                  YTD {fmtPct(r.chgYtd, 1)}
                </text>
                <text x={1525} y={yMid + 8} fill={(r.rsi14 ?? 50) <= 30 ? p.vermilion : p.muted} fontSize={20} fontWeight={700}>
                  {r.rsi14 !== null ? `RSI ${r.rsi14.toFixed(0)}` : ""}
                </text>
              </g>
            );
          })}
        </svg>
      </div>
    );
  }

  // Act 3 mode: 10Y Nominal = Real (TIPS) + Breakeven
  const nomLvl = toNum(instruments.ust10?.last);
  const realLvl = toNum(instruments.real10?.last);
  const beLvl = toNum(instruments.be10?.last);
  const nomBp = toNum(decomp10y?.nominal_bp) ?? toNum(instruments.ust10?.chg_1w);
  const realBp = toNum(decomp10y?.real_bp) ?? toNum(instruments.real10?.chg_1w);
  const beBp = toNum(decomp10y?.breakeven_bp) ?? toNum(instruments.be10?.chg_1w);
  const isPrelim = Boolean(instruments.ust10?.prelim || instruments.real10?.prelim);
  const fredNom1w = toNum(instruments.ust10?.chg_1w);

  if (nomLvl === null && nomBp === null) {
    return <EmptyCard title="10Y Yield Decomposition" subtitle="Nominal / Real / Breakeven data unavailable." light={light} />;
  }

  const posReal = Math.max(0, realLvl ?? 0);
  const posBe = Math.max(0, beLvl ?? 0);
  const hasNegReal = realLvl !== null && realLvl < 0;
  const stackTotal = Math.max(0.01, posReal + posBe);
  const realShare = realLvl !== null ? Math.min(1, posReal / stackTotal) : 0.5;
  const beShare = beLvl !== null ? Math.min(1, posBe / stackTotal) : 0.5;

  const dNom = nomBp ?? (realBp ?? 0) + (beBp ?? 0);
  const dReal = realBp ?? 0;
  const dBe = beBp ?? 0;
  const maxDelta = Math.max(1, Math.abs(dReal), Math.abs(dBe), Math.abs(dNom));

  return (
    <div
      style={{
        width: "100%",
        maxWidth: 1680,
        backgroundColor: p.panelBg,
        border: `1px solid ${p.panelBorder}`,
        borderRadius: 18,
        padding: "30px 38px",
        display: "flex",
        flexDirection: "column",
        gap: 32,
      }}
    >
      {/* Top: Level stack */}
      <div>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", marginBottom: 14 }}>
          <div style={{ fontSize: THEME.labelFont, fontWeight: 900, color: p.fg }}>
            10Y Treasury Level: Nominal = Real (TIPS) + Breakeven
          </div>
          <div style={{ fontSize: 40, fontWeight: 900, color: p.fg }}>
            {nomLvl !== null ? `${nomLvl.toFixed(2)}%` : "–"}
            {isPrelim ? <span style={{ fontSize: 22, color: p.amber, marginLeft: 10 }}>P·prelim</span> : null}
          </div>
        </div>
        <div style={{ height: 84, width: "100%", borderRadius: 14, overflow: "hidden", display: "flex", backgroundColor: p.subBg }}>
          <div
            style={{
              width: `${realShare * 100 * sp}%`,
              backgroundColor: p.teal,
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              color: light ? "#ffffff" : "#06201d",
              fontSize: 28,
              fontWeight: 900,
              whiteSpace: "nowrap",
              overflow: "hidden",
            }}
          >
            {sp > 0.3 && realLvl !== null && realShare >= 0.08 ? `Real ${realLvl.toFixed(2)}%` : ""}
          </div>
          <div
            style={{
              width: `${beShare * 100 * sp}%`,
              backgroundColor: p.blue,
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              color: light ? "#ffffff" : "#061529",
              fontSize: 28,
              fontWeight: 900,
              whiteSpace: "nowrap",
              overflow: "hidden",
            }}
          >
            {sp > 0.3 && beLvl !== null && beShare >= 0.08 ? `Breakeven ${beLvl.toFixed(2)}%` : ""}
          </div>
        </div>
        <div style={{ display: "flex", justifyContent: "space-between", fontSize: 22, fontWeight: 700, color: p.muted, marginTop: 10 }}>
          <span>{hasNegReal ? `Real TIPS negative (${realLvl!.toFixed(2)}%) — bar shows positive components only` : `Real share: ${(realShare * 100).toFixed(0)}% of nominal yield`}</span>
          <span>Breakeven share: {(beShare * 100).toFixed(0)}% implied inflation</span>
        </div>
      </div>

      {/* Bottom: Delta decomposition chips + bars */}
      <div style={{ borderTop: `1px solid ${p.panelBorder}`, paddingTop: 26 }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 18 }}>
          <div style={{ fontSize: THEME.labelFont, fontWeight: 900, color: p.fg }}>Weekly Change Decomposition (bp)</div>
          {fredNom1w !== null && Math.round(fredNom1w) !== Math.round(dNom) ? (
            <div style={{ fontSize: 20, fontWeight: 700, color: p.muted }}>
              Decomp {fmtBp(dNom)} (matched close) vs headline prelim {fmtBp(fredNom1w)}
            </div>
          ) : null}
        </div>
        <div style={{ display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gap: 24 }}>
          {[
            { label: "Real 10Y Δ", bp: dReal, color: p.teal, ytd: toNum(instruments.real10?.chg_ytd) },
            { label: "Breakeven Δ", bp: dBe, color: p.blue, ytd: toNum(instruments.be10?.chg_ytd) },
            { label: "Nominal 10Y Δ", bp: dNom, color: p.amber, ytd: toNum(instruments.ust10?.chg_ytd) },
          ].map((c, idx) => {
            const csp = Math.max(0, spring({ frame: frame - idx * 5, fps, config: { damping: 16, stiffness: 120, overshootClamping: true } }));
            const barW = Math.max(8, (Math.abs(c.bp) / maxDelta) * 100 * csp);
            return (
              <div
                key={c.label}
                style={{
                  backgroundColor: p.subBg,
                  border: `1px solid ${p.panelBorder}`,
                  borderTop: `5px solid ${c.color}`,
                  borderRadius: 14,
                  padding: "20px 24px",
                  display: "flex",
                  flexDirection: "column",
                  gap: 10,
                }}
              >
                <div style={{ fontSize: 22, fontWeight: 700, color: p.muted }}>{c.label}</div>
                <div style={{ fontSize: 48, fontWeight: 900, color: c.color }}>{fmtBp(c.bp)}</div>
                <div style={{ height: 14, width: "100%", borderRadius: 99, backgroundColor: p.grid, overflow: "hidden" }}>
                  <div style={{ height: "100%", width: `${barW}%`, backgroundColor: c.color, borderRadius: 99 }} />
                </div>
                <div style={{ fontSize: 20, fontWeight: 700, color: p.muted }}>
                  YTD: {fmtBp(c.ytd)}
                </div>
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
};

// ─────────────────────────────────────────────────────────────────────────────
// 5. SpreadDivergence — Credit OAS bars (bp) + CCC−BB decompression callout
// ─────────────────────────────────────────────────────────────────────────────

const OAS_ORDER = [
  { key: "ig_oas", label: "IG Corporate" },
  { key: "bb_oas", label: "BB Tier" },
  { key: "hy_oas", label: "HY Composite" },
  { key: "ccc_oas", label: "CCC & Lower" },
];

export const SpreadDivergence: React.FC<{
  instruments?: Record<string, InstrumentLike>;
  focusKeys?: string[];
  light?: boolean;
}> = ({ instruments = {}, focusKeys = [], light = false }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const p = getPalette(light);

  const filterSet = new Set(focusKeys.length > 0 ? focusKeys : OAS_ORDER.map((o) => o.key));
  const selected = OAS_ORDER.filter((o) => filterSet.has(o.key));
  const list = selected.length >= 2 ? selected : OAS_ORDER;

  const rows = list
    .map((o) => {
      const inst = instruments[o.key];
      const bp = oasToBp(inst);
      if (bp === null) return null;
      return {
        key: o.key,
        label: o.label,
        bp,
        chg1w: toNum(inst?.chg_1w),
        chgYtd: toNum(inst?.chg_ytd),
        color:
          o.key === "ig_oas"
            ? p.teal
            : o.key === "bb_oas"
              ? p.blue
              : o.key === "hy_oas"
                ? p.amber
                : p.vermilion,
      };
    })
    .filter((x): x is NonNullable<typeof x> => x !== null);

  if (rows.length === 0) {
    return <EmptyCard title="Credit Spread Divergence (OAS)" subtitle="Credit OAS instruments unavailable." light={light} />;
  }

  const maxBp = Math.max(400, Math.ceil(Math.max(...rows.map((r) => r.bp)) / 200) * 200);
  const bb = rows.find((r) => r.key === "bb_oas");
  const ccc = rows.find((r) => r.key === "ccc_oas");
  const decomp = bb && ccc ? ccc.bp - bb.bp : null;
  const decompYtd =
    bb && ccc && bb.chgYtd !== null && ccc.chgYtd !== null ? ccc.chgYtd - bb.chgYtd : null;

  const W = 1220;
  const padL = 220;
  const padR = 230;
  const rowH = 104;
  const H = rows.length * rowH + 64;
  const x = scaleLinear().domain([0, maxBp]).range([padL, W - padR]);

  return (
    <div style={{ display: "flex", gap: 28, width: "100%", maxWidth: 1700, alignItems: "stretch" }}>
      <div
        style={{
          flex: 1.75,
          backgroundColor: p.panelBg,
          border: `1px solid ${p.panelBorder}`,
          borderRadius: 18,
          padding: "24px 26px",
        }}
      >
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 8 }}>
          <span style={{ fontSize: THEME.labelFont, fontWeight: 900, color: p.fg }}>
            Credit OAS Ladder (Option-Adjusted Spread, bp)
          </span>
          <span style={{ fontSize: 20, fontWeight: 700, color: p.muted }}>Levels converted % → bp</span>
        </div>

        <svg width={W} height={H} viewBox={`0 0 ${W} ${H}`} style={{ width: "100%", height: "auto" }}>
          {x.ticks(5).map((t) => (
            <g key={t}>
              <line x1={x(t)} x2={x(t)} y1={14} y2={rows.length * rowH + 8} stroke={p.grid} strokeWidth={1.4} />
              <text x={x(t)} y={H - 18} textAnchor="middle" fill={p.muted} fontSize={THEME.tickFont} fontWeight={700}>
                {t.toLocaleString("en-US")}
              </text>
            </g>
          ))}

          {rows.map((r, i) => {
            const sp = Math.max(0, spring({ frame: frame - i * 5, fps, config: { damping: 16, stiffness: 105, overshootClamping: true } }));
            const yTop = 26 + i * rowH;
            const bw = Math.max(6, (x(r.bp) - x(0)) * sp);
            return (
              <g key={r.key}>
                <text x={padL - 18} y={yTop + 34} textAnchor="end" fill={p.fg} fontSize={THEME.labelFont} fontWeight={900}>
                  {r.label}
                </text>
                <rect x={x(0)} y={yTop + 6} width={bw} height={46} rx={10} fill={r.color} opacity={0.92} />
                <text x={x(0) + bw + 14} y={yTop + 38} fill={r.color} fontSize={28} fontWeight={900}>
                  {Math.round(r.bp).toLocaleString("en-US")} bp
                </text>
                <text x={x(0)} y={yTop + 76} fill={p.muted} fontSize={20} fontWeight={700}>
                  1W: {fmtBp(r.chg1w)} · YTD: {fmtBp(r.chgYtd)}
                </text>
              </g>
            );
          })}

          {/* Bracket line between BB and CCC */}
          {bb && ccc && decomp !== null ? (
            <g>
              <line x1={x(bb.bp)} x2={x(ccc.bp)} y1={14} y2={14} stroke={p.vermilion} strokeWidth={3} strokeDasharray="7 5" opacity={0.85} />
              <line x1={x(bb.bp)} x2={x(bb.bp)} y1={10} y2={24} stroke={p.vermilion} strokeWidth={3} opacity={0.85} />
              <line x1={x(ccc.bp)} x2={x(ccc.bp)} y1={10} y2={24} stroke={p.vermilion} strokeWidth={3} opacity={0.85} />
              <text
                x={(x(bb.bp) + x(ccc.bp)) / 2}
                y={19}
                textAnchor="middle"
                fill={p.vermilion}
                fontSize={20}
                fontWeight={900}
                style={{ paintOrder: "stroke", stroke: p.panelBg, strokeWidth: 8 }}
              >
                {Math.round(decomp).toLocaleString("en-US")} bp
              </text>
            </g>
          ) : null}
        </svg>
      </div>

      {/* CCC - BB decompression hero callout */}
      <div
        style={{
          flex: 0.72,
          backgroundColor: p.panelBg,
          border: `1px solid ${p.panelBorder}`,
          borderTop: `6px solid ${p.vermilion}`,
          borderRadius: 18,
          padding: "28px 30px",
          display: "flex",
          flexDirection: "column",
          justifyContent: "center",
          gap: 18,
        }}
      >
        <div style={{ fontSize: 22, fontWeight: 900, color: p.vermilion, textTransform: "uppercase", letterSpacing: "0.06em" }}>
          Decompression Gap
        </div>
        <div style={{ fontSize: 26, fontWeight: 800, color: p.muted }}>CCC − BB Spread</div>
        <div style={{ fontSize: THEME.heroFont, fontWeight: 900, color: p.fg, letterSpacing: "-0.03em", lineHeight: 1 }}>
          {decomp !== null ? `${Math.round(decomp).toLocaleString("en-US")}` : "–"}
          <span style={{ fontSize: 30, color: p.muted, marginLeft: 8 }}>bp</span>
        </div>
        {decompYtd !== null ? (
          <div style={{ fontSize: 24, fontWeight: 900, color: p.amber }}>
            ΔYTD: {fmtBp(decompYtd)}
          </div>
        ) : null}
        <div style={{ fontSize: 21, fontWeight: 600, color: p.muted, lineHeight: 1.4, borderTop: `1px solid ${p.panelBorder}`, paddingTop: 16 }}>
          Headline HY masks distress inside CCC &amp; lower credit tiers.
        </div>
      </div>
    </div>
  );
};

// ─────────────────────────────────────────────────────────────────────────────
// 6. CotPhaseQuadrant — price_contracts 2×2 (%) + separate UST yield strip (bp)
// ─────────────────────────────────────────────────────────────────────────────

type CotContract = {
  key?: string;
  label?: string;
  pctile_3y?: number | null;
  z_3y?: number | null;
  price_chg_4w?: number | null;
  chg_4w_pct_oi?: number | null;
  inverse_price?: boolean;
  quadrant?: string;
};

const SHORT_COT: Record<string, string> = {
  es_am: "ES Asset Mgrs",
  es_lev: "ES Lev Funds",
  ndx_lev: "NDX Lev Funds",
  gold_mm: "Gold MM",
  silver_mm: "Silver MM",
  copper_mm: "Copper MM",
  wti_mm: "WTI MM",
  jpy_lev: "JPY Lev",
  dxy_lev: "DXY Lev",
  vix_lev: "VIX Lev",
  ust2_lev: "2Y T-Note Lev",
  ust10_lev: "10Y T-Note Lev",
  ust30_lev: "30Y T-Bond Lev",
};

export const CotPhaseQuadrant: React.FC<{
  positioning?: { price_contracts?: unknown; yield_contracts?: unknown } | null;
  focusKeys?: string[];
  light?: boolean;
}> = ({ positioning, focusKeys = [], light = false }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const p = getPalette(light);

  const rawPrice = Array.isArray(positioning?.price_contracts) ? (positioning.price_contracts as CotContract[]) : [];
  const rawYield = Array.isArray(positioning?.yield_contracts) ? (positioning.yield_contracts as CotContract[]) : [];

  const focusSet = new Set(focusKeys);
  const priceFiltered = rawPrice.filter((c) => c.key && focusSet.has(c.key) && isNum(c.pctile_3y) && isNum(c.price_chg_4w));
  const priceContracts = (
    priceFiltered.length > 0
      ? priceFiltered
      : [...rawPrice]
          .filter((c) => isNum(c.pctile_3y) && isNum(c.price_chg_4w))
          .sort((a, b) => Math.abs(b.z_3y ?? 0) - Math.abs(a.z_3y ?? 0))
  ).slice(0, 4);

  const yieldContracts = rawYield.slice(0, 4);

  if (priceContracts.length === 0 && yieldContracts.length === 0) {
    return <EmptyCard title="CFTC Positioning Quadrant" subtitle="No positioning contracts available." light={light} />;
  }

  const W = 1040;
  const H = 560;
  const padL = 86;
  const padR = 60;
  const padT = 58;
  const padB = 64;

  const plotted = priceContracts.map((c) => {
    const rawY = c.price_chg_4w as number;
    // Flip sign for inverse-quoted contracts (e.g. jpy_lev tracks USD/JPY) so up = futures price up.
    const yVal = c.inverse_price ? -rawY : rawY;
    return {
      key: c.key ?? "",
      label: SHORT_COT[c.key ?? ""] ?? c.label ?? c.key ?? "",
      xPct: c.pctile_3y as number,
      yVal,
      inv: Boolean(c.inverse_price),
      quadrant: c.quadrant ?? "",
      z3y: toNum(c.z_3y),
    };
  });

  const maxY = Math.max(3, ...plotted.map((d) => Math.abs(d.yVal))) * 1.35;
  const x = scaleLinear().domain([0, 100]).range([padL, W - padR]);
  const y = scaleLinear().domain([-maxY, maxY]).range([H - padB, padT]);

  const colors = [p.teal, p.amber, p.blue, p.vermilion];

  return (
    <div style={{ display: "flex", gap: 26, width: "100%", maxWidth: 1700, alignItems: "stretch" }}>
      {/* Left 2×2 Price-Contract Quadrant (% only — NEVER mixed with bp) */}
      <div
        style={{
          flex: 1.55,
          backgroundColor: p.panelBg,
          border: `1px solid ${p.panelBorder}`,
          borderRadius: 18,
          padding: "20px 22px",
        }}
      >
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 4 }}>
          <span style={{ fontSize: THEME.labelFont, fontWeight: 900, color: p.fg }}>
            CFTC Positioning · Price Contracts (%)
          </span>
          <span style={{ fontSize: 20, fontWeight: 700, color: p.muted }}>4W Futures Price Δ vs 3Y %ile</span>
        </div>

        <svg width={W} height={H} viewBox={`0 0 ${W} ${H}`} style={{ width: "100%", height: "auto" }}>
          {/* Quadrant tinting */}
          <rect x={x(50)} y={padT} width={x(100) - x(50)} height={y(0) - padT} fill={light ? "rgba(15,118,110,0.06)" : "rgba(45,212,191,0.06)"} />
          <rect x={padL} y={y(0)} width={x(50) - padL} height={H - padB - y(0)} fill={light ? "rgba(185,28,28,0.06)" : "rgba(248,113,113,0.06)"} />

          {/* Axes */}
          <line x1={padL} x2={W - padR} y1={y(0)} y2={y(0)} stroke={p.muted} strokeDasharray="6 6" strokeWidth={2} />
          <line x1={x(50)} x2={x(50)} y1={padT} y2={H - padB} stroke={p.muted} strokeDasharray="6 6" strokeWidth={2} />
          <rect x={padL} y={padT} width={W - padL - padR} height={H - padT - padB} fill="none" stroke={p.panelBorder} strokeWidth={1.5} />

          {/* Quadrant labels */}
          <text x={W - padR - 14} y={padT + 30} textAnchor="end" fill={p.teal} fontSize={20} fontWeight={800}>CROWDED · RISING</text>
          <text x={padL + 14} y={padT + 30} fill={p.blue} fontSize={20} fontWeight={800}>LIGHT · RISING</text>
          <text x={W - padR - 14} y={H - padB - 14} textAnchor="end" fill={p.amber} fontSize={20} fontWeight={800}>CROWDED · FALLING</text>
          <text x={padL + 14} y={H - padB - 14} fill={p.vermilion} fontSize={20} fontWeight={800}>WASHED OUT · FALLING</text>

          {/* Ticks */}
          {[0, 25, 50, 75, 100].map((t) => (
            <text key={t} x={x(t)} y={H - 22} textAnchor="middle" fill={p.muted} fontSize={THEME.tickFont} fontWeight={700}>
              {t}
            </text>
          ))}
          {y.ticks(5).map((t) => (
            <text key={t} x={padL - 12} y={y(t) + 7} textAnchor="end" fill={p.muted} fontSize={THEME.tickFont} fontWeight={700}>
              {t > 0 ? `+${t.toFixed(0)}%` : `${t.toFixed(0)}%`}
            </text>
          ))}

          {/* Plotted dots + de-collided callouts (avoiding dots, peers, and x=50 dashed axis) */}
          {(() => {
            const axisX = x(50);
            const boxes: { x1: number; y1: number; x2: number; y2: number }[] = plotted.map((d) => {
              const cx = x(d.xPct);
              const cy = y(d.yVal);
              return { x1: cx - 18, y1: cy - 18, x2: cx + 18, y2: cy + 18 };
            });
            const hitsBox = (a: { x1: number; y1: number; x2: number; y2: number }, b: { x1: number; y1: number; x2: number; y2: number }) =>
              !(a.x2 < b.x1 || a.x1 > b.x2 || a.y2 < b.y1 || a.y1 > b.y2);

            const placed = plotted.map((d) => {
              const cx = x(d.xPct);
              const cy = y(d.yVal);
              const titleText = `${d.label}${d.inv ? " [inv. quote]" : ""}`;
              const subText = `${d.xPct.toFixed(0)}th · ${fmtSigned(d.yVal, 1, "%")} · ${d.quadrant}`;
              const textW = Math.max(titleText.length * 12.6, subText.length * 11.4) + 14;
              const candidates: { lx: number; ly: number; anchor: "start" | "end" | "middle" }[] = [
                { lx: cx, ly: cy - 54, anchor: "middle" },
                { lx: cx, ly: cy + 44, anchor: "middle" },
                { lx: cx + 20, ly: cy - 28, anchor: "start" },
                { lx: cx - 20, ly: cy - 28, anchor: "end" },
                { lx: cx + 20, ly: cy + 28, anchor: "start" },
                { lx: cx - 20, ly: cy + 28, anchor: "end" },
                { lx: cx, ly: cy - 108, anchor: "middle" },
                { lx: cx, ly: cy + 98, anchor: "middle" },
                { lx: cx + 20, ly: cy - 82, anchor: "start" },
                { lx: cx - 20, ly: cy - 82, anchor: "end" },
                { lx: cx + 20, ly: cy + 82, anchor: "start" },
                { lx: cx - 20, ly: cy + 82, anchor: "end" },
              ];
              // Score candidates: strongly prefer in-bounds + zero overlap + staying clear of x=50 dashed axis.
              let best = { lx: cx + 20, ly: cy - 28, anchor: "start" as "start" | "end" | "middle", box: { x1: cx, y1: cy, x2: cx + textW, y2: cy + 52 }, score: Infinity };
              for (let ci = 0; ci < candidates.length; ci++) {
                const c = candidates[ci];
                const x1 = c.anchor === "start" ? c.lx : c.anchor === "end" ? c.lx - textW : c.lx - textW / 2;
                const box = { x1, y1: c.ly - 20, x2: x1 + textW, y2: c.ly + 32 };
                const inBounds = box.x1 >= padL + 8 && box.x2 <= W - padR - 8 && box.y1 >= padT + 38 && box.y2 <= H - padB - 34;
                const overlapsCount = boxes.filter((b) => hitsBox(box, b)).length;
                const crossesAxis = box.x1 < axisX + 8 && box.x2 > axisX - 8;
                const score = (inBounds ? 0 : 1000) + overlapsCount * 250 + (crossesAxis ? 150 : 0) + ci;
                if (score < best.score) {
                  best = { lx: c.lx, ly: c.ly, anchor: c.anchor, box, score };
                }
              }
              boxes.push(best.box);
              return { d, cx, cy, titleText, subText, lx: best.lx, ly: best.ly, anchor: best.anchor };
            });

            return placed.map((item, i) => {
              const sp = Math.max(0, spring({ frame: frame - i * 6, fps, config: { damping: 14, stiffness: 120, overshootClamping: true } }));
              const col = colors[i % colors.length];
              return (
                <g key={item.d.key} opacity={sp}>
                  <circle cx={item.cx} cy={item.cy} r={14 * sp} fill={col} stroke={p.halo} strokeWidth={3} />
                  <text
                    x={item.lx}
                    y={item.ly}
                    textAnchor={item.anchor}
                    fill={p.fg}
                    fontSize={22}
                    fontWeight={900}
                    style={{ paintOrder: "stroke", stroke: p.halo, strokeWidth: 7, strokeLinejoin: "round" }}
                  >
                    {item.titleText}
                  </text>
                  <text
                    x={item.lx}
                    y={item.ly + 26}
                    textAnchor={item.anchor}
                    fill={col}
                    fontSize={20}
                    fontWeight={800}
                    style={{ paintOrder: "stroke", stroke: p.halo, strokeWidth: 7, strokeLinejoin: "round" }}
                  >
                    {item.subText}
                  </text>
                </g>
              );
            });
          })()}
        </svg>
      </div>

      {/* Right: Separate UST Yield Strip (bp ONLY — strictly separate axis!) */}
      <div
        style={{
          flex: 0.78,
          backgroundColor: p.panelBg,
          border: `1px solid ${p.panelBorder}`,
          borderRadius: 18,
          padding: "22px 24px",
          display: "flex",
          flexDirection: "column",
          gap: 16,
        }}
      >
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <span style={{ fontSize: 24, fontWeight: 900, color: p.fg }}>UST Yield Strip (bp)</span>
          <span
            style={{
              fontSize: 18,
              fontWeight: 900,
              color: p.blue,
              border: `1px solid ${p.blue}`,
              borderRadius: 6,
              padding: "3px 9px",
            }}
          >
            bp · sep. axis
          </span>
        </div>

        <div style={{ display: "flex", flexDirection: "column", gap: 18, flex: 1, justifyContent: "center" }}>
          {yieldContracts.map((yc, i) => {
            const sp = Math.max(0, spring({ frame: frame - i * 5 - 6, fps, config: { damping: 16, stiffness: 110, overshootClamping: true } }));
            const pct = toNum(yc.pctile_3y) ?? 0;
            const d4wBp = toNum(yc.price_chg_4w);
            const z3y = toNum(yc.z_3y);
            const hl = yc.key ? focusSet.has(yc.key) : false;
            return (
              <div
                key={yc.key ?? i}
                style={{
                  backgroundColor: p.subBg,
                  border: `${hl ? 2 : 1}px solid ${hl ? p.teal : p.panelBorder}`,
                  borderRadius: 12,
                  padding: "16px 18px",
                  opacity: sp,
                }}
              >
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                  <span style={{ fontSize: 22, fontWeight: 900, color: p.fg }}>
                    {SHORT_COT[yc.key ?? ""] ?? yc.label ?? yc.key}
                  </span>
                  {yc.inverse_price ? (
                    <span
                      style={{
                        fontSize: 17,
                        fontWeight: 900,
                        color: p.blue,
                        border: `1px solid ${p.blue}`,
                        borderRadius: 6,
                        padding: "2px 7px",
                      }}
                    >
                      inv. quote
                    </span>
                  ) : null}
                </div>
                <div style={{ height: 14, width: "100%", borderRadius: 99, backgroundColor: p.grid, marginTop: 12, overflow: "hidden" }}>
                  <div
                    style={{
                      height: "100%",
                      width: `${Math.max(2, Math.min(100, pct)) * sp}%`,
                      backgroundColor: pct >= 85 ? p.vermilion : pct <= 15 ? p.blue : p.amber,
                      borderRadius: 99,
                    }}
                  />
                </div>
                <div style={{ display: "flex", justifyContent: "space-between", marginTop: 10, fontSize: 20, fontWeight: 800 }}>
                  <span style={{ color: p.fg }}>{pct.toFixed(1)}th %ile</span>
                  <span style={{ color: p.amber }}>4W yld: {fmtBp(d4wBp)}</span>
                </div>
                <div style={{ display: "flex", justifyContent: "space-between", marginTop: 4, fontSize: 20, fontWeight: 700, color: p.muted }}>
                  <span>z {z3y !== null ? fmtSigned(z3y, 2) : "–"}</span>
                  <span>{yc.quadrant ?? ""}</span>
                </div>
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
};

// ─────────────────────────────────────────────────────────────────────────────
// 7. DiversificationScatter — corr_spx × vol_ann, bubble size = |max_dd_2y|
// ─────────────────────────────────────────────────────────────────────────────

type DivRow = {
  key: string;
  label?: string;
  corr?: Record<string, number | null>;
  vol_ann?: number | null;
  ret_1y?: number | null;
  max_dd_2y?: number | null;
};

const DIV_SHORT: Record<string, string> = {
  spx: "SPX",
  nifty: "Nifty 50",
  gold: "Gold",
  sx5e: "SX5E",
  n225: "Nikkei",
  kospi: "KOSPI",
  hsi: "Hang Seng",
  eem: "EEM",
  rut: "Russell 2K",
  ief: "IEF (7-10Y)",
  gdx: "GDX",
};

export const DiversificationScatter: React.FC<{
  diversification?: Record<string, unknown> | null;
  focusKeys?: string[];
  highlightSeries?: string[];
  light?: boolean;
}> = ({ diversification, focusKeys = [], highlightSeries = [], light = false }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const p = getPalette(light);

  const rawRows = Array.isArray(diversification?.rows) ? diversification.rows : [];
  const rows = rawRows
    .filter((r): r is DivRow => Boolean(r && typeof r === "object" && typeof (r as DivRow).key === "string"))
    .map((r) => ({
      key: r.key,
      label: DIV_SHORT[r.key] ?? r.label ?? r.key.toUpperCase(),
      corr: toNum(r.corr?.spx),
      vol: toNum(r.vol_ann),
      dd: Math.abs(toNum(r.max_dd_2y) ?? 10),
    }))
    .filter((r): r is { key: string; label: string; corr: number; vol: number; dd: number } => r.corr !== null && r.vol !== null);

  if (rows.length === 0) {
    return <EmptyCard title="Cross-Asset Diversification Scatter" subtitle="Diversification matrix unavailable." light={light} />;
  }

  const W = 1660;
  const H = 610;
  const padL = 96;
  const padR = 72;
  const padT = 68;
  const padB = 74;

  const maxVol = Math.max(40, Math.ceil(Math.max(...rows.map((r) => r.vol)) / 10) * 10);
  const minCorr = Math.min(...rows.map((r) => r.corr));
  const minX = Math.min(-0.32, Math.floor(minCorr * 5) / 5 - 0.1);
  const x = scaleLinear().domain([minX, 1.12]).range([padL, W - padR]);
  const y = scaleLinear().domain([0, maxVol]).range([H - padB, padT]);
  const rScale = (dd: number) => Math.max(12, Math.min(40, Math.sqrt(dd) * 5.2));

  const hlSet = new Set([...focusKeys, ...highlightSeries]);

  // Deterministic greedy label collision resolver
  const placedBoxes: { x1: number; y1: number; x2: number; y2: number }[] = rows.map((d) => {
    const rad = rScale(d.dd) + 4;
    return { x1: x(d.corr) - rad, y1: y(d.vol) - rad, x2: x(d.corr) + rad, y2: y(d.vol) + rad };
  });

  const labelPos: Record<string, { lx: number; ly: number; anchor: "start" | "end" | "middle"; nudged: boolean }> = {};
  const labelOrder = [...rows].sort((a, b) => Number(hlSet.has(b.key)) - Number(hlSet.has(a.key)) || b.dd - a.dd);

  const overlaps = (a: { x1: number; y1: number; x2: number; y2: number }, b: { x1: number; y1: number; x2: number; y2: number }) =>
    !(a.x2 < b.x1 || a.x1 > b.x2 || a.y2 < b.y1 || a.y1 > b.y2);

  for (const d of labelOrder) {
    const cx = x(d.corr);
    const cy = y(d.vol);
    const rad = rScale(d.dd);
    const textW = Math.max(78, d.label.length * 13.5 + 24);
    const textH = 30;
    const candidates: { dx: number; dy: number; anchor: "start" | "end" | "middle" }[] = [
      { dx: rad + 12, dy: 7, anchor: "start" },
      { dx: -(rad + 12), dy: 7, anchor: "end" },
      { dx: 0, dy: -(rad + 14), anchor: "middle" },
      { dx: 0, dy: rad + 26, anchor: "middle" },
      { dx: rad + 12, dy: -(rad + 6), anchor: "start" },
      { dx: -(rad + 12), dy: -(rad + 6), anchor: "end" },
      { dx: rad + 14, dy: rad + 18, anchor: "start" },
      { dx: -(rad + 14), dy: rad + 18, anchor: "end" },
      { dx: rad + 28, dy: -26, anchor: "start" },
      { dx: -(rad + 28), dy: 34, anchor: "end" },
    ];
    let best = { lx: cx + rad + 12, ly: cy + 7, anchor: "start" as "start" | "end" | "middle", box: { x1: cx, y1: cy, x2: cx + textW, y2: cy + textH }, nudged: false };
    for (let ci = 0; ci < candidates.length; ci++) {
      const c = candidates[ci];
      const lx = cx + c.dx;
      const ly = cy + c.dy;
      const x1 = c.anchor === "start" ? lx : c.anchor === "end" ? lx - textW : lx - textW / 2;
      const box = { x1, y1: ly - 22, x2: x1 + textW, y2: ly + 8 };
      const inBounds = box.x1 >= padL + 2 && box.x2 <= W - padR - 2 && box.y1 >= padT + 2 && box.y2 <= H - padB - 2;
      if (inBounds && placedBoxes.every((b) => !overlaps(box, b))) {
        best = { lx, ly, anchor: c.anchor, box, nudged: ci >= 4 };
        break;
      }
      if (ci === 0 && inBounds) {
        best = { lx, ly, anchor: c.anchor, box, nudged: false };
      }
    }
    placedBoxes.push(best.box);
    labelPos[d.key] = { lx: best.lx, ly: best.ly, anchor: best.anchor, nudged: best.nudged };
  }

  return (
    <div
      style={{
        width: "100%",
        maxWidth: 1700,
        backgroundColor: p.panelBg,
        border: `1px solid ${p.panelBorder}`,
        borderRadius: 18,
        padding: "18px 24px 12px",
      }}
    >
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 4 }}>
        <div style={{ fontSize: THEME.labelFont, fontWeight: 900, color: p.fg }}>
          Diversification Map · SPX Correlation × Annualized Volatility
        </div>
        <div style={{ display: "flex", gap: 18, alignItems: "center", fontSize: 20, fontWeight: 700, color: p.muted }}>
          <span>Bubble area = |Max DD 2Y|</span>
          <span style={{ color: p.teal }}>● Low corr (&lt;0.25)</span>
          <span style={{ color: p.amber }}>● High vol (≥35%)</span>
        </div>
      </div>

      <svg width={W} height={H} viewBox={`0 0 ${W} ${H}`} style={{ width: "100%", height: "auto" }}>
        {/* Axes grid */}
        {x.ticks(7).map((t) => (
          <g key={t}>
            <line
              x1={x(t)}
              x2={x(t)}
              y1={padT}
              y2={H - padB}
              stroke={Math.abs(t) < 0.001 ? p.teal : p.grid}
              strokeDasharray={Math.abs(t) < 0.001 ? "8 6" : "none"}
              strokeWidth={Math.abs(t) < 0.001 ? 2.6 : 1.3}
            />
            <text x={x(t)} y={H - 36} textAnchor="middle" fill={p.muted} fontSize={THEME.tickFont} fontWeight={700}>
              {t.toFixed(1)}
            </text>
          </g>
        ))}
        {y.ticks(6).map((t) => (
          <g key={t}>
            <line x1={padL} x2={W - padR} y1={y(t)} y2={y(t)} stroke={p.grid} strokeWidth={1.3} />
            <text x={padL - 14} y={y(t) + 7} textAnchor="end" fill={p.muted} fontSize={THEME.tickFont} fontWeight={700}>
              {t.toFixed(0)}%
            </text>
          </g>
        ))}

        {/* Axis titles */}
        <text x={(padL + W - padR) / 2} y={H - 8} textAnchor="middle" fill={p.fg} fontSize={22} fontWeight={800}>
          52W Correlation vs S&amp;P 500
        </text>
        <text x={padL} y={padT - 18} fill={p.fg} fontSize={22} fontWeight={800}>
          Ann. Vol (%)
        </text>

        {/* Bubbles */}
        {rows.map((d, i) => {
          const sp = Math.max(0, spring({ frame: frame - i * 2, fps, config: { damping: 15, stiffness: 110, overshootClamping: true } }));
          const isHl = hlSet.has(d.key) || d.key === "spx" || d.key === "ief";
          const fill = d.corr < 0.25 ? p.teal : d.vol >= 35 ? p.amber : p.blue;
          const cx = x(d.corr);
          const cy = y(d.vol);
          const rad = rScale(d.dd) * sp;
          const lp = labelPos[d.key];
          return (
            <g key={d.key}>
              {lp?.nudged ? (
                <line x1={cx} y1={cy} x2={lp.lx} y2={lp.ly - 6} stroke={p.muted} strokeWidth={1.2} opacity={0.6} />
              ) : null}
              <circle
                cx={cx}
                cy={cy}
                r={rad}
                fill={fill}
                fillOpacity={isHl ? 0.78 : 0.45}
                stroke={isHl ? p.fg : fill}
                strokeWidth={isHl ? 3 : 2}
              />
              {lp ? (
                <text
                  x={lp.lx}
                  y={lp.ly}
                  textAnchor={lp.anchor}
                  fill={isHl ? p.fg : p.muted}
                  fontSize={isHl ? 24 : 20}
                  fontWeight={isHl ? 900 : 700}
                  style={{ paintOrder: "stroke", stroke: p.halo, strokeWidth: 5, strokeLinejoin: "round" }}
                >
                  {d.label}
                </text>
              ) : null}
            </g>
          );
        })}

        {/* Bubble size reference legend */}
        <g transform={`translate(${W - padR - 266}, ${padT + 12})`}>
          <rect x={0} y={0} width={258} height={96} rx={10} fill={p.halo} stroke={p.panelBorder} strokeWidth={1.4} opacity={0.92} />
          <text x={14} y={26} fill={p.muted} fontSize={20} fontWeight={800}>|Max DD 2Y|</text>
          {[15, 30, 50].map((dd, i) => {
            const rad = rScale(dd) * 0.5;
            const cx = 32 + i * 80;
            return (
              <g key={dd}>
                <circle cx={cx} cy={62} r={rad} fill="none" stroke={p.muted} strokeWidth={1.8} />
                <text x={cx + rad + 5} y={69} fill={p.fg} fontSize={20} fontWeight={700}>{dd}%</text>
              </g>
            );
          })}
        </g>
      </svg>
    </div>
  );
};

// ─────────────────────────────────────────────────────────────────────────────
// 8. ThreadTimeline — W46→W52 persistent thread status strip
// ─────────────────────────────────────────────────────────────────────────────

type ThreadUpdate = { week?: string; status?: string; text?: string };
type ThreadItem = {
  id?: string;
  title?: string;
  status?: string;
  since?: string;
  updates?: ThreadUpdate[];
};

const THREAD_SHORT: Record<string, string> = {
  "fed-rate-repricing": "Fed repricing toward hikes",
  "nvidia-leadership-ai-split": "Nvidia shock splits AI trade",
  "ai-capex-debt-scrutiny": "AI capex & debt scrutiny",
  "gold-vs-real-yields": "Gold vs surging real yields",
  "cyclical-defensive-rotation": "Tech → cyclical/defensive",
  "india-fii-return-vs-china": "India inflows vs China stress",
  "global-tightening-wave": "Global tightening wave",
};

export const ThreadTimeline: React.FC<{
  threads?: unknown;
  light?: boolean;
}> = ({ threads, light = false }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const p = getPalette(light);

  const listRaw =
    threads && typeof threads === "object" && Array.isArray((threads as { threads?: unknown }).threads)
      ? ((threads as { threads: ThreadItem[] }).threads)
      : Array.isArray(threads)
        ? (threads as ThreadItem[])
        : [];
  const items = listRaw.filter((t) => t && typeof t === "object" && (t.id || t.title)).slice(0, 7);

  if (items.length === 0) {
    return <EmptyCard title="Persistent Macro Threads" subtitle="No active multi-week threads recorded." light={light} />;
  }

  const weekSet = new Set<string>();
  for (const t of items) {
    for (const u of t.updates ?? []) {
      if (typeof u.week === "string") weekSet.add(u.week);
    }
  }
  const weeks = Array.from(weekSet).sort().slice(-8);

  const statusMeta = (st: string | undefined) => {
    if (st === "escalating") {
      return {
        label: "ESC",
        full: "Escalating",
        glyph: "▲",
        fg: p.vermilion,
        bg: light ? "rgba(185,28,28,0.12)" : "rgba(248,113,113,0.2)",
      };
    }
    if (st === "building") {
      return {
        label: "BLD",
        full: "Building",
        glyph: "◆",
        fg: p.amber,
        bg: light ? "rgba(194,65,12,0.12)" : "rgba(251,146,60,0.2)",
      };
    }
    if (st === "fading") {
      return {
        label: "FAD",
        full: "Fading",
        glyph: "▼",
        fg: p.teal,
        bg: light ? "rgba(15,118,110,0.12)" : "rgba(45,212,191,0.18)",
      };
    }
    return {
      label: "STB",
      full: "Stable",
      glyph: "●",
      fg: p.blue,
      bg: light ? "rgba(29,78,216,0.11)" : "rgba(96,165,250,0.18)",
    };
  };

  const cols = `370px repeat(${Math.max(1, weeks.length)}, minmax(0, 1fr)) 164px`;

  return (
    <div
      style={{
        width: "100%",
        maxWidth: 1700,
        backgroundColor: p.panelBg,
        border: `1px solid ${p.panelBorder}`,
        borderRadius: 18,
        padding: "24px 28px",
        display: "flex",
        flexDirection: "column",
        gap: 12,
      }}
    >
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 4 }}>
        <div style={{ fontSize: THEME.labelFont, fontWeight: 900, color: p.fg }}>
          Multi-Week Narrative Threads · {weeks.length > 0 ? `${shortWeek(weeks[0])} → ${shortWeek(weeks[weeks.length - 1])}` : "Active"}
        </div>
        <div style={{ display: "flex", gap: 20, fontSize: 20, fontWeight: 800 }}>
          <span style={{ color: p.vermilion }}>▲ Escalating</span>
          <span style={{ color: p.amber }}>◆ Building</span>
          <span style={{ color: p.blue }}>● Stable</span>
          <span style={{ color: p.teal }}>▼ Fading</span>
        </div>
      </div>

      {/* Column headers */}
      <div style={{ display: "grid", gridTemplateColumns: cols, gap: 10, alignItems: "center", paddingBottom: 6, borderBottom: `1px solid ${p.panelBorder}` }}>
        <div style={{ fontSize: 20, fontWeight: 900, color: p.muted, textTransform: "uppercase", letterSpacing: "0.06em" }}>
          Thread
        </div>
        {weeks.map((wk, wi) => (
          <div
            key={wk}
            style={{
              textAlign: "center",
              fontSize: 20,
              fontWeight: wi === weeks.length - 1 ? 900 : 700,
              color: wi === weeks.length - 1 ? p.fg : p.muted,
            }}
          >
            {shortWeek(wk)}
          </div>
        ))}
        <div style={{ textAlign: "center", fontSize: 20, fontWeight: 900, color: p.muted, textTransform: "uppercase", letterSpacing: "0.06em" }}>
          Current
        </div>
      </div>

      {/* Thread lanes */}
      <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
        {items.map((t, ri) => {
          const sp = Math.max(0, spring({ frame: frame - ri * 4, fps, config: { damping: 16, stiffness: 120, overshootClamping: true } }));
          const byWeek = new Map<string, string>();
          for (const u of t.updates ?? []) {
            if (typeof u.week === "string" && typeof u.status === "string") {
              byWeek.set(u.week, u.status);
            }
          }
          const cur = statusMeta(t.status);
          const rawTitle = (t.id && THREAD_SHORT[t.id]) || t.title || t.id || "";
          const title = rawTitle.length > 36 ? `${rawTitle.slice(0, 35)}…` : rawTitle;

          return (
            <div
              key={t.id ?? ri}
              style={{
                display: "grid",
                gridTemplateColumns: cols,
                gap: 10,
                alignItems: "center",
                opacity: sp,
                transform: `translateX(${(1 - sp) * -18}px)`,
                padding: "4px 0",
              }}
            >
              <div style={{ display: "flex", flexDirection: "column" }}>
                <span style={{ fontSize: 22, fontWeight: 900, color: p.fg, whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
                  {title}
                </span>
                {t.since ? (
                  <span style={{ fontSize: 20, fontWeight: 700, color: p.muted }}>since {shortDate(t.since)}</span>
                ) : null}
              </div>

              {weeks.map((wk, wi) => {
                const st = byWeek.get(wk);
                const cellOp = interpolate(frame, [ri * 2 + wi * 2.2, ri * 2 + wi * 2.2 + 7], [0, 1], {
                  extrapolateLeft: "clamp",
                  extrapolateRight: "clamp",
                });
                if (!st) {
                  return (
                    <div key={wk} style={{ display: "flex", justifyContent: "center", opacity: cellOp }}>
                      <div style={{ width: 22, height: 2, borderTop: `2px dotted ${p.muted}`, opacity: 0.45 }} />
                    </div>
                  );
                }
                const sm = statusMeta(st);
                const isLast = wi === weeks.length - 1;
                return (
                  <div
                    key={wk}
                    style={{
                      opacity: cellOp,
                      height: 44,
                      borderRadius: 10,
                      backgroundColor: sm.bg,
                      border: `${isLast ? 2.5 : 1}px solid ${isLast ? sm.fg : "transparent"}`,
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "center",
                      gap: 5,
                      color: sm.fg,
                      fontSize: 20,
                      fontWeight: 900,
                    }}
                  >
                    <span>{sm.glyph}</span>
                    <span>{sm.label}</span>
                  </div>
                );
              })}

              <div
                style={{
                  height: 44,
                  borderRadius: 999,
                  backgroundColor: cur.bg,
                  border: `2px solid ${cur.fg}`,
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "center",
                  color: cur.fg,
                  fontSize: 20,
                  fontWeight: 900,
                }}
              >
                {cur.glyph} {cur.full}
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
};
