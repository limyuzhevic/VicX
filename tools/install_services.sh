#!/bin/bash
# Install VicX supervision as SYSTEM systemd units (parented to PID 1,
# Restart=always): vicx-watchdog + vicx-minibot + vicx-vicverify. Unit sources live in
# tools/systemd/ (durable); installed copies go to /etc/systemd/system
# (wiped by VM replacement — rerun this script then; see
# tools/systemd/README.md).
# Why system units: processes spawned from agent/cron sessions are
# killed when the session ends even with setsid/nohup — that killed
# VicX and the VicMod bot repeatedly on 2026-12-16/17.
set -e
APP="$(cd "$(dirname "$0")/.." && pwd)"
chmod +x "$APP/tools/"*.sh
if [ -d /run/systemd/system ] && command -v systemctl >/dev/null 2>&1; then
  cp "$APP/tools/systemd/vicx-watchdog.service" \
     "$APP/tools/systemd/vicx-minibot.service" \
     "$APP/tools/systemd/vicx-vicverify.service" /etc/systemd/system/
  systemctl daemon-reload
  systemctl enable --now vicx-watchdog.service vicx-minibot.service vicx-vicverify.service
  echo "systemd units enabled: vicx-watchdog, vicx-minibot, vicx-vicverify"
  systemctl --no-pager --lines=0 status vicx-watchdog.service vicx-minibot.service vicx-vicverify.service || true
else
  echo "no systemd here — starting watchdog directly (supervises backend+tunnel)"
  pkill -f tools/watchdog.sh 2>/dev/null || true
  nohup "$APP/tools/watchdog.sh" >> "$APP/data/watchdog.log" 2>&1 &
  echo "watchdog started pid $!"
fi
