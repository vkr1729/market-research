---
description: Build this week's market story, story maps and forecasts (run Saturday, after the US Friday close)
---
# Weekly market refresh

Use the strongest Gemini model with high reasoning, as one agent with no subagents. Work from the project root.

Rules for the whole run:
- Run only shell commands that start with `uv run mr`.
- Never read `.env`.
- Don't edit code, config, prompts, tests or these workflows.
- No personal investment advice.

0. Run `uv run mr verify`. If it reports any ERROR before you start, stop and tell the reader to commit or undo those changes first.
1. Run `uv run mr fetch`. It prints `Week <WEEK> (as of <ASOF>)`; use that `<ASOF>` for every `--asof` below.
2. **Story.** Run `uv run mr prompt weekly --asof <ASOF>` and follow the printed instructions exactly. They cover the research and writing of `narrative.md`, `watch.json`, `threads.json` and `map.json` in `reports/<WEEK>/`.
3. **Editor pass.** Run `uv run mr prompt editor --asof <ASOF>` and follow it: a senior-editor review of your own draft.
4. **Validate.** Run `uv run mr check --asof <ASOF>` and fix every ERROR until it reports 0 errors. Then run `uv run mr render --asof <ASOF>`.
5. **Forecasts.** These must be issued within 3 days of `<ASOF>`, or they can't be issued.
   - Run `uv run mr forecast-fetch --asof <ASOF>`.
   - Run `uv run mr prompt forecast --asof <ASOF>` and follow it. It writes `reports/<WEEK>/forecast.json`.
   - Run `uv run mr forecast-check --asof <ASOF>` until it reports 0 errors.
   - Then run, in order:
     - `uv run mr forecast-issue --asof <ASOF>`
     - `uv run mr forecast-score --asof <ASOF>`
     - `uv run mr render --asof <ASOF>`
6. **Lock check.** Run `uv run mr verify --asof <ASOF>`. If it lists any ERROR, undo exactly those changes and run it again until it is clean.
7. Reply with five lines:
   - the thesis;
   - the deep-dive title;
   - the `mr check` result;
   - the forecast status (issued, or why not);
   - the `mr verify` result.

   Do not commit; the reader reviews the dashboard first.
