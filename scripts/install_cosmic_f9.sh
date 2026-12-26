#!/usr/bin/env bash
# Add the F9 global hotkey to COSMIC custom shortcuts (with backup).
set -euo pipefail
PROJECT="$(cd "$(dirname "$0")/.." && pwd)"
TARGET="$PROJECT/scripts/panel_hotkey.sh"
CFG="$HOME/.config/cosmic/com.system76.CosmicSettings.Shortcuts/v1/custom"
mkdir -p "$(dirname "$CFG")"
if [[ ! -f "$CFG" ]]; then
  printf '{\n}\n' > "$CFG"
fi
BACKUP="$CFG.bak-$(date +%Y%m%d-%H%M%S)"
if grep -q 'key: "F9"' "$CFG"; then
  echo "F9 shortcut already exists in $CFG"
  echo "Ensure its Spawn target is: $TARGET"
  exit 0
fi
cp "$CFG" "$BACKUP"
python3 - "$CFG" "$TARGET" <<'PY'
import sys
from pathlib import Path
cfg, target = sys.argv[1], sys.argv[2]
p = Path(cfg)
s = p.read_text().rstrip()
if not s.endswith("}"):
    raise SystemExit("unexpected COSMIC shortcuts file (missing closing brace)")
entry = f'''    (
        modifiers: [],
        key: "F9",
        description: Some("Voice Panel: open / record / send"),
    ): Spawn("{target}"),
'''
p.write_text(s[:-1].rstrip() + "\n" + entry + "}\n")
PY
echo "Added F9 shortcut to $CFG (backup: $BACKUP)"
