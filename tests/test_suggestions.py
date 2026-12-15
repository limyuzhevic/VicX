#!/usr/bin/env python3
"""AI suggestion chips + slim engine switch.
Mocked Kilo: chips generated from chat context (empty/ideas/script),
cached briefly, context-aware fallback on Kilo 429, auth required.
UI: Try row above chat bar, tappable chips, thinner engine pill."""
import http.cookiejar, json, os, shutil, subprocess, sys
import tempfile, threading, time, urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
tmp = tempfile.mkdtemp(prefix="vicx-suggest-")
seen = []

class Mock(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        seen.append(body)
        msgs = body["messages"]
        blob = json.dumps(msgs)
        if "FORCEFAIL" in blob:
            b = b'{"error":"rate limited"}'
            self.send_response(429); self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b))); self.end_headers()
            self.wfile.write(b); return
        if "suggestion chips" in msgs[0]["content"]:
            assert body["model"] == "kilo-auto/free", body
            if "Script:" in blob:
                content = '["Make the video", "Change the ending", "Make it funnier", "Add Santa"]'
            elif "Sneeze Shoes" in blob and "Pick a number" in blob:
                content = '["Idea 1: Gravity Claps", "Idea 2: Sneeze Shoes", "Idea 3: Quiet Town", "More ideas please"]'
            else:
                content = '["Give me video ideas", "A Christmas town rule", "School chaos rule", "Surprise me"]'
        elif msgs[-1]["content"].strip() == "Idea 2: Sneeze Shoes":
            content = ("Great pick! Script: In this town every sneeze swaps "
                       "shoes. Milo sneezes into giant boots. Want changes, "
                       "or should I make the video?")
        elif "idea" in msgs[-1]["content"].lower():
            content = ("Here are 3 ideas:\n"
                "1. **Gravity Claps** — every clap flips gravity.\n"
                "2. **Sneeze Shoes** — every sneeze swaps shoes.\n"
                "3. **Quiet Town** — saying quiet makes everyone sleep.\n"
                "Pick a number!")
        else:
            content = "Ha! Tell me more, or ask me for video ideas."
        out = {"model": "mock/free", "choices": [{"message": {"content": content}}]}
        b = json.dumps(out).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

mock = ThreadingHTTPServer(("127.0.0.1", 8897), Mock)
threading.Thread(target=mock.serve_forever, daemon=True).start()
env = {**os.environ, "VICX_DATA_DIR": tmp, "VICX_PORT": "8882",
       "VICX_ADMIN_PASSWORD": "test-admin-pw", "VICX_KAGGLE_RENDER": "0",
       "VICX_KILO_BASE": "http://127.0.0.1:8897",
       "VICX_SEED_OWNER_PASSWORD": "owner-test-pw-123"}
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
    vic, anon = opener(), opener()
    for _ in range(50):
        try:
            s, d = call(vic, "/api/health"); assert d["ok"]; break
        except Exception: time.sleep(0.2)
    # auth required
    s, d = call(anon, "/api/suggestions"); assert s == 401, (s, d)
    s, d = call(vic, "/api/login", {"identifier": "vic", "password": "owner-test-pw-123"})
    assert s == 200, d
    # empty chat: AI starter chips
    s, d = call(vic, "/api/suggestions")
    assert s == 200 and d["source"] == "ai" and len(d["suggestions"]) == 4, d
    assert "Christmas" in " ".join(d["suggestions"]), d
    print("empty-chat AI starter chips OK:", d["suggestions"])
    # cache: same context again -> no new Kilo call
    n = len(seen)
    s, d2 = call(vic, "/api/suggestions")
    assert d2["suggestions"] == d["suggestions"] and len(seen) == n, (d2, len(seen), n)
    print("suggestion cache OK")
    # ideas context -> pick chips
    s, d = call(vic, "/api/chats", {"engine": "vic"}); chat = d["chat_id"]
    s, d = call(vic, f"/api/chats/{chat}/message",
                {"text": "give me video ideas", "engine": "vic"})
    assert "Sneeze Shoes" in d["reply"], d
    s, d = call(vic, f"/api/chats/{chat}/suggestions")
    assert d["source"] == "ai" and any("Idea 2" in x for x in d["suggestions"]), d
    print("ideas-context pick chips OK:", d["suggestions"])
    # tapping a chip sends it -> script -> make/change chips
    s, d = call(vic, f"/api/chats/{chat}/message",
                {"text": "Idea 2: Sneeze Shoes", "engine": "vic"})
    assert "Script:" in d["reply"] and not d["job_id"], d
    s, d = call(vic, f"/api/chats/{chat}/suggestions")
    assert d["source"] == "ai" and d["suggestions"][0] == "Make the video", d
    assert any("ending" in x for x in d["suggestions"]), d
    print("script-context chips OK:", d["suggestions"])
    # Kilo 429 -> sensible fallback, still 200 with chips
    s, d = call(vic, "/api/chats", {"engine": "vic"}); chat2 = d["chat_id"]
    s, d = call(vic, f"/api/chats/{chat2}/message",
                {"text": "FORCEFAIL hello", "engine": "vic"})
    s, d = call(vic, f"/api/chats/{chat2}/suggestions")
    assert s == 200 and d["source"] == "fallback" and len(d["suggestions"]) >= 3, d
    print("Kilo-failure fallback chips OK:", d["suggestions"])
    # other user's chat -> 404 (no leaking context)
    s, d = call(vic, "/api/chats/99999/suggestions"); assert s == 404, (s, d)
    # unit: fallback stages + parser cleanup
    sys.path.insert(0, str(ROOT))
    import features
    assert features.fallback_suggestions([])[0] == "Give me video ideas"
    ideas = [{"role": "user", "text": "ideas"},
             {"role": "assistant", "text": "1. A\n2. B\n3. C\nPick a number!"}]
    assert features.fallback_suggestions(ideas)[:3] == ["Idea 1", "Idea 2", "Idea 3"]
    script = [{"role": "user", "text": "2"},
              {"role": "assistant", "text": "Script: hi. Should I make the video?"}]
    assert features.fallback_suggestions(script)[0] == "Make the video"
    cleaned = features._clean_suggestions(
        '1. "Make the video"\n2. Change the ending please now ok\n'
        '3. https://evil.example/x\n4. Make the video', script)
    assert cleaned[0] == "Make the video" and len(cleaned) >= 3, cleaned
    assert not any("http" in x for x in cleaned), cleaned
    print("fallback stages + chip parser OK")
    # UI: Try row above chat bar, chips send, slim engine pill
    html = (ROOT / "public/index.html").read_text()
    assert html.index('className="tryrow"') < html.index('className="sendrow"'), \
        "Try row must be above the chat bar"
    assert '>Try:</span>' in html and "onClick={()=>send(s)}" in html
    assert "loadSuggestions" in html and "/suggestions" in html
    assert ".engineswitch button{background:transparent;color:#8a8a8a;padding:3px 10px;font-size:11px" in html
    assert "@media(max-width:760px){.composer{" in html
    assert ".engineswitch button{padding:3px 8px;font-size:11px" in html
    assert 'className="suggest"' not in html  # old static chips gone
    assert "Vic Engine · Blender" in html and ">Light<" in html
    print("Try-row-above-bar + slim engine pill UI OK")
    print("ALL SUGGESTION TESTS PASSED")
finally:
    proc.terminate(); mock.shutdown()
    shutil.rmtree(tmp, ignore_errors=True)
