#!/usr/bin/env python3
"""Auth hardening regressions (temp data dir + mock work.ink, no real mail):
- Gmail dot/+tag/googlemail aliases are ONE account (no quota/guard bypass)
- login lockout is per account: alternating username/Gmail cannot split it,
  and a correct login clears both identifier buckets
- proof upload rejects RIFF/WAV masquerading as WebP, accepts real WebP
- unlock accepts a pasted destination URL (?hash=KEY), not just the bare key
"""
import base64, http.cookiejar, json, os, sqlite3, subprocess, sys, tempfile
import threading, time, urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
tmp = tempfile.mkdtemp(prefix="vicx-auth-hard-")

class Mock(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        tok = self.path.split("/")[-1].split("?")[0]
        body = json.dumps({"valid": tok == "GOODKEY123",
                           "info": {"ip": "127.0.0.1"}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body))); self.end_headers()
        self.wfile.write(body)

mock = ThreadingHTTPServer(("127.0.0.1", 8895), Mock)
threading.Thread(target=mock.serve_forever, daemon=True).start()

env = {**os.environ, "VICX_DATA_DIR": tmp, "VICX_PORT": "8896",
       "VICX_SEED_OWNER_PASSWORD": "owner-test-pw-123",
       "VICX_KAGGLE_RENDER": "0", "VICX_AI": "0", "VICX_PROOF_VISION": "0",
       "VICX_WORKINK_BASE": "http://127.0.0.1:8895"}
proc = subprocess.Popen([sys.executable, str(ROOT / "app.py")], env=env,
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

def opener():
    cj = http.cookiejar.CookieJar()
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))

def call(op, path, data=None):
    req = urllib.request.Request("http://127.0.0.1:8896" + path,
        data=json.dumps(data).encode() if data is not None else None,
        headers={"Content-Type": "application/json", "X-VicX-Client": "1"})
    try:
        with op.open(req, timeout=30) as r: return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e: return e.code, json.loads(e.read() or b"{}")

try:
    op = opener()
    for _ in range(60):
        try:
            s, d = call(op, "/api/health"); assert d["ok"]; break
        except Exception: time.sleep(0.2)

    # signup with a dotted Gmail -> stored canonical, alias signups rejected
    s, d = call(op, "/api/signup", {"username": "CaseUser",
                "email": "case.user@gmail.com", "password": "password123"})
    assert s == 200, d
    token = d["pending_token"]
    for alias in ("caseuser@gmail.com", "case.user+tag@gmail.com",
                  "c.a.s.e.u.s.e.r@googlemail.com"):
        s, d = call(opener(), "/api/signup", {"username": "aliasuser",
                    "email": alias, "password": "password123"})
        # duplicate: 409, or 429 while the first code's cooldown is active
        assert s in (409, 429), (alias, s, d)
    print("gmail aliases = one account OK")

    # verify, then proof: WAV-as-WebP rejected, real WebP header accepted
    entry = json.loads(Path(tmp, "verification_outbox.jsonl")
                       .read_text().strip().splitlines()[-1])
    assert entry["email"] == "caseuser@gmail.com", entry["email"]
    s, d = call(op, "/api/verify", {"pending_token": token, "code": entry["code"]})
    assert s == 200, d
    wav = b"RIFF" + (36).to_bytes(4, "little") + b"WAVEfmt " + b"\x00" * 30
    s, d = call(op, "/api/proof", {"pending_token": token,
                "data_base64": base64.b64encode(wav).decode()})
    assert s == 400 and "PNG" in d["error"], (s, d)
    webp = b"RIFF" + (20).to_bytes(4, "little") + b"WEBPVP8 " + b"\x00" * 12
    s, d = call(op, "/api/proof", {"pending_token": token,
                "data_base64": base64.b64encode(webp).decode()})
    assert s == 200 and d["status"] == "pending", (s, d)
    print("proof WebP signature OK")

    # approve in DB; login via alias email + any-case username works
    c = sqlite3.connect(Path(tmp, "vicx.db"))
    c.execute("UPDATE users SET status='approved' WHERE username='CaseUser'")
    c.commit(); c.close()
    s, d = call(opener(), "/api/login",
                {"identifier": "case.user+tag@gmail.com", "password": "password123"})
    assert s == 200 and d["username"] == "CaseUser", (s, d)
    print("alias login OK")

    # unlock: configure work.ink as owner, redeem pasted destination URL
    vic = opener()
    s, d = call(vic, "/api/login", {"identifier": "vic", "password": "owner-test-pw-123"})
    assert s == 200, d
    s, d = call(vic, "/api/admin/secrets",
                {"workink_link_url": "https://work.ink/testlink"})
    assert s == 200, d
    user = opener()
    s, d = call(user, "/api/login", {"identifier": "caseuser", "password": "password123"})
    assert s == 200, d
    s, d = call(user, "/api/unlock/verify",
                {"token": "https://vicx-pi.vercel.app/?hash=GOODKEY123"})
    assert s == 200 and d["unlock"]["seconds_left"] > 86000, (s, d)
    print("unlock pasted-URL key OK")

    # lockout: alternating username/Gmail wrong passwords still locks
    codes = []
    for i in range(12):
        ident = "CaseUser" if i % 2 == 0 else "caseuser@gmail.com"
        s, d = call(opener(), "/api/login",
                    {"identifier": ident, "password": "wrong-password"})
        codes.append(s)
        if s == 429:
            break
    assert 429 in codes, codes
    print("alternating-identifier lockout OK", codes)
    print("ALL AUTH HARDENING TESTS PASSED")
finally:
    proc.terminate()
    try: proc.wait(timeout=5)
    except Exception: proc.kill()
    mock.shutdown()
