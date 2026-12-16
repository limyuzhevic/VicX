#!/usr/bin/env python3
"""CPU-first / GPU-continue state machine (unit level, temp DB):
interim_ready_gpu_pending -> GPU final replaces interim;
gpu_full / wait-exceeded -> CPU interim becomes final;
no interim + gpu_full -> failed + quota refunded; cancel respected."""
import json, os, sqlite3, sys, tempfile, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
tmp = tempfile.mkdtemp(prefix="vicx-cpufirst-")
os.environ["VICX_DATA_DIR"] = tmp
os.environ["VICX_COLAB_GPU_WAIT"] = "2"
sys.path.insert(0, str(ROOT))
import app

app.db()  # create schema + migrations (interim/gpu_final columns)
c = app.db()
cols = [r[1] for r in c.execute("PRAGMA table_info(render_jobs)")]
assert "interim_video_path" in cols and "gpu_final_path" in cols, cols
now = time.time()
c.execute("INSERT INTO users(id,username,email,pw_hash,status,"
          "created_at) VALUES(1,'u','u@gmail.com','x','approved',?)", (now,))
c.execute("INSERT INTO chats(id,user_id,title,engine,created_at,updated_at)"
          " VALUES(1,1,'t','vic',?,?)", (now, now))

def make_job(jid, status, interim=None, colab_status="queued",
             queued_at=None):
    c.execute(
        "INSERT INTO render_jobs(id,user_id,chat_id,engine,rule,prompt,"
        "status,stage,backend,backend_message,log,colab_status,"
        "colab_queued_at,video_path,interim_video_path,created_at,"
        "updated_at) VALUES(?,1,1,'vic','','p',?,'s','colab_gpu',?,'',"
        "?,?,?,?,?,?)",
        (jid, status, app.CPU_FIRST_MESSAGE, colab_status,
         queued_at or now, interim, interim, now, now))
    c.execute("INSERT INTO quota_ledger(user_id,job_id,state,created_at) "
              "VALUES(1,?,'counted',?)", (jid, now))
    c.commit()

def job(jid):
    return dict(c.execute("SELECT * FROM render_jobs WHERE id=?",
                          (jid,)).fetchone())

def msgs():
    return [r[0] for r in c.execute(
        "SELECT text FROM messages ORDER BY id")]

interim = Path(tmp) / "preview.mp4"
interim.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"x" * 20000)

# 1) gpu_full with interim -> CPU interim becomes final (done)
make_job(1, "interim_ready_gpu_pending", str(interim), "gpu_full")
assert app.finalize_cpu_job(1, "Colab GPU full/unavailable") is True
j = job(1)
assert j["status"] == "done" and j["backend"] == "cpu_fallback", j
assert j["backend_message"] == "GPU on queue — using CPU cores", j
assert j["video_path"] == str(interim)
assert any("CPU-cores video below is the final" in m for m in msgs())
# idempotent: second finalize is a no-op
assert app.finalize_cpu_job(1, "again") is False
print("gpu_full: CPU interim became final, idempotent")

# 2) watcher: wait exceeded -> CPU final
make_job(2, "interim_ready_gpu_pending", str(interim), "queued",
         queued_at=now - 100)
assert app.watch_gpu_job(2) is True
for _ in range(50):
    if job(2)["status"] == "done": break
    time.sleep(0.2)
assert job(2)["status"] == "done" and job(2)["backend"] == "cpu_fallback"
print("watcher: GPU wait exceeded -> CPU final")

# 3) watcher: GPU final replaces interim + announced once
make_job(3, "interim_ready_gpu_pending", str(interim), "queued")
gpu = Path(tmp) / "colab-output.mp4"
gpu.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"y" * 30000)
assert app.watch_gpu_job(3) is True
time.sleep(0.3)
c.execute("UPDATE render_jobs SET status='done',backend='colab_gpu',"
          "colab_status='operator_done',video_path=?,gpu_final_path=? "
          "WHERE id=3", (str(gpu), str(gpu))); c.commit()
for _ in range(50):
    if job(3)["colab_status"] == "announced": break
    time.sleep(0.2)
j = job(3)
assert j["video_path"] == str(gpu) and j["interim_video_path"] == str(interim)
assert sum("GPU final replaced" in m for m in msgs()) == 1
print("watcher: GPU final replaced interim, announced once")

# 4) no interim + gpu_full -> failed + quota refunded
make_job(4, "queued_colab_gpu", None, "gpu_full")
assert app.finalize_cpu_job(4, "Colab GPU full/unavailable") is True
assert job(4)["status"] == "failed"
q = c.execute("SELECT state FROM quota_ledger WHERE job_id=4").fetchone()[0]
assert q == "refunded", q
print("no interim + gpu_full: failed, quota refunded")

# 5) cancelled job never finalized/overwritten
make_job(5, "cancelled", str(interim), "cancelled")
assert app.finalize_cpu_job(5, "x") is False
assert job(5)["status"] == "cancelled"
print("cancelled respected")

# 6) job_public: interim flags, no server paths
make_job(6, "interim_ready_gpu_pending", str(interim), "queued")
pub = app.job_public(c.execute("SELECT * FROM render_jobs WHERE id=6")
                     .fetchone())
assert pub["has_video"] and pub["interim_ready"] and pub["gpu_pending"]
assert "interim_video_path" not in pub and "gpu_final_path" not in pub
assert str(interim) not in json.dumps(pub)
print("job_public interim flags, paths hidden")

# 7) frontend: interim video card + polling, both copies
pub_html = (ROOT / "public/index.html").read_text()
assert pub_html == (ROOT / "deploy-vercel/index.html").read_text()
assert "interim_ready_gpu_pending" in pub_html and "job.interim_ready" in pub_html
assert "CPU video ready" in pub_html
print("frontend interim markers OK")
print("ALL CPU-FIRST/GPU TESTS PASSED")
