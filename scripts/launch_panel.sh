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

export PATH="$HOME/.local/bin:/usr/local/bin:$PATH"

# Also detect an existing terminal-launched voice-panel (does not hold the lock)
if pgrep -f "$PROJECT/.venv/bin/voice-panel" >/dev/null 2>&1; then
  command -v notify-send >/dev/null 2>&1 && \
    notify-send "Voice Panel" "پنل صوتی از قبل باز است." 2>/dev/null || true
  exit 0
fi

# Ensure portal daemon (holds the RemoteDesktop+ScreenCast session)
if ! pgrep -f 'execution[.]portal_daemon' >/dev/null 2>&1; then
  # Close the panel-instance lock fd (9) in the daemon: it must not keep the
  # panel launcher lock held after the panel exits.
  setsid nohup "$PROJECT/scripts/start_portal_daemon.sh" \
    >> /tmp/opencode/portal-daemon.log 2>&1 < /dev/null 9>&- &
fi

export LD_LIBRARY_PATH="$PROJECT/.venv/lib/python3.12/site-packages/nvidia/cublas/lib:$PROJECT/.venv/lib/python3.12/site-packages/nvidia/cudnn/lib:${LD_LIBRARY_PATH:-}"
exec "$PROJECT/.venv/bin/voice-panel" "$@"
