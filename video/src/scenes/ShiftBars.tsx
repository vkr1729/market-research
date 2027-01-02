// Pure React+SVG scene — ZERO `remotion` imports.
import React from "react";
import type { ShiftBarsProps } from "../storyboardSchema";
import {
  clamp01,
  fmtTick,
  niceTicks,
  safePrefix,
  SCENE_COLORS,
  SCENE_FONTS,
  SCENE_H,
  SCENE_W,
  segProgress,
  stateMeta,
  wrapText,
} from "./sceneTheme";

export const ShiftBars: React.FC<{
  idPrefix: string;
  headline: string;
  props: ShiftBarsProps;
  progress?: number;
}> = ({ idPrefix, headline, props, progress = 1 }) => {
  const p = safePrefix(idPrefix);
  const prog = clamp01(progress);
  const items = props.items.slice(0, 5);
  const [dMin, dMax] = props.domain;
  const span = Math.max(1e-6, dMax - dMin);

  const labelRight = 216;
  const plotL = 236;
  const plotR = SCENE_W - 138;
  const plotW = plotR - plotL;
  const topY = 104;
  const botY = 368;
  const rowH = (botY - topY) / Math.max(1, items.length);

  const xOf = (v: number) => plotL + ((Math.max(dMin, Math.min(dMax, v)) - dMin) / span) * plotW;
  const ticks = niceTicks(dMin, dMax, 4);

  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      width="100%"
      viewBox={`0 0 ${SCENE_W} ${SCENE_H}`}
      role="img"
      aria-labelledby={`${p}_title ${p}_desc`}
      style={{ display: "block", fontFamily: SCENE_FONTS.sans }}
    >
      <title id={`${p}_title`}>{headline}</title>
      <desc id={`${p}_desc`}>
        {props.aria_desc ??
          `${headline}. ${items.map((it) => `${it.label}: ${it.from_display ?? it.from} to ${it.to_display ?? it.to}`).join("; ")}.`}
      </desc>
      <defs>
        <marker id={`${p}_shift_arr`} viewBox="0 0 8 8" refX="7" refY="4" markerWidth="5.5" markerHeight="5.5" orient="auto">
          <path d="M 0 1 L 7 4 L 0 7 z" fill={SCENE_COLORS.ink} />
        </marker>
        <marker id={`${p}_shift_arr_dev`} viewBox="0 0 8 8" refX="7" refY="4" markerWidth="5.5" markerHeight="5.5" orient="auto">
          <path d="M 0 1 L 7 4 L 0 7 z" fill={SCENE_COLORS.deviation} />
        </marker>
      </defs>

      <rect x={0} y={0} width={SCENE_W} height={SCENE_H} fill={SCENE_COLORS.paper} />

      <text
        x={44}
        y={46}
        fill={SCENE_COLORS.ink}
        fontFamily={SCENE_FONTS.serif}
        fontSize={24}
        fontWeight={700}
        letterSpacing="-0.01em"
      >
        {headline}
      </text>

      {/* Inline key */}
      <g transform={`translate(${plotL}, 78)`}>
        <circle cx={6} cy={-4} r={4.5} fill={SCENE_COLORS.cardWhite} stroke={SCENE_COLORS.muted} strokeWidth={2} />
        <text x={16} y={0} fill={SCENE_COLORS.muted} fontSize={12.5} fontWeight={700}>
          {props.from_label}
        </text>
        <circle cx={96} cy={-4} r={5} fill={SCENE_COLORS.accent} />
        <text x={106} y={0} fill={SCENE_COLORS.ink} fontSize={12.5} fontWeight={700}>
          {props.to_label}
        </text>
      </g>

      {/* Vertical gridlines */}
      {ticks.map((tk) => {
        const tx = xOf(tk);
        return (
          <g key={tk}>
            <line x1={tx} y1={topY - 8} x2={tx} y2={botY} stroke={SCENE_COLORS.rule} strokeWidth={1} />
            <text
              x={tx}
              y={botY + 22}
              textAnchor="middle"
              fill={SCENE_COLORS.muted}
              fontSize={12}
              style={{ fontVariantNumeric: "tabular-nums" }}
            >
              {fmtTick(tk, props.unit)}
            </text>
          </g>
        );
      })}

      {/* Optional zero reference line */}
      {props.zero_line && dMin < 0 && dMax > 0 ? (
        <line
          x1={xOf(0)}
          y1={topY - 10}
          x2={xOf(0)}
          y2={botY}
          stroke={SCENE_COLORS.ink}
          strokeWidth={1.3}
          strokeDasharray="4 3"
          strokeOpacity={0.5}
        />
      ) : null}

      {items.map((it, idx) => {
        const t = segProgress(prog, idx * 0.1, idx * 0.1 + 0.45);
        const cy = topY + idx * rowH + rowH / 2;
        const xFrom = xOf(it.from);
        const xTo = xOf(it.to);
        const xCur = xFrom + (xTo - xFrom) * t;
        const sm = it.state ? stateMeta(it.state) : null;
        const accentCol = it.state === "deviation" ? SCENE_COLORS.deviation : SCENE_COLORS.accent;
        const arrowId = it.state === "deviation" ? `${p}_shift_arr_dev` : `${p}_shift_arr`;

        return (
          <g key={`${it.label}_${idx}`}>
            {idx > 0 ? (
              <line x1={44} y1={topY + idx * rowH} x2={SCENE_W - 44} y2={topY + idx * rowH} stroke={SCENE_COLORS.rule} strokeWidth={0.75} strokeOpacity={0.65} />
            ) : null}

            <text x={labelRight} y={it.note ? cy - 4 : cy + 5} textAnchor="end" fill={SCENE_COLORS.ink} fontSize={14} fontWeight={700}>
              {it.label}
            </text>
            {it.note ? (
              <text x={labelRight} y={cy + 12} textAnchor="end" fill={SCENE_COLORS.muted} fontSize={11.5}>
                {wrapText(it.note, 30, 2).map((ln, li) => (
                  <tspan key={li} x={labelRight} dy={li === 0 ? 0 : 13}>
                    {ln}
                  </tspan>
                ))}
              </text>
            ) : null}

            {props.mode === "dumbbell" ? (
              <g>
                {Math.abs(xCur - xFrom) > 10 ? (
                  <line
                    x1={xFrom}
                    y1={cy}
                    x2={xCur + (xTo > xFrom ? -7 : 7)}
                    y2={cy}
                    stroke={it.state === "deviation" ? SCENE_COLORS.deviation : SCENE_COLORS.ink}
                    strokeWidth={2.2}
                    markerEnd={`url(#${arrowId})`}
                  />
                ) : null}
                <circle cx={xFrom} cy={cy} r={5} fill={SCENE_COLORS.cardWhite} stroke={SCENE_COLORS.muted} strokeWidth={2} />
                <circle cx={xCur} cy={cy} r={6} fill={accentCol} stroke={SCENE_COLORS.cardWhite} strokeWidth={1.6} />
              </g>
            ) : (
              (() => {
                const anchorVal = dMin < 0 && dMax > 0 ? 0 : dMin;
                const xAnchor = xOf(anchorVal);
                const xEnd = xOf(it.to);
                const barW = Math.max(2, Math.abs(xEnd - xAnchor) * t);
                const barX = xEnd >= xAnchor ? xAnchor : xAnchor - barW;
                return (
                  <g>
                    <rect
                      x={barX}
                      y={cy - 11}
                      width={barW}
                      height={22}
                      rx={3}
                      fill={accentCol}
                    />
                    <line x1={xFrom} y1={cy - 15} x2={xFrom} y2={cy + 15} stroke={SCENE_COLORS.ink} strokeWidth={2} />
                  </g>
                );
              })()
            )}

            {/* Right delta / now summary */}
            <text
              x={plotR + 14}
              y={cy + 5}
              fill={sm ? sm.color : SCENE_COLORS.ink}
              fontFamily={SCENE_FONTS.serif}
              fontSize={14}
              fontWeight={700}
              opacity={t}
              style={{ fontVariantNumeric: "tabular-nums" }}
            >
              {it.delta_label ?? `${it.from_display ?? fmtTick(it.from, props.unit)} → ${it.to_display ?? fmtTick(it.to, props.unit)}`}
            </text>
          </g>
        );
      })}
    </svg>
  );
};
