# VicX tunnel (ngrok only)

Primary and only tunnel: ngrok static dev domain via SDK -> local MITM
relay -> egress proxy (direct ngrok TLS is proxy-blocked on this VM).
Same address every restart; watchdog/minibot restart ngrok in place.

Tunnelmole standby/fallback was DISABLED 2026-12-17 by owner choice:
its URL changed every restart and each new domain triggered an
approval card, and it could not auto-switch the live site anyway
(Vercel rewrite points at one tunnel). Emergency opt-in only:
`VICX_TUNNELMOLE_FALLBACK=1` re-enables the old fallback scripts.

Honest limits: one VM, one backend process, one ngrok tunnel.
Nothing here survives the VM itself dying; keepalive reinstalls the
systemd services after a wipe.

Setup from fresh clone: `tools/ngrok/setup.sh`, put `ngrok_authtoken`
in `data/secrets.json` (Admin settings), watchdog does the rest.
