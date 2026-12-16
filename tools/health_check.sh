#!/bin/bash
# VicX health self-check: backend (local) -> tunnel -> live Vercel site.
# Writes data/health-status.json. Exit 0 only if all three answer ok.
APP="$(cd "$(dirname "$0")/.." && pwd)"
DATA="$APP/data"; mkdir -p "$DATA"
LIVE="${VICX_LIVE_URL:-https://vicx-pi.vercel.app}"
ok(){ curl -s -m 8 -H "ngrok-skip-browser-warning: true" "$1" 2>/dev/null | grep -q '"ok": true'; }
LOCAL=false; TUNNEL=false; LIVEOK=false
ok "http://127.0.0.1:8765/api/health" && LOCAL=true
TURL=$(cat "$DATA/tunnel-url.txt" 2>/dev/null)
[ -n "$TURL" ] && ok "$TURL/api/health" && TUNNEL=true
ok "$LIVE/api/health" && LIVEOK=true
# deployed rewrite destination vs running tunnel
DEPLOYED=$(python3 - "$APP/deploy-vercel/vercel.json" <<'PY' 2>/dev/null
import json,sys
try:
    vj=json.load(open(sys.argv[1]))
    print(next(r["destination"].split("/api/")[0] for r in vj["rewrites"]
               if r["source"].startswith("/api")))
except Exception:
    print("")
PY
)
MATCH=false; [ -n "$TURL" ] && [ "$TURL" = "$DEPLOYED" ] && MATCH=true
cat > "$DATA/health-status.json" <<EOF
{"checked_at":"$(date -Is)","backend_local":$LOCAL,"tunnel":$TUNNEL,"live_site":$LIVEOK,"tunnel_url":"$TURL","deployed_backend_url":"$DEPLOYED","address_match":$MATCH,"needs_redeploy":$([ "$MATCH" = false ] && echo true || echo false)}
EOF
echo "backend=$LOCAL tunnel=$TUNNEL live=$LIVEOK match=$MATCH tunnel_url=$TURL"
[ "$LOCAL" = true ] && [ "$TUNNEL" = true ] && [ "$LIVEOK" = true ]
