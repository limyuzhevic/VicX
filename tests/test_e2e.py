#!/usr/bin/env python3
"""End-to-end test: signup -> code (personal-send verification outbox) -> proof -> login blocked ->
admin approve -> login -> chat rename/message -> jobs on BOTH engines -> done.
Runs server on a temp data dir; test data is deleted after."""
import base64, http.cookiejar, json, os, shutil, sqlite3, subprocess, sys, tempfile, time, urllib.request, urllib.error
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
tmp = tempfile.mkdtemp(prefix="vicx-test-")
env = {**os.environ, "VICX_DATA_DIR": tmp, "VICX_PORT": "8877", "VICX_ADMIN_PASSWORD": "test-admin-pw", "VICX_KAGGLE_RENDER": "0"}
proc = subprocess.Popen([sys.executable, str(ROOT / "app.py")], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
cj = http.cookiejar.CookieJar(); op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
acj = http.cookiejar.CookieJar(); aop = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(acj))
def call(opener, path, data=None):
    req = urllib.request.Request("http://127.0.0.1:8877" + path,
        data=json.dumps(data).encode() if data is not None else None,
        headers={"Content-Type": "application/json"})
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
    assert len(d["engines"]) == 2
    s, d = call(op, "/api/signup", {"username": "testvic", "email": "testvic@gmail.com", "password": "password123"})
    assert s == 200, d; token = d["pending_token"]; print("signup delivery:", d["delivery"], "|", d["message"][:80])
    assert d["delivery"] == "pending_personal_send" and "vicx@muse.ai" in d["message"], d
    entry = json.loads(Path(tmp, "verification_outbox.jsonl").read_text().strip().splitlines()[-1])
    assert entry["status"] == "pending_send" and entry["email"] == "testvic@gmail.com", entry
    code = entry["code"]
    # checker + mark-sent tools (no email is sent in tests)
    out = subprocess.run([sys.executable, str(ROOT/"tools/check_verification_outbox.py")],
                         env=env, capture_output=True, text=True)
    pending = json.loads(out.stdout); assert len(pending) == 1 and pending[0]["id"] == entry["id"], pending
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
    assert s == 403 and d["status"] == "pending", d; print("login correctly blocked while pending")
    s, d = call(aop, "/api/admin/login", {"password": "wrong"}); assert s == 401
    s, d = call(aop, "/api/admin/login", {"password": "test-admin-pw"}); assert s == 200, d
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
    for engine in ("vic", "light"):
        s, d = call(op, "/api/jobs", {"chat_id": chat, "engine": engine, "rule": "santa", "prompt": "Santa hears you"})
        assert s == 200, d; jid = d["job_id"]
        for _ in range(60):
            s, d = call(op, f"/api/jobs/{jid}"); job = d["job"]
            if job["status"] in ("done", "failed"): break
            time.sleep(1)
        print(f"job {jid} [{engine}] {job['status']}: {job['stage'][:110]}")
        assert job["status"] == "done", job
        assert Path(job["output_path"]).exists() and job["output_path"].endswith("preview.mp4")
        assert "C++ media_probe" in job["log"] and '"width": 540' in job["log"], job["log"][-400:]
        req=urllib.request.Request(f"http://127.0.0.1:8877/api/jobs/{jid}/video",headers={"Range":"bytes=0-99"})
        with op.open(req,timeout=30) as r:
            assert r.status==206 and r.headers["Content-Type"]=="video/mp4" and len(r.read())==100
        with op.open(f"http://127.0.0.1:8877/api/jobs/{jid}/download",timeout=30) as r:
            assert "attachment" in r.headers["Content-Disposition"] and ".mp4" in r.headers["Content-Disposition"]
            assert r.read(4)[0:4] and True
        print(f"  video endpoint OK (range+download), {Path(job['output_path']).stat().st_size} bytes")
    db = sqlite3.connect(Path(tmp, "vicx.db"))
    counts = {t: db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
              for t in ("users", "applications", "chats", "messages", "render_jobs", "sessions", "verification_outbox")}
    print("DB rows:", counts)
    assert counts["users"] == 1 and counts["render_jobs"] == 2
    s, d = call(op, f"/api/chats/{chat}/delete", {}); assert s == 200
    print("ALL TESTS PASSED")
finally:
    proc.terminate()
    try: print(proc.stdout.read()[:500])
    except Exception: pass
    shutil.rmtree(tmp, ignore_errors=True)
