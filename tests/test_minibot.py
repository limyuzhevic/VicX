#!/usr/bin/env python3
"""Mini-bot watchdog: checks, stuck Colab job -> gpu_full CPU fallback,
stale verification claim release + expire/supersede, status file,
restart cooldown, Admin analytics minibot card data."""
import importlib.util, json, os, sqlite3, sys, tempfile, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
tmp = tempfile.mkdtemp(prefix="vicx-minibot-")
os.environ["VICX_DATA_DIR"] = tmp
os.environ["VICX_BACKEND_URL"] = "http://127.0.0.1:9"     # dead
os.environ["VICX_LIVE_URL"] = "http://127.0.0.1:9"        # dead
os.environ["MINIBOT_DISCORD_DIR"] = str(Path(tmp) / "no-discord")

spec = importlib.util.spec_from_file_location(
    "minibot", ROOT / "tools/minibot.py")
mb = importlib.util.module_from_spec(spec); spec.loader.exec_module(mb)
now = time.time()

# fixture DB: stuck colab job, fresh colab job, stale claim, expired,
# duplicate pending codes
c = sqlite3.connect(Path(tmp) / "vicx.db")
c.executescript("""
CREATE TABLE render_jobs(id INTEGER PRIMARY KEY, status TEXT, stage TEXT,
  log TEXT, backend TEXT, backend_message TEXT, colab_status TEXT,
  colab_queued_at REAL, created_at REAL, updated_at REAL);
CREATE TABLE verification_outbox(id INTEGER PRIMARY KEY, user_id INTEGER,
  username TEXT, email TEXT, code TEXT, status TEXT, created_at REAL,
  expires_at REAL, sent_at REAL, ip_hash TEXT, claimed_at REAL);
""")
c.execute("INSERT INTO render_jobs VALUES(1,'queued_colab_gpu','q','','colab_gpu','','queued',?,?,?)",
          (now - 5000, now - 5000, now - 5000))          # stuck
c.execute("INSERT INTO render_jobs VALUES(2,'queued_colab_gpu','q','','colab_gpu','','queued',?,?,?)",
          (now - 60, now - 60, now - 60))                # fresh, leave it
c.execute("INSERT INTO verification_outbox VALUES(1,1,'a','a@gmail.com','111111','sending',?,?,NULL,NULL,?)",
          (now - 2000, now + 1000, now - 2000))          # stale claim
c.execute("INSERT INTO verification_outbox VALUES(2,2,'b','b@gmail.com','222222','pending_send',?,?,NULL,NULL,NULL)",
          (now - 5000, now - 100))                       # expired
c.execute("INSERT INTO verification_outbox VALUES(3,3,'d','d@gmail.com','333333','pending_send',?,?,NULL,NULL,NULL)",
          (now - 300, now + 1000))                       # duplicate old
c.execute("INSERT INTO verification_outbox VALUES(4,3,'d','d@gmail.com','444444','pending_send',?,?,NULL,NULL,NULL)",
          (now - 100, now + 1000))                       # duplicate latest
c.commit(); c.close()
(Path(tmp) / "tunnel-url.txt").write_text("http://127.0.0.1:9")

bot = mb.MiniBot()
status = bot.cycle()
checks = status["checks"]
assert checks["backend"]["ok"] is False, checks
assert checks["tunnel"]["ok"] is False, checks
assert checks["live"]["ok"] is False, checks
assert checks["database"]["ok"] is True, checks
assert checks["discord"]["ok"] is True, checks   # skipped, no folder
assert status["all_ok"] is False
print("checks report dead backend/tunnel/live, db ok")

c = sqlite3.connect(Path(tmp) / "vicx.db"); c.row_factory = sqlite3.Row
j1 = dict(c.execute("SELECT * FROM render_jobs WHERE id=1").fetchone())
j2 = dict(c.execute("SELECT * FROM render_jobs WHERE id=2").fetchone())
assert j1["colab_status"] == "gpu_full", j1
assert "GPU unavailable" in j1["backend_message"], j1
assert j2["colab_status"] == "queued", j2
print("stuck colab job -> gpu_full CPU fallback, fresh job untouched")

rows = {r["id"]: dict(r) for r in
        c.execute("SELECT * FROM verification_outbox")}
assert rows[1]["status"] == "pending_send" and rows[1]["claimed_at"] is None, rows[1]
assert rows[2]["status"] == "expired" and rows[2]["code"] == "", rows[2]
assert rows[3]["status"] == "superseded" and rows[3]["code"] == "", rows[3]
assert rows[4]["status"] == "pending_send" and rows[4]["code"] == "444444", rows[4]
print("outbox: stale claim released, expired purged, duplicates superseded")

# status file written + actions recorded, no codes/secrets in it
saved = json.loads((Path(tmp) / "minibot-status.json").read_text())
assert saved["checks"]["database"]["ok"] is True
acts = [a["action"] for a in saved["actions"]]
assert "colab_gpu_full_1" in acts and "clean_outbox" in acts, acts
blob = json.dumps(saved)
assert "444444" not in blob and "111111" not in blob
assert (Path(tmp) / "minibot.log").exists()
print("status file + log written, actions recorded, no codes leaked")

# restart cooldown: same fix twice inside cooldown runs once
calls = []
assert bot.act("test_fix", "x", lambda: calls.append(1)) is True
assert bot.act("test_fix", "x", lambda: calls.append(1)) is False
assert calls == [1]
print("fix cooldown prevents restart loops")

# backend restart only after FAIL_LIMIT consecutive fails
bot2 = mb.MiniBot()
spawned = []
orig_spawn = mb.spawn
mb.spawn = lambda *a, **k: spawned.append(a)
try:
    for _ in range(mb.FAIL_LIMIT - 1):
        bot2.check_backend()
    assert not spawned, spawned
    bot2.check_backend()
    assert spawned, "backend restart should fire at FAIL_LIMIT"
finally:
    mb.spawn = orig_spawn
print("backend restart fires only after consecutive fails")

# frontend Admin card markers in both copies, identical
pub = (ROOT / "public/index.html").read_text()
dep = (ROOT / "deploy-vercel/index.html").read_text()
assert pub == dep
assert "Mini-bot watchdog" in pub and "an.minibot" in pub
# watchdog starts minibot
wd = (ROOT / "tools/watchdog.sh").read_text()
assert "ensure_minibot" in wd and "tools/minibot.py" in wd
# live homepage needle must occur within http_ok's 64KB read window
# (first exact "VicX" is ~666KB into the page -> permanent false alarm)
mb_src = (ROOT / "tools/minibot.py").read_text()
assert 'needle="vicx-version"' in mb_src
assert pub.index("vicx-version") < 65536
print("live needle inside read window OK")
print("admin card + watchdog integration markers OK")
print("ALL MINIBOT TESTS PASSED")
