#!/usr/bin/env python3
"""🛡️ VicGuard: security checks, perms auto-fix, redacted Kilo review
(no secret values ever sent/stored), status file, Admin card markers."""
import json, os, sqlite3, stat, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
tmp = tempfile.mkdtemp(prefix="vicx-vicguard-")
os.environ["VICX_DATA_DIR"] = tmp
os.environ["VICX_BACKEND_URL"] = "http://127.0.0.1:9"   # dead: probe path
os.environ["VICX_LIVE_URL"] = "http://127.0.0.1:9"
os.environ["VICGUARD_DISCORD_DIR"] = str(Path(tmp) / "no-discord")
sys.path.insert(0, str(ROOT))

SECRET = "TESTSECRETVALUE-do-not-leak-1234567890"
data = Path(tmp)
(data / "secrets.json").write_text(json.dumps({
    "kilo_api_key": SECRET, "workink_link_url": "https://work.ink/x",
    "google_client_id": "cid", "resend_api_key": SECRET}))
os.chmod(data / "secrets.json", 0o644)          # too open -> auto-fix
(data / ".salt").write_text(SECRET)
os.chmod(data / ".salt", 0o640)
(data / "tunnel-url.txt").write_text("http://127.0.0.1:9")

c = sqlite3.connect(data / "vicx.db")
for t in ("users", "chats", "messages", "render_jobs",
          "verification_outbox", "sessions"):
    c.execute(f"CREATE TABLE {t}(id INTEGER PRIMARY KEY)")
c.commit(); c.close()

import features
import vicguard

# mock Kilo: capture exactly what would be sent
sent = {}
def fake_kilo(msgs, **kw):
    sent["msgs"] = msgs
    return ({"choices": [{"message": {"content":
             "Verdict: mostly secure; backend down, restart it."}}]},
            "kilo-auto/free")
features._kilo_call = fake_kilo

guard = vicguard.VicGuard()
status = guard.cycle()
checks = status["checks"]

# perms auto-fixed to 0600
assert stat.S_IMODE((data / "secrets.json").stat().st_mode) == 0o600
assert stat.S_IMODE((data / ".salt").stat().st_mode) == 0o600
assert checks["secrets_perms"]["ok"], checks
print("secrets perms auto-fixed to 0600")

assert checks["data_not_in_git"]["ok"], checks
assert checks["rate_limits"]["ok"], checks
assert checks["database"]["ok"], checks
assert checks["files"]["ok"], checks
# dead backend: connected fails, admin probe reports unreachable (not open)
assert checks["connected"]["ok"] is False, checks
assert checks["admin_guarded"]["ok"] is False
assert "unreachable" in checks["admin_guarded"]["detail"]
print("checks: git/rate-limits/db/files ok, dead backend reported")

# configured = booleans only
conf = status["configured"]
assert conf["workink"] and conf["google_signin"] and conf["kilo_key"]
assert conf["mail_resend_or_smtp"] and not conf["open_cloud"]
assert all(isinstance(v, bool) for v in conf.values())
print("configured booleans only:", conf)

# Kilo got redacted status: no secret value anywhere in the payload
blob = json.dumps(sent["msgs"])
assert SECRET not in blob, "SECRET LEAKED TO KILO"
assert "configured_booleans" in blob
assert status["summary_model"] == "kilo-auto/free"
assert "mostly secure" in status["summary"]
print("kilo review redacted, summary stored")

# status file + log contain no secret either
saved = json.loads((data / "vicguard-status.json").read_text())
assert SECRET not in json.dumps(saved)
assert SECRET not in (data / "vicguard.log").read_text()
assert saved["failed"] and saved["all_ok"] is False
print("status file + log written, no secrets")

# kilo off -> deterministic local summary
os.environ["VICGUARD_KILO"] = "0"
s2 = vicguard.VicGuard().cycle()
assert "local" in s2["summary_model"] and s2["summary"]
del os.environ["VICGUARD_KILO"]
print("local fallback summary OK")

# scrub kills secret-looking tokens
assert SECRET not in vicguard.scrub(f"token {SECRET} end")

# frontend Admin card + watchdog integration, both copies identical
pub = (ROOT / "public/index.html").read_text()
dep = (ROOT / "deploy-vercel/index.html").read_text()
assert pub == dep
assert "VicGuard security" in pub and "an.vicguard" in pub
wd = (ROOT / "tools/watchdog.sh").read_text()
assert "ensure_vicguard" in wd and "tools/vicguard.py" in wd
app = (ROOT / "app.py").read_text()
assert '"vicguard": vicguard' in app
print("admin card + watchdog + analytics markers OK")
print("ALL VICGUARD TESTS PASSED")
