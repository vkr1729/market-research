---
description: Run or inspect the weekend six-desk autopilot (Saturday after the US Friday close)
---
# Weekly autopilot refresh

Run from the project root. Defaults in `config/autopilot.toml` are safe (`mode = "shadow"`, `video.enabled = false`).

1. Check health: `uv run mr doctor`
2. Run a tick (add `--shadow` to force shadow mode): `uv run mr autopilot --tick --shadow`
3. Inspect the run report: `uv run mr autopilot --status`
4. Review rendered pages locally with `uv run mr open` (or check individual desks via `uv run mr desk-check --all --asof <ASOF>`).
5. If a stage failed, follow [`.agents/workflows/fix-failed-run.md`](fix-failed-run.md).
