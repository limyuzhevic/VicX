#!/usr/bin/env python3
"""Mark a verification outbox entry as personally sent by atlas via Muse Mail.
Usage: python3 tools/mark_verification_sent.py <id> [<id>...]"""
import os, sqlite3, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("VICX_DATA_DIR", ROOT / "data"))
if len(sys.argv) < 2:
    sys.exit("usage: mark_verification_sent.py <id> [<id>...]")
c = sqlite3.connect(DATA / "vicx.db")
for raw in sys.argv[1:]:
    cur = c.execute("UPDATE verification_outbox SET status='sent',sent_at=? WHERE id=? AND status='pending_send'",
                    (time.time(), int(raw)))
    print(raw, "marked sent" if cur.rowcount else "not pending (already sent/expired/missing)")
c.commit()
