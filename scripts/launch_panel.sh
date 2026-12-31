#!/usr/bin/env bash
# Desktop launcher: start the floating voice panel (single instance) and make
# sure the portal daemon is running (best-effort, detached).
set -u
PROJECT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$PROJECT" || exit 1

mkdir -p /tmp/opencode
LOCK="/tmp/opencode/voice-panel-instance.lock"
exec 9>"$LOCK"
if ! flock -n 9; then
  # already running: don't spawn a duplicate panel
  command -v notify-send >/dev/null 2>&1 && \
    notify-send "Voice Panel" "پنل صوتی از قبل باز است." 2>/dev/null || true
  exit 0
fi

export PATH="$HOME/.opencode/bin:$HOME/.local/bin:/usr/local/bin:$PATH"

# Also detect an existing terminal-launched voice-panel (does not hold the lock).
# A closed panel that is still finishing an agent task in the background has
# already removed its panel.sock and released the lock, so it does not block a
# fresh panel window.
SOCK="$HOME/.local/state/voice-computer-use/panel.sock"
if [ -S "$SOCK" ]; then
  if python3 - "$SOCK" <<'PY'
import socket, sys
s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
s.settimeout(0.4)
try:
    s.connect(sys.argv[1])
    s.sendall(b'{"cmd":"state"}\n')
    data = s.recv(256)
    sys.exit(0 if data else 1)
except Exception:
    sys.exit(1)
finally:
    try:
        s.close()
    except Exception:
        pass
PY
  then
    command -v notify-send >/dev/null 2>&1 && \
      notify-send "Voice Panel" "پنل صوتی از قبل باز است." 2>/dev/null || true
    exit 0
  fi
  rm -f "$SOCK"
fi

# Ensure portal daemon (holds the RemoteDesktop+ScreenCast session)
if ! pgrep -f 'execution[.]portal_daemon' >/dev/null 2>&1; then
  # Close the panel-instance lock fd (9) in the daemon: it must not keep the
  # panel launcher lock held after the panel exits.
  setsid nohup "$PROJECT/scripts/start_portal_daemon.sh" \
    >> /tmp/opencode/portal-daemon.log 2>&1 < /dev/null 9>&- &
fi

export LD_LIBRARY_PATH="$PROJECT/.venv/lib/python3.12/site-packages/nvidia/cublas/lib:$PROJECT/.venv/lib/python3.12/site-packages/nvidia/cudnn/lib:${LD_LIBRARY_PATH:-}"
# The panel releases this lock as soon as its window closes, even if a task
# continues in the background, so the panel can be reopened at any time.
export VOICE_PANEL_LOCK_FD=9
exec "$PROJECT/.venv/bin/voice-panel" "$@"
