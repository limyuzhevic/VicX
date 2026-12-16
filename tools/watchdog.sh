#!/bin/bash
# VicX watchdog: keeps backend + tunnel running in the background,
# no chat needs to be open. Auto-restarts either on crash.
# Tunnel: ngrok (stable free dev domain) if an authtoken is saved in
# Admin settings AND the ngrok binary exists; else Tunnelmole free
# (URL changes on restart — run_tunnel.sh rewrites deploy-vercel/
# vercel.json locally, but pushing that still needs owner approval).
# The watchdog detects tunnel-address changes + live-site mismatch and
# flags data/NEEDS_REDEPLOY.txt + logs it; it cannot auto-deploy.
APP="$(cd "$(dirname "$0")/.." && pwd)"
DATA="$APP/data"; mkdir -p "$DATA"
# single instance via flock (held for the life of this process)
exec 9>"$DATA/watchdog.lock"
if ! flock -n 9; then
  echo "watchdog already running (flock held)"; exit 0
fi
echo $$ > "$DATA/watchdog.pid"
NGROK_HDR="ngrok-skip-browser-warning: true"
log(){
  echo "$(date -Is) $*" >> "$DATA/watchdog.log"
  # log size cap / rotation (~512KB, keep one old file)
  local sz; sz=$(stat -c %s "$DATA/watchdog.log" 2>/dev/null || echo 0)
  if [ "$sz" -gt 524288 ]; then mv "$DATA/watchdog.log" "$DATA/watchdog.log.1"; fi
}
backend_ok(){ curl -s -m 4 -H "$NGROK_HDR" http://127.0.0.1:8765/api/health | grep -q '"ok": true'; }
tunnel_ok(){
  local url; url=$(cat "$DATA/tunnel-url.txt" 2>/dev/null)
  [ -n "$url" ] && curl -s -m 8 -H "$NGROK_HDR" "$url/api/health" | grep -q '"ok": true'
}
live_ok(){ curl -s -m 8 -H "$NGROK_HDR" "${VICX_LIVE_URL:-https://vicx-pi.vercel.app}/api/health" | grep -q '"ok": true'; }
tunnel_running(){ pgrep -f "run_tunnel.sh|run_ngrok.sh|tunnelmole|vicx-ngrok.js" >/dev/null 2>&1; }
ngrok_ready(){
  python3 -c "
import json,pathlib,sys
try: sys.exit(0 if json.loads(pathlib.Path('$DATA/secrets.json').read_text()).get('ngrok_authtoken') else 1)
except Exception: sys.exit(1)" 2>/dev/null \
  && [ -d "$HOME/workspace/tools/ngrok-sdk/node_modules/@ngrok" ]
}
start_tunnel(){
  if ngrok_ready; then
    log "starting ngrok stable tunnel"
    (cd "$APP" && nohup tools/run_ngrok.sh >> "$DATA/tunnel.log" 2>&1 9>&- &)
  else
    (cd "$APP" && nohup tools/run_tunnel.sh >> "$DATA/tunnel.log" 2>&1 9>&- &)
  fi
}
LAST_URL=$(cat "$DATA/tunnel-url.txt" 2>/dev/null)
BACKEND_FAILS=0; TUNNEL_FAILS=0; LAST_TUNNEL_START=0
# mini-bot: local error-seeing/fixing watchdog (tools/minibot.py).
# It also restarts this watchdog if it dies — mutual supervision.
# flock in minibot.py prevents duplicates.
ensure_minibot(){
  if ! pgrep -f "tools/minibot.py" >/dev/null 2>&1; then
    log "starting minibot"
    (cd "$APP" && nohup python3 tools/minibot.py >> "$DATA/minibot.log" 2>&1 9>&- &)
  fi
}
ensure_minibot
# VicGuard: periodic security/integrity checker (tools/vicguard.py),
# Kilo reviews redacted status; flock prevents duplicates.
ensure_vicguard(){
  if ! pgrep -f "tools/vicguard.py" >/dev/null 2>&1; then
    log "starting vicguard"
    (cd "$APP" && nohup python3 tools/vicguard.py >> "$DATA/vicguard.log" 2>&1 9>&- &)
  fi
}
ensure_vicguard
while true; do
  ensure_minibot
  ensure_vicguard
  if backend_ok; then BACKEND_FAILS=0; else
    BACKEND_FAILS=$((BACKEND_FAILS+1))
    log "backend check failed ($BACKEND_FAILS/2)"
    if [ "$BACKEND_FAILS" -ge 2 ]; then
      log "backend down, restarting"
      pkill -f "python3 app.py" 2>/dev/null; sleep 1
      (cd "$APP" && nohup tools/run_backend.sh >> "$DATA/server.log" 2>&1 9>&- &)
      sleep 4
      if backend_ok; then log "backend recovered"; BACKEND_FAILS=0; else log "backend still down"; fi
    fi
  fi
  if backend_ok && tunnel_ok; then TUNNEL_FAILS=0; fi
  if backend_ok && ! tunnel_ok; then
    TUNNEL_FAILS=$((TUNNEL_FAILS+1))
    if [ "$TUNNEL_FAILS" -lt 2 ]; then
      log "tunnel check failed ($TUNNEL_FAILS/2), waiting"
      sleep 20; continue
    fi
    # give a fresh tunnel a grace period before killing it
    if [ -f "$DATA/tunnel-url.txt" ] && [ $(( $(date +%s) - $(stat -c %Y "$DATA/tunnel-url.txt") )) -gt 60 ]; then
      log "tunnel down, restarting"
      pkill -f run_tunnel.sh 2>/dev/null; pkill -f run_ngrok.sh 2>/dev/null
      pkill -f tunnelmole 2>/dev/null; pkill -f vicx-ngrok.js 2>/dev/null; sleep 2
      start_tunnel; sleep 12
      tunnel_ok && log "tunnel recovered: $(cat $DATA/tunnel-url.txt)" || log "tunnel still down"
    elif [ ! -f "$DATA/tunnel-url.txt" ]; then
      # never spawn a duplicate tunnel: one may already be starting
      if tunnel_running; then
        log "tunnel process running but no url yet, waiting"
      elif [ $(( $(date +%s) - LAST_TUNNEL_START )) -gt 90 ]; then
        LAST_TUNNEL_START=$(date +%s); start_tunnel; sleep 12
      fi
    fi
  fi
  # tunnel address change detection + live-site self-check
  CUR_URL=$(cat "$DATA/tunnel-url.txt" 2>/dev/null)
  if [ -n "$CUR_URL" ] && [ "$CUR_URL" != "$LAST_URL" ]; then
    log "TUNNEL ADDRESS CHANGED: $LAST_URL -> $CUR_URL (vercel.json updated locally; push needed to redeploy)"
    echo "{\"old\":\"$LAST_URL\",\"new\":\"$CUR_URL\",\"at\":\"$(date -Is)\"}" > "$DATA/tunnel-changed.json"
    LAST_URL="$CUR_URL"
  fi
  if backend_ok && tunnel_ok; then
    if live_ok; then
      [ -f "$DATA/NEEDS_REDEPLOY.txt" ] && { rm -f "$DATA/NEEDS_REDEPLOY.txt"; log "live site healthy again"; }
    else
      if [ ! -f "$DATA/NEEDS_REDEPLOY.txt" ]; then
        log "LIVE SITE DOWN but backend+tunnel ok — deployed rewrite is stale, push vercel.json to redeploy"
        echo "Live site cannot reach backend. Tunnel: $CUR_URL. Push deploy-vercel/vercel.json (owner approval) to redeploy. $(date -Is)" > "$DATA/NEEDS_REDEPLOY.txt"
      fi
    fi
    "$APP/tools/health_check.sh" >/dev/null 2>&1
  fi
  sleep 20
done
