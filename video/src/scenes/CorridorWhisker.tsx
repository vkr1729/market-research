// Pure React+SVG scene — ZERO `remotion` imports.
import React from "react";
import type { CorridorWhiskerProps } from "../storyboardSchema";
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
  wrapText,
} from "./sceneTheme";

export const CorridorWhisker: React.FC<{
  idPrefix: string;
  headline: string;
  props: CorridorWhiskerProps;
  progress?: number;
}> = ({ idPrefix, headline, props, progress = 1 }) => {
  const p = safePrefix(idPrefix);
  const prog = clamp01(progress);
  const [dMin, dMax] = props.domain;
  const span = Math.max(1e-6, dMax - dMin);

  const tRuler = segProgress(prog, 0, 0.35);
  const tWhisker = segProgress(prog, 0.25, 0.65);
  const tOver = segProgress(prog, 0.55, 0.92);

  const xL = 72;
  const xR = SCENE_W - 72;
  const axisY = 238;
  const xOf = (v: number) => xL + (Math.max(dMin, Math.min(dMax, v)) - dMin) / span * (xR - xL);
  const ticks = niceTicks(dMin, dMax, 5);

  const xFloor = xOf(props.floor.value);
  const xCeil = xOf(props.ceiling.value);
  const xMed = xOf(props.median.value);
  const hasOverhang = Boolean(props.whisker && props.whisker.high > props.ceiling.value);
  const noteLines = props.note ? wrapText(props.note, 86, 2) : [];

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
          `${headline}. Floor ${props.floor.label}, median ${props.median.label}, ceiling ${props.ceiling.label}.`}
      </desc>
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

      {/* Operating corridor shaded band between floor and ceiling */}
      <g opacity={tRuler}>
        <rect
          x={Math.min(xFloor, xCeil)}
          y={axisY - 58}
          width={Math.abs(xCeil - xFloor)}
          height={116}
          rx={6}
          fill={SCENE_COLORS.accentTint}
        />
        {/* Baseline ruler */}
        <line x1={xL} y1={axisY} x2={xR} y2={axisY} stroke={SCENE_COLORS.rule} strokeWidth={2} />
        {ticks.map((tk) => {
          const tx = xOf(tk);
          const lbl = fmtTick(tk, props.unit);
          const anchor = tx + lbl.length * 3.8 > SCENE_W - 14 ? "end" : tx - lbl.length * 3.8 < 14 ? "start" : "middle";
          return (
            <g key={tk}>
              <line x1={tx} y1={axisY + 46} x2={tx} y2={axisY + 56} stroke={SCENE_COLORS.muted} strokeWidth={1} strokeOpacity={0.5} />
              <text
                x={tx}
                y={axisY + 76}
                textAnchor={anchor}
                fill={SCENE_COLORS.muted}
                fontSize={13}
                fontWeight={400}
                style={{ fontVariantNumeric: "tabular-nums" }}
              >
                {lbl}
              </text>
            </g>
          );
        })}

        {/* Floor boundary (skip duplicate numeric line when label already includes it) */}
        {(() => {
          const floorNum = fmtTick(props.floor.value, props.unit);
          const floorRaw = String(props.floor.value);
          const showFloorNum =
            !props.floor.label.includes(floorNum) &&
            !props.floor.label.includes(floorRaw) &&
            !(Number.isInteger(props.floor.value) && props.floor.label.includes(`${props.floor.value}.0`));
          return (
            <>
              <line x1={xFloor} y1={axisY - 76} x2={xFloor} y2={axisY + 56} stroke={SCENE_COLORS.accent} strokeWidth={2.5} strokeDasharray="5 3" />
              <text x={xFloor} y={showFloorNum ? axisY - 98 : axisY - 84} textAnchor="middle" fill={SCENE_COLORS.accent} fontSize={13} fontWeight={700}>
                {props.floor.label}
              </text>
              {showFloorNum ? (
                <text x={xFloor} y={axisY - 82} textAnchor="middle" fill={SCENE_COLORS.accent} fontFamily={SCENE_FONTS.serif} fontSize={16} fontWeight={700} style={{ fontVariantNumeric: "tabular-nums" }}>
                  {floorNum}
                </text>
              ) : null}
            </>
          );
        })()}

        {/* Ceiling boundary (skip duplicate numeric line when label already includes it) */}
        {(() => {
          const ceilNum = fmtTick(props.ceiling.value, props.unit);
          const ceilRaw = String(props.ceiling.value);
          const showCeilNum =
            !props.ceiling.label.includes(ceilNum) &&
            !props.ceiling.label.includes(ceilRaw) &&
            !(Number.isInteger(props.ceiling.value) && props.ceiling.label.includes(`${props.ceiling.value}.0`));
          return (
            <>
              <line x1={xCeil} y1={axisY - 76} x2={xCeil} y2={axisY + 56} stroke={SCENE_COLORS.muted} strokeWidth={2.5} strokeDasharray="5 3" />
              <text x={xCeil} y={showCeilNum ? axisY - 98 : axisY - 84} textAnchor="middle" fill={SCENE_COLORS.muted} fontSize={13} fontWeight={700}>
                {props.ceiling.label}
              </text>
              {showCeilNum ? (
                <text x={xCeil} y={axisY - 82} textAnchor="middle" fill={SCENE_COLORS.muted} fontFamily={SCENE_FONTS.serif} fontSize={16} fontWeight={700} style={{ fontVariantNumeric: "tabular-nums" }}>
                  {ceilNum}
                </text>
              ) : null}
            </>
          );
        })()}
      </g>

      {/* Distribution whisker (p1–p99) + optional IQR box */}
      {props.whisker
        ? (() => {
            const w = props.whisker;
            const xLow = xOf(w.low);
            const xHigh = xOf(w.high);
            const drawHigh = xMed + (xHigh - xMed) * tWhisker;
            const drawLow = xMed - (xMed - xLow) * tWhisker;
            return (
              <g>
                <line x1={drawLow} y1={axisY} x2={drawHigh} y2={axisY} stroke={SCENE_COLORS.ink} strokeWidth={2.4} />
                <line x1={drawLow} y1={axisY - 12} x2={drawLow} y2={axisY + 12} stroke={SCENE_COLORS.ink} strokeWidth={2.2} />
                <line x1={drawHigh} y1={axisY - 12} x2={drawHigh} y2={axisY + 12} stroke={hasOverhang ? SCENE_COLORS.deviation : SCENE_COLORS.ink} strokeWidth={2.4} />

                {/* Optional IQR box (p25–p75) */}
                {typeof w.iqr_low === "number" && typeof w.iqr_high === "number" ? (
                  <g opacity={tWhisker}>
                    <rect
                      x={xOf(w.iqr_low)}
                      y={axisY - 18}
                      width={Math.max(4, xOf(w.iqr_high) - xOf(w.iqr_low))}
                      height={36}
                      rx={4}
                      fill={SCENE_COLORS.cardWhite}
                      stroke={SCENE_COLORS.accent}
                      strokeWidth={2}
                    />
                    {w.iqr_label ? (
                      <text
                        x={(xOf(w.iqr_low) + xOf(w.iqr_high)) / 2}
                        y={axisY + 34}
                        textAnchor="middle"
                        fill={SCENE_COLORS.accent}
                        fontSize={12}
                        fontWeight={700}
                      >
                        {w.iqr_label}
                      </text>
                    ) : null}
                  </g>
                ) : null}

                {/* Whisker end labels */}
                <text x={xLow} y={axisY - 26} textAnchor="middle" fill={SCENE_COLORS.muted} fontSize={12.5} fontWeight={700} opacity={tWhisker} style={{ fontVariantNumeric: "tabular-nums" }}>
                  {w.low_label}
                </text>
                <text x={xHigh} y={axisY - 26} textAnchor="middle" fill={hasOverhang ? SCENE_COLORS.deviation : SCENE_COLORS.ink} fontSize={12.5} fontWeight={700} opacity={tWhisker} style={{ fontVariantNumeric: "tabular-nums" }}>
                  {w.high_label}
                </text>
              </g>
            );
          })()
        : null}

      {/* Highlighted overhang segment when tail prints above ceiling */}
      {hasOverhang && props.whisker ? (
        <g opacity={tOver}>
          <rect
            x={xCeil}
            y={axisY - 10}
            width={Math.max(4, xOf(props.whisker.high) - xCeil)}
            height={20}
            rx={3}
            fill={SCENE_COLORS.deviationTint}
            stroke={SCENE_COLORS.deviation}
            strokeWidth={2}
          />
          {props.overhang_label
            ? (() => {
                const overText = props.overhang_label;
                const pillW = Math.max(96, overText.length * 7.2 + 16);
                const overMidX = (xCeil + xOf(props.whisker.high)) / 2;
                const textEndX = Math.min(SCENE_W - 44, overMidX + 26);
                const pillX = textEndX - pillW;
                return (
                  <g>
                    <line
                      x1={overMidX}
                      y1={axisY + 14}
                      x2={overMidX}
                      y2={axisY + 34}
                      stroke={SCENE_COLORS.deviation}
                      strokeWidth={1.3}
                    />
                    <rect
                      x={pillX}
                      y={axisY + 37}
                      width={pillW}
                      height={20}
                      rx={3}
                      fill={SCENE_COLORS.paper}
                      stroke="none"
                    />
                    <text
                      x={textEndX - 8}
                      y={axisY + 51}
                      textAnchor="end"
                      fill={SCENE_COLORS.deviation}
                      fontSize={13}
                      fontWeight={700}
                    >
                      {overText}
                    </text>
                  </g>
                );
              })()
            : null}
        </g>
      ) : null}

      {/* Optional scored / 5d regular-day marker */}
      {props.scored_marker ? (
        <g opacity={tWhisker}>
          <polygon
            points={`${xOf(props.scored_marker.value)},${axisY + 10} ${xOf(props.scored_marker.value) - 6},${axisY + 20} ${xOf(props.scored_marker.value) + 6},${axisY + 20}`}
            fill={SCENE_COLORS.muted}
          />
          <text
            x={xOf(props.scored_marker.value) - 4}
            y={axisY + 114}
            textAnchor="middle"
            fill={SCENE_COLORS.muted}
            fontSize={12.5}
            fontWeight={700}
          >
            {props.scored_marker.label}
          </text>
          <line
            x1={xOf(props.scored_marker.value)}
            y1={axisY + 22}
            x2={xOf(props.scored_marker.value)}
            y2={axisY + 98}
            stroke={SCENE_COLORS.muted}
            strokeWidth={1}
            strokeDasharray="2 3"
          />
        </g>
      ) : null}

      {/* Median pin */}
      <g opacity={tRuler}>
        <circle cx={xMed} cy={axisY} r={8} fill={SCENE_COLORS.accent} stroke={SCENE_COLORS.cardWhite} strokeWidth={2.2} />
        <text
          x={xMed}
          y={axisY - 40}
          textAnchor="middle"
          fill={SCENE_COLORS.ink}
          fontFamily={SCENE_FONTS.serif}
          fontSize={17}
          fontWeight={700}
          style={{ fontVariantNumeric: "tabular-nums" }}
        >
          {props.median.label}
        </text>
      </g>

      {/* Plain-English nuance / segmentation note */}
      {noteLines.length > 0 ? (
        <g opacity={tOver}>
          <line x1={44} y1={376} x2={SCENE_W - 44} y2={376} stroke={SCENE_COLORS.rule} strokeWidth={1} />
          <text x={44} y={404} fill={SCENE_COLORS.muted} fontSize={14} fontWeight={400}>
            {noteLines.map((ln, i) => (
              <tspan key={i} x={44} dy={i === 0 ? 0 : 19}>
                {ln}
              </tspan>
            ))}
          </text>
        </g>
      ) : null}
    </svg>
  );
};
