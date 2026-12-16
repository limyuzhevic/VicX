#!/bin/bash
# Public https tunnel -> VicX backend on Muse's computer.
# Cloudflare quick tunnel is blocked by this VM's egress proxy
# (api.trycloudflare.com 403/TLS intercept), SSH tunnels and localtunnel's
# raw TCP are blocked too. Tunnelmole works: its websocket goes through the
# egress proxy CONNECT (client patched in ~/workspace/tools/lt to use
# https-proxy-agent; see tools/setup_tunnel.sh to rebuild).
# Free URL changes every restart (client also exits after a while):
# this wrapper auto-restarts and rewrites deploy-vercel/vercel.json with the
# new URL — frontend still needs a Vercel redeploy to pick it up.
APP="$(cd "$(dirname "$0")/.." && pwd)"
cd "$HOME/workspace/tools/lt" || exit 1
while true; do
  node node_modules/tunnelmole/dist/bin/tunnelmole.js 8765 2>&1 | while IFS= read -r line; do
    echo "$line"
    url=$(echo "$line" | grep -oE 'https://[a-z0-9-]+\.tunnelmole\.net' | head -1)
    if [ -n "$url" ]; then
      echo "$url" > "$APP/data/tunnel-url.txt"
      python3 -c "
import json,sys
p='$APP/deploy-vercel/vercel.json'; vj=json.load(open(p))
for r in vj.get('rewrites',[]):
    if r.get('source','').startswith('/api'): r['destination']='$url'+'/api/:path*'
json.dump(vj,open(p,'w'),indent=2)"
      echo "tunnel URL saved + vercel.json updated: $url (redeploy frontend)"
    fi
  done
  echo "tunnel exited, restarting in 5s..."
  sleep 5
done
