---
description: Diagnose and recover a failed or stuck autopilot run without repeating finished stages
---
# Fix a failed run

1. Inspect status and failure reasons:
   - `uv run mr autopilot --status`
   - `uv run mr doctor`
   - Check `reports/.jobs/<job_id>/report.md` and `runner.log`.
2. Diagnose by stage type:
   - **Data outage (`fetch`):** wait for late US closes or retry later with `uv run mr autopilot --tick`.
   - **Evidence / link error (`desk:<id>:review`):** inspect `reports/<WEEK>/evidence/<id>.review.json` and `.links.json`. Repair the claim by hand, verify with `uv run mr desk-check --desk <id> --asof <ASOF>`, then adopt with `uv run mr autopilot --adopt desk:<id>:review`.
   - **Browser fault (`browser`):** inspect `reports/.jobs/<job_id>/preflight/result.json` and screenshots.
   - **YouTube login expired:** run `uv run mr youtube-login` once interactively, then rerun `uv run mr autopilot --tick`.
   - **YouTube daily quota reached:** autopilot automatically enters `waiting` until 15 minutes after midnight Pacific time.
   - **Usage ledger missing or corrupt:** run `uv run mr budget` to inspect `~/.local/state/market_research/usage_ledger.jsonl`.
3. Rerun only from the fixed stage:
   - `uv run mr autopilot --from <stage>` (keeps already-finished upstream stages intact).
