#!/usr/bin/env bash
# Installs a one-click "Market Dashboard" launcher on the desktop and in the app grid (GNOME/freedesktop).
# Re-run after moving the project folder.
set -euo pipefail
ROOT="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
escape_desktop_exec() {
  local s="$1"
  s="${s//\\/\\\\}"
  s="${s//\"/\\\"}"
  s="${s//\$/\\\$}"
  s="${s//\`/\\\`}"
  s="${s//%/%%}"
  printf '%s' "$s"
}
ROOT_EXEC="$(escape_desktop_exec "$ROOT")"
ROOT_KEY="${ROOT//%/%%}"
NAME=market-dashboard.desktop
APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
DESKTOP="$(xdg-user-dir DESKTOP 2>/dev/null || echo "$HOME/Desktop")"
mkdir -p "$APPS"
cat > "$APPS/$NAME" <<ENTRY
[Desktop Entry]
Type=Application
Name=Market Dashboard
Comment=Open the Weekly Market Dashboard (starts the local server if needed)
Exec="$ROOT_EXEC/scripts/open-dashboard.sh"
Path=$ROOT_KEY
Icon=$ROOT_KEY/scripts/market-dashboard.svg
Terminal=false
StartupNotify=false
Categories=Office;Finance;
ENTRY
chmod +x "$ROOT/scripts/open-dashboard.sh" "$APPS/$NAME"
update-desktop-database "$APPS" 2>/dev/null || true
echo "App grid: $APPS/$NAME"
if [ -d "$DESKTOP" ] && [ "$DESKTOP" != "$HOME" ]; then
  cp "$APPS/$NAME" "$DESKTOP/$NAME"
  chmod +x "$DESKTOP/$NAME"
  gio set "$DESKTOP/$NAME" metadata::trusted true 2>/dev/null || true  # lets the desktop launch it without "Allow Launching"
  echo "Desktop:  $DESKTOP/$NAME"
fi
