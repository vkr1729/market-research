import React from "react";
import { interpolate, spring, useCurrentFrame, useVideoConfig } from "remotion";
import { THEME } from "../theme";

function wrapLabel(text: string, maxChars = 25): string[] {
  const clean = text.trim();
  if (clean.length <= maxChars) return [clean];
  const words = clean.split(/\s+/);
  const lines: string[] = [];
  let cur = "";
  for (const w of words) {
    const candidate = cur ? `${cur} ${w}` : w;
    if (candidate.length <= maxChars || !cur) {
      cur = candidate;
    } else {
      lines.push(cur);
      if (lines.length === 1) {
        cur = w;
      } else {
        cur = "";
        break;
      }
    }
  }
  if (cur) lines.push(cur);
  if (lines.length > 2) lines.length = 2;
  if (lines.join(" ").length < clean.length) {
    const last = lines[lines.length - 1];
    lines[lines.length - 1] = last.length > maxChars - 1 ? `${last.slice(0, maxChars - 1)}…` : `${last}…`;
  }
  return lines;
}

export const AnimatedDAG: React.FC<{
  nodes: { id: string; label: string; type?: string }[];
  edges: { from: string; to: string; label?: string; polarity?: string; feedback?: boolean }[];
  width?: number;
  height?: number;
  light?: boolean;
}> = ({ nodes, edges, width = 1660, height = 580, light = false }) => {
  const frame = useCurrentFrame();
  const cols: Record<string, typeof nodes> = { event: [], channel: [], asset: [] };
  for (const n of nodes) {
    const t = n.type === "channel" ? "channel" : n.type === "asset" ? "asset" : "event";
    cols[t].push(n);
  }
  const maxColCount = Math.max(1, cols.event.length, cols.channel.length, cols.asset.length);
  const plotTop = 18;
  const plotBottom = height - 48;
  const plotHeight = Math.max(200, plotBottom - plotTop);
  const nodeW = 340;
  const halfW = nodeW / 2;
  const nodeH = Math.max(54, Math.min(72, Math.floor((plotHeight / maxColCount) * 0.78)));

  const pos: Record<string, { x: number; y: number; label: string; type: string }> = {};
  const colX = { event: 245, channel: width / 2, asset: width - 295 };
  (["event", "channel", "asset"] as const).forEach((col) => {
    const arr = cols[col];
    const gap = plotHeight / (arr.length + 1);
    arr.forEach((n, idx) => {
      pos[n.id] = { x: colX[col], y: plotTop + gap * (idx + 1), label: n.label, type: col };
    });
  });

  const posColor = light ? THEME.paperTeal : THEME.teal;
  const negColor = light ? THEME.paperAmber : THEME.amber;
  const chanColor = light ? THEME.paperBlue : THEME.blue;
  const nodeBg = light ? THEME.paperCard : "#111827";
  const fg = light ? THEME.paperText : THEME.darkText;
  const muted = light ? THEME.paperMuted : THEME.darkMuted;

  // Build horizontal corridors clear of every middle-column ("channel") box for skip-column edges.
  const chanBoxes = cols.channel
    .map((n) => pos[n.id])
    .filter(Boolean)
    .map((p) => ({ top: p.y - nodeH / 2 - 14, bot: p.y + nodeH / 2 + 14 }))
    .sort((u, v) => u.top - v.top);
  const corridors: { mid: number; top: number; bot: number }[] = [];
  let cursorY = plotTop + 8;
  for (const box of chanBoxes) {
    if (box.top - cursorY >= 24) {
      corridors.push({ mid: (cursorY + box.top) / 2, top: cursorY, bot: box.top });
    }
    cursorY = Math.max(cursorY, box.bot);
  }
  if (plotBottom - 8 - cursorY >= 24) {
    corridors.push({ mid: (cursorY + plotBottom - 8) / 2, top: cursorY, bot: plotBottom - 8 });
  }
  const corridorUsage = new Map<number, number>();
  const skipLaneY = new Map<number, number>();
  edges.forEach((e, idx) => {
    const a = pos[e.from];
    const b = pos[e.to];
    if (!a || !b) return;
    const isSkip =
      (a.type === "event" && b.type === "asset") || (a.type === "asset" && b.type === "event");
    if (!isSkip || corridors.length === 0) return;
    const targetY = (a.y + b.y) / 2;
    let bestCi = 0;
    let bestDist = Infinity;
    corridors.forEach((c, ci) => {
      const dist = Math.abs(c.mid - targetY);
      if (dist < bestDist) {
        bestDist = dist;
        bestCi = ci;
      }
    });
    const used = corridorUsage.get(bestCi) ?? 0;
    corridorUsage.set(bestCi, used + 1);
    const c = corridors[bestCi];
    const offset = used === 0 ? -10 : used % 2 === 1 ? 10 * Math.ceil(used / 2) : -10 * Math.ceil(used / 2) - 10;
    skipLaneY.set(idx, Math.max(c.top + 8, Math.min(c.bot - 8, c.mid + offset)));
  });

  const pulse = interpolate(frame % 48, [0, 48], [1, 0]);
  return (
    <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`}>
      <defs>
        <marker id="dag-arrow-pos" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto-start-reverse">
          <path d="M 0 1.2 L 9 5 L 0 8.8 z" fill={posColor} />
        </marker>
        <marker id="dag-arrow-neg" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto-start-reverse">
          <path d="M 0 1.2 L 9 5 L 0 8.8 z" fill={negColor} />
        </marker>
      </defs>

      {edges.map((e, idx) => {
        const a = pos[e.from];
        const b = pos[e.to];
        if (!a || !b) return null;
        const isNeg = e.polarity === "-";
        const stroke = isNeg ? negColor : posColor;
        const show = interpolate(frame, [idx * 2, idx * 2 + 12], [0, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });

        let d: string;
        if (Math.abs(a.x - b.x) < 1) {
          // Same-column edge: arc cleanly outside the column so nodes never hide it.
          const isLeftCol = a.type === "event";
          const sx = isLeftCol ? a.x - halfW : a.x + halfW;
          const ex = isLeftCol ? b.x - halfW : b.x + halfW;
          const bow = isLeftCol
            ? Math.max(18, sx - 90)
            : Math.min(width - 20, sx + 100);
          d = `M ${sx} ${a.y} C ${bow} ${a.y}, ${bow} ${b.y}, ${ex} ${b.y}`;
        } else if (skipLaneY.has(idx)) {
          // Skip-column edge (event <-> asset): route flat through a clear middle-column corridor.
          const laneY = skipLaneY.get(idx)!;
          const goingRight = a.x < b.x;
          const sx = goingRight ? a.x + halfW : a.x - halfW;
          const ex = goingRight ? b.x - halfW - 4 : b.x + halfW + 4;
          const enterX = goingRight ? colX.channel - halfW - 22 : colX.channel + halfW + 22;
          const exitX = goingRight ? colX.channel + halfW + 22 : colX.channel - halfW - 22;
          const c1 = (sx + enterX) / 2;
          const c2 = (exitX + ex) / 2;
          d = `M ${sx} ${a.y} C ${c1} ${a.y}, ${c1} ${laneY}, ${enterX} ${laneY} L ${exitX} ${laneY} C ${c2} ${laneY}, ${c2} ${b.y}, ${ex} ${b.y}`;
        } else if (a.x < b.x) {
          const sx = a.x + halfW;
          const ex = b.x - halfW - 4;
          const mx = (sx + ex) / 2;
          d = `M ${sx} ${a.y} C ${mx} ${a.y}, ${mx} ${b.y}, ${ex} ${b.y}`;
        } else {
          const sx = a.x - halfW;
          const ex = b.x + halfW + 4;
          const mx = (sx + ex) / 2;
          d = `M ${sx} ${a.y} C ${mx} ${a.y}, ${mx} ${b.y}, ${ex} ${b.y}`;
        }

        return (
          <path
            key={`${e.from}-${e.to}-${idx}`}
            d={d}
            fill="none"
            stroke={stroke}
            strokeWidth={e.feedback ? 3.5 : 2.8}
            strokeDasharray={e.feedback ? "10 8" : "none"}
            strokeDashoffset={e.feedback ? pulse * 36 : 0}
            markerEnd={`url(#${isNeg ? "dag-arrow-neg" : "dag-arrow-pos"})`}
            opacity={show * 0.9}
          />
        );
      })}

      {Object.entries(pos).map(([id, p]) => {
        const border = p.type === "event" ? negColor : p.type === "channel" ? chanColor : posColor;
        const lines = wrapLabel(p.label, 25);
        return (
          <g key={id}>
            <rect
              x={p.x - halfW}
              y={p.y - nodeH / 2}
              width={nodeW}
              height={nodeH}
              rx={12}
              fill={nodeBg}
              stroke={border}
              strokeWidth={2.5}
            />
            {lines.length === 1 ? (
              <text x={p.x} y={p.y + 7} textAnchor="middle" fill={fg} fontSize={20} fontWeight={700}>
                {lines[0]}
              </text>
            ) : (
              <text x={p.x} y={p.y - 6} textAnchor="middle" fill={fg} fontSize={20} fontWeight={700}>
                <tspan x={p.x} dy="0">{lines[0]}</tspan>
                <tspan x={p.x} dy="22">{lines[1]}</tspan>
              </text>
            )}
          </g>
        );
      })}

      {/* Polarity & feedback legend */}
      <g transform={`translate(${width / 2 - 330}, ${height - 20})`}>
        <line x1={0} y1={-6} x2={34} y2={-6} stroke={posColor} strokeWidth={3} markerEnd="url(#dag-arrow-pos)" />
        <text x={44} y={0} fill={muted} fontSize={20} fontWeight={700}>+ Positive link</text>

        <line x1={210} y1={-6} x2={244} y2={-6} stroke={negColor} strokeWidth={3} markerEnd="url(#dag-arrow-neg)" />
        <text x={254} y={0} fill={muted} fontSize={20} fontWeight={700}>− Inverse / drag</text>

        <line x1={445} y1={-6} x2={485} y2={-6} stroke={posColor} strokeWidth={3} strokeDasharray="8 6" />
        <text x={495} y={0} fill={muted} fontSize={20} fontWeight={700}>Feedback loop</text>
      </g>
    </svg>
  );
};

export const ScorecardGrid: React.FC<{
  items: { label: string; value: string; delta?: string; tone?: "teal" | "amber" | "vermilion" | "blue" }[];
  light?: boolean;
}> = ({ items, light = false }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  return (
    <div style={{ display: "grid", gridTemplateColumns: `repeat(${Math.min(4, Math.max(2, items.length))}, 1fr)`, gap: 28, width: "100%" }}>
      {items.map((it, i) => {
        const sp = Math.max(
          0,
          Math.min(1, spring({ frame: frame - i * 5, fps, config: { damping: 18, stiffness: 120, overshootClamping: true } })),
        );
        const accent =
          it.tone === "amber"
            ? light ? THEME.paperAmber : THEME.amber
            : it.tone === "vermilion"
              ? light ? THEME.paperVermilion : THEME.vermilion
              : it.tone === "blue"
                ? light ? THEME.paperBlue : THEME.blue
                : light ? THEME.paperTeal : THEME.teal;
        const isLongValue = it.value.length > 26;
        return (
          <div
            key={`${it.label}-${i}`}
            style={{
              transform: `translateY(${(1 - sp) * 24}px)`,
              opacity: sp,
              backgroundColor: light ? THEME.paperCard : THEME.darkPanel,
              border: `1px solid ${light ? THEME.paperBorder : THEME.darkBorder}`,
              borderTop: `5px solid ${accent}`,
              borderRadius: 16,
              padding: "28px 30px",
            }}
          >
            <div style={{ fontSize: 22, fontWeight: 700, color: light ? THEME.paperMuted : THEME.darkMuted, marginBottom: 10 }}>
              {it.label}
            </div>
            <div
              style={{
                fontSize: isLongValue ? 32 : 56,
                lineHeight: isLongValue ? 1.22 : 1.08,
                fontWeight: 900,
                color: light ? THEME.paperText : THEME.darkText,
                letterSpacing: isLongValue ? "-0.01em" : "-0.02em",
              }}
            >
              {it.value}
            </div>
            {it.delta ? (
              <div style={{ fontSize: isLongValue ? 22 : 24, fontWeight: 700, color: accent, marginTop: 10, lineHeight: 1.35 }}>
                {it.delta}
              </div>
            ) : null}
          </div>
        );
      })}
    </div>
  );
};
