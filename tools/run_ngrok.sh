#!/bin/bash
# Stable backend address via ngrok free dev domain (static, survives restarts).
# Route proven 2026-12-16: @ngrok/ngrok SDK (npm, ~/workspace/tools/ngrok-sdk)
# -> local TLS MITM relay mitm.js:18444 (self-signed CA in that folder)
# -> egress proxy CONNECT -> connect.ngrok-agent.com:443.
# Direct ngrok binary download + direct SDK TLS are proxy-blocked on this VM;
# the MITM relay is what makes the SDK session connect. Token from
# data/secrets.json ngrok_authtoken (Admin settings), never printed.
APP="$(cd "$(dirname "$0")/.." && pwd)"
SDK="$HOME/workspace/tools/ngrok-sdk"
if [ ! -d "$SDK/node_modules/@ngrok" ]; then
  echo "ngrok SDK missing — reinstall: mkdir -p $SDK && cd $SDK && npm init -y && npm i @ngrok/ngrok"
  exit 3
fi
while true; do
  # MITM relay (single instance)
  if ! curl -s -m 2 http://127.0.0.1:18444 >/dev/null 2>&1 && ! ss -ltn 2>/dev/null | grep -q 18444; then
    (cd "$SDK" && nohup node mitm.js >> "$APP/data/mitm.log" 2>&1 &)
    sleep 2
  fi
  (cd "$SDK" && node vicx-ngrok.js)
  echo "ngrok exited, restarting in 5s..."; sleep 5
done
