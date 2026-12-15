#!/usr/bin/env python3
"""Verification anti-spam: one auto-sent code per signup; asking again
-> 30-min cooldown + 'Check your email'; spamming again -> 24h lock.
Blocked asks queue nothing and don't invalidate the emailed code.
Honeypot + too-fast form timing blocked. Other email on same IP OK."""
import http.cookiejar, json, os, shutil, sqlite3, subprocess, sys
import tempfile, time, urllib.request, urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
tmp = tempfile.mkdtemp(prefix="vicx-spam-")
env = {**os.environ, "VICX_DATA_DIR": tmp, "VICX_PORT": "8886",
       "VICX_KAGGLE_RENDER": "0", "VICX_AI": "0"}
proc = subprocess.Popen([sys.executable, str(ROOT / "app.py")], env=env,
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
def opener():
    return urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
def call(op, path, data=None):
    req = urllib.request.Request("http://127.0.0.1:8886" + path,
        data=json.dumps(data).encode() if data is not None else None,
        headers={"Content-Type": "application/json", "X-VicX-Client": "1"})
    try:
        with op.open(req, timeout=30) as r: return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")
try:
    user = opener()
    for _ in range(50):
        try:
            s, d = call(user, "/api/health"); assert d["ok"]; break
        except Exception: time.sleep(0.2)
    # honeypot + too-fast timing blocked, nothing created
    s, d = call(user, "/api/signup", {"username": "botone",
                "email": "botone@gmail.com", "password": "password123",
                "website": "http://spam.example", "form_age_ms": 5000})
    assert s == 429, (s, d)
    s, d = call(user, "/api/signup", {"username": "bottwo",
                "email": "bottwo@gmail.com", "password": "password123",
                "website": "", "form_age_ms": 100})
    assert s == 429, (s, d)
    print("honeypot + timing check OK")
    # signup sends exactly one code
    s, d = call(user, "/api/signup", {"username": "spamuser",
                "email": "spamuser@gmail.com", "password": "password123",
                "website": "", "form_age_ms": 5000})
    assert s == 200, d
    token = d["pending_token"]
    db = sqlite3.connect(Path(tmp, "vicx.db")); db.row_factory = sqlite3.Row
    assert db.execute("SELECT COUNT(*) FROM verification_outbox").fetchone()[0] == 1
    code = db.execute("SELECT code FROM verification_outbox").fetchone()[0]
    print("one code queued OK")
    # 2nd ask: 30-min cooldown, check-email message, nothing new queued
    s, d = call(user, "/api/resend-code", {"pending_token": token})
    assert s == 429 and d["cooldown_level"] == "cooldown", (s, d)
    assert 1500 < d["retry_after"] <= 1800, d
    assert "Code already sent" in d["error"] and "check your email" in d["error"].lower() \
        and "spam folder" in d["error"], d
    assert db.execute("SELECT COUNT(*) FROM verification_outbox").fetchone()[0] == 1
    print("2nd ask -> 30-min cooldown OK")
    # 3rd ask (spamming): 24h lock
    s, d = call(user, "/api/resend-code", {"pending_token": token})
    assert s == 429 and d["cooldown_level"] == "locked", (s, d)
    assert d["retry_after"] > 86000 and "check your email" in d["error"].lower(), d
    # signup again with same email also locked, still nothing queued
    s, d = call(user, "/api/signup", {"username": "spamuser2",
                "email": "spamuser@gmail.com", "password": "password123",
                "website": "", "form_age_ms": 5000})
    assert s == 429 and d["cooldown_level"] == "locked", (s, d)
    assert db.execute("SELECT COUNT(*) FROM verification_outbox").fetchone()[0] == 1
    print("spamming -> 24h lock OK")
    # the code already emailed still verifies (lock only stops MORE codes)
    s, d = call(user, "/api/verify", {"pending_token": token, "code": code})
    assert s == 200, (s, d)
    print("original code still verifies OK")
    # different email on same IP can still sign up (IP not nuked by one spammer)
    s, d = call(user, "/api/signup", {"username": "normaluser",
                "email": "normaluser@gmail.com", "password": "password123",
                "website": "", "form_age_ms": 5000})
    assert s == 200, (s, d)
    print("other email same IP OK")
    # sender claim still single: checker claims each pending once only
    out = subprocess.run([sys.executable, str(ROOT / "tools/check_verification_outbox.py")],
                         env=env, capture_output=True, text=True)
    claimed = json.loads(out.stdout)
    assert len(claimed) == 2, claimed  # spamuser + normaluser, one each
    out2 = subprocess.run([sys.executable, str(ROOT / "tools/check_verification_outbox.py")],
                          env=env, capture_output=True, text=True)
    assert json.loads(out2.stdout) == [], out2.stdout
    print("sender claims once, no duplicates OK")
    print("ALL VERIFICATION SPAM TESTS PASSED")
finally:
    proc.terminate()
    shutil.rmtree(tmp, ignore_errors=True)
