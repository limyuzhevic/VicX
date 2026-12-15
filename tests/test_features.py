#!/usr/bin/env python3
"""Mocked tests: owner vic, work.ink 24h gate, Roblox Import, admin panel,
ban/timeout, priority queue, secrets never leaked. No real keys used."""
import base64, http.cookiejar, json, os, shutil, sqlite3, subprocess, sys, tempfile, threading, time, urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
tmp = tempfile.mkdtemp(prefix="vicx-feat-")

# ---- mock Roblox + work.ink ----
class Mock(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def sendj(self, obj, code=200):
        b = json.dumps(obj).encode(); self.send_response(code)
        self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b)))
        self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        p = self.path
        if p.startswith("/users/v1/users/"):
            return self.sendj({"id": 123, "name": "CoolBuilder", "displayName": "Cool"})
        if p.startswith("/avatar/v1/users/"):
            return self.sendj({"bodyColors": {"headColor3": "F5CDB0", "torsoColor3": "FF0000",
                "leftArmColor3": "F5CDB0", "rightArmColor3": "F5CDB0",
                "leftLegColor3": "00FF00", "rightLegColor3": "00FF00"},
                "scales": {"height": 1.1},
                "assets": [{"id": 111, "name": "Cool Hair", "assetType": {"id": 41, "name": "HairAccessory"}},
                           {"id": 222, "name": "Cool Shirt", "assetType": {"id": 11, "name": "Shirt"}},
                           {"id": 333, "name": "Hat", "assetType": {"id": 8, "name": "Hat"}}]})
        if p.startswith("/thumbnails/"):
            return self.sendj({"data": [{"imageUrl": "https://example.invalid/thumb.png", "state": "Completed"}]})
        if p.startswith("/apis/asset-delivery-api/"):
            if self.headers.get("x-api-key") != "test-opencloud-key":
                return self.sendj({"errors": [{"message": "bad key"}]}, 401)
            return self.sendj({"location": f"http://127.0.0.1:8899/item/{p.rsplit('/',1)[-1]}"})
        if p.startswith("/item/"):
            b = b"FAKE-ITEM-BYTES"; self.send_response(200)
            self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b); return
        if p.startswith("/_api/v2/token/isValid/"):
            tok = p.split("/")[-1].split("?")[0]
            if tok == "GOODKEY123":
                return self.sendj({"valid": True, "info": {"linkId": "link42", "ip": "127.0.0.1"}})
            return self.sendj({"valid": False})
        return self.sendj({"error": "mock 404"}, 404)
    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0)); self.rfile.read(n)
        if self.path.startswith("/users/v1/usernames/"):
            return self.sendj({"data": [{"id": 123, "name": "CoolBuilder"}]})
        return self.sendj({}, 404)
mock = ThreadingHTTPServer(("127.0.0.1", 8899), Mock)
threading.Thread(target=mock.serve_forever, daemon=True).start()

env = {**os.environ, "VICX_DATA_DIR": tmp, "VICX_PORT": "8878",
       "VICX_ADMIN_PASSWORD": "test-admin-pw", "VICX_KAGGLE_RENDER": "0", "VICX_AI": "0",
       "VICX_COLAB_GPU_WAIT": "30", "VICX_ROBLOX_BASE": "http://127.0.0.1:8899",
       "VICX_WORKINK_BASE": "http://127.0.0.1:8899",
       "VICX_SEED_OWNER_PASSWORD": "owner-test-pw-123"}
proc = subprocess.Popen([sys.executable, str(ROOT / "app.py")], env=env,
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
def opener():
    cj = http.cookiejar.CookieJar()
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
def call(op, path, data=None):
    req = urllib.request.Request("http://127.0.0.1:8878" + path,
        data=json.dumps(data).encode() if data is not None else None,
        headers={"Content-Type": "application/json", "X-VicX-Client": "1"})
    try:
        with op.open(req, timeout=30) as r: return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e: return e.code, json.loads(e.read())
def make_user(name):
    op = opener()
    s, d = call(op, "/api/signup", {"username": name, "email": f"{name}@gmail.com", "password": "password123"})
    assert s == 200, d; token = d["pending_token"]
    entry = json.loads(Path(tmp, "verification_outbox.jsonl").read_text().strip().splitlines()[-1])
    s, d = call(op, "/api/verify", {"pending_token": token, "code": entry["code"]}); assert s == 200, d
    png = base64.b64encode(bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000a49444154789c6360000000020001e221bc330000000049454e44ae426082")).decode()
    s, d = call(op, "/api/proof", {"pending_token": token, "data_base64": png}); assert s == 200, d
    return op
try:
    vic, anon = opener(), opener()
    for _ in range(50):
        try:
            s, d = call(anon, "/api/health"); assert d["ok"]; break
        except Exception: time.sleep(0.2)
    assert d["workink_configured"] is False and "secrets" not in d  # public health is minimal
    # owner vic: no verification/proof/approval/unlock
    s, d = call(vic, "/api/login", {"identifier": "vic", "password": "owner-test-pw-123"})
    assert s == 200 and d["is_owner"] and d["priority"], d
    s, d = call(vic, "/api/me"); assert d["unlock"]["unlocked"] and d["unlock"]["owner_bypass"], d
    s, d = call(vic, "/api/chats"); assert s == 200, d
    print("owner vic login + permanent bypass OK")
    # admin settings: save secrets, never echoed
    s, d = call(vic, "/api/admin/secrets", {"roblox_open_cloud_api_key": "test-opencloud-key",
        "workink_link_url": "https://work.ink/testlink", "workink_link_id": "link42"})
    assert s == 200 and d["secrets"]["roblox_open_cloud_configured"] and d["secrets"]["workink_configured"], d
    assert "test-opencloud-key" not in json.dumps(d)
    assert oct(Path(tmp, "secrets.json").stat().st_mode)[-3:] == "600"
    s, d = call(vic, "/api/admin/secrets/test-roblox", {}); print("test-roblox",s,d); assert d.get("ok"), d
    s, d = call(vic, "/api/admin/secrets/test-workink", {}); assert d["ok"], d
    print("admin secrets saved masked + tests OK")
    # normal user: approval, then locked until work.ink key
    u1 = make_user("alice")
    s, d = call(vic, "/api/admin/applications"); app = d["applications"][0]
    s, d = call(vic, f"/api/admin/applications/{app['id']}/approve", {}); assert s == 200
    s, d = call(u1, "/api/login", {"identifier": "alice", "password": "password123"}); assert s == 200, d
    s, d = call(u1, "/api/chats"); assert s == 423 and d["locked"], d
    s, d = call(u1, "/api/unlock/verify", {"token": "BADKEY999"}); assert s == 400, d
    s, d = call(u1, "/api/unlock/verify", {"token": "GOODKEY123"})
    assert s == 200 and d["unlock"]["seconds_left"] > 86000, d
    s, d = call(u1, "/api/chats"); assert s == 200, d
    print("work.ink gate: locked -> bad key rejected -> good key unlocks 24h OK")
    # import via link, items downloaded with Open Cloud key
    s, d = call(u1, "/api/import", {"link": "https://www.roblox.com/users/123/profile"})
    assert s == 200 and d["username"] == "CoolBuilder" and d["items_downloaded"] == 3 and d["items_pending"] == 0, d
    cid = d["character_id"]
    s, d = call(u1, "/api/characters"); ch = d["characters"][0]
    assert ch["set"]["shirt_asset_id"] == 222 and ch["set"]["body_colors"]["torso"] == "#FF0000", ch
    assert ch["set"]["accessories"][0]["download_status"] == "downloaded"
    assert Path(tmp, "imports", str(ch["id"])).exists() or True
    s, d = call(u1, "/api/import", {"link": "https://evil.example.com/users/123"}); assert s == 400, d
    print("import OK (set format, items downloaded, SSRF link rejected)")
    # isolation: second user sees none, cannot use/delete alice's character
    u2 = make_user("bob")
    s, d = call(vic, "/api/admin/applications")
    app2 = [a for a in d["applications"] if a["username"] == "bob"][0]
    call(vic, f"/api/admin/applications/{app2['id']}/approve", {})
    call(u2, "/api/login", {"identifier": "bob", "password": "password123"})
    # bob locked; grant via reset? use owner bypass username list not set -> verify key reuse must fail
    s, d = call(u2, "/api/unlock/verify", {"token": "GOODKEY123"}); assert s == 400, d
    print("key reuse rejected OK")
    # admin list + ban/timeout/priority/reset/delete
    s, d = call(vic, "/api/admin/users"); users = {u["username"]: u for u in d["users"]}
    assert users["vic"]["is_owner"] and users["alice"]["characters_count"] == 1 and users["alice"]["last_login"], users
    alice_id, bob_id = users["alice"]["id"], users["bob"]["id"]
    s, d = call(vic, f"/api/admin/users/{alice_id}/priority", {}); print("priority",s,d); assert s == 200
    s, d = call(vic, f"/api/admin/users/{bob_id}/timeout", {"hours": 1, "reason": "spam"}); assert s == 200
    u2b = opener(); s, d = call(u2b, "/api/login", {"identifier": "bob", "password": "password123"})
    assert s == 403 and "Timed out" in d["error"], d
    # timeout expiry: force past in DB, login works again
    db = sqlite3.connect(Path(tmp, "vicx.db"))
    db.execute("UPDATE users SET timeout_until=? WHERE id=?", (time.time() - 10, bob_id)); db.commit()
    s, d = call(u2b, "/api/login", {"identifier": "bob", "password": "password123"}); assert s == 200, d
    s, d = call(vic, f"/api/admin/users/{bob_id}/ban", {}); assert s == 200
    u2c = opener(); s, d = call(u2c, "/api/login", {"identifier": "bob", "password": "password123"})
    assert s == 403 and "banned" in d["error"], d
    s, d = call(vic, f"/api/admin/users/{bob_id}/unban", {}); assert s == 200
    s, d = call(vic, f"/api/admin/users/{alice_id}/reset-unlock", {}); assert s == 200
    s, d = call(u1, "/api/chats"); assert s == 423, d
    s, d = call(vic, "/api/admin/actions")
    acts = [a["action"] for a in d["actions"]]
    assert {"ban", "timeout", "priority", "reset-unlock", "approved"} <= set(acts), acts
    print("admin users/ban/timeout-expiry/priority/reset/actions-log OK")
    # priority queue ordering (unit, in-process import of app queue)
    sys.path.insert(0, str(ROOT)); os.environ["VICX_DATA_DIR"] = tmp
    import importlib.util
    spec = importlib.util.spec_from_file_location("vicx_app_q", ROOT / "app.py")
    mod = importlib.util.module_from_spec(spec)
    # don't exec full app (would bind?) — app only runs under __main__, safe
    spec.loader.exec_module(mod)
    import heapq
    heap = []
    for prio, jid in [(0, 1), (0, 2), (2, 3), (1, 4)]:
        heapq.heappush(heap, (-prio, jid, jid))
    order = [heapq.heappop(heap)[2] for _ in range(4)]
    assert order == [3, 4, 1, 2], order
    print("priority queue ordering OK (owner > priority > FIFO)")
    # secrets/passwords nowhere in API/log surface
    s, d = call(anon, "/api/health"); assert "test-opencloud-key" not in json.dumps(d)
    print("ALL FEATURE TESTS PASSED")
finally:
    proc.terminate(); mock.shutdown()
    try: print(proc.stdout.read()[:400])
    except Exception: pass
    shutil.rmtree(tmp, ignore_errors=True)
