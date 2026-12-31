// Pure React+SVG scene — ZERO `remotion` imports.
import React from "react";
import type { ThresholdScorecardProps } from "../storyboardSchema";
import {
  clamp01,
  safePrefix,
  SCENE_COLORS,
  SCENE_FONTS,
  SCENE_H,
  SCENE_W,
  segProgress,
  StateGlyph,
  stateMeta,
  wrapText,
} from "./sceneTheme";

export const ThresholdScorecard: React.FC<{
  idPrefix: string;
  headline: string;
  props: ThresholdScorecardProps;
  progress?: number;
}> = ({ idPrefix, headline, props, progress = 1 }) => {
  const p = safePrefix(idPrefix);
  const prog = clamp01(progress);
  const rows = props.rows.slice(0, 4);

  const padL = 44;
  const padR = 44;
  const tableW = SCENE_W - padL - padR;

  const colMetric = padL + 16;
  const colCurrent = padL + 298;
  const colTrigger = padL + 448;
  const colState = SCENE_W - padR - 14;

  const bannerText = props.banner?.trim() ? wrapText(props.banner, 80, 1)[0] ?? "" : "";
  const hasBanner = Boolean(bannerText);
  const verdictLines = props.verdict ? wrapText(props.verdict, 82, 2) : [];
  const headerY = hasBanner ? 116 : 94;
  const rowStartY = headerY + 26;
  const rowH = hasBanner && verdictLines.length > 0 ? 50 : rows.length <= 3 ? 66 : 58;
  const tableBot = rowStartY + rows.length * rowH;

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
          `${headline}. ${rows.map((r) => `${r.metric}: ${r.current} vs ${r.trigger}`).join("; ")}.`}
      </desc>
      <defs>
        <clipPath id={`${p}_card_clip`}>
          <rect x={padL} y={headerY - 12} width={tableW} height={tableBot - headerY + 12} rx={8} />
        </clipPath>
      </defs>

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

      {/* Optional warning banner (e.g. gold-metals out_of_domain) */}
      {hasBanner ? (
        <g>
          <rect x={padL} y={62} width={tableW} height={30} rx={5} fill={SCENE_COLORS.deviationTint} stroke="#CFAEA7" strokeWidth={1} />
          <text x={padL + 14} y={82} fill={SCENE_COLORS.deviation} fontSize={12.5} fontWeight={700}>
            {`▲  ${bannerText}`}
          </text>
        </g>
      ) : null}

      {/* Card container w/ clipped top rule */}
      <rect
        x={padL}
        y={headerY - 12}
        width={tableW}
        height={tableBot - headerY + 12}
        rx={8}
        fill={SCENE_COLORS.cardWhite}
      />
      <g clipPath={`url(#${p}_card_clip)`}>
        <rect x={padL} y={headerY - 12} width={tableW} height={3.5} fill={SCENE_COLORS.accent} />
      </g>
      <rect
        x={padL}
        y={headerY - 12}
        width={tableW}
        height={tableBot - headerY + 12}
        rx={8}
        fill="none"
        stroke={SCENE_COLORS.rule}
        strokeWidth={1}
      />

      {/* Column headers */}
      <text x={colMetric} y={headerY + 10} fill={SCENE_COLORS.muted} fontSize={11.5} fontWeight={700} letterSpacing="0.1em">
        METRIC
      </text>
      <text x={colCurrent} y={headerY + 10} fill={SCENE_COLORS.muted} fontSize={11.5} fontWeight={700} letterSpacing="0.1em">
        CURRENT
      </text>
      <text x={colTrigger} y={headerY + 10} fill={SCENE_COLORS.muted} fontSize={11.5} fontWeight={700} letterSpacing="0.1em">
        FLIP TRIGGER
      </text>
      <text x={colState} y={headerY + 10} textAnchor="end" fill={SCENE_COLORS.muted} fontSize={11.5} fontWeight={700} letterSpacing="0.1em">
        STATE
      </text>
      <line x1={padL} y1={rowStartY} x2={SCENE_W - padR} y2={rowStartY} stroke={SCENE_COLORS.rule} strokeWidth={1} />

      {/* Scorecard rows */}
      {rows.map((row, idx) => {
        const t = segProgress(prog, idx * 0.12, idx * 0.12 + 0.42);
        const ry = rowStartY + idx * rowH;
        const midY = ry + rowH / 2;
        const sm = stateMeta(row.state, row.status_label);
        const pillW = Math.max(92, sm.label.length * 7.6 + 30);
        const pillX = colState - pillW;
        const pillY = midY - 12;

        return (
          <g key={`${row.metric}_${idx}`} opacity={t}>
            {row.state === "deviation" ? (
              <rect x={padL + 1} y={ry + 1} width={tableW - 2} height={rowH - 2} fill={SCENE_COLORS.deviationTint} opacity={0.55} />
            ) : null}
            {idx > 0 ? (
              <line x1={padL + 12} y1={ry} x2={SCENE_W - padR - 12} y2={ry} stroke={SCENE_COLORS.rule} strokeWidth={1} />
            ) : null}

            <text
              x={colMetric}
              y={row.detail ? midY - 3 : midY + 5}
              fill={SCENE_COLORS.ink}
              fontSize={15}
              fontWeight={700}
            >
              {row.metric}
            </text>
            {row.detail ? (
              <text x={colMetric} y={midY + 15} fill={SCENE_COLORS.muted} fontSize={11.5}>
                {row.detail}
              </text>
            ) : null}

            <text
              x={colCurrent}
              y={midY + 6}
              fill={row.state === "deviation" ? SCENE_COLORS.deviation : SCENE_COLORS.ink}
              fontFamily={SCENE_FONTS.serif}
              fontSize={18}
              fontWeight={700}
              style={{ fontVariantNumeric: "tabular-nums" }}
            >
              {row.current}
            </text>

            <text
              x={colTrigger}
              y={midY + 5}
              fill={SCENE_COLORS.muted}
              fontSize={14}
              fontWeight={400}
              style={{ fontVariantNumeric: "tabular-nums" }}
            >
              {row.trigger}
            </text>

            <rect
              x={pillX}
              y={pillY}
              width={pillW}
              height={24}
              rx={12}
              fill={sm.bg}
              stroke={sm.border}
              strokeWidth={1}
            />
            <StateGlyph state={row.state} cx={pillX + 13} cy={midY} color={sm.color} size={3.8} />
            <text
              x={pillX + 23}
              y={midY + 4}
              fill={sm.color}
              fontSize={12}
              fontWeight={700}
            >
              {sm.label}
            </text>
          </g>
        );
      })}

      {/* Closing 1-line verdict */}
      {verdictLines.length > 0
        ? (() => {
            const ruleY = hasBanner ? tableBot + 18 : Math.max(tableBot + 24, 376);
            const textY = hasBanner ? ruleY + 26 : Math.max(tableBot + 50, 404);
            return (
              <g opacity={segProgress(prog, 0.55, 0.95)}>
                <line x1={padL} y1={ruleY} x2={SCENE_W - padR} y2={ruleY} stroke={SCENE_COLORS.rule} strokeWidth={1} />
                <text
                  x={padL}
                  y={textY}
                  fill={SCENE_COLORS.ink}
                  fontFamily={SCENE_FONTS.serif}
                  fontSize={15.5}
                  fontWeight={400}
                >
                  {verdictLines.map((ln, i) => (
                    <tspan key={i} x={padL} dy={i === 0 ? 0 : 21}>
                      {ln}
                    </tspan>
                  ))}
                </text>
              </g>
            );
          })()
        : null}
    </svg>
  );
};
