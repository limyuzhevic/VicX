#!/usr/bin/env python3
"""Chat deleted => notebooks/jobs/videos deleted, queued cancelled,
Kaggle kernel delete attempted, Colab Drive deletion queued for operator."""
import http.cookiejar, json, os, shutil, sqlite3, subprocess, sys
import tempfile, time, urllib.request, urllib.error
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
tmp = tempfile.mkdtemp(prefix="vicx-chatdel-")
env = {**os.environ, "VICX_DATA_DIR": tmp, "VICX_PORT": "8885",
       "VICX_KAGGLE_RENDER": "0", "VICX_AI": "0",
       "VICX_SEED_OWNER_PASSWORD": "owner-test-pw-123"}
proc = subprocess.Popen([sys.executable, str(ROOT / "app.py")], env=env,
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
def opener():
    return urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
def call(op, path, data=None):
    req = urllib.request.Request("http://127.0.0.1:8885" + path,
        data=json.dumps(data).encode() if data is not None else None,
        headers={"Content-Type": "application/json", "X-VicX-Client": "1"})
    try:
        with op.open(req, timeout=30) as r: return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")
try:
    vic = opener()
    for _ in range(50):
        try:
            s, d = call(vic, "/api/health"); assert d["ok"]; break
        except Exception: time.sleep(0.2)
    s, d = call(vic, "/api/login", {"identifier": "vic", "password": "owner-test-pw-123"})
    assert s == 200, d
    s, d = call(vic, "/api/chats", {"engine": "vic"}); chat = d["chat_id"]
    s, d = call(vic, "/api/chats", {"engine": "vic"}); keep = d["chat_id"]
    db = sqlite3.connect(Path(tmp, "vicx.db")); db.row_factory = sqlite3.Row
    uid = db.execute("SELECT id FROM users WHERE username='vic'").fetchone()[0]
    # fake queued Colab job + done job with video + kaggle job in the chat
    job_ids = []
    for status, slug in (("queued_colab_gpu", None), ("done", None),
                         ("rendering_colab_gpu", "someowner/vicx-job-x")):
        cur = db.execute(
            "INSERT INTO render_jobs(user_id,chat_id,engine,prompt,status,stage,log,"
            "created_at,updated_at,kaggle_slug) VALUES(?,?,'vic','p',?,'s','',?,?,?)",
            (uid, chat, status, time.time(), time.time(), slug))
        jid = cur.lastrowid; job_ids.append(jid)
        jd = Path(tmp, "jobs", str(jid)); jd.mkdir(parents=True)
        nb = jd / f"vicx-job-{jid}.ipynb"; nb.write_text("{}")
        vid = jd / "out.mp4"; vid.write_bytes(b"fake")
        db.execute("UPDATE render_jobs SET colab_notebook_path=?,video_path=? WHERE id=?",
                   (str(nb), str(vid), jid))
    db.commit()
    s, d = call(vic, f"/api/chats/{chat}/delete", {})
    assert s == 200 and d["ok"], d
    cl = d["cleanup"]
    assert cl["jobs_cancelled"] == 2 and cl["jobs_removed"] == 3, cl
    assert cl["colab_drive_deletions_queued"] == 3, cl
    for jid in job_ids:
        assert not Path(tmp, "jobs", str(jid)).exists(), jid
    assert db.execute("SELECT COUNT(*) FROM render_jobs WHERE chat_id=?", (chat,)).fetchone()[0] == 0
    assert db.execute("SELECT COUNT(*) FROM chats WHERE id=?", (chat,)).fetchone()[0] == 0
    assert db.execute("SELECT COUNT(*) FROM chats WHERE id=?", (keep,)).fetchone()[0] == 1
    dels = [dict(r) for r in db.execute("SELECT * FROM notebook_deletions ORDER BY id")]
    assert len([x for x in dels if x["kind"] == "colab_drive"
                and x["status"] == "pending_operator"]) == 3, dels
    assert len([x for x in dels if x["kind"] == "kaggle"]) == 1, dels  # attempted, recorded
    print("chat delete: notebooks/jobs/videos gone, queued cancelled, "
          "kaggle attempted, colab drive queued OK", cl)
    html = (ROOT / "public/index.html").read_text()
    assert "render notebooks, queued jobs and videos will also be deleted" in html
    print("UI confirm mentions notebook/job/video deletion OK")
    print("ALL CHAT DELETE TESTS PASSED")
finally:
    proc.terminate()
    shutil.rmtree(tmp, ignore_errors=True)
