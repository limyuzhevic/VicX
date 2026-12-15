#!/bin/bash
# VicX watchdog: keeps backend + tunnel running in the background,
# no chat needs to be open. Auto-restarts either on crash.
# Tunnel URL changes on tunnel restart: run_tunnel.sh rewrites
# deploy-vercel/vercel.json, but pushing that to GitHub/Vercel still
# needs the owner's approval card — it cannot auto-deploy.
APP="$(cd "$(dirname "$0")/.." && pwd)"
DATA="$APP/data"; mkdir -p "$DATA"
echo $$ > "$DATA/watchdog.pid"
log(){ echo "$(date -Is) $*" >> "$DATA/watchdog.log"; }
backend_ok(){ curl -s -m 4 http://127.0.0.1:8765/api/health | grep -q '"ok": true'; }
tunnel_ok(){
  local url; url=$(cat "$DATA/tunnel-url.txt" 2>/dev/null)
  [ -n "$url" ] && curl -s -m 8 "$url/api/health" | grep -q '"ok": true'
}
while true; do
  if ! backend_ok; then
    log "backend down, restarting"
    pkill -f "python3 app.py" 2>/dev/null; sleep 1
    (cd "$APP" && nohup tools/run_backend.sh >> "$DATA/server.log" 2>&1 &)
    sleep 4
    backend_ok && log "backend recovered" || log "backend still down"
  fi
  if backend_ok && ! tunnel_ok; then
    # give a fresh tunnel a grace period before killing it
    if [ -f "$DATA/tunnel-url.txt" ] && [ $(( $(date +%s) - $(stat -c %Y "$DATA/tunnel-url.txt") )) -gt 60 ]; then
      log "tunnel down, restarting (URL will change; vercel.json auto-updated locally, push needs owner approval)"
      pkill -f run_tunnel.sh 2>/dev/null; pkill -f tunnelmole 2>/dev/null; sleep 2
      (cd "$APP" && nohup tools/run_tunnel.sh >> "$DATA/tunnel.log" 2>&1 &)
      sleep 12
      tunnel_ok && log "tunnel recovered: $(cat $DATA/tunnel-url.txt)" || log "tunnel still down"
    elif [ ! -f "$DATA/tunnel-url.txt" ]; then
      (cd "$APP" && nohup tools/run_tunnel.sh >> "$DATA/tunnel.log" 2>&1 &)
      sleep 12
    fi
  fi
  sleep 20
done
