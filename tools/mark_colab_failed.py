#!/usr/bin/env python3
"""Operator: notebook/render FAILED (GPU was available — do NOT use
gpu_full for this). Job -> failed honestly, quota refunded, no video,
user sees Retry. Usage: mark_colab_failed.py <job_id> "<reason>" """
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import app
if len(sys.argv) < 3:
    print(__doc__); raise SystemExit(2)
ok = app.fail_gpu_job(int(sys.argv[1]), sys.argv[2])
print("failed honestly, refunded, Retry shown" if ok else
      "not in a pending state (done/cancelled/already failed) — left alone")
