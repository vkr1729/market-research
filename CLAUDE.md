# Market Research — weekly runbook

A personal weekly market refresher (60–90 min, read on desktop). The page is **story first, data appendix last**.

- **Numbers come from code:**
  - yfinance: prices;
  - FRED: rates, credit and macro;
  - Treasury.gov: same-day yields;
  - CBOT fed funds futures: the Fed path;
  - CFTC: positioning;
  - NY Fed Markets API (free, unauthenticated): overnight Standing Repo Facility (SRF) usage, with FRED `RPONTTLD` fallback;
  - FRED liquidity add-ons (`IORB`, `SOFR`, `WRESBAL`, `WALCL`, `WDTGAL`, `WLRRAL`, `GDP`, `CPIAUCSL`, `DFII10` cached under `.cache/liquidity/`).
- **The story is researched and written each week** by Claude or Antigravity (agy).

## Setup (once)
- `uv sync`
- `cp .env.example .env`, then set `FRED_API_KEY` (free). Never read or print `.env`.
- `cp content/reader_profile.example.md content/reader_profile.md` (optional, gitignored) to personalise the watchlist narrative.

## Reading it / refreshing it
- `uv run mr serve`, then open http://127.0.0.1:8777/. This always shows the latest week.
- **One-click launcher:** `scripts/install-launcher.sh` puts *Market Dashboard* on the desktop and in the app grid. It runs `scripts/open-dashboard.sh` → `uv run mr open`, which reuses a running server, otherwise starts one in the background, then opens the browser. A server it started is restarted when `src/` or `config/refresh.toml` changed (not `prompts/` or `content/playbook.md` — run `uv run mr open` manually after editing those). The server log and pid live in `.cache/`.
- The left rail has three buttons:
  - **Refresh with Claude:** a headless Claude Code run on Opus. The effort comes from `config/refresh.toml`, and only `xhigh` or `max` are accepted. The user asked never to go lower.
  - **Refresh with Agy:** Antigravity, with Gemini 4 Hydrogen XHigh. It runs on the configured `agyN` account(s) in `config/refresh.toml`; retired accounts in `FORBIDDEN_AGY_ACCOUNTS` are refused even if listed.
  - **Mid-week pulse (Agy):** builds `reports/pulse/<date>/` through the latest completed New York close (separate from the weekly story, never in the archive or the published page).
- **Mid-week pulse** (separate from the weekly story, never in the archive or the published page):
  - **Mid-week pulse (Agy)** in the rail (or `uv run mr pulse-fetch|pulse-facts|pulse-check|pulse-render --asof <Mon–Thu>`) builds `reports/pulse/<date>/` through the latest New York close.
  - It checks the latest weekly story's thesis, scenarios, watch levels and threads, and answers: thesis holding / bending / breaking, what changed since Friday, consolidation and breakouts, traps forming.
  - The trap screen (`pulse.py`) is rules-based on closing prices: failed breakouts and breakdowns, failed 200-day (or 50-day) reclaims, relief rallies below the 50-day, RSI extremes, cross-asset non-confirmation, CFTC crowding.
  - Prompt: `prompts/pulse.md`. Validator: `mr pulse-check` (5+ links, a verdict, top-8 traps addressed, ≤1,400 words, ≤10 figures per line).
  - Refused when the latest completed 16:30 ET New York session is a Friday (Friday post-close through Monday pre-close, or on US market holidays — use the weekly refresh after Friday close). The weekly button asks for a second click before rebuilding a week that already exists.
- **Forecasts (experimental):** this measures how good the reasoning is. It is not a source of trade signals.
  - **When they're made:** after the weekly story, the same agent makes 40 calls: 10 assets (`[forecast] keys` in `config/universe.toml`) × 1W/1M/3M/1Y. Each call has a direction, a probability (0.50–0.95), a magnitude (small/medium/large, scaled to the asset's volatility) and a driver tag. The prompt is `prompts/forecast.md`.
  - **Steps:** `mr forecast-fetch` (inputs: volatility, base rate, momentum-rule probabilities since 2008, no look-ahead) → agent writes `reports/<week>/forecast.json` → `mr forecast-check` → `mr forecast-issue` → `mr forecast-score`.
  - **Freezing:** `mr forecast-issue` freezes the calls in `forecasts/<asof>.json` with the issue close. It refuses more than 3 days after the as-of date, and a later rebuild keeps the frozen file.
  - **Scoring:** `mr forecast-score` scores matured calls into `forecasts/scores.json` and writes `reports/forecasts.html`. That page shows hit rate, Brier score, skill vs the base rate and the momentum rule, calibration, and results by driver, horizon and asset.
  - **Failure handling:** if the stage fails, it's skipped; the weekly job still succeeds. Turn it off with `[forecast] enabled = false` in `config/refresh.toml`.
  - **The weekly page:** "Forecasts (experimental)" shows the grid, each call's reasoning, and how last week's 1W calls did.
- **Lock:** an agent job may write only its own story files (`narrative.md`, `watch.json`, `threads.json`, `map.json`, and optional `.agent_notes.md`). Everything else (code, config, prompts, content, tests, `.claude/`, root files like `README.md` / `.python-version`, data inputs `snapshot.json` / `weekly_closes.csv` / `forecast_inputs.json`, the `forecasts/` ledger, other weeks and pulses) is snapshotted before the agent runs and reverted after each agent call (with symlinks blocked and permission modes restored). The agent's version is kept in `reports/.jobs/<id>/guard/`. Don't edit those files while a refresh job is running, or your edits get reverted too (they're kept in the same folder).
- Agents resolve Google grounding-redirect links with `uv run mr resolve <url> …`, which only follows that one redirect host. `mr check` requires at least 10 real publisher links in the narrative.
- **What a refresh does:**
  - It targets the last completed trading week. If that week already exists, it rebuilds it.
  - Steps: fetch → agent research and writing → `mr check` (up to 2 fix rounds) → render.
  - If the agent fails, the previous story files are restored.
- **Job records:** each job's status and logs go in `reports/.jobs/<id>/`, including `runner.log` and `agent.log`.
- **Agent permissions are scoped:**
  - Shell is limited to read, check, render, and `resolve` `uv run mr` subcommands (`MR_AGENT_RUN=1` blocks `publish`, `email`, `auto-weekly`, `fetch`, `pulse-fetch`, `forecast-fetch`, `forecast-issue`, `forecast-score`, `serve`, and `open` at runtime).
  - Edits are limited to the project (accept-edits).
  - The web is reached through the agents' own search and fetch tools.
  - Both Claude and Agy are denied reading `.env` files. There is no skip-permissions mode.

## Running it from the Antigravity app (no headless `agy -p`)
- Open the project in Antigravity, pick the strongest Gemini model, and type:
  - `/weekly-refresh` on Saturday (story → editor pass → check/render → forecasts → verify);
  - `/mid-week-pulse` Tuesday morning through Friday afternoon (Singapore time, before the Friday 16:30 ET close).

  The workflows are in `.agents/workflows/`.
- `uv run mr prompt weekly|editor|forecast|pulse [--asof]` prints the exact filled-in prompt the headless job uses, so the button and the app share one set of prompts.
- `uv run mr verify [--asof] [--mode weekly|pulse]` replaces the job lock for interactive runs. `mr fetch` and `mr pulse-fetch` save pre-run SHA-256 baselines of gitignored folders (`reports/`, `forecasts/`, `benchmarks/`, `content/reader_profile.md`) under `.cache/verify/`; `mr verify` checks both `git status -z` and those baselines with explicit weekly vs pulse mode separation. Start each run from a clean, committed tree, and commit after reviewing.
- The headless buttons (`agy -p`) stay available.

## When the user asks Claude for "this week's report" in a session
Follow `prompts/weekly_refresh.md`. It is the single source of truth for both agents. In short:
1. `uv run mr fetch` (or `--asof YYYY-MM-DD`), then `uv run mr facts`. The facts sheet holds every number to quote.
2. Research the week thoroughly, then write the week's four story files in `reports/<week>/`:
   - `narrative.md`, with the exact H2 headings listed in the prompt;
   - `watch.json`, the levels to check next week;
   - `threads.json`, the running storylines, continued from last week;
   - `map.json`, the mind map plus the cause-and-effect graph (see below).
3. Run `uv run mr check` until it shows 0 errors, then `uv run mr render`.
4. Offer to publish. On yes, deploy the stripped static site with `uv run mr publish` (Vercel), or export `reports/<week>/artifact.html`, `reports/archive_artifact.html`, and `reports/<W>/artifact_week.html` if publishing to an external artifact viewer.

## Page structure (the renderer maps narrative headings to sections)
- **Story maps (`map.json`, rendered by `storymap.py` as Mermaid):**
  - **The week at a glance:** a mind map with the thesis at the centre and 3–5 themes, one of them "Your holdings".
  - **How the week's events connected:** a cause-and-effect graph. Dated, sourced events lead to channels, which lead to assets. Asset moves are filled in from the snapshot and coloured: green for price up or yield/spread/VIX down.
  - The pulse gets a smaller "What drove what since Friday" graph.
  - `mr check` and `mr pulse-check` validate the schema and limits. Weeks without `map.json` show their Transmission chains as a graph.
  - Local and archive pages load mermaid 11.4.1 from jsDelivr. The published `artifact.html` relies on the artifact viewer's native Mermaid rendering.
- **The week in one page:** thesis, mind map, chapters, scorecard, regime strip with flips, day-by-day strip with timeline events, annotated 6-week chart, transmission chains, surprises, and last week's watch-list results.
- **Your watchlist:** Gold, GDX, S&P 500, Nifty 50 and Alphabet as cards. Also a table that adds GLD, USD/INR, the AI mega-caps and LLY/NVO, plus the Diversification lens.
- **Macro & the Fed:** Fed path from futures, macro pulse, rates and credit, curve, 10-year positioning.
- **Market regime:** 8 signals, flips vs last week, regime history, and the static playbook (`content/playbook.md`).
- **Equities:** indices, breadth (RSP/SPY), S&P positioning, top tech, sectors at an inflection (rotation map + setups).
- **Gold, miners & metals.**
- **Deep dive.**
- **Running threads.**
- **Next week:** if/then scenarios plus the watch levels with their distance to trigger.
- **Data appendix:** collapsed full tables, correlations, method.
- **Narrative charts:** `{{chart:<name>}}`, `{{chart:rebased:k1,k2:weeks}}` and `{{chart:line:k1:weeks}}` embed charts anywhere in the narrative (with an optional `|Caption` suffix). Agents may also keep scratch notes in `reports/<week>/.agent_notes.md`.

## Code map
- `config/universe.toml`: instruments (`unit` is price/yield/spread), plus `[watchlist]`, `[diversification]`, `[[macro]]`, `[fed_path]` and `[[cot]]`.
- `src/market_research/cli.py`: `mr` command-line entrypoint (`fetch`, `render`, `weekly`, `facts`, `check`, `score`, `serve`, `open`, `resolve`, `pulse-*`, `forecast-*`, `prompt`, `verify`, `publish`, `email`, `auto-weekly`).
- `sources.py`: Yahoo, FRED (+ macro), the Treasury.gov top-up, fed funds futures, CFTC.
- `metrics.py`: weekly closes, changes, z-scores, technicals, setups screen, regime signals, snapshot.
- `analytics.py`: macro pulse, Fed path, positioning, diversification, regime history and flips, watch scorecard, day strip.
- `render.py` and `templates/`: story parsing (sections, timeline, chains, shortcodes), HTML sanitization (`nh3`), the page in 3 variants, and the archive.
- `facts.py` (`mr facts`), `check.py` (`mr check`), `score.py` (`mr score`), `verify.py` (`mr verify`), `jobs.py` (refresh runner + `Guard`), `server.py` (`mr serve`), `launcher.py` (`mr open`), `publish.py` (`mr publish` / `mr email` / `mr auto-weekly`), `pulse.py` (mid-week pulse: data, screens, check, render), `storymap.py` (map.json → Mermaid), `forecast.py` (experimental forecasts: inputs, baselines, issue, score).
- `scripts/install-launcher.sh` and `scripts/open-dashboard.sh`: desktop/app-grid launcher wrapper.
- `prompts/` and `content/playbook.md`: agent prompts and static deployment playbook.
- `tests/`: offline pytest suite (`uv run pytest`).

## Gotchas
- FRED posts H.15 yields about one business day late. Saturday runs fill Friday from Treasury.gov and mark those values **P**.
- If Treasury.gov is down, the top-up is skipped with a data warning, and yields are FRED's latest (one day behind). Since 2026-12-03 its CSV endpoint has returned 404.
- Metals and oil are continuous front-month futures, so rolls can distort 1W moves.
- The macro pulse uses the latest revised FRED data. Backfilled weeks can show data released after their as-of date.
- Never give personalised allocation advice. The regime section and the playbook are educational.
- **Antigravity in headless mode:**
  - It auto-denies `.env` reads and privileged `uv run mr` commands, allowing only safe `command(uv run mr ...)` subcommands.
  - `search_web` returns Google redirect links, so the prompt tells it to resolve them with `uv run mr resolve <url> ...`.
