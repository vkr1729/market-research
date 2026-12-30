// Pure zero-dependency scene theme & geometry helpers.
// STRICT RULE: ZERO `remotion` imports anywhere under `video/src/scenes/`.

import React from "react";
import type { StoryboardState, StoryboardTone } from "../storyboardSchema";

export const SCENE_W = 800;
export const SCENE_H = 450;

export const SCENE_COLORS = {
  paper: "#FAFAF8",
  surface: "#F3F2EF",
  cardWhite: "#FFFFFF",
  rule: "#E2E0DB",
  ink: "#1E2022",
  muted: "#5C6166",
  accent: "#3D4F44",
  accentTint: "#EEF1EF",
  deviation: "#8C3B2B",
  deviationTint: "#F6ECE9",
  inactive: "#9AA0A6",
  inactiveTint: "#F1F2F3",
  coldBg: "#1E2022",
  coldText: "#FAFAF8",
  coldAccent: "#C8D1CA",
} as const;

export const SCENE_FONTS = {
  display: '"Noto Serif Display", Georgia, "Iowan Old Style", serif',
  serif: '"Noto Serif", Georgia, "Iowan Old Style", serif',
  sans: '"Lato", system-ui, -apple-system, sans-serif',
} as const;

export function safePrefix(raw: string): string {
  const cleaned = raw.toLowerCase().replace(/[^a-z0-9_]/g, "_");
  return cleaned || "scene";
}

export function clamp01(v: number | undefined): number {
  if (typeof v !== "number" || !Number.isFinite(v)) return 1;
  return Math.max(0, Math.min(1, v));
}

export function easeOutCubic(t: number): number {
  const x = clamp01(t);
  return 1 - Math.pow(1 - x, 3);
}

export function segProgress(progress: number, start: number, end: number): number {
  if (end <= start) return progress >= end ? 1 : 0;
  return easeOutCubic((clamp01(progress) - start) / (end - start));
}

export function toneColor(role: StoryboardTone | undefined): string {
  switch (role) {
    case "accent":
      return SCENE_COLORS.accent;
    case "deviation":
      return SCENE_COLORS.deviation;
    case "muted":
      return SCENE_COLORS.muted;
    case "inactive":
      return SCENE_COLORS.inactive;
    case "ink":
    default:
      return SCENE_COLORS.ink;
  }
}

export function stateMeta(state: StoryboardState, customLabel?: string) {
  switch (state) {
    case "deviation":
      return {
        color: SCENE_COLORS.deviation,
        bg: SCENE_COLORS.deviationTint,
        border: "#CFAEA7",
        label: customLabel?.trim() || "Deviation",
      };
    case "drift":
      return {
        color: SCENE_COLORS.muted,
        bg: "#EDEEEF",
        border: "#C8CCD0",
        label: customLabel?.trim() || "Mild drift",
      };
    case "normal":
    default:
      return {
        color: SCENE_COLORS.accent,
        bg: SCENE_COLORS.accentTint,
        border: "#BBC5BE",
        label: customLabel?.trim() || "Normal",
      };
  }
}

export function wrapText(text: string, maxChars: number, maxLines = 2): string[] {
  const cleaned = text.trim().replace(/\s+/g, " ");
  if (!cleaned) return [];
  const words = cleaned.split(" ");
  const lines: string[] = [];
  let cur = "";
  for (const w of words) {
    const candidate = cur ? `${cur} ${w}` : w;
    if (candidate.length <= maxChars || !cur) {
      cur = candidate;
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
  if (joinedLen < cleaned.length && lines.length > 0) {
    const last = lines[lines.length - 1];
    lines[lines.length - 1] =
      last.length >= maxChars ? `${last.slice(0, Math.max(1, maxChars - 1)).trimEnd()}…` : `${last}…`;
  }
  return lines;
}

export const StateGlyph: React.FC<{
  state: StoryboardState;
  cx: number;
  cy: number;
  color: string;
  size?: number;
}> = ({ state, cx, cy, color, size = 4.5 }) => {
  if (state === "deviation") {
    const h = size * 1.05;
    const pts = `${cx},${cy - h} ${cx + size * 1.1},${cy + h * 0.85} ${cx - size * 1.1},${cy + h * 0.85}`;
    return React.createElement("polygon", { points: pts, fill: color, "aria-hidden": "true" });
  }
  if (state === "drift") {
    return React.createElement(
      "g",
      { "aria-hidden": "true" },
      React.createElement("circle", { cx, cy, r: size, fill: "none", stroke: color, strokeWidth: 1.35 }),
      React.createElement("path", {
        d: `M ${cx} ${cy - size} A ${size} ${size} 0 0 0 ${cx} ${cy + size} Z`,
        fill: color,
      }),
    );
  }
  return React.createElement("circle", { cx, cy, r: size * 0.92, fill: color, "aria-hidden": "true" });
};

export function niceTicks(minVal: number, maxVal: number, count = 4): number[] {
  const span = maxVal - minVal;
  if (!Number.isFinite(span) || span <= 0) return [minVal];
  const rawStep = span / Math.max(1, count);
  const pow = Math.pow(10, Math.floor(Math.log10(rawStep)));
  const norm = rawStep / pow;
  const nice = norm <= 1 ? 1 : norm <= 2 ? 2 : norm <= 5 ? 5 : 10;
  const step = nice * pow;
  const start = Math.ceil(minVal / step) * step;
  const out: number[] = [];
  for (let v = start; v <= maxVal + step * 1e-6; v += step) {
    out.push(Number(v.toFixed(6)));
  }
  return out;
}

export function fmtTick(v: number, unit = ""): string {
  const abs = Math.abs(v);
  const numStr =
    Number.isInteger(v)
      ? v.toString()
      : abs >= 10
        ? v.toFixed(1).replace(/\.0$/, "")
        : v.toFixed(2).replace(/0$/, "").replace(/\.$/, "");
  const u = unit.trim();
  if (u === "$B" || u === "$T") {
    return `${v < 0 ? "−" : ""}$${Math.abs(Number(numStr))}${u.slice(1)}`;
  }
  if (u === "%") return `${numStr}%`;
  if (u === "bp") return `${numStr} bp`;
  return u ? `${numStr} ${u}` : numStr;
}
