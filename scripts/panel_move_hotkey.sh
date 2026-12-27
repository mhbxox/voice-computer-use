#!/usr/bin/env bash
# Global hotkey for in-game panel positioning (F8): toggle keyboard move mode.
# In move mode: arrows / WASD move panel, Shift = faster, Enter/Esc exits.
SOCK="$HOME/.local/state/voice-computer-use/panel.sock"
python3 - "$SOCK" <<'PY'
import json, socket, sys
sock = sys.argv[1]
s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
s.settimeout(0.5)
try:
    s.connect(sock)
    s.sendall((json.dumps({"cmd": "move_mode"}) + "\n").encode())
    s.recv(256)
except Exception:
    pass
finally:
    try:
        s.close()
    except Exception:
        pass
PY
