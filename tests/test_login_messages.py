#!/usr/bin/env python3
"""Login errors must be clear: wrong password vs account not found.
Lockout after repeated failures must still apply."""
import http.cookiejar, json, os, shutil, subprocess, sys, tempfile, time, urllib.request, urllib.error
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
tmp = tempfile.mkdtemp(prefix="vicx-test-")
env = {**os.environ, "VICX_DATA_DIR": tmp, "VICX_PORT": "8891",
       "VICX_SEED_OWNER_PASSWORD": "owner-test-pw-123",
       "VICX_KAGGLE_RENDER": "0", "VICX_AI": "0"}
proc = subprocess.Popen([sys.executable, str(ROOT / "app.py")], env=env,
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
cj = http.cookiejar.CookieJar()
op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
def call(path, data=None):
    req = urllib.request.Request("http://127.0.0.1:8891" + path,
        data=json.dumps(data).encode() if data is not None else None,
        headers={"Content-Type": "application/json", "X-VicX-Client": "1"})
    try:
        with op.open(req, timeout=30) as r: return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e: return e.code, json.loads(e.read())
try:
    for _ in range(50):
        try:
            s, d = call("/api/health"); assert d["ok"]; break
        except Exception: time.sleep(0.2)
    # existing account (seeded owner 'vic'), wrong password
    s, d = call("/api/login", {"identifier": "vic", "password": "wrong-password"})
    assert s == 401 and d["error"] == "❌ Password incorrect leh, try again", (s, d)
    print("wrong password ->", d["error"])
    # no such account
    s, d = call("/api/login", {"identifier": "nosuchuser123", "password": "whatever123"})
    assert s == 401 and d["error"].startswith("❌ Account not found"), (s, d)
    print("no account ->", d["error"])
    # correct password still works (and resets failure count)
    s, d = call("/api/login", {"identifier": "vic", "password": "owner-test-pw-123"})
    assert s == 200, (s, d)
    print("correct password still logs in")
    # lockout unchanged: repeated wrong passwords eventually 429
    locked = False
    for i in range(12):
        s, d = call("/api/login", {"identifier": "vic", "password": "wrong-again"})
        if s == 429:
            locked = True
            assert "wait 15 minutes" in d["error"], d
            break
        assert s == 401 and "Password incorrect" in d["error"], (s, d)
    assert locked, "login lockout did not trigger"
    print("lockout still triggers after repeated wrong passwords")
    # frontend shows the server error message in the auth card
    for f in ("public/index.html", "deploy-vercel/index.html"):
        html = (ROOT / f).read_text()
        assert "catch(err){setMsg(err.message)}" in html, f
        assert "{msg&&<div className=\"msg\"" in html, f
    print("frontend renders login error message")
    print("ALL PASSED")
finally:
    proc.terminate()
    try: proc.wait(timeout=5)
    except Exception: proc.kill()
    shutil.rmtree(tmp, ignore_errors=True)
