#!/usr/bin/env python3
"""Admin approval page: owner (vic) session is admin with no second
password; pending applications show Gmail + proof picture; approve/reject
work server-side; users/ban/timeout/settings reachable; non-owner denied.
Temp accounts only, cleaned up with the temp data dir."""
import hashlib, http.cookiejar, json, os, shutil, sqlite3, subprocess, sys
import tempfile, time, urllib.request, urllib.error
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
tmp = tempfile.mkdtemp(prefix="vicx-admin-")
env = {**os.environ, "VICX_DATA_DIR": tmp, "VICX_PORT": "8883",
       "VICX_ADMIN_PASSWORD": "test-admin-pw", "VICX_KAGGLE_RENDER": "0",
       "VICX_SEED_OWNER_PASSWORD": "owner-test-pw-123"}
proc = subprocess.Popen([sys.executable, str(ROOT / "app.py")], env=env,
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
def opener():
    return urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
def call(op, path, data=None, raw=False):
    req = urllib.request.Request("http://127.0.0.1:8883" + path,
        data=json.dumps(data).encode() if data is not None else None,
        headers={"Content-Type": "application/json", "X-VicX-Client": "1"})
    try:
        with op.open(req, timeout=30) as r:
            b = r.read(); return r.status, b if raw else json.loads(b)
    except urllib.error.HTTPError as e:
        b = e.read(); return e.code, b if raw else json.loads(b or b"{}")
def pw(p):
    s = os.urandom(16)
    d = hashlib.pbkdf2_hmac("sha256", p.encode(), s, 240000)
    return f"pbkdf2$240000${s.hex()}${d.hex()}"
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000a49444154789c6360000000020001e221bc330000000049454e44ae426082")
try:
    vic, anon = opener(), opener()
    for _ in range(50):
        try:
            s, d = call(vic, "/api/health"); assert d["ok"]; break
        except Exception: time.sleep(0.2)
    # seed two pending applications with proof pictures
    db = sqlite3.connect(Path(tmp, "vicx.db")); db.row_factory = sqlite3.Row
    Path(tmp, "proofs").mkdir(exist_ok=True)
    apps = {}
    for name in ("tempapprove", "tempreject"):
        proof = Path(tmp, "proofs", name + ".png"); proof.write_bytes(PNG)
        cur = db.execute(
            "INSERT INTO users(username,email,pw_hash,status,proof_path,created_at)"
            " VALUES(?,?,?,?,?,?)",
            (name, name + "@gmail.com", pw(name + "-pw-123"), "pending",
             str(proof), time.time()))
        uid = cur.lastrowid
        cur = db.execute(
            "INSERT INTO applications(user_id,username,email,proof_path,status,created_at)"
            " VALUES(?,?,?,?,?,?)",
            (uid, name, name + "@gmail.com", str(proof), "pending", time.time()))
        apps[name] = (uid, cur.lastrowid)
    db.commit()
    # anonymous + pending user cannot use admin APIs
    s, d = call(anon, "/api/admin/applications"); assert s == 401, (s, d)
    # login as vic (owner) -> admin works with NO admin password
    s, d = call(vic, "/api/login", {"identifier": "vic", "password": "owner-test-pw-123"})
    assert s == 200 and d["is_owner"], d
    s, d = call(vic, "/api/me")
    assert d["admin"] is True and d["user"]["is_owner"] is True, d  # owner sees Admin in-account
    s, d = call(vic, "/api/admin/applications")
    assert s == 200, d
    pend = {a["username"]: a for a in d["applications"]}
    assert pend["tempapprove"]["email"] == "tempapprove@gmail.com"
    assert pend["tempapprove"]["has_proof"] and pend["tempapprove"]["status"] == "pending"
    print("vic session = admin, pending Gmail+proof listed OK")
    # proof picture actually serves
    s, b = call(vic, f"/api/admin/proof/{apps['tempapprove'][1]}", raw=True)
    assert s == 200 and b[:4] == b"\x89PNG", (s, b[:20])
    # approve one, reject the other (server-side)
    s, d = call(vic, f"/api/admin/applications/{apps['tempapprove'][1]}/approve", {})
    assert s == 200 and d["status"] == "approved", d
    s, d = call(vic, f"/api/admin/applications/{apps['tempreject'][1]}/reject", {})
    assert s == 200 and d["status"] == "rejected", d
    rows = {r["username"]: r["status"] for r in db.execute("SELECT username,status FROM users")}
    assert rows["tempapprove"] == "approved" and rows["tempreject"] == "rejected", rows
    print("approve/reject server-side OK")
    # approved temp user can now log in; rejected resumes at proof
    # re-upload (no session); neither is admin
    temp = opener()
    s, d = call(temp, "/api/login",
                {"identifier": "tempapprove", "password": "tempapprove-pw-123"})
    assert s == 200, d
    s, d = call(temp, "/api/me")
    assert d["admin"] is False and d["user"]["is_owner"] is False, d  # normal user: no Admin button
    s, d = call(temp, "/api/admin/applications"); assert s == 401, (s, d)
    rej = opener()
    s, d = call(rej, "/api/login",
                {"identifier": "tempreject", "password": "tempreject-pw-123"})
    assert s == 200 and d["status"] == "rejected" and d["step"] == 3 and d["pending_token"], (s, d)
    s, d = call(rej, "/api/me"); assert d["user"] is None, d  # no session issued
    print("approved login works, rejected resumes re-apply, non-owner not admin OK")
    # users / ban / timeout / settings sections reachable as vic
    s, d = call(vic, "/api/admin/users"); assert s == 200 and len(d["users"]) >= 3, d
    uid = apps["tempapprove"][0]
    s, d = call(vic, f"/api/admin/users/{uid}/timeout", {"hours": 1, "reason": "test"})
    assert s == 200, d
    s, d = call(vic, f"/api/admin/users/{uid}/untimeout", {}); assert s == 200, d
    s, d = call(vic, f"/api/admin/users/{uid}/ban", {}); assert s == 200, d
    s, d = call(vic, f"/api/admin/users/{uid}/unban", {}); assert s == 200, d
    s, d = call(vic, "/api/admin/secrets")
    assert s == 200 and "kilo_api_key_configured" in d["secrets"], d
    s, d = call(vic, "/api/admin/actions"); assert s == 200 and d["actions"], d
    print("users/ban/timeout/settings/actions reachable OK")
    # clean up temp accounts through the admin API itself
    for name in ("tempapprove", "tempreject"):
        s, d = call(vic, f"/api/admin/users/{apps[name][0]}/delete", {})
        assert s == 200, d
    left = [r[0] for r in db.execute("SELECT username FROM users")]
    assert left == ["vic"], left
    print("temp accounts cleaned up OK")
    # UI: /admin page + glass + sections present
    html = (ROOT / "public/index.html").read_text()
    for needle in ("Liquid Glass", "backdrop-filter:blur(20px)",
                   "prefers-reduced-transparency", "Pending applications", "✅ Approve", "All users",
                   "Settings — API keys"):
        assert needle in html, needle
    assert (ROOT / "deploy-vercel/index.html").read_text() == html
    for banned in ("Admin approval page", "VicX owner admin", 'href="/admin"',
                   "log in as <b>vic</b>"):
        assert banned not in html, banned  # admin direct-URL only, not advertised
    # Admin lives inside the owner's account only: owner-gated buttons in
    # sidebar footer + top bar; login/home (Auth) has no admin link at all.
    assert html.count("is_owner&&<button") >= 2  # profile menu + top bar, owner only
    auth = html[html.index("function Auth"):html.index("function VideoCard")]
    assert "admin" not in auth.lower(), "login page must not mention admin"
    chat = html[html.index("function ChatApp"):html.index("function Admin")]
    assert "profile.is_owner" in chat and "me.is_owner" in chat
    print("owner-only in-account Admin button, login page clean OK")
    print("liquid glass + admin UI present, deploy copy synced OK")
    print("ALL ADMIN TESTS PASSED")
finally:
    proc.terminate()
    shutil.rmtree(tmp, ignore_errors=True)
