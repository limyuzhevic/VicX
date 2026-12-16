#!/usr/bin/env python3
"""Hub character import: always-visible top form + multi-import.

Frontend: the import form sits above the Hub tabs (not only inside the
Characters tab), accepts comma/semicolon/newline separated entries,
imports sequentially with progress, reports partial failures, switches
to Characters and auto-adds to cast up to 6.
Backend: sequential single imports keep successes when one fails, and
the imported characters can be saved as the cast selection.
"""
import http.cookiejar, json, os, subprocess, sys, tempfile, threading, time
import urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# ---- frontend markers (both copies in sync) ----
a = (ROOT / "public/index.html").read_text()
b = (ROOT / "deploy-vercel/index.html").read_text()
assert a == b, "frontend copies out of sync"
hub = a[a.index("function HubPanel"):]
assert 'data-hub-import="always-visible"' in hub
assert "<h3>Import characters</h3>" in hub
assert 'placeholder="Roblox profile link or username"' in hub
assert hub.index('data-hub-import') < hub.index('className="panel-tabs"'), \
    "import form must be above the Hub tabs"
assert hub.index('data-hub-import') < hub.index("tab==='characters'"), \
    "import form must not live only inside the Characters tab"
chars_tab = hub[hub.index("tab==='characters'"):hub.index("tab==='creatures'")]
assert "/api/import" not in chars_tab and "hub-import" not in chars_tab, \
    "no duplicate import form inside the Characters tab"
assert hub.count("post('/api/import'") == 1
# multi-import parsing + progress + partial failure + cast handling
assert r"split(/[\n,;]+/)" in hub
assert "'Importing '+(i+1)+'/'+entries.length+'…'" in hub
assert "successes.push(await post('/api/import',{link:entries[i],chat_id:chatId}))" in hub
assert "failures.push({entry:entries[i]" in hub
assert "Could not import: " in hub
assert "nextCast.length<6" in hub and "Cast is full (6)" in hub
assert "await onSelect(setKey,nextCast)" in hub
assert "await onReload();setTab('characters')" in hub
assert "figma-full-workspace-hub-import" in a
print("frontend hub import always-visible + multi-import OK")

# ---- backend: sequential imports, partial failure keeps successes ----
tmp = tempfile.mkdtemp(prefix="vicx-hub-import-")
USERS = {"AlphaBuilder": 101, "BetaBuilder": 102}

class Mock(BaseHTTPRequestHandler):
    def log_message(self, *args): pass
    def sendj(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers(); self.wfile.write(body)
    def do_GET(self):
        p = self.path
        if p.startswith("/users/v1/users/"):
            uid = int(p.rstrip("/").split("/")[-1])
            name = [k for k, v in USERS.items() if v == uid][0]
            return self.sendj({"id": uid, "name": name, "displayName": name})
        if p.startswith("/avatar/v1/users/"):
            return self.sendj({"bodyColors": {}, "scales": {}, "assets": []})
        if p.startswith("/thumbnails/"):
            return self.sendj({"data": []})
        return self.sendj({"error": "mock 404"}, 404)
    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(n)
        if self.path.startswith("/users/v1/usernames/"):
            wanted = (json.loads(raw or b"{}").get("usernames") or [""])[0]
            if wanted in USERS:
                return self.sendj({"data": [{"id": USERS[wanted], "name": wanted}]})
            return self.sendj({"data": []})
        return self.sendj({}, 404)

mock = ThreadingHTTPServer(("127.0.0.1", 8899), Mock)
threading.Thread(target=mock.serve_forever, daemon=True).start()
env = {**os.environ, "VICX_DATA_DIR": tmp, "VICX_PORT": "8878",
       "VICX_AI": "0", "VICX_KAGGLE_RENDER": "0", "VICX_COLAB_RENDER": "0",
       "VICX_ROBLOX_BASE": "http://127.0.0.1:8899",
       "VICX_SEED_OWNER_PASSWORD": "owner-test-pw-123"}
proc = subprocess.Popen([sys.executable, str(ROOT / "app.py")], env=env,
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
cj = http.cookiejar.CookieJar()
op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
def call(path, data=None):
    req = urllib.request.Request("http://127.0.0.1:8878" + path,
        data=json.dumps(data).encode() if data is not None else None,
        headers={"Content-Type": "application/json", "X-VicX-Client": "1"})
    try:
        with op.open(req, timeout=60) as r: return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e: return e.code, json.loads(e.read())
try:
    for _ in range(60):
        try:
            s, d = call("/api/health"); assert d["ok"]; break
        except Exception: time.sleep(0.2)
    s, d = call("/api/login", {"identifier": "vic", "password": "owner-test-pw-123"})
    assert s == 200, d
    # sequential multi-import with a failure in the middle
    s, alpha = call("/api/import", {"link": "AlphaBuilder"}); assert s == 200, alpha
    s, bad = call("/api/import", {"link": "NoSuchBuilderXYZ"}); assert s == 400, bad
    s, beta = call("/api/import", {"link": "https://www.roblox.com/users/102/profile"})
    assert s == 200, beta
    s, hubd = call("/api/hub"); assert s == 200, hubd
    names = sorted(c["username"] for c in hubd["characters"])
    assert names == ["AlphaBuilder", "BetaBuilder"], names
    # auto-add both to cast persists via hub/select
    ids = [alpha["character_id"], beta["character_id"]]
    s, d = call("/api/hub/select", {"set_key": None, "character_ids": ids})
    assert s == 200 and d["selection"]["character_ids"] == ids, (s, d)
    s, hubd = call("/api/hub")
    assert hubd["selection"]["character_ids"] == ids, hubd["selection"]
    print("backend sequential import partial-failure + cast OK")
    print("ALL HUB IMPORT TESTS PASSED")
finally:
    proc.terminate()
    try: proc.wait(timeout=5)
    except Exception: proc.kill()
    mock.shutdown()
