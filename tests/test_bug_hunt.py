#!/usr/bin/env python3
"""Bug-hunt regression tests: quota ledger, XFF/lockout, reserved names,
resume signup, proof replace, ban revoke, type validation, SSRF guards,
work.ink check-then-consume, wants_video, chips, range, dedupe, cleanup.
Temp data dirs; deleted after. Run sequentially (fixed ports)."""
import base64, hashlib, http.cookiejar, json, os, secrets, shutil, socket
import sqlite3, subprocess, sys, tempfile, threading, time
import urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
tmp = tempfile.mkdtemp(prefix="vicx-bughunt-")
unit_tmp = tempfile.mkdtemp(prefix="vicx-bughunt-unit-")
os.environ["VICX_DATA_DIR"] = unit_tmp
sys.path.insert(0, str(ROOT))
import app as vicx_app          # noqa: E402
import features                 # noqa: E402

PNG = base64.b64encode(bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000a49444154789c6360000000020001e221bc330000000049454e44ae426082")).decode()
SCRIPT = ("In this town, every sneeze swaps your shoes with someone else. "
          "Milo sneezes and ends up in giant clown shoes. Mia sneezes and "
          "gets tiny baby shoes. The Mayor sneezes at the town meeting "
          "and everyone swaps shoes at once.")

# ---------------- unit: wants_video / script / chips ----------------
hist_script = [{"role": "assistant", "text": f"Script ready: {SCRIPT} Say \"make the video\"!"}]
for text, want in [("make it funnier", False), ("don't make yet", False),
                   ("do not render it yet", False), ("go ahead and give ideas", False),
                   ("create script shorter", False), ("make the script shorter", False),
                   ("give me more ideas", False), ("render please", True),
                   ("make the video", True), ("yes", True), ("go ahead", True)]:
    got = vicx_app.wants_video(text, hist_script)
    assert got is want, (text, got, want)
assert vicx_app.wants_video("yes", []) is False  # no script yet
print("wants_video negation/revision/plain-yes OK")

found = vicx_app.last_ai_script(hist_script)
assert found and "clown shoes" in found[1] and "make the video" not in found[1].lower(), found
assert vicx_app.last_ai_script([{"role": "assistant",
    "text": "Here's why this works because the rule is simple and funny for kids to follow along with every single time it happens."}]) is None
assert vicx_app.last_ai_script(hist_script + [{"role": "assistant",
    "text": "1. **A** — x\n2. **B** — y\n3. **C** — z\nPick a number!"}]) is None
print("last_ai_script strip/explanation/no-stale-topic OK")

clean, act = features.parse_vicx_action('Here you go ```vicx-action {"action":"make_vid')
assert "vicx-action" not in clean and act is None, clean
assert features._suggest_stage([{"role": "assistant",
    "text": "Hey! I'm the VicX AI 🎬 Ask me for video ideas, then say \"make the video\""}]) == "empty"
assert features._suggest_stage([{"role": "user", "text": "hi"},
    {"role": "assistant", "text": "Job #3 finished on Colab GPU. Video is below this chat."}]) == "finished"
chips = features._clean_suggestions('["Make the video","Idea 1","More ideas"]',
                                    hist_script, can_render=False)
assert not any("make the video" in c.lower() for c in chips), chips
print("action fence leak + chip stages/quota OK")

# ---------------- unit: secrets validation ----------------
Path(unit_tmp, "secrets.json").write_text(json.dumps(
    {"KILO_API_KEY": "old-upper", "kilo_api_key": "old-lower"}))
features.save_secrets({"kilo_api_key": "CLEAR"})
cfg = json.loads(Path(unit_tmp, "secrets.json").read_text())
assert "kilo_api_key" not in cfg and "KILO_API_KEY" not in cfg, cfg
for bad in ({"workink_link_url": "http://work.ink/x"}, {"smtp_port": "abc"},
            {"smtp_port": "99999"}, {"mail_from": "a@b\r\nBcc: x@y"},
            {"owner_bypass": "maybe"}, {"kilo_api_key": ["x"]},
            {"owner_usernames": [1, 2]}):
    try:
        features.save_secrets(bad); raise AssertionError(f"accepted {bad}")
    except ValueError:
        pass
features.save_secrets({"owner_usernames": "Alice, bob", "owner_bypass": "false",
                       "smtp_port": "587"})
cfg = features.load_secrets()
assert cfg["owner_usernames"] == ["Alice", "bob"] and cfg["owner_bypass"] is False
assert cfg["smtp_port"] == "587"
state = features.unlock_state({"username": "ALICE", "unlock_until": None, "is_owner": 0})
assert state["unlocked"] is False  # bypass off
features.save_secrets({"owner_bypass": True})
state = features.unlock_state({"username": "ALICE", "unlock_until": None, "is_owner": 0})
assert state["unlocked"] and state["owner_bypass"], state  # case-insensitive
print("secrets CLEAR/validation/bypass-case OK")

# SSRF download guard
for url, want in [("https://127.0.0.1/x", False), ("https://10.0.0.5/x", False),
                  ("https://localhost/x", False), ("http://example.com/x", False),
                  ("https://[::1]/x", False)]:
    assert features._download_url_ok(url) is want, url
print("import SSRF guard OK")

# seed_owner never promotes a pre-existing non-owner vic
c = vicx_app.db()
c.execute("INSERT INTO users(username,email,pw_hash,status,created_at) "
          "VALUES('vic','squatter@gmail.com','x','pending',?)", (time.time(),))
c.commit(); c.close()
os.environ["VICX_SEED_OWNER_PASSWORD"] = "owner-test-pw-123"
vicx_app.seed_owner()
c = vicx_app.db()
row = c.execute("SELECT is_owner,status FROM users WHERE username='vic'").fetchone()
assert row["is_owner"] == 0 and row["status"] == "pending", dict(row)
c.execute("DELETE FROM users WHERE username='vic'"); c.commit(); c.close()
print("seed_owner no-promote OK")

# client_ip: vercel first entry, else LAST xff
vicx_app.TRUST_PROXY = True
def fake_ip(headers):
    h = vicx_app.H.__new__(vicx_app.H)
    h.headers = headers; h.client_address = ("127.0.0.1", 1)
    return h.client_ip()
assert fake_ip({"X-Vercel-Forwarded-For": "203.0.113.1, 10.0.0.1",
                "X-Forwarded-For": "1.1.1.1"}) == "203.0.113.1"
assert fake_ip({"X-Forwarded-For": "1.1.1.1, 203.0.113.2"}) == "203.0.113.2"
assert fake_ip({"X-Forwarded-For": "not-an-ip"}) == "127.0.0.1"
print("client_ip vercel/last-xff OK")

# ---------------- mock: roblox + workink + kilo ----------------
workink_calls = []
class Mock(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def sendj(self, obj, code=200):
        b = json.dumps(obj).encode(); self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b))); self.end_headers()
        self.wfile.write(b)
    def do_GET(self):
        p = self.path
        if p.startswith("/users/v1/users/"):
            return self.sendj({"id": 123, "name": "CoolBuilder", "displayName": "Cool"})
        if p.startswith("/avatar/v1/users/"):
            return self.sendj({"bodyColors": {"headColor3": "F5CDB0", "torsoColor3": "FF0000",
                "leftArmColor3": "F5CDB0", "rightArmColor3": "F5CDB0",
                "leftLegColor3": "00FF00", "rightLegColor3": "00FF00"},
                "scales": {"height": 1.1},
                "assets": [{"id": 111, "name": "Hair", "assetType": {"id": 41}}]})
        if p.startswith("/thumbnails/"):
            return self.sendj({"data": [{"imageUrl": "https://example.invalid/t.png"}]})
        if p.startswith("/apis/asset-delivery-api/"):
            return self.sendj({"location": "https://127.0.0.1/evil.bin"})  # SSRF bait
        if p.startswith("/_api/v2/token/isValid/"):
            tok = p.split("/")[-1].split("?")[0]
            workink_calls.append(p)
            if tok == "GOODKEY123":
                return self.sendj({"valid": True, "info": {"linkId": "link42",
                    "expiresAt": int((time.time() + 3600) * 1000)}})  # ms expiry
            if tok == "WRONGLINK1":
                return self.sendj({"valid": True, "info": {"linkId": "other"}})
            if tok == "EXPIREDMS1":
                return self.sendj({"valid": True, "info": {"linkId": "link42",
                    "expiresAt": int((time.time() - 60) * 1000)}})
            return self.sendj({"valid": False})
        return self.sendj({"error": "mock 404"}, 404)
    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(n) or b"{}")
        if self.path.startswith("/users/v1/usernames/"):
            return self.sendj({"data": [{"id": 123, "name": "CoolBuilder"}]})
        if "chat/completions" in self.path:
            content = ("On it! ```vicx-action " + json.dumps(
                {"action": "make_video", "title": "Sneeze Shoes",
                 "script": SCRIPT, "engine": "light"}) + "```")
            return self.sendj({"model": "mock/free", "choices": [
                {"message": {"content": content}}]})
        return self.sendj({}, 404)

mock = ThreadingHTTPServer(("127.0.0.1", 8894), Mock)
threading.Thread(target=mock.serve_forever, daemon=True).start()

# workink unit: mismatch/expired never consumed, good consumed after check
features.save_secrets({"workink_link_url": "https://work.ink/testlink",
                       "workink_link_id": "link42"})
os.environ["VICX_WORKINK_BASE"] = "http://127.0.0.1:8894"
ok, why = features.verify_workink_token("WRONGLINK1")
assert not ok and not any("deleteToken" in x for x in workink_calls), (why, workink_calls)
ok, why = features.verify_workink_token("EXPIREDMS1")
assert not ok and "expired" in why and not any("deleteToken" in x for x in workink_calls)
workink_calls.clear()
ok, info = features.verify_workink_token("GOODKEY123")
assert ok and len(workink_calls) == 2 and "deleteToken=1" in workink_calls[1], workink_calls
print("workink check-then-consume + ms expiry OK")

# send_email: Resend failure falls back to SMTP
features.save_secrets({"resend_api_key": "re_test", "smtp_host": "smtp.example.com",
                       "smtp_user": "u@example.com", "smtp_password": "apppw",
                       "smtp_port": "587"})
os.environ["VICX_RESEND_BASE"] = "http://127.0.0.1:8894"  # 404s -> failure
import smtplib
sent = {}
class FakeSMTP:
    def __init__(self, host, port, timeout=None): sent["host"] = host
    def __enter__(self): return self
    def __exit__(self, *a): pass
    def starttls(self): sent["tls"] = True
    def login(self, u, p): sent["user"] = u
    def send_message(self, msg): sent["to"] = msg["To"]
real_smtp = smtplib.SMTP; smtplib.SMTP = FakeSMTP
try:
    ok, method = features.send_email("a@b.com", "hi", "body")
finally:
    smtplib.SMTP = real_smtp
assert ok and method == "smtp" and sent["to"] == "a@b.com", (ok, method, sent)
print("mail resend->smtp fallback OK")

# ---------------- server ----------------
env = {**os.environ, "VICX_DATA_DIR": tmp, "VICX_PORT": "8893",
       "VICX_KAGGLE_RENDER": "0", "VICX_COLAB_GPU_WAIT": "600",
       "VICX_TRUST_PROXY": "1",
       "VICX_ROBLOX_BASE": "http://127.0.0.1:8894",
       "VICX_WORKINK_BASE": "http://127.0.0.1:8894",
       "VICX_KILO_BASE": "http://127.0.0.1:8894",
       "VICX_SEED_OWNER_PASSWORD": "owner-test-pw-123"}
env.pop("VICX_RESEND_BASE", None)
proc = subprocess.Popen([sys.executable, str(ROOT / "app.py")], env=env,
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
_ip = [0]
def opener():
    return urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
def call(op, path, data=None, headers=None, raw=False):
    _ip[0] += 1
    h = {"Content-Type": "application/json", "X-VicX-Client": "1",
         "X-Forwarded-For": f"198.51.100.{_ip[0] % 250 + 1}"}
    if headers: h.update(headers)
    req = urllib.request.Request("http://127.0.0.1:8893" + path,
        data=(data if isinstance(data, bytes) else json.dumps(data).encode())
             if data is not None else None,
        headers=h, method="POST" if data is not None else "GET")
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
def dbc():
    c = sqlite3.connect(Path(tmp, "vicx.db")); c.row_factory = sqlite3.Row
    return c
def make_approved(name, unlock=True):
    c = dbc(); now = time.time()
    c.execute("INSERT INTO users(username,email,pw_hash,status,created_at,approved_at,"
              "unlock_until,email_code_verified_at) VALUES(?,?,?,'approved',?,?,?,?)",
              (name, f"{name}@gmail.com", pw_hash("password123"), now, now,
               now + 86400 if unlock else None, now))
    c.commit(); uid = c.execute("SELECT id FROM users WHERE username=?", (name,)).fetchone()[0]
    c.close()
    op = opener()
    s, d, _ = call(op, "/api/login", {"identifier": name, "password": "password123"})
    assert s == 200, (name, d)
    return op, uid

try:
    anon = opener()
    for _ in range(50):
        try:
            s, d, _ = call(anon, "/api/health"); assert d["ok"]; break
        except Exception: time.sleep(0.2)
    vic = opener()
    s, d, _ = call(vic, "/api/login", {"identifier": "vic", "password": "owner-test-pw-123"})
    assert s == 200 and d["is_owner"], d

    # type validation everywhere
    s, d, _ = call(anon, "/api/signup", b"[1,2,3]"); assert s == 400, (s, d)
    s, d, _ = call(anon, "/api/signup", {"username": 123, "email": "a@gmail.com",
                                         "password": "password123"})
    assert s == 400, (s, d)
    s, d, _ = call(anon, "/api/signup", {"username": "Admin", "email": "a@gmail.com",
                                         "password": "password123"})
    assert s == 400 and "reserved" in d["error"], (s, d)
    s, d, _ = call(anon, "/api/signup", {"username": "longpw", "email": "l@gmail.com",
                                         "password": "x" * 201})
    assert s == 400, (s, d)
    s, d, _ = call(vic, "/api/admin/users/1/timeout", {"hours": "abc"})
    assert s == 400, (s, d)
    s, d, _ = call(vic, "/api/admin/users/1/timeout", b'{"hours": NaN}')
    assert s == 400, (s, d)
    # negative content-length -> JSON 400, not a dropped connection
    with socket.create_connection(("127.0.0.1", 8893), timeout=5) as sk:
        sk.sendall(b"POST /api/login HTTP/1.1\r\nHost: x\r\nX-VicX-Client: 1\r\n"
                   b"Content-Type: application/json\r\nContent-Length: -5\r\n\r\n")
        chunks = []
        while True:
            chunk = sk.recv(4096)
            if not chunk: break
            chunks.append(chunk)
        resp = b"".join(chunks).decode("utf8", "replace")
    assert "400" in resp.splitlines()[0] and "content-length" in resp, resp[:200]
    print("type validation + negative content-length OK")

    # resume signup: login at every step returns token+step
    op = opener()
    s, d, _ = call(op, "/api/signup", {"username": "resumer", "email": "resumer@gmail.com",
                                       "password": "password123", "form_age_ms": 5000})
    assert s == 200, d
    # duplicate signups add no strikes
    for _ in range(3):
        s2, d2, _ = call(opener(), "/api/signup",
                         {"username": "resumer2", "email": "resumer@gmail.com",
                          "password": "password123", "form_age_ms": 5000})
        assert s2 in (409, 429), (s2, d2)
    c = dbc()
    guard = c.execute("SELECT strikes FROM verification_guard WHERE key='email:resumer@gmail.com'").fetchone()
    assert guard is None or guard[0] == 0, guard
    code = c.execute("SELECT code FROM verification_outbox WHERE email='resumer@gmail.com'").fetchone()[0]
    c.close()
    s, d, _ = call(opener(), "/api/login", {"identifier": "resumer", "password": "password123"})
    assert s == 200 and d["step"] == 2 and d["pending_token"], (s, d)
    token = d["pending_token"]
    s, d, _ = call(op, "/api/verify", {"pending_token": token, "code": code[:3] + " " + code[3:]})
    assert s == 200 and d["step"] == 3, (s, d)
    c = dbc()  # plaintext code purged after verify
    assert c.execute("SELECT code FROM verification_outbox WHERE email='resumer@gmail.com'").fetchone()[0] == ""
    c.close()
    s, d, _ = call(opener(), "/api/login", {"identifier": "resumer", "password": "password123"})
    assert s == 200 and d["step"] == 3 and d["pending_token"], (s, d)
    token = d["pending_token"]
    s, d, _ = call(op, "/api/proof", {"pending_token": token, "data_base64": PNG})
    assert s == 200 and d["step"] == 4, (s, d)
    # proof replace: one pending application, old file deleted
    c = dbc()
    old_proof = c.execute("SELECT proof_path FROM applications WHERE username='resumer'").fetchone()[0]
    c.close()
    s, d, _ = call(op, "/api/proof", {"pending_token": token, "data_base64": PNG})
    assert s == 200, (s, d)
    c = dbc()
    apps = c.execute("SELECT * FROM applications WHERE username='resumer' AND status='pending'").fetchall()
    assert len(apps) == 1 and not Path(old_proof).exists(), (len(apps), old_proof)
    app_id = apps[0]["id"]; c.close()
    s, d, _ = call(opener(), "/api/login", {"identifier": "resumer", "password": "password123"})
    assert s == 200 and d["step"] == 4, (s, d)
    print("resume signup + proof replace + code purge OK")

    # approve, then stale reject cannot un-approve
    s, d, _ = call(vic, f"/api/admin/applications/{app_id}/approve", {}); assert s == 200, d
    s, d, _ = call(vic, f"/api/admin/applications/{app_id}/reject", {})
    assert s == 409, (s, d)
    s, d, _ = call(opener(), "/api/login", {"identifier": "resumer", "password": "password123"})
    assert s == 200, (s, d)

    # rejected user can re-apply
    op2 = opener()
    s, d, _ = call(op2, "/api/signup", {"username": "rejectme", "email": "rejectme@gmail.com",
                                        "password": "password123", "form_age_ms": 5000})
    tok2 = d["pending_token"]
    c = dbc(); code2 = c.execute("SELECT code FROM verification_outbox WHERE email='rejectme@gmail.com'").fetchone()[0]; c.close()
    call(op2, "/api/verify", {"pending_token": tok2, "code": code2})
    call(op2, "/api/proof", {"pending_token": tok2, "data_base64": PNG})
    c = dbc(); app2 = c.execute("SELECT id FROM applications WHERE username='rejectme'").fetchone()[0]; c.close()
    s, d, _ = call(vic, f"/api/admin/applications/{app2}/reject", {}); assert s == 200, d
    s, d, _ = call(opener(), "/api/login", {"identifier": "rejectme", "password": "password123"})
    assert s == 200 and d["step"] == 3 and d["pending_token"], (s, d)
    s, d, _ = call(op2, "/api/proof", {"pending_token": d["pending_token"], "data_base64": PNG})
    assert s == 200 and d["status"] == "pending", (s, d)
    print("stale reject guard + rejected re-apply OK")

    # expired unverified frees email; pending token expiry
    c = dbc(); now = time.time()
    c.execute("INSERT INTO users(username,email,pw_hash,status,created_at) "
              "VALUES('oldghost','ghost@gmail.com','x','unverified',?)", (now - 8 * 86400,))
    c.commit(); c.close()
    s, d, _ = call(opener(), "/api/signup", {"username": "newghost", "email": "ghost@gmail.com",
                                             "password": "password123", "form_age_ms": 5000})
    assert s == 200, (s, d)
    c = dbc()
    c.execute("UPDATE users SET pending_token_expires=? WHERE username='newghost'", (now - 10,))
    c.commit(); c.close()
    s, d, _ = call(opener(), "/api/resend-code", {"pending_token": d["pending_token"]})
    assert s == 401, (s, d)
    print("unverified expiry + pending token expiry OK")

    # quota ledger survives chat deletion; failed refunds
    qu, quid = make_approved("quota2")
    c = dbc(); now = time.time()
    c.execute("INSERT INTO chats(user_id,title,engine,created_at,updated_at) VALUES(?,?,?,?,?)",
              (quid, "t", "vic", now, now))
    chat = c.execute("SELECT id FROM chats WHERE user_id=?", (quid,)).fetchone()[0]
    for i in range(5):
        cur = c.execute("INSERT INTO render_jobs(user_id,chat_id,engine,rule,prompt,status,"
                        "stage,log,created_at,updated_at) VALUES(?,?,'vic','santa','x','done','done','',?,?)",
                        (quid, chat, now - 100 + i, now))
        c.execute("INSERT INTO quota_ledger(user_id,job_id,state,created_at) VALUES(?,?,'counted',?)",
                  (quid, cur.lastrowid, now - 100 + i))
    c.commit(); c.close()
    s, d, _ = call(qu, "/api/me"); assert d["video_quota"]["remaining"] == 0, d
    s, d, _ = call(qu, f"/api/chats/{chat}/delete", {}); assert s == 200, d
    s, d, _ = call(qu, "/api/me")
    assert d["video_quota"]["remaining"] == 0, ("chat delete refunded quota!", d)
    c = dbc()  # one job fails (row restored) -> slot refunds
    c.execute("INSERT INTO render_jobs(id,user_id,chat_id,engine,rule,prompt,status,stage,log,"
              "created_at,updated_at) SELECT job_id,?,NULL,'vic','santa','x','failed','err','',?,? "
              "FROM quota_ledger WHERE user_id=? LIMIT 1", (quid, now, now, quid))
    c.commit(); c.close()
    s, d, _ = call(qu, "/api/me")
    assert d["video_quota"]["remaining"] == 1, d
    print("quota ledger survives chat delete, failed refunds OK")

    # activity after=abc, jobs chat filter, empty prompt, bogus character
    s, d, _ = call(qu, "/api/chats", {"engine": "vic"}); chat2 = d["chat_id"]
    s, d, _ = call(qu, f"/api/chats/{chat2}/activity?after=abc")
    assert s == 400, (s, d)
    s, d, _ = call(qu, f"/api/jobs?chat_id={chat2}")
    assert s == 200 and all(j["chat_id"] == chat2 for j in d["jobs"]), d
    s, d, _ = call(qu, "/api/jobs", {"chat_id": chat2, "engine": "vic", "prompt": "  "})
    assert s == 400, (s, d)
    s, d, _ = call(qu, f"/api/chats/{chat2}/message",
                   {"text": "hi", "character_id": 99999, "run_id": "run-bogus1"})
    assert s == 404, (s, d)
    print("activity/jobs/empty-prompt/character validation OK")

    # dedupe run_id + UI engine wins over model engine
    body = {"text": "make the video", "engine": "vic", "run_id": "run-dedupe1"}
    s, d, _ = call(qu, f"/api/chats/{chat2}/message", body)
    assert s == 200 and d["job_id"], (s, d)
    job_id = d["job_id"]
    s, d, _ = call(qu, f"/api/chats/{chat2}/message", body)
    assert s == 200 and d.get("duplicate"), (s, d)
    c = dbc()
    assert c.execute("SELECT COUNT(*) FROM messages WHERE chat_id=? AND role='user'",
                     (chat2,)).fetchone()[0] == 1
    job = c.execute("SELECT engine,status FROM render_jobs WHERE id=?", (job_id,)).fetchone()
    assert job["engine"] == "vic", dict(job)  # Blender always; model 'light' ignored
    assert job["status"] in ("queued_local", "queued_colab_gpu", "running"), dict(job)
    c.close()
    print("run dedupe + UI engine wins + queued_local OK")

    # range requests
    vu, vuid = make_approved("videouser")
    vdir = Path(tmp, "jobs", "4242"); vdir.mkdir(parents=True, exist_ok=True)
    vfile = vdir / "v.mp4"; vfile.write_bytes(b"0123456789" * 100)
    c = dbc(); now = time.time()
    c.execute("INSERT INTO chats(user_id,title,engine,created_at,updated_at) VALUES(?,?,?,?,?)",
              (vuid, "t", "vic", now, now))
    vchat = c.execute("SELECT id FROM chats WHERE user_id=?", (vuid,)).fetchone()[0]
    c.execute("INSERT INTO render_jobs(id,user_id,chat_id,engine,rule,prompt,status,stage,log,"
              "video_path,created_at,updated_at) VALUES(4242,?,?,'vic','santa','x','done','done','',?,?,?)",
              (vuid, vchat, str(vfile), now, now))
    c.commit(); c.close()
    s, d, hdrs = call(vu, "/api/jobs/4242/video", raw=True)
    assert s == 200 and len(d) == 1000 and hdrs.get("Content-Range") is None, (s, hdrs.get("Content-Range"))
    s, d, hdrs = call(vu, "/api/jobs/4242/video", raw=True, headers={"Range": "bytes=-10"})
    assert s == 206 and d == b"0123456789" and hdrs.get("Content-Range") == "bytes 990-999/1000", (s, d, hdrs.get("Content-Range"))
    s, d, hdrs = call(vu, "/api/jobs/4242/video", raw=True, headers={"Range": "bytes=990-99999"})
    assert s == 206 and len(d) == 10, (s, len(d))
    s, d, hdrs = call(vu, "/api/jobs/4242/video", raw=True, headers={"Range": "bytes=5000-6000"})
    assert s == 416 and hdrs.get("Content-Range") == "bytes */1000", (s, hdrs.get("Content-Range"))
    print("range suffix/clamp/416/no-range-on-200 OK")

    # import refresh + SSRF item + corrupt set_json + character delete files
    iu, iuid = make_approved("importer")
    call(vic, "/api/admin/secrets", {"roblox_open_cloud_api_key": "test-key",
                                     "workink_link_url": "https://work.ink/testlink",
                                     "workink_link_id": "link42"})
    s, d, _ = call(iu, "/api/import", {"link": "CoolBuilder"})
    assert s == 200 and d["items_downloaded"] == 0, (s, d)  # private-IP item blocked
    cid = d["character_id"]
    s, d, _ = call(iu, "/api/import", {"link": "CoolBuilder"})
    assert s == 200 and d.get("refreshed"), (s, d)
    c = dbc()
    c.execute("UPDATE imported_characters SET set_json='not json' WHERE id=?", (cid,))
    c.commit(); c.close()
    s, d, _ = call(iu, "/api/characters")
    assert s == 200 and d["characters"][0]["set"] == {}, (s, d)
    idir = Path(tmp, "imports", str(iuid), str(cid))
    assert idir.exists()
    s, d, _ = call(iu, f"/api/characters/{cid}/delete", {})
    assert s == 200 and not idir.exists(), (s, d)
    print("import refresh/SSRF/corrupt-set/delete-files OK")

    # workink redeem extends from current expiry
    wu, wuid = make_approved("unlocker")
    c = dbc(); base_until = time.time() + 3600
    c.execute("UPDATE users SET unlock_until=? WHERE id=?", (base_until, wuid))
    c.commit(); c.close()
    s, d, _ = call(wu, "/api/unlock/verify", {"token": "GOODKEY123"})
    assert s == 200, (s, d)
    assert d["unlock"]["unlock_until"] > base_until + 86000, d["unlock"]
    print("workink extend-from-expiry OK")

    # ban revokes session, /api/me shows blocked; timeout gates settings
    bu, buid = make_approved("banned2")
    s, d, _ = call(vic, f"/api/admin/users/{buid}/ban", {}); assert s == 200, d
    s, d, _ = call(bu, "/api/me")
    assert d["user"] is None and "banned" in (d.get("blocked") or ""), d
    s, d, _ = call(bu, "/api/chats"); assert s == 401, (s, d)
    tu, tuid = make_approved("timedout2")
    s, d, _ = call(vic, f"/api/admin/users/{tuid}/timeout", {"hours": 1, "reason": "spam"})
    assert s == 200, d
    for path, data in (("/api/settings", None), ("/api/settings", {}),
                       ("/api/folders", None)):
        s, d, _ = call(tu, path, data); assert s == 403, (path, s, d)
    s, d, _ = call(tu, "/api/me"); assert "Timed out" in (d.get("blocked") or ""), d
    print("ban revoke + me blocked + timeout gates OK")

    # change password
    s, d, _ = call(vic, f"/api/admin/users/{tuid}/untimeout", {}); assert s == 200
    s, d, _ = call(tu, "/api/settings/change-password",
                   {"current_password": "wrong", "new_password": "newpassword123"})
    assert s == 401, (s, d)
    s, d, _ = call(tu, "/api/settings/change-password",
                   {"current_password": "password123", "new_password": "newpassword123"})
    assert s == 200, (s, d)
    s, d, _ = call(opener(), "/api/login", {"identifier": "timedout2", "password": "newpassword123"})
    assert s == 200, (s, d)
    print("change password OK")

    # secrets endpoint validation + audit (field names only)
    s, d, _ = call(vic, "/api/admin/secrets", {"workink_link_url": "http://evil.example/x"})
    assert s == 400, (s, d)
    s, d, _ = call(vic, "/api/admin/secrets", {"kilo_model": "kilo-auto/free"})
    assert s == 200, (s, d)
    s, d, _ = call(vic, "/api/admin/actions")
    acts = [a for a in d["actions"] if a["action"] == "secrets_updated"]
    assert acts and "kilo_model" in acts[0]["detail"], acts[:1]
    s, d, _ = call(vic, "/api/admin/secrets/test-mail", {"email": "not-an-email"})
    assert s == 400, (s, d)
    print("secrets validation + audit + test-mail validate OK")

    # admin delete cleans folders/activity/unlock/guard/files
    du, duid = make_approved("deleteme")
    s, d, _ = call(du, "/api/folders", {"name": "F"}); assert s == 200, d
    c = dbc(); now = time.time()
    c.execute("INSERT INTO unlock_events(user_id,created_at,unlock_until) VALUES(?,?,?)",
              (duid, now, now + 100))
    c.execute("INSERT INTO verification_guard(key,kind,strikes,updated_at) VALUES(?,?,?,?)",
              ("email:deleteme@gmail.com", "email", 1, now))
    imp = Path(tmp, "imports", str(duid), "9"); imp.mkdir(parents=True)
    (imp / "x.bin").write_bytes(b"x")
    c.commit(); c.close()
    s, d, _ = call(vic, f"/api/admin/users/{duid}/delete", {}); assert s == 200, d
    c = dbc()
    for tbl, col in (("folders", "user_id"), ("unlock_events", "user_id"),
                     ("ai_activity", "user_id")):
        assert c.execute(f"SELECT COUNT(*) FROM {tbl} WHERE {col}=?", (duid,)).fetchone()[0] == 0, tbl
    assert c.execute("SELECT COUNT(*) FROM verification_guard WHERE key='email:deleteme@gmail.com'").fetchone()[0] == 0
    assert c.execute("SELECT COUNT(*) FROM users WHERE id=?", (duid,)).fetchone()[0] == 0
    c.close()
    assert not Path(tmp, "imports", str(duid)).exists()
    print("admin delete cleanup OK")
    print("ALL BUG HUNT TESTS PASSED")
finally:
    proc.terminate()
    try: print(proc.stdout.read()[:500])
    except Exception: pass
    mock.shutdown()
    shutil.rmtree(tmp, ignore_errors=True)
    shutil.rmtree(unit_tmp, ignore_errors=True)
