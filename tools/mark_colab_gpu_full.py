#!/usr/bin/env python3
"""Mark a Colab job GPU-full: the CPU-cores interim (already rendered
first) becomes the final; user sees "GPU on queue — using CPU cores".
Usage: python3 tools/mark_colab_gpu_full.py <job_id>"""
import os, sqlite3, sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("VICX_DATA_DIR", ROOT / "data"))
jid = int(sys.argv[1])
c = sqlite3.connect(DATA / "vicx.db"); c.row_factory = sqlite3.Row
job = c.execute("SELECT * FROM render_jobs WHERE id=?", (jid,)).fetchone()
if not job: sys.exit(f"no job {jid}")
if job["status"] not in ("queued_colab_gpu", "interim_ready_gpu_pending", "rendering_colab_gpu"):
    sys.exit(f"job {jid} is {job['status']}, not waiting on Colab GPU")
msg = "GPU on queue — using CPU cores"
c.execute("""UPDATE render_jobs SET colab_status='gpu_full', backend_message=?,
             stage=?, log=log||?, updated_at=? WHERE id=?""",
          (msg, msg + " (Colab GPU full/unavailable — rendering on CPU cores instead)",
           "Operator reported Colab GPU full/unavailable. " + msg + "\n", time.time(), jid))

def _act(job, title, detail, status="done"):
    try:
        c.execute("""CREATE TABLE IF NOT EXISTS ai_activity(id INTEGER PRIMARY KEY,
          chat_id INTEGER, user_id INTEGER, run_id TEXT, job_id INTEGER,
          kind TEXT, status TEXT, title TEXT, detail TEXT, created_at REAL)""")
        c.execute("INSERT INTO ai_activity(chat_id,user_id,run_id,job_id,kind,status,title,detail,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                  (job["chat_id"], job["user_id"], f"job-{jid}", jid, "command", status, title, detail, time.time()))
    except Exception: pass
_act(job, "GPU on queue — using CPU cores", "Colab GPU full/unavailable — CPU-cores fallback", "error")
c.commit()
print(f"job {jid} marked gpu_full — CPU-cores interim becomes the final; user sees: {msg}")
