#!/usr/bin/env python3
"""Admin fully server-sided: anon + normal user denied EVERY admin
endpoint, owner session allowed, secrets masked, proof admin-only,
no admin password login, no admin data in public APIs/page."""
import hashlib, http.cookiejar, json, os, shutil, sqlite3, subprocess, sys
import tempfile, time, urllib.request, urllib.error
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
tmp = tempfile.mkdtemp(prefix="vicx-adminsec-")
env = {**os.environ, "VICX_DATA_DIR": tmp, "VICX_PORT": "8884",
       "VICX_KAGGLE_RENDER": "0", "VICX_AI": "0",
       "VICX_SEED_OWNER_PASSWORD": "owner-test-pw-123"}
proc = subprocess.Popen([sys.executable, str(ROOT / "app.py")], env=env,
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
def opener():
    return urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
def call(op, path, data=None, raw=False, method=None):
    req = urllib.request.Request("http://127.0.0.1:8884" + path,
        data=json.dumps(data).encode() if data is not None else None,
        headers={"Content-Type": "application/json", "X-VicX-Client": "1"},
        method=method)
    try:
        with op.open(req, timeout=30) as r:
            b = r.read(); return r.status, b if raw else json.loads(b)
    except urllib.error.HTTPError as e:
        b = e.read()
        try: return e.code, b if raw else json.loads(b or b"{}")
        except Exception: return e.code, b
def pw(p):
    s = os.urandom(16)
    d = hashlib.pbkdf2_hmac("sha256", p.encode(), s, 240000)
    return f"pbkdf2$240000${s.hex()}${d.hex()}"
PNG = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
                    "0000000a49444154789c6360000000020001e221bc330000000049454e44ae426082")
GETS = ["/api/admin/users", "/api/admin/actions", "/api/admin/secrets", "/api/admin/analytics",
        "/api/admin/applications", "/api/admin/proof/1", "/api/admin/anything"]
POSTS = ["/api/admin/login", "/api/admin/applications/1/approve",
         "/api/admin/applications/1/reject"] + \
        [f"/api/admin/users/2/{a}" for a in
         ("ban","unban","timeout","untimeout","delete","reset-unlock","priority","unpriority")] + \
        ["/api/admin/secrets", "/api/admin/secrets/test-roblox",
         "/api/admin/secrets/test-workink", "/api/admin/secrets/test-kilo",
         "/api/admin/anything"]
try:
    vic, anon, normal = opener(), opener(), opener()
    for _ in range(50):
        try:
            s, d = call(vic, "/api/health"); assert d["ok"]; break
        except Exception: time.sleep(0.2)
    db = sqlite3.connect(Path(tmp, "vicx.db"))
    Path(tmp, "proofs").mkdir(exist_ok=True)
    proof = Path(tmp, "proofs", "p.png"); proof.write_bytes(PNG)
    cur = db.execute("INSERT INTO users(username,email,pw_hash,status,proof_path,created_at,unlock_until)"
                     " VALUES(?,?,?,?,?,?,?)",
                     ("normaluser", "normaluser@gmail.com", pw("normal-pw-123"),
                      "approved", str(proof), time.time(), time.time() + 86400))
    uid = cur.lastrowid
    cur = db.execute("INSERT INTO applications(user_id,username,email,proof_path,status,created_at)"
                     " VALUES(?,?,?,?,?,?)",
                     (uid, "normaluser", "normaluser@gmail.com", str(proof), "pending", time.time()))
    app_id = cur.lastrowid; db.commit()
    # secret planted server-side must never leak
    Path(tmp, "secrets.json").write_text(json.dumps({"kilo_api_key": "PLANTED-SECRET-XYZ"}))
    s, d = call(normal, "/api/login", {"identifier": "normaluser", "password": "normal-pw-123"})
    assert s == 200, d
    for who, op in (("anon", anon), ("normal", normal)):
        for path in GETS:
            p = path.replace("/proof/1", f"/proof/{app_id}")
            s, d = call(op, p, raw=True)
            assert s in (401, 403), (who, p, s)
            assert b"PLANTED-SECRET" not in d and b"normaluser@gmail.com" not in d, (who, p)
        for path in POSTS:
            p = path.replace("/applications/1/", f"/applications/{app_id}/") \
                    .replace("/users/2/", f"/users/{uid}/")
            s, d = call(op, p, {"password": "whatever", "kilo_api_key": "x"})
            assert s in (401, 403), (who, p, s, d)
        for meth in ("PUT", "DELETE", "PATCH"):
            s, d = call(op, "/api/admin/users", {}, method=meth)
            assert s in (401, 403, 405), (who, meth, s)
    print("anon + normal denied every admin endpoint OK")
    # no state changed by denied calls
    row = db.execute("SELECT status,banned,priority FROM users WHERE id=?", (uid,)).fetchone()
    assert row == ("approved", 0, 0), row
    assert db.execute("SELECT status FROM applications WHERE id=?", (app_id,)).fetchone()[0] == "pending"
    print("denied calls changed nothing OK")
    # public APIs leak nothing admin
    for path in ("/api/health", "/api/me", "/api/engines"):
        s, b = call(anon, path, raw=True)
        assert b"PLANTED-SECRET" not in b and b"normaluser" not in b, path
    html = (ROOT / "public/index.html").read_text()
    assert "PLANTED-SECRET" not in html and "/api/admin/login" not in html
    assert "Admin password" not in html
    print("public APIs + page leak-free OK")
    # owner allowed everywhere (read endpoints + proof + secrets masked)
    s, d = call(vic, "/api/login", {"identifier": "vic", "password": "owner-test-pw-123"})
    assert s == 200 and d["is_owner"], d
    for path in ("/api/admin/users", "/api/admin/actions", "/api/admin/secrets",
                 "/api/admin/applications"):
        s, d = call(vic, path); assert s == 200, (path, s, d)
        assert "PLANTED-SECRET" not in json.dumps(d), path
    s, b = call(vic, f"/api/admin/proof/{app_id}", raw=True)
    assert s == 200 and b[:4] == b"\x89PNG"
    s, d = call(vic, f"/api/admin/users/{uid}/priority", {}); assert s == 200, d
    s, d = call(vic, f"/api/admin/users/{uid}/unpriority", {}); assert s == 200, d
    print("owner allowed, secrets masked, proof admin-only OK")
    print("ALL ADMIN SECURITY TESTS PASSED")
finally:
    proc.terminate()
    shutil.rmtree(tmp, ignore_errors=True)
