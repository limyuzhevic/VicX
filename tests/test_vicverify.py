#!/usr/bin/env python3
"""✅ VicVerify bot: account checks, proof fingerprint/fraud, AI vision
decisions (accept/decline/wrong-channel), unsure -> send again x2 ->
owner manual, AI down -> manual, reused proof fraud, Gmail alias
duplicate flag, owner bypass + work.ink untouched, daemon sweep,
Admin analytics card data. Mock Kilo vision + mock Zapier, temp DB."""
import base64, http.cookiejar, io, json, os, re, shutil, sqlite3
import subprocess, sys, tempfile, threading, time, urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import vicverify  # noqa: E402

# ---------- unit: decision engine ----------
img = {"flags": []}
assert vicverify.decide({"decision": "accept", "confidence": .9},
                        {}, [], img)["decision"] == "accept"
assert vicverify.decide({"decision": "decline", "confidence": .9},
                        {}, [], img)["decision"] == "decline"
assert vicverify.decide({"decision": "uncertain", "method": "kilo-vision:x"},
                        {}, [], img, resubmit_count=0)["decision"] == "resubmit"
assert vicverify.decide({"decision": "uncertain", "method": "kilo-vision:x"},
                        {}, [], img, resubmit_count=1)["decision"] == "resubmit"
assert vicverify.decide({"decision": "uncertain", "method": "kilo-vision:x"},
                        {}, [], img, resubmit_count=2)["decision"] == "manual"
assert vicverify.decide({"decision": "uncertain", "method": "none"},
                        {}, [], img, resubmit_count=0)["decision"] == "manual"
assert vicverify.decide({"decision": "accept", "confidence": .99}, {},
                        ["proof_reused_by_other_account"], img)["decision"] == "decline"
assert vicverify.decide({"decision": "accept", "confidence": .99}, {},
                        ["gmail_alias_duplicate"], img)["decision"] == "manual"
assert "clearer" in vicverify.user_message(
    {"decision": "resubmit", "resubmit_count": 1})
info = vicverify.inspect_image(b"not an image")
assert info["format"] is None and "not_a_real_image" in info["flags"]
print("unit decision engine OK")

# ---------- unit: Gmail alias duplicate + reused proof flags ----------
c = sqlite3.connect(":memory:"); c.row_factory = sqlite3.Row
c.executescript("""
CREATE TABLE users(id INTEGER PRIMARY KEY, username TEXT, email TEXT,
  status TEXT, ip_hash TEXT, banned INTEGER DEFAULT 0, timeout_until REAL,
  email_code_verified_at REAL, is_owner INTEGER DEFAULT 0);
CREATE TABLE applications(id INTEGER PRIMARY KEY, user_id INTEGER,
  username TEXT, email TEXT, proof_path TEXT, status TEXT,
  created_at REAL, decided_at REAL);""")
vicverify.ensure_schema(c)
c.execute("INSERT INTO users VALUES(1,'a','ab@gmail.com','verified','ip1',0,NULL,1,0)")
c.execute("INSERT INTO users VALUES(2,'b','a.b+tag@gmail.com','verified','ip2',0,NULL,1,0)")
c.execute("INSERT INTO applications(id,user_id,username,email,status,created_at,proof_hash) "
          "VALUES(1,1,'a','ab@gmail.com','approved',0,'hashX')")
c.execute("INSERT INTO applications(id,user_id,username,email,status,created_at,proof_hash) "
          "VALUES(2,2,'b','a.b+tag@gmail.com','pending',0,'hashX')")
usr = c.execute("SELECT * FROM users WHERE id=2").fetchone()
app_row = c.execute("SELECT * FROM applications WHERE id=2").fetchone()
checks, flags = vicverify.account_checks(c, usr, app_row, proof_hash="hashX")
assert checks["gmail_alias_duplicates"] == 1, checks
assert "gmail_alias_duplicate" in flags, flags
assert checks["proof_reused_by_other_account"] == 1, checks
assert "proof_reused_by_other_account" in flags, flags
print("unit alias-duplicate + reused-proof flags OK")

# ---------- HTTP flow with mock vision ----------
def sample_png(width, tag):
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (width, 600), (18, 18, 24))
    d = ImageDraw.Draw(im)
    d.text((40, 80), f"notvicbread {tag}", fill=(255, 255, 255))
    buf = io.BytesIO(); im.save(buf, "PNG")
    return base64.b64encode(buf.getvalue()).decode()

captured, vision_calls = [], []
VERDICTS = {
    800: {"is_subscription_screenshot": True, "platform": "youtube",
          "channel_visible": True, "channel_name_seen": "notvicbread",
          "button_text": "Subscribed", "subscribed": True,
          "confidence": 0.96, "reason": "Subscribed next to notvicbread"},
    801: {"is_subscription_screenshot": True, "platform": "tiktok",
          "channel_visible": True, "channel_name_seen": "vic_bread",
          "button_text": "Follow", "subscribed": False,
          "confidence": 0.95, "reason": "Follow button, not following"},
    803: {"is_subscription_screenshot": True, "platform": "youtube",
          "channel_visible": False, "channel_name_seen": "SomeOtherGuy",
          "button_text": "Subscribed", "subscribed": True,
          "confidence": 0.95, "reason": "Subscribed to SomeOtherGuy"},
}

class Mock(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/api/gateway/chat/completions":
            content = body["messages"][0]["content"]
            uri = next(x["image_url"]["url"] for x in content
                       if x["type"] == "image_url")
            from PIL import Image
            w = Image.open(io.BytesIO(
                base64.b64decode(uri.split(",", 1)[1]))).size[0]
            vision_calls.append(w)
            if w == 804:  # AI down
                raw = b'{"error":"down"}'
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers(); self.wfile.write(raw); return
            verdict = VERDICTS.get(w, {
                "is_subscription_screenshot": True, "platform": "unknown",
                "channel_visible": False, "channel_name_seen": "",
                "button_text": "", "subscribed": None, "confidence": 0.3,
                "reason": "too blurry to tell"})
            out = {"choices": [{"message": {"content": json.dumps(verdict)}}]}
        else:
            captured.append(body); out = {"ok": True}
        raw = json.dumps(out).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers(); self.wfile.write(raw)

mock = ThreadingHTTPServer(("127.0.0.1", 8893), Mock)
threading.Thread(target=mock.serve_forever, daemon=True).start()

tmp = tempfile.mkdtemp(prefix="vicx-vicverify-test-")
env = {**os.environ, "VICX_DATA_DIR": tmp, "VICX_PORT": "8881",
       "VICX_SEED_OWNER_PASSWORD": "owner-test-pw-123",
       "VICX_KAGGLE_RENDER": "0", "VICX_PROOF_SYNC": "1",
       "VICX_CODE_IP_SENDS_PER_HOUR": "50",
       "VICX_KILO_BASE": "http://127.0.0.1:8893",
       "VICX_PROOF_VISION_MODELS": "mock-vision",
       "VICX_ZAPIER_WEBHOOK_URL": "http://127.0.0.1:8893/hook",
       "VICX_ZAPIER_ALLOW_LOCAL": "1",
       "VICX_OWNER_EMAIL": "owner@vicx.local"}
proc = subprocess.Popen([sys.executable, str(ROOT / "app.py")], env=env,
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                        text=True)

def opener():
    cj = http.cookiejar.CookieJar()
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))

def call(op, path, data=None):
    req = urllib.request.Request("http://127.0.0.1:8881" + path,
        data=json.dumps(data).encode() if data is not None else None,
        headers={"Content-Type": "application/json", "X-VicX-Client": "1"})
    try:
        with op.open(req, timeout=60) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())

def signup_verified(username):
    op = opener()
    s, d = call(op, "/api/signup", {"username": username,
                "email": f"{username}@gmail.com", "password": "password123"})
    assert s == 200, d
    token = d["pending_token"]
    mails = [m for m in captured if m.get("to") == f"{username}@gmail.com"]
    code = re.search(r"code is (\d{6})", mails[-1]["body"]).group(1)
    s, d = call(op, "/api/verify", {"pending_token": token, "code": code})
    assert s == 200 and d["step"] == 3, d
    return op, token

try:
    for _ in range(60):
        try:
            s, d = call(opener(), "/api/health"); assert d["ok"]; break
        except Exception:
            time.sleep(0.2)

    # accept + login + work.ink gate still present in /api/me
    op, tok = signup_verified("vvyes")
    accept_pic = sample_png(800, "vvyes")
    s, d = call(op, "/api/proof", {"pending_token": tok, "data_base64": accept_pic})
    assert d["status"] == "approved" and d["vicverify"] == "accept", d
    op2 = opener()
    s, d = call(op2, "/api/login", {"identifier": "vvyes", "password": "password123"})
    assert s == 200, d
    s, d = call(op2, "/api/me")
    assert s == 200 and "unlock" in d, d  # work.ink gate untouched
    print("accept + login + unlock gate present OK")

    # reused exact picture by another account -> fraud decline
    op, tok = signup_verified("vvfraud")
    s, d = call(op, "/api/proof", {"pending_token": tok, "data_base64": accept_pic})
    assert d["status"] == "rejected" and d["vicverify"] == "decline", d
    print("reused proof fraud decline OK")

    # not subscribed -> decline; wrong channel -> decline
    op, tok = signup_verified("vvno")
    s, d = call(op, "/api/proof", {"pending_token": tok,
                                   "data_base64": sample_png(801, "vvno")})
    assert d["status"] == "rejected", d
    op, tok = signup_verified("vvwrong")
    s, d = call(op, "/api/proof", {"pending_token": tok,
                                   "data_base64": sample_png(803, "vvwrong")})
    assert d["status"] == "rejected", d
    print("not-subscribed + wrong-channel decline OK")

    # unsure -> resubmit, clearer accept on resend
    op, tok = signup_verified("vvblur")
    s, d = call(op, "/api/proof", {"pending_token": tok,
                                   "data_base64": sample_png(802, "vvblur1")})
    assert d["status"] == "resubmit" and d["step"] == 3, d
    s, d = call(op, "/api/proof", {"pending_token": tok,
                                   "data_base64": sample_png(800, "vvblur2")})
    assert d["status"] == "approved", d
    print("unsure -> send again -> accept OK")

    # AI down (after one retry) -> owner manual, never fake-accept
    before = vision_calls.count(804)
    op, tok = signup_verified("vvaidown")
    s, d = call(op, "/api/proof", {"pending_token": tok,
                                   "data_base64": sample_png(804, "vvaidown")})
    assert d["status"] == "pending" and d["step"] == 4, d
    assert vision_calls.count(804) - before == 2, vision_calls  # 1 + retry
    print("AI down -> retry once -> owner manual OK")

    # owner bypass + Admin VicVerify analytics; anon denied
    s, d = call(opener(), "/api/admin/analytics")
    assert s == 401, (s, d)
    aop = opener()
    s, d = call(aop, "/api/login", {"identifier": "vic",
                                    "password": "owner-test-pw-123"})
    assert s == 200 and d["is_owner"], d
    s, d = call(aop, "/api/admin/analytics")
    vv = d["analytics"]["vicverify"]
    assert vv["bot"] == "VicVerify" and vv["auto_accepted"] >= 2, vv
    assert vv["auto_declined"] >= 3 and vv["asked_resubmit"] >= 1, vv
    assert vv["sent_to_owner"] >= 1 and vv["recent"], vv
    assert any("VicVerify" in m.get("subject", "") for m in captured), captured
    print("owner bypass + Admin VicVerify card data + notify OK")

    # daemon sweep: queued application missed by instant check
    op, tok = signup_verified("vvdaemon")
    dbc = sqlite3.connect(Path(tmp) / "vicx.db"); dbc.row_factory = sqlite3.Row
    uid = dbc.execute("SELECT id FROM users WHERE username='vvdaemon'").fetchone()["id"]
    proof_path = Path(tmp) / "proofs" / "daemon-proof.png"
    proof_path.parent.mkdir(parents=True, exist_ok=True)
    proof_path.write_bytes(base64.b64decode(sample_png(800, "vvdaemon")))
    dbc.execute("UPDATE users SET status='pending' WHERE id=?", (uid,))
    dbc.execute("INSERT INTO applications(user_id,username,email,proof_path,"
                "status,created_at,verify_state,verify_resubmits) "
                "VALUES(?,?,?,?,?,?,?,0)",
                (uid, "vvdaemon", "vvdaemon@gmail.com", str(proof_path),
                 "pending", time.time(), "queued"))
    dbc.commit(); dbc.close()
    out = subprocess.run([sys.executable, str(ROOT / "tools/vicverify.py"),
                          "--once"], env=env, capture_output=True,
                         text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    dbc = sqlite3.connect(Path(tmp) / "vicx.db")
    st = dbc.execute("SELECT status FROM users WHERE username='vvdaemon'").fetchone()[0]
    dbc.close()
    assert st == "approved", st
    assert (Path(tmp) / "vicverify-status.json").exists()
    print("daemon sweep + heartbeat OK")

    # frontend markers both copies
    pub = (ROOT / "public/index.html").read_text()
    assert pub == (ROOT / "deploy-vercel/index.html").read_text()
    for marker in ("VicVerify verification bot", "an.vicverify",
                   "vicverify_accept_confidence",
                   "figma-full-workspace-hub-import-modern-verify",
                   "send a clearer picture again"):
        assert marker in pub, marker
    # supervision wiring
    assert "ensure_vicverify" in (ROOT / "tools/watchdog.sh").read_text()
    assert "check_vicverify" in (ROOT / "tools/minibot.py").read_text()
    assert (ROOT / "tools/systemd/vicx-vicverify.service").exists()
    print("frontend + supervision wiring OK")
    print("ALL TESTS PASSED")
finally:
    proc.terminate()
    mock.shutdown()
    shutil.rmtree(tmp, ignore_errors=True)
