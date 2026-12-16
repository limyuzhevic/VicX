#!/usr/bin/env python3
"""AI activity view: thinking/thought/commands persisted + polling endpoint.
Mocked Kilo returns visible reasoning; sequence must show received ->
context -> Kilo POST -> replied -> parsing -> thought -> quota -> queue.
No secrets in events; other user cannot read activity."""
import http.cookiejar, json, os, shutil, sqlite3, subprocess, sys
import tempfile, threading, time, urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
tmp = tempfile.mkdtemp(prefix="vicx-activity-")
SCRIPT = ("In this town, every sneeze swaps your shoes with someone else. "
          "Milo sneezes and gets the Mayor's giant boots. Mia sneezes and "
          "gets baby shoes. The Mayor sneezes into a fountain wearing "
          "Milo's sneakers. Everyone laughs and trades back.")

class Mock(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        last = body["messages"][-1]["content"].lower()
        if "make the video" in last:
            content = ("Rendering it in the cloud now! 🎬\n```vicx-action\n" +
                json.dumps({"action": "make_video", "title": "Sneeze Shoes",
                            "script": SCRIPT, "engine": "vic"}) + "\n```")
            reasoning = "Script is ready, so I should queue the cloud render."
        else:
            content = ("Here are 3 ideas:\n1. **Gravity Claps** — clap flips gravity.\n"
                       "2. **Sneeze Shoes** — sneeze swaps shoes.\n"
                       "3. **Quiet Town** — quiet means sleep.\nPick a number!")
            reasoning = "Three different rules, each visual and funny."
        out = {"model": "mock/free", "usage": {"total_tokens": 123},
               "choices": [{"message": {"content": content, "reasoning": reasoning}}]}
        b = json.dumps(out).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

mock = ThreadingHTTPServer(("127.0.0.1", 8898), Mock)
threading.Thread(target=mock.serve_forever, daemon=True).start()
env = {**os.environ, "VICX_DATA_DIR": tmp, "VICX_PORT": "8882",
       "VICX_ADMIN_PASSWORD": "test-admin-pw", "VICX_KAGGLE_RENDER": "0",
       "VICX_COLAB_GPU_WAIT": "600", "VICX_KILO_BASE": "http://127.0.0.1:8898",
       "VICX_SEED_OWNER_PASSWORD": "owner-test-pw-123",
       "KILO_API_KEY": "test-secret-key-should-never-appear-1234567890"}
proc = subprocess.Popen([sys.executable, str(ROOT / "app.py")], env=env,
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
def opener():
    return urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
def call(op, path, data=None):
    req = urllib.request.Request("http://127.0.0.1:8882" + path,
        data=json.dumps(data).encode() if data is not None else None,
        headers={"Content-Type": "application/json", "X-VicX-Client": "1"})
    try:
        with op.open(req, timeout=30) as r: return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e: return e.code, json.loads(e.read())
try:
    vic = opener()
    for _ in range(50):
        try:
            s, d = call(vic, "/api/health"); assert d["ok"]; break
        except Exception: time.sleep(0.2)
    s, d = call(vic, "/api/login", {"identifier": "vic", "password": "owner-test-pw-123"})
    assert s == 200, d
    s, d = call(vic, "/api/chats", {"engine": "vic"}); chat = d["chat_id"]
    s, d = call(vic, f"/api/chats/{chat}/message",
                {"text": "give me video ideas", "engine": "vic", "run_id": "run-test1"})
    assert s == 200 and d["run_id"] == "run-test1", d
    s, d = call(vic, f"/api/chats/{chat}/activity")
    assert s == 200, d
    ev = d["events"]; titles = [e["title"] for e in ev]
    print("events:", [(e["kind"], e["title"], e["status"]) for e in ev])
    assert titles[0] == "Thinking…"
    for want in ("Received your message", "Loading chat context",
                 "POST api.kilo.ai/api/gateway/chat/completions",
                 "AI replied", "Parsing AI reply", "Done thinking"):
        assert want in titles, (want, titles)
    thought = [e for e in ev if e["kind"] == "thought"]
    assert thought and "Three different rules" in thought[0]["detail"], thought
    assert "model reasoning" in thought[0]["title"]
    replied = [e for e in ev if e["title"] == "AI replied"][0]
    assert "mock/free" in replied["detail"] and "123 tokens" in replied["detail"], replied
    assert all(e["created_at"] > 0 for e in ev)
    blob = json.dumps(ev)
    assert "test-secret-key" not in blob and "Bearer" not in blob
    print("thinking/thought/commands sequence OK, no secrets")
    # after= polling returns only newer
    s, d2 = call(vic, f"/api/chats/{chat}/activity?after={d['latest_id']}")
    assert d2["events"] == [], d2
    # make video: quota + queue events, job events follow
    s, d = call(vic, f"/api/chats/{chat}/message",
                {"text": "make the video", "engine": "vic", "run_id": "run-test2"})
    assert s == 200 and d["job_id"], d
    time.sleep(1.5)
    s, d = call(vic, f"/api/chats/{chat}/activity")
    titles = [e["title"] for e in d["events"]]
    print("after make-video:", titles)
    assert "Checking unlock + daily quota" in titles
    assert any(t.startswith("Queueing cloud render job #") for t in titles)
    assert any("Colab notebook generated" in t for t in titles), titles
    # VicBots pipeline rows in Thinking/Ran
    for bot in ("🤖 VicBot-Main: plan", "📝 ScriptBot: script ready",
                "🎙️ KokoroBot: voice queued",
                "🎬 RenderBot: installing Vic Engine first"):
        assert any(t.startswith(bot) for t in titles), (bot, titles)
    # anonymous cannot read
    anon = opener()
    s, d = call(anon, f"/api/chats/{chat}/activity")
    assert s == 401, (s, d)
    # UI contains panel
    html = (ROOT / "public/index.html").read_text()
    for want in ("ActivityPanel", "Thinking","Ran","ranhead","actwrap","chev", "thought", "cmdlog", "/activity"):
        assert want in html, want
    for banned in ("Admin approval page", "VicX owner admin", "Owner?"):
        assert banned not in html, banned
    assert 'href="/admin"' not in html
    print("UI panel present, admin not advertised OK")
    print("ALL ACTIVITY TESTS PASSED")
finally:
    proc.terminate(); mock.shutdown()
    shutil.rmtree(tmp, ignore_errors=True)
