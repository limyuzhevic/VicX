#!/usr/bin/env python3
"""Claim VicX verification codes waiting for atlas to personally email
from vicx@muse.ai via Muse Mail. Usage:
  python3 tools/check_verification_outbox.py [--all]

Anti-duplicate: only the LATEST pending code per email is claimable
(older ones are marked superseded), and claiming is atomic
(pending_send -> sending in one conditional UPDATE), so two sender
runs can never email the same code twice. Send each claimed entry
with Muse Mail, then run tools/mark_verification_sent.py <id>.
A claim older than 10 minutes is released back to pending_send.
Codes expire 30 min after signup. --all lists without claiming."""
import json, os, sqlite3, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("VICX_DATA_DIR", ROOT / "data"))
c = sqlite3.connect(DATA / "vicx.db"); c.row_factory = sqlite3.Row
# migrate columns if backend has not restarted yet
cols = [r[1] for r in c.execute("PRAGMA table_info(verification_outbox)")]
for col, typ in (("ip_hash", "TEXT"), ("claimed_at", "REAL")):
    if col not in cols:
        c.execute(f"ALTER TABLE verification_outbox ADD COLUMN {col} {typ}")
now = time.time()
c.execute("BEGIN IMMEDIATE")
c.execute("UPDATE verification_outbox SET status='expired',code='' WHERE status IN ('pending_send','sending') AND expires_at<?", (now,))
c.execute("UPDATE verification_outbox SET status='pending_send',claimed_at=NULL "
          "WHERE status='sending' AND claimed_at<?", (now - 600,))
c.execute("""UPDATE verification_outbox SET status='superseded',code=''
  WHERE status IN ('pending_send','sending') AND id NOT IN
    (SELECT MAX(id) FROM verification_outbox
      WHERE status IN ('pending_send','sending') GROUP BY lower(email))""")
if "--all" in sys.argv:
    rows = [dict(r) for r in c.execute("SELECT * FROM verification_outbox ORDER BY id")]
    c.commit()
else:
    ids = [r["id"] for r in c.execute(
        "SELECT id FROM verification_outbox WHERE status='pending_send' ORDER BY id")]
    rows = []
    for i in ids:
        cur = c.execute("UPDATE verification_outbox SET status='sending',claimed_at=? "
                        "WHERE id=? AND status='pending_send'", (now, i))
        if cur.rowcount:
            rows.append(dict(c.execute("SELECT * FROM verification_outbox WHERE id=?", (i,)).fetchone()))
    c.commit()
for r in rows:
    r.pop("ip_hash", None)
    r["from"] = "vicx@muse.ai"
    r["email_subject"] = "Your VicX verification code"
    r["email_text"] = (f"Hi {r['username']}, your VicX verification code is {r['code']}. "
                       "It expires in 30 minutes. Enter it on VicX, then upload your "
                       "subscription-proof picture \u2014 the owner personally approves every account. \u2014 atlas")
    r["expires_in_sec"] = max(0, int(r["expires_at"] - now))
print(json.dumps(rows, indent=2))
