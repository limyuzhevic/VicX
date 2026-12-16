#!/usr/bin/env python3
"""Real-engine-only state machine: gpu_full/wait -> honest failure +
refund, NO placeholder video; GPU final announced once; legacy preview
never exposed; frontend has no interim/suggestions."""
import json, os, sys, tempfile, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
tmp = tempfile.mkdtemp(prefix="vicx-realonly-")
os.environ["VICX_DATA_DIR"] = tmp
os.environ["VICX_COLAB_GPU_WAIT"] = "2"
sys.path.insert(0, str(ROOT))
import app
app.db(); c = app.db(); now = time.time()
c.execute("INSERT INTO users(id,username,email,pw_hash,status,created_at)"
          " VALUES(1,'u','u@gmail.com','x','approved',?)", (now,))
c.execute("INSERT INTO chats(id,user_id,title,engine,created_at,updated_at)"
          " VALUES(1,1,'t','vic',?,?)", (now, now))
def make_job(jid, status, video=None, colab_status="queued", queued_at=None,
             backend="colab_gpu"):
    c.execute("INSERT INTO render_jobs(id,user_id,chat_id,engine,rule,prompt,"
        "status,stage,backend,backend_message,log,colab_status,"
        "colab_queued_at,video_path,interim_video_path,created_at,updated_at)"
        " VALUES(?,1,1,'vic','','p',?,'s',?,?,'',?,?,?,?,?,?)",
        (jid, status, backend, app.GPU_START_MESSAGE, colab_status,
         queued_at or now, video, video, now, now))
    c.execute("INSERT INTO quota_ledger(user_id,job_id,state,created_at)"
              " VALUES(1,?,'counted',?)", (jid, now)); c.commit()
def job(jid): return dict(c.execute("SELECT * FROM render_jobs WHERE id=?", (jid,)).fetchone())
def msgs(): return [r[0] for r in c.execute("SELECT text FROM messages ORDER BY id")]
preview = Path(tmp)/"preview.mp4"
preview.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"x"*20000)
# 1) gpu_full even with legacy preview on disk -> failed, no video, refund
make_job(1, "interim_ready_gpu_pending", str(preview), "gpu_full")
assert app.fail_gpu_job(1, "Colab GPU full/unavailable") is True
j = job(1); assert j["status"] == "failed" and not j["video_path"], j
assert c.execute("SELECT state FROM quota_ledger WHERE job_id=1").fetchone()[0] == "refunded"
assert any("No video was made" in m for m in msgs())
assert app.fail_gpu_job(1, "again") is False
print("gpu_full: honest failure, refund, no placeholder")
# 2) watcher wait exceeded -> failed
make_job(2, "queued_colab_gpu", None, "queued", queued_at=now-100)
assert app.watch_gpu_job(2) is True
for _ in range(50):
    if job(2)["status"] == "failed": break
    time.sleep(0.2)
assert job(2)["status"] == "failed" and not job(2)["video_path"]
print("watcher: wait exceeded -> honest failure")
# 3) GPU final announced once, real video exposed
make_job(3, "rendering_colab_gpu", None, "rendering")
gpu = Path(tmp)/"colab-output.mp4"; gpu.write_bytes(b"\x00\x00\x00\x18ftypmp42"+b"y"*600000)
assert app.watch_gpu_job(3) is True; time.sleep(0.3)
c.execute("UPDATE render_jobs SET status='done',backend='colab_gpu',"
          "colab_status='operator_done',video_path=?,gpu_final_path=? WHERE id=3",
          (str(gpu), str(gpu))); c.commit()
for _ in range(50):
    if job(3)["colab_status"] == "announced": break
    time.sleep(0.2)
assert sum("GPU render finished" in m for m in msgs()) == 1
pub = app.job_public(c.execute("SELECT * FROM render_jobs WHERE id=3").fetchone())
assert pub["has_video"] and not pub["interim_ready"] and not pub["gpu_pending"], pub
print("watcher: real GPU final announced once + exposed")
# 4) legacy preview job never exposes video
make_job(4, "rendering_colab_gpu", str(preview), "rendering")
pub = app.job_public(c.execute("SELECT * FROM render_jobs WHERE id=4").fetchone())
assert not pub["has_video"] and not pub["interim_ready"] and pub["gpu_pending"], pub
assert str(preview) not in json.dumps(pub)
# done but preview.mp4/backend cpu_fallback also hidden
make_job(5, "done", str(preview), "announced", backend="cpu_fallback")
pub = app.job_public(c.execute("SELECT * FROM render_jobs WHERE id=5").fetchone())
assert not pub["has_video"], pub
print("legacy preview never exposed")
# 5) cancelled respected
make_job(6, "cancelled", str(preview), "cancelled")
assert app.fail_gpu_job(6, "x") is False and job(6)["status"] == "cancelled"
# 6) frontend: no interim/suggestions, video only done
html = (ROOT/"public/index.html").read_text()
assert html == (ROOT/"deploy-vercel/index.html").read_text()
assert "interim" not in html and "suggestion" not in html.lower()
assert "job.status==='done'&&job.has_video" in html
print("frontend real-only OK")
print("ALL REAL-ENGINE-ONLY TESTS PASSED")
