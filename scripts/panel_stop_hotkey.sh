#!/usr/bin/env bash
# Global hotkey: graceful stop / cancel current panel task (Ctrl+Alt+Shift+S).
SOCK="$HOME/.local/state/voice-computer-use/panel.sock"
python3 - "$SOCK" <<'PY'
import json, socket, sys
sock = sys.argv[1]
s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
s.settimeout(0.8)
try:
    s.connect(sock)
    s.sendall((json.dumps({"cmd": "stop"}) + "\n").encode())
    s.recv(256)
except Exception:
    pass
finally:
    try:
        s.close()
    except Exception:
        pass
PY
