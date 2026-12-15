#!/usr/bin/env python3
"""List VicX verification codes waiting for atlas to personally email
from vicx@muse.ai via Muse Mail. Usage:
  python3 tools/check_verification_outbox.py [--all]
Prints pending entries as JSON (id, username, email, code, expires_at,
email_subject, email_text). Send each with Muse Mail, then run
tools/mark_verification_sent.py <id>. Codes expire 15 min after signup;
expired pending entries are marked expired and not listed."""
import json, os, sqlite3, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("VICX_DATA_DIR", ROOT / "data"))
c = sqlite3.connect(DATA / "vicx.db"); c.row_factory = sqlite3.Row
now = time.time()
c.execute("UPDATE verification_outbox SET status='expired' WHERE status='pending_send' AND expires_at<?", (now,))
c.commit()
where = "" if "--all" in sys.argv else "WHERE status='pending_send'"
rows = [dict(r) for r in c.execute(f"SELECT * FROM verification_outbox {where} ORDER BY id")]
for r in rows:
    r["from"] = "vicx@muse.ai"
    r["email_subject"] = "Your VicX verification code"
    r["email_text"] = (f"Hi {r['username']}, your VicX verification code is {r['code']}. "
                       "It expires in 15 minutes. Enter it on VicX, then upload your "
                       "subscription-proof picture — the owner personally approves every account. — atlas")
    r["expires_in_sec"] = max(0, int(r["expires_at"] - now))
print(json.dumps(rows, indent=2))
