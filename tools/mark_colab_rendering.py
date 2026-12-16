#!/usr/bin/env python3
"""Mark a Colab job as rendering on GPU (operator started the notebook).
Usage: python3 tools/mark_colab_rendering.py <job_id>"""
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
c.execute("""UPDATE render_jobs SET status='rendering_colab_gpu', colab_status='rendering',
             backend='colab_gpu', backend_message='Rendering on Colab GPU',
             stage='Rendering on Colab GPU (T4, Cycles GPU) — installing the real Vic Engine in Colab; no video until the real render finishes', updated_at=? WHERE id=?""",
          (time.time(), jid))

def _act(job, title, detail, status="done"):
    try:
        c.execute("""CREATE TABLE IF NOT EXISTS ai_activity(id INTEGER PRIMARY KEY,
          chat_id INTEGER, user_id INTEGER, run_id TEXT, job_id INTEGER,
          kind TEXT, status TEXT, title TEXT, detail TEXT, created_at REAL)""")
        c.execute("INSERT INTO ai_activity(chat_id,user_id,run_id,job_id,kind,status,title,detail,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                  (job["chat_id"], job["user_id"], f"job-{jid}", jid, "command", status, title, detail, time.time()))
    except Exception: pass
_act(job, "Rendering on Colab GPU", "T4 · Cycles GPU · operator running notebook", "running")
c.commit()
print(f"job {jid} rendering on Colab GPU")
