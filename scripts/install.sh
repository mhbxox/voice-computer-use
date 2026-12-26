#!/usr/bin/env bash
# Install desktop entry, icon, systemd user service and example configs.
# Safe to re-run; does not overwrite existing user configs.
set -euo pipefail
PROJECT="$(cd "$(dirname "$0")/.." && pwd)"
PY="$PROJECT/.venv/bin/python3"
[[ -x "$PY" ]] || PY="$(command -v python3)"
APPS="$HOME/.local/share/applications"
ICONS="$HOME/.local/share/icons/hicolor/256x256/apps"
UNIT_DIR="$HOME/.config/systemd/user"
CONF_DIR="$HOME/.config/voice-computer-use"
mkdir -p "$APPS" "$ICONS" "$UNIT_DIR" "$CONF_DIR"

"$PY" - "$PROJECT" "$APPS/voice-panel.desktop" "$UNIT_DIR/voice-wake-word.service" "$PY" <<'PY'
import sys
from pathlib import Path
project, desktop_out, unit_out, python = sys.argv[1:5]
root = Path(project)
desktop = (root / "packaging" / "voice-panel.desktop.in").read_text()
desktop = desktop.replace("@PROJECT_DIR@", project)
Path(desktop_out).write_text(desktop, encoding="utf-8")
unit = (root / "systemd" / "voice-wake-word.service.in").read_text()
unit = unit.replace("@PROJECT_DIR@", project).replace("@PYTHON@", python)
Path(unit_out).write_text(unit, encoding="utf-8")
PY

chmod 644 "$APPS/voice-panel.desktop" "$UNIT_DIR/voice-wake-word.service"
cp "$PROJECT/assets/icons/voice-computer-use.png" "$ICONS/voice-computer-use.png"
chmod 644 "$ICONS/voice-computer-use.png"
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
  gtk-update-icon-cache -f -t "$HOME/.local/share/icons/hicolor" >/dev/null 2>&1 || true
fi

if [[ ! -f "$CONF_DIR/assistant.json" ]]; then
  cp "$PROJECT/config/assistant.example.json" "$CONF_DIR/assistant.json"
  echo "Installed default $CONF_DIR/assistant.json"
fi
if [[ ! -f "$CONF_DIR/planner.json" ]]; then
  cp "$PROJECT/config/planner.example.json" "$CONF_DIR/planner.json"
  echo "Installed default $CONF_DIR/planner.json"
fi

if command -v systemctl >/dev/null 2>&1; then
  systemctl --user daemon-reload || true
  systemctl --user enable voice-wake-word.service || true
  systemctl --user start voice-wake-word.service || true
fi
echo "Installed Voice Panel desktop entry, icon and voice-wake-word user service."
echo "Project: $PROJECT"
echo "Run: $PROJECT/scripts/install_cosmic_f9.sh   # optional COSMIC global F9 hotkey"
