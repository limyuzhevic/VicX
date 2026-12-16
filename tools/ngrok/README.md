# VicX tunnel (ngrok primary + tunnelmole standby)

Primary: ngrok static dev domain via SDK -> local MITM relay -> egress
proxy (direct ngrok TLS is proxy-blocked on this VM). Standby:
tunnelmole kept warm by watchdog (`tools/run_standby_tunnel.sh`, URL in
`data/tunnel-standby-url.txt`).

Honest limits: one VM, one backend process, one Vercel rewrite pointing
at ONE tunnel. If ngrok dies permanently, standby only helps after a
`deploy-vercel/vercel.json` push + Vercel redeploy (needs owner approval
for the GitHub write). Nothing here survives the VM itself dying.

Setup from fresh clone: `tools/ngrok/setup.sh`, put `ngrok_authtoken`
in `data/secrets.json` (Admin settings), watchdog does the rest.
