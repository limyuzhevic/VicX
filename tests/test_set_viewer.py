#!/usr/bin/env python3
"""3D set viewer: AI edit/delete API (custom in-place, builtin copy-edit +
hide/restore), chat edit/delete intents, isolation, viewer markers +
vicx3d engine (WebGPU/WebGL/WASM) present in both frontends."""
import http.cookiejar, json, os, subprocess, sys, tempfile, time, urllib.request, urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
tmp = tempfile.mkdtemp(prefix="vicx-viewer-")
env = {**os.environ, "VICX_DATA_DIR": tmp, "VICX_PORT": "8877",
       "VICX_AI": "0", "VICX_KAGGLE_RENDER": "0", "VICX_COLAB_RENDER": "0",
       "VICX_SEED_OWNER_PASSWORD": "owner-test-pw-123"}
proc = subprocess.Popen([sys.executable, str(ROOT / "app.py")], env=env,
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
def opener():
    cj = http.cookiejar.CookieJar()
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
def call(op, path, data=None):
    req = urllib.request.Request("http://127.0.0.1:8877" + path,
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
    s, d = call(anon, "/api/sets/edit", {"set_key": "builtin:beach", "prompt": "night"})
    assert s == 401, (s, d)
    s, d = call(anon, "/api/sets/delete", {"set_key": "builtin:beach"}); assert s == 401
    s, d = call(vic, "/api/login", {"identifier": "vic", "password": "owner-test-pw-123"})
    assert s == 200, d
    # builtin edit = copy-edit: original unchanged, personal copy selected
    s, d = call(vic, "/api/sets/edit",
                {"set_key": "builtin:town-square", "prompt": "make it night and add lava"})
    assert s == 200 and d["copied"] is True and d["set"]["custom"], d
    assert "Night" in d["set"]["name"] and any("lava" in p for p in d["set"]["props"]), d
    copy_key = d["set"]["key"]
    s, d = call(vic, "/api/hub")
    town = [x for x in d["sets"] if x["key"] == "builtin:town-square"][0]
    assert town["mood"] == "classic" and not any("lava" in p for p in town["props"]), town
    assert d["selection"]["set_key"] == copy_key
    print("builtin copy-edit OK:", copy_key)
    # custom edit in place (same key, no copy)
    s, d = call(vic, "/api/sets/edit",
                {"set_key": copy_key, "prompt": "remove the lava, add a rocket ship"})
    assert s == 200 and d["copied"] is False and d["set"]["key"] == copy_key, d
    assert any("rocket" in p for p in d["set"]["props"]), d
    assert not any("lava" in p for p in d["set"]["props"]), d
    print("custom in-place edit OK")
    # foreign / bogus sets rejected
    s, d = call(vic, "/api/sets/edit", {"set_key": "custom:99999", "prompt": "night"})
    assert s == 400, d
    s, d = call(vic, "/api/sets/delete", {"set_key": "custom:99999"}); assert s == 400, d
    s, d = call(vic, "/api/sets/edit", {"set_key": copy_key, "prompt": "  "}); assert s == 400
    # chat intents: edit it / delete it on the selected set
    s, d = call(vic, "/api/chats", {"engine": "vic"}); chat = d["chat_id"]
    s, d = call(vic, f"/api/chats/{chat}/message",
                {"text": "edit it: make it snow", "engine": "vic",
                 "set_key": copy_key, "character_ids": []})
    assert s == 200 and d["created_set"] and d["job_id"] is None, d
    assert any("snow" in p.lower() for p in d["created_set"]["props"]), d
    assert d["selection"]["set_key"] == copy_key
    print("chat edit-it OK:", d["created_set"]["name"])
    s, d = call(vic, f"/api/chats/{chat}/message",
                {"text": "delete it", "engine": "vic",
                 "set_key": copy_key, "character_ids": []})
    assert s == 200 and "Deleted" in d["reply"] and d["selection"]["set_key"] is None, d
    s, d = call(vic, "/api/hub")
    assert not any(x["key"] == copy_key for x in d["sets"])
    print("chat delete-it OK")
    # builtin delete = hide for this account, then restore
    s, d = call(vic, "/api/sets/delete", {"set_key": "builtin:beach"})
    assert s == 200 and d["hidden"] is True and "Hid" in d["message"], d
    s, d = call(vic, "/api/hub")
    assert not any(x["key"] == "builtin:beach" for x in d["sets"])
    s, d = call(vic, "/api/sets/unhide", {}); assert s == 200, d
    s, d = call(vic, "/api/hub")
    assert any(x["key"] == "builtin:beach" for x in d["sets"])
    print("builtin hide/restore OK")
    # viewer markers + engine in both frontends, identical copies
    for rel in ("public/index.html", "deploy-vercel/index.html"):
        html = (ROOT / rel).read_text()
        for marker in ("SetViewer", "viewercanvas", "Open in 3D", "WebGPU",
                       "WASM", "edit it: make it night", "delete it",
                       "/public/vendor/vicx3d.js", "Auto-rotate", "← Hub",
                       "onInfo:(i)=>setInfo(typeof i==='string'"):  # vicx3d sends {renderer,wasm,boxes}; rendering it crashed the app (#31)
            assert marker in html, (rel, marker)
    assert (ROOT / "public/index.html").read_bytes() == \
           (ROOT / "deploy-vercel/index.html").read_bytes()
    for rel in ("public/vendor/vicx3d.js", "deploy-vercel/public/vendor/vicx3d.js"):
        js = (ROOT / rel).read_text()
        for marker in ("navigator.gpu", "WebGL fallback", "WebAssembly.instantiate",
                       "pointermove", "pinch", "buildScene", "WASM_B64"):
            assert marker in js, (rel, marker)
        assert len(js) < 60000, (rel, len(js))  # lightweight, no huge download
    print("viewer markers + engine OK")
    print("ALL SET VIEWER TESTS PASSED")
finally:
    proc.terminate()
    try: proc.wait(timeout=5)
    except Exception: proc.kill()
