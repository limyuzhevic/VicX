#!/bin/bash
# Install VicX as systemd user services (auto-start on login/reboot,
# auto-restart on crash). Falls back to watchdog-only where systemd
# user bus is unavailable (this VM): watchdog is started directly.
set -e
APP="$(cd "$(dirname "$0")/.." && pwd)"
chmod +x "$APP/tools/"*.sh
if systemctl --user show-environment >/dev/null 2>&1; then
  mkdir -p ~/.config/systemd/user
  cp "$APP/deploy/systemd/"*.service ~/.config/systemd/user/
  systemctl --user daemon-reload
  systemctl --user enable --now vicx-backend vicx-tunnel vicx-watchdog
  loginctl enable-linger "$USER" 2>/dev/null || true
  echo "systemd user services enabled: vicx-backend, vicx-tunnel, vicx-watchdog"
else
  echo "no systemd user bus here — starting watchdog directly (supervises backend+tunnel)"
  pkill -f tools/watchdog.sh 2>/dev/null || true
  nohup "$APP/tools/watchdog.sh" >> "$APP/data/watchdog.log" 2>&1 &
  echo "watchdog started pid $!"
fi
