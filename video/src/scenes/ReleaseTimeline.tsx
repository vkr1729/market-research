// Pure React+SVG scene — ZERO `remotion` imports.
import React from "react";
import type { ReleaseTimelineProps } from "../storyboardSchema";
import {
  clamp01,
  safePrefix,
  SCENE_COLORS,
  SCENE_FONTS,
  SCENE_H,
  SCENE_W,
  segProgress,
  toneColor,
  wrapText,
} from "./sceneTheme";

export const ReleaseTimeline: React.FC<{
  idPrefix: string;
  headline: string;
  props: ReleaseTimelineProps;
  progress?: number;
}> = ({ idPrefix, headline, props, progress = 1 }) => {
  const p = safePrefix(idPrefix);
  const prog = clamp01(progress);
  const tAxis = segProgress(prog, 0, 0.35);
  const tPast = segProgress(prog, 0.15, 0.65);
  const tNext = segProgress(prog, 0.5, 0.92);

  const hasUpcoming = props.upcoming.length > 0;
  const padL = 44;
  const padR = 44;
  const axisY = 232;
  const dividerX = hasUpcoming ? 484 : SCENE_W - padR - 20;

  const pastSpanL = padL + 26;
  const pastSpanR = dividerX - 34;
  const pastCount = props.past.length;
  const pastX = (i: number) =>
    pastCount === 1 ? (pastSpanL + pastSpanR) / 2 : pastSpanL + (i / (pastCount - 1)) * (pastSpanR - pastSpanL);

  const upBoxW = SCENE_W - padR - dividerX;
  const upCount = props.upcoming.length;
  const upPadX = 16;
  const upTop = 148;
  const upAvailH = 192;
  const upStep = upCount > 0 ? upAvailH / upCount : upAvailH;

  const noteLines = props.note ? wrapText(props.note, 88, 2) : [];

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
          `${headline}. Released: ${props.past.map((e) => `${e.date} ${e.label}`).join(", ")}.`}
      </desc>
      <rect x={0} y={0} width={SCENE_W} height={SCENE_H} fill={SCENE_COLORS.paper} />

      <text
        x={padL}
        y={46}
        fill={SCENE_COLORS.ink}
        fontFamily={SCENE_FONTS.serif}
        fontSize={24}
        fontWeight={700}
        letterSpacing="-0.01em"
      >
        {headline}
      </text>

      {/* Subtle zone labels */}
      <text x={padL} y={96} fill={SCENE_COLORS.muted} fontSize={12} fontWeight={700} letterSpacing="0.12em">
        LATEST RELEASED DATA
      </text>
      {hasUpcoming ? (
        <text x={dividerX + 20} y={96} fill={SCENE_COLORS.deviation} fontSize={12} fontWeight={700} letterSpacing="0.12em">
          UPCOMING TURN
        </text>
      ) : null}

      {/* Highlighted upcoming zone tint */}
      {hasUpcoming ? (
        <rect
          x={dividerX}
          y={114}
          width={SCENE_W - padR - dividerX}
          height={236}
          rx={8}
          fill={SCENE_COLORS.deviationTint}
          opacity={tNext * 0.72}
        />
      ) : null}

      {/* Main horizontal axis (stops at divider when upcoming is a stacked list) */}
      <line
        x1={padL}
        y1={axisY}
        x2={padL + ((hasUpcoming ? dividerX : SCENE_W - padR) - padL) * tAxis}
        y2={axisY}
        stroke={SCENE_COLORS.muted}
        strokeWidth={2}
        strokeOpacity={0.55}
      />

      {/* Vertical "Today" divider */}
      {hasUpcoming ? (
        <g opacity={tAxis}>
          <line
            x1={dividerX}
            y1={116}
            x2={dividerX}
            y2={350}
            stroke={SCENE_COLORS.ink}
            strokeWidth={1.6}
            strokeDasharray="4 4"
            strokeOpacity={0.55}
          />
          <rect x={dividerX - 30} y={116} width={60} height={22} rx={11} fill={SCENE_COLORS.ink} />
          <text x={dividerX} y={131} textAnchor="middle" fill={SCENE_COLORS.paper} fontSize={11} fontWeight={700}>
            {props.divider_label}
          </text>
        </g>
      ) : null}

      {/* Past staggered nodes (alternating above/below for crisp zero-overlap legibility) */}
      {props.past.map((ev, i) => {
        const cx = pastX(i);
        const above = i % 2 === 0;
        const col = toneColor(ev.tone ?? "accent");
        const stemEnd = above ? axisY - 56 : axisY + 56;
        const textAnchor = i === 0 ? "start" : i === pastCount - 1 ? "end" : "middle";
        const tx = i === 0 ? cx - 6 : i === pastCount - 1 ? cx + 6 : cx;
        return (
          <g key={`past_${i}`} opacity={tPast}>
            <line x1={cx} y1={axisY} x2={cx} y2={stemEnd} stroke={col} strokeWidth={1.6} />
            <circle cx={cx} cy={axisY} r={6} fill={col} stroke={SCENE_COLORS.paper} strokeWidth={2} />
            <text
              x={tx}
              y={above ? stemEnd - 24 : stemEnd + 16}
              textAnchor={textAnchor}
              fill={col}
              fontFamily={SCENE_FONTS.serif}
              fontSize={15}
              fontWeight={700}
              style={{ fontVariantNumeric: "tabular-nums" }}
            >
              {ev.date}
            </text>
            <text
              x={tx}
              y={above ? stemEnd - 8 : stemEnd + 33}
              textAnchor={textAnchor}
              fill={SCENE_COLORS.ink}
              fontSize={13}
              fontWeight={700}
            >
              {ev.label}
            </text>
            {ev.detail ? (
              <text
                x={tx}
                y={above ? stemEnd - 41 : stemEnd + 49}
                textAnchor={textAnchor}
                fill={SCENE_COLORS.muted}
                fontSize={11.5}
              >
                {ev.detail}
              </text>
            ) : null}
          </g>
        );
      })}

      {/* Upcoming items as a clean stacked list (zero overlap for 1–5 items) */}
      {props.upcoming.map((ev, i) => {
        const col = toneColor(ev.tone ?? "deviation");
        const rowY = upTop + i * upStep;
        const maxLabelChars = Math.max(18, Math.floor((upBoxW - 96) / 6.6));
        const labelLines = wrapText(ev.label, maxLabelChars, 1);
        const detailLines = ev.detail && upCount <= 4 ? wrapText(ev.detail, maxLabelChars + 2, 1) : [];
        return (
          <g key={`up_${i}`} opacity={tNext}>
            {i > 0 ? (
              <line
                x1={dividerX + upPadX}
                y1={rowY - 6}
                x2={SCENE_W - padR - upPadX}
                y2={rowY - 6}
                stroke={SCENE_COLORS.rule}
                strokeWidth={0.8}
              />
            ) : null}
            <circle cx={dividerX + upPadX + 4} cy={rowY + 12} r={4} fill={SCENE_COLORS.cardWhite} stroke={col} strokeWidth={2} />
            <text
              x={dividerX + upPadX + 14}
              y={rowY + 16}
              fill={col}
              fontFamily={SCENE_FONTS.serif}
              fontSize={12}
              fontWeight={700}
              style={{ fontVariantNumeric: "tabular-nums" }}
            >
              {ev.date}
            </text>
            <text
              x={dividerX + upPadX + 74}
              y={rowY + 16}
              fill={SCENE_COLORS.ink}
              fontSize={12}
              fontWeight={700}
            >
              {labelLines[0] ?? ev.label}
            </text>
            {detailLines.length > 0 ? (
              <text
                x={dividerX + upPadX + 74}
                y={rowY + 31}
                fill={SCENE_COLORS.muted}
                fontSize={10.5}
              >
                {detailLines[0]}
              </text>
            ) : null}
          </g>
        );
      })}

      {/* Bottom explanatory note */}
      {noteLines.length > 0 ? (
        <g opacity={tNext}>
          <line x1={padL} y1={378} x2={SCENE_W - padR} y2={378} stroke={SCENE_COLORS.rule} strokeWidth={1} />
          <text x={padL} y={405} fill={SCENE_COLORS.muted} fontSize={14}>
            {noteLines.map((ln, i) => (
              <tspan key={i} x={padL} dy={i === 0 ? 0 : 19}>
                {ln}
              </tspan>
            ))}
          </text>
        </g>
      ) : null}
    </svg>
  );
};
