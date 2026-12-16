#!/usr/bin/env python3
"""Public-hosting tests: 5 videos/day server-side limit, CSRF header, CORS,
cookie flags, locked/banned/approval gates on every API, no secret/path leaks.
Temp data dir; deleted after."""
import hashlib, http.cookiejar, json, os, secrets, shutil, sqlite3, subprocess
import sys, tempfile, time, urllib.request, urllib.error
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
tmp = tempfile.mkdtemp(prefix="vicx-host-test-")
env = {**os.environ, "VICX_DATA_DIR": tmp, "VICX_PORT": "8879",
       "VICX_ADMIN_PASSWORD": "test-admin-pw", "VICX_AI": "0", "VICX_COLAB_GPU_WAIT": "600",
       "VICX_SEED_OWNER_PASSWORD": "owner-test-pw-123",
       "VICX_CORS_ORIGINS": "https://vicx.example.vercel.app,http://127.0.0.1:8879",
       "VICX_COOKIE_SAMESITE": "none", "VICX_TRUST_PROXY": "1"}
proc = subprocess.Popen([sys.executable, str(ROOT / "app.py")], env=env,
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
def opener():
    return urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
def call(op, path, data=None, headers=None, raw=False):
    h = {"Content-Type": "application/json", "X-VicX-Client": "1"}
    if headers is not None: h = headers
    req = urllib.request.Request("http://127.0.0.1:8879" + path,
        data=json.dumps(data).encode() if data is not None else None, headers=h,
        method="POST" if data is not None else "GET")
    try:
        with op.open(req, timeout=30) as r:
            body = r.read()
            return r.status, (body if raw else json.loads(body)), r.headers
    except urllib.error.HTTPError as e:
        body = e.read()
        return e.code, (body if raw else json.loads(body or b"{}")), e.headers
def pw_hash(pw):
    s = secrets.token_bytes(16)
    d = hashlib.pbkdf2_hmac("sha256", pw.encode(), s, 240_000)
    return f"pbkdf2$240000${s.hex()}${d.hex()}"
try:
    anon = opener()
    for _ in range(50):
        try:
            s, d, _ = call(anon, "/api/health"); assert d["ok"]; break
        except Exception: time.sleep(0.2)
    # public health minimal: no counts/secrets/owner names
    assert "secrets" not in d and "users" not in d and d["daily_video_limit"] == 5, d
    s, d, _ = call(anon, "/api/engines")
    assert all("path" not in e and "/home/" not in e["detail"] for e in d["engines"]), d
    print("public health/engines leak-free OK")

    # seed users directly: unlocked normal, locked normal, banned
    db = sqlite3.connect(Path(tmp, "vicx.db")); now = time.time()
    for name, unlock, banned in (("quotauser", now + 3600, 0),
                                 ("lockeduser", now - 10, 0),
                                 ("banneduser", now + 3600, 1)):
        db.execute("INSERT INTO users(username,email,pw_hash,status,created_at,approved_at,"
                   "unlock_until,banned) VALUES(?,?,?,'approved',?,?,?,?)",
                   (name, f"{name}@gmail.com", pw_hash("password123"), now, now, unlock, banned))
    db.commit()
    uid = db.execute("SELECT id FROM users WHERE username='quotauser'").fetchone()[0]
    db.execute("INSERT INTO chats(user_id,title,engine,created_at,updated_at) VALUES(?,?,?,?,?)",
               (uid, "t", "vic", now, now))
    chat = db.execute("SELECT id FROM chats WHERE user_id=?", (uid,)).fetchone()[0]
    for i in range(5):  # already made 5 videos in rolling 24h
        db.execute("INSERT INTO render_jobs(user_id,chat_id,engine,rule,prompt,status,stage,"
                   "log,created_at,updated_at) VALUES(?,?,'vic','santa','x','done','done','',?,?)",
                   (uid, chat, now - 3600 + i, now))
    db.commit(); db.close()

    # CSRF: POST without custom header rejected even with valid body
    s, d, _ = call(anon, "/api/login", {"identifier": "vic", "password": "owner-test-pw-123"},
                   headers={"Content-Type": "application/json"})
    assert s == 403 and "X-VicX-Client" in d["error"], (s, d)
    print("CSRF header required OK")

    # CORS preflight: allowed origin only
    req = urllib.request.Request("http://127.0.0.1:8879/api/jobs", method="OPTIONS",
        headers={"Origin": "https://vicx.example.vercel.app",
                 "Access-Control-Request-Method": "POST"})
    with anon.open(req, timeout=10) as r:
        assert r.headers.get("Access-Control-Allow-Origin") == "https://vicx.example.vercel.app"
        assert r.headers.get("Access-Control-Allow-Credentials") == "true"
    req = urllib.request.Request("http://127.0.0.1:8879/api/jobs", method="OPTIONS",
        headers={"Origin": "https://evil.example.com",
                 "Access-Control-Request-Method": "POST"})
    with anon.open(req, timeout=10) as r:
        assert r.headers.get("Access-Control-Allow-Origin") is None
    print("CORS allowlist OK")

    # login cookie flags (cross-site mode)
    qu = opener()
    s, d, hdrs = call(qu, "/api/login", {"identifier": "quotauser", "password": "password123"})
    assert s == 200, d
    cookie = hdrs.get("Set-Cookie") or ""
    assert "HttpOnly" in cookie and "SameSite=None" in cookie and "Secure" in cookie, cookie
    print("cookie HttpOnly+SameSite=None+Secure OK")
    # Secure cookies are not sent by cookiejar over plain http in tests; pass manually
    qcookie = {"Content-Type": "application/json", "X-VicX-Client": "1",
               "Cookie": cookie.split(";")[0]}

    # quota visible + 6th video blocked server-side with reset time
    s, d, _ = call(qu, "/api/me", headers=qcookie)
    assert d["video_quota"]["remaining"] == 0 and d["video_quota"]["used"] == 5, d
    s, d, _ = call(qu, "/api/jobs", {"chat_id": chat, "engine": "vic", "rule": "santa", "prompt": "x"}, headers=qcookie)
    assert s == 429 and "5 videos per day" in d["error"] and d["video_quota"]["reset_at"] > now, (s, d)
    s, d, _ = call(qu, "/api/jobs", headers=qcookie)
    assert d["video_quota"]["remaining"] == 0
    assert all("video_path" not in j and "log" not in j and "output_path" not in j
               and "colab_notebook_path" not in j for j in d["jobs"]), d["jobs"][:1]
    print("5/day limit enforced + quota in UI APIs + job paths hidden OK")

    # owner exempt: quota null, job creation allowed (stays queued for Colab)
    vic = opener()
    s, d, hdrs = call(vic, "/api/login", {"identifier": "vic", "password": "owner-test-pw-123"})
    assert s == 200 and d["is_owner"], d
    vcookie = {"Content-Type": "application/json", "X-VicX-Client": "1",
               "Cookie": (hdrs.get("Set-Cookie") or "").split(";")[0]}
    s, d, _ = call(vic, "/api/me", headers=vcookie); assert d["video_quota"]["exempt"], d
    s, d, _ = call(vic, "/api/chats", {"title": "owner", "engine": "vic"}, headers=vcookie); ochat = d["chat_id"]
    s, d, _ = call(vic, "/api/jobs", {"chat_id": ochat, "engine": "vic", "rule": "santa", "prompt": "x"}, headers=vcookie)
    assert s == 200 and d["video_quota"]["exempt"], (s, d)
    print("owner exempt from daily limit OK")

    # locked user: every gated API 423 server-side
    lu = opener()
    s, d, hdrs = call(lu, "/api/login", {"identifier": "lockeduser", "password": "password123"})
    assert s == 200, d
    lcookie = {"Content-Type": "application/json", "X-VicX-Client": "1",
               "Cookie": (hdrs.get("Set-Cookie") or "").split(";")[0]}
    for path, data in (("/api/chats", None), ("/api/jobs", None), ("/api/characters", None),
                       ("/api/chats", {"title": "x"}),
                       ("/api/jobs", {"chat_id": 1, "engine": "vic"}),
                       ("/api/import", {"link": "someone"}),
                       ("/api/jobs/1", None)):
        s, d, _ = call(lu, path, data, headers=lcookie)
        assert s == 423 and d.get("locked"), (path, s, d)
    print("work.ink lock enforced on chats/jobs/import/characters/job-detail OK")

    # banned user cannot login; normal user cannot use admin APIs
    bu = opener()
    s, d, _ = call(bu, "/api/login", {"identifier": "banneduser", "password": "password123"})
    assert s == 403 and "banned" in d["error"], (s, d)
    for path in ("/api/admin/users", "/api/admin/secrets", "/api/admin/applications",
                 "/api/admin/actions"):
        s, d, _ = call(qu, path, headers=qcookie); assert s == 401, (path, s)
        s, d, _ = call(anon, path); assert s == 401, (path, s)
    print("ban + admin-only APIs OK")

    # X-Forwarded-For rate limiting (tunnel): same client IP buckets separately
    for i in range(21):
        s, d, _ = call(anon, "/api/login", {"identifier": "nobody", "password": "x"},
                       headers={"Content-Type": "application/json", "X-VicX-Client": "1",
                                "X-Forwarded-For": "203.0.113.9"})
    assert s == 429, (s, d)
    # same identifier is now account-locked (10 fails/15min) from any IP
    s, d, _ = call(anon, "/api/login", {"identifier": "nobody", "password": "x"},
                   headers={"Content-Type": "application/json", "X-VicX-Client": "1",
                            "X-Forwarded-For": "203.0.113.10"})
    assert s == 429 and "account" in d["error"], (s, d)
    # a different identifier from a fresh IP is not IP-limited: spoofed
    # first XFF entry is ignored, last (proxy-appended) entry is used
    s, d, _ = call(anon, "/api/login", {"identifier": "somebodyelse", "password": "x"},
                   headers={"Content-Type": "application/json", "X-VicX-Client": "1",
                            "X-Forwarded-For": "203.0.113.9, 203.0.113.10"})
    assert s == 401, (s, d)
    print("per-client-IP rate limit behind proxy + account lockout OK")
    print("ALL HOSTING TESTS PASSED")
finally:
    proc.terminate()
    try: print(proc.stdout.read()[:400])
    except Exception: pass
    shutil.rmtree(tmp, ignore_errors=True)
