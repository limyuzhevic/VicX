#!/usr/bin/env python3
"""VicX — full working local app. Python stdlib only (http.server + sqlite3).

Real: SQLite dataset on this computer, hashed passwords, email-code step
(code generated/stored hashed; delivered via SMTP/Resend if configured, else
written to a local owner outbox — never fake-sent), subscription-proof upload,
owner approval queue, persisted chats, both engines detected on this machine,
persisted render jobs with a one-at-a-time worker invoking the real engines'
script/validation pipeline stages.
Render jobs run on Kaggle (private GPU kernel per job, deleted after);
verification codes are queued for atlas to personally email from
vicx@muse.ai (Muse Mail). Public hosting fixed later.
"""
import base64, hashlib, hmac, json, os, re, secrets, smtplib, sqlite3, subprocess
import threading, time, urllib.request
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
    cols=[r[1] for r in c.execute("PRAGMA table_info(render_jobs)")]
    for col in ("video_path","kaggle_slug","kaggle_status"):
        if col not in cols: c.execute(f"ALTER TABLE render_jobs ADD COLUMN {col} TEXT")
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

def admin_password():
    if os.environ.get("VICX_ADMIN_PASSWORD"): return os.environ["VICX_ADMIN_PASSWORD"]
    p = DATA / "ADMIN.txt"
    if not p.exists():
        DATA.mkdir(parents=True, exist_ok=True)
        p.write_text("VicX owner admin password (keep private):\n" + secrets.token_urlsafe(18) + "\n")
        os.chmod(p, 0o600)
    return p.read_text().strip().splitlines()[-1].strip()

# ---------- verification: atlas personally emails the code ----------
def email_configured():
    return True  # personal-send mode: atlas emails from vicx@muse.ai (Muse Mail)

def queue_verification(user_id, username, email, code):
    """Queue code for atlas to personally send via Muse Mail. Never auto-sent here."""
    c = db(); now = time.time()
    cur = c.execute("INSERT INTO verification_outbox(user_id,username,email,code,status,created_at,expires_at) VALUES(?,?,?,?,?,?,?)",
                    (user_id, username, email, code, "pending_send", now, now + 900)); c.commit()
    entry = {"id": cur.lastrowid, "user_id": user_id, "username": username, "email": email,
             "code": code, "status": "pending_send", "created_at": now, "expires_at": now + 900,
             "from": "vicx@muse.ai",
             "email_subject": "Your VicX verification code",
             "email_text": f"Hi {username}, your VicX verification code is {code}. "
                           "It expires in 15 minutes. Enter it on VicX, then upload your "
                           "subscription-proof picture — the owner personally approves every account. — atlas"}
    with open(DATA / "verification_outbox.jsonl", "a") as f:
        f.write(json.dumps(entry) + "\n")
    os.chmod(DATA / "verification_outbox.jsonl", 0o600)
    return cur.lastrowid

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
        {"id": "vic", "name": "Vic Engine (Blender)", "path": str(VIC_ENGINE),
         "installed": vic_ok, "ready": bool(vic_ok and blender and kokoro),
         "detail": f"Blender {'found: '+str(blender[-1]) if blender else 'NOT found'} · Kokoro voice {'ready' if kokoro else 'missing'} · assets {'present' if (VIC_ENGINE/'assets/anims/r15.json').exists() else 'missing'} · renderer auto (GPU Cycles if available, Eevee fallback). Full 1080x1920 render is slow on this VM (no GPU)."},
        {"id": "light", "name": "Vic Engine Light", "path": str(VIC_LIGHT),
         "installed": light_ok, "ready": bool(light_ok and light_deps and light_chrome),
         "detail": f"Code + 38 character sets present · Node render deps {'installed' if light_deps else 'NOT installed yet (needs npm install in template/ — puppeteer/three)'} · rendering Chrome {'installed' if light_chrome else 'NOT installed yet (needs: npx puppeteer browsers install chrome)'} · free version for everyone."},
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
        "-shortest","-c:v","libx264","-pix_fmt","yuv420p","-c:a","aac","-movflags","+faststart",str(out)],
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

# ---------- render worker (one at a time) ----------
job_lock = threading.Lock()
def run_job(job_id):
    with job_lock:
        c = db(); job = c.execute("SELECT * FROM render_jobs WHERE id=?", (job_id,)).fetchone()
        if not job: return
        def upd(status, stage, log="", out=None):
            c.execute("UPDATE render_jobs SET status=?,stage=?,log=log||?,output_path=COALESCE(?,output_path),updated_at=? WHERE id=?",
                      (status, stage, log, out, time.time(), job_id)); c.commit()
        upd("running", "writing script")
        jdir = DATA / "jobs" / str(job_id); jdir.mkdir(parents=True, exist_ok=True)
        title, script = RULES.get(job["rule"], (job["prompt"][:60] or "My town story",
            f"In this town, {job['prompt'].strip() or 'something strange happens every morning'}. "
            "At first nobody believes it. Then it happens to the Mayor in front of the whole town. "
            "Everyone works together, and by sunset the strange rule becomes the town's favourite tradition."))
        (jdir / "script.txt").write_text(script + "\n")
        (jdir / "story.json").write_text(json.dumps({"title": title, "rule": job["rule"],
            "prompt": job["prompt"], "engine": job["engine"], "script": script}, indent=2))
        log = f"Script written ({len(script.split())} words): {title}\n"
        # ---- Kaggle render: private GPU kernel per job, deleted after ----
        if os.environ.get("VICX_KAGGLE_RENDER", "1") != "0":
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
                stage = "script + clip plan created in Vic Engine, sets validated (local fallback after Kaggle attempt above)."
            else:
                upd("running", "Vic Engine Light: validating character sets", log)
                r = subprocess.run(["node", "sets.mjs", "check"], cwd=VIC_LIGHT / "template",
                    capture_output=True, text=True, timeout=120)
                log2 = f"$ node sets.mjs check\n{r.stdout[-2000:]}{r.stderr}\n"
                ok = r.returncode == 0
                stage = "script + story.json written, Light character sets validated (local fallback after Kaggle attempt above)."
            video=None; probe={}
            if ok:
                upd("running", "rendering playable preview video", log2)
                video=make_preview_video(jdir,title,script,job["engine"])
                probe=probe_video(video)
                log2+=f"\npreview video: {video} probe(C++ media_probe)={json.dumps(probe)}\n"
                stage+=f" Playable preview video ready below the chat ({probe.get('width')}x{probe.get('height')}, {probe.get('duration_sec')}s) — preview fallback, see Kaggle log above."
                c.execute("UPDATE render_jobs SET video_path=? WHERE id=?",(str(video),job_id)); c.commit()
            (jdir / "log.txt").write_text(log + log2)
            upd("done" if ok else "failed", stage, log2, str(video) if video else str(jdir / "script.txt"))
            c.execute("INSERT INTO messages(chat_id,role,text,created_at) VALUES(?,?,?,?)",
                (job["chat_id"], "assistant",
                 f"Job #{job_id} {'finished' if ok else 'failed'}: {stage} Video is below this chat — play, download, or save it.", time.time()))
            c.commit()
        except Exception as e:
            upd("failed", f"error: {e}", log)

# ---------- http ----------
RATE = {}
def rate_ok(ip, bucket, limit=20, window=600):
    now = time.time(); k = (ip, bucket)
    RATE[k] = [t for t in RATE.get(k, []) if now - t < window]
    if len(RATE[k]) >= limit: return False
    RATE[k].append(now); return True

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def send_json(self, obj, code=200, cookie=None):
        b = json.dumps(obj).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        if cookie: self.send_header("Set-Cookie", cookie)
        self.end_headers(); self.wfile.write(b)
    def body(self):
        n = int(self.headers.get("Content-Length", 0))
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
        s = self.session(); return bool(s and s["is_admin"])
    def new_session(self, user_id=None, admin=0):
        tok = secrets.token_urlsafe(32); c = db()
        c.execute("INSERT INTO sessions VALUES(?,?,?,?)", (h(tok), user_id, admin, time.time() + 7*86400)); c.commit()
        return f"vicx_session={tok}; HttpOnly; SameSite=Lax; Path=/; Max-Age={7*86400}"

    def do_GET(self):
        u = urlparse(self.path); p = u.path
        if p in ("/", "/admin"):
            b = (PUBLIC / "index.html").read_bytes()
            self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b); return
        if p.startswith("/public/"):
            f = (PUBLIC / p[len("/public/"):]).resolve()
            if PUBLIC.resolve() not in f.parents: return self.send_json({"error":"not found"},404)
            if f.exists():
                b = f.read_bytes(); ct = {".png": "image/png", ".jpg": "image/jpeg",
                    ".js": "text/javascript", ".css": "text/css"}.get(f.suffix, "application/octet-stream")
                self.send_response(200); self.send_header("Content-Type", ct)
                self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b); return
        c = db()
        if p == "/api/health":
            return self.send_json({"ok": True, "verification": "atlas personally emails codes from vicx@muse.ai",
                "kaggle_render": os.environ.get("VICX_KAGGLE_RENDER", "1") != "0",
                "kaggle_daily_cap": int(os.environ.get("VICX_KAGGLE_DAILY_CAP", "10")),
                "pending_verification_emails": c.execute(
                    "SELECT COUNT(*) n FROM verification_outbox WHERE status='pending_send'").fetchone()["n"],
                "users": c.execute("SELECT COUNT(*) n FROM users").fetchone()["n"]})
        if p == "/api/engines": return self.send_json({"engines": engines(), "rules":
            [{"id": k, "title": v[0]} for k, v in RULES.items()]})
        if p == "/api/me":
            usr = self.user()
            return self.send_json({"user": ({"username": usr["username"], "email": usr["email"],
                "status": usr["status"]} if usr else None), "admin": self.is_admin()})
        if p == "/api/chats":
            usr = self.user()
            if not usr: return self.send_json({"error": "login required"}, 401)
            rows = c.execute("SELECT * FROM chats WHERE user_id=? ORDER BY updated_at DESC", (usr["id"],)).fetchall()
            return self.send_json({"chats": [dict(r) for r in rows]})
        m = re.match(r"/api/chats/(\d+)/messages", p)
        if m:
            usr = self.user()
            if not usr: return self.send_json({"error": "login required"}, 401)
            chat = c.execute("SELECT * FROM chats WHERE id=? AND user_id=?", (m.group(1), usr["id"])).fetchone()
            if not chat: return self.send_json({"error": "no such chat"}, 404)
            msgs = c.execute("SELECT role,text,created_at FROM messages WHERE chat_id=? ORDER BY id", (chat["id"],)).fetchall()
            return self.send_json({"chat": dict(chat), "messages": [dict(x) for x in msgs]})
        if p == "/api/jobs":
            usr = self.user()
            if not usr: return self.send_json({"error": "login required"}, 401)
            rows = c.execute("SELECT id,chat_id,engine,rule,prompt,status,stage,output_path,video_path,created_at FROM render_jobs WHERE user_id=? ORDER BY id DESC LIMIT 50", (usr["id"],)).fetchall()
            return self.send_json({"jobs": [dict(r) for r in rows]})
        m = re.match(r"/api/jobs/(\d+)$", p)
        if m:
            usr = self.user()
            if not usr: return self.send_json({"error": "login required"}, 401)
            job = c.execute("SELECT * FROM render_jobs WHERE id=? AND user_id=?", (m.group(1), usr["id"])).fetchone()
            if not job: return self.send_json({"error": "no such job"}, 404)
            return self.send_json({"job": dict(job)})
        m = re.match(r"/api/jobs/(\d+)/(video|download)", p)
        if m:
            usr = self.user()
            if not usr and not self.is_admin(): return self.send_json({"error": "login required"}, 401)
            job = c.execute("SELECT * FROM render_jobs WHERE id=?", (m.group(1),)).fetchone()
            if not job or (usr and job["user_id"] != usr["id"]) or not job["video_path"] or not Path(job["video_path"]).exists():
                return self.send_json({"error": "no finished video for this job"}, 404)
            data = Path(job["video_path"]).read_bytes()
            fname = "vicx-" + re.sub(r"[^A-Za-z0-9]+", "-", (job["prompt"] or job["rule"] or "town-story")).strip("-").lower()[:50] + ".mp4"
            rng = self.headers.get("Range", "")
            start, end, code = 0, len(data)-1, 200
            mm = re.match(r"bytes=(\d+)-(\d*)", rng)
            if mm:
                start = int(mm.group(1)); end = int(mm.group(2)) if mm.group(2) else end; code = 206
            chunk = data[start:end+1]
            self.send_response(code); self.send_header("Content-Type", "video/mp4")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Range", f"bytes {start}-{end}/{len(data)}")
            if m.group(2) == "download":
                self.send_header("Content-Disposition", f'attachment; filename="{fname}"')
            self.send_header("Content-Length", str(len(chunk))); self.end_headers(); self.wfile.write(chunk); return
        if p == "/api/admin/applications":
            if not self.is_admin(): return self.send_json({"error": "admin login required"}, 401)
            rows = c.execute("SELECT * FROM applications ORDER BY id DESC").fetchall()
            return self.send_json({"applications": [dict(r) for r in rows]})
        m = re.match(r"/api/admin/proof/(\d+)", p)
        if m:
            if not self.is_admin(): return self.send_json({"error": "admin login required"}, 401)
            app = c.execute("SELECT * FROM applications WHERE id=?", (m.group(1),)).fetchone()
            if not app or not app["proof_path"] or not Path(app["proof_path"]).exists():
                return self.send_json({"error": "no proof"}, 404)
            b = Path(app["proof_path"]).read_bytes()
            ct = "image/png" if b[:4] == b"\x89PNG" else "image/jpeg" if b[:2] == b"\xff\xd8" else "image/webp"
            self.send_response(200); self.send_header("Content-Type", ct)
            self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b); return
        return self.send_json({"error": "not found"}, 404)

    def do_POST(self):
        p = urlparse(self.path).path; ip = self.client_address[0]; c = db()
        try: d = self.body()
        except Exception: return self.send_json({"error": "bad json"}, 400)
        if p == "/api/signup":
            if not rate_ok(ip, "signup", 10): return self.send_json({"error": "too many signups, wait a bit"}, 429)
            username, email, pw = d.get("username", "").strip(), d.get("email", "").strip().lower(), d.get("password", "")
            if not re.fullmatch(r"[A-Za-z0-9_]{3,24}", username): return self.send_json({"error": "username: 3-24 letters/numbers/_"}, 400)
            if not re.fullmatch(r"[^@\s]+@gmail\.com", email): return self.send_json({"error": "use a Gmail address"}, 400)
            if len(pw) < 8: return self.send_json({"error": "password at least 8 characters"}, 400)
            if c.execute("SELECT 1 FROM users WHERE username=? OR email=?", (username, email)).fetchone():
                return self.send_json({"error": "username or Gmail already has an account"}, 409)
            same_ip = c.execute("SELECT COUNT(*) n FROM users WHERE ip_hash=?", (h(ip),)).fetchone()["n"]
            code = f"{secrets.randbelow(900000)+100000:06d}"; token = secrets.token_urlsafe(32)
            cur = c.execute("INSERT INTO users(username,email,pw_hash,status,ip_hash,code_hash,code_expires,pending_token_hash,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (username, email, pw_hash(pw), "unverified", h(ip), h(code), time.time()+900, h(token), time.time())); c.commit()
            outbox_id = queue_verification(cur.lastrowid, username, email, code)
            return self.send_json({"ok": True, "pending_token": token, "delivery": "pending_personal_send",
                "outbox_id": outbox_id, "same_ip_accounts": same_ip,
                "message": "atlas will personally email your code from vicx@muse.ai. "
                           "It expires in 15 minutes — check your Gmail, then enter it here."})
        if p == "/api/resend-code":
            if not rate_ok(ip, "resend", 5): return self.send_json({"error": "too many resends, wait a bit"}, 429)
            usr = c.execute("SELECT * FROM users WHERE pending_token_hash=?", (h(d.get("pending_token", "")),)).fetchone()
            if not usr or usr["status"] != "unverified":
                return self.send_json({"error": "no unverified signup for this session"}, 401)
            code = f"{secrets.randbelow(900000)+100000:06d}"
            c.execute("UPDATE users SET code_hash=?,code_expires=? WHERE id=?", (h(code), time.time()+900, usr["id"])); c.commit()
            outbox_id = queue_verification(usr["id"], usr["username"], usr["email"], code)
            return self.send_json({"ok": True, "outbox_id": outbox_id,
                "message": "New code queued — atlas will personally email it from vicx@muse.ai. It expires in 15 minutes."})
        if p in ("/api/verify", "/api/proof"):
            usr = c.execute("SELECT * FROM users WHERE pending_token_hash=?", (h(d.get("pending_token", "")),)).fetchone()
            if not usr: return self.send_json({"error": "signup session expired, sign up again"}, 401)
            if p == "/api/verify":
                if usr["status"] != "unverified": return self.send_json({"error": "already verified"}, 400)
                if time.time() > (usr["code_expires"] or 0): return self.send_json({"error": "code expired"}, 400)
                if not hmac.compare_digest(h(str(d.get("code", "")).strip()), usr["code_hash"] or ""):
                    return self.send_json({"error": "wrong code"}, 400)
                c.execute("UPDATE users SET status='verified',code_hash=NULL WHERE id=?", (usr["id"],)); c.commit()
                return self.send_json({"ok": True, "next": "upload subscription-proof picture"})
            # proof
            if usr["status"] not in ("verified", "pending"): return self.send_json({"error": "verify your Gmail code first"}, 400)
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
            return self.send_json({"ok": True, "username": usr["username"]}, cookie=self.new_session(usr["id"]))
        if p == "/api/logout":
            ck = SimpleCookie(self.headers.get("Cookie", ""))
            if "vicx_session" in ck:
                c.execute("DELETE FROM sessions WHERE token_hash=?", (h(ck["vicx_session"].value),)); c.commit()
            return self.send_json({"ok": True}, cookie="vicx_session=; HttpOnly; Path=/; Max-Age=0")
        if p == "/api/admin/login":
            if not rate_ok(ip, "admin", 10): return self.send_json({"error": "too many tries"}, 429)
            if not hmac.compare_digest(str(d.get("password", "")), admin_password()):
                return self.send_json({"error": "wrong admin password"}, 401)
            return self.send_json({"ok": True}, cookie=self.new_session(None, 1))
        m = re.match(r"/api/admin/applications/(\d+)/(approve|reject)", p)
        if m:
            if not self.is_admin(): return self.send_json({"error": "admin login required"}, 401)
            app = c.execute("SELECT * FROM applications WHERE id=?", (m.group(1),)).fetchone()
            if not app: return self.send_json({"error": "no such application"}, 404)
            decision = "approved" if m.group(2) == "approve" else "rejected"
            c.execute("UPDATE applications SET status=?,decided_at=? WHERE id=?", (decision, time.time(), app["id"]))
            c.execute("UPDATE users SET status=?,approved_at=? WHERE id=?",
                      (decision, time.time() if decision == "approved" else None, app["user_id"])); c.commit()
            return self.send_json({"ok": True, "status": decision})
        # logged-in area
        usr = self.user()
        if p == "/api/chats":
            if not usr: return self.send_json({"error": "login required"}, 401)
            cur = c.execute("INSERT INTO chats(user_id,title,engine,created_at,updated_at) VALUES(?,?,?,?,?)",
                (usr["id"], d.get("title", "New town story")[:80], d.get("engine", "vic"), time.time(), time.time())); c.commit()
            c.execute("INSERT INTO messages(chat_id,role,text,created_at) VALUES(?,?,?,?)",
                (cur.lastrowid, "assistant", "Pick an engine, pick a rule idea or tell me your own town rule, then press Make video.", time.time())); c.commit()
            return self.send_json({"ok": True, "chat_id": cur.lastrowid})
        m = re.match(r"/api/chats/(\d+)/(rename|delete|message)", p)
        if m:
            if not usr: return self.send_json({"error": "login required"}, 401)
            chat = c.execute("SELECT * FROM chats WHERE id=? AND user_id=?", (m.group(1), usr["id"])).fetchone()
            if not chat: return self.send_json({"error": "no such chat"}, 404)
            if m.group(2) == "rename":
                c.execute("UPDATE chats SET title=?,updated_at=? WHERE id=?", (d.get("title", "")[:80] or chat["title"], time.time(), chat["id"])); c.commit()
                return self.send_json({"ok": True})
            if m.group(2) == "delete":
                c.execute("DELETE FROM messages WHERE chat_id=?", (chat["id"],))
                c.execute("DELETE FROM chats WHERE id=?", (chat["id"],)); c.commit()
                return self.send_json({"ok": True})
            text = d.get("text", "").strip()[:2000]
            if not text: return self.send_json({"error": "empty message"}, 400)
            c.execute("INSERT INTO messages(chat_id,role,text,created_at) VALUES(?,?,?,?)", (chat["id"], "user", text, time.time()))
            title, script = RULES.get(d.get("rule", ""), (None, None))
            reply = (f"Love it — “{title}”. Script ready: {script} Press Make video and I'll run it on the engine you picked."
                     if script else
                     f"Got it: “{text}”. I'll turn that into a town story script when you press Make video. Pick Vic Engine (best look, Blender) or Vic Engine Light (free, lighter) first.")
            c.execute("INSERT INTO messages(chat_id,role,text,created_at) VALUES(?,?,?,?)", (chat["id"], "assistant", reply, time.time()))
            c.execute("UPDATE chats SET updated_at=? WHERE id=?", (time.time(), chat["id"])); c.commit()
            return self.send_json({"ok": True, "reply": reply})
        if p == "/api/jobs":
            if not usr: return self.send_json({"error": "login required"}, 401)
            if not rate_ok(ip, "jobs", 10, 3600): return self.send_json({"error": "job limit, wait a bit"}, 429)
            engine = d.get("engine", "vic")
            if engine not in ("vic", "light"): return self.send_json({"error": "pick vic or light"}, 400)
            chat = c.execute("SELECT * FROM chats WHERE id=? AND user_id=?", (d.get("chat_id"), usr["id"])).fetchone()
            if not chat: return self.send_json({"error": "pick a chat first"}, 400)
            cur = c.execute("INSERT INTO render_jobs(user_id,chat_id,engine,rule,prompt,status,stage,log,created_at,updated_at) VALUES(?,?,?,?,?,'queued','waiting (one render at a time)','',?,?)",
                (usr["id"], chat["id"], engine, d.get("rule", ""), d.get("prompt", "")[:500], time.time(), time.time())); c.commit()
            threading.Thread(target=run_job, args=(cur.lastrowid,), daemon=True).start()
            return self.send_json({"ok": True, "job_id": cur.lastrowid, "status": "queued"})
        return self.send_json({"error": "not found"}, 404)

if __name__ == "__main__":
    db(); admin_password()
    print(f"VicX running at http://{HOST}:{PORT}  data={DATA}  email_configured={email_configured()}")
    ThreadingHTTPServer((HOST, PORT), H).serve_forever()
