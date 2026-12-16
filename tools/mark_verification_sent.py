#!/usr/bin/env python3
"""Mark a claimed verification outbox entry as personally sent by atlas
via Muse Mail. Atomic: only a pending_send/sending entry transitions,
so marking twice (or two senders) can never double-send.
Usage: python3 tools/mark_verification_sent.py <id> [<id>...]"""
import os, sqlite3, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("VICX_DATA_DIR", ROOT / "data"))
if len(sys.argv) < 2:
    sys.exit("usage: mark_verification_sent.py <id> [<id>...]")
c = sqlite3.connect(DATA / "vicx.db")
c.execute("BEGIN IMMEDIATE")
for raw in sys.argv[1:]:
    cur = c.execute("UPDATE verification_outbox SET status='sent',sent_at=?,code='' "
                    "WHERE id=? AND status IN ('pending_send','sending')",
                    (time.time(), int(raw)))
    print(raw, "marked sent" if cur.rowcount else "not pending (already sent/superseded/expired/missing)")
c.commit()
