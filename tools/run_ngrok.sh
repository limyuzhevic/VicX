#!/bin/bash
# Stable backend address via ngrok free dev domain.
# Needs: free ngrok account authtoken saved in Admin settings
# (data/secrets.json ngrok_authtoken) or NGROK_AUTHTOKEN env, and the
# ngrok binary at ~/workspace/tools/ngrok or on PATH.
# The free dev domain is assigned to the account and does NOT change on
# restart, so vercel.json is written once and stays valid.
# Free limits (ngrok docs, checked 2026-12-16): 20k requests/mo, 1GB/mo,
# browser warning page for direct visitors (Vercel rewrite API calls are
# not browser visits). Video downloads count toward the 1GB.
APP="$(cd "$(dirname "$0")/.." && pwd)"
DATA="$APP/data"
TOKEN="${NGROK_AUTHTOKEN:-$(python3 -c "
import json,pathlib
try: print(json.loads(pathlib.Path('$DATA/secrets.json').read_text()).get('ngrok_authtoken',''))
except Exception: print('')" 2>/dev/null)}"
BIN=""
[ -x "$HOME/workspace/tools/ngrok" ] && BIN="$HOME/workspace/tools/ngrok"
[ -z "$BIN" ] && command -v ngrok >/dev/null && BIN="$(command -v ngrok)"
if [ -z "$TOKEN" ]; then echo "ngrok: no authtoken saved (Admin settings) — cannot start"; exit 2; fi
if [ -z "$BIN" ]; then echo "ngrok: binary not found at ~/workspace/tools/ngrok (download may be proxy-blocked on this VM)"; exit 3; fi
export NGROK_AUTHTOKEN="$TOKEN"
while true; do
  "$BIN" http 8765 --log=stdout &
  NG_PID=$!
  for i in $(seq 1 30); do
    sleep 2
    URL=$(curl -s -m 3 http://127.0.0.1:4040/api/tunnels 2>/dev/null | python3 -c "
import json,sys
try:
    d=json.load(sys.stdin)
    print(next(t['public_url'] for t in d['tunnels'] if t['public_url'].startswith('https')))
except Exception: print('')" 2>/dev/null)
    if [ -n "$URL" ]; then
      echo "$URL" > "$DATA/tunnel-url.txt"
      python3 - "$APP/deploy-vercel/vercel.json" "$URL" <<'PY'
import json,sys,pathlib
p=pathlib.Path(sys.argv[1]); vj=json.loads(p.read_text())
for r in vj["rewrites"]:
    if r["source"].startswith("/api"):
        r["destination"]=sys.argv[2]+"/api/:path*"
p.write_text(json.dumps(vj,indent=2)+"\n")
PY
      echo "ngrok stable URL: $URL (vercel.json updated; one push/redeploy, then it stays)"
      break
    fi
  done
  wait $NG_PID
  echo "ngrok exited, restarting in 5s..."; sleep 5
done
