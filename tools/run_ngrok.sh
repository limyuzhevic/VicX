#!/bin/bash
# Stable backend address via ngrok free dev domain (static, survives restarts).
# Prefers the in-repo runner (tools/ngrok/, setup.sh once); falls back to
# the legacy ~/workspace/tools/ngrok-sdk copy. Token from
# data/secrets.json ngrok_authtoken (Admin settings), never printed.
APP="$(cd "$(dirname "$0")/.." && pwd)"
if [ -d "$APP/tools/ngrok/node_modules/@ngrok" ] && [ -f "$APP/tools/ngrok/certs/ca-cert.pem" ]; then
  SDK="$APP/tools/ngrok"
elif [ -d "$HOME/workspace/tools/ngrok-sdk/node_modules/@ngrok" ]; then
  SDK="$HOME/workspace/tools/ngrok-sdk"
else
  echo "ngrok SDK missing — run tools/ngrok/setup.sh"
  exit 3
fi
while true; do
  # MITM relay (single instance on 18444)
  if ! ss -ltn 2>/dev/null | grep -q 18444; then
    (cd "$SDK" && nohup node mitm.js >> "$APP/data/mitm.log" 2>&1 &)
    sleep 2
  fi
  (cd "$SDK" && node vicx-ngrok.js)
  echo "ngrok exited, restarting in 5s..."; sleep 5
done
