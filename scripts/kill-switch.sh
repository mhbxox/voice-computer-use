#!/usr/bin/env bash
# Emergency stop: create kill file + notify. Servers check this before every action.
mkdir -p "/run/user/$(id -u)"
touch "/run/user/$(id -u)/computer-use.kill"
notify-send -u critical "Computer-Use HALTED" "All computer-use actions are stopped. Run resume-switch.sh to resume." 2>/dev/null || true
echo "KILL ACTIVE"
