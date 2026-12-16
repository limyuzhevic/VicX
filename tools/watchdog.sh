#!/bin/bash
# VicX watchdog: keeps backend + tunnel running in the background,
# no chat needs to be open. Auto-restarts either on crash.
# Tunnel: ngrok ONLY (stable free dev domain, same address every
# restart). Tunnelmole standby/fallback DISABLED 2026-12-17 by owner
# choice: its URL changes every restart and each new domain triggered
# an approval card. Opt-in emergency only: VICX_TUNNELMOLE_FALLBACK=1
# re-enables the old tunnelmole fallback in start_tunnel().
# The watchdog detects tunnel-address changes + live-site mismatch and
# flags data/NEEDS_REDEPLOY.txt + logs it; it cannot auto-deploy.
APP="$(cd "$(dirname "$0")/.." && pwd)"
DATA="$APP/data"; mkdir -p "$DATA"
# Single instance via flock. Re-exec under flock --close: the lock fd is
# NOT inherited by children (sleep/curl/subshells inheriting fd 9 held
# the lock after the main watchdog died, so a replacement could never
# start — found 2026-12-16).
if [ -z "$VICX_WATCHDOG_LOCKED" ]; then
  exec env VICX_WATCHDOG_LOCKED=1 flock -n --close "$DATA/watchdog.lock" "$0" "$@"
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
  [ -z "$url" ] && return 1
  # retry: single curl through egress proxy false-negatives often and
  # killing a healthy tunnel caused the flapping downtime
  local i; for i in 1 2 3; do
    curl -s -m 8 -H "$NGROK_HDR" "$url/api/health" | grep -q '"ok": true' && return 0
    sleep 2
  done
  # ngrok session heartbeat fresh (<45s) = session alive, public check
  # is lying (proxy); do not kill a healthy tunnel
  local hb; hb=$(cat "$DATA/ngrok-heartbeat.txt" 2>/dev/null)
  if [ -n "$hb" ] && [ $(( $(date +%s%3N) - hb )) -lt 45000 ]; then
    log "tunnel public check failed but ngrok heartbeat fresh, keeping tunnel"
    return 0
  fi
  return 1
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
  if [ "${VICX_TUNNELMOLE_FALLBACK:-0}" = "1" ] && [ "$NGROK_RESTARTS" -ge 3 ] && [ "$FALLBACK_USED" -eq 0 ]; then
    FALLBACK_USED=1
    log "ngrok restarted 3x, falling back to tunnelmole (vercel.json updated locally, redeploy needed)"
    echo "ngrok unstable, tunnelmole fallback started $(date -Is). Push deploy-vercel/vercel.json to redeploy." > "$DATA/NEEDS_REDEPLOY.txt"
    (cd "$APP" && nohup tools/run_tunnel.sh >> "$DATA/tunnel.log" 2>&1 9>&- &) 9>&-
  elif ngrok_ready; then
    NGROK_RESTARTS=$((NGROK_RESTARTS+1))
    log "starting ngrok stable tunnel"
    (cd "$APP" && nohup tools/run_ngrok.sh >> "$DATA/tunnel.log" 2>&1 9>&- &) 9>&-
  elif [ "${VICX_TUNNELMOLE_FALLBACK:-0}" = "1" ]; then
    (cd "$APP" && nohup tools/run_tunnel.sh >> "$DATA/tunnel.log" 2>&1 9>&- &) 9>&-
  else
    # ngrok-only mode: never start tunnelmole (approval-card spam).
    log "ngrok not ready (authtoken/SDK missing); tunnelmole fallback disabled, not starting it"
    echo "ngrok not ready $(date -Is). Check Admin ngrok authtoken / tools/ngrok/setup.sh." > "$DATA/NEEDS_REDEPLOY.txt"
  fi
}
LAST_URL=$(cat "$DATA/tunnel-url.txt" 2>/dev/null)
NGROK_RESTARTS=0; FALLBACK_USED=0
BACKEND_FAILS=0; TUNNEL_FAILS=0; LAST_TUNNEL_START=0
# mini-bot: local error-seeing/fixing watchdog (tools/minibot.py).
# It also restarts this watchdog if it dies — mutual supervision.
# flock in minibot.py prevents duplicates.
ensure_minibot(){
  if ! pgrep -f "tools/minibot.py" >/dev/null 2>&1; then
    # Via systemd, never nohup/setsid: agent-session-spawned processes
    # are killed when the session ends (VicX died 2026-12-16/17).
    # Reinstall unit if a VM reboot wiped /etc.
    log "starting minibot via systemd"
    if [ ! -f /etc/systemd/system/vicx-minibot.service ] \
       && [ -f "$APP/tools/systemd/vicx-minibot.service" ]; then
      cp "$APP/tools/systemd/vicx-minibot.service" /etc/systemd/system/
      systemctl daemon-reload >/dev/null 2>&1
      systemctl enable vicx-minibot.service >/dev/null 2>&1
    fi
    systemctl start vicx-minibot.service >/dev/null 2>&1
  fi
}
ensure_minibot
# VicGuard: periodic security/integrity checker (tools/vicguard.py),
# Kilo reviews redacted status; flock prevents duplicates.
ensure_vicguard(){
  if ! pgrep -f "tools/vicguard.py" >/dev/null 2>&1; then
    log "starting vicguard"
    (cd "$APP" && nohup python3 tools/vicguard.py >> "$DATA/vicguard.log" 2>&1 9>&- &) 9>&-
  fi
}
ensure_vicguard
# VicVerify: automated account/subscription verification bot daemon
# (tools/vicverify.py via systemd vicx-vicverify.service, flock inside).
ensure_vicverify(){
  if ! pgrep -f "tools/vicverify.py" >/dev/null 2>&1; then
    log "starting vicverify via systemd"
    if [ ! -f /etc/systemd/system/vicx-vicverify.service ] \
       && [ -f "$APP/tools/systemd/vicx-vicverify.service" ]; then
      cp "$APP/tools/systemd/vicx-vicverify.service" /etc/systemd/system/
      systemctl daemon-reload >/dev/null 2>&1
      systemctl enable vicx-vicverify.service >/dev/null 2>&1
    fi
    systemctl start vicx-vicverify.service >/dev/null 2>&1
  fi
}
ensure_vicverify
# VicMod Discord bot: keep it alive from this long-lived watchdog tree.
# (Cron/agent-started copies died when their session ended; minibot also
# checks this, but its old "bot.py" pgrep matched minibot.py itself.)
# Pattern must not match minibot.py — anchor to the bot's exact argv.
DISCORD_DIR="$HOME/workspace/vicx-discord-bot"
ensure_discord(){
  [ -d "$DISCORD_DIR" ] || return 0
  if ! pgrep -f "python.* -u bot\.py$" >/dev/null 2>&1 \
     && ! pgrep -f "bash run_bot\.sh$" >/dev/null 2>&1; then
    # Via systemd, never nohup/setsid: agent-session-spawned processes
    # are killed when the session ends (bot died every <15 min until
    # 2026-12-17). Reinstall unit if a VM reboot wiped /etc.
    log "starting VicMod discord bot via systemd"
    if [ ! -f /etc/systemd/system/vicmod-bot.service ] \
       && [ -f "$DISCORD_DIR/vicmod-bot.service" ]; then
      cp "$DISCORD_DIR/vicmod-bot.service" /etc/systemd/system/
      systemctl daemon-reload >/dev/null 2>&1
      systemctl enable vicmod-bot.service >/dev/null 2>&1
    fi
    systemctl start vicmod-bot.service >/dev/null 2>&1
  fi
}
ensure_discord
# Tunnelmole standby DISABLED (owner choice 2026-12-17, ngrok only).
# One-time cleanup of any leftover standby wrapper/tunnelmole/relay so
# no changing tunnelmole domain is ever health-checked again.
cleanup_standby(){
  "$APP/tools/kill_primary_tunnel.sh" --standby 2>/dev/null
  fuser -k 8766/tcp >/dev/null 2>&1
  rm -f "$DATA/tunnel-standby-url.txt"
}
cleanup_standby
while true; do
  ensure_minibot
  ensure_vicguard
  ensure_vicverify
  ensure_discord
  if backend_ok; then BACKEND_FAILS=0; else
    BACKEND_FAILS=$((BACKEND_FAILS+1))
    log "backend check failed ($BACKEND_FAILS/2)"
    if [ "$BACKEND_FAILS" -ge 2 ]; then
      log "backend down, restarting"
      # Kill only the process listening on the backend port — a broad
      # pkill -f "python3 app.py" also kills test servers (same argv).
      fuser -k 8765/tcp >/dev/null 2>&1; sleep 1
      (cd "$APP" && nohup tools/run_backend.sh >> "$DATA/server.log" 2>&1 9>&- &) 9>&-
      sleep 4
      if backend_ok; then log "backend recovered"; BACKEND_FAILS=0; else log "backend still down"; fi
    fi
  fi
  if backend_ok && tunnel_ok; then TUNNEL_FAILS=0; fi
  if backend_ok && ! tunnel_ok; then
    TUNNEL_FAILS=$((TUNNEL_FAILS+1))
    if [ "$TUNNEL_FAILS" -lt 3 ]; then
      log "tunnel check failed ($TUNNEL_FAILS/3), waiting"
      sleep 20; continue
    fi
    # give a fresh tunnel a grace period before killing it
    if [ -f "$DATA/tunnel-url.txt" ] && [ $(( $(date +%s) - $(stat -c %Y "$DATA/tunnel-url.txt") )) -gt 60 ]; then
      log "tunnel down, restarting"
      # primary ngrok tunnel only
      "$APP/tools/kill_primary_tunnel.sh" 2>/dev/null; sleep 2
      start_tunnel; sleep 12
      if tunnel_ok; then log "tunnel recovered: $(cat $DATA/tunnel-url.txt)"; NGROK_RESTARTS=0; TUNNEL_FAILS=0; else log "tunnel still down"; fi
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
