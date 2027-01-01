#!/usr/bin/env bash
# Installs or updates the weekly timer and the Friday health check. Safe to run again.
set -euo pipefail
ROOT="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
UV="$(command -v uv)"
NODE_DIR="$(dirname "$(command -v node)")"
UV_DIR="$(dirname "$UV")"
AGY_DIR="$(dirname "$(command -v agy || echo "$UV")")"
UNIT_PATH="${UV_DIR}:${NODE_DIR}:${AGY_DIR}:/usr/local/bin:/usr/bin:/bin"
UNITS="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
cd "$ROOT"
"$UV" sync --extra video --extra preflight
"$UV" run playwright install chromium
(cd video && npm ci)
mkdir -p "$UNITS"
for f in deploy/systemd/*; do
  sed -e "s|@ROOT@|${ROOT}|g" -e "s|@UV@|${UV}|g" -e "s|@PATH@|${UNIT_PATH}|g" "$f" > "$UNITS/$(basename "$f")"
done
systemctl --user disable --now weekly-market-refresh.timer 2>/dev/null || true
systemctl --user daemon-reload
systemd-analyze --user verify "$UNITS/market-autopilot.service" "$UNITS/market-autopilot-alert.service" "$UNITS/market-autopilot.timer" "$UNITS/market-doctor.service" "$UNITS/market-doctor.timer"
systemctl --user enable --now market-autopilot.timer market-doctor.timer
loginctl enable-linger "$USER"   # timers keep running after logout and start after a reboot
systemctl --user list-timers 'market-*' --no-pager
"$UV" run mr doctor
