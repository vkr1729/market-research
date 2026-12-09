#!/usr/bin/env bash
# Opens the Weekly Market Dashboard: reuses or starts `mr serve`, then opens the browser.
# Used by the desktop launcher (scripts/install-launcher.sh); also fine to run from a terminal.
set -uo pipefail
cd "$(dirname "$(readlink -f "$0")")/.." || exit 1
# Launchers don't load your shell profile, so add the dirs where uv, agy and claude (nvm) live.
PATH="$HOME/.local/bin:$PATH"
for d in "$HOME"/.nvm/versions/node/*/bin; do [ -x "$d/claude" ] && PATH="$PATH:$d"; done
export PATH
if ! out=$(uv run mr open "$@" 2>&1); then
  echo "$out" >&2
  command -v notify-send >/dev/null && notify-send -i dialog-error -- "Market Dashboard" "$(echo "$out" | tail -n 3)"
  exit 1
fi
echo "$out"
