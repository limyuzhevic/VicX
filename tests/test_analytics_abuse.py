#!/usr/bin/env python3
"""Admin analytics (owner-only, live DB numbers) + verification
anti-abuse: one pending code per email (supersede), 30-min resend
cooldown, max 3 codes/day per email, atomic claim/mark-sent."""
import http.cookiejar, json, os, shutil, sqlite3, subprocess, sys
import tempfile, time, urllib.request, urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
tmp = tempfile.mkdtemp(prefix="vicx-analytics-")
env = {**os.environ, "VICX_DATA_DIR": tmp, "VICX_PORT": "8885",
       "VICX_KAGGLE_RENDER": "0", "VICX_AI": "0",
       "VICX_SEED_OWNER_PASSWORD": "owner-test-pw-123"}
proc = subprocess.Popen([sys.executable, str(ROOT / "app.py")], env=env,
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
def opener():
    return urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
def call(op, path, data=None):
    req = urllib.request.Request("http://127.0.0.1:8885" + path,
        data=json.dumps(data).encode() if data is not None else None,
        headers={"Content-Type": "application/json", "X-VicX-Client": "1"})
    try:
        with op.open(req, timeout=30) as r: return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")
try:
    vic, anon, user = opener(), opener(), opener()
    for _ in range(50):
        try:
            s, d = call(vic, "/api/health"); assert d["ok"]; break
        except Exception: time.sleep(0.2)
    # signup queues exactly one code
    s, d = call(user, "/api/signup", {"username": "abuseuser",
                "email": "abuseuser@gmail.com", "password": "password123"})
    assert s == 200, d
    token = d["pending_token"]
    db = sqlite3.connect(Path(tmp, "vicx.db")); db.row_factory = sqlite3.Row
    rows = db.execute("SELECT * FROM verification_outbox").fetchall()
    assert len(rows) == 1 and rows[0]["status"] == "pending_send", rows
    print("signup queues one code OK")
    # immediate resend blocked by 30-min cooldown, no new entry
    s, d = call(user, "/api/resend-code", {"pending_token": token})
    assert s == 429 and d["retry_after"] > 1500 and "check your email" in d["error"].lower(), (s, d)
    assert db.execute("SELECT COUNT(*) FROM verification_outbox").fetchone()[0] == 1
    print("resend cooldown OK")
    # age the entry past cooldown -> resend supersedes old, one pending
    db.execute("UPDATE verification_outbox SET created_at=created_at-400")
    db.execute("UPDATE verification_guard SET cooldown_until=0,locked_until=NULL,strikes=0"); db.commit()
    s, d = call(user, "/api/resend-code", {"pending_token": token})
    assert s == 200, d
    st = [r[0] for r in db.execute("SELECT status FROM verification_outbox ORDER BY id")]
    assert st == ["superseded", "pending_send"], st
    print("new code supersedes old, one pending OK")
    # daily cap: fake 3 codes today for this email -> resend + signup blocked
    db.execute("UPDATE verification_outbox SET created_at=?", (time.time() - 400,))
    db.execute("UPDATE verification_guard SET cooldown_until=0,locked_until=NULL,strikes=0")
    db.execute("INSERT INTO verification_outbox(user_id,username,email,code,status,created_at,expires_at)"
               " VALUES(1,'x','abuseuser@gmail.com','000000','sent',?,?)",
               (time.time() - 400, time.time() + 500)); db.commit()
    s, d = call(user, "/api/resend-code", {"pending_token": token})
    assert s == 429, (s, d)
    print("max 3 codes/day per email OK")
    # atomic claim: checker claims latest only, second run claims nothing
    out = subprocess.run([sys.executable, str(ROOT / "tools/check_verification_outbox.py")],
                         env=env, capture_output=True, text=True)
    claimed = json.loads(out.stdout)
    assert len(claimed) == 1 and claimed[0]["email"] == "abuseuser@gmail.com", claimed
    out2 = subprocess.run([sys.executable, str(ROOT / "tools/check_verification_outbox.py")],
                          env=env, capture_output=True, text=True)
    assert json.loads(out2.stdout) == [], out2.stdout
    cid = claimed[0]["id"]
    m1 = subprocess.run([sys.executable, str(ROOT / "tools/mark_verification_sent.py"), str(cid)],
                        env=env, capture_output=True, text=True)
    m2 = subprocess.run([sys.executable, str(ROOT / "tools/mark_verification_sent.py"), str(cid)],
                        env=env, capture_output=True, text=True)
    assert "marked sent" in m1.stdout and "not pending" in m2.stdout, (m1.stdout, m2.stdout)
    print("atomic claim + mark-sent, no duplicates OK")
    # analytics: anon denied, owner gets live numbers
    s, d = call(anon, "/api/admin/analytics"); assert s == 401, (s, d)
    s, d = call(user, "/api/admin/analytics"); assert s == 401, (s, d)
    s, d = call(vic, "/api/login", {"identifier": "vic", "password": "owner-test-pw-123"})
    assert s == 200, d
    # seed some activity directly
    now = time.time()
    uid = db.execute("SELECT id FROM users WHERE username='abuseuser'").fetchone()[0]
    db.execute("INSERT INTO render_jobs(user_id,engine,status,backend,created_at,updated_at)"
               " VALUES(?,'vic','done','colab_gpu',?,?)", (uid, now, now))
    db.execute("INSERT INTO render_jobs(user_id,engine,status,backend,created_at,updated_at)"
               " VALUES(?,'vic','queued_colab_gpu','colab_gpu',?,?)", (uid, now, now))
    db.execute("INSERT INTO render_jobs(user_id,engine,status,backend,created_at,updated_at)"
               " VALUES(?,'light','failed','cpu_fallback',?,?)", (uid, now, now))
    db.execute("INSERT INTO unlock_events(user_id,created_at,unlock_until) VALUES(?,?,?)",
               (uid, now, now + 86400))
    db.execute("INSERT INTO chats(user_id,title,created_at,updated_at) VALUES(?,'t',?,?)", (uid, now, now))
    chat = db.execute("SELECT MAX(id) FROM chats").fetchone()[0]
    db.execute("INSERT INTO messages(chat_id,role,text,created_at) VALUES(?,'assistant','hi',?)", (chat, now))
    db.execute("INSERT INTO imported_characters(user_id,username,created_at,items_downloaded)"
               " VALUES(?,'someone',?,3)", (uid, now))
    db.commit()
    s, d = call(vic, "/api/admin/analytics"); assert s == 200, d
    a = d["analytics"]
    assert a["users"]["total"] == 2 and a["users"]["signups_today"] >= 1, a["users"]
    assert a["videos"]["total"] == 3 and a["videos"]["done"] == 1 \
        and a["videos"]["failed"] == 1 and a["videos"]["queue_length"] == 1, a["videos"]
    assert a["videos"]["gpu_jobs"] == 2 and a["videos"]["cpu_jobs"] == 1, a["videos"]
    assert a["unlocks"]["today"] == 1 and a["unlocks"]["total"] == 1, a["unlocks"]
    assert a["activity"]["ai_messages"] == 1 and a["activity"]["imports"] == 1, a["activity"]
    assert a["top_users"][0]["username"] == "abuseuser" and a["top_users"][0]["videos"] == 3, a["top_users"]
    assert len(a["last_14_days"]) == 14 and a["last_14_days"][-1]["videos"] == 3, a["last_14_days"]
    assert "system" in a and "tunnel_url" in a["system"], a["system"]
    print("analytics owner-only + live numbers OK")
    print("ALL ANALYTICS+ABUSE TESTS PASSED")
finally:
    proc.terminate()
    shutil.rmtree(tmp, ignore_errors=True)
