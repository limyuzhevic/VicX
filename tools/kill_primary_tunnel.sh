#!/bin/bash
# Kill PRIMARY tunnel processes only (ngrok runner / tunnelmole fallback).
# Never the warm standby tunnel: tunnelmole rewrites its cmdline to just
# "tunnelmole", so port patterns don't match — exclude any tunnelmole
# whose ancestor chain contains run_standby_tunnel.sh.
# Usage: kill_primary_tunnel.sh [--dry-run]
DRY=0; STANDBY=0
for a in "$@"; do
  [ "$a" = "--dry-run" ] && DRY=1
  [ "$a" = "--standby" ] && STANDBY=1
done
is_standby(){
  local pid=$1 i ppid cmd
  for i in 1 2 3 4 5 6; do
    ppid=$(awk '{print $4}' /proc/$pid/stat 2>/dev/null) || return 1
    [ -z "$ppid" ] || [ "$ppid" = "1" ] && return 1
    cmd=$(tr '\0' ' ' < /proc/$ppid/cmdline 2>/dev/null)
    case "$cmd" in *run_standby_tunnel.sh*) return 0;; esac
    pid=$ppid
  done
  return 1
}
if [ $STANDBY -eq 1 ]; then
  for pid in $(pgrep -f run_standby_tunnel.sh 2>/dev/null); do
    [ "$pid" = "$$" ] || [ "$pid" = "$PPID" ] && continue
    if [ $DRY -eq 1 ]; then echo "would kill $pid (standby wrapper)"; else kill "$pid" 2>/dev/null; fi
  done
  for pid in $(pgrep -x tunnelmole 2>/dev/null); do
    # Orphaned tunnelmoles (PPID 1, wrapper dead) are stale standby
    # instances from previous restarts — they accumulate and compete
    # for relay 8766 (found 2026-12-16). A live primary tunnelmole
    # still has its run_tunnel.sh wrapper as ancestor, not PPID 1.
    ppid=$(awk '{print $4}' /proc/$pid/stat 2>/dev/null)
    if is_standby "$pid" || [ "$ppid" = "1" ]; then
      if [ $DRY -eq 1 ]; then echo "would kill $pid (standby/orphan tunnelmole)"; else kill "$pid" 2>/dev/null; fi
    fi
  done
  exit 0
fi
for pat in run_tunnel.sh run_ngrok.sh vicx-ngrok.js; do
  for pid in $(pgrep -f "$pat" 2>/dev/null); do
    [ "$pid" = "$$" ] || [ "$pid" = "$PPID" ] && continue
    if [ $DRY -eq 1 ]; then echo "would kill $pid ($pat)"; else kill "$pid" 2>/dev/null; fi
  done
done
for pid in $(pgrep -x tunnelmole 2>/dev/null); do
  if is_standby "$pid"; then
    [ $DRY -eq 1 ] && echo "keep standby tunnelmole $pid"
  else
    if [ $DRY -eq 1 ]; then echo "would kill $pid (tunnelmole primary)"; else kill "$pid" 2>/dev/null; fi
  fi
done
