import React from "react";
import { AbsoluteFill, interpolate, Loop, OffthreadVideo, staticFile, useCurrentFrame, useVideoConfig } from "remotion";
import { THEME } from "../theme";
import type { WordTiming } from "../schema";

export const VeoBackdrop: React.FC<{
  srcFile?: string;
  clipFrames?: number;
  beatDurationFrames?: number;
  children?: React.ReactNode;
}> = ({ srcFile, clipFrames = 96, beatDurationFrames, children }) => {
  const frame = useCurrentFrame();
  const { durationInFrames } = useVideoConfig();
  const scaleSpan = Math.max(1, beatDurationFrames ?? durationInFrames);
  const scale = interpolate(frame, [0, scaleSpan], [1.0, 1.05], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  return (
    <AbsoluteFill style={{ backgroundColor: THEME.darkBg, overflow: "hidden" }}>
      {srcFile ? (
        <div
          style={{
            position: "absolute",
            inset: 0,
            transform: `scale(${scale})`,
            transformOrigin: "center center",
          }}
        >
          <Loop durationInFrames={Math.max(1, Math.round(clipFrames))}>
            <OffthreadVideo
              src={staticFile(srcFile)}
              muted
              style={{
                width: "100%",
                height: "100%",
                objectFit: "cover",
                opacity: 0.42,
              }}
            />
          </Loop>
        </div>
      ) : null}
      {/* Translucent RGBA scrim — never backdrop-filter: blur() over video */}
      <AbsoluteFill
        style={{
          background:
            "linear-gradient(125deg, rgba(11,14,20,0.88) 0%, rgba(16,22,36,0.62) 55%, rgba(11,14,20,0.88) 100%)",
        }}
      />
      {children}
    </AbsoluteFill>
  );
};

export const CornerBadge: React.FC<{
  text: string;
  startFrame?: number;
  endFrame?: number;
  light?: boolean;
}> = ({ text, startFrame = 48, endFrame = 120, light = false }) => {
  const frame = useCurrentFrame();
  if (frame < startFrame || frame > endFrame) return null;
  const opacity = interpolate(frame, [startFrame, startFrame + 10, endFrame - 10, endFrame], [0, 1, 1, 0], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  return (
    <div
      style={{
        position: "absolute",
        top: 28,
        left: THEME.sideMargin,
        maxWidth: 680,
        opacity,
        fontSize: 20,
        fontWeight: 700,
        letterSpacing: "0.06em",
        color: light ? THEME.paperText : THEME.darkText,
        backgroundColor: light ? "rgba(255,255,255,0.92)" : "rgba(17,24,39,0.85)",
        border: `1px solid ${light ? THEME.paperBorder : THEME.darkBorder}`,
        borderRadius: 8,
        padding: "6px 14px",
        textTransform: "uppercase",
        whiteSpace: "nowrap",
        overflow: "hidden",
        textOverflow: "ellipsis",
      }}
    >
      {text}
    </div>
  );
};

export const SourceFootnote: React.FC<{ text: string; flags?: string[]; light?: boolean }> = ({
  text,
  flags = [],
  light = false,
}) => (
  <div
    style={{
      position: "absolute",
      top: 28,
      right: THEME.sideMargin,
      maxWidth: 960,
      display: "flex",
      alignItems: "center",
      gap: 10,
      fontSize: 20,
      color: light ? THEME.paperMuted : THEME.darkMuted,
      fontWeight: 700,
      whiteSpace: "nowrap",
      overflow: "hidden",
    }}
  >
    {flags.map((f) => {
      const color =
        f === "P"
          ? light ? THEME.paperAmber : THEME.amber
          : f === "S"
            ? light ? THEME.paperVermilion : THEME.vermilion
            : light ? THEME.paperBlue : THEME.blue;
      const bg =
        f === "P"
          ? light ? "rgba(194,65,12,0.10)" : "rgba(251,146,60,0.20)"
          : f === "S"
            ? light ? "rgba(185,28,28,0.10)" : "rgba(248,113,113,0.20)"
            : light ? "rgba(29,78,216,0.10)" : "rgba(96,165,250,0.20)";
      return (
        <span
          key={f}
          style={{
            flexShrink: 0,
            fontSize: 16,
            fontWeight: 800,
            padding: "2px 8px",
            borderRadius: 6,
            backgroundColor: bg,
            color,
            border: "1px solid currentColor",
          }}
        >
          {f === "P" ? "P·prelim" : f === "S" ? "S·stale" : "inv. quote"}
        </span>
      );
    })}
    <span style={{ overflow: "hidden", textOverflow: "ellipsis", minWidth: 0 }}>{text}</span>
  </div>
);

export const ChapterTitleBar: React.FC<{ actLabel: string; title: string; light?: boolean }> = ({
  actLabel,
  title,
  light = false,
}) => (
  <div
    style={{
      position: "absolute",
      top: 76,
      left: THEME.sideMargin,
      right: THEME.sideMargin,
      display: "flex",
      alignItems: "baseline",
      gap: 16,
      whiteSpace: "nowrap",
      overflow: "hidden",
    }}
  >
    <span
      style={{
        flexShrink: 0,
        fontSize: 20,
        fontWeight: 900,
        letterSpacing: "0.1em",
        color: light ? THEME.paperTeal : THEME.teal,
        textTransform: "uppercase",
      }}
    >
      {actLabel}
    </span>
    <span
      style={{
        fontSize: 40,
        fontWeight: 900,
        color: light ? THEME.paperText : THEME.darkText,
        letterSpacing: "-0.02em",
        overflow: "hidden",
        textOverflow: "ellipsis",
        minWidth: 0,
      }}
    >
      {title}
    </span>
  </div>
);

function buildCaptionChunks(words: WordTiming[], maxChars = 58): { start: number; end: number }[] {
  const chunks: { start: number; end: number }[] = [];
  let start = 0;
  let len = 0;
  for (let i = 0; i < words.length; i++) {
    const wordLen = words[i].word.length;
    const added = wordLen + (i > start ? 1 : 0);
    if (i > start && len + added > maxChars) {
      chunks.push({ start, end: i });
      start = i;
      len = wordLen;
    } else {
      len += added;
    }
  }
  if (start < words.length) {
    chunks.push({ start, end: words.length });
  }
  // Avoid trailing 1-word orphan chunks by merging or rebalancing with previous chunk.
  if (chunks.length >= 2) {
    const last = chunks[chunks.length - 1];
    const prev = chunks[chunks.length - 2];
    if (last.end - last.start === 1 && prev.end - prev.start >= 3) {
      const prevLen = words
        .slice(prev.start, prev.end)
        .map((w) => w.word)
        .join(" ").length;
      const orphanLen = words[last.start].word.length;
      if (prevLen + 1 + orphanLen <= maxChars + 14) {
        prev.end = last.end;
        chunks.pop();
      } else {
        prev.end -= 1;
        last.start -= 1;
      }
    }
  }
  return chunks;
}

export const CaptionBar: React.FC<{
  words: WordTiming[];
  episodeStartS: number;
  light?: boolean;
}> = ({ words, episodeStartS, light = false }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const nowS = episodeStartS + frame / fps;

  // Use adjacent-word boundary so rapid (<80ms gap) words never lag on the prior word.
  let activeIdx = -1;
  for (let i = 0; i < words.length; i++) {
    const w = words[i];
    const nextStart = words[i + 1]?.start_s ?? w.end_s + 0.08;
    const upper = Math.min(nextStart, w.end_s + 0.08);
    if (nowS >= w.start_s && nowS < upper) {
      activeIdx = i;
    }
  }
  if (activeIdx === -1) return null;

  const chunks = buildCaptionChunks(words, 58);
  const activeChunk = chunks.find((c) => activeIdx >= c.start && activeIdx < c.end) ?? {
    start: Math.max(0, activeIdx - 3),
    end: Math.min(words.length, activeIdx + 5),
  };
  const slice = words.slice(activeChunk.start, activeChunk.end);
  const spk = words[activeIdx].speaker ?? "strategist";

  return (
    <div
      style={{
        position: "absolute",
        bottom: THEME.captionBottom,
        left: THEME.sideMargin,
        right: THEME.sideMargin,
        display: "flex",
        justifyContent: "center",
        pointerEvents: "none",
      }}
    >
      <div
        style={{
          maxWidth: 1520,
          maxHeight: 112,
          overflow: "hidden",
          backgroundColor: light ? "rgba(15,23,42,0.94)" : "rgba(11,14,20,0.88)",
          border: `1px solid ${spk === "skeptic" ? "rgba(251,146,60,0.5)" : "rgba(45,212,191,0.45)"}`,
          borderRadius: 12,
          padding: "10px 24px",
          fontSize: THEME.captionFontSize,
          lineHeight: 1.24,
          fontWeight: 700,
          textAlign: "center",
          display: "-webkit-box",
          WebkitLineClamp: 2,
          WebkitBoxOrient: "vertical",
        }}
      >
        <span
          style={{
            fontSize: 20,
            fontWeight: 900,
            marginRight: 14,
            color: spk === "skeptic" ? THEME.amber : THEME.teal,
            letterSpacing: "0.08em",
            textTransform: "uppercase",
            verticalAlign: "middle",
          }}
        >
          {spk === "skeptic" ? "Skeptic" : "Lead"}
        </span>
        {slice.map((w, i) => {
          const isCurrent = activeChunk.start + i === activeIdx;
          return (
            <span
              key={`${w.start_s}-${activeChunk.start + i}`}
              style={{
                color: isCurrent ? "#ffffff" : "#cbd5e1",
                backgroundColor: isCurrent ? "rgba(45,212,191,0.22)" : "transparent",
                borderRadius: 4,
                padding: isCurrent ? "0 4px" : "0",
                marginRight: 8,
              }}
            >
              {w.word}
            </span>
          );
        })}
      </div>
    </div>
  );
};
