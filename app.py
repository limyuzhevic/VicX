#!/usr/bin/env python3
"""VicX — full working local app. Python stdlib only (http.server + sqlite3).

Real: SQLite dataset on this computer, hashed passwords, email-code step
(code generated/stored hashed; delivered via SMTP/Resend if configured, else
written to a local owner outbox — never fake-sent), subscription-proof upload,
owner approval queue, persisted chats, both engines detected on this machine,
persisted render jobs with a one-at-a-time worker invoking the real engines'
script/validation pipeline stages.
Render jobs run on Colab GPU (Muse-operated notebook per job; no Colab API)
with CPU-cores fallback when the GPU is full ("GPU on queue — using CPU
cores"). Kaggle path remains available via VICX_RENDER_BACKEND=kaggle;
verification codes are queued for atlas to personally email from
vicx@muse.ai (Muse Mail). Public hosting: Vercel frontend rewrites /api/*
to this backend via a Cloudflare tunnel (see README 'Public hosting').
All gates are enforced server-side; per-user limit 5 videos / rolling 24h
(owner exempt).
"""
import base64, hashlib, hmac, json, os, re, secrets, smtplib, sqlite3, subprocess
import shutil, threading, time, urllib.request
import features
from email.message import EmailMessage
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from http.cookies import SimpleCookie
from pathlib import Path
from urllib.parse import urlparse, parse_qs

ROOT = Path(__file__).resolve().parent
DATA = Path(os.environ.get("VICX_DATA_DIR", ROOT / "data"))
PUBLIC = ROOT / "public"
HOME = Path.home()
VIC_ENGINE = Path(os.environ.get("VICX_VIC_ENGINE", HOME / "workspace/vic-engine"))
VIC_LIGHT = Path(os.environ.get("VICX_VIC_LIGHT", HOME / "workspace/vic-engine-light"))
PORT = int(os.environ.get("VICX_PORT", "8765"))
HOST = os.environ.get("VICX_HOST", "127.0.0.1")
# --- public hosting config (env-driven) ---
DAILY_VIDEO_LIMIT = int(os.environ.get("VICX_DAILY_VIDEO_LIMIT", "5"))
# CORS: comma list, e.g. "https://vicx.vercel.app,http://127.0.0.1:8765".
# Default: localhost only. With Vercel rewrites the browser is same-origin and
# CORS is not needed; set this only for a cross-origin frontend.
CORS_ORIGINS = [x.strip().rstrip("/") for x in os.environ.get(
    "VICX_CORS_ORIGINS", "http://127.0.0.1:8765,http://localhost:8765").split(",") if x.strip()]
# Cookie mode: "lax" (same-site via Vercel rewrite, default) or "none"
# (cross-site frontend; forces Secure). VICX_COOKIE_SECURE=1 adds Secure to Lax.
COOKIE_SAMESITE = os.environ.get("VICX_COOKIE_SAMESITE", "lax").lower()
COOKIE_SECURE = COOKIE_SAMESITE == "none" or os.environ.get("VICX_COOKIE_SECURE") == "1"
# Trust X-Forwarded-For for client IP (set 1 only behind the tunnel/proxy,
# otherwise rate limits would all share the tunnel's 127.0.0.1).
TRUST_PROXY = os.environ.get("VICX_TRUST_PROXY") == "1"
MAX_BODY = 8 * 1024 * 1024  # proof picture 5MB -> ~6.7MB base64

RULES = {
    "santa": ("Santa hears you", "In this town, every time someone says Merry Christmas, Santa appears right behind them. Holly says Merry Christmas to Pip, and Santa pops up behind her. She turns around, but he is gone. Then Pip says it, and Santa appears behind Pip holding a tiny bell. Mrs Claus laughs and says he has been doing this all December. Holly whispers Merry Christmas one more time, and Santa appears with hot cocoa for everyone."),
    "backwards": ("Backwards Tuesdays", "In this town, on Tuesdays everyone can only walk backwards. Milo tries to walk to school and bumps into Mia, who is also walking backwards. The Mayor announces backwards Tuesday is cancelled, but he says it while walking backwards into a fountain. Teacher makes the whole class moonwalk into the classroom. Milo decides backwards Tuesdays are actually the best day of the week."),
    "quiet": ("The mayor says quiet", "In this town, every time the Mayor says quiet, everyone falls asleep. The Mayor opens the town meeting and says quiet please, and the whole room snores. Ben wakes up and asks what happened. The Mayor says quiet again, and Ben falls asleep face first into a cake. Zoe tapes the Mayor's mouth shut, and the town finally stays awake."),
}

# ---------- storage ----------
def db():
    DATA.mkdir(parents=True, exist_ok=True)
    (DATA / "proofs").mkdir(exist_ok=True); (DATA / "jobs").mkdir(exist_ok=True)
    c = sqlite3.connect(DATA / "vicx.db"); c.row_factory = sqlite3.Row
    c.executescript("""
    CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, username TEXT UNIQUE COLLATE NOCASE,
      email TEXT UNIQUE COLLATE NOCASE, pw_hash TEXT, status TEXT, ip_hash TEXT,
      code_hash TEXT, code_expires REAL, pending_token_hash TEXT, proof_path TEXT,
      created_at REAL, approved_at REAL);
    CREATE TABLE IF NOT EXISTS applications(id INTEGER PRIMARY KEY, user_id INTEGER,
      username TEXT, email TEXT, proof_path TEXT, status TEXT, created_at REAL, decided_at REAL);
    CREATE TABLE IF NOT EXISTS sessions(token_hash TEXT PRIMARY KEY, user_id INTEGER,
      is_admin INTEGER DEFAULT 0, expires REAL);
    CREATE TABLE IF NOT EXISTS chats(id INTEGER PRIMARY KEY, user_id INTEGER, title TEXT,
      engine TEXT DEFAULT 'vic', created_at REAL, updated_at REAL);
    CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY, chat_id INTEGER, role TEXT,
      text TEXT, created_at REAL);
    CREATE TABLE IF NOT EXISTS render_jobs(id INTEGER PRIMARY KEY, user_id INTEGER, chat_id INTEGER,
      engine TEXT, rule TEXT, prompt TEXT, status TEXT, stage TEXT, log TEXT,
      output_path TEXT, video_path TEXT, created_at REAL, updated_at REAL);
    """)
    c.execute("""CREATE TABLE IF NOT EXISTS verification_outbox(id INTEGER PRIMARY KEY,
      user_id INTEGER, username TEXT, email TEXT, code TEXT, status TEXT,
      created_at REAL, expires_at REAL, sent_at REAL)""")
    c.execute('''CREATE TABLE IF NOT EXISTS imported_characters(id INTEGER PRIMARY KEY,
      user_id INTEGER, roblox_user_id INTEGER, username TEXT, display_name TEXT,
      thumbnail TEXT, assets_json TEXT, set_json TEXT, items_downloaded INTEGER DEFAULT 0,
      items_pending INTEGER DEFAULT 0, import_note TEXT, created_at REAL)''')
    ucols=[r[1] for r in c.execute("PRAGMA table_info(users)")]
    for col,typ in (("unlock_until","REAL"),("workink_key_hash","TEXT"),
                    ("banned","INTEGER DEFAULT 0"),("timeout_until","REAL"),
                    ("timeout_reason","TEXT"),("priority","INTEGER DEFAULT 0"),
                    ("is_owner","INTEGER DEFAULT 0"),("last_login","REAL"),
                    ("google_sub","TEXT"),("email_code_verified_at","REAL"),
                    ("pending_google_sub","TEXT")):
        if col not in ucols: c.execute(f"ALTER TABLE users ADD COLUMN {col} {typ}")
    if "email_code_verified_at" not in ucols:
        # One-time backfill when the column first appears: accounts that
        # already entered a code (password signup, no Google link yet) and
        # Google accounts already approved under the old skip-code flow are
        # code-verified. Google verified/pending accounts from that flow
        # are NOT backfilled — they still owe a code before approval/login.
        c.execute("UPDATE users SET email_code_verified_at=COALESCE(created_at,?) "
                  "WHERE status IN ('verified','pending','approved') "
                  "AND (google_sub IS NULL OR status='approved')", (time.time(),))
    c.execute("""CREATE TABLE IF NOT EXISTS ai_activity(id INTEGER PRIMARY KEY,
      chat_id INTEGER, user_id INTEGER, run_id TEXT, job_id INTEGER,
      kind TEXT, status TEXT, title TEXT, detail TEXT, created_at REAL)""")
    c.execute('''CREATE TABLE IF NOT EXISTS folders(id INTEGER PRIMARY KEY,
      user_id INTEGER, name TEXT, collapsed INTEGER DEFAULT 0,
      created_at REAL, updated_at REAL)''')
    ccols=[r[1] for r in c.execute("PRAGMA table_info(chats)")]
    if "folder_id" not in ccols:
        c.execute("ALTER TABLE chats ADD COLUMN folder_id INTEGER")
    for col,typ in (("display_name","TEXT"),("avatar_color","TEXT"),
                    ("theme","TEXT DEFAULT 'black'"),("accent","TEXT DEFAULT 'sky'")):
        if col not in ucols: c.execute(f"ALTER TABLE users ADD COLUMN {col} {typ}")
    c.execute('''CREATE TABLE IF NOT EXISTS notebook_deletions(id INTEGER PRIMARY KEY,
      job_id INTEGER, chat_id INTEGER, kind TEXT, ref TEXT, status TEXT,
      detail TEXT, created_at REAL)''')
    c.execute('''CREATE TABLE IF NOT EXISTS admin_actions(id INTEGER PRIMARY KEY,
      action TEXT, target_user_id INTEGER, target_username TEXT, detail TEXT, created_at REAL)''')
    c.execute('''CREATE TABLE IF NOT EXISTS unlock_events(id INTEGER PRIMARY KEY,
      user_id INTEGER, created_at REAL, unlock_until REAL)''')
    vcols=[r[1] for r in c.execute("PRAGMA table_info(verification_outbox)")]
    for col,typ in (("ip_hash","TEXT"),("claimed_at","REAL")):
        if col not in vcols:
            c.execute(f"ALTER TABLE verification_outbox ADD COLUMN {col} {typ}")
    c.execute('''CREATE TABLE IF NOT EXISTS verification_guard(
      key TEXT PRIMARY KEY, kind TEXT, strikes INTEGER DEFAULT 0,
      cooldown_until REAL, locked_until REAL, last_send_at REAL,
      last_attempt_at REAL, updated_at REAL)''')
    # Existing repeat offenders: >=3 codes queued in 24h for one email
    # (or >=5 from one IP) start locked for 24h from their last code.
    # Generic rule, no account named. Verify still works with the code
    # already emailed; only asking for MORE codes is locked.
    _now=time.time()
    for _em,_last in c.execute(
        "SELECT lower(email),MAX(created_at) FROM verification_outbox "
        "WHERE created_at>? GROUP BY lower(email) HAVING COUNT(*)>=3",(_now-86400,)):
        c.execute("INSERT OR IGNORE INTO verification_guard"
                  "(key,kind,strikes,cooldown_until,locked_until,last_send_at,updated_at) "
                  "VALUES(?,?,?,?,?,?,?)",
                  ("email:"+_em,"email",2,_last+86400,_last+86400,_last,_now))
    for _ip,_last in c.execute(
        "SELECT ip_hash,MAX(created_at) FROM verification_outbox "
        "WHERE created_at>? AND ip_hash IS NOT NULL "
        "GROUP BY ip_hash HAVING COUNT(*)>=5",(_now-86400,)):
        c.execute("INSERT OR IGNORE INTO verification_guard"
                  "(key,kind,strikes,cooldown_until,locked_until,last_send_at,updated_at) "
                  "VALUES(?,?,?,?,?,?,?)",
                  ("ip:"+_ip,"ip",3,_last+86400,_last+86400,_last,_now))
    # Anti-abuse dedupe: only the LATEST pending code per email may be sent.
    c.execute('''UPDATE verification_outbox SET status='superseded'
      WHERE status IN ('pending_send','sending') AND id NOT IN
        (SELECT MAX(id) FROM verification_outbox
          WHERE status IN ('pending_send','sending') GROUP BY lower(email))''')
    # Backfill once: a user with a stored work.ink key hash + unlock_until
    # unlocked at (unlock_until - 24h). Only when no event exists yet.
    c.execute('''INSERT INTO unlock_events(user_id,created_at,unlock_until)
      SELECT id, unlock_until-86400, unlock_until FROM users
      WHERE workink_key_hash IS NOT NULL AND unlock_until IS NOT NULL
        AND id NOT IN (SELECT user_id FROM unlock_events)''')
    cols=[r[1] for r in c.execute("PRAGMA table_info(render_jobs)")]
    for col in ("video_path","kaggle_slug","kaggle_status","backend","backend_message",
                "colab_notebook_path","colab_status","character_name","character_json"):
        if col not in cols: c.execute(f"ALTER TABLE render_jobs ADD COLUMN {col} TEXT")
    if "colab_queued_at" not in cols:
        c.execute("ALTER TABLE render_jobs ADD COLUMN colab_queued_at REAL")
    if "character_id" not in cols:
        c.execute("ALTER TABLE render_jobs ADD COLUMN character_id INTEGER")
    c.execute("CREATE UNIQUE INDEX IF NOT EXISTS users_google_sub_idx "
              "ON users(google_sub) WHERE google_sub IS NOT NULL")
    c.commit(); return c

def salt():
    p = DATA / ".salt"
    if not p.exists():
        DATA.mkdir(parents=True, exist_ok=True)
        p.write_text(secrets.token_hex(32)); os.chmod(p, 0o600)
    return p.read_text().strip()

def h(v): return hashlib.sha256((salt() + ":" + v).encode()).hexdigest()
def pw_hash(pw):
    s = secrets.token_bytes(16)
    d = hashlib.pbkdf2_hmac("sha256", pw.encode(), s, 240_000)
    return f"pbkdf2$240000${s.hex()}${d.hex()}"
def pw_ok(pw, stored):
    try:
        _, it, s, d = stored.split("$")
        return hmac.compare_digest(hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(s), int(it)).hex(), d)
    except Exception: return False


# ---------- verification: atlas personally emails the code ----------
def email_configured():
    return True  # personal-send mode: atlas emails from vicx@muse.ai (Muse Mail)

CODE_COOLDOWN_SEC = int(os.environ.get("VICX_CODE_COOLDOWN_SEC", "1800"))  # 30 min after a send
CODE_LOCK_SEC = int(os.environ.get("VICX_CODE_LOCK_SEC", "86400"))          # 24h spam lock
CODE_LOCK_STRIKES = int(os.environ.get("VICX_CODE_LOCK_STRIKES", "2"))      # blocked asks -> lock
CODE_MAX_PER_DAY = int(os.environ.get("VICX_CODE_MAX_PER_DAY", "3"))        # sends/24h per email
CODE_IP_SENDS_PER_HOUR = int(os.environ.get("VICX_CODE_IP_SENDS_PER_HOUR", "5"))
CODE_TTL_SEC = int(os.environ.get("VICX_CODE_TTL_SEC", "1800"))             # code valid 30 min

def _fmt_wait(sec):
    sec=max(1,int(sec))
    if sec>=3600: return f"{sec//3600}h {(sec%3600)//60}m"
    if sec>=60: return f"{(sec+59)//60} min"
    return f"{sec}s"

def code_block_message(retry, level):
    if level=="locked":
        return ("Too many code requests \u2014 your code was already sent. "
                "Check your email \U0001f4e7 (and the spam folder). "
                f"Locked \u2014 try again in {_fmt_wait(retry)}.")
    return ("Code already sent \u2014 check your email \U0001f4e7 "
            "(and the spam folder). "
            f"Try again in {_fmt_wait(retry)}.")

def _guard_row(c, key, kind, now):
    c.execute("INSERT OR IGNORE INTO verification_guard(key,kind,updated_at) VALUES(?,?,?)",
              (key, kind, now))
    return c.execute("SELECT * FROM verification_guard WHERE key=?", (key,)).fetchone()

def code_attempt(c, email, ip_hash, now=None):
    """One code per signup, auto-sent once by the sender loop. Asking again
    during the 30-min cooldown = strike; CODE_LOCK_STRIKES strikes = 24h
    lock for that email (and IP at a higher threshold). Blocked asks never
    queue a new code and never invalidate the code already emailed.
    Returns (ok, retry_after_sec, level) level in ok|cooldown|locked|daily."""
    now = now or time.time(); email=(email or "").lower()
    keys=[("email:"+email,"email")]
    if ip_hash: keys.append(("ip:"+ip_hash,"ip"))
    c.execute("BEGIN IMMEDIATE")
    try:
        rows={k:_guard_row(c,k,kind,now) for k,kind in keys}
        # daily send cap backstop (email)
        sent=c.execute("SELECT created_at FROM verification_outbox WHERE lower(email)=? "
                       "AND created_at>? ORDER BY created_at",(email,now-86400)).fetchall()
        if len(sent)>=CODE_MAX_PER_DAY:
            retry=int(sent[0]["created_at"]+86400-now)+1
            c.execute("UPDATE verification_guard SET locked_until=MAX(COALESCE(locked_until,0),?),"
                      "cooldown_until=MAX(COALESCE(cooldown_until,0),?),last_attempt_at=?,updated_at=? "
                      "WHERE key=?",(now+retry,now+retry,now,now,keys[0][0]))
            c.commit(); return False,retry,"locked"
        blocked=None
        for key,kind in keys:
            r=rows[key]
            if r["locked_until"] and r["locked_until"]>now:
                blocked=(key,kind,int(r["locked_until"]-now)+1,"locked"); break
            if r["cooldown_until"] and r["cooldown_until"]>now:
                blocked=(key,kind,int(r["cooldown_until"]-now)+1,"cooldown"); break
        if blocked:
            key,kind,retry,level=blocked
            strikes=(rows[key]["strikes"] or 0)+1
            need=CODE_LOCK_STRIKES if kind=="email" else CODE_LOCK_STRIKES+1
            if level!="locked" and strikes>=need:
                retry=CODE_LOCK_SEC; level="locked"
                c.execute("UPDATE verification_guard SET strikes=?,locked_until=?,"
                          "cooldown_until=?,last_attempt_at=?,updated_at=? WHERE key=?",
                          (strikes,now+CODE_LOCK_SEC,now+CODE_LOCK_SEC,now,now,key))
            else:
                c.execute("UPDATE verification_guard SET strikes=?,last_attempt_at=?,"
                          "updated_at=? WHERE key=?",(strikes,now,now,key))
            # mirror a strike on the email key too when IP blocked the ask
            if kind=="ip":
                ek=keys[0][0]; es=(rows[ek]["strikes"] or 0)+1
                c.execute("UPDATE verification_guard SET strikes=?,last_attempt_at=?,"
                          "updated_at=? WHERE key=?",(es,now,now,ek))
            c.commit(); return False,retry,level
        c.commit(); return True,0,"ok"
    except Exception:
        c.rollback(); raise

def code_mark_sent(c, email, ip_hash, now=None):
    """After a code is queued: 30-min email cooldown, strikes reset.
    IP only cools down after many sends/hour (shared IPs stay usable)."""
    now=now or time.time(); email=(email or "").lower()
    c.execute("BEGIN IMMEDIATE")
    _guard_row(c,"email:"+email,"email",now)
    c.execute("UPDATE verification_guard SET strikes=0,cooldown_until=?,"
              "last_send_at=?,last_attempt_at=?,updated_at=? WHERE key=?",
              (now+CODE_COOLDOWN_SEC,now,now,now,"email:"+email))
    if ip_hash:
        _guard_row(c,"ip:"+ip_hash,"ip",now)
        n=c.execute("SELECT COUNT(*) n FROM verification_outbox WHERE ip_hash=? "
                    "AND created_at>?",(ip_hash,now-3600)).fetchone()["n"]
        cd=now+CODE_COOLDOWN_SEC if n>=CODE_IP_SENDS_PER_HOUR else None
        c.execute("UPDATE verification_guard SET strikes=0,"
                  "cooldown_until=COALESCE(?,cooldown_until),last_send_at=?,"
                  "last_attempt_at=?,updated_at=? WHERE key=?",
                  (cd,now,now,now,"ip:"+ip_hash))
    c.commit()

def code_send_allowed(c, email, ip_hash, now=None):
    """Back-compat wrapper (check only, records the attempt)."""
    ok,retry,_level=code_attempt(c,email,ip_hash,now)
    return ok,retry

def queue_verification(user_id, username, email, code, ip_hash=None):
    """Queue code; if direct mail (Resend/SMTP) is configured in Admin
    settings it auto-sends instantly server-side, else atlas personally
    sends via Muse Mail outbox. ONE pending code per account/email:
    older pending/claimed entries are superseded in the same transaction."""
    c = db(); now = time.time()
    c.execute("BEGIN IMMEDIATE")
    c.execute("UPDATE verification_outbox SET status='superseded' "
              "WHERE status IN ('pending_send','sending') AND (user_id=? OR lower(email)=?)",
              (user_id, email.lower()))
    cur = c.execute("INSERT INTO verification_outbox(user_id,username,email,code,status,created_at,expires_at,ip_hash) VALUES(?,?,?,?,?,?,?,?)",
                    (user_id, username, email, code, "pending_send", now, now + CODE_TTL_SEC, ip_hash))
    c.commit()
    entry = {"id": cur.lastrowid, "user_id": user_id, "username": username, "email": email,
             "code": code, "status": "pending_send", "created_at": now, "expires_at": now + CODE_TTL_SEC,
             "from": "vicx@muse.ai",
             "email_subject": "Your VicX verification code",
             "email_text": f"Hi {username}, your VicX verification code is {code}. "
                           "It expires in 30 minutes. Enter it on VicX, then upload your "
                           "subscription-proof picture — the owner personally approves every account. — atlas"}
    # direct auto-send (no approval card) when Resend/SMTP configured
    if features.mail_configured():
        ok, method = features.send_verification_email(email, username, code)
        if ok:
            c2 = db()
            c2.execute("UPDATE verification_outbox SET status='sent',sent_at=? WHERE id=? AND status='pending_send'",
                       (time.time(), cur.lastrowid)); c2.commit()
            entry["status"] = "sent"; entry["method"] = method
    with open(DATA / "verification_outbox.jsonl", "a") as f:
        f.write(json.dumps(entry) + "\n")
    os.chmod(DATA / "verification_outbox.jsonl", 0o600)
    return cur.lastrowid

def ensure_verification_code(c, usr, ip):
    """Make sure exactly one valid code is outstanding for this account.
    A still-valid code is reused (no resend, no strike — check your email);
    otherwise a fresh code is queued + auto-sent (Resend direct, Muse Mail
    outbox fallback) under the one-code anti-spam guard.
    Returns dict: sent / existing / blocked(+retry_after, level) / outbox_id."""
    if usr["code_hash"] and (usr["code_expires"] or 0) > time.time():
        return {"sent": False, "existing": True, "blocked": False}
    ok_code, retry, level = code_attempt(c, usr["email"], h(ip))
    if not ok_code:
        return {"sent": False, "existing": False, "blocked": True,
                "retry_after": retry, "level": level}
    code = f"{secrets.randbelow(900000)+100000:06d}"
    c.execute("UPDATE users SET code_hash=?,code_expires=? WHERE id=?",
              (h(code), time.time()+CODE_TTL_SEC, usr["id"])); c.commit()
    outbox_id = queue_verification(usr["id"], usr["username"], usr["email"],
                                   code, ip_hash=h(ip))
    code_mark_sent(c, usr["email"], h(ip))
    return {"sent": True, "existing": False, "blocked": False,
            "outbox_id": outbox_id}

def google_code_required(usr, sub):
    """Google users still verify an email code once: new Google account or
    first Google link (pending_google_sub / no google_sub yet), or a linked
    account that never entered a code. Already code-verified + linked
    accounts log in normally. Owner is exempt."""
    if usr["is_owner"]: return False
    if usr["pending_google_sub"]: return True
    if not usr["google_sub"]: return True
    return not usr["email_code_verified_at"]

def code_step_active(usr):
    """A code entry is currently owed (recorded on the account): unverified
    signup, a first Google link waiting on its code, or a linked Google
    account that never entered one."""
    if usr["is_owner"]: return False
    return bool(usr["status"] == "unverified" or usr["pending_google_sub"]
                or (usr["google_sub"] and not usr["email_code_verified_at"]))

def seed_owner():
    """Seed owner account 'vic' if VICX_SEED_OWNER_PASSWORD env is set.
    No verification/proof/approval, permanent unlock bypass, priority, admin.
    Only the PBKDF2 hash is stored; password never written anywhere."""
    pw = os.environ.get("VICX_SEED_OWNER_PASSWORD")
    if not pw: return
    c = db()
    row = c.execute("SELECT id FROM users WHERE username='vic'").fetchone()
    if row:
        c.execute("UPDATE users SET status='approved',is_owner=1,priority=1,banned=0,timeout_until=NULL WHERE id=?", (row["id"],))
    else:
        c.execute("""INSERT INTO users(username,email,pw_hash,status,ip_hash,created_at,approved_at,is_owner,priority)
                     VALUES('vic','vic@vicx.local',?,'approved',?,?,?,1,1)""",
                  (pw_hash(pw), h("owner"), time.time(), time.time()))
    c.commit()

def admin_log(action, target=None, detail=""):
    c = db()
    c.execute("INSERT INTO admin_actions(action,target_user_id,target_username,detail,created_at) VALUES(?,?,?,?,?)",
              (action, target["id"] if target else None,
               target["username"] if target else None, str(detail)[:300], time.time())); c.commit()

# ---------- AI activity (thinking / thought / commands, persisted) ----------
def log_activity(chat_id, user_id, run_id, kind, title, detail="", status="done", job_id=None):
    """Record one real server step. Never pass secrets/keys here."""
    try:
        detail = re.sub(r"\b[A-Za-z0-9_\-]{48,}\b", "…", str(detail or ""))[:600]
        c = db()
        cur = c.execute("INSERT INTO ai_activity(chat_id,user_id,run_id,job_id,kind,status,title,detail,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                        (chat_id, user_id, run_id, job_id, kind, status,
                         str(title)[:200], detail, time.time())); c.commit()
        return cur.lastrowid
    except Exception:
        return None

def plan_summary(text, reply, action, wants_video):
    """Honest visible plan when the model exposes no reasoning."""
    low = (text or "").lower()
    if action:
        return (f"Script is ready (“{action['title']}”). Plan: check your daily "
                f"quota, queue the cloud render on "
                f"{'Vic Engine (Blender)' if action['engine']=='vic' else 'Vic Engine Light'}, "
                "then post the finished video below this chat.")
    if wants_video:
        return ("You asked to make the video. Plan: find the ready script in "
                "this chat, check quota/unlock, then queue the Colab GPU "
                "cloud render — no script yet means no fake queue.")
    if re.search(r"(?m)^\s*1[.)]\s", reply or "") and "idea" in low:
        return ("Plan: invent 3 different town rules, each with a cast and a "
                "funny hook, then let you pick a number before writing the script.")
    if low.strip() in ("1","2","3") or "idea" in low and "pick" in low:
        return ("Plan: take your picked idea and expand it into a 25–30s "
                "script with scenes and dialogue — render only when you say so.")
    return ("Plan: understand your message in context, answer as the VicX "
            "story assistant, and only queue a render if you clearly ask.")

def user_blocked(usr):
    """Return message if banned/timed out, else None. Owner never blocked."""
    if not usr or usr["is_owner"]: return None
    if usr["banned"]: return "This account is banned by the owner."
    if usr["timeout_until"] and usr["timeout_until"] > time.time():
        mins = int((usr["timeout_until"] - time.time()) / 60) + 1
        return f"Timed out by the owner ({usr['timeout_reason'] or 'no reason given'}) — back in about {mins} min."
    return None

# ---------- engines ----------
def engines():
    blender = sorted((HOME / "workspace/blender").glob("blender-*/blender"))
    kokoro = (HOME / ".cache/kokoro/kokoro-v1.0.onnx").exists()
    vic_ok = (VIC_ENGINE / "make_video.py").exists()
    light_ok = (VIC_LIGHT / "template/render.mjs").exists()
    light_deps = (VIC_LIGHT / "template/node_modules").exists()
    # Light renders through Puppeteer's Chrome; node_modules alone is not ready.
    light_chrome = any((HOME / ".cache/puppeteer").glob("chrome/*/chrome-linux64/chrome")) or \
        any((HOME / ".cache/puppeteer").glob("chrome-headless-shell/*/chrome-headless-shell-linux64/chrome-headless-shell"))
    return [
        {"id": "vic", "name": "Vic Engine (Blender)",
         "installed": vic_ok, "ready": bool(vic_ok and blender and kokoro),
         "detail": f"Blender {'ready' if blender else 'NOT found'} · Kokoro voice {'ready' if kokoro else 'missing'} · assets {'present' if (VIC_ENGINE/'assets/anims/r15.json').exists() else 'missing'} · renderer auto (Cycles GPU cloud, CPU-cores fallback)."},
        {"id": "light", "name": "Vic Engine Light",
         "installed": light_ok, "ready": bool(light_ok and light_deps and light_chrome),
         "detail": f"Code + 38 character sets present · Node render deps {'installed' if light_deps else 'NOT installed yet'} · rendering Chrome {'installed' if light_chrome else 'NOT installed yet'} · free version for everyone."},
    ]

# ---------- preview video (real playable MP4) + C++ probe ----------
def make_preview_video(jdir, title, script, engine):
    """Render a real 540x960 preview MP4 (hero + script captions, black VicX style)
    with PIL frames piped to ffmpeg. Honest label: preview, not the full engine render."""
    from PIL import Image, ImageDraw, ImageFont
    W,H,FPS=540,960,12
    sentences=[x.strip() for x in re.findall(r"[^.!?]+[.!?]?", script) if x.strip()] or [script]
    per=max(2.0, min(4.0, 14/len(sentences))); total=per*len(sentences)
    try:
        hero=Image.open(PUBLIC/"hero.png").convert("RGB")
    except Exception:
        hero=Image.new("RGB",(420,420),(14,165,233))  # fresh clone: hero.png binary not in repo (embedded in UI)
    hero.thumbnail((420,420))
    def font(sz,bold=True):
        try: return ImageFont.truetype(f"/usr/share/fonts/truetype/dejavu/DejaVuSans{'-Bold' if bold else ''}.ttf",sz)
        except Exception: return ImageFont.load_default()
    def wrap(draw,text,f,maxw):
        words,lines,cur=text.split(),[],""
        for w in words:
            t=(cur+" "+w).strip()
            if draw.textlength(t,font=f)>maxw and cur: lines.append(cur);cur=w
            else: cur=t
        if cur: lines.append(cur)
        return lines
    out=jdir/"preview.mp4"
    proc=subprocess.Popen(["ffmpeg","-y","-f","rawvideo","-pix_fmt","rgb24","-s",f"{W}x{H}",
        "-r",str(FPS),"-i","-","-f","lavfi","-i","anullsrc=channel_layout=stereo:sample_rate=44100",
        "-shortest","-threads","0","-c:v","libx264","-pix_fmt","yuv420p","-c:a","aac","-movflags","+faststart",str(out)],
        stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    frames=int(total*FPS)
    for i in range(frames):
        t=i/FPS; idx=min(len(sentences)-1,int(t/per))
        img=Image.new("RGB",(W,H),(0,0,0)); dr=ImageDraw.Draw(img)
        img.paste(hero,((W-hero.width)//2,60))
        dr.text((W//2,505),"VicX beta",font=font(30),fill=(56,189,248),anchor="ma")
        lines=wrap(dr,title,font(34),480)[:2]
        for j,l in enumerate(lines): dr.text((W//2,548+j*40),l,font=font(34),fill=(255,255,255),anchor="ma")
        cap=wrap(dr,sentences[idx],font(30),470)[:5]
        y=660
        for l in cap:
            w=dr.textlength(l,font=font(30)); dr.rounded_rectangle([(W-w)//2-12,y-4,(W+w)//2+12,y+40],10,fill=(20,20,20))
            dr.text((W//2,y),l,font=font(30),fill=(255,255,120),anchor="ma"); y+=46
        dr.rectangle([0,H-10,W*(i+1)/frames,H],fill=(34,197,94))
        dr.text((W//2,H-42),f"{'Vic Engine' if engine=='vic' else 'Vic Engine Light'} preview",font=font(20,False),fill=(160,160,160),anchor="ma")
        proc.stdin.write(img.tobytes())
    proc.stdin.close(); proc.wait(timeout=120)
    if proc.returncode!=0 or not out.exists(): raise RuntimeError("ffmpeg preview render failed")
    return out

def probe_video(path):
    """Run the C++ media_probe helper (compiled with g++); compile on first use."""
    binary=DATA/"bin/media_probe"
    if not binary.exists():
        binary.parent.mkdir(parents=True,exist_ok=True)
        r=subprocess.run(["g++","-O2","-std=c++17","-o",str(binary),str(ROOT/"cpp/media_probe.cpp")],
                         capture_output=True,text=True,timeout=120)
        if r.returncode!=0: return {"error":"g++ compile failed: "+r.stderr[:200]}
    r=subprocess.run([str(binary),str(path)],capture_output=True,text=True,timeout=30)
    try: return json.loads(r.stdout)
    except Exception: return {"error":r.stdout[:200]+r.stderr[:200]}

# ---------- render worker (one at a time, priority queue) ----------
job_lock = threading.Lock()
import heapq
_job_heap = []; _job_cond = threading.Condition(); _worker_started = False
def enqueue_job(job_id, priority=0):
    global _worker_started
    with _job_cond:
        heapq.heappush(_job_heap, (-int(priority or 0), time.time(), job_id))
        if not _worker_started:
            _worker_started = True
            threading.Thread(target=_job_worker, daemon=True).start()
        _job_cond.notify()
def _job_worker():
    while True:
        with _job_cond:
            while not _job_heap: _job_cond.wait()
            _, _, job_id = heapq.heappop(_job_heap)
        try: run_job(job_id)
        except Exception: pass
def queue_order():
    with _job_cond: return [j for _, _, j in sorted(_job_heap)]
def run_job(job_id):
    with job_lock:
        c = db(); job = c.execute("SELECT * FROM render_jobs WHERE id=?", (job_id,)).fetchone()
        if not job: return
        def upd(status, stage, log="", out=None):
            c.execute("UPDATE render_jobs SET status=?,stage=?,log=log||?,output_path=COALESCE(?,output_path),updated_at=? WHERE id=?",
                      (status, stage, log, out, time.time(), job_id)); c.commit()
            log_activity(job["chat_id"], job["user_id"], f"job-{job_id}", "command",
                f"job #{job_id} → {status}", stage,
                "error" if status == "failed" else "running" if status not in ("done",) else "done",
                job_id=job_id)
        upd("running", "writing script")
        jdir = DATA / "jobs" / str(job_id); jdir.mkdir(parents=True, exist_ok=True)
        # AI jobs carry the real script: "TITLE: ...\nSCRIPT: ..." in prompt.
        _m = re.match(r"TITLE:\s*(.+)\nSCRIPT:\s*(.+)", job["prompt"] or "", re.S)
        if job["rule"] in RULES:
            title, script = RULES[job["rule"]]
        elif _m:
            title, script = _m.group(1).strip()[:80], _m.group(2).strip()
        else:
            title, script = (job["prompt"][:60] or "My town story",
                f"In this town, {job['prompt'].strip() or 'something strange happens every morning'}. "
                "At first nobody believes it. Then it happens to the Mayor in front of the whole town. "
                "Everyone works together, and by sunset the strange rule becomes the town's favourite tradition.")
        character = None
        try: character = json.loads(job["character_json"]) if job["character_json"] else None
        except Exception: character = None
        if character:
            (jdir / "character.json").write_text(json.dumps(character, indent=2))
            script = script + f" Featuring {character.get('description') or character.get('name')} (imported Roblox character {character.get('name')})."
        (jdir / "script.txt").write_text(script + "\n")
        (jdir / "story.json").write_text(json.dumps({"title": title, "rule": job["rule"],
            "prompt": job["prompt"], "engine": job["engine"], "script": script}, indent=2))
        log = f"Script written ({len(script.split())} words): {title}\n"
        # ---- Colab GPU render (Muse-operated notebook) + CPU fallback ----
        backend_pref = os.environ.get("VICX_RENDER_BACKEND", "colab")
        if backend_pref == "colab" and os.environ.get("VICX_COLAB_RENDER", "1") != "0":
            import colab_render
            nb = colab_render.build_notebook(job_id, job["engine"], title, script, job["prompt"], jdir, character=character)
            log_activity(job["chat_id"], job["user_id"], f"job-{job_id}", "command",
                "Colab notebook generated", f"job #{job_id} · {job['engine']} · Cycles GPU (T4)", "done", job_id=job_id)
            log_activity(job["chat_id"], job["user_id"], f"job-{job_id}", "command",
                "Waiting for cloud operator to run notebook on Colab GPU",
                "GPU full / long queue → CPU-cores fallback", "running", job_id=job_id)
            wait = int(os.environ.get("VICX_COLAB_GPU_WAIT", "600"))
            c.execute("""UPDATE render_jobs SET backend='colab_gpu', colab_notebook_path=?,
                         colab_status='queued', colab_queued_at=?,
                         backend_message='Queued for Colab GPU' WHERE id=?""",
                      (str(nb), time.time(), job_id)); c.commit()
            upd("queued_colab_gpu",
                "Queued for Colab GPU — notebook ready, waiting for GPU render", log)
            deadline = time.time() + wait; outcome = "timeout"
            while time.time() < deadline:
                row = c.execute("SELECT status,colab_status FROM render_jobs WHERE id=?",
                                (job_id,)).fetchone()
                if row["status"] == "done":
                    outcome = "done"; break
                if row["colab_status"] == "gpu_full":
                    outcome = "gpu_full"; break
                time.sleep(2)
            if outcome == "done":
                row = c.execute("SELECT stage FROM render_jobs WHERE id=?", (job_id,)).fetchone()
                c.execute("INSERT INTO messages(chat_id,role,text,created_at) VALUES(?,?,?,?)",
                    (job["chat_id"], "assistant",
                     f"Job #{job_id} finished on Colab GPU. Video is below this chat — play, download, or save it.", time.time()))
                c.commit(); return
            # GPU full or waited too long -> CPU cores, tell them plainly
            msg = colab_render.GPU_QUEUE_MESSAGE
            reason = ("Colab GPU full/unavailable" if outcome == "gpu_full"
                      else f"Colab GPU queue wait exceeded {wait}s")
            log += f"{reason}. {msg}\n"
            c.execute("""UPDATE render_jobs SET backend='cpu_fallback', backend_message=?,
                         colab_status=? WHERE id=?""",
                      (msg, outcome, job_id)); c.commit()
            upd("running_cpu", msg + f" ({reason} — rendering on CPU cores instead)", log)
            c.execute("INSERT INTO messages(chat_id,role,text,created_at) VALUES(?,?,?,?)",
                (job["chat_id"], "assistant",
                 f"Job #{job_id}: {msg}. Rendering on CPU cores instead — video will appear below this chat.", time.time()))
            c.commit()
        # ---- Kaggle render: private GPU kernel per job, deleted after ----
        if backend_pref == "kaggle" and os.environ.get("VICX_KAGGLE_RENDER", "1") != "0":
            cap = int(os.environ.get("VICX_KAGGLE_DAILY_CAP", "10"))
            today = c.execute("SELECT COUNT(*) n FROM render_jobs WHERE kaggle_slug IS NOT NULL AND created_at>?",
                              (time.time() - 86400,)).fetchone()["n"]
            if today >= cap:
                log += f"Kaggle daily cap reached ({today}/{cap} in 24h) — local preview fallback.\n"
            else:
                try:
                    import kaggle_render
                    ts = int(time.time())
                    slug = f"vicx-job-{job_id}-{ts}"
                    c.execute("UPDATE render_jobs SET kaggle_slug=? WHERE id=?", (slug, job_id)); c.commit()
                    upd("running", "Kaggle notebook rendering (GPU) — deleted after done", log)
                    klog = []
                    def _klog(m):
                        klog.append(str(m))
                        upd("running", f"Kaggle: {str(m)[:140]}", str(m) + "\n")
                    res = kaggle_render.run_kernel(
                        kaggle_render.build_engine_script(job["engine"], title, script, job["prompt"]),
                        slug, f"Vicx Job {job_id} {ts}", jdir / "kaggle",
                        timeout_sec=int(os.environ.get("VICX_KAGGLE_TIMEOUT", "7200")),
                        poll_sec=30, log=_klog, gpu=True)
                    # Kaggle may assign a slug derived from the title; record the actual one
                    c.execute("UPDATE render_jobs SET kaggle_slug=?, kaggle_status=? WHERE id=?",
                              (res.get("slug") or slug,
                               json.dumps({k: res.get(k) for k in ("ref","status","deleted","delete_verified","duration_sec","error")}), job_id)); c.commit()
                    out_mp4 = jdir / "kaggle" / "vicx-output.mp4"
                    if out_mp4.exists() and out_mp4.stat().st_size > 10000:
                        probe = probe_video(out_mp4)
                        stage = (f"Rendered on Kaggle GPU notebook {res['ref']} in {res['duration_sec']}s, "
                                 f"notebook deleted={res['deleted']} verified_gone={res['delete_verified']}. "
                                 f"Video below the chat ({probe.get('width')}x{probe.get('height')}, {probe.get('duration_sec')}s).")
                        (jdir / "log.txt").write_text(log + "\n".join(klog) + "\n" + json.dumps(res, indent=2))
                        c.execute("UPDATE render_jobs SET video_path=? WHERE id=?", (str(out_mp4), job_id)); c.commit()
                        upd("done", stage, json.dumps(res) + "\n", str(out_mp4))
                        c.execute("INSERT INTO messages(chat_id,role,text,created_at) VALUES(?,?,?,?)",
                            (job["chat_id"], "assistant",
                             f"Job #{job_id} finished on Kaggle (notebook deleted after). Video is below this chat — play, download, or save it.", time.time()))
                        c.commit(); return
                    log += (f"Kaggle job produced no engine MP4 (status={res.get('status')}, error={res.get('error')}, "
                            f"deleted={res.get('deleted')}, verified_gone={res.get('delete_verified')}) — local preview fallback below.\n")
                    upd("running", "Kaggle produced no video — local preview fallback", log)
                except Exception as e:
                    log += f"Kaggle render failed ({e}) — local preview fallback.\n"
                    upd("running", "Kaggle failed — local preview fallback", log)
        try:
            if job["engine"] == "vic":
                upd("running", "Vic Engine: creating clip + validating sets", log)
                name = f"vicx_job_{job_id}"
                r1 = subprocess.run(["python3", "make_video.py", "new", name, "--text", script],
                    cwd=VIC_ENGINE, capture_output=True, text=True, timeout=120)
                r2 = subprocess.run(["python3", "sets.py", "validate"],
                    cwd=VIC_ENGINE, capture_output=True, text=True, timeout=120)
                clip = VIC_ENGINE / "bounce/clips" / name
                for f in ("script.txt", "plan.json", "story.py"):
                    if (clip / f).exists(): (jdir / f).write_bytes((clip / f).read_bytes())
                log2 = f"$ make_video.py new {name}\n{r1.stdout}{r1.stderr}\n$ sets.py validate\n{r2.stdout}{r2.stderr}\n"
                ok = r1.returncode == 0 and r2.returncode == 0
                stage = "script + clip plan created in Vic Engine, sets validated (CPU-cores render)."
            else:
                upd("running", "Vic Engine Light: validating character sets", log)
                r = subprocess.run(["node", "sets.mjs", "check"], cwd=VIC_LIGHT / "template",
                    capture_output=True, text=True, timeout=120)
                log2 = f"$ node sets.mjs check\n{r.stdout[-2000:]}{r.stderr}\n"
                ok = r.returncode == 0
                stage = "script + story.json written, Light character sets validated (CPU-cores render)."
            video=None; probe={}
            if ok:
                upd("running_cpu" if backend_pref == "colab" else "running",
                    "GPU on queue — using CPU cores: rendering playable preview video (all CPU cores)"
                    if backend_pref == "colab" else "rendering playable preview video", log2)
                video=make_preview_video(jdir,title,script,job["engine"])
                probe=probe_video(video)
                log2+=f"\npreview video: {video} probe(C++ media_probe)={json.dumps(probe)}\n"
                stage+=f" Playable preview video ready below the chat ({probe.get('width')}x{probe.get('height')}, {probe.get('duration_sec')}s) — CPU-cores preview render."
                c.execute("UPDATE render_jobs SET video_path=? WHERE id=?",(str(video),job_id)); c.commit()
            (jdir / "log.txt").write_text(log + log2)
            if backend_pref != "colab":
                c.execute("UPDATE render_jobs SET backend=COALESCE(backend,'cpu_fallback') WHERE id=?", (job_id,)); c.commit()
            upd("done" if ok else "failed", stage, log2, str(video) if video else str(jdir / "script.txt"))
            c.execute("INSERT INTO messages(chat_id,role,text,created_at) VALUES(?,?,?,?)",
                (job["chat_id"], "assistant",
                 f"Job #{job_id} {'finished' if ok else 'failed'}: {stage} Video is below this chat — play, download, or save it.", time.time()))
            c.commit()
        except Exception as e:
            upd("failed", f"error: {e}", log)

def profile_of(usr):
    if not usr: return None
    name = (usr["display_name"] if "display_name" in usr.keys() else None) or usr["username"]
    return {"username": usr["username"], "email": usr["email"],
            "display_name": name, "avatar_letter": (name[:1] or "?").upper(),
            "avatar_color": (usr["avatar_color"] if "avatar_color" in usr.keys() else None) or "#0ea5e9",
            "theme": (usr["theme"] if "theme" in usr.keys() else None) or "black",
            "accent": (usr["accent"] if "accent" in usr.keys() else None) or "sky",
            "status": usr["status"], "is_owner": bool(usr["is_owner"]),
            "priority": bool(usr["priority"])}

def usage_of(c, usr):
    q = video_quota(c, usr)
    total = c.execute("SELECT COUNT(*) n FROM render_jobs WHERE user_id=?",
                      (usr["id"],)).fetchone()["n"]
    done = c.execute("SELECT COUNT(*) n FROM render_jobs WHERE user_id=? AND status='done'",
                     (usr["id"],)).fetchone()["n"]
    ai = c.execute("SELECT COUNT(*) n FROM messages m JOIN chats ch ON ch.id=m.chat_id "
                   "WHERE ch.user_id=? AND m.role='assistant'", (usr["id"],)).fetchone()["n"]
    mine = c.execute("SELECT COUNT(*) n FROM messages m JOIN chats ch ON ch.id=m.chat_id "
                     "WHERE ch.user_id=? AND m.role='user'", (usr["id"],)).fetchone()["n"]
    return {"videos_today": q["used"], "video_limit": q["limit"],
            "videos_remaining": q["remaining"], "exempt": q["exempt"],
            "total_videos": total, "videos_done": done,
            "ai_messages": ai, "my_messages": mine}

# ---------- admin analytics (owner-only, live from DB) ----------
def analytics(c):
    """All numbers computed server-side from SQLite at request time.
    'Today' = Asia/Seoul calendar day. No emails/secrets in the output
    except usernames in top_users (admin-only endpoint anyway)."""
    from datetime import datetime, timedelta
    try:
        from zoneinfo import ZoneInfo; tz = ZoneInfo("Asia/Seoul")
    except Exception:
        tz = None
    now = time.time()
    today0 = datetime.now(tz).replace(hour=0, minute=0, second=0,
                                      microsecond=0).timestamp()
    def n(sql, args=()):
        return c.execute(sql, args).fetchone()["n"]
    users = {
        "total": n("SELECT COUNT(*) n FROM users"),
        "approved": n("SELECT COUNT(*) n FROM users WHERE status='approved'"),
        "pending": n("SELECT COUNT(*) n FROM users WHERE status='pending'"),
        "verified_waiting_proof": n("SELECT COUNT(*) n FROM users WHERE status='verified'"),
        "banned": n("SELECT COUNT(*) n FROM users WHERE banned=1"),
        "timed_out": n("SELECT COUNT(*) n FROM users WHERE timeout_until>?", (now,)),
        "priority": n("SELECT COUNT(*) n FROM users WHERE priority=1 AND is_owner=0"),
        "signups_today": n("SELECT COUNT(*) n FROM users WHERE created_at>=?", (today0,)),
        "signups_7d": n("SELECT COUNT(*) n FROM users WHERE created_at>=?", (now - 7*86400,)),
        "active_7d": n("SELECT COUNT(*) n FROM users WHERE last_login>=?", (now - 7*86400,)),
        "pending_applications": n("SELECT COUNT(*) n FROM applications WHERE status='pending'"),
        "pending_verification_emails": n(
            "SELECT COUNT(*) n FROM verification_outbox WHERE status='pending_send'"),
    }
    queue_statuses = ("queued_colab_gpu", "rendering_colab_gpu", "queued", "running")
    videos = {
        "today": n("SELECT COUNT(*) n FROM render_jobs WHERE created_at>=?", (today0,)),
        "total": n("SELECT COUNT(*) n FROM render_jobs"),
        "done": n("SELECT COUNT(*) n FROM render_jobs WHERE status='done'"),
        "failed": n("SELECT COUNT(*) n FROM render_jobs WHERE status='failed'"),
        "queue_length": n("SELECT COUNT(*) n FROM render_jobs WHERE status IN (%s)"
                          % ",".join("?"*len(queue_statuses)), queue_statuses),
        "gpu_jobs": n("SELECT COUNT(*) n FROM render_jobs WHERE backend='colab_gpu'"),
        "cpu_jobs": n("SELECT COUNT(*) n FROM render_jobs WHERE backend='cpu_fallback'"),
        "by_engine": {r["engine"] or "?": r["n"] for r in c.execute(
            "SELECT engine,COUNT(*) n FROM render_jobs GROUP BY engine")},
        "by_status": {r["status"] or "?": r["n"] for r in c.execute(
            "SELECT status,COUNT(*) n FROM render_jobs GROUP BY status")},
    }
    unlocks = {
        "today": n("SELECT COUNT(*) n FROM unlock_events WHERE created_at>=?", (today0,)),
        "total": n("SELECT COUNT(*) n FROM unlock_events"),
        "currently_unlocked": n(
            "SELECT COUNT(*) n FROM users WHERE unlock_until>? AND is_owner=0", (now,)),
    }
    activity = {
        "ai_messages": n("SELECT COUNT(*) n FROM messages WHERE role='assistant'"),
        "ai_messages_today": n("SELECT COUNT(*) n FROM messages WHERE role='assistant' AND created_at>=?", (today0,)),
        "user_messages": n("SELECT COUNT(*) n FROM messages WHERE role='user'"),
        "chats": n("SELECT COUNT(*) n FROM chats"),
        "imports": n("SELECT COUNT(*) n FROM imported_characters"),
        "imports_today": n("SELECT COUNT(*) n FROM imported_characters WHERE created_at>=?", (today0,)),
        "import_items_downloaded": n("SELECT COALESCE(SUM(items_downloaded),0) n FROM imported_characters"),
        "import_items_pending": n("SELECT COALESCE(SUM(items_pending),0) n FROM imported_characters"),
    }
    top_users = [dict(r) for r in c.execute(
        """SELECT u.username,
             (SELECT COUNT(*) FROM render_jobs j WHERE j.user_id=u.id) videos,
             (SELECT COUNT(*) FROM render_jobs j WHERE j.user_id=u.id AND j.status='done') videos_done,
             (SELECT COUNT(*) FROM messages m JOIN chats ch ON ch.id=m.chat_id
               WHERE ch.user_id=u.id AND m.role='user') messages,
             (SELECT COUNT(*) FROM imported_characters ic WHERE ic.user_id=u.id) imports,
             (SELECT COUNT(*) FROM unlock_events ue WHERE ue.user_id=u.id) unlocks
           FROM users u ORDER BY videos DESC, messages DESC LIMIT 10""")]
    # last 14 KST days, simple bar-chart series
    days = []
    base = datetime.now(tz).replace(hour=0, minute=0, second=0, microsecond=0)
    for i in range(13, -1, -1):
        d0 = (base - timedelta(days=i)).timestamp(); d1 = d0 + 86400
        days.append({
            "date": (base - timedelta(days=i)).strftime("%m-%d"),
            "signups": n("SELECT COUNT(*) n FROM users WHERE created_at>=? AND created_at<?", (d0, d1)),
            "videos": n("SELECT COUNT(*) n FROM render_jobs WHERE created_at>=? AND created_at<?", (d0, d1)),
            "unlocks": n("SELECT COUNT(*) n FROM unlock_events WHERE created_at>=? AND created_at<?", (d0, d1)),
            "ai_messages": n("SELECT COUNT(*) n FROM messages WHERE role='assistant' AND created_at>=? AND created_at<?", (d0, d1)),
        })
    # backend address status (admin-only): is the deployed rewrite pointing
    # at the tunnel that is actually running?
    tunnel_url = ""
    try: tunnel_url = (DATA / "tunnel-url.txt").read_text().strip()
    except Exception: pass
    deployed = ""
    try:
        vj = json.loads((ROOT / "deploy-vercel/vercel.json").read_text())
        for r in vj.get("rewrites", []):
            if r.get("source", "").startswith("/api"):
                deployed = r.get("destination", "").split("/api/")[0]
    except Exception: pass
    system = {"tunnel_url": tunnel_url, "deployed_backend_url": deployed,
              "backend_address_match": bool(tunnel_url) and tunnel_url == deployed,
              "needs_redeploy": bool(tunnel_url) and tunnel_url != deployed,
              "stable_backend": bool(features.load_secrets().get("ngrok_authtoken")),
              "render_backend": os.environ.get("VICX_RENDER_BACKEND", "colab")}
    return {"generated_at": now, "timezone": "Asia/Seoul", "users": users,
            "videos": videos, "unlocks": unlocks, "activity": activity,
            "top_users": top_users, "last_14_days": days, "system": system}

# ---------- daily video limit (server-side, rolling 24h) ----------
def video_quota(c, usr):
    """5 videos per rolling 24h for normal+priority users; owner exempt.
    Returns dict for API/UI. reset_at = when the oldest counted job ages out."""
    now = time.time()
    if usr["is_owner"]:
        return {"limit": None, "used": 0, "remaining": None, "exempt": True,
                "window": "rolling_24h", "reset_at": None}
    rows = c.execute("SELECT created_at FROM render_jobs WHERE user_id=? AND created_at>? "
                     "ORDER BY created_at", (usr["id"], now - 86400)).fetchall()
    used = len(rows)
    reset_at = (rows[0]["created_at"] + 86400) if used >= DAILY_VIDEO_LIMIT and rows else None
    return {"limit": DAILY_VIDEO_LIMIT, "used": used,
            "remaining": max(0, DAILY_VIDEO_LIMIT - used), "exempt": False,
            "window": "rolling_24h", "reset_at": reset_at}

def job_public(row):
    """Job dict safe for clients: no server paths, no log, no character JSON."""
    d = dict(row)
    d["has_video"] = bool(d.pop("video_path", None))
    for k in ("output_path", "colab_notebook_path", "log", "character_json",
              "kaggle_slug", "kaggle_status", "user_id"):
        d.pop(k, None)
    return d

# ---------- http ----------
RATE = {}
def rate_ok(ip, bucket, limit=20, window=600):
    now = time.time(); k = (ip, bucket)
    RATE[k] = [t for t in RATE.get(k, []) if now - t < window]
    if len(RATE[k]) >= limit: return False
    RATE[k].append(now); return True

def last_ai_script(history, reply=""):
    """Find the most recent full script the AI showed (for direct
    'make the video' without an action block). Returns (title, script)|None.
    Idea lists (numbered 1/2/3) are not scripts."""
    for cand in [reply] + [m["text"] for m in reversed(history)
                           if m.get("role") == "assistant"]:
        t = (cand or "").strip()
        if not t or re.search(r"(?m)^\s*1[.)]\s", t) and re.search(r"(?m)^\s*2[.)]\s", t):
            continue
        m = re.search(r"[Ss]cript(?: ready)?:\s*(.+)", t, re.S)
        body = (m.group(1) if m else t).strip()
        body = re.sub(r"\s*Say \"make the video\".*$", "", body, flags=re.S).strip()
        # script-like: starts In this town / several sentences, enough words
        sents = [s for s in re.findall(r"[^.!?]+[.!?]", body) if len(s.split()) >= 3]
        if len(body.split()) >= 18 and len(sents) >= 3:
            title_m = re.search(r"[“\"]([^”\"]{3,60})[”\"]", t)
            title = title_m.group(1) if title_m else body.split(".")[0][:60]
            return title.strip(), re.sub(r"\s+", " ", body)[:2000]
    return None


def delete_chat_cleanup(c, chat):
    """Chat deleted => its render notebooks/jobs/videos deleted too.
    Cancels queued/rendering jobs, removes local job dirs + notebook files,
    deletes Kaggle kernel if any, queues Colab Drive notebook deletion for
    the operator (no Colab API), then removes job rows."""
    jobs = c.execute("SELECT * FROM render_jobs WHERE chat_id=?", (chat["id"],)).fetchall()
    summary = {"jobs_cancelled": 0, "jobs_removed": 0, "files_removed": 0,
               "kaggle_deleted": 0, "colab_drive_deletions_queued": 0}
    for job in jobs:
        if job["status"] in ("queued", "queued_colab_gpu", "rendering_colab_gpu",
                             "running", "running_cpu"):
            summary["jobs_cancelled"] += 1
        c.execute("UPDATE render_jobs SET status='cancelled',stage='Chat deleted',"
                  "colab_status='cancelled',updated_at=? WHERE id=?",
                  (time.time(), job["id"]))
        # Kaggle kernel delete (best effort, recorded)
        slug = job["kaggle_slug"] if "kaggle_slug" in job.keys() else None
        if slug:
            owner, _, kslug = slug.partition("/")
            if not kslug: owner, kslug = os.environ.get("VICX_KAGGLE_OWNER", ""), slug
            try:
                import kaggle_render
                if owner: kaggle_render.delete(owner, kslug)
                summary["kaggle_deleted"] += 1
                detail = "deleted"
            except Exception as e:
                detail = f"delete failed: {type(e).__name__}"
            c.execute("INSERT INTO notebook_deletions(job_id,chat_id,kind,ref,status,detail,created_at)"
                      " VALUES(?,?, 'kaggle', ?, ?, ?, ?)",
                      (job["id"], chat["id"], slug,
                       "done" if detail == "deleted" else "failed", detail, time.time()))
        # Colab notebook: local file removed below; Drive copy has no API,
        # queue it for the operator loop to delete in Drive.
        nb = job["colab_notebook_path"] if "colab_notebook_path" in job.keys() else None
        if nb:
            c.execute("INSERT INTO notebook_deletions(job_id,chat_id,kind,ref,status,detail,created_at)"
                      " VALUES(?,?, 'colab_drive', ?, 'pending_operator',"
                      " 'delete vicx-job notebook from Colab/Drive', ?)",
                      (job["id"], chat["id"], Path(nb).name, time.time()))
            summary["colab_drive_deletions_queued"] += 1
        # local files: job dir + any video/output paths inside DATA
        paths = {DATA / "jobs" / str(job["id"])}
        for key in ("video_path", "output_path", "colab_notebook_path"):
            v = job[key] if key in job.keys() else None
            if v: paths.add(Path(v))
        for path in paths:
            try:
                rp = path.resolve()
                if DATA.resolve() not in rp.parents and rp != DATA.resolve():
                    continue  # never delete outside VicX data dir
                if rp.is_dir(): shutil.rmtree(rp); summary["files_removed"] += 1
                elif rp.exists(): rp.unlink(); summary["files_removed"] += 1
            except Exception:
                pass
        summary["jobs_removed"] += 1
    c.execute("DELETE FROM ai_activity WHERE chat_id=?", (chat["id"],))
    c.execute("DELETE FROM render_jobs WHERE chat_id=?", (chat["id"],))
    c.execute("DELETE FROM messages WHERE chat_id=?", (chat["id"],))
    c.execute("DELETE FROM chats WHERE id=?", (chat["id"],))
    c.commit()
    return summary


class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def client_ip(self):
        if TRUST_PROXY:
            xff = self.headers.get("X-Forwarded-For", "")
            if xff: return xff.split(",")[0].strip()
        return self.client_address[0]
    def cors_origin(self):
        o = (self.headers.get("Origin") or "").rstrip("/")
        return o if o and o in CORS_ORIGINS else None
    def extra_headers(self):
        o = self.cors_origin()
        if o:
            self.send_header("Access-Control-Allow-Origin", o)
            self.send_header("Access-Control-Allow-Credentials", "true")
            self.send_header("Vary", "Origin")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
    def do_OPTIONS(self):
        self.send_response(204); self.extra_headers()
        if self.cors_origin():
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-VicX-Client, Range, ngrok-skip-browser-warning")
            self.send_header("Access-Control-Max-Age", "86400")
        self.send_header("Content-Length", "0"); self.end_headers()
    def send_json(self, obj, code=200, cookie=None):
        b = json.dumps(obj).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json")
        self.extra_headers()
        self.send_header("Content-Length", str(len(b)))
        if cookie: self.send_header("Set-Cookie", cookie)
        self.end_headers(); self.wfile.write(b)
    def body(self):
        n = int(self.headers.get("Content-Length", 0))
        if n > MAX_BODY: raise ValueError("body too large")
        return json.loads(self.rfile.read(n) or b"{}") if n else {}
    def session(self):
        ck = SimpleCookie(self.headers.get("Cookie", ""))
        if "vicx_session" not in ck: return None
        c = db()
        return c.execute("SELECT * FROM sessions WHERE token_hash=? AND expires>?",
                         (h(ck["vicx_session"].value), time.time())).fetchone()
    def user(self):
        s = self.session()
        if not s or not s["user_id"]: return None
        return db().execute("SELECT * FROM users WHERE id=?", (s["user_id"],)).fetchone()
    def is_admin(self):
        # Server-sided admin: ONLY the logged-in owner account session.
        # No admin password, no client flag — checked on every request.
        usr = self.user()
        return bool(usr and usr["is_owner"] and usr["status"] == "approved"
                    and not usr["banned"])
    def require_admin(self):
        if self.is_admin(): return False
        self.send_json({"error": "admin login required"}, 401); return True
    def gate(self):
        """None if unlocked, else (state) for locked response. Admin bypasses."""
        usr = self.user()
        if not usr: return None
        if usr["is_owner"]: return None
        st = features.unlock_state(usr, is_admin=self.is_admin())
        return None if st["unlocked"] else st
    def locked(self):
        usr = self.user()
        if usr and not usr["is_owner"] and usr["status"] != "approved":
            self.send_json({"error": f"account is {usr['status']} — login unlocks after the owner approves your application",
                            "blocked": True, "status": usr["status"]}, 403); return True
        blocked = user_blocked(usr) if usr else None
        if blocked:
            self.send_json({"error": blocked, "blocked": True}, 403); return True
        st = self.gate()
        if st is None: return False
        self.send_json({"error": st["message"], "locked": True, "unlock": st}, 423)
        return True
    def new_session(self, user_id=None, admin=0):
        tok = secrets.token_urlsafe(32); c = db()
        c.execute("INSERT INTO sessions VALUES(?,?,?,?)", (h(tok), user_id, admin, time.time() + 7*86400)); c.commit()
        ss = "None" if COOKIE_SAMESITE == "none" else "Lax"
        sec = "; Secure" if COOKIE_SECURE else ""
        return f"vicx_session={tok}; HttpOnly; SameSite={ss}{sec}; Path=/; Max-Age={7*86400}"

    def _method_not_allowed(self):
        return self.send_json({"error": "method not allowed"}, 405)
    do_PUT = do_DELETE = do_PATCH = _method_not_allowed
    def do_GET(self):
        u = urlparse(self.path); p = u.path
        if p.startswith("/api/admin/") and self.require_admin(): return
        if p == "/config.js":
            f = PUBLIC / "config.js"
            b = f.read_bytes() if f.exists() else b"window.VICX_API_BASE='';"
            self.send_response(200); self.send_header("Content-Type", "text/javascript")
            self.extra_headers()
            self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b); return
        if p in ("/", "/admin"):
            b = (PUBLIC / "index.html").read_bytes()
            self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8")
            self.extra_headers()
            self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b); return
        if p.startswith("/public/"):
            f = (PUBLIC / p[len("/public/"):]).resolve()
            if PUBLIC.resolve() not in f.parents: return self.send_json({"error":"not found"},404)
            if f.exists():
                b = f.read_bytes(); ct = {".png": "image/png", ".jpg": "image/jpeg",
                    ".js": "text/javascript", ".css": "text/css"}.get(f.suffix, "application/octet-stream")
                self.send_response(200); self.send_header("Content-Type", ct)
                self.extra_headers()
                self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b); return
        c = db()
        if p == "/api/health":
            # Public: minimal. Detail (counts, secret-config status) is admin-only.
            out = {"ok": True, "render_backend": os.environ.get("VICX_RENDER_BACKEND", "colab"),
                   "daily_video_limit": DAILY_VIDEO_LIMIT,
                   "workink_configured": bool(features.load_secrets().get("workink_link_url")),
                   "ai_model": features.load_secrets().get("kilo_model") or "kilo-auto/free"}
            if self.is_admin():
                out.update({
                    "verification": "atlas personally emails codes from vicx@muse.ai",
                    "colab_gpu_wait_sec": int(os.environ.get("VICX_COLAB_GPU_WAIT", "600")),
                    "pending_colab_jobs": c.execute(
                        "SELECT COUNT(*) n FROM render_jobs WHERE status IN ('queued_colab_gpu','rendering_colab_gpu')").fetchone()["n"],
                    "pending_verification_emails": c.execute(
                        "SELECT COUNT(*) n FROM verification_outbox WHERE status='pending_send'").fetchone()["n"],
                    "users": c.execute("SELECT COUNT(*) n FROM users").fetchone()["n"],
                    "secrets": features.secrets_status()})
            return self.send_json(out)
        if p == "/api/engines": return self.send_json({"engines": engines(), "rules":
            [{"id": k, "title": v[0]} for k, v in RULES.items()]})
        if p == "/api/auth/google/config":
            cid = features.google_client_id()
            return self.send_json({"configured": bool(cid), "client_id": cid})
        if p == "/api/me":
            usr = self.user()
            return self.send_json({"user": profile_of(usr), "admin": self.is_admin(),
                "unlock": features.unlock_state(usr, is_admin=self.is_admin()) if usr else None,
                "is_owner": bool(usr["is_owner"]) if usr else False,
                "priority": bool(usr["priority"]) if usr else False,
                "video_quota": video_quota(c, usr) if usr else None})
        if p == "/api/unlock/status":
            usr = self.user()
            if not usr: return self.send_json({"error": "login required"}, 401)
            return self.send_json({"unlock": features.unlock_state(usr, is_admin=self.is_admin())})
        if p == "/api/characters":
            usr = self.user()
            if not usr: return self.send_json({"error": "login required"}, 401)
            if self.locked(): return
            rows = c.execute("SELECT id,roblox_user_id,username,display_name,thumbnail,set_json,items_downloaded,items_pending,import_note,created_at FROM imported_characters WHERE user_id=? ORDER BY id DESC", (usr["id"],)).fetchall()
            chars = []
            for r in rows:
                d = dict(r); d["set"] = json.loads(d.pop("set_json")); chars.append(d)
            return self.send_json({"characters": chars})
        if p == "/api/admin/users":
            if not self.is_admin(): return self.send_json({"error": "admin login required"}, 401)
            rows = c.execute('''SELECT u.id,u.username,u.email,u.status,u.unlock_until,u.banned,
                u.timeout_until,u.timeout_reason,u.priority,u.is_owner,u.last_login,u.created_at,
                (SELECT COUNT(*) FROM render_jobs j WHERE j.user_id=u.id) jobs_count,
                (SELECT COUNT(*) FROM imported_characters ic WHERE ic.user_id=u.id) characters_count
                FROM users u ORDER BY u.is_owner DESC, u.id''').fetchall()
            return self.send_json({"users": [dict(r) for r in rows]})
        if p == "/api/admin/analytics":
            if not self.is_admin(): return self.send_json({"error": "admin login required"}, 401)
            return self.send_json({"analytics": analytics(c)})
        if p == "/api/admin/actions":
            if not self.is_admin(): return self.send_json({"error": "admin login required"}, 401)
            rows = c.execute("SELECT * FROM admin_actions ORDER BY id DESC LIMIT 100").fetchall()
            return self.send_json({"actions": [dict(r) for r in rows]})
        if p == "/api/admin/secrets":
            if not self.is_admin(): return self.send_json({"error": "admin login required"}, 401)
            return self.send_json({"secrets": features.secrets_status()})
        if p == "/api/folders":
            usr = self.user()
            if not usr: return self.send_json({"error": "login required"}, 401)
            rows = c.execute("SELECT * FROM folders WHERE user_id=? ORDER BY created_at", (usr["id"],)).fetchall()
            return self.send_json({"folders": [dict(r) for r in rows]})
        if p == "/api/settings":
            usr = self.user()
            if not usr: return self.send_json({"error": "login required"}, 401)
            return self.send_json({"profile": profile_of(usr), "usage": usage_of(c, usr),
                "unlock": features.unlock_state(usr, is_admin=self.is_admin())})
        if p == "/api/chats":
            usr = self.user()
            if not usr: return self.send_json({"error": "login required"}, 401)
            if self.locked(): return
            rows = c.execute("SELECT * FROM chats WHERE user_id=? ORDER BY updated_at DESC", (usr["id"],)).fetchall()
            return self.send_json({"chats": [dict(r) for r in rows]})
        m = re.match(r"/api/chats/(\d+)/messages", p)
        if m:
            usr = self.user()
            if not usr: return self.send_json({"error": "login required"}, 401)
            if self.locked(): return
            chat = c.execute("SELECT * FROM chats WHERE id=? AND user_id=?", (m.group(1), usr["id"])).fetchone()
            if not chat: return self.send_json({"error": "no such chat"}, 404)
            msgs = c.execute("SELECT id,role,text,created_at FROM messages WHERE chat_id=? ORDER BY id", (chat["id"],)).fetchall()
            return self.send_json({"chat": dict(chat), "messages": [dict(x) for x in msgs]})
        m = re.match(r"/api/chats/(\d+)/activity", p)
        if m:
            usr = self.user()
            if not usr: return self.send_json({"error": "login required"}, 401)
            if self.locked(): return
            chat = c.execute("SELECT * FROM chats WHERE id=? AND user_id=?", (m.group(1), usr["id"])).fetchone()
            if not chat: return self.send_json({"error": "no such chat"}, 404)
            q = parse_qs(u.query)
            after = int(q.get("after", ["0"])[0] or 0)
            rows = c.execute("SELECT id,run_id,job_id,kind,status,title,detail,created_at FROM ai_activity WHERE chat_id=? AND id>? ORDER BY id DESC LIMIT 200",
                             (chat["id"], after)).fetchall()
            events = [dict(r) for r in rows][::-1]
            return self.send_json({"events": events,
                                   "latest_id": events[-1]["id"] if events else after})
        if p == "/api/suggestions" or re.match(r"/api/chats/\d+/suggestions", p):
            usr = self.user()
            if not usr: return self.send_json({"error": "login required"}, 401)
            if self.locked(): return
            history, engine = [], "vic"
            m = re.match(r"/api/chats/(\d+)/suggestions", p)
            if m:
                chat = c.execute("SELECT * FROM chats WHERE id=? AND user_id=?",
                                 (m.group(1), usr["id"])).fetchone()
                if not chat: return self.send_json({"error": "no such chat"}, 404)
                engine = chat["engine"] or "vic"
                history = [dict(x) for x in c.execute(
                    "SELECT role,text FROM messages WHERE chat_id=? "
                    "ORDER BY id DESC LIMIT 12", (chat["id"],)).fetchall()][::-1]
            # AI chips are a nicety: over the hourly budget, serve defaults
            # instead of erroring, so the Try row never breaks the chat.
            if rate_ok(f"u{usr['id']}", "suggest", 120, 3600):
                suggestions, source = features.kilo_suggestions(history, engine=engine)
            else:
                suggestions, source = features.fallback_suggestions(history), "fallback"
            return self.send_json({"suggestions": suggestions, "source": source})
        if p == "/api/jobs":
            usr = self.user()
            if not usr: return self.send_json({"error": "login required"}, 401)
            if self.locked(): return
            rows = c.execute("SELECT * FROM render_jobs WHERE user_id=? ORDER BY id DESC LIMIT 50", (usr["id"],)).fetchall()
            return self.send_json({"jobs": [job_public(r) for r in rows],
                                   "video_quota": video_quota(c, usr)})
        m = re.match(r"/api/jobs/(\d+)$", p)
        if m:
            usr = self.user()
            if not usr: return self.send_json({"error": "login required"}, 401)
            if self.locked(): return
            job = c.execute("SELECT * FROM render_jobs WHERE id=? AND user_id=?", (m.group(1), usr["id"])).fetchone()
            if not job: return self.send_json({"error": "no such job"}, 404)
            return self.send_json({"job": job_public(job), "video_quota": video_quota(c, usr)})
        m = re.match(r"/api/jobs/(\d+)/(video|download)", p)
        if m:
            usr = self.user()
            if not usr and not self.is_admin(): return self.send_json({"error": "login required"}, 401)
            if usr and not self.is_admin() and self.locked(): return
            job = c.execute("SELECT * FROM render_jobs WHERE id=?", (m.group(1),)).fetchone()
            if not job or (usr and job["user_id"] != usr["id"] and not self.is_admin()) or not job["video_path"] or not Path(job["video_path"]).exists():
                return self.send_json({"error": "no finished video for this job"}, 404)
            data = Path(job["video_path"]).read_bytes()
            fname = "vicx-" + re.sub(r"[^A-Za-z0-9]+", "-", (job["prompt"] or job["rule"] or "town-story")).strip("-").lower()[:50] + ".mp4"
            rng = self.headers.get("Range", "")
            start, end, code = 0, len(data)-1, 200
            mm = re.match(r"bytes=(\d+)-(\d*)", rng)
            if mm:
                start = int(mm.group(1)); end = int(mm.group(2)) if mm.group(2) else end; code = 206
            chunk = data[start:end+1]
            self.send_response(code); self.send_header("Content-Type", "video/mp4"); self.extra_headers()
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Range", f"bytes {start}-{end}/{len(data)}")
            if m.group(2) == "download":
                self.send_header("Content-Disposition", f'attachment; filename="{fname}"')
            self.send_header("Content-Length", str(len(chunk))); self.end_headers(); self.wfile.write(chunk); return
        if p == "/api/admin/applications":
            if not self.is_admin(): return self.send_json({"error": "admin login required"}, 401)
            rows = c.execute("SELECT id,user_id,username,email,status,created_at,decided_at,"
                             "(proof_path IS NOT NULL) has_proof FROM applications ORDER BY id DESC").fetchall()
            return self.send_json({"applications": [dict(r) for r in rows]})
        m = re.match(r"/api/admin/proof/(\d+)", p)
        if m:
            if not self.is_admin(): return self.send_json({"error": "admin login required"}, 401)
            app = c.execute("SELECT * FROM applications WHERE id=?", (m.group(1),)).fetchone()
            if not app or not app["proof_path"] or not Path(app["proof_path"]).exists():
                return self.send_json({"error": "no proof"}, 404)
            b = Path(app["proof_path"]).read_bytes()
            ct = "image/png" if b[:4] == b"\x89PNG" else "image/jpeg" if b[:2] == b"\xff\xd8" else "image/webp"
            self.send_response(200); self.send_header("Content-Type", ct); self.extra_headers()
            self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b); return
        return self.send_json({"error": "not found"}, 404)

    def do_POST(self):
        p = urlparse(self.path).path; ip = self.client_ip(); c = db()
        # CSRF: cookie-auth POSTs must carry a custom header (a cross-site form
        # cannot set it; cross-site fetch would need CORS preflight approval).
        if self.headers.get("X-VicX-Client") != "1":
            return self.send_json({"error": "missing X-VicX-Client header"}, 403)
        if p.startswith("/api/admin/") and self.require_admin(): return
        try: d = self.body()
        except ValueError: return self.send_json({"error": "request too large"}, 413)
        except Exception: return self.send_json({"error": "bad json"}, 400)
        if p == "/api/signup":
            if not rate_ok(ip, "signup", 10): return self.send_json({"error": "too many signups, wait a bit"}, 429)
            if str(d.get("website", "")).strip():
                return self.send_json({"error": "slow down \u2014 try again in a bit"}, 429)
            try: _age=float(d.get("form_age_ms") or 0)
            except Exception: _age=0
            if 0 < _age < 1200:
                return self.send_json({"error": "slow down \u2014 take a breath and try again"}, 429)
            username, email, pw = d.get("username", "").strip(), d.get("email", "").strip().lower(), d.get("password", "")
            if not re.fullmatch(r"[A-Za-z0-9_]{3,24}", username): return self.send_json({"error": "username: 3-24 letters/numbers/_"}, 400)
            if not re.fullmatch(r"[^@\s]+@gmail\.com", email): return self.send_json({"error": "use a Gmail address"}, 400)
            if len(pw) < 8: return self.send_json({"error": "password at least 8 characters"}, 400)
            ok_code, retry, level = code_attempt(c, email, h(ip))
            if not ok_code:
                return self.send_json({"error": code_block_message(retry, level),
                    "retry_after": retry, "cooldown_level": level}, 429)
            if c.execute("SELECT 1 FROM users WHERE username=? OR email=?", (username, email)).fetchone():
                return self.send_json({"error": "username or Gmail already has an account"}, 409)
            same_ip = c.execute("SELECT COUNT(*) n FROM users WHERE ip_hash=?", (h(ip),)).fetchone()["n"]
            code = f"{secrets.randbelow(900000)+100000:06d}"; token = secrets.token_urlsafe(32)
            cur = c.execute("INSERT INTO users(username,email,pw_hash,status,ip_hash,code_hash,code_expires,pending_token_hash,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (username, email, pw_hash(pw), "unverified", h(ip), h(code), time.time()+CODE_TTL_SEC, h(token), time.time())); c.commit()
            outbox_id = queue_verification(cur.lastrowid, username, email, code, ip_hash=h(ip))
            code_mark_sent(c, email, h(ip))
            return self.send_json({"ok": True, "pending_token": token, "delivery": "pending_personal_send",
                "outbox_id": outbox_id, "same_ip_accounts": same_ip,
                "message": "atlas will personally email your code from vicx@muse.ai. "
                           "It expires in 30 minutes — check your Gmail, then enter it here."})
        if p == "/api/resend-code":
            if not rate_ok(ip, "resend", 5): return self.send_json({"error": "too many resends, wait a bit"}, 429)
            usr = c.execute("SELECT * FROM users WHERE pending_token_hash=?", (h(d.get("pending_token", "")),)).fetchone()
            if not usr or not code_step_active(usr):
                return self.send_json({"error": "no unverified signup for this session"}, 401)
            ok_code, retry, level = code_attempt(c, usr["email"], h(ip))
            if not ok_code:
                return self.send_json({"error": code_block_message(retry, level),
                    "retry_after": retry, "cooldown_level": level}, 429)
            code = f"{secrets.randbelow(900000)+100000:06d}"
            c.execute("UPDATE users SET code_hash=?,code_expires=? WHERE id=?", (h(code), time.time()+CODE_TTL_SEC, usr["id"])); c.commit()
            outbox_id = queue_verification(usr["id"], usr["username"], usr["email"], code, ip_hash=h(ip))
            code_mark_sent(c, usr["email"], h(ip))
            return self.send_json({"ok": True, "outbox_id": outbox_id,
                "message": "New code sent — check your Gmail 📧 (and the spam folder). It expires in 30 minutes."})
        if p in ("/api/verify", "/api/proof"):
            if not rate_ok(ip, "verify", 15): return self.send_json({"error": "too many tries, wait a bit"}, 429)
            usr = c.execute("SELECT * FROM users WHERE pending_token_hash=?", (h(d.get("pending_token", "")),)).fetchone()
            if not usr: return self.send_json({"error": "signup session expired, sign up again"}, 401)
            if p == "/api/verify":
                if not code_step_active(usr): return self.send_json({"error": "already verified"}, 400)
                blocked = user_blocked(usr)
                if blocked: return self.send_json({"error": blocked}, 403)
                if usr["status"] == "rejected":
                    return self.send_json({"error": "account is rejected — login unlocks after the owner approves your application",
                                           "status": "rejected"}, 403)
                if time.time() > (usr["code_expires"] or 0): return self.send_json({"error": "code expired — tap Resend code"}, 400)
                if not hmac.compare_digest(h(str(d.get("code", "")).strip()), usr["code_hash"] or ""):
                    return self.send_json({"error": "wrong code"}, 400)
                # Code verified once: link the pending Google identity, keep
                # the account status (approved stays approved, pending stays
                # pending; only a fresh signup moves unverified -> verified).
                new_status = "verified" if usr["status"] == "unverified" else usr["status"]
                c.execute("UPDATE users SET status=?,code_hash=NULL,code_expires=NULL,"
                          "email_code_verified_at=?,"
                          "google_sub=COALESCE(pending_google_sub,google_sub),"
                          "pending_google_sub=NULL WHERE id=?",
                          (new_status, time.time(), usr["id"])); c.commit()
                if new_status == "approved":
                    c.execute("UPDATE users SET last_login=? WHERE id=?", (time.time(), usr["id"])); c.commit()
                    return self.send_json({"ok": True, "status": "approved", "username": usr["username"],
                        "next": "login", "message": "Gmail code verified ✓ You're in."},
                        cookie=self.new_session(usr["id"], 1 if usr["is_owner"] else 0))
                if new_status == "pending":
                    return self.send_json({"ok": True, "status": "pending",
                        "next": "approval",
                        "message": "Gmail code verified ✓ Your application is with the owner — login unlocks after approval."})
                return self.send_json({"ok": True, "status": new_status,
                    "next": "upload subscription-proof picture",
                    "message": "Gmail code verified ✓ Now upload your subscription-proof picture."})
            # proof — never before the email code step is done
            if code_step_active(usr) or usr["status"] not in ("verified", "pending"):
                return self.send_json({"error": "verify your Gmail code first"}, 400)
            try: raw = base64.b64decode(d.get("data_base64", ""), validate=True)
            except Exception: return self.send_json({"error": "bad picture data"}, 400)
            if len(raw) > 5*1024*1024: return self.send_json({"error": "picture max 5 MB"}, 400)
            ext = ".png" if raw[:4] == b"\x89PNG" else ".jpg" if raw[:2] == b"\xff\xd8" else ".webp" if raw[:4] == b"RIFF" else None
            if not ext: return self.send_json({"error": "picture must be PNG, JPG or WebP"}, 400)
            path = DATA / "proofs" / f"user{usr['id']}_{secrets.token_hex(6)}{ext}"
            path.write_bytes(raw)
            c.execute("UPDATE users SET status='pending',proof_path=? WHERE id=?", (str(path), usr["id"]))
            c.execute("INSERT INTO applications(user_id,username,email,proof_path,status,created_at) VALUES(?,?,?,?,?,?)",
                (usr["id"], usr["username"], usr["email"], str(path), "pending", time.time())); c.commit()
            return self.send_json({"ok": True, "status": "pending",
                "message": "Application sent. The owner personally checks your Gmail + subscription picture. Login unlocks after approval."})
        if p == "/api/login":
            if not rate_ok(ip, "login", 20): return self.send_json({"error": "too many login tries"}, 429)
            ident = d.get("identifier", "").strip()
            usr = c.execute("SELECT * FROM users WHERE username=? OR email=?", (ident, ident.lower())).fetchone()
            if not usr or not pw_ok(d.get("password", ""), usr["pw_hash"]):
                return self.send_json({"error": "wrong username/Gmail or password"}, 401)
            if usr["status"] != "approved":
                return self.send_json({"error": f"account is {usr['status']} — login unlocks after the owner approves your application",
                                       "status": usr["status"]}, 403)
            blocked = user_blocked(usr)
            if blocked: return self.send_json({"error": blocked}, 403)
            c.execute("UPDATE users SET last_login=? WHERE id=?", (time.time(), usr["id"])); c.commit()
            return self.send_json({"ok": True, "username": usr["username"],
                "is_owner": bool(usr["is_owner"]), "priority": bool(usr["priority"])},
                cookie=self.new_session(usr["id"], 1 if usr["is_owner"] else 0))
        if p == "/api/auth/google":
            if not rate_ok(ip, "google", 20): return self.send_json({"error": "too many Google sign-in tries"}, 429)
            ok, claims = features.verify_google_id_token(d.get("credential", ""))
            if not ok: return self.send_json({"error": claims}, 401)
            email, sub, name = claims["email"], claims["sub"], claims["name"]
            usr = c.execute("SELECT * FROM users WHERE google_sub=?", (sub,)).fetchone()
            if not usr:
                usr = c.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
                if usr and usr["google_sub"] and usr["google_sub"] != sub:
                    return self.send_json({"error": "this Gmail is linked to a different Google account"}, 409)
                if usr and usr["pending_google_sub"] and usr["pending_google_sub"] != sub:
                    return self.send_json({"error": "this Gmail is linking to a different Google account"}, 409)
            if not usr:
                # New Google account: STILL verify an email code first
                # (auto-sent), then proof picture + owner approval.
                base = re.sub(r"[^A-Za-z0-9_]", "", (name or email.split("@")[0]).replace(" ", "_"))[:20] or "vicxuser"
                if len(base) < 3: base = (base + "vicx")[:20]
                username, n = base, 1
                while c.execute("SELECT 1 FROM users WHERE username=?", (username,)).fetchone():
                    n += 1; username = f"{base[:20-len(str(n))]}{n}"
                cur = c.execute(
                    "INSERT INTO users(username,email,pw_hash,status,ip_hash,"
                    "created_at,google_sub,display_name) VALUES(?,?,?,?,?,?,?,?)",
                    (username, email, pw_hash(secrets.token_urlsafe(32)), "unverified",
                     h(ip), time.time(), sub, name or username))
                c.commit()
                usr = c.execute("SELECT * FROM users WHERE id=?", (cur.lastrowid,)).fetchone()
            # Existing account: keep every gate.
            blocked = user_blocked(usr)
            if blocked: return self.send_json({"error": blocked, "blocked": True}, 403)
            if usr["status"] == "rejected":
                return self.send_json({"error": "account is rejected \u2014 login unlocks after the owner approves your application",
                                       "status": "rejected"}, 403)
            if google_code_required(usr, sub):
                # New account / first Google link / never entered a code:
                # queue + auto-send ONE code (anti-spam guard; a still-valid
                # code is reused, not resent) and require it before the
                # proof/approval flow — or before login if already approved.
                token = secrets.token_urlsafe(32)
                c.execute("UPDATE users SET pending_token_hash=?,"
                          "pending_google_sub=CASE WHEN google_sub IS NULL THEN ? ELSE pending_google_sub END,"
                          "display_name=COALESCE(display_name,?) WHERE id=?",
                          (h(token), sub, name or None, usr["id"])); c.commit()
                usr = c.execute("SELECT * FROM users WHERE id=?", (usr["id"],)).fetchone()
                sent = ensure_verification_code(c, usr, ip)
                if sent["sent"]:
                    msg = ("Google sign-in \u2713 One more step: we emailed a 6-digit "
                           "verification code to your Gmail \U0001f4e7 Enter it here \u2014 "
                           "it expires in 30 minutes.")
                elif sent["existing"]:
                    msg = ("Google sign-in \u2713 Your verification code was already "
                           "sent \u2014 check your email \U0001f4e7 (and the spam folder). "
                           "Enter it here.")
                else:
                    msg = (f"Too many code requests \u2014 wait {_fmt_wait(sent['retry_after'])}, "
                           "then tap Resend code to get your verification code.")
                return self.send_json({"ok": True, "status": "code_required",
                    "account_status": usr["status"], "username": usr["username"],
                    "pending_token": token, "next": "enter verification code",
                    "code_sent": sent["sent"], "code_existing": sent["existing"],
                    "retry_after": sent.get("retry_after"), "message": msg})
            # Already code-verified + Google-linked: normal flow, no code.
            if usr["status"] in ("unverified", "verified"):
                token = secrets.token_urlsafe(32)
                c.execute("UPDATE users SET status='verified',pending_token_hash=?,"
                          "display_name=COALESCE(display_name,?) WHERE id=?",
                          (h(token), name or None, usr["id"])); c.commit()
                return self.send_json({"ok": True, "status": "verified", "username": usr["username"],
                    "pending_token": token, "next": "upload subscription-proof picture",
                    "message": "Gmail verified \u2713 Now upload your subscription-proof picture \u2014 the owner personally approves every account."})
            if usr["status"] == "pending":
                return self.send_json({"error": "account is pending \u2014 login unlocks after the owner approves your application",
                                       "status": "pending"}, 403)
            if usr["status"] != "approved":
                return self.send_json({"error": f"account is {usr['status']} \u2014 login unlocks after the owner approves your application",
                                       "status": usr["status"]}, 403)
            c.execute("UPDATE users SET last_login=?,"
                      "display_name=COALESCE(display_name,?) WHERE id=?",
                      (time.time(), name or None, usr["id"])); c.commit()
            return self.send_json({"ok": True, "username": usr["username"], "status": "approved",
                "is_owner": bool(usr["is_owner"]), "priority": bool(usr["priority"])},
                cookie=self.new_session(usr["id"], 1 if usr["is_owner"] else 0))
        if p == "/api/logout":
            ck = SimpleCookie(self.headers.get("Cookie", ""))
            if "vicx_session" in ck:
                c.execute("DELETE FROM sessions WHERE token_hash=?", (h(ck["vicx_session"].value),)); c.commit()
            ss = "None" if COOKIE_SAMESITE == "none" else "Lax"
            sec = "; Secure" if COOKIE_SECURE else ""
            return self.send_json({"ok": True}, cookie=f"vicx_session=; HttpOnly; SameSite={ss}{sec}; Path=/; Max-Age=0")
        m = re.match(r"/api/admin/applications/(\d+)/(approve|reject)", p)
        if m:
            if not self.is_admin(): return self.send_json({"error": "admin login required"}, 401)
            app = c.execute("SELECT * FROM applications WHERE id=?", (m.group(1),)).fetchone()
            if not app: return self.send_json({"error": "no such application"}, 404)
            decision = "approved" if m.group(2) == "approve" else "rejected"
            c.execute("UPDATE applications SET status=?,decided_at=? WHERE id=?", (decision, time.time(), app["id"]))
            c.execute("UPDATE users SET status=?,approved_at=? WHERE id=?",
                      (decision, time.time() if decision == "approved" else None, app["user_id"])); c.commit()
            admin_log(decision, c.execute("SELECT * FROM users WHERE id=?", (app["user_id"],)).fetchone())
            return self.send_json({"ok": True, "status": decision})
        m = re.match(r"/api/admin/users/(\d+)/(ban|unban|timeout|untimeout|delete|reset-unlock|priority|unpriority)", p)
        if m:
            if not self.is_admin(): return self.send_json({"error": "admin login required"}, 401)
            target = c.execute("SELECT * FROM users WHERE id=?", (m.group(1),)).fetchone()
            if not target: return self.send_json({"error": "no such user"}, 404)
            act = m.group(2)
            if target["is_owner"] and act in ("ban", "timeout", "delete"):
                return self.send_json({"error": "the owner account cannot be banned/timed out/deleted"}, 400)
            if act == "ban": c.execute("UPDATE users SET banned=1 WHERE id=?", (target["id"],))
            elif act == "unban": c.execute("UPDATE users SET banned=0 WHERE id=?", (target["id"],))
            elif act == "timeout":
                hours = float(d.get("hours", 24)); hours = min(max(hours, 0.01), 24*30)
                c.execute("UPDATE users SET timeout_until=?,timeout_reason=? WHERE id=?",
                          (time.time() + hours*3600, str(d.get("reason", ""))[:200], target["id"]))
            elif act == "untimeout": c.execute("UPDATE users SET timeout_until=NULL,timeout_reason=NULL WHERE id=?", (target["id"],))
            elif act == "delete":
                for tbl in ("messages",):
                    c.execute(f"DELETE FROM {tbl} WHERE chat_id IN (SELECT id FROM chats WHERE user_id=?)", (target["id"],))
                for tbl in ("chats", "render_jobs", "imported_characters", "applications", "verification_outbox", "sessions"):
                    c.execute(f"DELETE FROM {tbl} WHERE user_id=?", (target["id"],))
                c.execute("DELETE FROM users WHERE id=?", (target["id"],))
            elif act == "reset-unlock":
                c.execute("UPDATE users SET unlock_until=NULL,workink_key_hash=NULL WHERE id=?", (target["id"],))
            elif act == "priority": c.execute("UPDATE users SET priority=1 WHERE id=?", (target["id"],))
            elif act == "unpriority": c.execute("UPDATE users SET priority=0 WHERE id=?", (target["id"],))
            c.commit(); admin_log(act, target, d.get("reason", "") if act == "timeout" else "")
            return self.send_json({"ok": True, "action": act, "username": target["username"]})
        if p == "/api/admin/secrets":
            if not self.is_admin(): return self.send_json({"error": "admin login required"}, 401)
            return self.send_json({"ok": True, "secrets": features.save_secrets(d)})
        if p in ("/api/admin/secrets/test-roblox", "/api/admin/secrets/test-workink",
                 "/api/admin/secrets/test-kilo", "/api/admin/secrets/test-mail"):
            if not self.is_admin(): return self.send_json({"error": "admin login required"}, 401)
            ok, msg = (features.test_roblox_key() if p.endswith("roblox") else
                       features.test_workink() if p.endswith("workink") else
                       features.test_mail(d.get("email")) if p.endswith("mail") else
                       features.test_kilo())
            return self.send_json({"ok": ok, "message": msg})
        if p == "/api/unlock/verify":
            usr = self.user()
            if not usr: return self.send_json({"error": "login required"}, 401)
            if not usr["is_owner"] and usr["status"] != "approved":
                return self.send_json({"error": "account not approved yet"}, 403)
            blocked = user_blocked(usr)
            if blocked: return self.send_json({"error": blocked, "blocked": True}, 403)
            if not rate_ok(ip, "unlock", 15): return self.send_json({"error": "too many key tries, wait a bit"}, 429)
            token = str(d.get("token", "")).strip()
            if token and c.execute("SELECT 1 FROM users WHERE workink_key_hash=?", (h(token),)).fetchone():
                return self.send_json({"error": "That key was already used — get a fresh key"}, 400)
            ok, info = features.verify_workink_token(token, client_ip=ip)
            if not ok: return self.send_json({"error": info}, 400)
            until = time.time() + 24*3600
            c.execute("UPDATE users SET unlock_until=?,workink_key_hash=? WHERE id=?", (until, h(token), usr["id"]))
            c.execute("INSERT INTO unlock_events(user_id,created_at,unlock_until) VALUES(?,?,?)",
                      (usr["id"], time.time(), until)); c.commit()
            usr = c.execute("SELECT * FROM users WHERE id=?", (usr["id"],)).fetchone()
            return self.send_json({"ok": True, "unlock": features.unlock_state(usr, is_admin=self.is_admin()),
                "message": "Unlocked for 24 hours 🎉"})
        # logged-in area
        usr = self.user()
        if p == "/api/import":
            if not usr: return self.send_json({"error": "login required"}, 401)
            if self.locked(): return
            if not rate_ok(ip, "import", 20, 3600) or not rate_ok(f"u{usr['id']}", "import", 10, 3600):
                return self.send_json({"error": "import limit, wait a bit"}, 429)
            try:
                char = features.fetch_roblox_avatar(d.get("link", ""))
            except ValueError as e:
                return self.send_json({"error": str(e)}, 400)
            except Exception as e:
                return self.send_json({"error": f"Roblox lookup failed ({type(e).__name__}) — check the link/username"}, 502)
            existing = c.execute("SELECT id FROM imported_characters WHERE user_id=? AND roblox_user_id=?",
                                 (usr["id"], char["roblox_user_id"])).fetchone()
            if existing:
                return self.send_json({"ok": True, "character_id": existing["id"], "already": True,
                    "message": f"{char['username']} is already in your characters"})
            cur = c.execute('''INSERT INTO imported_characters(user_id,roblox_user_id,username,display_name,thumbnail,assets_json,set_json,created_at)
                VALUES(?,?,?,?,?,?,?,?)''', (usr["id"], char["roblox_user_id"], char["username"],
                char["display_name"], char["thumbnail"], json.dumps(char["assets"]),
                json.dumps(char["set"]), time.time())); c.commit()
            dest = DATA / "imports" / str(usr["id"]) / str(cur.lastrowid)
            downloaded, pending, note = features.download_import_items(char, dest)
            (dest).mkdir(parents=True, exist_ok=True)
            (dest / "set.json").write_text(json.dumps(char["set"], indent=2))
            c.execute("UPDATE imported_characters SET set_json=?,items_downloaded=?,items_pending=?,import_note=? WHERE id=?",
                      (json.dumps(char["set"]), downloaded, pending, note, cur.lastrowid)); c.commit()
            return self.send_json({"ok": True, "character_id": cur.lastrowid, "username": char["username"],
                "thumbnail": char["thumbnail"], "items_downloaded": downloaded, "items_pending": pending,
                "message": f"Imported {char['username']} to your account" +
                           (f" — {downloaded} items downloaded with your Open Cloud API" if downloaded else
                            f" — {pending} items pending Open Cloud key" if pending else "")})
        m = re.match(r"/api/characters/(\d+)/delete", p)
        if m:
            if not usr: return self.send_json({"error": "login required"}, 401)
            if self.locked(): return
            cur = c.execute("DELETE FROM imported_characters WHERE id=? AND user_id=?", (m.group(1), usr["id"])); c.commit()
            if not cur.rowcount: return self.send_json({"error": "no such character"}, 404)
            return self.send_json({"ok": True})
        if p == "/api/settings":
            if not usr: return self.send_json({"error": "login required"}, 401)
            name = str(d.get("display_name", "")).strip()[:40]
            color = str(d.get("avatar_color", "")).strip()
            theme = d.get("theme") if d.get("theme") in ("black", "white") else None
            accent = d.get("accent") if d.get("accent") in ("sky","green","purple","pink","orange") else None
            if name: c.execute("UPDATE users SET display_name=? WHERE id=?", (name, usr["id"]))
            if re.fullmatch(r"#[0-9a-fA-F]{6}", color):
                c.execute("UPDATE users SET avatar_color=? WHERE id=?", (color, usr["id"]))
            if theme: c.execute("UPDATE users SET theme=? WHERE id=?", (theme, usr["id"]))
            if accent: c.execute("UPDATE users SET accent=? WHERE id=?", (accent, usr["id"]))
            c.commit()
            usr = c.execute("SELECT * FROM users WHERE id=?", (usr["id"],)).fetchone()
            return self.send_json({"ok": True, "profile": profile_of(usr), "usage": usage_of(c, usr)})
        if p == "/api/folders":
            if not usr: return self.send_json({"error": "login required"}, 401)
            if self.locked(): return
            name = str(d.get("name", "")).strip()[:60] or "New folder"
            cur = c.execute("INSERT INTO folders(user_id,name,created_at,updated_at) VALUES(?,?,?,?)",
                            (usr["id"], name, time.time(), time.time())); c.commit()
            return self.send_json({"ok": True, "folder_id": cur.lastrowid, "name": name})
        m = re.match(r"/api/folders/(\d+)/(rename|delete|collapse)", p)
        if m:
            if not usr: return self.send_json({"error": "login required"}, 401)
            if self.locked(): return
            folder = c.execute("SELECT * FROM folders WHERE id=? AND user_id=?",
                               (m.group(1), usr["id"])).fetchone()
            if not folder: return self.send_json({"error": "no such folder"}, 404)
            if m.group(2) == "rename":
                name = str(d.get("name", "")).strip()[:60]
                if name: c.execute("UPDATE folders SET name=?,updated_at=? WHERE id=?",
                                   (name, time.time(), folder["id"]))
            elif m.group(2) == "collapse":
                c.execute("UPDATE folders SET collapsed=? WHERE id=?",
                          (1 if d.get("collapsed") else 0, folder["id"]))
            else:  # delete folder, chats move back to unfiled (not deleted)
                c.execute("UPDATE chats SET folder_id=NULL WHERE folder_id=? AND user_id=?",
                          (folder["id"], usr["id"]))
                c.execute("DELETE FROM folders WHERE id=?", (folder["id"],))
            c.commit(); return self.send_json({"ok": True})
        m = re.match(r"/api/chats/(\d+)/move", p)
        if m:
            if not usr: return self.send_json({"error": "login required"}, 401)
            if self.locked(): return
            chat = c.execute("SELECT * FROM chats WHERE id=? AND user_id=?",
                             (m.group(1), usr["id"])).fetchone()
            if not chat: return self.send_json({"error": "no such chat"}, 404)
            fid = d.get("folder_id")
            if fid is not None:
                if not c.execute("SELECT 1 FROM folders WHERE id=? AND user_id=?",
                                 (fid, usr["id"])).fetchone():
                    return self.send_json({"error": "no such folder"}, 404)
            c.execute("UPDATE chats SET folder_id=?,updated_at=? WHERE id=?",
                      (fid, time.time(), chat["id"])); c.commit()
            return self.send_json({"ok": True, "folder_id": fid})
        if p == "/api/chats":
            if not usr: return self.send_json({"error": "login required"}, 401)
            if self.locked(): return
            fid = d.get("folder_id")
            if fid is not None and not c.execute(
                    "SELECT 1 FROM folders WHERE id=? AND user_id=?", (fid, usr["id"])).fetchone():
                return self.send_json({"error": "no such folder"}, 404)
            cur = c.execute("INSERT INTO chats(user_id,title,engine,folder_id,created_at,updated_at) VALUES(?,?,?,?,?,?)",
                (usr["id"], d.get("title", "New town story")[:80],
                 d.get("engine") if d.get("engine") in ("vic", "light") else "vic",
                 fid, time.time(), time.time())); c.commit()
            c.execute("INSERT INTO messages(chat_id,role,text,created_at) VALUES(?,?,?,?)",
                (cur.lastrowid, "assistant", "Hey! I'm the VicX AI 🎬 Ask me for video ideas, pick one, and I'll write the script — then say \"make the video\" and I'll render it in the cloud. (Vic Engine Blender is on by default.)", time.time())); c.commit()
            return self.send_json({"ok": True, "chat_id": cur.lastrowid})
        m = re.match(r"/api/chats/(\d+)/(rename|delete|message)", p)
        if m:
            if not usr: return self.send_json({"error": "login required"}, 401)
            if self.locked(): return
            chat = c.execute("SELECT * FROM chats WHERE id=? AND user_id=?", (m.group(1), usr["id"])).fetchone()
            if not chat: return self.send_json({"error": "no such chat"}, 404)
            if m.group(2) == "rename":
                c.execute("UPDATE chats SET title=?,updated_at=? WHERE id=?", (d.get("title", "")[:80] or chat["title"], time.time(), chat["id"])); c.commit()
                return self.send_json({"ok": True})
            if m.group(2) == "delete":
                summary = delete_chat_cleanup(c, chat)
                return self.send_json({"ok": True, "cleanup": summary})
            if m.group(2) == "message" and not rate_ok(f"u{usr['id']}", "message", 60, 3600):
                return self.send_json({"error": "message limit, wait a bit"}, 429)
            text = d.get("text", "").strip()[:2000]
            if not text: return self.send_json({"error": "empty message"}, 400)
            engine = d.get("engine") if d.get("engine") in ("vic", "light") else "vic"
            run_id = re.sub(r"[^A-Za-z0-9\-]", "", str(d.get("run_id") or ""))[:40] or f"run-{int(time.time()*1000)}"
            log_activity(chat["id"], usr["id"], run_id, "thinking", "Thinking…",
                f"engine={'Vic Engine (Blender)' if engine=='vic' else 'Vic Engine Light'}", "running")
            log_activity(chat["id"], usr["id"], run_id, "command", "Received your message",
                f"{len(text.split())} words", "done")
            c.execute("INSERT INTO messages(chat_id,role,text,created_at) VALUES(?,?,?,?)", (chat["id"], "user", text, time.time()))
            c.execute("UPDATE chats SET engine=?,updated_at=? WHERE id=?", (engine, time.time(), chat["id"])); c.commit()
            title, script = RULES.get(d.get("rule", ""), (None, None))
            history = [dict(x) for x in c.execute(
                "SELECT role,text FROM messages WHERE chat_id=? ORDER BY id DESC LIMIT 20",
                (chat["id"],)).fetchall()][::-1]
            ai, ai_model, action, ai_info = False, None, None, {}
            log_activity(chat["id"], usr["id"], run_id, "command", "Loading chat context",
                f"{len(history)} messages · ai_skill.md persona", "done")
            if script:
                reply = f"Love it — “{title}”. Script ready: {script} Say \"make the video\" and I'll render it."
            elif not rate_ok(f"u{usr['id']}", "ai", 30, 3600):
                log_activity(chat["id"], usr["id"], run_id, "command", "AI hourly limit hit", "30/hour per user", "error")
                reply = "AI limit for this hour — wait a bit, then send again. Your idea is saved in this chat."
            else:
                try:
                    raw, info = features.kilo_chat(
                        history, engine=engine,
                        on_event=lambda kind, title, detail, status:
                            log_activity(chat["id"], usr["id"], run_id, kind, title, detail, status))
                    ai, ai_model, ai_info = True, info.get("model"), info
                    reply, action = features.parse_vicx_action(raw)
                    log_activity(chat["id"], usr["id"], run_id, "command", "Parsing AI reply",
                        "make_video action found" if action else "chat reply (no render action)", "done")
                    if not reply:
                        reply = "On it! 🎬" if action else "Hmm, say that again?"
                except RuntimeError as e:
                    log_activity(chat["id"], usr["id"], run_id, "command", "AI call failed", str(e), "error")
                    reply = (f"{e}. Your idea is saved — send again to retry, or say "
                             f"\"make the video\" and I'll render from your words.")
            # "make the video" = queue cloud render. Server guard: only when
            # the user clearly asked AND a real script is ready (AI action
            # block, rule script, or last AI script in this chat).
            job_id, quota = None, video_quota(c, usr)
            wants_video = bool(re.search(
                r"\b(make|create|render|generate|start)\b[^.]{0,40}\b(video|it|this)\b"
                r"|\bmake the video\b|\brender it\b|\bgo ahead\b|\byes[, ]+(make|render)\b",
                text, re.I))
            thought = (ai_info.get("reasoning") or
                       plan_summary(text, reply, action, wants_video))
            log_activity(chat["id"], usr["id"], run_id, "thought",
                "Thought / plan" + (" (from model reasoning)" if ai_info.get("reasoning") else ""),
                thought, "done")
            if wants_video:
                log_activity(chat["id"], usr["id"], run_id, "command",
                    "Checking unlock + daily quota",
                    "owner exempt" if quota["exempt"] else
                    f"{quota['remaining']}/{quota['limit']} videos left today", "done")
                if action:
                    title, script, engine = action["title"], action["script"], action["engine"]
                elif not script:
                    found = last_ai_script(history, reply if ai else "")
                    if found: title, script = found
                if not script:
                    log_activity(chat["id"], usr["id"], run_id, "command",
                        "No ready script — not queueing a render", "pick an idea first", "error")
                    reply += ("\n\nPick an idea first (or tell me your town rule) "
                              "and I'll write the script — then say \"make the video\" "
                              "and I'll render it in the cloud. 🎬")
                elif not quota["exempt"] and quota["remaining"] <= 0:
                    log_activity(chat["id"], usr["id"], run_id, "command",
                        "Daily video limit reached", f"{DAILY_VIDEO_LIMIT}/day", "error")
                    reply += (f"\n\nDaily limit reached: {DAILY_VIDEO_LIMIT} videos per day — "
                              "your next slot opens within 24h of your oldest video today.")
                else:
                    character = None
                    if d.get("character_id"):
                        row = c.execute("SELECT * FROM imported_characters WHERE id=? AND user_id=?",
                                        (d["character_id"], usr["id"])).fetchone()
                        if row: character = json.loads(row["set_json"])
                    prompt = f"TITLE: {title or 'My town story'}\nSCRIPT: {script}"[:2200]
                    cur = c.execute("INSERT INTO render_jobs(user_id,chat_id,engine,rule,prompt,status,stage,backend,backend_message,log,character_id,character_name,character_json,created_at,updated_at) VALUES(?,?,?,?,?,'queued_colab_gpu','Queued for Colab GPU (one render at a time)','colab_gpu','Queued for Colab GPU','',?,?,?,?,?)",
                        (usr["id"], chat["id"], engine, d.get("rule", ""), prompt,
                         d.get("character_id") or None, character["name"] if character else None,
                         json.dumps(character) if character else None, time.time(), time.time())); c.commit()
                    job_id = cur.lastrowid
                    log_activity(chat["id"], usr["id"], run_id, "command",
                        f"Queueing cloud render job #{job_id}",
                        f"{'Vic Engine (Blender)' if engine=='vic' else 'Vic Engine Light'} · Colab GPU"
                        + (" · priority" if (usr["priority"] or usr["is_owner"]) else ""), "done", job_id=job_id)
                    enqueue_job(job_id, priority=2 if usr["is_owner"] else 1 if usr["priority"] else 0)
                    quota = video_quota(c, usr)
                    reply += (f"\n\n🎬 Job #{job_id} queued for Colab GPU cloud render on "
                              f"{'Vic Engine (Blender)' if engine == 'vic' else 'Vic Engine Light'}"
                              f"{' — priority 👑' if (usr['priority'] or usr['is_owner']) else ''}. "
                              "I'll post here when it starts/finishes — finished video appears "
                              "below this chat. If the GPU is full: "
                              "GPU on queue — using CPU cores.")
            c.execute("INSERT INTO messages(chat_id,role,text,created_at) VALUES(?,?,?,?)", (chat["id"], "assistant", reply, time.time()))
            c.execute("UPDATE chats SET updated_at=? WHERE id=?", (time.time(), chat["id"])); c.commit()
            log_activity(chat["id"], usr["id"], run_id, "thinking", "Done thinking",
                f"job #{job_id} queued" if job_id else "reply sent", "done", job_id=job_id)
            return self.send_json({"ok": True, "reply": reply, "ai": ai, "ai_model": ai_model,
                                   "engine": engine, "job_id": job_id, "video_quota": quota,
                                   "run_id": run_id})
        if p == "/api/jobs":
            if not usr: return self.send_json({"error": "login required"}, 401)
            if self.locked(): return
            quota = video_quota(c, usr)
            if not quota["exempt"] and quota["remaining"] <= 0:
                hrs = max(1, round((quota["reset_at"] - time.time()) / 3600)) if quota["reset_at"] else 24
                return self.send_json({
                    "error": f"Daily limit reached: {DAILY_VIDEO_LIMIT} videos per day. "
                             f"Your next video slot opens in about {hrs}h "
                             f"({time.strftime('%Y-%m-%d %H:%M', time.localtime(quota['reset_at'])) if quota['reset_at'] else 'tomorrow'}).",
                    "video_quota": quota}, 429)
            engine = d.get("engine", "vic")
            if engine not in ("vic", "light"): return self.send_json({"error": "pick vic or light"}, 400)
            chat = c.execute("SELECT * FROM chats WHERE id=? AND user_id=?", (d.get("chat_id"), usr["id"])).fetchone()
            if not chat: return self.send_json({"error": "pick a chat first"}, 400)
            character = None
            if d.get("character_id"):
                row = c.execute("SELECT * FROM imported_characters WHERE id=? AND user_id=?",
                                (d["character_id"], usr["id"])).fetchone()
                if not row: return self.send_json({"error": "that character is not in your account"}, 404)
                character = json.loads(row["set_json"])
            cur = c.execute("INSERT INTO render_jobs(user_id,chat_id,engine,rule,prompt,status,stage,backend,backend_message,log,character_id,character_name,character_json,created_at,updated_at) VALUES(?,?,?,?,?,'queued_colab_gpu','Queued for Colab GPU (one render at a time)','colab_gpu','Queued for Colab GPU','',?,?,?,?,?)",
                (usr["id"], chat["id"], engine, d.get("rule", ""), d.get("prompt", "")[:2000],
                 d.get("character_id") or None, character["name"] if character else None,
                 json.dumps(character) if character else None, time.time(), time.time())); c.commit()
            log_activity(chat["id"], usr["id"], f"job-{cur.lastrowid}", "command",
                f"Queueing cloud render job #{cur.lastrowid}",
                f"{engine} · Colab GPU", "done", job_id=cur.lastrowid)
            enqueue_job(cur.lastrowid, priority=2 if usr["is_owner"] else 1 if usr["priority"] else 0)
            return self.send_json({"ok": True, "job_id": cur.lastrowid, "status": "queued_colab_gpu",
                "video_quota": video_quota(c, usr),
                "backend": "colab_gpu",
                "priority": bool(usr["priority"] or usr["is_owner"]),
                "message": "Queued for Colab GPU" + (" (priority — jumps the queue 👑)" if (usr["priority"] or usr["is_owner"]) else "") + ". If the GPU is full: GPU on queue — using CPU cores."})
        return self.send_json({"error": "not found"}, 404)

if __name__ == "__main__":
    db(); seed_owner()
    print(f"VicX running at http://{HOST}:{PORT}  data={DATA}  email_configured={email_configured()}")
    ThreadingHTTPServer((HOST, PORT), H).serve_forever()
