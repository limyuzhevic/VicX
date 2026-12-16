#!/usr/bin/env python3
"""Sign in with Google: mocked Google tokeninfo + mocked Resend.

Google users STILL verify an email code once: new Google user -> code
auto-sent (Resend direct) -> code entry -> proof -> pending -> owner
approve -> Google login works with NO code again. Existing approved
account first Google link -> code -> verified -> logged in + linked;
next Google login needs no code. Repeat Google click while a code is
outstanding resends nothing (anti-spam one-code). Pending/rejected/
banned stay gated. Wrong audience / unverified email / expired token
rejected. Temp data only.
"""
import base64, http.cookiejar, json, os, re, shutil, sqlite3, subprocess, sys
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
    "tok-verified": {"aud": CLIENT_ID, "iss": "accounts.google.com",
                     "exp": str(int(time.time()) + 3600), "sub": "g-verified-1",
                     "email": "verified@gmail.com", "email_verified": "true",
                     "name": "Verified User"},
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

SENT = []  # mocked Resend deliveries: {to, subject, text}
class Resend(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        assert self.headers.get("Authorization") == "Bearer re_test_mock"
        SENT.append(body)
        out = json.dumps({"id": f"mock-{len(SENT)}"}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out))); self.end_headers()
        self.wfile.write(out)
    def log_message(self, *a): pass

resend = HTTPServer(("127.0.0.1", 0), Resend)
threading.Thread(target=resend.serve_forever, daemon=True).start()

def code_for(email):
    """Latest 6-digit code Resend 'delivered' to this address."""
    msgs = [m for m in SENT if email in m["to"]]
    assert msgs, f"no code email sent to {email}"
    return re.search(r"\b(\d{6})\b", msgs[-1]["text"]).group(1)

def sent_count(email):
    return len([m for m in SENT if email in m["to"]])

tmp = tempfile.mkdtemp(prefix="vicx-google-")
env = {**os.environ, "VICX_DATA_DIR": tmp, "VICX_PORT": "8891",
       "VICX_SEED_OWNER_PASSWORD": "owner-test-pw-123",
       "VICX_KAGGLE_RENDER": "0", "VICX_AI": "0",
       "GOOGLE_CLIENT_ID": CLIENT_ID,
       "VICX_GOOGLE_TOKENINFO_BASE": f"http://127.0.0.1:{mock.server_address[1]}/tokeninfo",
       "RESEND_API_KEY": "re_test_mock",
       "VICX_RESEND_BASE": f"http://127.0.0.1:{resend.server_address[1]}"}
# never let real SMTP creds from the parent env leak into tests
for k in ("SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD"):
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

    # new Google user: STILL gets an emailed code first (auto-sent Resend)
    g = opener()
    s, d = call(g, "/api/auth/google", {"credential": "tok-new"})
    assert s == 200 and d["status"] == "code_required" and d["step"] == 2 and d["pending_token"], d
    assert d["code_sent"] is True and d["username"] == "New_Googler", d
    assert sent_count("newgoogler@gmail.com") == 1, SENT
    token = d["pending_token"]
    s, d = call(g, "/api/me"); assert d["user"] is None  # not logged in yet
    # proof is blocked until the code is entered
    s, d = call(g, "/api/proof", {"pending_token": token, "data_base64": PNG})
    assert s == 400 and "code" in d["error"], d
    # repeat Google click: same outstanding code, NO resend (anti-spam)
    s, d = call(opener(), "/api/auth/google", {"credential": "tok-new"})
    assert s == 200 and d["status"] == "code_required" and d["code_existing"] is True, d
    assert sent_count("newgoogler@gmail.com") == 1, SENT
    token = d["pending_token"]
    # wrong code rejected, right code -> verified -> proof
    s, d = call(g, "/api/verify", {"pending_token": token, "code": "000000"})
    assert s == 400, d
    s, d = call(g, "/api/verify", {"pending_token": token,
                                   "code": code_for("newgoogler@gmail.com")})
    assert s == 200 and d["status"] == "verified", d
    s, d = call(g, "/api/proof", {"pending_token": token, "data_base64": PNG})
    assert s == 200 and d["status"] == "pending", d
    # pending gate: Google login resumes to the "application sent" step
    # (no session, no new code) until the owner approves
    s, d = call(opener(), "/api/auth/google", {"credential": "tok-new"})
    assert s == 200 and d["status"] == "pending" and d["step"] == 4, d
    assert d.get("pending_token"), d
    assert sent_count("newgoogler@gmail.com") == 1, SENT
    print("new google user -> code -> proof -> pending gate OK")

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
    # already code-verified + approved: Google again = straight in, no code
    s, d = call(opener(), "/api/auth/google", {"credential": "tok-new"})
    assert s == 200 and d["status"] == "approved", d
    assert sent_count("newgoogler@gmail.com") == 1, SENT
    print("approved google login + session, no code again OK")

    # existing approved password account links by Gmail and logs in
    db = sqlite3.connect(Path(tmp, "vicx.db")); db.row_factory = sqlite3.Row
    db.execute("INSERT INTO users(username,email,pw_hash,status,created_at,approved_at)"
               " VALUES('approved','approved@gmail.com','x','approved',?,?)",
               (time.time(), time.time()))
    db.execute("INSERT INTO users(username,email,pw_hash,status,created_at,approved_at,banned)"
               " VALUES('banned','banned@gmail.com','x','approved',?,?,1)",
               (time.time(), time.time()))
    db.execute("INSERT INTO users(username,email,pw_hash,status,created_at,email_code_verified_at)"
               " VALUES('verified','verified@gmail.com','x','verified',?,?)",
               (time.time(), time.time()))
    db.commit()
    # existing approved account, FIRST Google link: code required first
    ga = opener()
    s, d = call(ga, "/api/auth/google", {"credential": "tok-approved"})
    assert s == 200 and d["status"] == "code_required" and d["account_status"] == "approved", d
    assert sent_count("approved@gmail.com") == 1, SENT
    s, d2 = call(ga, "/api/me"); assert d2["user"] is None  # no session yet
    row = db.execute("SELECT google_sub,pending_google_sub FROM users WHERE username='approved'").fetchone()
    assert row["google_sub"] is None and row["pending_google_sub"] == "g-approved-1", row
    # entering the code links Google + logs straight in (already approved)
    s, d = call(ga, "/api/verify", {"pending_token": d["pending_token"],
                                    "code": code_for("approved@gmail.com")})
    assert s == 200 and d["status"] == "approved", d
    s, d = call(ga, "/api/me"); assert d["user"]["username"] == "approved", d
    row = db.execute("SELECT google_sub,pending_google_sub,email_code_verified_at"
                     " FROM users WHERE username='approved'").fetchone()
    assert row["google_sub"] == "g-approved-1" and row["pending_google_sub"] is None, row
    assert row["email_code_verified_at"], row
    # next Google login: no code again
    s, d = call(opener(), "/api/auth/google", {"credential": "tok-approved"})
    assert s == 200 and d["status"] == "approved", d
    assert sent_count("approved@gmail.com") == 1, SENT
    # existing verified (pre-proof) account, first link: code before proof
    gv = opener()
    s, d = call(gv, "/api/auth/google", {"credential": "tok-verified"})
    assert s == 200 and d["status"] == "code_required", d
    token = d["pending_token"]
    s, d = call(gv, "/api/proof", {"pending_token": token, "data_base64": PNG})
    assert s == 400 and "code" in d["error"], d
    s, d = call(gv, "/api/verify", {"pending_token": token,
                                    "code": code_for("verified@gmail.com")})
    assert s == 200 and d["status"] == "verified", d
    s, d = call(gv, "/api/proof", {"pending_token": token, "data_base64": PNG})
    assert s == 200 and d["status"] == "pending", d
    # banned stays banned through Google, and gets no code
    s, d = call(opener(), "/api/auth/google", {"credential": "tok-banned"})
    assert s == 403 and "banned" in d["error"], d
    assert sent_count("banned@gmail.com") == 0, SENT
    # outbox rows for Google codes are marked sent via Resend direct
    rows = db.execute("SELECT status FROM verification_outbox").fetchall()
    assert rows and all(r["status"] == "sent" for r in rows), rows
    print("first-link code + link + ban gate OK")

    # admin settings: client ID visible (public), configured flag on
    s, d = call(vic, "/api/admin/secrets")
    assert d["secrets"]["google_configured"] is True, d
    assert d["secrets"]["google_client_id"] == CLIENT_ID, d
    html = (ROOT / "public/index.html").read_text()
    for needle in ("accounts.google.com/gsi/client", "/api/auth/google",
                   "Google Sign-In client ID", "https://vicx-pi.vercel.app",
                   "setup needed", "code_required", "Verify your Gmail"):
        assert needle in html, needle
    assert (ROOT / "deploy-vercel/index.html").read_text() == html
    print("admin field + GIS button + setup instructions OK")
    print("ALL GOOGLE AUTH TESTS PASSED")
finally:
    proc.terminate()
    mock.shutdown(); resend.shutdown()
    shutil.rmtree(tmp, ignore_errors=True)
