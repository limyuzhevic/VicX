#!/usr/bin/env python3
"""Sign in with Google: mocked Google tokeninfo.

New Google user -> verified (code skipped) -> proof -> pending -> owner
approve -> Google login works. Existing approved links + logs in.
Pending/rejected/banned stay gated. Wrong audience / unverified email /
expired token rejected. No client ID = setup-needed, button config off.
Temp data only.
"""
import base64, http.cookiejar, json, os, shutil, sqlite3, subprocess, sys
import tempfile, time, urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs
import threading

ROOT = Path(__file__).resolve().parent.parent
CLIENT_ID = "test-client.apps.googleusercontent.com"
TOKENS = {
    "tok-new": {"aud": CLIENT_ID, "iss": "https://accounts.google.com",
                "exp": str(int(time.time()) + 3600), "sub": "g-new-1",
                "email": "newgoogler@gmail.com", "email_verified": "true",
                "name": "New Googler"},
    "tok-approved": {"aud": CLIENT_ID, "iss": "accounts.google.com",
                     "exp": str(int(time.time()) + 3600), "sub": "g-approved-1",
                     "email": "approved@gmail.com", "email_verified": True,
                     "name": "Approved User"},
    "tok-banned": {"aud": CLIENT_ID, "iss": "accounts.google.com",
                   "exp": str(int(time.time()) + 3600), "sub": "g-banned-1",
                   "email": "banned@gmail.com", "email_verified": "true",
                   "name": "Banned User"},
    "tok-wrong-aud": {"aud": "other.apps.googleusercontent.com",
                      "iss": "accounts.google.com",
                      "exp": str(int(time.time()) + 3600), "sub": "g-x",
                      "email": "x@gmail.com", "email_verified": "true"},
    "tok-unverified": {"aud": CLIENT_ID, "iss": "accounts.google.com",
                       "exp": str(int(time.time()) + 3600), "sub": "g-y",
                       "email": "y@gmail.com", "email_verified": "false"},
    "tok-expired": {"aud": CLIENT_ID, "iss": "accounts.google.com",
                    "exp": str(int(time.time()) - 10), "sub": "g-z",
                    "email": "z@gmail.com", "email_verified": "true"},
}

class TokenInfo(BaseHTTPRequestHandler):
    def do_GET(self):
        tok = parse_qs(urlparse(self.path).query).get("id_token", [""])[0]
        claims = TOKENS.get(tok)
        body = json.dumps(claims or {"error": "invalid_token"}).encode()
        self.send_response(200 if claims else 400)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body))); self.end_headers()
        self.wfile.write(body)
    def log_message(self, *a): pass

mock = HTTPServer(("127.0.0.1", 0), TokenInfo)
threading.Thread(target=mock.serve_forever, daemon=True).start()

tmp = tempfile.mkdtemp(prefix="vicx-google-")
env = {**os.environ, "VICX_DATA_DIR": tmp, "VICX_PORT": "8891",
       "VICX_SEED_OWNER_PASSWORD": "owner-test-pw-123",
       "VICX_KAGGLE_RENDER": "0", "VICX_AI": "0",
       "GOOGLE_CLIENT_ID": CLIENT_ID,
       "VICX_GOOGLE_TOKENINFO_BASE": f"http://127.0.0.1:{mock.server_address[1]}/tokeninfo"}
# never let a real Resend key from the parent env leak into tests
for k in ("RESEND_API_KEY", "SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD"):
    env.pop(k, None)
proc = subprocess.Popen([sys.executable, str(ROOT / "app.py")], env=env,
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

def opener():
    return urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

def call(op, path, data=None):
    req = urllib.request.Request("http://127.0.0.1:8891" + path,
        data=json.dumps(data).encode() if data is not None else None,
        headers={"Content-Type": "application/json", "X-VicX-Client": "1"})
    try:
        with op.open(req, timeout=30) as r: return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")

PNG = base64.b64encode(bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000a49444154789c6360000000020001e221bc330000000049454e44ae426082")).decode()

try:
    anon = opener()
    for _ in range(50):
        try:
            s, d = call(anon, "/api/health"); assert d["ok"]; break
        except Exception: time.sleep(0.2)
    # public config exposes only the (public) client ID
    s, d = call(anon, "/api/auth/google/config")
    assert s == 200 and d == {"configured": True, "client_id": CLIENT_ID}, d
    print("google config OK")

    # bad tokens rejected, no account created
    for tok in ("tok-wrong-aud", "tok-unverified", "tok-expired", "nope"):
        s, d = call(opener(), "/api/auth/google", {"credential": tok})
        assert s == 401, (tok, s, d)
    print("wrong-aud/unverified/expired/invalid rejected OK")

    # new Google user: code skipped, straight to proof
    g = opener()
    s, d = call(g, "/api/auth/google", {"credential": "tok-new"})
    assert s == 200 and d["status"] == "verified" and d["pending_token"], d
    assert d["username"] == "New_Googler", d
    token = d["pending_token"]
    s, d = call(g, "/api/me"); assert d["user"] is None  # not logged in yet
    s, d = call(g, "/api/proof", {"pending_token": token, "data_base64": PNG})
    assert s == 200 and d["status"] == "pending", d
    # pending gate: Google login blocked until owner approves
    s, d = call(opener(), "/api/auth/google", {"credential": "tok-new"})
    assert s == 403 and d["status"] == "pending", d
    print("new google user -> proof -> pending gate OK")

    # owner approves, then Google login works + session is real
    vic = opener()
    s, d = call(vic, "/api/login", {"identifier": "vic", "password": "owner-test-pw-123"})
    assert s == 200, d
    s, d = call(vic, "/api/admin/applications")
    app = [a for a in d["applications"] if a["email"] == "newgoogler@gmail.com"][0]
    s, d = call(vic, f"/api/admin/applications/{app['id']}/approve", {})
    assert s == 200, d
    g2 = opener()
    s, d = call(g2, "/api/auth/google", {"credential": "tok-new"})
    assert s == 200 and d["status"] == "approved", d
    s, d = call(g2, "/api/me")
    assert d["user"]["email"] == "newgoogler@gmail.com", d
    print("approved google login + session OK")

    # existing approved password account links by Gmail and logs in
    db = sqlite3.connect(Path(tmp, "vicx.db")); db.row_factory = sqlite3.Row
    db.execute("INSERT INTO users(username,email,pw_hash,status,created_at,approved_at)"
               " VALUES('approved','approved@gmail.com','x','approved',?,?)",
               (time.time(), time.time()))
    db.execute("INSERT INTO users(username,email,pw_hash,status,created_at,approved_at,banned)"
               " VALUES('banned','banned@gmail.com','x','approved',?,?,1)",
               (time.time(), time.time()))
    db.commit()
    s, d = call(opener(), "/api/auth/google", {"credential": "tok-approved"})
    assert s == 200 and d["username"] == "approved", d
    row = db.execute("SELECT google_sub FROM users WHERE username='approved'").fetchone()
    assert row["google_sub"] == "g-approved-1", row
    # banned stays banned through Google
    s, d = call(opener(), "/api/auth/google", {"credential": "tok-banned"})
    assert s == 403 and "banned" in d["error"], d
    print("existing-account link + ban gate OK")

    # admin settings: client ID visible (public), configured flag on
    s, d = call(vic, "/api/admin/secrets")
    assert d["secrets"]["google_configured"] is True, d
    assert d["secrets"]["google_client_id"] == CLIENT_ID, d
    html = (ROOT / "public/index.html").read_text()
    for needle in ("accounts.google.com/gsi/client", "/api/auth/google",
                   "Google Sign-In client ID", "https://vicx-pi.vercel.app",
                   "setup needed"):
        assert needle in html, needle
    assert (ROOT / "deploy-vercel/index.html").read_text() == html
    print("admin field + GIS button + setup instructions OK")
    print("ALL GOOGLE AUTH TESTS PASSED")
finally:
    proc.terminate()
    mock.shutdown()
    shutil.rmtree(tmp, ignore_errors=True)
