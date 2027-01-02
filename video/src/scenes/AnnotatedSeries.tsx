// Pure React+SVG scene — ZERO `remotion` imports.
import React from "react";
import type { AnnotatedSeriesProps } from "../storyboardSchema";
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
  toneColor,
} from "./sceneTheme";

export const AnnotatedSeries: React.FC<{
  idPrefix: string;
  headline: string;
  props: AnnotatedSeriesProps;
  progress?: number;
}> = ({ idPrefix, headline, props, progress = 1 }) => {
  const p = safePrefix(idPrefix);
  const prog = clamp01(progress);
  const drawT = segProgress(prog, 0, 0.72);
  const annT = segProgress(prog, 0.45, 0.92);

  const labels = props.x_labels;
  const n = Math.max(2, labels.length);
  const allVals = props.series.flatMap((s) =>
    s.values.filter((v): v is number => typeof v === "number" && Number.isFinite(v)),
  );
  const threshVals = props.thresholds.map((th) => th.value);
  const driftVals = props.drift_line ? [props.drift_line.start_value, props.drift_line.end_value] : [];
  const rawMin = Math.min(...allVals, ...threshVals, ...driftVals, props.kind === "bar" ? 0 : Infinity);
  const rawMax = Math.max(...allVals, ...threshVals, ...driftVals, 1);
  const padSpan = Math.max(1e-4, rawMax - rawMin);
  const [yMin, yMax] = props.y_domain ?? [
    props.kind === "bar" ? Math.min(0, rawMin) : rawMin - padSpan * 0.14,
    rawMax + padSpan * 0.22,
  ];
  const ySpan = Math.max(1e-6, yMax - yMin);

  const ticks = niceTicks(yMin, yMax, 4);
  const maxTickLen = ticks.reduce((m, tk) => Math.max(m, fmtTick(tk, props.unit).length), 0);
  const padL = Math.min(104, Math.max(62, Math.ceil(maxTickLen * 7.2 + 20)));
  const hasRightEndLabels = props.kind === "line" && props.series.some((s) => s.end_label);
  const padR = hasRightEndLabels ? 124 : 46;
  const plotTop = 86;
  const plotBot = 368;
  const plotW = SCENE_W - padL - padR;
  const plotH = plotBot - plotTop;

  const xOf = (i: number) =>
    props.kind === "bar"
      ? padL + ((i + 0.5) / n) * plotW
      : padL + (i / (n - 1)) * plotW;
  const yOf = (v: number) => plotBot - ((v - yMin) / ySpan) * plotH;

  const xTickStep = props.x_mode === "tenor" && n <= 10 ? 1 : Math.max(1, Math.ceil(n / 7));

  // Precompute repulsed right-hand end labels (minGap = 15px) so flat multi-series curves never collide.
  const endLabels: { id: string; text: string; col: string; x: number; rawY: number; y: number }[] = [];
  if (props.kind === "line") {
    for (const s of props.series) {
      if (!s.end_label) continue;
      let lastPt: { x: number; y: number } | null = null;
      for (let i = s.values.length - 1; i >= 0; i--) {
        const v = s.values[i];
        if (typeof v === "number" && Number.isFinite(v)) {
          lastPt = { x: xOf(i), y: yOf(v) };
          break;
        }
      }
      if (lastPt) {
        endLabels.push({
          id: s.id,
          text: s.end_label,
          col: toneColor(s.color_role),
          x: lastPt.x,
          rawY: lastPt.y + 4.5,
          y: lastPt.y + 4.5,
        });
      }
    }
    endLabels.sort((a, b) => a.rawY - b.rawY);
    const minGap = 15;
    for (let i = 1; i < endLabels.length; i++) {
      if (endLabels[i].y - endLabels[i - 1].y < minGap) {
        endLabels[i].y = endLabels[i - 1].y + minGap;
      }
    }
    const maxY = plotBot + 4;
    if (endLabels.length > 0 && endLabels[endLabels.length - 1].y > maxY) {
      endLabels[endLabels.length - 1].y = maxY;
      for (let i = endLabels.length - 2; i >= 0; i--) {
        if (endLabels[i].y > endLabels[i + 1].y - minGap) {
          endLabels[i].y = endLabels[i + 1].y - minGap;
        }
      }
    }
  }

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
      <desc id={`${p}_desc`}>{props.aria_desc ?? `${headline} (${labels[0]} to ${labels[labels.length - 1]})`}</desc>
      <defs>
        <pattern id={`${p}_bar_hatch`} width={6} height={6} patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
          <rect width={6} height={6} fill={SCENE_COLORS.surface} />
          <line x1={0} y1={0} x2={0} y2={6} stroke={SCENE_COLORS.inactive} strokeWidth={1.6} />
        </pattern>
      </defs>

      <rect x={0} y={0} width={SCENE_W} height={SCENE_H} fill={SCENE_COLORS.paper} />

      <text
        x={44}
        y={44}
        fill={SCENE_COLORS.ink}
        fontFamily={SCENE_FONTS.serif}
        fontSize={24}
        fontWeight={700}
        letterSpacing="-0.01em"
      >
        {headline}
      </text>

      {/* Subtle horizontal gridlines */}
      {ticks.map((tk) => {
        const y = yOf(tk);
        return (
          <g key={tk}>
            <line x1={padL} y1={y} x2={SCENE_W - padR} y2={y} stroke={SCENE_COLORS.rule} strokeWidth={1} />
            <text
              x={padL - 10}
              y={y + 4.5}
              textAnchor="end"
              fill={SCENE_COLORS.muted}
              fontSize={12.5}
              style={{ fontVariantNumeric: "tabular-nums" }}
            >
              {fmtTick(tk, props.unit)}
            </text>
          </g>
        );
      })}

      {/* Horizontal threshold lines (drawn under bars; label pills rendered on top Z-layer below) */}
      {props.thresholds.map((th, idx) => {
        const y = yOf(th.value);
        const col = toneColor(th.tone);
        return (
          <line
            key={`th_line_${idx}`}
            x1={padL}
            y1={y}
            x2={SCENE_W - padR}
            y2={y}
            stroke={col}
            strokeWidth={1.6}
            strokeDasharray={th.dash ?? "6 4"}
            opacity={0.9}
          />
        );
      })}

      {/* Bar mode */}
      {props.kind === "bar" && props.series[0]
        ? (() => {
            const s = props.series[0];
            const hiSet = new Set(s.highlight_indices ?? []);
            const mutedSet = new Set(s.muted_indices ?? []);
            const slotW = plotW / n;
            const bw = Math.max(8, Math.min(48, slotW * 0.66));
            const baseZero = yOf(Math.max(yMin, Math.min(yMax, 0)));
            return (
              <g>
                {s.values.map((v, i) => {
                  if (v === null || !Number.isFinite(v)) return null;
                  const cx = xOf(i);
                  const topY = yOf(Math.max(0, v));
                  const botY = yOf(Math.min(0, v));
                  const fullH = Math.max(2, botY - topY);
                  const h = fullH * drawT;
                  const isMuted = mutedSet.has(i);
                  const isHi = hiSet.has(i);
                  const fill = isMuted
                    ? `url(#${p}_bar_hatch)`
                    : isHi
                      ? SCENE_COLORS.deviation
                      : toneColor(s.color_role);
                  return (
                    <rect
                      key={`bar_${i}`}
                      x={cx - bw / 2}
                      y={v >= 0 ? baseZero - h : baseZero}
                      width={bw}
                      height={h}
                      rx={2}
                      fill={fill}
                      stroke={isMuted ? SCENE_COLORS.muted : "none"}
                      strokeWidth={isMuted ? 1.2 : 0}
                      strokeDasharray={isMuted ? "3 2" : undefined}
                    />
                  );
                })}
              </g>
            );
          })()
        : null}

      {/* Line mode (supports multi-series date OR tenor curves) */}
      {props.kind === "line"
        ? props.series.map((s) => {
            const col = toneColor(s.color_role);
            const pts = s.values
              .map((v, i) => (typeof v === "number" && Number.isFinite(v) ? { i, x: xOf(i), y: yOf(v), v } : null))
              .filter((x): x is { i: number; x: number; y: number; v: number } => x !== null);
            if (pts.length === 0) return null;
            const pathD = pts
              .map((pt, idx) => `${idx === 0 ? "M" : "L"} ${pt.x.toFixed(1)} ${pt.y.toFixed(1)}`)
              .join(" ");
            const clipX = padL + plotW * drawT;
            const clipId = `${p}_line_clip_${safePrefix(s.id)}`;
            return (
              <g key={s.id}>
                <defs>
                  <clipPath id={clipId}>
                    <rect x={padL - 4} y={plotTop - 12} width={Math.max(0, clipX - padL + 10)} height={plotH + 24} />
                  </clipPath>
                </defs>
                <path
                  d={pathD}
                  fill="none"
                  stroke={col}
                  strokeWidth={s.color_role === "accent" || s.color_role === "deviation" ? 2.8 : 2}
                  strokeDasharray={s.dash}
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  clipPath={`url(#${clipId})`}
                />
                {pts.length <= 16 || s.highlight_indices ? (
                  pts
                    .filter((_, idx) => (s.highlight_indices ? s.highlight_indices.includes(idx) : idx === pts.length - 1))
                    .map((pt) => (
                      <circle
                        key={`pt_${s.id}_${pt.i}`}
                        cx={pt.x}
                        cy={pt.y}
                        r={4.2}
                        fill={col}
                        stroke={SCENE_COLORS.cardWhite}
                        strokeWidth={1.5}
                        opacity={drawT}
                      />
                    ))
                ) : null}
              </g>
            );
          })
        : null}

      {/* Vertically repulsed direct end labels */}
      {endLabels.map((lbl) => (
        <g key={`endlbl_${lbl.id}`} opacity={annT}>
          {Math.abs(lbl.y - lbl.rawY) > 4 ? (
            <line
              x1={lbl.x + 4}
              y1={lbl.rawY - 4.5}
              x2={lbl.x + 9}
              y2={lbl.y - 4}
              stroke={lbl.col}
              strokeWidth={0.9}
              strokeOpacity={0.55}
            />
          ) : null}
          <text
            x={lbl.x + 11}
            y={lbl.y}
            fill={lbl.col}
            fontSize={12.5}
            fontWeight={700}
            style={{ fontVariantNumeric: "tabular-nums" }}
          >
            {lbl.text}
          </text>
        </g>
      ))}

      {/* Optional dashed drift projection line */}
      {props.drift_line ? (
        <g opacity={annT}>
          <line
            x1={xOf(props.drift_line.start_index)}
            y1={yOf(props.drift_line.start_value)}
            x2={xOf(props.drift_line.end_index)}
            y2={yOf(props.drift_line.end_value)}
            stroke={SCENE_COLORS.muted}
            strokeWidth={1.8}
            strokeDasharray="5 4"
          />
          <text
            x={xOf(props.drift_line.end_index)}
            y={yOf(props.drift_line.end_value) - 8}
            textAnchor="end"
            fill={SCENE_COLORS.muted}
            fontSize={12}
            fontWeight={700}
          >
            {props.drift_line.label}
          </text>
        </g>
      ) : null}

      {/* Threshold label pills rendered ABOVE bars, vertically repulsed so close thresholds never overlap */}
      {(() => {
        const pills = props.thresholds.map((th, idx) => {
          const y = yOf(th.value);
          const col = toneColor(th.tone);
          const pillW = Math.max(82, th.label.length * 6.9 + 14);
          let pillX = padL + 6;
          if (props.kind === "bar" && props.series[0]) {
            const vals = props.series[0].values;
            const labelTopVal = th.value + (26 / Math.max(1, plotH)) * ySpan;
            const annIndices = new Set(props.annotations.map((a) => a.index));
            let bestStart = 0;
            let bestLen = 0;
            let curStart = 0;
            let curLen = 0;
            for (let i = 0; i < vals.length; i++) {
              const v = vals[i];
              const isClear =
                !annIndices.has(i) &&
                (v === null || !Number.isFinite(v) || v < labelTopVal);
              if (isClear) {
                if (curLen === 0) curStart = i;
                curLen += 1;
                if (curLen > bestLen) {
                  bestLen = curLen;
                  bestStart = curStart;
                }
              } else {
                curLen = 0;
              }
            }
            if (bestLen > 0) {
              const midCenter = xOf(bestStart + (bestLen - 1) / 2);
              pillX = Math.max(padL + 4, Math.min(SCENE_W - padR - pillW - 4, midCenter - pillW / 2));
            }
          }
          return { idx, col, label: th.label, pillX, pillW, pillY: y - 22 };
        });
        const sorted = [...pills].sort((a, b) => a.pillY - b.pillY);
        for (let i = 1; i < sorted.length; i++) {
          const prev = sorted[i - 1];
          const cur = sorted[i];
          const xOverlap = cur.pillX < prev.pillX + prev.pillW + 4 && prev.pillX < cur.pillX + cur.pillW + 4;
          if (xOverlap && cur.pillY - prev.pillY < 20) {
            cur.pillY = prev.pillY + 20;
          }
        }
        return sorted.map((pl) => (
          <g key={`th_lbl_${pl.idx}`}>
            <rect
              x={pl.pillX}
              y={pl.pillY}
              width={pl.pillW}
              height={18}
              rx={3}
              fill={SCENE_COLORS.paper}
              stroke="none"
            />
            <text
              x={pl.pillX + pl.pillW / 2}
              y={pl.pillY + 13}
              textAnchor="middle"
              fill={pl.col}
              fontSize={12}
              fontWeight={700}
            >
              {pl.label}
            </text>
          </g>
        ));
      })()}

      {/* Direct peak / event annotations */}
      {props.annotations.map((ann, idx) => {
        const clampedIdx = Math.max(0, Math.min(n - 1, ann.index));
        const ax = xOf(clampedIdx);
        const seriesVal =
          typeof ann.value === "number"
            ? ann.value
            : props.series[0]?.values[clampedIdx] ?? yMin;
        const ay = yOf(seriesVal);
        const col = toneColor(ann.tone);
        const estW = Math.max(ann.label.length * 6.9, (ann.sublabel?.length ?? 0) * 6.0);
        let anchor: "start" | "middle" | "end" =
          ann.align === "left"
            ? "start"
            : ann.align === "right"
              ? "end"
              : ann.align === "center"
                ? "middle"
                : ax > SCENE_W - 180
                  ? "end"
                  : ax < 140
                    ? "start"
                    : "middle";
        let tx = ax;
        const minLeft = 12;
        const maxRight = SCENE_W - 12;
        if (anchor === "middle" && ax + estW / 2 > maxRight) anchor = "end";
        if (anchor === "middle" && ax - estW / 2 < minLeft) anchor = "start";
        if (anchor === "start" && tx + estW > maxRight) tx = Math.max(minLeft, maxRight - estW);
        if (anchor === "end" && tx - estW < minLeft) tx = Math.min(maxRight, minLeft + estW);
        const isAbove = (ann.offset_y ?? -24) < 0;
        const rawOffset = isAbove ? Math.min(-14, ann.offset_y ?? -24) : ann.offset_y ?? 18;
        const baseY = isAbove ? Math.min(ay - 10, ay + rawOffset) : ay + rawOffset;
        const subY = ann.sublabel ? (isAbove ? Math.max(plotTop + 26, baseY) : baseY + 14) : baseY;
        const labelY = ann.sublabel
          ? isAbove
            ? subY - 14
            : Math.min(plotBot - 18, baseY)
          : Math.max(plotTop + 12, Math.min(plotBot - 8, baseY));
        const finalSubY = isAbove ? labelY + 14 : labelY + 14;
        const stemEndY = isAbove ? finalSubY + 5 : labelY - 11;
        const showStem = isAbove ? ay - stemEndY > 4 : stemEndY - ay > 4;
        return (
          <g key={`ann_${idx}`} opacity={annT}>
            <circle cx={ax} cy={ay} r={3.5} fill={col} />
            {showStem ? (
              <line x1={ax} y1={isAbove ? ay - 4 : ay + 4} x2={ax} y2={stemEndY} stroke={col} strokeWidth={1} strokeOpacity={0.65} />
            ) : null}
            <text
              x={tx}
              y={labelY}
              textAnchor={anchor}
              fill={col}
              fontSize={12.5}
              fontWeight={700}
              style={{ fontVariantNumeric: "tabular-nums" }}
            >
              {ann.label}
            </text>
            {ann.sublabel ? (
              <text
                x={tx}
                y={finalSubY}
                textAnchor={anchor}
                fill={SCENE_COLORS.muted}
                fontSize={11}
              >
                {ann.sublabel}
              </text>
            ) : null}
          </g>
        );
      })}

      {/* X axis ticks */}
      <line x1={padL} y1={plotBot} x2={SCENE_W - padR} y2={plotBot} stroke={SCENE_COLORS.ink} strokeWidth={1.1} strokeOpacity={0.3} />
      {labels.map((lb, i) => {
        if (i !== 0 && i !== n - 1 && i % xTickStep !== 0) return null;
        return (
          <text
            key={`xl_${i}`}
            x={xOf(i)}
            y={plotBot + 22}
            textAnchor="middle"
            fill={SCENE_COLORS.muted}
            fontSize={12}
            fontWeight={i === n - 1 ? 700 : 400}
          >
            {lb}
          </text>
        );
      })}
    </svg>
  );
};
