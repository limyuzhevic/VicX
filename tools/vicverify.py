#!/usr/bin/env python3
"""✅ VicVerify daemon — sweeps applications the instant check missed.

The upload endpoint already runs VicVerify in a thread; this daemon is
the safety net (backend restart mid-check, thread died, auto-check
re-enabled): every VICVERIFY_INTERVAL seconds (default 20) it finds
pending applications still queued/unchecked and runs the same
app.run_proof_autocheck pipeline. Atomic claim in app.py prevents
double-checks. Heartbeat: data/vicverify-status.json (Admin card +
MiniBot/VicGuard read it). Supervised by systemd
(vicx-vicverify.service, PID 1) + watchdog ensure_vicverify.

Usage:
  python3 tools/vicverify.py           # daemon loop (flock single)
  python3 tools/vicverify.py --once    # one sweep, print status JSON
  python3 tools/vicverify.py --status  # last status JSON, no checks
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
INTERVAL = int(os.environ.get("VICVERIFY_INTERVAL", "20"))


def sweep():
    import app
    import features
    import vicverify
    c = app.db()
    vicverify.ensure_schema(c)
    # stale claims (checker died mid-check) go back to queued
    c.execute("UPDATE applications SET verify_state='queued' "
              "WHERE status='pending' AND verify_state='checking' "
              "AND COALESCE(verify_checked_at,0)<?", (time.time() - 180,))
    c.commit()
    queued = [r["id"] for r in c.execute(
        "SELECT id FROM applications WHERE status='pending' AND "
        "(verify_state IS NULL OR verify_state='queued') ORDER BY id")]
    c.close()
    done = []
    if features.proof_auto_check_enabled():
        for app_id in queued:
            done.append({"application_id": app_id,
                         "result": app.run_proof_autocheck(app_id)})
    status = vicverify.write_status(
        {"pending_queued": len(queued) - len(done),
         "swept": done[-10:]})
    if done:
        vicverify.log(f"swept {len(done)} queued application(s): {done}")
    return status


def main():
    import vicverify
    vicverify.DATA.mkdir(parents=True, exist_ok=True)
    if "--status" in sys.argv:
        print(vicverify.STATUS_FILE.read_text()
              if vicverify.STATUS_FILE.exists()
              else '{"error":"vicverify has not run yet"}')
        return
    if "--once" in sys.argv:
        print(json.dumps(sweep(), indent=2))
        return
    lock = (vicverify.DATA / "vicverify.lock").open("w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        vicverify.log("vicverify already running (flock held), exiting")
        return
    (vicverify.DATA / "vicverify.pid").write_text(str(os.getpid()))
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    vicverify.log(f"✅ VicVerify daemon started pid={os.getpid()} "
                  f"interval={INTERVAL}s")
    vicverify.write_status({"pending_queued": 0})
    while True:
        try:
            sweep()
        except Exception as e:
            vicverify.log(f"❌ sweep error: {type(e).__name__}: {e}")
            vicverify.write_status({"all_ok": False,
                                    "error": type(e).__name__})
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
