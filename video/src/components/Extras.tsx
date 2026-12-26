import React from "react";
import { interpolate, spring, useCurrentFrame, useVideoConfig } from "remotion";
import { scaleLinear } from "d3-scale";
import { curveCatmullRom, line as d3Line } from "d3-shape";
import { THEME } from "../theme";

function clamp(v: number, lo: number, hi: number): number {
  return Math.max(lo, Math.min(hi, v));
}

export const AnimatedRRG: React.FC<{
  trails: Record<string, { label: string; rs_13w: number; rs_4w: number }[]>;
  highlightKeys: string[];
  width?: number;
  height?: number;
  light?: boolean;
}> = ({ trails, highlightKeys, width = 920, height = 560, light = false }) => {
  const frame = useCurrentFrame();
  const filtered: Record<string, { label: string; rs_13w: number; rs_4w: number }[]> = {};
  const keys = highlightKeys
    .filter((k) => {
      const arr = Array.isArray(trails[k])
        ? trails[k].filter((p) => Number.isFinite(p?.rs_13w) && Number.isFinite(p?.rs_4w))
        : [];
      if (arr.length >= 2) {
        filtered[k] = arr;
        return true;
      }
      return false;
    })
    .slice(0, 7);

  const allPts = keys.flatMap((k) => filtered[k]);
  if (allPts.length === 0) return null;

  const maxX = Math.max(5, ...allPts.map((p) => Math.abs(p.rs_13w))) * 1.18;
  const maxY = Math.max(5, ...allPts.map((p) => Math.abs(p.rs_4w))) * 1.18;
  const padL = 78;
  const padR = 96;
  const padT = 50;
  const padB = 72;
  const x = scaleLinear().domain([-maxX, maxX]).range([padL, width - padR]);
  const y = scaleLinear().domain([-maxY, maxY]).range([height - padB, padT]);

  const palette = light
    ? [THEME.paperTeal, THEME.paperBlue, THEME.paperAmber, THEME.paperVermilion, THEME.paperGold, "#6d28d9", "#0369a1"]
    : [THEME.teal, THEME.blue, THEME.amber, THEME.vermilion, THEME.gold, "#a78bfa", "#38bdf8"];
  const fg = light ? THEME.paperText : THEME.darkText;
  const muted = light ? THEME.paperMuted : THEME.darkMuted;
  const halo = light ? THEME.paperBg : THEME.darkBg;
  const prog = interpolate(frame, [0, 32], [0, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });

  const pathGen = d3Line<{ rs_13w: number; rs_4w: number }>()
    .x((p) => x(p.rs_13w))
    .y((p) => y(p.rs_4w))
    .curve(curveCatmullRom.alpha(0.5));

  // Simple greedy nudge so end labels never sit on top of each other.
  const placedLabels: { x: number; y: number }[] = [];
  const labelNodes = keys.map((k, idx) => {
    const pts = filtered[k];
    const end = pts[pts.length - 1];
    const ex = x(end.rs_13w);
    const ey = y(end.rs_4w);
    let ly = ey + 6;
    const lx = ex + 12;
    for (let attempt = 0; attempt < 5; attempt++) {
      const collides = placedLabels.some((p) => Math.abs(p.x - lx) < 76 && Math.abs(p.y - ly) < 24);
      if (!collides) break;
      ly += attempt % 2 === 0 ? -24 : 24;
    }
    placedLabels.push({ x: lx, y: ly });
    return { k, col: palette[idx % palette.length], start: pts[0], end, lx, ly };
  });

  return (
    <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`}>
      <rect x={x(0)} y={padT} width={width - padR - x(0)} height={y(0) - padT} fill={light ? "rgba(15,118,110,0.08)" : "rgba(45,212,191,0.08)"} />
      <rect x={padL} y={y(0)} width={x(0) - padL} height={height - padB - y(0)} fill={light ? "rgba(185,28,28,0.07)" : "rgba(248,113,113,0.08)"} />
      <line x1={padL} x2={width - padR} y1={y(0)} y2={y(0)} stroke={muted} strokeDasharray="6 6" />
      <line x1={x(0)} x2={x(0)} y1={padT} y2={height - padB} stroke={muted} strokeDasharray="6 6" />

      <text x={width - padR - 10} y={padT + 26} textAnchor="end" fill={light ? THEME.paperTeal : THEME.teal} fontSize={20} fontWeight={800}>LEADING</text>
      <text x={padL + 12} y={padT + 26} fill={light ? THEME.paperBlue : THEME.blue} fontSize={20} fontWeight={800}>IMPROVING</text>
      <text x={width - padR - 10} y={height - padB - 14} textAnchor="end" fill={light ? THEME.paperAmber : THEME.amber} fontSize={20} fontWeight={800}>WEAKENING</text>
      <text x={padL + 12} y={height - padB - 14} fill={light ? THEME.paperVermilion : THEME.vermilion} fontSize={20} fontWeight={800}>LAGGING</text>

      <text x={(padL + width - padR) / 2} y={height - 16} textAnchor="middle" fill={muted} fontSize={20} fontWeight={700}>
        RS-Ratio (13w vs S&amp;P 500)
      </text>
      <text x={22} y={(padT + height - padB) / 2} textAnchor="middle" fill={muted} fontSize={20} fontWeight={700} transform={`rotate(-90, 22, ${(padT + height - padB) / 2})`}>
        RS-Momentum (4w)
      </text>

      {/* Layer 1: ALL trail paths rendered underneath dots & labels */}
      <g>
        {keys.map((k, idx) => {
          const pts = filtered[k];
          const col = palette[idx % palette.length];
          const d = pathGen(pts) ?? "";
          return (
            <path
              key={`path-${k}`}
              d={d}
              fill="none"
              stroke={col}
              strokeWidth={4}
              strokeLinecap="round"
              pathLength={1}
              strokeDasharray="1"
              strokeDashoffset={1 - prog}
            />
          );
        })}
      </g>

      {/* Layer 2: Start tail dots + end markers */}
      <g>
        {labelNodes.map(({ k, col, start, end }) => (
          <g key={`dots-${k}`}>
            <circle cx={x(start.rs_13w)} cy={y(start.rs_4w)} r={4.5} fill={col} opacity={0.55} />
            {prog > 0.7 ? <circle cx={x(end.rs_13w)} cy={y(end.rs_4w)} r={8.5} fill={col} stroke={halo} strokeWidth={2} /> : null}
          </g>
        ))}
      </g>

      {/* Layer 3: ALL text labels strictly on top */}
      {prog > 0.7 ? (
        <g>
          {labelNodes.map(({ k, lx, ly }) => (
            <text
              key={`lbl-${k}`}
              x={lx}
              y={ly}
              fill={fg}
              fontSize={20}
              fontWeight={900}
              style={{ paintOrder: "stroke", stroke: halo, strokeWidth: 7, strokeLinejoin: "round" }}
            >
              {k.toUpperCase()}
            </text>
          ))}
        </g>
      ) : null}
    </svg>
  );
};

export const BreadthFunnel: React.FC<{
  buckets: { name: string; pct200: number; pct50: number }[];
  light?: boolean;
}> = ({ buckets, light = false }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const fg = light ? THEME.paperText : THEME.darkText;
  const muted = light ? THEME.paperMuted : THEME.darkMuted;
  const marker50Color = light ? THEME.paperBlue : THEME.blue;

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 28, width: "100%", maxWidth: 1400 }}>
      <div style={{ display: "flex", justifyContent: "flex-end", gap: 24, fontSize: 20, fontWeight: 700, color: muted }}>
        <span style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <span style={{ width: 16, height: 12, borderRadius: 3, backgroundColor: light ? THEME.paperTeal : THEME.teal, display: "inline-block" }} />
          % &gt; 200d MA
        </span>
        <span style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <span style={{ width: 4, height: 18, borderRadius: 2, backgroundColor: marker50Color, display: "inline-block" }} />
          % &gt; 50d MA marker
        </span>
      </div>
      {buckets.map((b, i) => {
        const sp = clamp(
          spring({ frame: frame - i * 8, fps, config: { damping: 18, stiffness: 100, overshootClamping: true } }),
          0,
          1,
        );
        const pct200 = Number.isFinite(b.pct200) ? clamp(b.pct200, 0, 100) : 0;
        const pct50 = Number.isFinite(b.pct50) ? clamp(b.pct50, 0, 100) : 0;
        const accent = pct200 >= 50 ? (light ? THEME.paperTeal : THEME.teal) : (light ? THEME.paperAmber : THEME.amber);

        return (
          <div key={`${b.name}-${i}`} style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            <div style={{ display: "flex", justifyContent: "space-between", fontSize: 28, fontWeight: 900, color: fg }}>
              <span>{b.name}</span>
              <span style={{ color: accent }}>
                {pct200.toFixed(0)}% &gt; 200d · <span style={{ color: marker50Color }}>{pct50.toFixed(0)}% &gt; 50d</span>
              </span>
            </div>
            <div style={{ position: "relative", height: 34, borderRadius: 10, backgroundColor: light ? "rgba(15,23,42,0.10)" : "rgba(148,163,184,0.16)", overflow: "visible" }}>
              <div
                style={{
                  height: "100%",
                  width: `${clamp(pct200 * sp, 0, 100)}%`,
                  backgroundColor: accent,
                  borderRadius: 10,
                }}
              />
              {/* 50-day breadth marker */}
              <div
                style={{
                  position: "absolute",
                  top: -5,
                  bottom: -5,
                  left: `${clamp(pct50 * sp, 0, 100)}%`,
                  width: 5,
                  transform: "translateX(-50%)",
                  borderRadius: 3,
                  backgroundColor: marker50Color,
                  boxShadow: light ? "0 0 0 2px #f3f4f1" : "0 0 0 2px #0b0e14",
                }}
              />
            </div>
          </div>
        );
      })}
    </div>
  );
};

export const CorrBreakBars: React.FC<{
  breaks: { label: string; c52: number; c13: number; z: number }[];
  light?: boolean;
}> = ({ breaks, light = false }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const width = 1480;
  const height = Math.max(260, breaks.length * 82 + 78);
  const x = scaleLinear().domain([-1, 1]).range([360, 1280]);
  const fg = light ? THEME.paperText : THEME.darkText;
  const muted = light ? THEME.paperMuted : THEME.darkMuted;
  const amber = light ? THEME.paperAmber : THEME.amber;
  const teal = light ? THEME.paperTeal : THEME.teal;

  return (
    <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`}>
      <line x1={x(0)} x2={x(0)} y1={36} y2={breaks.length * 82 + 44} stroke={muted} strokeDasharray="6 6" />
      <text x={x(-1)} y={24} fill={muted} fontSize={20} fontWeight={700}>−1.0</text>
      <text x={x(0)} y={24} textAnchor="middle" fill={muted} fontSize={20} fontWeight={700}>0.0</text>
      <text x={x(1)} y={24} textAnchor="end" fill={muted} fontSize={20} fontWeight={700}>+1.0</text>
      {breaks.map((b, i) => {
        const sp = clamp(
          spring({ frame: frame - i * 6, fps, config: { damping: 18, stiffness: 100, overshootClamping: true } }),
          0,
          1,
        );
        const y = 84 + i * 82;
        const c52 = Number.isFinite(b.c52) ? clamp(b.c52, -1, 1) : 0;
        const c13 = Number.isFinite(b.c13) ? clamp(b.c13, -1, 1) : 0;
        const z = Number.isFinite(b.z) ? b.z : 0;
        const curX = interpolate(sp, [0, 1], [x(c52), x(c13)]);
        return (
          <g key={`${b.label}-${i}`}>
            <text x={340} y={y + 7} textAnchor="end" fill={fg} fontSize={23} fontWeight={700}>{b.label}</text>
            <line x1={x(c52)} x2={curX} y1={y} y2={y} stroke={amber} strokeWidth={6} strokeLinecap="round" />
            <circle cx={x(c52)} cy={y} r={9} fill={muted} />
            <circle cx={curX} cy={y} r={11} fill={teal} />
            <text x={1305} y={y + 7} fill={teal} fontSize={21} fontWeight={900}>
              Δz {z >= 0 ? "+" : "−"}{Math.abs(z).toFixed(2)}
            </text>
          </g>
        );
      })}
    </svg>
  );
};

export const AnimatedHistogram: React.FC<{ values: number[]; light?: boolean }> = ({ values, light = false }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const finiteValues = values.filter((v) => typeof v === "number" && Number.isFinite(v));

  // 12 bins with overflow tail capture so |z| > 2.5 outliers never disappear.
  const bins = Array.from({ length: 12 }, (_, idx) => {
    const lo = -3 + idx * 0.5;
    const hi = lo + 0.5;
    let count: number;
    let label: string;
    if (idx === 0) {
      count = finiteValues.filter((v) => v < -2.5).length;
      label = "≤-2.5σ";
    } else if (idx === 11) {
      count = finiteValues.filter((v) => v >= 2.5).length;
      label = "≥+2.5σ";
    } else {
      count = finiteValues.filter((v) => v >= lo && v < hi).length;
      const mid = lo + 0.25;
      label = `${mid > 0 ? "+" : ""}${mid.toFixed(1)}σ`;
    }
    return { lo, hi, count, label, isTail: idx === 0 || idx === 11 || Math.abs(lo + 0.25) >= 2 };
  });

  const maxC = Math.max(1, ...bins.map((b) => b.count));
  const w = 1380;
  const h = 430;
  const bw = (w - 140) / bins.length;
  const amber = light ? THEME.paperAmber : THEME.amber;
  const teal = light ? THEME.paperTeal : THEME.teal;
  const muted = light ? THEME.paperMuted : THEME.darkMuted;

  return (
    <svg width={w} height={h} viewBox={`0 0 ${w} ${h}`}>
      {bins.map((b, i) => {
        const sp = clamp(
          spring({ frame: frame - i * 2, fps, config: { damping: 18, stiffness: 120, overshootClamping: true } }),
          0,
          1,
        );
        const bh = (b.count / maxC) * 300 * sp;
        const fill = b.isTail ? amber : teal;
        return (
          <g key={`${b.label}-${i}`}>
            <rect x={70 + i * bw + 6} y={350 - bh} width={bw - 12} height={Math.max(2, bh)} rx={6} fill={fill} opacity={0.92} />
            <text x={70 + i * bw + bw / 2} y={388} textAnchor="middle" fill={muted} fontSize={20} fontWeight={700}>
              {b.label}
            </text>
          </g>
        );
      })}
    </svg>
  );
};

export const EndSlateView: React.FC<{ dashboardUrl: string }> = ({ dashboardUrl }) => (
  <div style={{ width: "100%", height: "100%", padding: "90px 80px 180px", display: "flex", justifyContent: "space-between", alignItems: "flex-start" }}>
    <div style={{ maxWidth: 820 }}>
      <div style={{ fontSize: 22, fontWeight: 900, letterSpacing: "0.1em", color: THEME.paperTeal, textTransform: "uppercase" }}>
        Full Interactive Report &amp; Sources
      </div>
      <div style={{ fontSize: 56, fontWeight: 900, color: THEME.paperText, marginTop: 18, lineHeight: 1.12 }}>
        {dashboardUrl}
      </div>
      <p style={{ fontSize: 26, color: THEME.paperMuted, marginTop: 28, lineHeight: 1.45 }}>
        106-series cross-asset matrix, formulas, primary source URLs, and historical regime logs — updated every Saturday.
      </p>
      <div style={{ marginTop: 36, fontSize: 21, color: THEME.paperMuted, borderTop: `1px solid ${THEME.paperBorder}`, paddingTop: 20, lineHeight: 1.5 }}>
        <b>Disclosure:</b> Educational macro &amp; market-structure commentary only. Not investment advice or a solicitation.
        Narration and selected atmospheric visuals include AI-assisted synthetic media.
      </div>
    </div>
    {/* 2 clean empty YouTube End-Screen safe boxes (right side) */}
    <div style={{ display: "flex", flexDirection: "column", gap: 36, marginTop: 30 }}>
      <div style={{ width: 520, height: 292, borderRadius: 16, border: `2px dashed ${THEME.paperBorder}`, display: "flex", alignItems: "center", justifyContent: "center", color: THEME.paperMuted, fontSize: 20 }}>
        Next Episode
      </div>
      <div style={{ width: 520, height: 180, borderRadius: 16, border: `2px dashed ${THEME.paperBorder}`, display: "flex", alignItems: "center", justifyContent: "center", color: THEME.paperMuted, fontSize: 20 }}>
        Subscribe
      </div>
    </div>
  </div>
);
