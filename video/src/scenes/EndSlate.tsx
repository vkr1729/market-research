// Pure React+SVG scene — ZERO `remotion` imports.
import React from "react";
import type { StoryboardEndSlate } from "../storyboardSchema";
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

export const EndSlate: React.FC<{
  idPrefix: string;
  deskLabel: string;
  week: string;
  slate: StoryboardEndSlate;
  progress?: number;
}> = ({ idPrefix, deskLabel, week, slate, progress = 1 }) => {
  const p = safePrefix(idPrefix);
  const t = easeOutCubic(clamp01(progress));
  const sources = slate.sources.slice(0, 6);
  const slashIdx = slate.url.indexOf("/");
  const domain = slashIdx > 0 ? slate.url.slice(0, slashIdx) : slate.url;
  const path = slashIdx > 0 ? slate.url.slice(slashIdx) : "";
  const datesLines = wrapText(slate.data_dates_summary, 78, 2);

  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      width="100%"
      viewBox={`0 0 ${SCENE_W} ${SCENE_H}`}
      role="img"
      aria-labelledby={`${p}_title ${p}_desc`}
      style={{ display: "block", fontFamily: SCENE_FONTS.sans }}
    >
      <title id={`${p}_title`}>{`${deskLabel} · ${week} Sources`}</title>
      <desc id={`${p}_desc`}>{`${slate.url}. ${slate.data_dates_summary}`}</desc>

      <rect x={0} y={0} width={SCENE_W} height={SCENE_H} fill={SCENE_COLORS.paper} />

      <g opacity={Math.max(0.01, t)}>
        {/* Balanced full-width stack (680px usable across 800px canvas) */}
        <text
          x={60}
          y={76}
          fill={SCENE_COLORS.accent}
          fontSize={12.5}
          fontWeight={700}
          letterSpacing="0.16em"
        >
          {(slate.kicker || `${deskLabel} · ${week}`).toUpperCase()}
        </text>
        <rect x={60} y={90} width={44} height={2.5} fill={SCENE_COLORS.accent} />

        {slate.title ? (
          <text
            x={60}
            y={132}
            fill={SCENE_COLORS.ink}
            fontFamily={SCENE_FONTS.serif}
            fontSize={28}
            fontWeight={700}
            letterSpacing="-0.01em"
          >
            {slate.title}
          </text>
        ) : null}

        <text
          x={60}
          y={slate.title ? 168 : 138}
          fill={SCENE_COLORS.ink}
          fontFamily={SCENE_FONTS.serif}
          fontSize={slate.title ? 20 : 28}
          fontWeight={700}
        >
          <tspan fill={SCENE_COLORS.ink}>{domain}</tspan>
          {path ? <tspan fill={SCENE_COLORS.accent}>{path}</tspan> : null}
        </text>

        <text x={60} y={slate.title ? 202 : 178} fill={SCENE_COLORS.muted} fontSize={13.5}>
          {datesLines.map((ln, i) => (
            <tspan key={i} x={60} dy={i === 0 ? 0 : 18}>
              {ln}
            </tspan>
          ))}
        </text>

        <line x1={60} y1={242} x2={SCENE_W - 60} y2={242} stroke={SCENE_COLORS.rule} strokeWidth={1} />

        <text x={60} y={268} fill={SCENE_COLORS.muted} fontSize={11.5} fontWeight={700} letterSpacing="0.14em">
          SOURCES
        </text>

        {/* Balanced 2-col (3×2) Sources grid */}
        {(() => {
          const wrapped = sources.map((src) => ({
            src,
            lines: wrapText(src.name, 50, 2),
          }));
          const hasTwoLine = wrapped.some((w) => w.lines.length >= 2);
          const rowH = hasTwoLine ? 48 : 38;
          return wrapped.map(({ src, lines: nameLines }, idx) => {
            const col = idx % 2;
            const row = Math.floor(idx / 2);
            const x = col === 0 ? 60 : 416;
            const y = 298 + row * rowH;
            return (
              <g key={`${src.name}_${idx}`}>
                <text x={x} y={y} fill={SCENE_COLORS.ink} fontSize={13} fontWeight={700}>
                  {nameLines.map((ln, li) => (
                    <tspan key={li} x={x} dy={li === 0 ? 0 : 15}>
                      {ln}
                    </tspan>
                  ))}
                </text>
                {src.as_of ? (
                  <text
                    x={x}
                    y={y + nameLines.length * 15 + 1}
                    fill={SCENE_COLORS.muted}
                    fontSize={11.5}
                    style={{ fontVariantNumeric: "tabular-nums" }}
                  >
                    {src.as_of}
                  </text>
                ) : null}
              </g>
            );
          });
        })()}
      </g>
    </svg>
  );
};
