#!/usr/bin/env python3
"""Hub: sets/characters/videos, AI set-making in chat, selection chips
server-side, set+cast passed into render jobs, per-account isolation."""
import http.cookiejar, json, os, sqlite3, subprocess, sys, tempfile, threading, time
import urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
tmp = tempfile.mkdtemp(prefix="vicx-hub-")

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
            return self.sendj({"bodyColors": {"headColor3": "F5CDB0", "torsoColor3": "FF0000",
                "leftArmColor3": "F5CDB0", "rightArmColor3": "F5CDB0",
                "leftLegColor3": "00FF00", "rightLegColor3": "00FF00"},
                "scales": {"height": 1.1},
                "assets": [{"id": 111, "name": "Cool Hair",
                            "assetType": {"id": 41, "name": "HairAccessory"}}]})
        if p.startswith("/thumbnails/"):
            return self.sendj({"data": [{"imageUrl": "https://example.invalid/t.png",
                                         "state": "Completed"}]})
        return self.sendj({"error": "mock 404"}, 404)
    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0)); self.rfile.read(n)
        if self.path.startswith("/users/v1/usernames/"):
            return self.sendj({"data": [{"id": 123, "name": "CoolBuilder"}]})
        return self.sendj({}, 404)
mock = ThreadingHTTPServer(("127.0.0.1", 8897), Mock)
threading.Thread(target=mock.serve_forever, daemon=True).start()

env = {**os.environ, "VICX_DATA_DIR": tmp, "VICX_PORT": "8876",
       "VICX_AI": "0", "VICX_KAGGLE_RENDER": "0", "VICX_COLAB_RENDER": "0",
       "VICX_ROBLOX_BASE": "http://127.0.0.1:8897",
       "VICX_SEED_OWNER_PASSWORD": "owner-test-pw-123"}
proc = subprocess.Popen([sys.executable, str(ROOT / "app.py")], env=env,
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
def opener():
    cj = http.cookiejar.CookieJar()
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
def call(op, path, data=None):
    req = urllib.request.Request("http://127.0.0.1:8876" + path,
        data=json.dumps(data).encode() if data is not None else None,
        headers={"Content-Type": "application/json", "X-VicX-Client": "1"})
    try:
        with op.open(req, timeout=60) as r: return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e: return e.code, json.loads(e.read())
try:
    vic, anon = opener(), opener()
    for _ in range(60):
        try:
            s, d = call(anon, "/api/health"); assert d["ok"]; break
        except Exception: time.sleep(0.2)
    # gates
    s, d = call(anon, "/api/hub"); assert s == 401, (s, d)
    s, d = call(anon, "/api/sets/ai", {"prompt": "spooky"}); assert s == 401
    s, d = call(vic, "/api/login", {"identifier": "vic", "password": "owner-test-pw-123"})
    assert s == 200, d
    # hub payload: builtin sets split from characters, videos list
    s, d = call(vic, "/api/hub"); assert s == 200, d
    names = [x["name"] for x in d["sets"]]
    assert "Town Square" in names and "Spooky School" in names, names
    assert d["characters"] == [] and d["videos"] == []
    assert d["selection"] == {"set_key": None, "character_ids": []}
    print("hub payload + gates OK:", len(d["sets"]), "builtin sets")
    # select builtin
    s, d = call(vic, "/api/hub/select", {"set_key": "builtin:beach", "character_ids": []})
    assert s == 200 and d["selection"]["set_key"] == "builtin:beach", d
    s, d = call(vic, "/api/hub/select", {"set_key": "custom:99999", "character_ids": []})
    assert s == 400, d
    # AI set via endpoint (fallback builder, AI off in test)
    s, d = call(vic, "/api/sets/ai", {"prompt": "make a candy castle set"})
    assert s == 200 and d["set"]["custom"] and d["set"]["props"], d
    candy_key = d["set"]["key"]
    s, d = call(vic, "/api/hub")
    assert any(x["key"] == candy_key for x in d["sets"])
    assert d["selection"]["set_key"] == candy_key  # auto-selected
    print("AI set endpoint OK:", candy_key)
    # import character, add to cast
    s, d = call(vic, "/api/import", {"link": "CoolBuilder"}); assert s == 200, d
    cid = d["character_id"]
    s, d = call(vic, "/api/hub/select", {"set_key": candy_key, "character_ids": [cid]})
    assert s == 200, d
    s, d = call(vic, "/api/hub/select", {"set_key": candy_key, "character_ids": [99999]})
    assert s == 400, d
    # chat: tell AI make a set -> saved + selected, no render queued
    s, d = call(vic, "/api/chats", {"engine": "vic"}); chat = d["chat_id"]
    s, d = call(vic, f"/api/chats/{chat}/message",
                {"text": "make a spooky school set", "engine": "vic",
                 "set_key": candy_key, "character_ids": [cid]})
    assert s == 200 and d["created_set"] and "Spooky" in d["created_set"]["name"], d
    assert d["job_id"] is None and "Hub" in d["reply"], d
    spooky_key = d["created_set"]["key"]
    assert d["selection"]["set_key"] == spooky_key
    print("chat make-a-set OK:", d["created_set"]["name"])
    # negation does not make a set (AI off -> friendly failure reply, no set)
    s, d = call(vic, f"/api/chats/{chat}/message",
                {"text": "don't make a beach set yet", "engine": "vic"})
    assert s == 200 and not d.get("created_set"), d
    # job carries set + cast (saved selection used when payload omits)
    s, d = call(vic, "/api/jobs", {"chat_id": chat, "engine": "vic",
                "prompt": "In this town, the school bell rings backwards."})
    assert s == 200, d; job = d["job_id"]
    for _ in range(60):
        s, d = call(vic, f"/api/jobs/{job}")
        if d["job"]["status"] in ("done", "failed"): break
        time.sleep(1)
    assert d["job"]["status"] == "done", d
    assert d["job"]["set_name"] and "Spooky" in d["job"]["set_name"], d
    assert d["job"]["cast_names"] == ["CoolBuilder"], d
    assert "set_json" not in d["job"] and "cast_json" not in d["job"]
    story = json.loads(Path(tmp, "jobs", str(job), "story.json").read_text())
    assert story["scene_set"]["name"] == d["job"]["set_name"], story
    assert story["cast"] == ["CoolBuilder"]
    assert "Set:" not in story["script"]  # metadata must not be spoken
    print("job set+cast OK:", d["job"]["set_name"], d["job"]["cast_names"])
    # hub videos tab data
    s, d = call(vic, "/api/hub")
    assert any(v["id"] == job and v["has_video"] for v in d["videos"]), d["videos"]
    # isolation: another user's custom set cannot be selected/deleted
    c = sqlite3.connect(Path(tmp, "vicx.db"))
    c.execute("INSERT INTO users(username,email,pw_hash,status,created_at) "
              "VALUES('other','other@gmail.com','x','approved',?)", (time.time(),))
    other = c.execute("SELECT id FROM users WHERE username='other'").fetchone()[0]
    c.execute("INSERT INTO custom_sets(user_id,name,description,emoji,colors_json,"
              "props_json,layout,mood,source,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
              (other, "Secret Set", "nope", "🔒", "[]", "[]", "", "fun", "ai", time.time()))
    foreign = c.execute("SELECT MAX(id) FROM custom_sets").fetchone()[0]
    c.commit(); c.close()
    s, d = call(vic, "/api/hub/select", {"set_key": f"custom:{foreign}", "character_ids": []})
    assert s == 400, d
    s, d = call(vic, f"/api/sets/{foreign}/delete", {}); assert s == 404, d
    s, d = call(vic, "/api/hub")
    assert not any(x["name"] == "Secret Set" for x in d["sets"])
    # delete own set clears selection
    s, d = call(vic, f"/api/sets/{spooky_key.split(':')[1]}/delete", {})
    assert s == 200, d
    s, d = call(vic, "/api/hub"); assert d["selection"]["set_key"] is None, d["selection"]
    print("isolation + delete OK")
    print("ALL HUB TESTS PASSED")
finally:
    proc.terminate()
    try: print(proc.stdout.read()[-2000:])
    except Exception: pass
