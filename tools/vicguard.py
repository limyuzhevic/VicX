#!/usr/bin/env python3
"""🛡️ VicGuard daemon — periodic security/integrity checks for VicX.

Started by tools/watchdog.sh (flock single instance). Every
VICGUARD_INTERVAL seconds (default 900 = 15 min) it runs vicguard.py's
checks, applies safe auto-fixes, asks Kilo (free-model fallback chain)
to review the REDACTED status, and writes data/vicguard-status.json
for the Admin card. No secret values ever leave this computer.

Usage:
  python3 tools/vicguard.py           # daemon loop
  python3 tools/vicguard.py --once    # one cycle, print status JSON
  python3 tools/vicguard.py --status  # last status JSON, no checks
"""
import fcntl
import json
import os
import signal
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import vicguard  # noqa: E402

INTERVAL = int(os.environ.get("VICGUARD_INTERVAL", "900"))


def main():
    vicguard.DATA.mkdir(parents=True, exist_ok=True)
    if "--status" in sys.argv:
        print(vicguard.STATUS_FILE.read_text()
              if vicguard.STATUS_FILE.exists()
              else '{"error":"vicguard has not run yet"}')
        return
    guard = vicguard.VicGuard()
    if "--once" in sys.argv:
        print(json.dumps(guard.cycle(), indent=2))
        return
    lock = (vicguard.DATA / "vicguard.lock").open("w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        vicguard.log("vicguard already running (flock held), exiting")
        return
    (vicguard.DATA / "vicguard.pid").write_text(str(os.getpid()))
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    vicguard.log(f"started pid={os.getpid()} interval={INTERVAL}s "
                 f"fixes={'on' if vicguard.FIXES else 'off'} "
                 f"kilo={'on' if guard.kilo else 'off'}")
    while True:
        try:
            guard.cycle()
        except Exception as e:
            vicguard.log(f"❌ cycle error: {type(e).__name__}: {e}")
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
