#!/bin/bash
# Warm standby tunnel (tunnelmole -> relay 8766 -> backend 8765).
# Kept running so a fallback URL always exists; URL in
# data/tunnel-standby-url.txt. It does NOT touch tunnel-url.txt or
# vercel.json: switching users to it still needs a vercel.json push +
# redeploy (Vercel rewrite points at one tunnel only).
# DISABLED by default (owner choice 2026-12-17: ngrok only, no
# tunnelmole approval cards). Emergency opt-in only:
if [ "${VICX_TUNNELMOLE_FALLBACK:-0}" != "1" ]; then
  echo "standby tunnelmole disabled (ngrok only); set VICX_TUNNELMOLE_FALLBACK=1 to opt in"
  exit 0
fi
APP="$(cd "$(dirname "$0")/.." && pwd)"
DATA="$APP/data"; mkdir -p "$DATA"
exec 8>"$DATA/standby-tunnel.lock"
flock -n 8 || { echo "standby tunnel already running"; exit 0; }
cd "$HOME/workspace/tools/lt" || exit 1
if ! ss -ltn 2>/dev/null | grep -q 8766; then
  nohup python3 "$APP/tools/tcp_relay.py" 8766 8765 >> "$DATA/standby-tunnel.log" 2>&1 8>&- &
  sleep 1
fi
while true; do
  node node_modules/tunnelmole/dist/bin/tunnelmole.js 8766 2>&1 8>&- | while IFS= read -r line; do
    echo "$line"
    url=$(echo "$line" | grep -oE 'https://[a-z0-9-]+\.tunnelmole\.net' | head -1)
    [ -n "$url" ] && echo "$url" > "$DATA/tunnel-standby-url.txt" && echo "standby URL: $url"
  done
  echo "standby tunnel exited, restarting in 10s..."; sleep 10
done
