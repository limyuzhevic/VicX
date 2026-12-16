#!/usr/bin/env python3
"""Signup proof flow: temp account -> code -> upload proof picture ->
'Application sent' (pending) -> owner sees it in admin + proof image ->
approve -> login works. Also guards the mobile upload UI (big tap target,
in-browser shrink for >5MB/HEIC phone pictures, preview, disabled Send
until a picture is picked). Temp data dir only; cleaned up after."""
import base64, http.cookiejar, json, os, shutil, subprocess, sys, tempfile, time
import urllib.request, urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# --- mobile UI guards (both frontend copies identical) ---
pub = (ROOT / "public/index.html").read_text()
dep = (ROOT / "deploy-vercel/index.html").read_text()
assert pub == dep, "frontend copies differ"
assert "image_b64:proof" not in pub, "proof field must be data_base64 (backend)"
for marker in ('className="proofbox"', 'htmlFor="proof-file"',
               'accept="image/*,.heic,.heif"', "prepareProof", "createImageBitmap",
               "1600/Math.max", "toBlob(res,'image/jpeg'",
               "32768",  # chunked base64 (per-byte concat hangs phones)
               "disabled={busy||(step==='proof'&&!proof)}", "Send application for approval",
               "Application sent!", "proofprev",
               "data_base64:proof.b64"):  # backend field name
    assert marker in pub, f"missing proof UI marker: {marker}"
assert "new Uint8Array(buf).forEach" not in pub, "slow per-byte base64 is back"
print("mobile proof UI markers OK")

tmp = tempfile.mkdtemp(prefix="vicx-proof-test-")
env = {**os.environ, "VICX_DATA_DIR": tmp, "VICX_PORT": "8878",
       "VICX_SEED_OWNER_PASSWORD": "owner-test-pw-123",
       "VICX_KAGGLE_RENDER": "0", "VICX_AI": "0",
       "VICX_OWNER_USERNAMES": "testvic"}
proc = subprocess.Popen([sys.executable, str(ROOT / "app.py")], env=env,
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

def opener():
    cj = http.cookiejar.CookieJar()
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))

def call(op, path, data=None, raw=False):
    req = urllib.request.Request("http://127.0.0.1:8878" + path,
        data=json.dumps(data).encode() if data is not None else None,
        headers={"Content-Type": "application/json", "X-VicX-Client": "1"})
    try:
        with op.open(req, timeout=30) as r:
            body = r.read()
            return r.status, body if raw else json.loads(body)
    except urllib.error.HTTPError as e:
        body = e.read()
        return e.code, body if raw else json.loads(body)

try:
    op, aop = opener(), opener()
    for _ in range(60):
        try:
            s, d = call(op, "/api/health"); assert d["ok"]; break
        except Exception:
            time.sleep(0.2)
    # temp victest-style account (NOT the real owner account)
    s, d = call(op, "/api/signup", {"username": "proofvic",
                "email": "proofvic@gmail.com", "password": "password123"})
    assert s == 200, d
    token = d["pending_token"]
    entry = json.loads(Path(tmp, "verification_outbox.jsonl")
                       .read_text().strip().splitlines()[-1])
    s, d = call(op, "/api/verify", {"pending_token": token, "code": entry["code"]})
    assert s == 200 and d["step"] == 3, d
    # bad picture rejected with a clear error, still on proof step
    s, d = call(op, "/api/proof", {"pending_token": token,
                "data_base64": base64.b64encode(b"not a picture").decode()})
    assert s == 400 and "PNG" in d["error"], d
    # real picture -> Application sent / pending / step 4
    png = base64.b64encode(bytes.fromhex(
        "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
        "0000000a49444154789c6360000000020001e221bc330000000049454e44ae426082")).decode()
    s, d = call(op, "/api/proof", {"pending_token": token, "data_base64": png})
    assert s == 200 and d["status"] == "pending" and d["step"] == 4, d
    assert "Application sent" in d["message"], d
    print("proof upload -> Application sent (pending, step 4) OK")
    # login before approval resumes at step 4, no session
    s, d = call(op, "/api/login", {"identifier": "proofvic", "password": "password123"})
    assert s == 200 and d["status"] == "pending" and d["step"] == 4, d
    # owner can see + accept it in admin
    s, d = call(aop, "/api/login", {"identifier": "vic", "password": "owner-test-pw-123"})
    assert s == 200, d
    s, d = call(aop, "/api/admin/applications")
    apps = [a for a in d["applications"] if a["username"] == "proofvic"]
    assert len(apps) == 1 and apps[0]["status"] == "pending" and apps[0]["has_proof"], d
    app_id = apps[0]["id"]
    s, body = call(aop, f"/api/admin/proof/{app_id}", raw=True)
    assert s == 200 and body[:4] == b"\x89PNG", (s, body[:20])
    s, d = call(aop, f"/api/admin/applications/{app_id}/approve", {})
    assert s == 200 and d["status"] == "approved", d
    print("owner sees proof in admin + approve OK")
    s, d = call(op, "/api/login", {"identifier": "proofvic", "password": "password123"})
    assert s == 200 and d["username"] == "proofvic", d
    print("approved -> login works OK")
    print("ALL TESTS PASSED")
finally:
    proc.terminate()
    shutil.rmtree(tmp, ignore_errors=True)
