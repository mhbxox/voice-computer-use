#!/usr/bin/env bash
# Long-lived portal daemon: holds one combined RemoteDesktop+ScreenCast session.
cd "$(dirname "$0")/.." || exit 1
exec uv run python -m voice_computer_use.execution.portal_daemon
