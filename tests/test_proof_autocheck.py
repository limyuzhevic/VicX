#!/usr/bin/env python3
"""Subscription-proof auto-check: clearly subscribed -> auto-accept,
clearly not -> auto-decline, uncertain -> pending for owner manual.
Unit text rules + full HTTP flow with mock Kilo vision and a mock Zapier
webhook capturing owner notifications. Temp data dir only."""
import base64, http.cookiejar, io, json, os, re, shutil, subprocess, sys
import tempfile, threading, time, urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import features  # noqa: E402

# --- unit: OCR/text classification ---
cases = [
    ("notvicbread 12K subscribers Subscribed", "accept"),
    ("Vic Bread Following", "accept"),
    ("notvicbread Subscribe", "decline"),
    ("vic_bread Follow", "decline"),
    ("SomeOtherChannel Subscribed", "uncertain"),
    ("notvicbread", "uncertain"),
    ("a random cat picture", "uncertain"),
    ("notvicbread Subscribed Subscribe to more", "uncertain"),
]
for text, want in cases:
    got = features.classify_proof_text(text)["decision"]
    assert got == want, (text, want, got)
print("classify_proof_text OK")

# --- frontend markers (both copies) ---
pub = (ROOT / "public/index.html").read_text()
assert pub == (ROOT / "deploy-vercel/index.html").read_text()
for marker in ("VicVerify", "send a clearer picture again",
               "VicVerify channel names", "proof_channel_names",
               "owner_notify_email", "discord_webhook_url"):
    assert marker in pub, marker
print("frontend markers OK")

# --- sample proof images (width encodes the mock-vision verdict) ---
def sample_png(width, lines):
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (width, 600), (18, 18, 24))
    d = ImageDraw.Draw(im)
    for i, line in enumerate(lines):
        d.text((40, 80 + i * 60), line, fill=(255, 255, 255))
    buf = io.BytesIO(); im.save(buf, "PNG")
    return base64.b64encode(buf.getvalue()).decode()

ACCEPT = sample_png(800, ["notvicbread", "12K subscribers", "[ Subscribed ]"])
DECLINE = sample_png(801, ["notvicbread", "12K subscribers", "[ Subscribe ]"])
UNSURE = sample_png(802, ["blurry screenshot", "???"])
# same verdict width, different bytes: reusing autoyes' exact picture is
# now (correctly) a VicVerify fraud decline, so re-apply uses its own
ACCEPT2 = sample_png(800, ["notvicbread", "12K subscribers", "[ Subscribed ]", "autono"])

# --- mock Kilo vision + mock Zapier webhook capture ---
captured = []          # zapier payloads (code emails + owner alerts)
vision_prompts = []

class Mock(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/api/gateway/chat/completions":
            content = body["messages"][0]["content"]
            text = next(x["text"] for x in content if x["type"] == "text")
            uri = next(x["image_url"]["url"] for x in content if x["type"] == "image_url")
            assert "notvicbread" in text and uri.startswith("data:image/")
            vision_prompts.append(text)
            from PIL import Image
            w = Image.open(io.BytesIO(base64.b64decode(uri.split(",", 1)[1]))).size[0]
            verdict = {
                800: {"is_subscription_screenshot": True, "channel_visible": True,
                      "channel_name_seen": "notvicbread", "button_text": "Subscribed",
                      "subscribed": True, "confidence": 0.96,
                      "reason": "Subscribed button next to notvicbread"},
                801: {"is_subscription_screenshot": True, "channel_visible": True,
                      "channel_name_seen": "notvicbread", "button_text": "Subscribe",
                      "subscribed": False, "confidence": 0.95,
                      "reason": "Subscribe button, not subscribed yet"},
            }.get(w, {"is_subscription_screenshot": True, "channel_visible": False,
                      "channel_name_seen": "", "button_text": "",
                      "subscribed": None, "confidence": 0.3,
                      "reason": "too blurry to tell"})
            out = {"choices": [{"message": {"content": json.dumps(verdict)}}]}
        else:  # zapier catch hook
            captured.append(body)
            out = {"ok": True}
        raw = json.dumps(out).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers(); self.wfile.write(raw)

mock = ThreadingHTTPServer(("127.0.0.1", 8891), Mock)
threading.Thread(target=mock.serve_forever, daemon=True).start()

tmp = tempfile.mkdtemp(prefix="vicx-autocheck-test-")
env = {**os.environ, "VICX_DATA_DIR": tmp, "VICX_PORT": "8879",
       "VICX_SEED_OWNER_PASSWORD": "owner-test-pw-123",
       "VICX_KAGGLE_RENDER": "0", "VICX_PROOF_SYNC": "1",
       "VICX_KILO_BASE": "http://127.0.0.1:8891",
       "VICX_ZAPIER_WEBHOOK_URL": "http://127.0.0.1:8891/hook",
       "VICX_ZAPIER_ALLOW_LOCAL": "1",
       "VICX_OWNER_EMAIL": "owner@vicx.local"}
proc = subprocess.Popen([sys.executable, str(ROOT / "app.py")], env=env,
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

def opener():
    cj = http.cookiejar.CookieJar()
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))

def call(op, path, data=None):
    req = urllib.request.Request("http://127.0.0.1:8879" + path,
        data=json.dumps(data).encode() if data is not None else None,
        headers={"Content-Type": "application/json", "X-VicX-Client": "1"})
    try:
        with op.open(req, timeout=60) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())

def signup_verified(op, username):
    s, d = call(op, "/api/signup", {"username": username,
                 "email": f"{username}@gmail.com", "password": "password123"})
    assert s == 200, d
    token = d["pending_token"]
    mails = [m for m in captured if m.get("to") == f"{username}@gmail.com"]
    code = re.search(r"code is (\d{6})", mails[-1]["body"]).group(1)
    s, d = call(op, "/api/verify", {"pending_token": token, "code": code})
    assert s == 200 and d["step"] == 3, d
    return token

def owner_alerts():
    return [m for m in captured if m.get("to") == "owner@vicx.local"]

try:
    op, aop = opener(), opener()
    for _ in range(60):
        try:
            s, d = call(op, "/api/health"); assert d["ok"]; break
        except Exception:
            time.sleep(0.2)

    # 1) clearly subscribed -> auto-accept, login works, owner notified
    tok = signup_verified(op, "autoyes")
    s, d = call(op, "/api/proof", {"pending_token": tok, "data_base64": ACCEPT})
    assert s == 200 and d["status"] == "approved" and d["auto_decision"] == "accept", d
    s, d = call(opener(), "/api/login", {"identifier": "autoyes", "password": "password123"})
    assert s == 200 and d["username"] == "autoyes", d
    assert any("auto-accepted" in m["subject"] for m in owner_alerts()), owner_alerts()
    print("auto-accept + login + owner notify OK")

    # 2) clearly not subscribed -> auto-decline, then re-apply accepted
    tok = signup_verified(op, "autono")
    s, d = call(op, "/api/proof", {"pending_token": tok, "data_base64": DECLINE})
    assert s == 200 and d["status"] == "rejected" and d["step"] == 3, d
    assert any("auto-declined" in m["subject"] for m in owner_alerts()), owner_alerts()
    s, d = call(opener(), "/api/login", {"identifier": "autono", "password": "password123"})
    assert s == 200 and d["status"] == "rejected" and d["pending_token"], d
    s, d = call(op, "/api/proof", {"pending_token": d["pending_token"],
                                   "data_base64": ACCEPT2})
    assert s == 200 and d["status"] == "approved", d
    print("auto-decline + re-apply accept OK")

    # 3) uncertain -> VicVerify asks to send again (x2), then owner manual
    tok = signup_verified(op, "autounsure")
    s, d = call(op, "/api/proof", {"pending_token": tok, "data_base64": UNSURE})
    assert s == 200 and d["status"] == "resubmit" and d["step"] == 3, d
    assert d["resubmits_left"] == 1 and "clearer" in d["message"], d
    assert any("clearer picture" in m["subject"] for m in owner_alerts()), owner_alerts()
    s, d = call(op, "/api/proof", {"pending_token": tok, "data_base64": UNSURE})
    assert s == 200 and d["status"] == "resubmit" and d["resubmits_left"] == 0, d
    s, d = call(op, "/api/proof", {"pending_token": tok, "data_base64": UNSURE})
    assert s == 200 and d["status"] == "pending" and d["step"] == 4, d
    assert any("needs your check" in m["subject"] for m in owner_alerts()), owner_alerts()
    s, d = call(aop, "/api/login", {"identifier": "vic", "password": "owner-test-pw-123"})
    assert s == 200, d
    s, d = call(aop, "/api/admin/applications")
    by_name = {}
    for a in d["applications"]:  # id DESC: first seen = latest
        by_name.setdefault(a["username"], a)
    assert by_name["autoyes"]["auto_decision"] == "accept", by_name
    assert by_name["autounsure"]["status"] == "pending", by_name
    assert by_name["autounsure"]["auto_decision"] == "manual", by_name
    assert by_name["autounsure"]["verify_state"] == "manual", by_name
    s, d = call(aop, f"/api/admin/applications/{by_name['autounsure']['id']}/approve", {})
    assert s == 200 and d["status"] == "approved", d
    assert len(vision_prompts) == 6, vision_prompts
    print("uncertain -> resubmit x2 -> owner manual approve OK")
    print("ALL TESTS PASSED")
finally:
    proc.terminate()
    mock.shutdown()
    shutil.rmtree(tmp, ignore_errors=True)
