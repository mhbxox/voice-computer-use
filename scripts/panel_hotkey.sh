#!/usr/bin/env bash
# Global hotkey cycle: closed -> open panel; idle -> start recording; recording -> stop & send.
PROJECT="$(cd "$(dirname "$0")/.." && pwd)"
PY="$PROJECT/.venv/bin/python3"
[ -x "$PY" ] || PY="python3"
SOCK="$HOME/.local/state/voice-computer-use/panel.sock"

if "$PY" - "$SOCK" <<'PY'
import socket, sys
s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
s.settimeout(0.5)
try:
    s.connect(sys.argv[1])
except Exception:
    sys.exit(1)
try:
    s.sendall(b"toggle\n")
    s.recv(32)
except Exception:
    pass
sys.exit(0)
PY
then
  exit 0
fi

# Panel is not running: first press opens it (does not start recording yet)
setsid nohup "$PROJECT/scripts/launch_panel.sh" >/tmp/opencode/panel-launch.log 2>&1 < /dev/null &
exit 0
