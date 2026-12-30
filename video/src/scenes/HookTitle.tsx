// Pure React+SVG scene — ZERO `remotion` imports.
import React from "react";
import type { HookTitleProps } from "../storyboardSchema";
import {
  clamp01,
  easeOutCubic,
  safePrefix,
  SCENE_COLORS,
  SCENE_FONTS,
  SCENE_H,
  SCENE_W,
  wrapText,
} from "./sceneTheme";

export const HookTitle: React.FC<{
  idPrefix: string;
  props: HookTitleProps;
  progress?: number;
  transparentBg?: boolean;
}> = ({ idPrefix, props, progress = 1, transparentBg = false }) => {
  const p = safePrefix(idPrefix);
  const t = easeOutCubic(clamp01(progress));
  const lines = wrapText(props.headline, 24, 3);
  const startY = SCENE_H / 2 - ((lines.length - 1) * 60) / 2 + 12;
  const shiftY = (1 - t) * 14;

  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      width="100%"
      viewBox={`0 0 ${SCENE_W} ${SCENE_H}`}
      role="img"
      aria-labelledby={`${p}_title ${p}_desc`}
      style={{ display: "block", fontFamily: SCENE_FONTS.sans }}
    >
      <title id={`${p}_title`}>{props.headline}</title>
      <desc id={`${p}_desc`}>{props.aria_desc ?? props.headline}</desc>
      {!transparentBg ? (
        <defs>
          <linearGradient id={`${p}_bg`} x1="0" y1="0" x2="1" y2="1">
            <stop offset="0%" stopColor={SCENE_COLORS.coldBg} />
            <stop offset="55%" stopColor="#262C28" />
            <stop offset="100%" stopColor="#1B1D1F" />
          </linearGradient>
        </defs>
      ) : null}
      {!transparentBg ? <rect x={0} y={0} width={SCENE_W} height={SCENE_H} fill={`url(#${p}_bg)`} /> : null}
      <g opacity={Math.max(0.01, t)} transform={`translate(0, ${shiftY.toFixed(2)})`}>
        {props.kicker ? (
          <text
            x={54}
            y={startY - 78}
            fill={SCENE_COLORS.coldAccent}
            fontFamily={SCENE_FONTS.sans}
            fontSize={14}
            fontWeight={700}
            letterSpacing="0.16em"
          >
            {props.kicker.toUpperCase()}
          </text>
        ) : null}
        <rect x={54} y={startY - 58} width={44} height={2.5} fill={SCENE_COLORS.coldAccent} />
        <text
          x={54}
          y={startY}
          fill={SCENE_COLORS.coldText}
          fontFamily={SCENE_FONTS.display}
          fontSize={52}
          fontWeight={700}
          letterSpacing="-0.015em"
        >
          {lines.map((line, i) => (
            <tspan key={i} x={54} dy={i === 0 ? 0 : 60}>
              {line}
            </tspan>
          ))}
        </text>
      </g>
    </svg>
  );
};
