# Market Research: The Macro Behind My Portfolio

A weekly, self-updating macro briefing that turns raw market data into plain-English analysis — explaining what actually moved stocks, bonds, credit, liquidity, gold, and global currencies, with every number checked against its source before anything goes live.

**[Browse the live edition](https://weekly-market-dashboard.vercel.app)** · **[Design decisions](docs/architecture-and-choices.md)**

---

## What you get every week

Every weekend, the pipeline gathers primary market data, writes a weekly overview plus **six focused desk essays**, double-checks every claim, builds a clean static website, and optionally produces narrated YouTube-ready video briefings:

| Desk | What it watches |
| --- | --- |
| **Equities** | S&P 500, sector & breadth shifts, valuation/vol backdrop |
| **Rates** | US Treasury curve, real yields, Fed path, auction results |
| **Credit & Vol** | Investment-grade & high-yield spreads, VIX, VVIX |
| **Liquidity** | Fed balance sheet plumbing (TGA, RRP, bank reserves, SOFR/TGCR/SRF) |
| **Gold & Metals** | Gold, miners, real-rate & dollar fair-value context |
| **Global Macro** | Dollar, FX, cross-asset correlations, CFTC positioning |

Also included:
- **Mid-week pulse:** A lighter mid-week check-in separate from the main weekly archive.
- **Week-ahead calendar:** Upcoming Fed, Treasury auction, and major macro releases (shown in both ET and SGT).
- **Historical context:** Descriptive base-rate comparisons from past market setups (*what happened previously*, never price predictions).
- **Built-in fact-checking:** Every cited figure is verified against the week's snapshot, cited news quotes are checked against live public pages, and a fresh reviewer pass flags weak or unsupported claims before publishing.
- **Browser preflight:** Opens every built page in headless Chromium at desktop and mobile widths to catch broken charts, dead links, or overlapping labels before deploy.
- **Optional video essays:** Turns each desk essay into a 1080p narrated Remotion video with synced captions, chapters, thumbnail, and weekly YouTube playlist.

---

## Is it free?

**Every feature in the code is free.** You do not need paid market-data terminals or subscription APIs.

| Piece | Cost |
| --- | --- |
| Code, pipeline, dashboard, evidence audits, charts | **Free** |
| Market data (Yahoo Finance, FRED, Treasury.gov, CFTC COT, NY Fed, Fed/BEA calendars) | **Free** (FRED uses a free API key) |
| Static hosting & CI (Vercel, GitHub Actions) | **Free tiers** |
| AI writing & review (`agy` CLI) | Uses your own `agy` account / quota |
| Optional video narration (**TTS**) & new opening clips (**Veo**) | **Your own Google Cloud / Vertex AI API charges** (only when you enable video; autopilot never generates new Veo clips) |

If you leave video narration off, you can run the entire research dashboard, fact-checking pipeline, and email digest without paying for any APIs.

---

## Adapt it for yourself

1. **Pick your markets:** Edit `config/universe.toml` to swap tickers, FRED series, or macro groupings.
2. **Set your lens:** Edit `content/playbook.md` and `config/calendar.toml` with your own framework and calendar events.
3. **Start safe (dry run):** In `config/autopilot.toml`, set `mode = "shadow"` and `video.enabled = false` while testing so nothing publishes publicly or calls paid TTS APIs. *(The checked-in config reflects a live personal setup.)*
4. **Turn on extras only when you want them:** Static deploys (`VERCEL_TOKEN`), email digests (`SMTP_*` / `ALERT_EMAIL`), systemd timers (`scripts/install-autopilot.sh`), and optional GCP/YouTube video settings (`config/video.local.toml`).

---

## Quick start

```bash
uv sync --extra video
cp .env.example .env                                        # add free FRED_API_KEY (+ optional deploy/email keys)
cp config/video.local.example.toml config/video.local.toml  # optional: GCP/YouTube paths for video
uv run mr doctor                                            # verify tools, disk, quota, and setup
```

Try a safe dry run without publishing:

```bash
uv run mr autopilot --tick --shadow
uv run mr open
```

---

<details>
<summary><strong>Command reference</strong> (manual workflow, video studio, tests)</summary>

```bash
# Unattended weekly orchestrator
uv run mr autopilot --tick --shadow
uv run mr autopilot --status
uv run mr doctor --agent

# Manual weekly workflow
uv run mr fetch && uv run mr facts
uv run mr check && uv run mr desk-check --all
uv run mr render && uv run mr score

# Local server, publishing & spend reporting
uv run mr open
uv run mr serve --port 8777
uv run mr budget
uv run mr youtube-login
uv run mr publish
uv run mr email

# Desk videos (Remotion DeskStoryboard; optional)
uv run mr video-context --desk liquidity
uv run mr video-check --desk liquidity
uv run mr video-diagrams --desk liquidity
uv run mr video-build --desk liquidity --audio-only
uv run mr video-build --desk liquidity --skip-tts
uv run mr video-thumbnail --desk liquidity
uv run mr video-publish --desk liquidity --approve --skip-deploy
uv run mr video-weekly-playlist --approve

# Checks
uv run ruff check .
uv run pytest
```

If an automated run stops or fails, see [`.agents/workflows/fix-failed-run.md`](.agents/workflows/fix-failed-run.md).

</details>

---

## Key files

- `config/universe.toml` — Market instruments, groups, FRED series, COT, and macro settings.
- `config/autopilot.toml` — `mode` (`shadow` / `live`), `min_desks`, writer/reviewer models, `video.enabled`, alert levels, and clip plates.
- `config/video.toml` + gitignored `config/video.local.toml` — Video model/voice defaults and local GCP/YouTube settings.
- `config/calendar.toml` — FOMC dates and FRED release definitions for the week-ahead calendar.
- `content/playbook.md` — Editorial framework and analytical lens.
- `src/market_research/autopilot_runner.py` — Resumable stage runner (`fetch → story → editor → plan → 6 desks → edition → render → browser → publish → email`, plus optional video stages).
- `src/market_research/evidence.py`, `links.py`, `traps.py` — Claim audit, safe public quote checks, and data-trap detection.
- `src/market_research/week_ahead.py` — Official calendar ingestion (free sources only).
- `src/market_research/history.py`, `history_setups.py` — Descriptive historical base-rate engine.
- `src/market_research/spend.py`, `voice_check.py` — Cloud spend tracking/alerts (never silently truncates videos) and ASR retake scoring.
- `deploy/systemd/` + `scripts/install-autopilot.sh` — Optional Linux user systemd timers (review before running).

---

## Contributing & adapting

Feel free to fork this repo and adapt it to the tools you already use — whether that means plugging in a different AI CLI (such as **Claude Code**, **Codex**, or another coding agent) or wiring up your own APIs and providers (market data feeds, TTS voices, video backends, or hosting).

If you build support for another CLI or API, **please open a pull request** so it can be merged back into the main repo for everyone else to use.

---

## License

Released under the [MIT License](LICENSE).

*For educational and informational purposes only — nothing in this repository or its generated reports is financial advice.*
