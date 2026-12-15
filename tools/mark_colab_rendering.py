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
if job["status"] not in ("queued_colab_gpu", "rendering_colab_gpu"):
    sys.exit(f"job {jid} is {job['status']}, not waiting on Colab GPU")
c.execute("""UPDATE render_jobs SET status='rendering_colab_gpu', colab_status='rendering',
             backend='colab_gpu', backend_message='Rendering on Colab GPU',
             stage='Rendering on Colab GPU (T4, Cycles GPU)', updated_at=? WHERE id=?""",
          (time.time(), jid))
c.commit()
print(f"job {jid} rendering on Colab GPU")
