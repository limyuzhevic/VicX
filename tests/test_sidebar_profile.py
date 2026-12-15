#!/usr/bin/env python3
"""Folders + profile/settings/appearance, server-side per user."""
import http.cookiejar, json, os, shutil, subprocess, sys, tempfile, time
import urllib.request, urllib.error
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
tmp = tempfile.mkdtemp(prefix="vicx-side-")
env = {**os.environ, "VICX_DATA_DIR": tmp, "VICX_PORT": "8886",
       "VICX_KAGGLE_RENDER": "0", "VICX_AI": "0",
       "VICX_SEED_OWNER_PASSWORD": "owner-test-pw-123"}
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
    vic, anon = opener(), opener()
    for _ in range(50):
        try:
            s, d = call(vic, "/api/health"); assert d["ok"]; break
        except Exception: time.sleep(0.2)
    s, d = call(anon, "/api/folders"); assert s == 401
    s, d = call(anon, "/api/settings"); assert s == 401
    s, d = call(vic, "/api/login", {"identifier": "vic", "password": "owner-test-pw-123"})
    assert s == 200, d
    # folders CRUD + chat in folder + move + collapse
    s, d = call(vic, "/api/folders", {"name": "Christmas"}); fid = d["folder_id"]
    s, d = call(vic, "/api/chats", {"engine": "vic", "folder_id": fid}); chat = d["chat_id"]
    s, d = call(vic, "/api/chats", {"engine": "vic"}); loose = d["chat_id"]
    s, d = call(vic, f"/api/chats/{loose}/move", {"folder_id": fid}); assert s == 200, d
    s, d = call(vic, "/api/chats")
    assert all(c["folder_id"] == fid for c in d["chats"]), d
    s, d = call(vic, f"/api/folders/{fid}/rename", {"name": "Xmas 🎄"}); assert s == 200
    s, d = call(vic, f"/api/folders/{fid}/collapse", {"collapsed": True}); assert s == 200
    s, d = call(vic, "/api/folders")
    assert d["folders"][0]["name"] == "Xmas 🎄" and d["folders"][0]["collapsed"] == 1, d
    s, d = call(vic, f"/api/chats/{loose}/move", {"folder_id": 99999}); assert s == 404
    s, d = call(vic, f"/api/folders/{fid}/delete", {}); assert s == 200
    s, d = call(vic, "/api/chats")
    assert all(c["folder_id"] is None for c in d["chats"]) and len(d["chats"]) == 2, d
    print("folders create/rename/collapse/delete + move + chat-in-folder OK")
    # settings/profile/theme/usage persisted
    s, d = call(vic, "/api/settings", {"display_name": "Vic Boss",
                "avatar_color": "#a855f7", "theme": "white", "accent": "purple"})
    assert s == 200 and d["profile"]["display_name"] == "Vic Boss", d
    assert d["profile"]["avatar_letter"] == "V" and d["profile"]["theme"] == "white"
    assert d["usage"]["exempt"] is True and "total_videos" in d["usage"]
    s, d = call(vic, "/api/settings")
    assert d["profile"]["avatar_color"] == "#a855f7" and d["profile"]["accent"] == "purple", d
    s, d = call(vic, "/api/me")
    assert d["user"]["display_name"] == "Vic Boss" and d["user"]["theme"] == "white", d
    s, d = call(vic, "/api/settings", {"theme": "rainbow", "avatar_color": "red"})
    assert d["profile"]["theme"] == "white" and d["profile"]["avatar_color"] == "#a855f7", d
    print("profile/settings/theme/accent/usage persisted + validated OK")
    html = (ROOT / "public/index.html").read_text()
    for want in ("sideicons", "Create folder", "folderhead", "profilerow",
                 "profilemenu", "⚙️ Settings", "🎨 Appearance", "body.light",
                 "usagegrid", "draggable={true}", "avatar_letter"):
        assert want in html, want
    assert (ROOT / "deploy-vercel/index.html").read_text() == html
    print("sidebar/profile/settings UI present, deploy synced OK")
    print("ALL SIDEBAR PROFILE TESTS PASSED")
finally:
    proc.terminate()
    shutil.rmtree(tmp, ignore_errors=True)
