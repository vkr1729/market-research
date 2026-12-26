import React, { useState } from "react";
import { AbsoluteFill, Img, Sequence, staticFile } from "remotion";
import { THEME } from "./theme";
import { useLatoFonts } from "./fonts";
import type { EpisodeBundle, WordTiming } from "./schema";
import {
  buildBeatWindows,
  deriveTotalFrames,
  filterWindowsByAct,
  sliceWordsForBeat,
  type BeatWindow,
} from "./timing";
import { CaptionBar, ChapterTitleBar, CornerBadge, SourceFootnote, VeoBackdrop } from "./components/Shared";
import { AnimatedLineChart, AnimatedWaterfall, RegimeGauge } from "./components/Charts";
import { AnimatedDAG, ScorecardGrid } from "./components/Macro";
import { AnimatedHistogram, AnimatedRRG, BreadthFunnel, CorrBreakBars, EndSlateView } from "./components/Extras";
import {
  CotPhaseQuadrant,
  DecompBar,
  DiversificationScatter,
  RegimeHeatmapStrip,
  SpreadDivergence,
  SyncedTape3Row,
  TermStructureCurve,
  ThreadTimeline,
} from "./components/ChartsMore";

export type EpisodeProps = {
  bundle: EpisodeBundle;
  totalFrames?: number;
  onlyAct?: string;
  backdrops?: string[];
  availableVeo?: string[];
};

function fmtVal(v: number | null | undefined, unit?: string | null): string {
  if (typeof v !== "number" || !Number.isFinite(v)) return "–";
  if (unit === "pct" || unit === "percent" || unit === "yield" || unit === "spread") return `${v.toFixed(2)}%`;
  if (unit === "bp") return `${v >= 0 ? "+" : ""}${v.toFixed(0)} bp`;
  return v.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

const BeatCanvas: React.FC<{
  bundle: EpisodeBundle;
  win: BeatWindow;
  words: WordTiming[];
  availableBackdrops: Set<string>;
  availableVeo: Set<string>;
}> = ({ bundle, win, words, availableBackdrops, availableVeo }) => {
  const [backdropFailed, setBackdropFailed] = useState(false);
  const { beat } = win;
  const light = beat.layout === "B";
  const fg = light ? THEME.paperText : THEME.darkText;
  const bg = light ? THEME.paperBg : THEME.darkBg;
  const actLabel = String(win.act).toLowerCase() === "slate" ? "Close" : `Act ${win.act}`;
  const isVeo = Boolean(beat.layout === "D" && win.veoTheme && availableVeo.has(win.veoTheme));

  const renderVisual = (): React.ReactNode => {
    switch (beat.visual_kind) {
      case "EndSlate":
        return <EndSlateView dashboardUrl="weekly-market-dashboard.vercel.app" />;
      case "VeoBackdrop": {
        const cards: { label: string; value: string; delta: string; tone: "teal" | "amber" | "vermilion" | "blue" }[] =
          beat.focus_keys.slice(0, 3).map((k) => {
            const r = bundle.instruments[k];
            const isBp = r?.unit === "yield" || r?.unit === "spread";
            return {
              label: r?.label ?? k.toUpperCase(),
              value: fmtVal(r?.last, r?.unit),
              delta:
                typeof r?.chg_1w === "number" && Number.isFinite(r.chg_1w)
                  ? `${r.chg_1w >= 0 ? "+" : ""}${r.chg_1w.toFixed(isBp ? 0 : 2)}${isBp ? " bp" : "%"} 1W`
                  : "",
              tone: (r?.chg_1w ?? 0) >= 0 ? "teal" : "amber",
            };
          });
        const reg = bundle.regime;
        if (String(win.act) === "1" && reg) {
          const regScore = Number(reg.score ?? 0);
          cards.unshift({
            label: "Regime",
            value: `${regScore >= 0 ? "+" : ""}${regScore}/8`,
            delta: String(reg.label ?? ""),
            tone: regScore >= 3 ? ("teal" as const) : regScore <= -3 ? ("vermilion" as const) : ("amber" as const),
          });
        }
        return <ScorecardGrid items={cards.slice(0, 4)} light={light} />;
      }
      case "ScorecardStrip": {
        const reg = Number(bundle.regime?.score ?? 0);
        const prev = Number(bundle.prev_week?.regime_score ?? 0);
        const liqScore = Number(bundle.liquidity?.score ?? 0);
        const ws = bundle.watch_scorecard;
        const wsItems = Array.isArray(ws?.items) ? (ws.items as Record<string, unknown>[]) : [];
        const wsHit =
          typeof ws?.hit === "number" && Number.isFinite(ws.hit)
            ? ws.hit
            : wsItems.filter(
                (it) =>
                  String(it?.result ?? it?.status ?? "").toLowerCase() === "hit" ||
                  it?.hit === true,
              ).length;
        const wsTotal =
          typeof ws?.total === "number" && Number.isFinite(ws.total)
            ? ws.total
            : wsItems.length;
        const wsValue = wsTotal > 0 ? `${wsHit} / ${wsTotal}` : "–";
        const ust10 = bundle.instruments.ust10;
        const regTone = reg >= 3 ? "teal" : reg <= -3 ? "vermilion" : "amber";
        const regFmt = reg > 0 ? `+${reg}` : `${reg}`;
        const prevFmt = prev > 0 ? `+${prev}` : `${prev}`;
        return (
          <ScorecardGrid
            items={[
              { label: "Regime Score", value: `${regFmt}/8`, delta: `from ${prevFmt}/8`, tone: regTone },
              { label: "Liquidity", value: `${liqScore > 0 ? "+" : ""}${liqScore}/${bundle.liquidity?.max ?? 4}`, delta: String(bundle.liquidity?.label ?? ""), tone: "blue" },
              { label: "10Y UST", value: fmtVal(ust10?.last, ust10?.unit ?? "yield"), delta: ust10?.prelim ? "prelim" : String(ust10?.last_date ?? ""), tone: "amber" },
              { label: "Watch Scorecard", value: wsValue, delta: "macro & index", tone: "blue" },
            ]}
            light={light}
          />
        );
      }
      case "RegimeGauge": {
        const vixChg = bundle.instruments.vix?.chg_1w;
        const vixDelta =
          typeof vixChg === "number" && Number.isFinite(vixChg)
            ? `${vixChg >= 0 ? "+" : ""}${vixChg.toFixed(1)}% 1W`
            : "–";
        return (
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-around", width: "100%" }}>
            <RegimeGauge score={Number(bundle.regime?.score ?? 0)} prevScore={Number(bundle.prev_week?.regime_score ?? 0)} label={String(bundle.regime?.label ?? "")} light={light} />
            <div style={{ width: 680 }}>
              <ScorecardGrid
                items={[
                  { label: "HY OAS", value: fmtVal(bundle.instruments.hy_oas?.last, bundle.instruments.hy_oas?.unit ?? "spread"), delta: `${fmtVal(bundle.instruments.hy_oas?.chg_1w, "bp")} 1W`, tone: "teal" },
                  { label: "VIX", value: fmtVal(bundle.instruments.vix?.last, "price"), delta: vixDelta, tone: "blue" },
                ]}
                light={light}
              />
            </div>
          </div>
        );
      }
      case "RegimeHeatmapStrip":
        return (
          <RegimeHeatmapStrip
            regimeHistory={bundle.regime_history}
            liquidity={bundle.liquidity}
            breadthHistory12w={(bundle.breadth_internals?.history_12w as Record<string, unknown>) ?? null}
            light={light}
          />
        );
      case "SyncedTape3Row":
        return (
          <SyncedTape3Row
            recentDaily={(bundle.recent_daily as Record<string, unknown>) ?? null}
            instruments={bundle.instruments}
            focusKeys={beat.focus_keys}
            light={light}
          />
        );
      case "TermStructureCurve":
        return (
          <TermStructureCurve
            curve={bundle.curve}
            vol={bundle.vol}
            curveRegime={(bundle.liquidity?.curve_regime as Record<string, unknown>) ?? null}
            instruments={bundle.instruments}
            focusKeys={beat.focus_keys}
            highlightSeries={beat.highlight_series}
            light={light}
          />
        );
      case "DecompBar":
        return (
          <DecompBar
            decomp10y={bundle.decomp_10y}
            minersBeta={bundle.miners_beta}
            instruments={bundle.instruments}
            focusKeys={beat.focus_keys}
            highlightSeries={beat.highlight_series}
            light={light}
          />
        );
      case "SpreadDivergence":
        return <SpreadDivergence instruments={bundle.instruments} focusKeys={beat.focus_keys} light={light} />;
      case "CotPhaseQuadrant":
        return <CotPhaseQuadrant positioning={bundle.positioning} focusKeys={beat.focus_keys} light={light} />;
      case "DiversificationScatter":
        return (
          <DiversificationScatter
            diversification={(bundle.diversification as Record<string, unknown>) ?? null}
            focusKeys={beat.focus_keys}
            highlightSeries={beat.highlight_series}
            light={light}
          />
        );
      case "ThreadTimeline":
        return <ThreadTimeline threads={bundle.threads} light={light} />;
      case "AnimatedHistogram":
        return <AnimatedHistogram values={(bundle.z_dist?.values as number[]) ?? []} light={light} />;
      case "AnimatedLineChart": {
        const s = (bundle.liquidity?.series as Record<string, { dates: string[]; values: (number | null)[] }>)?.net_liquidity;
        return s ? <AnimatedLineChart title="Net Liquidity ($T)" dates={s.dates} values={s.values} unit="T" light={light} /> : null;
      }
      case "AnimatedWaterfall": {
        const attr = ((bundle.gold_fv?.chg26w_fit as Record<string, any>)?.attribution ?? {}) as Record<string, number>;
        return (
          <AnimatedWaterfall
            bars={[
              { label: "Real 10Y", value: Number(attr.real10_pct ?? 0) },
              { label: "DXY", value: Number(attr.dxy_pct ?? 0) },
              { label: "Intercept", value: Number(attr.intercept_pct ?? 0) },
              { label: "Residual", value: Number(attr.residual_pct ?? 0) },
              { label: "Gold Δ26w", value: Number(attr.actual_pct ?? 0), isTotal: true },
            ]}
            light={light}
          />
        );
      }
      case "AnimatedRRG":
        return <AnimatedRRG trails={(bundle.rotation_trails ?? {}) as any} highlightKeys={beat.highlight_series} light={light} />;
      case "BreadthFunnel": {
        const bk = (bundle.breadth_internals?.buckets ?? {}) as Record<string, any>;
        return (
          <BreadthFunnel
            buckets={[
              { name: "Sectors (11)", pct200: Number(bk.sectors?.pct_200d ?? 0), pct50: Number(bk.sectors?.pct_50d ?? 0) },
              { name: "Megacaps (11)", pct200: Number(bk.megacaps?.pct_200d ?? 0), pct50: Number(bk.megacaps?.pct_50d ?? 0) },
              { name: "Industries (13)", pct200: Number(bk.industries?.pct_200d ?? 0), pct50: Number(bk.industries?.pct_50d ?? 0) },
            ]}
            light={light}
          />
        );
      }
      case "CorrBreakCard": {
        const raw = ((bundle.corr_breaks?.breaks ?? []) as any[]).slice(0, 5);
        return (
          <CorrBreakBars
            breaks={raw.map((r) => ({
              label: `${bundle.instruments[r.a]?.label ?? r.a} vs ${bundle.instruments[r.b]?.label ?? r.b}`.slice(0, 24),
              c52: Number(r.corr_52w ?? 0),
              c13: Number(r.corr_13w ?? 0),
              z: Number(r.fisher_z ?? 0),
            }))}
            light={light}
          />
        );
      }
      case "AnimatedDAG": {
        const causal = (bundle.storymap?.causal ?? {}) as { nodes?: any[]; edges?: any[] };
        return <AnimatedDAG nodes={causal.nodes ?? []} edges={causal.edges ?? []} light={light} />;
      }
      case "ContradictionSplit": {
        const items = bundle.contradictions.slice(0, 2).map((c) => ({
          label: String(c.severity ?? "high").toUpperCase(),
          value: String(c.label ?? ""),
          delta: String(c.detail ?? ""),
          tone: "amber" as const,
        }));
        return <ScorecardGrid items={items} light={light} />;
      }
      default: {
        const items = beat.focus_keys.slice(0, 4).map((k) => {
          const r = bundle.instruments[k];
          const isBp = r?.unit === "yield" || r?.unit === "spread";
          return {
            label: r?.label ?? k.toUpperCase(),
            value: fmtVal(r?.last, r?.unit),
            delta:
              typeof r?.chg_1w === "number" && Number.isFinite(r.chg_1w)
                ? `${r.chg_1w >= 0 ? "+" : ""}${r.chg_1w.toFixed(isBp ? 0 : 2)}${isBp ? " bp" : "%"}`
                : "",
            tone: (r?.chg_1w ?? 0) >= 0 ? ("teal" as const) : ("amber" as const),
          };
        });
        return <ScorecardGrid items={items} light={light} />;
      }
    }
  };

  const inner = (
    <AbsoluteFill style={{ fontFamily: THEME.fontFamily, color: fg }}>
      {beat.visual_kind !== "EndSlate" ? (
        <>
          <ChapterTitleBar actLabel={actLabel} title={win.chapterTitle} light={light} />
          <SourceFootnote text={beat.source_footnote} flags={beat.flags} light={light} />
          <div
            style={{
              position: "absolute",
              top: 158,
              bottom: THEME.captionSafeBottom,
              left: THEME.sideMargin,
              right: THEME.sideMargin,
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
            }}
          >
            {renderVisual()}
          </div>
          <CaptionBar words={words} episodeStartS={win.startS} light={light} />
        </>
      ) : (
        renderVisual()
      )}
    </AbsoluteFill>
  );

  const actKey = String(win.act);
  const isAct4 = actKey === "4" || beat.visual_kind === "SpreadDivergence";
  const isAct6 = actKey === "6" || beat.visual_kind === "AnimatedWaterfall";
  const goldBackdropFile = availableBackdrops.has("backdrop_gold_metals.jpg")
    ? "backdrops/backdrop_gold_metals.jpg"
    : null;
  const backdropFile = isAct4 && availableBackdrops.has("backdrop_credit_vol.jpg")
    ? "backdrops/backdrop_credit_vol.jpg"
    : isAct6
      ? goldBackdropFile
      : availableBackdrops.has("backdrop_rates_macro.jpg")
        ? "backdrops/backdrop_rates_macro.jpg"
        : null;

  if (isVeo && win.veoTheme) {
    return (
      <VeoBackdrop
        srcFile={`veo/${win.veoTheme}.mp4`}
        clipFrames={96}
        beatDurationFrames={win.durationFrames}
      >
        {inner}
      </VeoBackdrop>
    );
  }
  return (
    <AbsoluteFill
      style={{
        backgroundColor: bg,
        backgroundImage:
          !light && isAct6 && !goldBackdropFile
            ? "radial-gradient(ellipse 110% 42% at 50% 104%, rgba(234,179,8,0.18) 0%, rgba(161,98,7,0.08) 38%, rgba(11,14,20,0) 72%), linear-gradient(180deg, #0b0e14 0%, #0f131b 68%, #151412 100%)"
            : undefined,
      }}
    >
      {!light && backdropFile && !backdropFailed ? (
        <Img
          src={staticFile(backdropFile)}
          onError={() => setBackdropFailed(true)}
          style={{ position: "absolute", inset: 0, width: "100%", height: "100%", objectFit: "cover", opacity: 0.22 }}
        />
      ) : null}
      {inner}
    </AbsoluteFill>
  );
};

export const Episode: React.FC<EpisodeProps> = ({
  bundle,
  totalFrames,
  onlyAct,
  backdrops,
  availableVeo,
}) => {
  useLatoFonts();
  const videoMeta = bundle.video as { backdrops?: string[]; available_veo?: string[] };
  const availableBackdrops = new Set<string>(
    backdrops ?? videoMeta.backdrops ?? ["backdrop_rates_macro.jpg", "backdrop_credit_vol.jpg"],
  );
  const veoSet = new Set<string>(
    availableVeo ?? videoMeta.available_veo ?? ["opening_horizon"],
  );
  const derivedTotal = deriveTotalFrames(bundle, totalFrames);
  const allWindows = buildBeatWindows(bundle, derivedTotal);
  const windows = filterWindowsByAct(allWindows, onlyAct);
  const offset = windows.length > 0 ? windows[0].startFrame : 0;

  const act1Win = windows.find((w) => String(w.act) === "1");
  const act1BadgeFrom = act1Win ? act1Win.startFrame - offset : 0;
  const act1BadgeDur = windows
    .filter((w) => String(w.act) === "1")
    .reduce((acc, w) => acc + w.durationFrames, 0);

  return (
    <AbsoluteFill style={{ backgroundColor: THEME.darkBg, fontFamily: THEME.fontFamily }}>
      {windows.map((win) => (
        <Sequence key={win.beat.beat_id} from={win.startFrame - offset} durationInFrames={win.durationFrames}>
          <BeatCanvas
            bundle={bundle}
            win={win}
            words={sliceWordsForBeat(bundle.words, win.beat.beat_id, win.startS, win.endS)}
            availableBackdrops={availableBackdrops}
            availableVeo={veoSet}
          />
        </Sequence>
      ))}
      {act1Win && act1BadgeDur > 0 ? (
        <Sequence from={act1BadgeFrom} durationInFrames={act1BadgeDur}>
          <CornerBadge text="Educational only · AI narration" startFrame={48} endFrame={Math.min(120, Math.max(60, act1BadgeDur - 6))} />
        </Sequence>
      ) : null}
    </AbsoluteFill>
  );
};
