#!/usr/bin/env python3
"""Kilo AI tests: mocked gateway. Key saved via admin secrets, sent as Bearer
server-side only, never returned to client; reasoning-empty reply retries;
chat gets AI reply; 'make the video' queues job on default vic (Blender);
UI is decluttered (only Send, engine switch, no Make-video button)."""
import http.cookiejar, json, os, shutil, sqlite3, subprocess, sys, tempfile
import threading, time, urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
tmp = tempfile.mkdtemp(prefix="vicx-kilo-")
seen = []

class Mock(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(n) or b"{}")
        seen.append({"path": self.path, "auth": self.headers.get("Authorization"),
                     "model": body.get("model"), "max_tokens": body.get("max_tokens"),
                     "msgs": body.get("messages")})
        last = body["messages"][-1]["content"]
        if "EMPTYFIRST" in json.dumps(body["messages"]) and len(seen) == 1:
            out = {"model": "mock/free", "choices": [{"message": {
                "content": None, "reasoning_details": [{"text": "thinking"}]}}]}
        elif "Say OK" in last:
            out = {"model": "mock/free", "choices": [{"message": {"content": "OK"}}]}
        else:
            out = {"model": "mock/free", "choices": [{"message": {"content":
                "In this town, every clap flips gravity. Mia claps and floats up. "
                "Ben claps and lands in cake. Everyone laughs and claps home."}}]}
        b = json.dumps(out).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

mock = ThreadingHTTPServer(("127.0.0.1", 8898), Mock)
threading.Thread(target=mock.serve_forever, daemon=True).start()
env = {**os.environ, "VICX_DATA_DIR": tmp, "VICX_PORT": "8880",
       "VICX_ADMIN_PASSWORD": "test-admin-pw", "VICX_KAGGLE_RENDER": "0",
       "VICX_COLAB_GPU_WAIT": "600", "VICX_KILO_BASE": "http://127.0.0.1:8898",
       "VICX_SEED_OWNER_PASSWORD": "owner-test-pw-123"}
proc = subprocess.Popen([sys.executable, str(ROOT / "app.py")], env=env,
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
def opener():
    return urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
def call(op, path, data=None):
    req = urllib.request.Request("http://127.0.0.1:8880" + path,
        data=json.dumps(data).encode() if data is not None else None,
        headers={"Content-Type": "application/json", "X-VicX-Client": "1"})
    try:
        with op.open(req, timeout=30) as r: return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e: return e.code, json.loads(e.read())
try:
    vic, adm = opener(), opener()
    for _ in range(50):
        try:
            s, d = call(vic, "/api/health"); assert d["ok"] and d["ai_model"] == "kilo-auto/free"; break
        except Exception: time.sleep(0.2)
    # admin saves Kilo key; status must not leak it
    s, d = call(adm, "/api/login", {"identifier": "vic", "password": "owner-test-pw-123"}); assert s == 200, d
    s, d = call(adm, "/api/admin/secrets", {"kilo_api_key": "test-kilo-key-SECRET"})
    assert d["secrets"]["kilo_api_key_configured"] is True, d
    assert "test-kilo-key-SECRET" not in json.dumps(d), d
    s, d = call(adm, "/api/admin/secrets/test-kilo", {})
    assert d["ok"] and "Kilo AI works" in d["message"], d
    assert seen[-1]["auth"] == "Bearer test-kilo-key-SECRET", seen[-1]
    assert seen[-1]["model"] == "kilo-auto/free" and seen[-1]["max_tokens"] >= 2000
    print("admin Kilo key saved masked + Bearer server-side + test OK")

    s, d = call(vic, "/api/login", {"identifier": "vic", "password": "owner-test-pw-123"})
    assert s == 200, d
    s, d = call(vic, "/api/chats", {"engine": "vic"}); chat = d["chat_id"]
    # reasoning-empty first reply -> retry -> real content
    seen.clear()
    s, d = call(vic, f"/api/chats/{chat}/message",
                {"text": "EMPTYFIRST clap gravity idea", "engine": "vic"})
    assert s == 200 and d["ai"] is True and "gravity" in d["reply"], d
    assert len(seen) == 2, seen
    assert "test-kilo-key-SECRET" not in json.dumps(d)
    print("AI chat reply + reasoning-empty retry OK")
    # make the video -> job queued, default Blender engine
    s, d = call(vic, f"/api/chats/{chat}/message",
                {"text": "make the video", "engine": "vic"})
    assert s == 200 and d["job_id"] and "queued for Colab GPU cloud render on Vic Engine (Blender)" in d["reply"], d
    db = sqlite3.connect(Path(tmp, "vicx.db")); db.row_factory = sqlite3.Row
    job = dict(db.execute("SELECT * FROM render_jobs WHERE id=?", (d["job_id"],)).fetchone())
    assert job["engine"] == "vic" and "gravity" in job["prompt"], job
    print("make-the-video queues Blender job OK")
    # UI declutter checks
    html = (ROOT / "public/index.html").read_text()
    assert "Make video" not in html and "engineswitch" in html
    assert ">Send<" in html or "'Send'" in html
    assert "Kilo Code API key" in html and "test-kilo" in html
    assert "test-kilo-key-SECRET" not in html
    print("decluttered UI + Kilo admin field OK")
    print("ALL KILO TESTS PASSED")
finally:
    proc.terminate(); mock.shutdown()
    shutil.rmtree(tmp, ignore_errors=True)
