# VicX systemd supervision

VicX backend/tunnel/MiniBot/VicGuard are supervised by **system**
systemd units parented to PID 1 — NOT by agent/cron sessions.
Processes spawned from an agent or cron session are killed when that
session ends, even with `setsid`/`nohup` (root cause of the VicX and
VicMod bot deaths on 2026-12-16/17).

Units (sources kept here durably; installed copies live in
`/etc/systemd/system/`, which a VM replacement/reboot may wipe):

- `vicx-watchdog.service` — `tools/watchdog.sh`: backend + ngrok
  ngrok tunnel + VicGuard supervision (tunnelmole standby disabled), ensures MiniBot and
  the VicMod bot via systemd. `Restart=always`, `KillMode=process`
  (children survive a watchdog restart; flocks prevent duplicates).
- `vicx-minibot.service` — `tools/minibot.py`: checks/fixes, restarts
  the watchdog and Discord bot via systemd (mutual supervision).
- `vicx-vicverify.service` — `tools/vicverify.py`: VicVerify automated
  account/subscription verification bot daemon (sweeps queued proof
  applications, heartbeat `data/vicverify-status.json`).
- `vicmod-bot.service` — Discord bot; source in
  `~/workspace/vicx-discord-bot/`, untouched by these units.

Proxy env in the units is the unauthenticated egress proxy
(`hatch-egress-proxy:3128`, verified incl. ngrok CONNECT). No secrets
in units; keys stay in `data/secrets.json` (0600).

## Reinstall (after VM replacement wipes /etc)

```bash
tools/install_services.sh
# or manually:
cp tools/systemd/vicx-watchdog.service tools/systemd/vicx-minibot.service tools/systemd/vicx-vicverify.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now vicx-watchdog.service vicx-minibot.service vicx-vicverify.service
```

Watchdog and MiniBot also self-heal: each reinstalls the other's unit
from here and `systemctl start`s it if the other is down and /etc was
wiped. But if *both* units are gone (fresh VM), nothing runs until
`tools/install_services.sh` is run once by hand/agent.

Check: `systemctl status vicx-watchdog vicx-minibot vicx-vicverify`,
`curl https://vicx-pi.vercel.app/api/health`.
