import React from "react";
import { Easing, interpolate, spring, useCurrentFrame, useVideoConfig } from "remotion";
import { scaleLinear } from "d3-scale";
import { curveMonotoneX, line as d3Line } from "d3-shape";
import { THEME } from "../theme";

function clamp(v: number, lo: number, hi: number): number {
  return Math.max(lo, Math.min(hi, v));
}

export const RegimeGauge: React.FC<{ score: number; prevScore?: number | null; label: string; light?: boolean }> = ({
  score,
  prevScore = 0,
  label,
  light = false,
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const safeScore = Number.isFinite(score) ? clamp(score, -8, 8) : 0;
  const safePrev = typeof prevScore === "number" && Number.isFinite(prevScore) ? clamp(prevScore, -8, 8) : 0;
  const p = spring({ frame, fps, config: { damping: 18, stiffness: 90, overshootClamping: true } });
  const shown = clamp(interpolate(p, [0, 1], [safePrev, safeScore]), -8, 8);
  const rounded = Math.round(shown) || 0;
  const pct = (shown + 8) / 16;
  const radius = 210;
  const circ = Math.PI * radius;
  const fg = light ? THEME.paperText : THEME.darkText;
  const muted = light ? THEME.paperMuted : THEME.darkMuted;
  const accent =
    safeScore >= 3
      ? light ? THEME.paperTeal : THEME.teal
      : safeScore <= -3
        ? light ? THEME.paperVermilion : THEME.vermilion
        : light ? THEME.paperAmber : THEME.amber;

  return (
    <div style={{ display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center" }}>
      <svg width={520} height={300} viewBox="0 0 520 300">
        <path
          d="M 50 250 A 210 210 0 0 1 470 250"
          fill="none"
          stroke={light ? "rgba(15,23,42,0.12)" : "rgba(148,163,184,0.22)"}
          strokeWidth={30}
          strokeLinecap="round"
        />
        <path
          d="M 50 250 A 210 210 0 0 1 470 250"
          fill="none"
          stroke={accent}
          strokeWidth={30}
          strokeLinecap="round"
          strokeDasharray={`${circ}`}
          strokeDashoffset={`${circ * (1 - clamp(pct, 0.02, 1))}`}
        />
        <text x={260} y={196} textAnchor="middle" fill={fg} fontSize={88} fontWeight={900}>
          {rounded > 0 ? `+${rounded}` : `${rounded}`}/8
        </text>
        <text x={260} y={244} textAnchor="middle" fill={accent} fontSize={30} fontWeight={700}>
          {label}
        </text>
        <text x={56} y={288} fill={muted} fontSize={THEME.tickFont} fontWeight={700}>−8</text>
        <text x={450} y={288} textAnchor="end" fill={muted} fontSize={THEME.tickFont} fontWeight={700}>+8</text>
      </svg>
    </div>
  );
};

export const AnimatedLineChart: React.FC<{
  title: string;
  dates: string[];
  values: (number | null)[];
  color?: string;
  unit?: string;
  width?: number;
  height?: number;
  light?: boolean;
}> = ({ title, dates, values, color, unit = "", width = 1600, height = 500, light = false }) => {
  const frame = useCurrentFrame();
  const fg = light ? THEME.paperText : THEME.darkText;
  const muted = light ? THEME.paperMuted : THEME.darkMuted;
  const strokeColor = color ?? (light ? THEME.paperTeal : THEME.teal);

  const pts = values
    .map((v, i) => (typeof v === "number" && Number.isFinite(v) ? { i, v, d: dates[i] ?? "" } : null))
    .filter((x): x is { i: number; v: number; d: string } => x !== null);
  if (pts.length < 2) {
    return (
      <div
        style={{
          width: "100%",
          maxWidth: width,
          height: 240,
          borderRadius: 16,
          border: `1px solid ${light ? THEME.paperBorder : THEME.darkBorder}`,
          backgroundColor: light ? THEME.paperCard : THEME.darkPanel,
          display: "flex",
          flexDirection: "column",
          alignItems: "center",
          justifyContent: "center",
          color: muted,
          gap: 10,
        }}
      >
        <div style={{ fontSize: THEME.labelFont, fontWeight: 900, color: fg }}>{title}</div>
        <div style={{ fontSize: 22, fontWeight: 700 }}>Insufficient series observations to plot.</div>
      </div>
    );
  }

  const padL = 96;
  const padR = 165;
  const padT = 64;
  const padB = 56;
  const x = scaleLinear().domain([pts[0].i, pts[pts.length - 1].i]).range([padL, width - padR]);
  const vals = pts.map((p) => p.v);
  const lo = Math.min(...vals);
  const hi = Math.max(...vals);
  const span = Math.max(0.01, hi - lo);
  const y = scaleLinear().domain([lo - span * 0.12, hi + span * 0.12]).range([height - padB, padT]);

  const pathGen = d3Line<{ i: number; v: number }>()
    .x((d) => x(d.i))
    .y((d) => y(d.v))
    .curve(curveMonotoneX);
  const dStr = pathGen(pts) ?? "";
  const drawProg = interpolate(frame, [0, 36], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.out(Easing.cubic),
  });
  const last = pts[pts.length - 1];

  return (
    <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`}>
      <text x={padL} y={36} fill={fg} fontSize={THEME.labelFont} fontWeight={900}>{title}</text>
      {y.ticks(4).map((t) => (
        <g key={t}>
          <line x1={padL} x2={width - padR} y1={y(t)} y2={y(t)} stroke={light ? "rgba(15,23,42,0.12)" : "rgba(148,163,184,0.16)"} />
          <text x={padL - 14} y={y(t) + 7} textAnchor="end" fill={muted} fontSize={THEME.tickFont} fontWeight={700}>
            {t.toFixed(Math.abs(t) >= 100 ? 0 : 2)}{unit}
          </text>
        </g>
      ))}
      <path d={dStr} fill="none" stroke={strokeColor} strokeWidth={4} pathLength={1} strokeDasharray="1" strokeDashoffset={1 - drawProg} />
      {drawProg > 0.85 ? (
        <g>
          <circle cx={x(last.i)} cy={y(last.v)} r={8} fill={strokeColor} />
          <text x={x(last.i) + 16} y={y(last.v) + 9} fill={strokeColor} fontSize={THEME.labelFont} fontWeight={900}>
            {last.v.toFixed(Math.abs(last.v) >= 100 ? 0 : 2)}{unit}
          </text>
        </g>
      ) : null}
      <text x={padL} y={height - 16} fill={muted} fontSize={THEME.tickFont} fontWeight={700}>{pts[0].d}</text>
      <text x={width - padR} y={height - 16} textAnchor="end" fill={muted} fontSize={THEME.tickFont} fontWeight={700}>{last.d}</text>
    </svg>
  );
};

export const AnimatedWaterfall: React.FC<{
  bars: { label: string; value: number; isTotal?: boolean }[];
  width?: number;
  height?: number;
  light?: boolean;
}> = ({ bars, width = 1520, height = 480, light = false }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const fg = light ? THEME.paperText : THEME.darkText;
  const muted = light ? THEME.paperMuted : THEME.darkMuted;

  let running = 0;
  const laid = bars.map((b) => {
    const val = Number.isFinite(b.value) ? b.value : 0;
    const start = b.isTotal ? 0 : running;
    const end = b.isTotal ? val : running + val;
    if (!b.isTotal) running = end;
    return { ...b, value: val, start, end };
  });
  const rawLo = Math.min(0, ...laid.flatMap((b) => [b.start, b.end]));
  const rawHi = Math.max(0, ...laid.flatMap((b) => [b.start, b.end]));
  const span = Math.max(1, rawHi - rawLo);
  const pad = span * 0.14;
  const y = scaleLinear().domain([rawLo - pad, rawHi + pad]).range([height - 86, 56]);
  const slot = (width - 160) / Math.max(1, laid.length);

  return (
    <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`}>
      <line x1={80} x2={width - 80} y1={y(0)} y2={y(0)} stroke={muted} strokeWidth={2} />
      {laid.map((b, i) => {
        const sp = clamp(
          spring({ frame: frame - i * 8, fps, config: { damping: 18, stiffness: 120, overshootClamping: true } }),
          0,
          1,
        );
        const top = y(Math.max(b.start, b.end));
        const bot = y(Math.min(b.start, b.end));
        const h = Math.max(0, (bot - top) * sp);
        const bx = 100 + i * slot;
        const bw = slot * 0.62;
        const fill = b.isTotal
          ? light ? THEME.paperBlue : THEME.blue
          : b.value >= 0
            ? light ? THEME.paperTeal : THEME.teal
            : light ? THEME.paperAmber : THEME.amber;
        return (
          <g key={`${b.label}-${i}`}>
            {h > 0 ? (
              <rect x={bx} y={b.value >= 0 ? bot - h : top} width={bw} height={h} rx={8} fill={fill} opacity={0.94} />
            ) : null}
            <text
              x={bx + bw / 2}
              y={(b.value >= 0 ? top : bot) + (b.value >= 0 ? -14 : 32)}
              textAnchor="middle"
              fill={fg}
              fontSize={THEME.labelFont}
              fontWeight={900}
              opacity={sp}
            >
              {Math.abs(b.value) < 0.005 ? "0.00%" : b.value > 0 ? `+${b.value.toFixed(2)}%` : `−${Math.abs(b.value).toFixed(2)}%`}
            </text>
            <text x={bx + bw / 2} y={height - 34} textAnchor="middle" fill={muted} fontSize={22} fontWeight={700}>
              {b.label}
            </text>
          </g>
        );
      })}
    </svg>
  );
};
