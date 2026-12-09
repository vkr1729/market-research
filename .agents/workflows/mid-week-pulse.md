---
description: Mid-week pulse — is last week's thesis holding, what changed, breakouts and traps (run Tue–Fri morning SGT)
---
# Mid-week pulse

Use the strongest Gemini model with high reasoning, as one agent with no subagents. Work from the project root.

Rules for the whole run:
- Run only shell commands that start with `uv run mr`.
- Never read `.env`.
- Don't edit code, config, prompts, tests, weekly reports or these workflows.
- No personal investment advice.

1. Run `uv run mr pulse-fetch`.
   - If it says the week is complete, stop and tell the reader to run `/weekly-refresh` instead.
   - Otherwise it writes `reports/pulse/<DATE>/`; note `<DATE>`.
2. Run `uv run mr prompt pulse --asof <DATE>` and follow the printed instructions exactly. They cover the research and writing of `pulse.md` and `map.json` in `reports/pulse/<DATE>/`.
3. Run `uv run mr pulse-check --asof <DATE>` and fix every ERROR until it reports 0 errors. Then run `uv run mr pulse-render --asof <DATE>`.
4. Run `uv run mr verify --asof <DATE>`. If it lists any ERROR, undo exactly those changes and run it again until it is clean.
5. Reply with three lines: the thesis verdict, the biggest change since Friday, and the top trap.
