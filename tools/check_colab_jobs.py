#!/usr/bin/env python3
"""List VicX render jobs waiting for Muse's Colab operator loop.

Usage: python3 tools/check_colab_jobs.py [--all]
Prints JSON. For each pending job Muse should:
 1. Open Colab (limyuzhevic@gmail.com), GPU/T4 runtime.
 2. Upload/run the job notebook (colab_notebook_path), Run all.
 3. If no GPU / GPU full / queue too long:
      python3 tools/mark_colab_gpu_full.py <id>
    (CPU interim already rendered first becomes the final; user sees "GPU on queue — using CPU cores")
 4. When rendering starts (optional):
      python3 tools/mark_colab_rendering.py <id>
 5. On VICX_JOB_DONE, retrieve out.mp4 (browser download / Drive) and:
      python3 tools/complete_colab_job.py <id> <path-to-out.mp4>
"""
import json, os, sqlite3, sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("VICX_DATA_DIR", ROOT / "data"))
c = sqlite3.connect(DATA / "vicx.db"); c.row_factory = sqlite3.Row
where = "" if "--all" in sys.argv else \
    "WHERE status IN ('queued_colab_gpu','interim_ready_gpu_pending','rendering_colab_gpu')"
rows = []
for r in c.execute(f"""SELECT id,user_id,chat_id,engine,rule,prompt,status,stage,
        backend,backend_message,colab_notebook_path,colab_status,colab_queued_at,created_at
        FROM render_jobs {where} ORDER BY id"""):
    d = dict(r)
    d["waiting_sec"] = int(time.time() - float(d["colab_queued_at"] or d["created_at"]))
    d["gpu_wait_limit_sec"] = int(os.environ.get("VICX_COLAB_GPU_WAIT", "600"))
    d["queue_ahead"] = sum(1 for r2 in rows if r2["id"] < d["id"])
    d["start_immediately"] = d["queue_ahead"] == 0 and d["status"] != "rendering_colab_gpu"
    rows.append(d)
print(json.dumps(rows, indent=2))
