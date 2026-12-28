#!/usr/bin/env bash
# Add COSMIC global shortcuts: F9 = panel open/record/send, F8 = panel move mode,
# Ctrl+Alt+Shift+S = stop/cancel, Ctrl+Alt+Shift+K = force kill.
# Backs up the COSMIC custom shortcuts file before editing; safe to re-run.
# Combos for stop/kill can be overridden via STOP_COMBO / KILL_COMBO env vars,
# e.g. STOP_COMBO=ctrl+alt+shift+s (default) / KILL_COMBO=ctrl+alt+shift+k (default).
set -euo pipefail
PROJECT="$(cd "$(dirname "$0")/.." && pwd)"
CFG="$HOME/.config/cosmic/com.system76.CosmicSettings.Shortcuts/v1/custom"
STOP_COMBO="${STOP_COMBO:-ctrl+alt+shift+s}"
KILL_COMBO="${KILL_COMBO:-ctrl+alt+shift+k}"
mkdir -p "$(dirname "$CFG")"
if [[ ! -f "$CFG" ]]; then
  printf '{\n}\n' > "$CFG"
fi
BACKUP="$CFG.bak-$(date +%Y%m%d-%H%M%S)"
cp "$CFG" "$BACKUP"
STOP_COMBO="$STOP_COMBO" KILL_COMBO="$KILL_COMBO" python3 - "$CFG" "$PROJECT" <<'PY'
import os, re, sys
from pathlib import Path

cfg, project = Path(sys.argv[1]), sys.argv[2]
raw = cfg.read_text()
s = raw.strip()
if not s:
    s = "{\n}"
if not (s.startswith("{") and s.endswith("}")):
    raise SystemExit("unexpected COSMIC shortcuts file (must be a { ... } map); aborting without writing")
# Balance check (ignoring braces inside quotes roughly via a simple scan)
depth = 0
in_str = False
esc = False
for ch in s:
    if in_str:
        if esc:
            esc = False
        elif ch == "\\":
            esc = True
        elif ch == '"':
            in_str = False
        continue
    if ch == '"':
        in_str = True
    elif ch == "{":
        depth += 1
    elif ch == "}":
        depth -= 1
        if depth < 0:
            raise SystemExit("unexpected COSMIC shortcuts file (unbalanced braces); aborting without writing")
if depth != 0:
    raise SystemExit("unexpected COSMIC shortcuts file (unbalanced braces); aborting without writing")

MOD_MAP = {"ctrl": "Ctrl", "control": "Ctrl", "alt": "Alt", "shift": "Shift",
           "super": "Super", "meta": "Super", "win": "Super", "cmd": "Super"}

def parse_combo(combo):
    parts = [p.strip() for p in combo.strip().lower().split("+") if p.strip()]
    if not parts:
        raise SystemExit(f"invalid combo {combo!r}: empty")
    key_raw = parts[-1]
    if key_raw in ("esc", "escape"):
        raise SystemExit(f"invalid combo {combo!r}: Esc is not allowed")
    mods = []
    for p in parts[:-1]:
        if p not in MOD_MAP:
            raise SystemExit(f"invalid combo {combo!r}: unknown modifier {p!r}")
        canon = MOD_MAP[p]
        if canon not in mods:
            mods.append(canon)
    # Single char keys lowercased; F-keys uppercased; others as-is lower
    if len(key_raw) == 1:
        key = key_raw.lower()
    elif re.fullmatch(r"f\d+", key_raw):
        key = key_raw.upper()
    else:
        key = key_raw
    return mods, key

def combo_label(mods, key):
    return "+".join(mods + [key.upper() if len(key) == 1 or re.fullmatch(r"F\d+", key, re.I) else key])

# (label, modifiers, key, description, target, match_mode)
shortcuts = [
    ("F9", [], "F9", "Voice Panel: open / record / send",
     f"{project}/scripts/panel_hotkey.sh", "key"),
    ("F8", [], "F8", "Voice Panel: move mode (arrows/WASD, Enter/Esc)",
     f"{project}/scripts/panel_move_hotkey.sh", "key"),
]
for env_name, desc, target_name in (
    ("STOP_COMBO", "Voice Panel: stop / cancel task", "panel_stop_hotkey.sh"),
    ("KILL_COMBO", "Voice Panel: force kill panel", "panel_force_kill_hotkey.sh"),
):
    combo = os.environ.get(env_name, "ctrl+alt+shift+s" if env_name == "STOP_COMBO" else "ctrl+alt+shift+k")
    mods, key = parse_combo(combo)
    shortcuts.append((combo_label(mods, key), mods, key, desc, f"{project}/scripts/{target_name}", "combo"))

ENTRY_RE = re.compile(r'modifiers\s*:\s*\[([^\]]*)\]\s*,\s*key\s*:\s*"([^"]*)"')

def existing_entries(text):
    entries = []
    for m in ENTRY_RE.finditer(text):
        mods_raw, key = m.group(1), m.group(2)
        mods = {t.strip().strip('"').strip("'").lower() for t in mods_raw.split(",") if t.strip()}
        mods.discard("")
        # target/action: text after the closing "):" following this match
        tail = text[m.end():m.end() + 1000]
        target = ""
        spawn = re.search(r'Spawn\s*\(\s*"([^"]*)"\s*\)', tail)
        if spawn:
            target = spawn.group(1)
            action = f'Spawn("{target}")'
        else:
            close = re.search(r'\)\s*:\s*', tail)
            if close:
                rest = tail[close.end():]
                end = rest.find(",\n")
                action = (rest if end == -1 else rest[:end]).strip().rstrip(",").strip()
                target = action
            else:
                action = ""
        entries.append({"mods": mods, "key": key, "target": target, "action": action})
    return entries

added, skipped, conflicts = [], [], []

for label, mods, key, desc, target, mode in shortcuts:
    entries = existing_entries(s)
    wanted_mods = {m.lower() for m in mods}
    matches = []
    for e in entries:
        if mode == "key":
            if e["key"].lower() == key.lower():
                matches.append(e)
        else:
            if e["key"].lower() == key.lower() and e["mods"] == wanted_mods:
                matches.append(e)
    if not matches:
        mods_repr = ", ".join(mods)
        entry = (f'    ( modifiers: [{mods_repr}], key: "{key}", '
                 f'description: Some("{desc}") ): Spawn("{target}"),\n')
        core = s.rstrip()
        s = core[:-1].rstrip() + "\n" + entry + "}\n"
        added.append(label)
    elif any(e["target"] == target for e in matches):
        skipped.append(label)
        print(f"{label} shortcut already exists")
    else:
        existing = "; ".join(e["target"] or e["action"] or "<unknown>" for e in matches)
        print(f"WARNING: {label} conflicts with existing binding: {existing}; skipping (not overwriting)")
        conflicts.append(f"{label} -> {existing}")

if not s.rstrip().endswith("}"):
    raise SystemExit("internal error: generated file does not end with }")
cfg.write_text(s if s.endswith("\n") else s + "\n")
print("Added:", ", ".join(added) if added else "none")
print("Skipped:", ", ".join(skipped) if skipped else "none")
print("Conflicts:", ", ".join(conflicts) if conflicts else "none")
PY
echo "COSMIC shortcuts config: $CFG (backup: $BACKUP)"
