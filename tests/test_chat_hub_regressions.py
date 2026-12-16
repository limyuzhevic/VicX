#!/usr/bin/env python3
"""Regressions (2026-12-16 chat/hub/import sweep):
- hidden built-in set must not be selectable again until restored
- deleting an imported character prunes it from the saved cast selection
- whitespace-only chat title never blanks the title
- non-text rule is rejected before any message/activity row is written
- Roblox CDN download locations pass the SSRF guard (proxy fake-IP DNS),
  lookalike hosts do not
- hub search no-match check includes props like the grid filter does
"""
import http.cookiejar, json, os, subprocess, sys, tempfile, threading, time
import urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
tmp = tempfile.mkdtemp(prefix="vicx-regr-")

class Mock(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def sendj(self, obj, code=200):
        b = json.dumps(obj).encode(); self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b))); self.end_headers()
        self.wfile.write(b)
    def do_GET(self):
        p = self.path
        if p.startswith("/users/v1/users/"):
            return self.sendj({"id": 123, "name": "CoolBuilder", "displayName": "Cool"})
        if p.startswith("/avatar/v1/users/"):
            return self.sendj({"bodyColors": {}, "scales": {}, "assets": []})
        if p.startswith("/thumbnails/"):
            return self.sendj({"data": []})
        return self.sendj({"error": "mock 404"}, 404)
    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0)); self.rfile.read(n)
        if self.path.startswith("/users/v1/usernames/"):
            return self.sendj({"data": [{"id": 123, "name": "CoolBuilder"}]})
        return self.sendj({}, 404)
mock = ThreadingHTTPServer(("127.0.0.1", 8898), Mock)
threading.Thread(target=mock.serve_forever, daemon=True).start()

env = {**os.environ, "VICX_DATA_DIR": tmp, "VICX_PORT": "8877",
       "VICX_AI": "0", "VICX_KAGGLE_RENDER": "0", "VICX_COLAB_RENDER": "0",
       "VICX_ROBLOX_BASE": "http://127.0.0.1:8898",
       "VICX_SEED_OWNER_PASSWORD": "owner-test-pw-123"}
proc = subprocess.Popen([sys.executable, str(ROOT / "app.py")], env=env,
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
cj = http.cookiejar.CookieJar()
op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
def call(path, data=None):
    req = urllib.request.Request("http://127.0.0.1:8877" + path,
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

    # hidden built-in: hide -> select must fail -> restore -> select ok
    s, d = call("/api/sets/delete", {"set_key": "builtin:beach"}); assert s == 200, d
    s, d = call("/api/hub/select", {"set_key": "builtin:beach", "character_ids": []})
    assert s == 400 and "hidden" in d["error"], (s, d)
    s, d = call("/api/sets/delete", {"set_key": "builtin:beach"})
    assert s == 200, (s, d)  # hide stays idempotent
    s, d = call("/api/sets/unhide", {}); assert s == 200, d
    s, d = call("/api/hub/select", {"set_key": "builtin:beach", "character_ids": []})
    assert s == 200 and d["selection"]["set_key"] == "builtin:beach", (s, d)
    call("/api/hub/select", {"set_key": None, "character_ids": []})
    print("hidden set not selectable until restored OK")

    # character delete prunes saved cast selection
    s, d = call("/api/import", {"link": "CoolBuilder"}); assert s == 200, d
    cid = d["character_id"]
    s, d = call("/api/hub/select", {"set_key": None, "character_ids": [cid]})
    assert s == 200, d
    s, d = call(f"/api/characters/{cid}/delete", {}); assert s == 200, d
    s, d = call("/api/hub"); assert d["selection"]["character_ids"] == [], d["selection"]
    print("character delete prunes cast selection OK")

    # whitespace title create/rename
    s, d = call("/api/chats", {"title": "   "}); chat_id = d["chat_id"]
    s, d = call("/api/chats")
    title = [c["title"] for c in d["chats"] if c["id"] == chat_id][0]
    assert title.strip(), repr(title)
    s, d = call(f"/api/chats/{chat_id}/rename", {"title": "  "}); assert s == 200
    s, d = call("/api/chats")
    title2 = [c["title"] for c in d["chats"] if c["id"] == chat_id][0]
    assert title2 == title, (title, title2)
    print("whitespace chat title guarded OK")

    # non-text rule: 400, no orphan user message, no stuck activity
    s, before = call(f"/api/chats/{chat_id}/messages")
    s, d = call(f"/api/chats/{chat_id}/message",
                {"text": "hi", "rule": 123, "run_id": "run-regr-rule"})
    assert s == 400, (s, d)
    s, after = call(f"/api/chats/{chat_id}/messages")
    assert len(after["messages"]) == len(before["messages"]), after
    s, d = call(f"/api/chats/{chat_id}/activity")
    assert not [e for e in d["events"] if e["run_id"] == "run-regr-rule"], d
    call(f"/api/chats/{chat_id}/delete", {})
    print("non-text rule rejected cleanly OK")

    # SSRF guard: real Roblox CDN ok, lookalikes / http / private not
    sys.path.insert(0, str(ROOT))
    os.environ["VICX_DATA_DIR"] = tmp
    import features
    assert features._download_url_ok("https://contentdelivery.roblox.com/x")
    assert features._download_url_ok("https://fts.rbxcdn.com/x")
    assert not features._download_url_ok("https://roblox.com.evil.com/x")
    assert not features._download_url_ok("http://contentdelivery.roblox.com/x")
    assert not features._download_url_ok("https://127.0.0.1/x")
    print("roblox CDN download guard OK")

    # frontend: hub search no-match includes props; both copies in sync
    a = (ROOT / "public/index.html").read_text()
    b = (ROOT / "deploy-vercel/index.html").read_text()
    assert a == b
    assert "((x.props||[]).join(' '))" in a and ".toLowerCase().includes(q.trim().toLowerCase())" in a
    assert "Cast is full (6)" in a
    print("frontend hub search + cast-full + sync OK")
    print("ALL CHAT/HUB REGRESSION TESTS PASSED")
finally:
    proc.terminate()
    try: proc.wait(timeout=5)
    except Exception: proc.kill()
    mock.shutdown()
