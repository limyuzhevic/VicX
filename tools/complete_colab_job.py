#!/usr/bin/env python3
"""Complete a Colab job with the retrieved out.mp4.
Usage: python3 tools/complete_colab_job.py <job_id> <path-to-out.mp4>
Copies the video into data/jobs/<id>/colab-output.mp4, marks the job done
(backend=colab_gpu); the app worker then posts the chat message and the
video shows below the chat with Download / Save to Pictures."""
import hashlib, os, shutil, sqlite3, sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("VICX_DATA_DIR", ROOT / "data"))
jid, src = int(sys.argv[1]), Path(sys.argv[2])
if not src.exists() or src.stat().st_size < 500000:
    sys.exit(f"output mp4 missing or too small for a real HD render: {src}")
if src.name == "preview.mp4":
    sys.exit("preview.mp4 is a placeholder name — not a real engine render")
if src.read_bytes()[:12][4:8] != b"ftyp":
    sys.exit(f"not an mp4 (no ftyp box): {src}")
c = sqlite3.connect(DATA / "vicx.db"); c.row_factory = sqlite3.Row
job = c.execute("SELECT * FROM render_jobs WHERE id=?", (jid,)).fetchone()
if not job: sys.exit(f"no job {jid}")
late_gpu = False  # no CPU-fallback finals exist anymore
if job["status"] not in ("queued_colab_gpu", "interim_ready_gpu_pending",
                         "rendering_colab_gpu") and not late_gpu:
    sys.exit(f"job {jid} is {job['status']}, not waiting on Colab GPU")
# Real-render guard: GPU final must not match any old placeholder file
def _sha(path):
    h=hashlib.sha256()
    with open(path,"rb") as f:
        for b in iter(lambda:f.read(1<<20),b""): h.update(b)
    return h.hexdigest()
for _col in ("interim_video_path","video_path"):
    _old = job[_col] if _col in job.keys() else None
    if _old and Path(_old).exists() and _sha(_old)==_sha(src):
        sys.exit("GPU final is identical to an old placeholder — not a real render")
jdir = DATA / "jobs" / str(jid); jdir.mkdir(parents=True, exist_ok=True)
dest = jdir / "colab-output.mp4"
shutil.copyfile(src, dest)
stage = (f"Rendered on Colab GPU with the real Vic Engine. "
         f"Video below the chat ({dest.stat().st_size} bytes) "
         "— play, download, or save it.")
cols=[r[1] for r in c.execute("PRAGMA table_info(render_jobs)")]
for col in ("interim_video_path","gpu_final_path"):
    if col not in cols: c.execute(f"ALTER TABLE render_jobs ADD COLUMN {col} TEXT")
c.execute("""UPDATE render_jobs SET status='done', stage=?, backend='colab_gpu',
             backend_message='Rendered on Colab GPU', colab_status='operator_done',
             video_path=?, output_path=?, gpu_final_path=?, log=log||?, updated_at=? WHERE id=?""",
          (stage, str(dest), str(dest), str(dest),
           f"Operator retrieved Colab output {src} -> {dest} ({dest.stat().st_size} bytes)\n",
           time.time(), jid))

def _act(job, title, detail, status="done"):
    try:
        c.execute("""CREATE TABLE IF NOT EXISTS ai_activity(id INTEGER PRIMARY KEY,
          chat_id INTEGER, user_id INTEGER, run_id TEXT, job_id INTEGER,
          kind TEXT, status TEXT, title TEXT, detail TEXT, created_at REAL)""")
        c.execute("INSERT INTO ai_activity(chat_id,user_id,run_id,job_id,kind,status,title,detail,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                  (job["chat_id"], job["user_id"], f"job-{jid}", jid, "command", status, title, detail, time.time()))
    except Exception: pass
_act(job, "🎬 RenderBot: render done", "Colab GPU render finished", "done")
_act(job, "✅ CheckBot: video verified",
     f"mp4 ftyp ok · {dest.stat().st_size} bytes — video below the chat", "done")
_act(job, "Video ready 🎬", "Rendered on Colab GPU — video below the chat", "done")
if late_gpu:
    try:
        c.execute("INSERT INTO messages(chat_id,role,text,created_at) "
                  "VALUES(?,?,?,?)",
                  (job["chat_id"], "assistant",
                   f"Job #{jid}: GPU render finished ✅ The real "
                   "Vic Engine video is below — play, download, "
                   "or save it.", time.time()))
    except Exception: pass
c.commit()
print(f"job {jid} done via Colab GPU: {dest} ({dest.stat().st_size} bytes)")
