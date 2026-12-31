// Pure React+SVG scene — ZERO `remotion` imports.
import React from "react";
import type { FlowWaterfallProps } from "../storyboardSchema";
import {
  clamp01,
  safePrefix,
  SCENE_COLORS,
  SCENE_FONTS,
  SCENE_H,
  SCENE_W,
  segProgress,
  wrapText,
} from "./sceneTheme";

type ComputedBar = {
  id: string;
  label: string;
  display: string;
  kind: FlowWaterfallProps["steps"][number]["kind"];
  sublabel?: string;
  highlight?: boolean;
  note?: string;
  low: number;
  high: number;
  runningAfter: number;
};

export const FlowWaterfall: React.FC<{
  idPrefix: string;
  headline: string;
  props: FlowWaterfallProps;
  progress?: number;
}> = ({ idPrefix, headline, props, progress = 1 }) => {
  const p = safePrefix(idPrefix);
  const prog = clamp01(progress);
  const steps = props.steps;

  // Compute waterfall floating bar intervals strictly from step values & kinds.
  let running = 0;
  const bars: ComputedBar[] = steps.map((s) => {
    const absV = Math.abs(s.value);
    let low = 0;
    let high = 0;
    if (s.kind === "start" || s.kind === "subtotal" || s.kind === "end") {
      low = 0;
      high = Math.max(0, s.value);
      running = s.value;
    } else if (s.kind === "subtract" || s.kind === "wedge") {
      high = Math.max(running, 0);
      low = Math.max(0, running - absV);
      running = Math.max(0, running - absV);
    } else {
      low = Math.max(0, running);
      high = running + absV;
      running = running + absV;
    }
    return { ...s, low, high, runningAfter: running };
  });

  const maxVal = Math.max(
    1,
    ...bars.map((b) => b.high),
    props.floor_line ? props.floor_line.value * 1.15 : 0,
  );
  const yMax = maxVal * 1.14;

  const padL = 36;
  const padR = 36;
  const calloutLines = props.callout ? wrapText(props.callout, 96, 2) : [];
  const plotTop = calloutLines.length >= 2 ? 128 : calloutLines.length === 1 ? 116 : 104;
  const plotBot = 336;
  const plotH = plotBot - plotTop;
  const plotW = SCENE_W - padL - padR;
  const slot = plotW / bars.length;
  const barW = Math.min(92, slot * 0.66);

  const yOf = (v: number) => plotBot - (Math.max(0, v) / yMax) * plotH;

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
      <desc id={`${p}_desc`}>{props.aria_desc ?? `${headline}. ${steps.map((s) => `${s.label} ${s.display}`).join(", ")}.`}</desc>
      <defs>
        <pattern
          id={`${p}_wedge_pat`}
          width={7}
          height={7}
          patternUnits="userSpaceOnUse"
          patternTransform="rotate(45)"
        >
          <rect width={7} height={7} fill={SCENE_COLORS.surface} />
          <line x1={0} y1={0} x2={0} y2={7} stroke="#B8BCC0" strokeWidth={1.6} />
        </pattern>
      </defs>

      <rect x={0} y={0} width={SCENE_W} height={SCENE_H} fill={SCENE_COLORS.paper} />

      {/* Title & subtitle callout (stacked cleanly — zero horizontal collision) */}
      <text
        x={padL}
        y={42}
        fill={SCENE_COLORS.ink}
        fontFamily={SCENE_FONTS.serif}
        fontSize={24}
        fontWeight={700}
        letterSpacing="-0.01em"
      >
        {headline}
      </text>
      {calloutLines.length > 0 ? (
        <text
          x={padL}
          y={66}
          fill={SCENE_COLORS.muted}
          fontSize={13.5}
          fontWeight={400}
          style={{ fontVariantNumeric: "tabular-nums" }}
        >
          {calloutLines.map((ln, i) => (
            <tspan key={i} x={padL} dy={i === 0 ? 0 : 17}>
              {ln}
            </tspan>
          ))}
        </text>
      ) : null}

      {/* Baseline */}
      <line x1={padL} y1={plotBot} x2={SCENE_W - padR} y2={plotBot} stroke={SCENE_COLORS.ink} strokeWidth={1.2} strokeOpacity={0.3} />

      {/* Subtle zero-gap connectors between sequential bars */}
      {bars.slice(0, -1).map((b, i) => {
        const next = bars[i + 1];
        const seg = segProgress(prog, i * 0.12, i * 0.12 + 0.35);
        const x1 = padL + i * slot + (slot + barW) / 2;
        const x2 = padL + (i + 1) * slot + (slot - barW) / 2;
        const connVal =
          next.kind === "subtotal" || next.kind === "end"
            ? next.high
            : b.kind === "subtract" || b.kind === "wedge"
              ? b.low
              : b.high;
        const yc = yOf(connVal);
        return (
          <line
            key={`conn_${b.id}`}
            x1={x1}
            y1={yc}
            x2={x1 + (x2 - x1) * seg}
            y2={yc}
            stroke={SCENE_COLORS.muted}
            strokeWidth={1.1}
            strokeDasharray="3 3"
            opacity={seg * 0.7}
          />
        );
      })}

      {/* Waterfall bars */}
      {bars.map((b, i) => {
        const t = segProgress(prog, i * 0.11, i * 0.11 + 0.34);
        const cx = padL + i * slot + slot / 2;
        const bx = cx - barW / 2;
        const yTop = yOf(b.high);
        const yBot = yOf(b.low);
        const fullH = Math.max(3, yBot - yTop);
        const h = fullH * t;
        const anchorY = b.kind === "subtract" || b.kind === "wedge" ? yTop : yBot - h;

        const fill =
          b.kind === "wedge"
            ? `url(#${p}_wedge_pat)`
            : b.kind === "subtract"
              ? b.highlight
                ? SCENE_COLORS.deviation
                : "#B87A6D"
              : b.kind === "add"
                ? SCENE_COLORS.accent
                : b.kind === "end"
                  ? SCENE_COLORS.accent
                  : b.kind === "subtotal"
                    ? "#4D5F54"
                    : SCENE_COLORS.ink;
        const stroke = b.kind === "wedge" ? SCENE_COLORS.muted : "none";
        const valColor =
          b.kind === "subtract" && b.highlight ? SCENE_COLORS.deviation : SCENE_COLORS.ink;
        const labelLines = wrapText(b.label, 14, 2);
        const subLines = b.sublabel ? wrapText(b.sublabel, 15, 2) : [];

        return (
          <g key={b.id}>
            <rect
              x={bx}
              y={anchorY}
              width={barW}
              height={h}
              rx={3}
              fill={fill}
              stroke={stroke}
              strokeWidth={b.kind === "wedge" ? 1 : 0}
              strokeDasharray={b.kind === "wedge" ? "3 2" : undefined}
            />
            <text
              x={cx}
              y={yTop - 10}
              textAnchor="middle"
              fill={valColor}
              fontFamily={SCENE_FONTS.serif}
              fontSize={16}
              fontWeight={700}
              opacity={t}
              style={{ fontVariantNumeric: "tabular-nums" }}
            >
              {b.display}
            </text>
            {b.note ? (
              <text
                x={cx}
                y={yTop - 28}
                textAnchor="middle"
                fill={b.highlight ? SCENE_COLORS.deviation : SCENE_COLORS.muted}
                fontSize={11.5}
                fontWeight={700}
                opacity={t}
                style={{ fontVariantNumeric: "tabular-nums" }}
              >
                {b.note}
              </text>
            ) : null}
            <text
              x={cx}
              y={plotBot + 22}
              textAnchor="middle"
              fill={SCENE_COLORS.ink}
              fontSize={13}
              fontWeight={700}
            >
              {labelLines.map((ln, li) => (
                <tspan key={li} x={cx} dy={li === 0 ? 0 : 15}>
                  {ln}
                </tspan>
              ))}
            </text>
            {subLines.length > 0 ? (
              <text
                x={cx}
                y={plotBot + 22 + labelLines.length * 15 + 3}
                textAnchor="middle"
                fill={SCENE_COLORS.muted}
                fontSize={11.5}
                fontWeight={400}
              >
                {subLines.map((ln, li) => (
                  <tspan key={li} x={cx} dy={li === 0 ? 0 : 14}>
                    {ln}
                  </tspan>
                ))}
              </text>
            ) : null}
          </g>
        );
      })}

      {/* Optional floor reference tick on target bar (e.g. 8% scarce reserves line) */}
      {props.floor_line
        ? (() => {
            const fl = props.floor_line;
            const yf = yOf(fl.value);
            const idx = Math.min(bars.length - 1, fl.bar_index ?? bars.length - 1);
            const cx = padL + idx * slot + slot / 2;
            const x1 = cx - barW / 2 - 8;
            const x2 = cx + barW / 2 + 8;
            const t = segProgress(prog, 0.55, 0.9);
            const labelW = Math.max(84, fl.label.length * 6.8 + 14);
            const placeLeft = x1 - labelW - 6 >= padL;
            const pillX = placeLeft ? x1 - labelW - 6 : x2 + 6;
            return (
              <g opacity={t}>
                <line
                  x1={x1}
                  y1={yf}
                  x2={x2}
                  y2={yf}
                  stroke={SCENE_COLORS.deviation}
                  strokeWidth={2}
                  strokeDasharray="4 3"
                />
                <rect
                  x={pillX}
                  y={yf - 10}
                  width={labelW}
                  height={20}
                  rx={4}
                  fill={SCENE_COLORS.paper}
                  stroke={SCENE_COLORS.deviation}
                  strokeWidth={0.8}
                  strokeOpacity={0.35}
                />
                <text
                  x={pillX + labelW / 2}
                  y={yf + 4}
                  textAnchor="middle"
                  fill={SCENE_COLORS.deviation}
                  fontSize={11.5}
                  fontWeight={700}
                >
                  {fl.label}
                </text>
              </g>
            );
          })()
        : null}

      {/* Minimal inline color key (strictly reflects step kinds present) */}
      {(() => {
        const hasStart = bars.some((b) => b.kind === "start");
        const hasAdd = bars.some((b) => b.kind === "add");
        const hasSub = bars.some((b) => b.kind === "subtract");
        const hasTotal = bars.some((b) => b.kind === "subtotal" || b.kind === "end");
        const hasWedge = bars.some((b) => b.kind === "wedge");
        const isLiquidityFlow = bars.some((b) =>
          /\b(reserves|net liquidity)\b/i.test(b.label),
        );
        const totalColor =
          hasAdd && bars.some((b) => b.kind === "subtotal") && !bars.some((b) => b.kind === "end")
            ? "#4D5F54"
            : SCENE_COLORS.accent;
        const items: { label: string; fill: string; stroke?: string }[] = [];
        if (hasStart) items.push({ label: "Start", fill: SCENE_COLORS.ink });
        if (hasAdd) items.push({ label: "Add", fill: SCENE_COLORS.accent });
        if (hasSub) items.push({ label: "Drain", fill: "#B87A6D" });
        if (hasTotal) {
          items.push({
            label: isLiquidityFlow ? "Net / Reserves" : "Subtotal / Total",
            fill: totalColor,
          });
        }
        if (hasWedge) {
          items.push({
            label: "Other liabilities",
            fill: `url(#${p}_wedge_pat)`,
            stroke: SCENE_COLORS.muted,
          });
        }
        let cursorX = 0;
        return (
          <g transform={`translate(${padL}, ${SCENE_H - 18})`}>
            {items.map((item) => {
              const x = cursorX;
              cursorX += 15 + Math.ceil(item.label.length * 6.8) + 22;
              return (
                <g key={item.label}>
                  <rect
                    x={x}
                    y={-9}
                    width={10}
                    height={10}
                    rx={2}
                    fill={item.fill}
                    stroke={item.stroke}
                    strokeWidth={item.stroke ? 0.8 : 0}
                  />
                  <text x={x + 15} y={0} fill={SCENE_COLORS.muted} fontSize={12}>
                    {item.label}
                  </text>
                </g>
              );
            })}
          </g>
        );
      })()}
    </svg>
  );
};
