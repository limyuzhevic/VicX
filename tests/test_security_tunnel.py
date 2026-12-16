#!/usr/bin/env python3
"""Security + tunnel resilience audit regressions (2026-12-16):
HEAD health, security headers, no Python version leak, public/ traversal
+ directory, global API rate cap, in-repo ngrok runner (no secrets),
tunnelmole standby DISABLED (ngrok only) + kill-pattern separation, minibot DB backup."""
import json, os, re, sqlite3, subprocess, sys, tempfile, threading, time
import urllib.request, urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
tmp = tempfile.mkdtemp(prefix="vicx-sectun-")
env = dict(os.environ, VICX_PORT="8769", VICX_DATA_DIR=tmp,
           VICX_COOKIE_SECURE="1", VICX_HOST="127.0.0.1")
proc = subprocess.Popen([sys.executable, "app.py"], cwd=ROOT, env=env,
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
def req(path, method="GET", headers=None, data=None):
    r = urllib.request.Request("http://127.0.0.1:8769" + path,
                               method=method, headers=headers or {}, data=data)
    try:
        with urllib.request.urlopen(r, timeout=5) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()
try:
    for _ in range(50):
        try:
            if req("/api/health")[0] == 200: break
        except Exception: time.sleep(0.2)
    code, hdr, _ = req("/api/health", method="HEAD")
    assert code == 200, code
    assert hdr.get("Server", "").startswith("VicX"), hdr.get("Server")
    assert "Python" not in hdr.get("Server", "")
    for h in ("Content-Security-Policy", "X-Content-Type-Options", "X-Frame-Options",
              "Permissions-Policy", "Cross-Origin-Opener-Policy",
              "Strict-Transport-Security"):
        assert h in hdr, h
    assert req("/api/nope", method="HEAD")[0] == 404
    assert req("/public/../data/secrets.json")[0] == 404
    assert req("/public/vendor")[0] == 404          # directory, not crash
    assert req("/api/admin/users")[0] == 401        # admin guard
    # global POST flood cap (specific buckets are stricter; cap is 300/min)
    src = (ROOT / "app.py").read_text()
    assert 'rate_ok(ip, "api_post", 300, 60)' in src
    assert '"api_get", 900, 60' in src
    assert "daemon_threads = True" in src and "timeout = 60" in src
finally:
    proc.terminate()

# in-repo tunnel runner: present, no secret values, certs git-ignored
for f in ("tools/ngrok/mitm.js", "tools/ngrok/vicx-ngrok.js",
          "tools/ngrok/setup.sh", "tools/ngrok/README.md",
          "tools/run_standby_tunnel.sh", "tools/tcp_relay.py",
          "tools/kill_primary_tunnel.sh"):
    assert (ROOT / f).exists(), f
    txt = (ROOT / f).read_text()
    assert not re.search(r"(authtoken|api_key)\s*[:=]\s*['\"][A-Za-z0-9_\-]{16,}",
                         txt), f
mitm = (ROOT / "tools/ngrok/mitm.js").read_text()
assert "certMatchesHost" in mitm and "127.0.0.1" in mitm
gi = (ROOT / ".gitignore").read_text()
assert "tools/ngrok/certs/" in gi and "tools/ngrok/node_modules/" in gi
# kill separation: watchdog/minibot must not blanket-kill tunnelmole
for f in ("tools/watchdog.sh", "tools/minibot.py"):
    txt = (ROOT / f).read_text()
    assert "kill_primary_tunnel.sh" in txt, f
    assert 'pkill -f tunnelmole' not in txt and '"tunnelmole",' not in txt, f
wd = (ROOT / "tools/watchdog.sh").read_text()
assert "ensure_standby" not in wd and "cleanup_standby" in wd
assert "VICX_TUNNELMOLE_FALLBACK" in wd  # opt-in only, default off
assert "run_standby_tunnel.sh" not in wd.split("cleanup_standby")[0].split("ensure_discord()")[-1]
# vercel headers
vj = json.loads((ROOT / "deploy-vercel/vercel.json").read_text())
keys = {h["key"] for grp in vj["headers"] for h in grp["headers"]}
assert {"Content-Security-Policy", "Permissions-Policy", "Cross-Origin-Opener-Policy"} <= keys
csp = [h["value"] for grp in vj["headers"] for h in grp["headers"] if h["key"] == "Content-Security-Policy"][0]
assert "frame-ancestors 'none'" in csp and "accounts.google.com" in csp and "wasm-unsafe-eval" in csp

# minibot: NO standby check (ngrok only) + daily DB backup (temp data dir)
os.environ["VICX_DATA_DIR"] = tmp
os.environ["MINIBOT_DISABLE_FIXES"] = "1"
import importlib.util
spec = importlib.util.spec_from_file_location(
    "minibot", ROOT / "tools/minibot.py")
mb = importlib.util.module_from_spec(spec); spec.loader.exec_module(mb)
bot = mb.MiniBot()
assert not hasattr(bot, "check_standby"), "standby check must stay removed"
assert "standby_tunnel" not in bot.checks
c = sqlite3.connect(Path(tmp) / "vicx.db")
c.execute("CREATE TABLE IF NOT EXISTS t(x)"); c.execute("INSERT INTO t VALUES(1)")
c.commit(); c.close()
bot.maybe_backup_db()
backups = list((Path(tmp) / "backups").glob("vicx-*.db"))
assert len(backups) == 1, backups
assert oct(backups[0].stat().st_mode)[-3:] == "600"
bot.maybe_backup_db()  # same day: no second file
assert len(list((Path(tmp) / "backups").glob("vicx-*.db"))) == 1
print("test_security_tunnel ALL PASSED")

# flock inheritance + self-match regressions
wd = (ROOT / "tools/watchdog.sh").read_text()
assert "flock -n --close" in wd
mb_src = (ROOT / "tools/minibot.py").read_text()
assert "watchdog.pid" in mb_src and "standby_tunnel" not in mb_src and "check_standby" not in mb_src
vg = (ROOT / "vicguard.py").read_text()
assert '_proc_alive("bot.py")' not in vg and "watchdog.pid" in vg
print("flock/self-match assertions PASSED")

# systemd supervision regressions (2026-12-17): agent/cron-session
# processes are killed at session end even with setsid/nohup, so
# watchdog + minibot must be PID-1 systemd units restarting each
# other via systemctl, with unit sources kept durably in tools/systemd.
for unit in ("vicx-watchdog.service", "vicx-minibot.service"):
    src = (ROOT / "tools/systemd" / unit).read_text()
    assert "Restart=always" in src and "WantedBy=multi-user.target" in src
    assert "hatch-egress-proxy:3128" in src
    # no credentialed proxy / secrets in units
    assert "@hatch-egress-proxy" not in src
    assert "secrets.json" not in src.split("ExecStart")[1]
wd = (ROOT / "tools/watchdog.sh").read_text()
assert "systemctl start vicx-minibot.service" in wd
assert "tools/systemd/vicx-minibot.service" in wd  # reinstall if /etc wiped
mb_src = (ROOT / "tools/minibot.py").read_text()
assert '"vicx-watchdog.service"' in mb_src
assert "tools/systemd/vicx-watchdog.service" in mb_src
# watchdog must not spawn minibot detached anymore
assert "nohup python3 tools/minibot.py" not in wd
# ngrok MITM relay must work with the unauthenticated proxy in units
mitm = (ROOT / "tools/ngrok/mitm.js").read_text()
assert "proxy.username" in mitm and "auth ?" in mitm
install = (ROOT / "tools/install_services.sh").read_text()
assert "tools/systemd/vicx-watchdog.service" in install
assert "/etc/systemd/system" in install
print("systemd supervision assertions PASSED")
