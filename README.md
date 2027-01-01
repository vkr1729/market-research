# Market Research

Deterministic cross-asset market data pipeline paired with an evidence-audited, resumable six-desk autopilot (`mr autopilot`) and Remotion video studio (`DeskStoryboard`).

**Live site:** https://weekly-market-dashboard.vercel.app
**Design decisions:** [`docs/architecture-and-choices.md`](docs/architecture-and-choices.md)

## How it works

1. **Deterministic math:** Python fetches primary market feeds (Yahoo Finance, FRED, Treasury.gov CSVs, CBOT fed funds futures, CFTC COT, NY Fed SOFR/TGCR/SRF, and optional free week-ahead calendars) and computes returns, z-scores, technicals, the 8-signal Regime score, the 4-signal Liquidity plumbing score, descriptive historical setups (`history_setups.py`), and `week_ahead` events.
2. **Staged autopilot (`mr autopilot`):** Runs resumable stages across the weekend window (`fetch → story → editor → plan → 6 desks [pack, write, review, board, diagrams] → edition → render → browser → publish → email`, plus optional video stages `voice → frames → film → upload → playlist → republish`). Defaults in `config/autopilot.toml` are safe: `mode = "shadow"` and `video.enabled = false`.
3. **Evidence & safety gates:** Every desk figure and news claim is audited against `snapshot.json` and safe public URL/quote checks, reviewed independently in a fresh conversation, and verified by browser preflight (`preflight.py` / `preflight.js`) before deploying.

## Quick start

```bash
uv sync --extra video
cp .env.example .env                                   # set FRED_API_KEY (+ optional publishing/ALERT_EMAIL keys)
cp config/video.local.example.toml config/video.local.toml  # local GCP project IDs, amounts, credential paths
uv run mr doctor                                       # check tools, quota, disk, clips, credentials
```

## Common commands

```bash
# Unattended orchestrator (defaults to shadow mode per config/autopilot.toml)
uv run mr autopilot --tick --shadow
uv run mr autopilot --status
uv run mr doctor --agent

# Manual weekly workflow
uv run mr fetch && uv run mr facts
uv run mr check && uv run mr desk-check --all
uv run mr render && uv run mr score

# Local server / publishing / budgets
uv run mr open
uv run mr serve --port 8777
uv run mr budget
uv run mr youtube-login
uv run mr publish
uv run mr email

# Desk videos (DeskStoryboard; uncapped natural length)
uv run mr video-context --desk liquidity
uv run mr video-check --desk liquidity
uv run mr video-diagrams --desk liquidity
uv run mr video-build --desk liquidity --audio-only
uv run mr video-build --desk liquidity --skip-tts
uv run mr video-thumbnail --desk liquidity
uv run mr video-publish --desk liquidity --approve --skip-deploy
uv run mr video-weekly-playlist --approve

# Tests & typechecks
uv run ruff check .
uv run pytest
```

See [`CLAUDE.md`](CLAUDE.md) for the runbook and [`.agents/workflows/fix-failed-run.md`](.agents/workflows/fix-failed-run.md) for recovering a failed run.

## Key paths

- `config/autopilot.toml` — `mode` (`shadow` / `live`), `min_desks`, models, `video.enabled`, alert thresholds, opening clip plates.
- `config/video.toml` + gitignored `config/video.local.toml` — video model/voice defaults and local GCP/YouTube settings.
- `config/calendar.toml` — FOMC dates and FRED release definitions for `week_ahead.py`.
- `src/market_research/autopilot_runner.py` — concrete stage runner over `stages.py` and `autopilot.py`.
- `src/market_research/evidence.py`, `links.py`, `traps.py` — deterministic evidence audit, safe link checks, and data traps.
- `src/market_research/week_ahead.py` — free official calendar ingestion (no Fiscal Data endpoints).
- `src/market_research/history.py`, `history_setups.py` — descriptive historical base-rate engine (never forecasts).
- `src/market_research/spend.py`, `voice_check.py` — spend reporting (never caps/stops) and ASR retake scoring.
- `deploy/systemd/` + `scripts/install-autopilot.sh` — user systemd timers (review before running).
