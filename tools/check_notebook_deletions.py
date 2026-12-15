#!/usr/bin/env python3
"""Notebook deletions queued by chat deletion, for the operator loop.
Colab has no API: delete the named notebook from Colab/Drive, then
  python3 tools/check_notebook_deletions.py --done <id>
"""
import json, os, sqlite3, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("VICX_DATA_DIR", ROOT / "data"))
c = sqlite3.connect(DATA / "vicx.db"); c.row_factory = sqlite3.Row
if "--done" in sys.argv:
    c.execute("UPDATE notebook_deletions SET status='done' WHERE id=?",
              (sys.argv[sys.argv.index("--done") + 1],)); c.commit()
    print("marked done"); raise SystemExit
rows = [dict(r) for r in c.execute(
    "SELECT * FROM notebook_deletions WHERE status='pending_operator' ORDER BY id")]
print(json.dumps(rows, indent=2))
