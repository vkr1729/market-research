# Market Research — runbook

Weekly cross-asset briefing driven by deterministic Python data ingestion, an evidence-audited six-desk autopilot (`mr autopilot`), and optional Remotion desk videos (`DeskStoryboard`).

## Defaults & safety

- `config/autopilot.toml` ships with `mode = "shadow"` and `video.enabled = false`.
- Never read or print `.env`, tokens, or `config/video.local.toml`.
- Real GCP project IDs, monthly amounts, and credential paths live in gitignored `config/video.local.toml` (template: `config/video.local.example.toml`).
- Usage ledger lives at `~/.local/state/market_research/usage_ledger.jsonl` (spending is reported via `mr budget` and `ALERT_EMAIL`, never capped or used to shorten videos).

## Running `mr autopilot`

- `uv run mr autopilot --tick --shadow` — runs one safe shadow tick (no Vercel deploy, no email, no paid voice, no YouTube upload).
- `uv run mr autopilot --status` — prints `report.md` for the current edition.
- `uv run mr autopilot --from <stage>` — resets a stage and reruns downstream stages cleanly.
- `uv run mr autopilot --adopt <stage>` — records hand-repaired files on disk without rerunning the stage.
- `uv run mr doctor` / `uv run mr doctor --agent` — verifies tools, quota, disk, opening clips, credentials, and headless agent boundaries.
- `uv run mr budget` — shows Pacific billing month, spend per enabled profile, and alert levels.
- `uv run mr youtube-login` — refreshes YouTube OAuth interactively once if expired.

Going live requires the owner to:
1. Review and run `scripts/install-autopilot.sh` (installs Playwright Chromium and replaces the old timer).
2. Populate `config/video.local.toml` and `ALERT_EMAIL` in `.env`.
3. Flip `mode = "live"` in `config/autopilot.toml` after reviewing a shadow run.
4. Run one paid single-desk check, verify cost against estimate, then flip `video.enabled = true`.

## Manual & mid-week commands

- Weekly data & checks: `uv run mr fetch`, `uv run mr facts`, `uv run mr check`, `uv run mr desk-check --all`, `uv run mr render`, `uv run mr score`, `uv run mr verify`.
- Local review server: `uv run mr open` or `uv run mr serve --port 8777`.
- Publishing: `uv run mr publish`, `uv run mr email`.
- Mid-week pulse: `uv run mr pulse-fetch`, `uv run mr pulse-facts`, `uv run mr pulse-check`, `uv run mr pulse-render`.
- Video desk pipeline: `uv run mr video-context`, `uv run mr video-check`, `uv run mr video-diagrams`, `uv run mr video-build`, `uv run mr video-thumbnail`, `uv run mr video-publish`, `uv run mr video-weekly-playlist`.
- Grounding redirect resolution: `uv run mr resolve <url>`.

## Key invariants

- **Guard / `mr verify`:** Agent runs are locked to their declared outputs; `MR_AGENT_RUN=1` blocks publishing, fetching, doctor, autopilot, youtube-login, and live video commands.
- **Evidence & links:** `evidence.audit` blocks unsourced/mismatched figures; `links.public_url` rejects unknown hosts and private IPs on every redirect hop.
- **History honesty rules:** 13 quiet weeks before a new case (`episodes=True`), daily closes reduced to last close of each week, `p < 0.05` significance limit, base rate always shown.
- **No Fiscal Data auctions / no auction tails / no ICE credit spreads from FRED / no forecasts.**
- **Free-trial credit continues after 2027-03-27 (no date check).**
