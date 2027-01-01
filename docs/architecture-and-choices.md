# Project Motive, Architecture & Key Choices

This document explains *why* this repository exists, *how* the current cut (`master` post-`df517c7`) is structured, and *which* deliberate architectural and editorial choices (and trade-offs) shape it.

---

## 1. Motive

Weekly macro commentary usually fails in one of two ways: either it dumps dozens of disconnected charts and numbers without explaining the underlying mechanism, or it relies on an LLM to summarize the news while silently hallucinating prices, mixing units, or padding prose with generic disclaimers and filler.

This project solves both problems for a weekly cross-asset market briefing (and optional mid-week trap screen):

1. **Deterministic math, controlled synthesis:** Python computes every price, return, spread, z-score, correlation, liquidity metric, curve regime, and rule-based signal from primary feeds. AI agents author prose, causal links, and storyboards *strictly* from that verified facts sheet and resolved primary publisher URLs — enforced by validation gates and write-path locks.
2. **Mechanism over data dumps:** Instead of forcing readers through a 60-minute single-page wall of text, the **Overview** front page (`dashboard.html`) is a ~2-minute Smart Brevity scan that routes readers into **six focused asset-class desks** (`equities`, `rates`, `credit-vol`, `liquidity`, `gold-metals`, `global-macro`), each paired with a narrated companion video essay.

---

## 2. Current Architecture

```text
External feeds (Yahoo Finance, CBOT ZQ, FRED, U.S. Treasury CSV, CFTC Socrata, NY Fed Markets)
  └─▶ src/market_research/sources.py      (ingestion, retries, Treasury top-up, lag gates, caches)
        ├─▶ metrics.py + analytics.py     (derived series, W-FRI, z-scores, setups, 8-signal Regime, corr breaks)
        ├─▶ liquidity.py                  (4-signal funding plumbing, 2s10s curve regime, turn calendar, gold benchmark)
        └─▶ facts.py                      (immutable citation-ready facts sheet)

Controlled AI synthesis (Antigravity / Claude, constrained by Guard / mr verify)
  ├─▶ reports/<WEEK>/{overview.json, narrative.md, map.json, threads.json, watch.json}
  ├─▶ reports/<WEEK>/desks/<slug>.json
  └─▶ reports/<WEEK>/video/desks/<slug>/storyboard.json
        ├─▶ check.py / storymap.py / video/script_check.py / video/storyboard_check.py
        └─▶ video/scripts/export_blog_svgs.tsx  ──┐ (pure React+SVG, zero remotion imports)
                                                  ├─▶ inline SVGs inside desk.html.j2
                                                  └─▶ Remotion DeskStoryboard MP4 + TTS + Whisper cues

Rendering & distribution
  ├─▶ render.py + templates/{_partials/, dashboard, regime, desk, index, pulse}.html.j2
  ├─▶ server.py (127.0.0.1:8777 token-gated local review)
  ├─▶ publish.py (stripped static bundle -> Vercel, robots.txt Disallow: /, no local controls/playbook)
  └─▶ video/youtube.py (public uploads, custom thumbs, .srt CC, per-week "All 6 Desks · <WEEK>" playlist)
```

---

## 3. Key Choices & Why They Were Made

### Editorial & Information Architecture
- **Overview as a front page, not the whole paper:** `dashboard.html` carries a Smart Brevity hero, 3 market-first summary cards (`Equities / Vol`, `2s10s Curve`, `Liquidity`), 6 desk cards, the weekly YouTube playlist bar, 4 flagship charts (`week_context`, `z_dist`, `corr_regimes`, `curve`), full-width stacked Mermaid diagrams (with a live-SVG reparenting `<dialog>` lightbox), and a collapsed 25-chart quantitative pack. Warnings sit at the bottom above `<footer>`.
- **Demoting the personal Regime gauge:** The 8-signal Regime score (`−8…+8`) is a personal state tracker, not the market headline. It was stripped from the Overview hero, pills, desk cards, and flagship charts, moved into its own **last** nav tab (`regime.html`), and kept strictly separate from the 4-signal Liquidity plumbing score (`−4…+4`) so long-run regime history stays comparable.
- **Pruned `regime.html`:** Removed `Forecasts`, `Day by Day`, `Prior Watch Scorecard`, and ad-hoc `Levels on Watch` (flip thresholds already live in the Eight-Signal Scorecard). Kept the Scorecard (+ `Only changed`), `regime_heatmap` + `regime_history`, Commentary, WoW State-Change Ledger, Deep Dive, Cross-Asset State Matrix (+ sorting), Running Threads, catalysts-only Next Week Calendar, local-only Playbook, and Method/Exceptions.
- **Zero visible disclaimers & neutral palette:** Pure market-mechanics analysis (not stock/trade recommendations), so boilerplate disclaimers were removed. Moved from an FT-tinted cream palette to a clean neutral light/dark palette (`#F8F9FA`/`#FFFFFF` light, `#0F1115`/`#161920` dark) with 6 colorblind-friendlier archival series colors and a reversed-fixed diverging heatmap (`−1` terracotta, `0` neutral stone, `+1` sage).
- **Light-only `desk.html.j2`:** Exported inline SVGs (36 across W52) are authored on a light canvas (`#F8F9FA`). Rather than risking jarring white rectangles or inverted SVG contrast inside dark mode, `desk.html.j2` pins `data-theme="light"` / `color-scheme: light` explicitly while sharing font, favicon, and nav partials with `dashboard.html.j2` and `regime.html.j2`.

### Dual-Mode Storyboard & Video Studio (`v4.1`)
- **Single-source SVG visuals:** All 7 universal scene archetypes (`video/src/scenes/*.tsx`) are pure React+SVG components with zero `remotion` imports. The exact same scene code renders animated Remotion video frames (`DeskStoryboard.tsx`) and static inline blog SVGs (`export_blog_svgs.tsx`), eliminating drift between video and article.
- **Hook-first, uncapped natural runtime:** Dropped word/runtime caps (`0` = uncapped) so simple desks stay crisp (~2.5–3 min) while dense weeks (e.g., Equities) take as long as the storyline requires. Narration uses `gemini-3.8-flash-tts` (`Kore`, `en-IN`), aligned with `faster-whisper` (`spoken_words.json` for cue alignment, `words.json` for display captions), and normalized to `−14.0 LUFS`.
- **Same-day `4 + 2` YouTube upload split (removed):** Originally split 6 uploads across midnight PT. Replaced on 1 January 2027 with direct uploads that enter `waiting` until 15 minutes after midnight PT whenever YouTube reports daily quota exhaustion.
- **Autopilot & editorial decisions (1 January 2027):**
  1. **Desks built unattended:** `mr autopilot` plans, writes, independently reviews, storyboards, exports SVGs, renders, browser-checks, and publishes all six desks via resumable stages (`stages.py`, `autopilot.py`, `autopilot_runner.py`).
  2. **Four of six desks suffices:** If one or two desks fail review or browser preflight, the edition still publishes with the remaining clean desks (`min_desks = 4`).
  3. **Spending reported, not capped:** Voice synthesis never shortens or stops a video for budget reasons; spending alerts fire once per level (`ALERT_EMAIL`, `mr budget`, `~/.local/state/market_research/usage_ledger.jsonl`). Free-trial credit continues after 27 March 2027 (no date check).
  4. **History added as description:** `history_setups.py` describes past 13-week outcomes alongside the all-week base rate (13 quiet weeks per case, daily-to-weekly closes, `p < 0.05`). It never forecasts.
  5. **Upload split removed:** Videos upload directly with L6 retries and `published.json` persisted immediately after insert; quota exhaustion pauses via `Waiting` until midnight PT + 15 min.
- **Offloading editorial/storyboard reasoning from paid APIs:** Data ingestion, deterministic math, checks, SVG export, TTS, audio mixing, Remotion rendering, and YouTube upload run locally or on targeted GCP credits (`Cloud TTS` + evergreen `Veo 3.1` B-roll plates). Narrative synthesis and storyboarding run through interactive agent quotas rather than expensive per-video review API loops.

### Right-Sizing & Rollover Choices (`df517c7`)
- **Removed `forecasts` completely:** Retired `forecast.py`, `forecasts.html.j2`, `prompts/forecast.md`, `tests/test_forecast.py`, and `[forecast]` in `config/universe.toml` (low signal-to-maintenance ratio). `"forecasts"` stays in `verify.py` `IGNORED_DIRS` and `jobs.py` `GUARDED_DIRS` so any pre-existing local `forecasts/` history stays protected; `video/script_check.py` keeps compliance regexes banning `"forecast"` phrasing in scripts.
- **Removed legacy Remotion compositions:** Deleted `Episode.tsx`, `DeskEssay.tsx`, their themes, and exclusive `components/*` (`−8.5k` net lines in `df517c7`), making `DeskStoryboard` the sole composition while keeping `src/market_research/schematic.py` intact as a fallback renderer when a desk lacks v4 SVGs.
- **Shared Jinja partials:** Extracted `_head_meta.html.j2`, `_topbar.html.j2`, and `_plotly_theme.html.j2` under `src/market_research/templates/_partials/` so light/dark tokens, inline SVG favicon, mobile-wrapping nav (`Regime` last), and Plotly dark-remap stay single-sourced.
- **New Year's Day rollover (`2026-W53`, `asof = 2027-01-01`):** `2027-01-01` is ISO week `2026-W53` and a US market holiday. When `asof` is Jan 1 with `spx.last_date` in the prior year, `metrics.py` and `liquidity.py` compute `chg_ytd` / `gold_inr.ytd` uniformly over full-year `[2025-12-31, 2026-12-31]` (`FY 2026`) so US holiday-closed series never print `0.00%` alongside 1-day FX returns, and `render.py` filters holiday-closed US series out of `exceptions`.

---

## 4. Known Loose Ends & Context

- **`pulse.html.j2`** still uses an older color palette and default Mermaid theme (separate from the weekly desk site).
- **`src/market_research/schematic.py`** remains for fallback compatibility when a desk JSON has no exported v4 SVGs.
- **Protected snapshot fields:** `week_days`, `watch_distance()`, and `watch_scorecard` remain populated because `pulse.py`, `check.py`, `facts.py`, `cli.py`, and `video/bundle.py` still read them.
- **Legacy prompt docs:** `prompts/video_script.md` and `prompts/video_critic.md` predate `DeskStoryboard` v4.1 (`cli.py` now fails closed without `--desk` and `storyboard.json`).
- **Pre-existing local config:** `config/refresh.toml` holds local machine runtime settings and is intentionally kept unstaged / out of commits.
- **Historical `reports/2026-W52/` data:** `reports/` and `.cache/` are gitignored; the live site (`https://weekly-market-dashboard.vercel.app`) is deployed from the rendered `2026-W52` build.
