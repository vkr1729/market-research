import React from "react";
import { Easing, interpolate, useCurrentFrame, useVideoConfig } from "remotion";
import { EDITORIAL_THEME, toneHex, toneTint } from "../editorialTheme";
import type {
  DeskSchematic,
  DeskSchematicEdge,
  DeskSchematicNode,
  DeskSchematicShape,
  DeskSchematicState,
} from "../deskSchema";
import type { WordTiming } from "../schema";
import { resolveMonotonicStepFrames } from "../timing";

function wrapSvgText(
  text: string,
  maxChars = 16,
  maxCharsTotal = 48,
  maxLines = 3,
): string[] {
  const cleaned = text.trim().replace(/\s+/g, " ");
  if (!cleaned) return [];
  const truncated =
    cleaned.length > maxCharsTotal
      ? `${cleaned.slice(0, Math.max(1, maxCharsTotal - 1)).trimEnd()}…`
      : cleaned;
  const words = truncated.split(" ");
  const lines: string[] = [];
  let cur = "";
  for (const w of words) {
    const candidate = cur ? `${cur} ${w}` : w;
    if (candidate.length <= maxChars || !cur) {
      if (candidate.length > maxChars && !cur) {
        let rem = candidate;
        while (rem.length > maxChars && lines.length < maxLines - 1) {
          lines.push(rem.slice(0, maxChars));
          rem = rem.slice(maxChars);
        }
        cur = rem;
      } else {
        cur = candidate;
      }
    } else {
      lines.push(cur);
      if (lines.length >= maxLines) {
        cur = "";
        break;
      }
      cur = w;
    }
  }
  if (cur && lines.length < maxLines) {
    lines.push(cur);
  }
  const joinedLen = lines.join(" ").length;
  if (joinedLen < truncated.length && lines.length > 0) {
    const last = lines[lines.length - 1];
    lines[lines.length - 1] =
      last.length >= maxChars ? `${last.slice(0, Math.max(1, maxChars - 1))}…` : `${last}…`;
  }
  return lines;
}

function getByPath(obj: unknown, rawPath: string): unknown {
  const cleaned = rawPath.replace(/^planned:/, "").trim();
  if (!cleaned) return undefined;
  const parts = cleaned.split(".");
  let cur: unknown = obj;
  for (const part of parts) {
    if (cur === null || cur === undefined) return undefined;
    const arrMatch = /^([a-zA-Z0-9_]+)\[(\d+)\]$/.exec(part);
    if (arrMatch && typeof cur === "object") {
      const next = (cur as Record<string, unknown>)[arrMatch[1]];
      if (!Array.isArray(next)) return undefined;
      cur = next[Number(arrMatch[2])];
    } else if (typeof cur === "object") {
      cur = (cur as Record<string, unknown>)[part];
    } else {
      return undefined;
    }
  }
  return cur;
}

function formatNumberWithCommas(num: number, decimals: number): string {
  return num.toLocaleString("en-US", {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  });
}

function formatBoundValue(
  val: unknown,
  fmt = "raw",
  prefix = "",
  suffix = "",
): string {
  if (val === null || val === undefined || (typeof val === "number" && Number.isNaN(val))) {
    return "n/a";
  }
  let body: string;
  if (typeof val === "number" && Number.isFinite(val)) {
    const num = val;
    switch (fmt) {
      case "t_usd":
        body = `$${num.toFixed(2)}T`;
        break;
      case "b_usd":
        body =
          Math.abs(num) < 10
            ? `$${formatNumberWithCommas(num, 2)}B`
            : `$${formatNumberWithCommas(num, 0)}B`;
        break;
      case "b_usd_signed":
        body = `${num >= 0 ? "+" : "−"}$${formatNumberWithCommas(Math.abs(num), 0)}B`;
        break;
      case "m_to_t_usd":
        body = `$${(num / 1e6).toFixed(2)}T`;
        break;
      case "m_to_b_usd_signed": {
        const b = num / 1e3;
        body = `${b >= 0 ? "+" : "−"}$${formatNumberWithCommas(Math.abs(b), 0)}B`;
        break;
      }
      case "pct_2":
        body = `${num.toFixed(2)}%`;
        break;
      case "pct_1":
        body = `${num.toFixed(1)}%`;
        break;
      case "pct_2_signed":
        body = `${num >= 0 ? "+" : "−"}${Math.abs(num).toFixed(2)}%`;
        break;
      case "rate_pct":
        body = `${num.toFixed(2)}%`;
        break;
      case "bp":
        body = Number.isInteger(num) ? `${num.toFixed(0)} bp` : `${num.toFixed(1)} bp`;
        break;
      case "bp_signed": {
        const sign = num >= 0 ? "+" : "−";
        const abs = Math.abs(num);
        body = Number.isInteger(abs) ? `${sign}${abs.toFixed(0)} bp` : `${sign}${abs.toFixed(1)} bp`;
        break;
      }
      case "disp_pctile":
        body = `p${Math.round(num)}`;
        break;
      default: {
        if (num === 0) {
          body = "0";
        } else {
          const abs = Math.abs(num);
          body =
            abs < 1e-4 || abs >= 1e6
              ? num.toExponential(5).replace(/\.?0+(e[+-]?\d+)$/, "$1")
              : Number(num.toPrecision(6)).toString();
        }
        break;
      }
    }
  } else {
    body = String(val);
  }
  return `${prefix}${body}${suffix}`;
}

function resolveNodeValue(
  node: DeskSchematicNode,
  dataRoot?: Record<string, unknown>,
  citedValues?: Record<string, unknown>[],
): string | null {
  if (typeof node.value_display === "string" && node.value_display.trim()) {
    return node.value_display.trim();
  }
  if (typeof node.display_value === "string" && node.display_value.trim()) {
    return node.display_value.trim();
  }
  if (typeof node.value === "string" && node.value.trim()) {
    return node.value.trim();
  }
  if (node.value_snapshot_key) {
    const key = node.value_snapshot_key;
    const fmt = node.value_format ?? "";
    const prefix = node.value_prefix ?? "";
    const suffix = node.value_suffix ?? "";
    if (dataRoot) {
      const found = getByPath(dataRoot, key);
      if (typeof found === "string" && found.trim()) {
        return `${prefix}${found.trim()}${suffix}`;
      }
      if (typeof found === "number" && Number.isFinite(found)) {
        if (fmt) {
          return formatBoundValue(found, fmt, prefix, suffix);
        }
        if (/(^|[._])pct($|[._])/.test(key) || (key.includes("wresbal") && found < 25)) {
          return `${prefix}${found.toFixed(2)}%${suffix}`;
        }
        return formatBoundValue(found, "raw", prefix, suffix);
      }
    }
    if (Array.isArray(citedValues)) {
      const stripped = key.replace(/^planned:/, "");
      const matches = citedValues.filter(
        (c) => c.snapshot_path === stripped || c.snapshot_path === key || c.id === stripped,
      );
      const hit = matches.find((c) => !c.derived && !c.baseline_path) ?? matches[0];
      if (hit && typeof hit.value === "string" && hit.value.trim()) {
        return `${prefix}${hit.value.trim()}${suffix}`;
      }
      if (hit && typeof hit.value === "number" && Number.isFinite(hit.value)) {
        return formatBoundValue(hit.value, fmt || "raw", prefix, suffix);
      }
    }
  }
  return null;
}

// Non-color state metadata for `simple_flow` (grayscale / CVD safe: explicit icon + pill text)
function resolveNodeState(node: DeskSchematicNode): DeskSchematicState {
  if (node.state === "normal" || node.state === "drift" || node.state === "deviation") {
    return node.state;
  }
  if (node.tone === "terracotta" || node.tone === "deviation") return "deviation";
  if (node.tone === "muted" || node.tone === "amber") return "drift";
  return "normal";
}

function stateVisuals(state: DeskSchematicState, customStatus?: string) {
  switch (state) {
    case "deviation":
      return {
        color: EDITORIAL_THEME.deviation,
        cardFill: EDITORIAL_THEME.deviationTint,
        pillBg: toneTint("deviation", 0.12),
        icon: "▲",
        label: customStatus?.trim() || "Deviation",
      };
    case "drift":
      return {
        color: EDITORIAL_THEME.muted,
        cardFill: EDITORIAL_THEME.cardWhite,
        pillBg: toneTint("muted", 0.10),
        icon: "◐",
        label: customStatus?.trim() || "Mild drift",
      };
    case "normal":
    default:
      return {
        color: EDITORIAL_THEME.accent,
        cardFill: EDITORIAL_THEME.cardWhite,
        pillBg: toneTint("accent", 0.09),
        icon: "●",
        label: customStatus?.trim() || "Normal",
      };
  }
}

const StateIcon: React.FC<{
  state: DeskSchematicState;
  cx: number;
  cy: number;
  color: string;
  size?: number;
}> = ({ state, cx, cy, color, size = 5 }) => {
  if (state === "deviation") {
    const h = size * 1.05;
    const pts = `${cx},${cy - h} ${cx + size * 1.08},${cy + h * 0.85} ${cx - size * 1.08},${cy + h * 0.85}`;
    return <polygon points={pts} fill={color} aria-hidden="true" />;
  }
  if (state === "drift") {
    return (
      <g aria-hidden="true">
        <circle cx={cx} cy={cy} r={size} fill="none" stroke={color} strokeWidth={1.35} />
        <path
          d={`M ${cx} ${cy - size} A ${size} ${size} 0 0 0 ${cx} ${cy + size} Z`}
          fill={color}
        />
      </g>
    );
  }
  return <circle cx={cx} cy={cy} r={size * 0.92} fill={color} aria-hidden="true" />;
};

function splitCardTitle(rawLabel: string, index: number): { num: string; title: string } {
  const m = /^(\d{1,2})\s*[·•.-]\s*(.+)$/.exec(rawLabel.trim());
  if (m) {
    return { num: m[1].padStart(2, "0"), title: m[2].trim() };
  }
  return { num: String(index + 1).padStart(2, "0"), title: rawLabel.trim() };
}

// Non-color shape glyph for legacy schematic archetypes
function shapeGlyph(shape: DeskSchematicShape): string {
  switch (shape) {
    case "reservoir":
      return "■";
    case "pipe":
      return "▬";
    case "gate":
      return "◆";
    case "gauge":
      return "▲";
  }
}

function polarityDash(polarity: DeskSchematicEdge["polarity"]): string | undefined {
  if (polarity === "negative") return "10 6";
  if (polarity === "neutral") return "3 5";
  return undefined;
}

function polaritySign(polarity: DeskSchematicEdge["polarity"]): string {
  if (polarity === "positive") return "+";
  if (polarity === "negative") return "−";
  return "·";
}

function weightWidth(weight: 1 | 2 | 3): number {
  if (weight === 3) return 4.6;
  if (weight === 1) return 2.2;
  return 3.2;
}

type NodeBox = {
  node: DeskSchematicNode;
  cx: number;
  cy: number;
  w: number;
  h: number;
  labelLines: string[];
  subLines: string[];
  valueStr: string | null;
  color: string;
  fill: string;
};

function layoutNodes(
  schematic: DeskSchematic,
  width: number,
  height: number,
  dataRoot?: Record<string, unknown>,
  citedValues?: Record<string, unknown>[],
): NodeBox[] {
  const padX = 112;
  const padTop = 70;
  const padBot = 128;
  const usableW = Math.max(400, width - padX * 2);
  const usableH = Math.max(240, height - padTop - padBot);

  const cols = Math.max(1, schematic.grid.cols);
  const rows = Math.max(1, schematic.grid.rows);
  const count = Math.max(1, schematic.nodes.length);

  const measured = schematic.nodes.map((node) => {
    const labelLines = wrapSvgText(
      node.label,
      node.max_chars ?? 16,
      node.max_chars_total ?? 48,
      node.max_lines ?? 3,
    );
    const subLines = node.sublabel
      ? wrapSvgText(node.sublabel, Math.max(18, (node.max_chars ?? 16) + 4), 48, 2)
      : [];
    const valueStr = resolveNodeValue(node, dataRoot, citedValues);
    const extraLines = Math.max(0, labelLines.length - 1) + subLines.length;
    const baseW =
      schematic.archetype === "regime_ladder"
        ? Math.min(460, Math.max(280, usableW * 0.42))
        : Math.min(288, Math.max(210, usableW / Math.max(cols, 3) - 64));
    const h = 76 + extraLines * 24 + (valueStr ? 34 : 0);
    return { node, labelLines, subLines, valueStr, w: baseW, h };
  });

  if (schematic.archetype === "causal_loop") {
    const rx = usableW * 0.36;
    const ry = usableH * 0.35;
    const centerX = width / 2;
    const centerY = padTop + usableH / 2;
    return measured.map((m, idx) => {
      const theta = -Math.PI / 2 + (idx / count) * Math.PI * 2;
      return {
        ...m,
        cx: centerX + Math.cos(theta) * rx,
        cy: centerY + Math.sin(theta) * ry,
        color: toneHex(m.node.tone),
        fill: toneTint(m.node.tone, 0.08),
      };
    });
  }

  if (schematic.archetype === "regime_ladder") {
    const sorted = [...measured].sort((a, b) => a.node.row - b.node.row || a.node.column - b.node.column);
    return sorted.map((m, idx) => {
      const fracY = sorted.length === 1 ? 0.5 : idx / (sorted.length - 1);
      const fracX = sorted.length === 1 ? 0.5 : 0.18 + (idx / Math.max(1, sorted.length - 1)) * 0.64;
      return {
        ...m,
        cx: padX + usableW * fracX,
        cy: padTop + usableH * (1 - fracY * 0.85 - 0.08),
        color: toneHex(m.node.tone),
        fill: toneTint(m.node.tone, 0.08),
      };
    });
  }

  return measured.map((m) => {
    const colFrac = cols === 1 ? 0.5 : m.node.column / (cols - 1);
    const rowFrac = rows === 1 ? 0.5 : m.node.row / (rows - 1);
    return {
      ...m,
      cx: padX + colFrac * usableW,
      cy: padTop + rowFrac * usableH,
      color: toneHex(m.node.tone),
      fill: toneTint(m.node.tone, 0.08),
    };
  });
}

function renderShapePrimitive(box: NodeBox, isHighlighted: boolean): React.ReactNode {
  const { node, cx, cy, w, h, color, fill } = box;
  const x = cx - w / 2;
  const y = cy - h / 2;
  const strokeW = isHighlighted ? 3 : 2;
  const boostedFill = isHighlighted ? toneTint(node.tone, 0.14) : fill;

  if (node.shape === "gate") {
    const inset = 22;
    const pts = [
      `${x + inset},${y}`,
      `${x + w - inset},${y}`,
      `${x + w},${cy}`,
      `${x + w - inset},${y + h}`,
      `${x + inset},${y + h}`,
      `${x},${cy}`,
    ].join(" ");
    return (
      <g>
        <polygon points={pts} fill={EDITORIAL_THEME.cardWhite} />
        <polygon points={pts} fill={boostedFill} stroke={color} strokeWidth={strokeW} strokeLinejoin="round" />
      </g>
    );
  }

  if (node.shape === "reservoir") {
    const fluidH = Math.round(h * 0.28);
    return (
      <g>
        <rect x={x} y={y} width={w} height={h} rx={8} fill={EDITORIAL_THEME.cardWhite} />
        <rect x={x} y={y} width={w} height={h} rx={8} fill={boostedFill} stroke={color} strokeWidth={strokeW} />
        <path
          d={`M ${x + 3} ${y + h - fluidH} L ${x + w - 3} ${y + h - fluidH} L ${x + w - 3} ${y + h - 6} Q ${x + w - 3} ${y + h - 2} ${x + w - 7} ${y + h - 2} L ${x + 7} ${y + h - 2} Q ${x + 3} ${y + h - 2} ${x + 3} ${y + h - 6} Z`}
          fill={toneTint(node.tone, isHighlighted ? 0.18 : 0.10)}
        />
        <line x1={x + 12} x2={x + w - 12} y1={y + 8} y2={y + 8} stroke={color} strokeWidth={2.5} opacity={0.85} />
      </g>
    );
  }

  if (node.shape === "gauge") {
    const r = Math.min(w, h) * 0.24;
    return (
      <g>
        <rect x={x} y={y} width={w} height={h} rx={h * 0.42} fill={EDITORIAL_THEME.cardWhite} />
        <rect x={x} y={y} width={w} height={h} rx={h * 0.42} fill={boostedFill} stroke={color} strokeWidth={strokeW} />
        <path
          d={`M ${cx - r} ${y + 20} A ${r} ${r} 0 0 1 ${cx + r} ${y + 20}`}
          fill="none"
          stroke={color}
          strokeWidth={2}
          strokeDasharray="4 4"
          opacity={0.75}
        />
      </g>
    );
  }

  return (
    <g>
      <rect x={x} y={y} width={w} height={h} rx={16} fill={EDITORIAL_THEME.cardWhite} />
      <rect x={x} y={y} width={w} height={h} rx={16} fill={boostedFill} stroke={color} strokeWidth={strokeW} />
      <rect x={x + 6} y={y + 6} width={w - 12} height={h - 12} rx={12} fill="none" stroke={color} strokeWidth={1} opacity={0.4} />
    </g>
  );
}

function buildEdgePath(
  a: NodeBox,
  b: NodeBox,
  edge: DeskSchematicEdge,
  allBoxes: NodeBox[],
  height: number,
  archetype: DeskSchematic["archetype"],
  portOffsetY = 0,
  bendOffsetX = 0,
): { d: string; labelX: number; labelY: number } {
  const sameCol = Math.abs(a.cx - b.cx) < 10;
  const goingRight = a.cx <= b.cx;

  if (archetype === "causal_loop" || edge.routing === "curved") {
    const sx = a.cx;
    const sy = a.cy;
    const ex = b.cx;
    const ey = b.cy;
    const dx = ex - sx;
    const dy = ey - sy;
    const dist = Math.max(1, Math.hypot(dx, dy));
    const ux = dx / dist;
    const uy = dy / dist;
    const p1x = sx + ux * (a.w * 0.44);
    const p1y = sy + uy * (a.h * 0.48);
    const p2x = ex - ux * (b.w * 0.46);
    const p2y = ey - uy * (b.h * 0.5);
    const mx = (p1x + p2x) / 2 - uy * 36;
    const my = (p1y + p2y) / 2 + ux * 36;
    return {
      d: `M ${p1x.toFixed(1)} ${p1y.toFixed(1)} Q ${mx.toFixed(1)} ${my.toFixed(1)} ${p2x.toFixed(1)} ${p2y.toFixed(1)}`,
      labelX: (p1x + 2 * mx + p2x) / 4,
      labelY: (p1y + 2 * my + p2y) / 4,
    };
  }

  if (edge.routing === "straight" || edge.routing === "direct") {
    const sx = sameCol ? a.cx : goingRight ? a.cx + a.w / 2 : a.cx - a.w / 2;
    const sy = sameCol ? (a.cy < b.cy ? a.cy + a.h / 2 : a.cy - a.h / 2) : a.cy;
    const ex = sameCol ? b.cx : goingRight ? b.cx - b.w / 2 - 4 : b.cx + b.w / 2 + 4;
    const ey = sameCol ? (a.cy < b.cy ? b.cy - b.h / 2 - 4 : b.cy + b.h / 2 + 4) : b.cy;
    return {
      d: `M ${sx.toFixed(1)} ${sy.toFixed(1)} L ${ex.toFixed(1)} ${ey.toFixed(1)}`,
      labelX: (sx + ex) / 2,
      labelY: (sy + ey) / 2 - 12,
    };
  }

  if (sameCol) {
    const goingDown = a.cy < b.cy;
    const sx = a.cx;
    const sy = goingDown ? a.cy + a.h / 2 : a.cy - a.h / 2;
    const ex = b.cx;
    const ey = goingDown ? b.cy - b.h / 2 - 5 : b.cy + b.h / 2 + 5;
    return {
      d: `M ${sx.toFixed(1)} ${sy.toFixed(1)} L ${ex.toFixed(1)} ${ey.toFixed(1)}`,
      labelX: sx + 12,
      labelY: (sy + ey) / 2,
    };
  }

  const sx = goingRight ? a.cx + a.w / 2 : a.cx - a.w / 2;
  const sy = a.cy;
  const ex = goingRight ? b.cx - b.w / 2 - 6 : b.cx + b.w / 2 + 6;
  const ey = b.cy + portOffsetY;
  const minX = Math.min(a.cx, b.cx) + 10;
  const maxX = Math.max(a.cx, b.cx) - 10;
  const midBandY = (sy + ey) / 2;

  const blocker = allBoxes.find(
    (other) =>
      other.node.id !== a.node.id &&
      other.node.id !== b.node.id &&
      other.cx > minX &&
      other.cx < maxX &&
      Math.abs(other.cy - midBandY) < other.h * 0.65,
  );

  if (blocker) {
    const routeTop = blocker.cy > height / 2;
    const laneY = routeTop
      ? Math.max(40, blocker.cy - blocker.h / 2 - 42)
      : Math.min(height - 96, blocker.cy + blocker.h / 2 + 42);
    const turn1X = goingRight ? sx + 30 : sx - 30;
    const turn2X = goingRight ? ex - 30 : ex + 30;
    return {
      d: `M ${sx.toFixed(1)} ${sy.toFixed(1)} L ${turn1X.toFixed(1)} ${sy.toFixed(1)} L ${turn1X.toFixed(1)} ${laneY.toFixed(1)} L ${turn2X.toFixed(1)} ${laneY.toFixed(1)} L ${turn2X.toFixed(1)} ${ey.toFixed(1)} L ${ex.toFixed(1)} ${ey.toFixed(1)}`,
      labelX: (turn1X + turn2X) / 2,
      labelY: laneY - 10,
    };
  }

  if (Math.abs(sy - ey) < 4) {
    return {
      d: `M ${sx.toFixed(1)} ${sy.toFixed(1)} L ${ex.toFixed(1)} ${ey.toFixed(1)}`,
      labelX: sx + (ex - sx) * 0.36,
      labelY: sy - 20,
    };
  }

  const mx = (sx + ex) / 2 + bendOffsetX;
  return {
    d: `M ${sx.toFixed(1)} ${sy.toFixed(1)} L ${mx.toFixed(1)} ${sy.toFixed(1)} L ${mx.toFixed(1)} ${ey.toFixed(1)} L ${ex.toFixed(1)} ${ey.toFixed(1)}`,
    labelX: mx,
    labelY: (sy + ey) / 2,
  };
}

// ---------------- v3.1 `simple_flow` 4-Card Renderer ----------------

const SimpleFlowSchematic: React.FC<{
  schematic: DeskSchematic;
  words: WordTiming[];
  beatStartS: number;
  beatEndS: number;
  activeStepId: string | null;
  dataRoot?: Record<string, unknown>;
  citedValues?: Record<string, unknown>[];
  width: number;
  height: number;
  startDelayFrames: number;
  skipEntranceFade?: boolean;
}> = ({
  schematic,
  words,
  beatStartS,
  beatEndS,
  activeStepId,
  dataRoot,
  citedValues,
  width,
  height,
  startDelayFrames,
  skipEntranceFade = false,
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const localFrame = Math.max(0, frame - startDelayFrames);
  const prefix = schematic.id;

  const sortedNodes = [...schematic.nodes].sort(
    (a, b) => a.column - b.column || a.row - b.row,
  );
  const n = Math.max(1, sortedNodes.length);

  const steps = schematic.steps ?? [];
  let activeStep = activeStepId
    ? steps.find((s) => s.step_id === activeStepId) ?? null
    : null;
  let stepLocalFrame = localFrame;

  if (!activeStep && steps.length > 0) {
    const boundaries = resolveMonotonicStepFrames(words, beatStartS, beatEndS, steps, fps);
    let activeIdx = 0;
    for (let i = 0; i < boundaries.length; i++) {
      if (frame >= boundaries[i]) {
        activeIdx = i;
      }
    }
    activeStep = steps[activeIdx];
    stepLocalFrame = Math.max(0, frame - (boundaries[activeIdx] ?? 0));
  }

  const hiNodes = activeStep ? new Set(activeStep.highlight_nodes) : null;
  const activeEase = interpolate(stepLocalFrame, [0, 14], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.out(Easing.cubic),
  });

  const padX = 24;
  const gap = 56;
  const cardW = (width - padX * 2 - gap * (n - 1)) / n;
  const innerW = Math.max(120, cardW - 52);
  const titleMaxChars = Math.max(12, Math.floor(innerW / 15.2));
  const mechMaxChars = Math.max(16, Math.floor(innerW / 10.2));
  const subMaxChars = Math.max(18, Math.floor(innerW / 8.0));

  // Pre-measure cards so all cards share uniform height even when titles/mechanisms wrap extra lines.
  const preparedCards = sortedNodes.map((node, idx) => {
    const state = resolveNodeState(node);
    const sv = stateVisuals(state, node.status_label);
    const { num, title } = splitCardTitle(node.label, idx);
    const titleLines = wrapSvgText(title, titleMaxChars, 44, 2);
    const mechLines = node.mechanism ? wrapSvgText(node.mechanism, mechMaxChars, 88, 3) : [];
    const valueStr = resolveNodeValue(node, dataRoot, citedValues) ?? "—";
    const subLines = node.sublabel ? wrapSvgText(node.sublabel, subMaxChars, 78, 2) : [];

    const maxPillW = Math.max(96, cardW - 86);
    const maxPillChars = Math.max(4, Math.floor((maxPillW - 44) / 8.8));
    const pillLabel =
      sv.label.length > maxPillChars ? `${sv.label.slice(0, maxPillChars - 1).trimEnd()}…` : sv.label;
    const pillW = Math.min(maxPillW, Math.max(114, pillLabel.length * 8.8 + 44));

    const relTitleY = 98;
    const relMechY = relTitleY + titleLines.length * 30 + 14;
    const relMechBottom =
      mechLines.length > 0
        ? relMechY + (mechLines.length - 1) * 23 + 8
        : relTitleY + (titleLines.length - 1) * 30 + 10;
    const relRuleY = Math.max(220, relMechBottom + 24);
    const extraH = relRuleY - 220;

    return {
      node,
      idx,
      state,
      sv,
      num,
      titleLines,
      mechLines,
      valueStr,
      subLines,
      pillLabel,
      pillW,
      relTitleY,
      relMechY,
      extraH,
    };
  });

  const maxExtraH = preparedCards.reduce((m, c) => Math.max(m, c.extraH), 0);
  const cardH = Math.min(436, 396 + maxExtraH);
  const cardY = Math.round((height - 96 - cardH) / 2) + 8;
  const arrowY = cardY + cardH / 2;

  return (
    <div style={{ width: "100%", display: "flex", flexDirection: "column", alignItems: "center" }}>
      <svg
        width={width}
        height={height}
        viewBox={`0 0 ${width} ${height}`}
        role="img"
        aria-label={schematic.aria_label}
        style={{
          fontFamily: EDITORIAL_THEME.sansFont,
          overflow: "visible",
          maxWidth: "100%",
          height: "auto",
        }}
      >
        <title>{schematic.alt}</title>
        <defs>
          <marker
            id={`${prefix}_sf_arrow`}
            viewBox="0 0 10 10"
            refX="8.5"
            refY="5"
            markerWidth="6.5"
            markerHeight="6.5"
            orient="auto"
          >
            <path d="M 0 1.2 L 9 5 L 0 8.8 z" fill={EDITORIAL_THEME.muted} />
          </marker>
          {sortedNodes.map((node, idx) => {
            const x = padX + idx * (cardW + gap);
            return (
              <clipPath key={`clip-${node.id}`} id={`${prefix}_sf_clip_${idx}`}>
                <rect x={x} y={cardY} width={cardW} height={cardH} rx={10} />
              </clipPath>
            );
          })}
        </defs>

        {/* Connectors & subtle flowing dots between uniform cards */}
        <g aria-hidden="true">
          {sortedNodes.slice(0, -1).map((node, idx) => {
            const x1 = padX + idx * (cardW + gap) + cardW + 4;
            const x2 = padX + (idx + 1) * (cardW + gap) - 8;
            const t = ((frame / 54) + idx * 0.28) % 1;
            const dotX = x1 + t * Math.max(0, x2 - 8 - x1);
            const dotOpacity = Math.sin(t * Math.PI) * 0.72;
            const enterOp = skipEntranceFade
              ? 1
              : interpolate(localFrame, [6 + idx * 3, 20 + idx * 3], [0, 1], {
                  extrapolateLeft: "clamp",
                  extrapolateRight: "clamp",
                });
            return (
              <g key={`conn-${node.id}`} opacity={enterOp}>
                <line
                  x1={x1}
                  y1={arrowY}
                  x2={x2}
                  y2={arrowY}
                  stroke={EDITORIAL_THEME.muted}
                  strokeWidth={2}
                  strokeLinecap="round"
                  markerEnd={`url(#${prefix}_sf_arrow)`}
                />
                <circle
                  cx={dotX}
                  cy={arrowY}
                  r={3.5}
                  fill={EDITORIAL_THEME.muted}
                  opacity={dotOpacity}
                  aria-hidden="true"
                />
              </g>
            );
          })}
        </g>

        {/* Uniform rounded cards (`rx="10"`, 3px top accent bar, 8% rust tint on Deviation ONLY) */}
        <g>
          {preparedCards.map((card) => {
            const {
              node,
              idx,
              state,
              sv,
              num,
              titleLines,
              mechLines,
              valueStr,
              subLines,
              pillLabel,
              pillW,
              relTitleY,
              relMechY,
            } = card;
            const x = padX + idx * (cardW + gap);
            const isActive = hiNodes ? hiNodes.has(node.id) : false;
            const hasActiveStep = Boolean(hiNodes);

            // Inactive cards stay crisp at 0.88–1.0 — NEVER 0.55! Zero frame-14 opacity snap.
            const baseEnter = skipEntranceFade
              ? 1
              : interpolate(localFrame, [idx * 3, idx * 3 + 14], [0, 1], {
                  extrapolateLeft: "clamp",
                  extrapolateRight: "clamp",
                });
            const targetOp = hasActiveStep ? (isActive ? 1 : 0.88) : 1;
            const cardOpacity = hasActiveStep ? baseEnter * targetOp : baseEnter;
            const liftY = isActive ? -5 * activeEase : 0;

            const pillX = x + cardW - 24 - pillW;
            const pillY = cardY + 26;
            const pillH = 30;
            const pillTextW = pillLabel.length * 7.6;
            const iconOffset = Math.max(pillX + 14, pillX + (pillW - (pillTextW + 18)) / 2 + 4);

            const borderColor = isActive
              ? sv.color
              : state === "deviation"
                ? toneTint("deviation", 0.44)
                : EDITORIAL_THEME.rule;
            const borderWidth = isActive ? 2.5 : 1.25;

            const titleY = cardY + relTitleY;
            const mechY = cardY + relMechY;
            const ruleY = cardY + 220 + maxExtraH;
            const valueFontSize =
              valueStr.length > 11 ? 34 : valueStr.length > 7 ? 46 : cardW < 300 ? 44 : 56;
            const valueY = cardY + 294 + maxExtraH;
            const subY = cardY + 332 + maxExtraH;

            return (
              <g
                key={node.id}
                opacity={cardOpacity}
                transform={`translate(0, ${liftY.toFixed(2)})`}
              >
                {/* Whisper-quiet deterministic elevation shadow on active card */}
                {isActive ? (
                  <rect
                    x={x}
                    y={cardY + 6}
                    width={cardW}
                    height={cardH}
                    rx={10}
                    fill={EDITORIAL_THEME.ink}
                    opacity={0.055 * activeEase}
                  />
                ) : null}

                {/* Card background */}
                <rect
                  x={x}
                  y={cardY}
                  width={cardW}
                  height={cardH}
                  rx={10}
                  fill={sv.cardFill}
                />

                {/* Clipped 4px top accent bar flush with rx=10 corners */}
                <g clipPath={`url(#${prefix}_sf_clip_${idx})`}>
                  <rect
                    x={x}
                    y={cardY}
                    width={cardW}
                    height={4}
                    fill={sv.color}
                  />
                </g>

                {/* Crisp solid border (2.5px on active card) */}
                <rect
                  x={x}
                  y={cardY}
                  width={cardW}
                  height={cardH}
                  rx={10}
                  fill="none"
                  stroke={borderColor}
                  strokeWidth={borderWidth}
                />

                {/* Card step index */}
                <text
                  x={x + 26}
                  y={pillY + 21}
                  fill={EDITORIAL_THEME.muted}
                  fontSize={16}
                  fontWeight={700}
                  letterSpacing="0.08em"
                  style={{ fontVariantNumeric: "tabular-nums" }}
                >
                  {num}
                </text>

                {/* Explicit non-color state pill (`● Normal` / `◐ Mild drift` / `▲ Deviation`) */}
                <g>
                  <rect
                    x={pillX}
                    y={pillY}
                    width={pillW}
                    height={pillH}
                    rx={15}
                    fill={sv.pillBg}
                    stroke={sv.color}
                    strokeWidth={1}
                    strokeOpacity={0.38}
                  />
                  <StateIcon
                    state={state}
                    cx={iconOffset}
                    cy={pillY + pillH / 2}
                    color={sv.color}
                    size={4.5}
                  />
                  <text
                    x={iconOffset + 12}
                    y={pillY + 20}
                    textAnchor="start"
                    fill={sv.color}
                    fontSize={14}
                    fontWeight={700}
                    letterSpacing="0.02em"
                  >
                    {pillLabel}
                  </text>
                </g>

                {/* Serif card title */}
                <text
                  x={x + 26}
                  y={titleY}
                  fill={EDITORIAL_THEME.ink}
                  fontFamily={EDITORIAL_THEME.serifFont}
                  fontSize={25}
                  fontWeight={700}
                >
                  {titleLines.map((line, li) => (
                    <tspan key={li} x={x + 26} dy={li === 0 ? 0 : "1.18em"}>
                      {line}
                    </tspan>
                  ))}
                </text>

                {/* Normal mechanism sentence */}
                {mechLines.length > 0 ? (
                  <text
                    x={x + 26}
                    y={mechY}
                    fill={EDITORIAL_THEME.muted}
                    fontSize={17}
                    fontWeight={400}
                  >
                    {mechLines.map((line, li) => (
                      <tspan key={li} x={x + 26} dy={li === 0 ? 0 : "1.34em"}>
                        {line}
                      </tspan>
                    ))}
                  </text>
                ) : null}

                {/* Decorative interior hairline separating mechanism from this week's reading */}
                <line
                  x1={x + 26}
                  x2={x + cardW - 26}
                  y1={ruleY}
                  y2={ruleY}
                  stroke={state === "deviation" ? toneTint("deviation", 0.22) : EDITORIAL_THEME.rule}
                  strokeWidth={1}
                />

                {/* Decisive tabular figure */}
                <text
                  x={x + 26}
                  y={valueY}
                  fill={state === "deviation" ? EDITORIAL_THEME.deviation : EDITORIAL_THEME.ink}
                  fontFamily={EDITORIAL_THEME.serifFont}
                  fontSize={valueFontSize}
                  fontWeight={700}
                  letterSpacing="-0.015em"
                  style={{ fontVariantNumeric: "tabular-nums" }}
                >
                  {valueStr}
                </text>

                {/* Compact sublabel / date & caveat */}
                {subLines.length > 0 ? (
                  <text
                    x={x + 26}
                    y={subY}
                    fill={EDITORIAL_THEME.muted}
                    fontSize={15.5}
                    fontWeight={400}
                  >
                    {subLines.map((line, li) => (
                      <tspan key={li} x={x + 26} dy={li === 0 ? 0 : "1.34em"}>
                        {line}
                      </tspan>
                    ))}
                  </text>
                ) : null}
              </g>
            );
          })}
        </g>

        {/* Quiet non-color state legend */}
        <g transform={`translate(${width / 2 - 420}, ${height - 28})`}>
          <StateIcon state="normal" cx={6} cy={-5.5} color={EDITORIAL_THEME.accent} size={5} />
          <text x={20} y={0} fill={EDITORIAL_THEME.accent} fontSize={17} fontWeight={700}>
            Normal
          </text>
          <text x={94} y={0} fill={EDITORIAL_THEME.muted} fontSize={17} fontWeight={400}>
            within operating band
          </text>

          <StateIcon state="drift" cx={304} cy={-5.5} color={EDITORIAL_THEME.muted} size={5} />
          <text x={318} y={0} fill={EDITORIAL_THEME.muted} fontSize={17} fontWeight={700}>
            Mild drift
          </text>
          <text x={410} y={0} fill={EDITORIAL_THEME.muted} fontSize={17} fontWeight={400}>
            near band edge
          </text>

          <StateIcon state="deviation" cx={568} cy={-5.5} color={EDITORIAL_THEME.deviation} size={5} />
          <text x={582} y={0} fill={EDITORIAL_THEME.deviation} fontSize={17} fontWeight={700}>
            Deviation
          </text>
          <text x={678} y={0} fill={EDITORIAL_THEME.muted} fontSize={17} fontWeight={400}>
            outside normal range
          </text>
        </g>
      </svg>

      {/* Editorial caption + source note */}
      <div
        style={{
          marginTop: 8,
          width: "100%",
          maxWidth: width,
          display: "flex",
          justifyContent: "space-between",
          alignItems: "baseline",
          gap: 32,
          borderTop: `1px solid ${EDITORIAL_THEME.rule}`,
          paddingTop: 12,
        }}
      >
        <span
          style={{
            fontFamily: EDITORIAL_THEME.serifFont,
            fontSize: 19,
            fontStyle: "italic",
            fontWeight: 400,
            color: EDITORIAL_THEME.muted,
          }}
        >
          {schematic.caption}
        </span>
        <span
          style={{
            flexShrink: 0,
            fontFamily: EDITORIAL_THEME.sansFont,
            fontSize: 17,
            fontWeight: 700,
            color: EDITORIAL_THEME.muted,
          }}
        >
          {schematic.source_note}
        </span>
      </div>
    </div>
  );
};

export const EditorialSchematic: React.FC<{
  schematic: DeskSchematic;
  words?: WordTiming[];
  beatStartS?: number;
  beatEndS?: number;
  activeStepId?: string | null;
  dataRoot?: Record<string, unknown>;
  citedValues?: Record<string, unknown>[];
  width?: number;
  height?: number;
  startDelayFrames?: number;
  skipEntranceFade?: boolean;
}> = ({
  schematic,
  words = [],
  beatStartS = 0,
  beatEndS = 10,
  activeStepId = null,
  dataRoot,
  citedValues,
  width = 1680,
  height = 660,
  startDelayFrames = 0,
  skipEntranceFade = false,
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();

  if (schematic.archetype === "simple_flow") {
    return (
      <SimpleFlowSchematic
        schematic={schematic}
        words={words}
        beatStartS={beatStartS}
        beatEndS={beatEndS}
        activeStepId={activeStepId}
        dataRoot={dataRoot}
        citedValues={citedValues}
        width={width}
        height={height}
        startDelayFrames={startDelayFrames}
        skipEntranceFade={skipEntranceFade}
      />
    );
  }

  const localFrame = Math.max(0, frame - startDelayFrames);
  const prefix = schematic.id;
  const boxes = layoutNodes(schematic, width, height, dataRoot, citedValues);
  const boxMap = new Map<string, NodeBox>(boxes.map((b) => [b.node.id, b]));

  const steps = schematic.steps ?? [];
  let activeStep = activeStepId
    ? steps.find((s) => s.step_id === activeStepId) ?? null
    : null;
  let stepLocalFrame = localFrame;

  if (!activeStep && steps.length > 0) {
    const boundaries = resolveMonotonicStepFrames(words, beatStartS, beatEndS, steps, fps);
    let activeIdx = 0;
    for (let i = 0; i < boundaries.length; i++) {
      if (frame >= boundaries[i]) {
        activeIdx = i;
      }
    }
    activeStep = steps[activeIdx];
    stepLocalFrame = Math.max(0, frame - (boundaries[activeIdx] ?? 0));
  }

  const hiNodes = activeStep ? new Set(activeStep.highlight_nodes) : null;
  const hiEdges = activeStep ? new Set(activeStep.highlight_edges) : null;

  const drawProg = interpolate(localFrame, [0, 32], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.out(Easing.cubic),
  });
  const stepPulse = interpolate(stepLocalFrame, [0, 14], [0.88, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  const renderArchetypeBackdrop = (): React.ReactNode => {
    if (schematic.archetype === "tension_scale") {
      return (
        <g opacity={0.45}>
          <line
            x1={220}
            x2={width - 220}
            y1={height / 2}
            y2={height / 2}
            stroke={EDITORIAL_THEME.ink}
            strokeWidth={2}
            strokeDasharray="6 6"
          />
          <polygon
            points={`${width / 2 - 26},${height - 110} ${width / 2 + 26},${height - 110} ${width / 2},${height / 2 + 12}`}
            fill="none"
            stroke={EDITORIAL_THEME.muted}
            strokeWidth={2}
          />
        </g>
      );
    }
    if (schematic.archetype === "causal_loop") {
      return (
        <ellipse
          cx={width / 2}
          cy={76 + (height - 172) / 2}
          rx={(width - 224) * 0.36}
          ry={(height - 172) * 0.35}
          fill="none"
          stroke={EDITORIAL_THEME.rule}
          strokeWidth={2}
          strokeDasharray="5 7"
        />
      );
    }
    return null;
  };

  return (
    <div style={{ width: "100%", display: "flex", flexDirection: "column", alignItems: "center" }}>
      <svg
        width={width}
        height={height}
        viewBox={`0 0 ${width} ${height}`}
        role="img"
        aria-label={schematic.aria_label}
        style={{
          fontFamily: EDITORIAL_THEME.sansFont,
          overflow: "visible",
          maxWidth: "100%",
          height: "auto",
        }}
      >
        <title>{schematic.alt}</title>
        <defs>
          <marker
            id={`${prefix}_arrow_pos`}
            viewBox="0 0 10 10"
            refX="8.5"
            refY="5"
            markerWidth="6.5"
            markerHeight="6.5"
            orient="auto-start-reverse"
          >
            <path d="M 0 1 L 9 5 L 0 9 z" fill={EDITORIAL_THEME.accent} />
          </marker>
          <marker
            id={`${prefix}_arrow_neg`}
            viewBox="0 0 10 10"
            refX="8.5"
            refY="5"
            markerWidth="6.5"
            markerHeight="6.5"
            orient="auto-start-reverse"
          >
            <path d="M 0 1 L 9 5 L 0 9 z" fill={EDITORIAL_THEME.deviation} />
          </marker>
          <marker
            id={`${prefix}_arrow_neu`}
            viewBox="0 0 10 10"
            refX="8.5"
            refY="5"
            markerWidth="6.5"
            markerHeight="6.5"
            orient="auto-start-reverse"
          >
            <path d="M 1 1 L 9 5 L 1 9 L 3 5 z" fill={EDITORIAL_THEME.muted} />
          </marker>
        </defs>

        {renderArchetypeBackdrop()}

        <g>
          {schematic.edges.map((edge, idx) => {
            const a = boxMap.get(edge.from);
            const b = boxMap.get(edge.to);
            if (!a || !b) return null;
            const edgeKey = edge.id ?? `${edge.from}_${edge.to}_${idx}`;
            const isHi = hiEdges ? hiEdges.has(edgeKey) || (edge.id ? hiEdges.has(edge.id) : false) : true;
            const strokeColor =
              edge.polarity === "positive"
                ? EDITORIAL_THEME.accent
                : edge.polarity === "negative"
                  ? EDITORIAL_THEME.deviation
                  : EDITORIAL_THEME.muted;
            const markerId =
              edge.polarity === "positive"
                ? `${prefix}_arrow_pos`
                : edge.polarity === "negative"
                  ? `${prefix}_arrow_neg`
                  : `${prefix}_arrow_neu`;
            const fromAbove = a.cy < b.cy - 20;
            const fromBelow = a.cy > b.cy + 20;
            const portOffsetY = fromAbove ? -Math.min(28, b.h * 0.25) : fromBelow ? Math.min(28, b.h * 0.25) : 0;
            const bendOffsetX = fromAbove ? -22 : fromBelow ? 22 : 0;
            const { d, labelX, labelY } = buildEdgePath(
              a,
              b,
              edge,
              boxes,
              height,
              schematic.archetype,
              portOffsetY,
              bendOffsetX,
            );
            const dash = polarityDash(edge.polarity);
            const edgeOpacity = hiEdges ? (isHi ? 0.96 * stepPulse : 0.42) : 0.9;
            const sw = weightWidth(edge.weight) + (hiEdges && isHi ? 0.8 : 0);

            const inkDrawProps = dash
              ? { strokeDasharray: dash, opacity: edgeOpacity * drawProg }
              : { pathLength: 1, strokeDasharray: "1", strokeDashoffset: 1 - drawProg, opacity: edgeOpacity };

            return (
              <g key={edgeKey}>
                <path
                  d={d}
                  fill="none"
                  stroke={strokeColor}
                  strokeWidth={sw}
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  markerEnd={drawProg > 0.72 ? `url(#${markerId})` : undefined}
                  {...inkDrawProps}
                />
                {edge.label && drawProg > 0.55 ? (
                  (() => {
                    const pillW = Math.max(76, edge.label.length * 9.2 + 36);
                    return (
                      <g opacity={edgeOpacity}>
                        <rect
                          x={labelX - pillW / 2}
                          y={labelY - 14}
                          width={pillW}
                          height={26}
                          rx={13}
                          fill={EDITORIAL_THEME.paper}
                          stroke={strokeColor}
                          strokeWidth={1.25}
                        />
                        <text
                          x={labelX}
                          y={labelY + 4}
                          textAnchor="middle"
                          fill={EDITORIAL_THEME.ink}
                          fontSize={16}
                          fontWeight={700}
                        >
                          {`${polaritySign(edge.polarity)} ${edge.label}`}
                        </text>
                      </g>
                    );
                  })()
                ) : null}
              </g>
            );
          })}
        </g>

        <g>
          {boxes.map((box, idx) => {
            const isHi = hiNodes ? hiNodes.has(box.node.id) : true;
            // Inactive cards stay legible at 0.85–1.0 — NEVER 0.42–0.55
            const nodeOpacity = hiNodes
              ? isHi
                ? 1 * stepPulse
                : 0.85
              : interpolate(localFrame, [idx * 3, idx * 3 + 14], [0, 1], {
                  extrapolateLeft: "clamp",
                  extrapolateRight: "clamp",
                });

            const totalTextH =
              box.labelLines.length * 25 +
              (box.valueStr ? 34 : 0) +
              box.subLines.length * 21;
            let cursorY = box.cy - totalTextH / 2 + 19;

            const labelStartY = cursorY;
            cursorY += box.labelLines.length * 25;
            const valueY = cursorY + 6;
            if (box.valueStr) cursorY += 34;
            const subStartY = cursorY + 2;

            return (
              <g key={box.node.id} opacity={nodeOpacity}>
                {renderShapePrimitive(box, Boolean(hiNodes && isHi))}

                <text
                  x={box.cx - box.w / 2 + 16}
                  y={box.cy - box.h / 2 + 22}
                  fill={box.color}
                  fontSize={14}
                  fontWeight={700}
                >
                  {shapeGlyph(box.node.shape)}
                </text>

                <text
                  x={box.cx}
                  y={labelStartY}
                  textAnchor="middle"
                  fill={EDITORIAL_THEME.ink}
                  fontSize={22}
                  fontWeight={700}
                >
                  {box.labelLines.map((line, li) => (
                    <tspan key={li} x={box.cx} dy={li === 0 ? 0 : "1.15em"}>
                      {line}
                    </tspan>
                  ))}
                </text>

                {box.valueStr ? (
                  <text
                    x={box.cx}
                    y={valueY}
                    textAnchor="middle"
                    fill={EDITORIAL_THEME.ink}
                    fontFamily={EDITORIAL_THEME.serifFont}
                    fontSize={24}
                    fontWeight={700}
                    style={{ fontVariantNumeric: "tabular-nums" }}
                  >
                    {box.valueStr}
                  </text>
                ) : null}

                {box.subLines.length > 0 ? (
                  <text
                    x={box.cx}
                    y={subStartY}
                    textAnchor="middle"
                    fill={EDITORIAL_THEME.ink}
                    fontSize={17}
                    fontWeight={400}
                  >
                    {box.subLines.map((line, li) => (
                      <tspan key={li} x={box.cx} dy={li === 0 ? 0 : "1.15em"}>
                        {line}
                      </tspan>
                    ))}
                  </text>
                ) : null}
              </g>
            );
          })}
        </g>

        <g transform={`translate(${width / 2 - 480}, ${height - 18})`}>
          <line x1={0} x2={36} y1={-6} y2={-6} stroke={EDITORIAL_THEME.accent} strokeWidth={3.2} />
          <text x={46} y={0} fill={EDITORIAL_THEME.muted} fontSize={18} fontWeight={700}>
            + Supports / feeds
          </text>

          <line x1={240} x2={276} y1={-6} y2={-6} stroke={EDITORIAL_THEME.deviation} strokeWidth={3.2} strokeDasharray="10 6" />
          <text x={286} y={0} fill={EDITORIAL_THEME.muted} fontSize={18} fontWeight={700}>
            − Drains / tightens
          </text>

          <line x1={485} x2={521} y1={-6} y2={-6} stroke={EDITORIAL_THEME.muted} strokeWidth={3.2} strokeDasharray="3 5" />
          <text x={531} y={0} fill={EDITORIAL_THEME.muted} fontSize={18} fontWeight={700}>
            · Caps / bounds
          </text>

          <text x={695} y={0} fill={EDITORIAL_THEME.muted} fontSize={18} fontWeight={400}>
            ■ Reservoir · ◆ Gate · ▲ Gauge · ▬ Pipe
          </text>
        </g>
      </svg>

      <div
        style={{
          marginTop: 8,
          width: "100%",
          maxWidth: width,
          display: "flex",
          justifyContent: "space-between",
          alignItems: "baseline",
          gap: 32,
          borderTop: `1px solid ${EDITORIAL_THEME.rule}`,
          paddingTop: 12,
        }}
      >
        <span
          style={{
            fontFamily: EDITORIAL_THEME.serifFont,
            fontSize: 19,
            fontStyle: "italic",
            fontWeight: 400,
            color: EDITORIAL_THEME.muted,
          }}
        >
          {schematic.caption}
        </span>
        <span
          style={{
            flexShrink: 0,
            fontFamily: EDITORIAL_THEME.sansFont,
            fontSize: 17,
            fontWeight: 700,
            color: EDITORIAL_THEME.muted,
          }}
        >
          {schematic.source_note}
        </span>
      </div>
    </div>
  );
};
