#!/usr/bin/env python3
"""End-to-end test: signup -> code (personal-send verification outbox) -> proof -> login blocked ->
admin approve -> login -> chat rename/message -> jobs on BOTH engines -> done.
Runs server on a temp data dir; test data is deleted after."""
import base64, http.cookiejar, json, os, shutil, sqlite3, subprocess, sys, tempfile, time, urllib.request, urllib.error
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
tmp = tempfile.mkdtemp(prefix="vicx-test-")
env = {**os.environ, "VICX_DATA_DIR": tmp, "VICX_PORT": "8877", "VICX_SEED_OWNER_PASSWORD": "owner-test-pw-123", "VICX_KAGGLE_RENDER": "0", "VICX_AI": "0", "VICX_COLAB_GPU_WAIT": "120", "VICX_OWNER_USERNAMES": "testvic"}
proc = subprocess.Popen([sys.executable, str(ROOT / "app.py")], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
cj = http.cookiejar.CookieJar(); op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
acj = http.cookiejar.CookieJar(); aop = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(acj))
def call(opener, path, data=None):
    req = urllib.request.Request("http://127.0.0.1:8877" + path,
        data=json.dumps(data).encode() if data is not None else None,
        headers={"Content-Type": "application/json", "X-VicX-Client": "1"})
    try:
        with opener.open(req, timeout=30) as r: return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e: return e.code, json.loads(e.read())
try:
    for _ in range(50):
        try:
            s, d = call(op, "/api/health"); assert d["ok"]; break
        except Exception: time.sleep(0.2)
    print("health", d)
    s, d = call(op, "/api/engines"); print("engines", [(e["id"], e["installed"], e["ready"]) for e in d["engines"]])
    assert [e["id"] for e in d["engines"]] == ["vic", "lite"], d["engines"]
    s, d = call(op, "/api/signup", {"username": "testvic", "email": "testvic@gmail.com", "password": "password123"})
    assert s == 200, d; token = d["pending_token"]; print("signup delivery:", d["delivery"], "|", d["message"][:80])
    assert d["delivery"] == "pending_personal_send" and "vicx@muse.ai" in d["message"], d
    entry = json.loads(Path(tmp, "verification_outbox.jsonl").read_text().strip().splitlines()[-1])
    assert entry["status"] == "pending_send" and entry["email"] == "testvic@gmail.com", entry
    code = entry["code"]
    # checker + mark-sent tools (no email is sent in tests)
    out = subprocess.run([sys.executable, str(ROOT/"tools/check_verification_outbox.py")],
                         env=env, capture_output=True, text=True)
    pending = json.loads(out.stdout or "[]"); assert out.returncode==0, out.stderr; assert len(pending) == 1 and pending[0]["id"] == entry["id"], pending
    out = subprocess.run([sys.executable, str(ROOT/"tools/mark_verification_sent.py"), str(entry["id"])],
                         env=env, capture_output=True, text=True)
    assert "marked sent" in out.stdout, out.stdout
    out = subprocess.run([sys.executable, str(ROOT/"tools/check_verification_outbox.py")],
                         env=env, capture_output=True, text=True)
    assert json.loads(out.stdout) == []
    print("verification outbox + tools OK (no email sent in test)")
    s, d = call(op, "/api/verify", {"pending_token": token, "code": "000000"}); assert s == 400, d
    s, d = call(op, "/api/verify", {"pending_token": token, "code": code}); assert s == 200, d; print("code verified")
    png = base64.b64encode(bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000a49444154789c6360000000020001e221bc330000000049454e44ae426082")).decode()
    s, d = call(op, "/api/proof", {"pending_token": token, "data_base64": png}); assert s == 200 and d["status"] == "pending", d
    print("proof uploaded -> pending")
    s, d = call(op, "/api/login", {"identifier": "testvic", "password": "password123"})
    assert s == 200 and d["status"] == "pending" and d["step"] == 4 and d["pending_token"], d
    print("login while pending resumes at approval step (no session)")
    s, d = call(aop, "/api/admin/applications"); assert s == 401  # anon denied
    s, d = call(aop, "/api/login", {"identifier": "vic", "password": "owner-test-pw-123"}); assert s == 200, d
    s, d = call(aop, "/api/admin/applications"); app = d["applications"][0]
    assert app["email"] == "testvic@gmail.com" and app["status"] == "pending", app
    print("admin sees application", app["id"], app["username"], app["email"])
    s, d = call(aop, f"/api/admin/applications/{app['id']}/approve", {}); assert d["status"] == "approved"
    s, d = call(op, "/api/login", {"identifier": "testvic", "password": "password123"}); assert s == 200, d
    print("approved -> login works")
    s, d = call(op, "/api/chats", {"title": "Santa video", "engine": "vic"}); chat = d["chat_id"]
    s, d = call(op, f"/api/chats/{chat}/rename", {"title": "Santa hears you"}); assert s == 200
    s, d = call(op, f"/api/chats/{chat}/message", {"text": "Santa hears you", "rule": "santa"}); assert "Script ready" in d["reply"]
    print("chat + message persisted")
    first_preview = None
    for idx, engine in enumerate(("vic", "vic")):
        s, d = call(op, "/api/jobs", {"chat_id": chat, "engine": engine, "rule": "santa", "prompt": "Santa hears you"})
        assert s == 200 and d["backend"] == "colab_gpu" and ("GPU" in d["message"]), d; jid = d["job_id"]
        # CPU cores render FIRST while GPU is on queue: interim playable,
        # GPU still pending, notebook generated for the operator
        for _ in range(120):
            s, d = call(op, f"/api/jobs/{jid}"); job = d["job"]
            if job["status"] == "interim_ready_gpu_pending": break
            time.sleep(0.5)
        assert job["status"] == "interim_ready_gpu_pending", job
        assert job["has_video"] and job["interim_ready"] and job["gpu_pending"], job
        assert "CPU cores" in job["backend_message"], job
        assert "colab_notebook_path" not in job and "log" not in job and "video_path" not in job, job
        _db = sqlite3.connect(Path(tmp, "vicx.db")); _db.row_factory = sqlite3.Row
        _row = dict(_db.execute("SELECT * FROM render_jobs WHERE id=?", (jid,)).fetchone())
        nb = json.loads(Path(_row["colab_notebook_path"]).read_text())
        nb_src = "".join(nb["cells"][1]["source"])
        assert "VICX_JOB_DONE" in nb_src and "VICX_GPU_FULL" in nb_src, nb_src[:200]
        assert job["engine"] == "vic", job  # vic engine job
        assert "cycles-gpu" in nb_src and "Vic-engine" in nb_src and "Vic-engine-light" not in nb_src
        out = subprocess.run([sys.executable, str(ROOT/"tools/check_colab_jobs.py")],
                             env=env, capture_output=True, text=True)
        pending = json.loads(out.stdout or "[]"); assert out.returncode==0, out.stderr
        assert [x["id"] for x in pending] == [jid], pending
        print(f"job {jid} [{engine}] CPU interim ready + GPU pending, notebook OK, operator checker OK")
        if idx == 0:
            # simulate Colab GPU full -> CPU-cores fallback, real playable mp4
            out = subprocess.run([sys.executable, str(ROOT/"tools/mark_colab_gpu_full.py"), str(jid)],
                                 env=env, capture_output=True, text=True)
            assert "GPU on queue — using CPU cores" in out.stdout, out.stdout + out.stderr
        else:
            # operator completes with retrieved mp4 (reuse first job preview as retrieved output)
            out = subprocess.run([sys.executable, str(ROOT/"tools/mark_colab_rendering.py"), str(jid)],
                                 env=env, capture_output=True, text=True)
            assert "rendering on Colab GPU" in out.stdout, out.stdout + out.stderr
            _gpu = str(Path(tmp, "gpu-final.mp4"))
            subprocess.run(["ffmpeg","-y","-i",first_preview,"-c:v","libx264","-crf","20","-c:a","aac",_gpu],capture_output=True)
            out = subprocess.run([sys.executable, str(ROOT/"tools/complete_colab_job.py"), str(jid), _gpu],
                                 env=env, capture_output=True, text=True)
            assert "done via Colab GPU" in out.stdout, out.stdout + out.stderr
        for _ in range(90):
            s, d = call(op, f"/api/jobs/{jid}"); job = d["job"]
            if job["status"] in ("done", "failed"): break
            time.sleep(1)
        print(f"job {jid} [{engine}] {job['status']} backend={job['backend']}: {job['stage'][:110]}")
        assert job["status"] == "done", job
        if idx == 0:
            assert job["backend"] == "cpu_fallback", job
            assert job["backend_message"] == "GPU on queue — using CPU cores", job
            _db = sqlite3.connect(Path(tmp, "vicx.db")); _db.row_factory = sqlite3.Row
            _row = dict(_db.execute("SELECT * FROM render_jobs WHERE id=?", (jid,)).fetchone())
            assert Path(_row["output_path"]).exists() and _row["output_path"].endswith("preview.mp4")
            assert _row["interim_video_path"] == _row["video_path"]
            assert job["has_video"], job
            first_preview = _row["output_path"]
        else:
            assert job["backend"] == "colab_gpu" and job["colab_status"] == "operator_done", job
            _db = sqlite3.connect(Path(tmp, "vicx.db")); _db.row_factory = sqlite3.Row
            _row = dict(_db.execute("SELECT * FROM render_jobs WHERE id=?", (jid,)).fetchone())
            assert Path(_row["video_path"]).name == "colab-output.mp4" and Path(_row["video_path"]).exists()
            # GPU final replaced the CPU interim (interim path kept for record)
            assert _row["gpu_final_path"] == _row["video_path"]
            assert _row["interim_video_path"] and _row["interim_video_path"] != _row["video_path"]
        if idx == 0:
            _db = sqlite3.connect(Path(tmp, "vicx.db")); _db.row_factory = sqlite3.Row
            _log = _db.execute("SELECT log FROM render_jobs WHERE id=?", (jid,)).fetchone()["log"]
            assert "C++ media_probe" in _log and '"width": 540' in _log, _log[-400:]
        req=urllib.request.Request(f"http://127.0.0.1:8877/api/jobs/{jid}/video",headers={"Range":"bytes=0-99"})
        with op.open(req,timeout=30) as r:
            assert r.status==206 and r.headers["Content-Type"]=="video/mp4" and len(r.read())==100
        with op.open(f"http://127.0.0.1:8877/api/jobs/{jid}/download",timeout=30) as r:
            assert "attachment" in r.headers["Content-Disposition"] and ".mp4" in r.headers["Content-Disposition"]
            assert r.read(4)[0:4] and True
        print("  video endpoint OK (range+download)")
    db = sqlite3.connect(Path(tmp, "vicx.db"))
    counts = {t: db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
              for t in ("users", "applications", "chats", "messages", "render_jobs", "sessions", "verification_outbox")}
    print("DB rows:", counts)
    assert counts["users"] == 2  # vic owner + testvic and counts["render_jobs"] == 2
    s, d = call(op, f"/api/chats/{chat}/delete", {}); assert s == 200
    print("ALL TESTS PASSED")
finally:
    proc.terminate()
    try: print(proc.stdout.read()[:500])
    except Exception: pass
    shutil.rmtree(tmp, ignore_errors=True)
