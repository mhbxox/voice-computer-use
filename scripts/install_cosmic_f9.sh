#!/usr/bin/env bash
# Add COSMIC global shortcuts: F9 = panel open/record/send, F8 = panel move mode.
# Backs up the COSMIC custom shortcuts file before editing; safe to re-run.
set -euo pipefail
PROJECT="$(cd "$(dirname "$0")/.." && pwd)"
CFG="$HOME/.config/cosmic/com.system76.CosmicSettings.Shortcuts/v1/custom"
mkdir -p "$(dirname "$CFG")"
if [[ ! -f "$CFG" ]]; then
  printf '{\n}\n' > "$CFG"
fi
BACKUP="$CFG.bak-$(date +%Y%m%d-%H%M%S)"
cp "$CFG" "$BACKUP"
python3 - "$CFG" "$PROJECT" <<'PY'
import re, sys
from pathlib import Path
cfg, project = Path(sys.argv[1]), sys.argv[2]
s = cfg.read_text().rstrip()
if not s.endswith("}"):
    raise SystemExit("unexpected COSMIC shortcuts file (missing closing brace)")
shortcuts = {
    "F9": ("Voice Panel: open / record / send", f"{project}/scripts/panel_hotkey.sh"),
    "F8": ("Voice Panel: move mode (arrows/WASD, Enter/Esc)", f"{project}/scripts/panel_move_hotkey.sh"),
}
added = []
for key, (desc, target) in shortcuts.items():
    if re.search(rf'key:\s*"{key}"', s):
        # keep existing entry; if it points to our project path, ensure it is current
        print(f"{key} shortcut already exists")
        continue
    entry = f'''    (
        modifiers: [],
        key: "{key}",
        description: Some("{desc}"),
    ): Spawn("{target}"),
'''
    s = s[:-1].rstrip() + "\n" + entry + "}\n"
    added.append(key)
cfg.write_text(s)
print("Added:", ", ".join(added) if added else "none")
PY
echo "COSMIC shortcuts config: $CFG (backup: $BACKUP)"
