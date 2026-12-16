#!/usr/bin/env python3
"""VicX mini-bot — local watchdog that sees errors and fixes them itself.

Runs 24/7 on this computer next to the backend (systemd unit
vicx-minibot.service, parented to PID 1; it restarts the watchdog
via systemd if that dies — mutual supervision). Pure stdlib, no Muse / AI usage, no network beyond the
health endpoints it checks.

Every MINIBOT_INTERVAL seconds (default 30) it checks:
  backend    local /api/health
  tunnel     ngrok/tunnel /api/health (URL from data/tunnel-url.txt)
  live       live Vercel /api/health + homepage
  database   SQLite quick_check + queue tables readable
  watchdog   tools/watchdog.sh process alive
  discord    VicMod bot process alive (~/workspace/vicx-discord-bot)
  vicverify  VicVerify verification bot daemon + heartbeat fresh
  colab      render jobs stuck waiting/rendering past their limits
  outbox     verification codes stuck claimed / expired / duplicated

Fixes (each with a cooldown so it never restart-loops, and it gives the
main watchdog first chance on backend/tunnel):
  backend down 3 checks   -> restart backend (run_backend.sh)
  tunnel down 3 checks    -> kill tunnel procs (watchdog relaunches)
  watchdog down           -> systemctl start vicx-watchdog.service
  discord bot down        -> systemctl start vicmod-bot.service
  vicverify down/stale    -> systemctl start vicx-vicverify.service
  colab job past GPU wait -> mark gpu_full (CPU-cores interim, rendered
                             first, becomes the final; user sees
                             "GPU on queue — using CPU cores"); a stuck
                             interim_ready job is finalized directly
  job queued_local/running stuck >30m -> requeue + restart backend
                             (startup recover_jobs picks it up)
  outbox stale claim >10m -> release back to pending_send
  outbox expired/duplicates -> expire + supersede, codes purged

State: data/minibot-status.json (Admin analytics card reads it),
log:   data/minibot.log (rotated ~512KB, one old file kept).

Usage:
  python3 tools/minibot.py            # daemon loop (flock single instance)
  python3 tools/minibot.py --once     # one check cycle, print status JSON
  python3 tools/minibot.py --status   # print last status JSON, no checks
Env: VICX_DATA_DIR, VICX_BACKEND_URL, VICX_LIVE_URL, MINIBOT_INTERVAL,
     MINIBOT_DISCORD_DIR, MINIBOT_DISABLE_FIXES=1 (check+log only)
"""
import fcntl
import json
import os
import signal
import sqlite3
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("VICX_DATA_DIR", ROOT / "data"))
BACKEND_URL = os.environ.get("VICX_BACKEND_URL", "http://127.0.0.1:8765")
LIVE_URL = os.environ.get("VICX_LIVE_URL", "https://vicx-pi.vercel.app")
DISCORD_DIR = Path(os.environ.get(
    "MINIBOT_DISCORD_DIR", Path.home() / "workspace/vicx-discord-bot"))
INTERVAL = int(os.environ.get("MINIBOT_INTERVAL", "15"))
FIXES = os.environ.get("MINIBOT_DISABLE_FIXES") != "1"
NGROK_HDR = {"ngrok-skip-browser-warning": "true"}

# thresholds (seconds)
FAIL_LIMIT = 3                 # consecutive fails before restart fix
TUNNEL_FAIL_LIMIT = 2          # tunnel: faster detection (15s interval)
RESTART_COOLDOWN = 180         # min gap between same-component restarts
GPU_WAIT = int(os.environ.get("VICX_COLAB_GPU_WAIT", "600"))
RENDER_WAIT = int(os.environ.get("VICX_COLAB_RENDER_WAIT", "2700"))
COLAB_STUCK = GPU_WAIT + 300   # queued colab past wait+grace
COLAB_RENDER_STUCK = max(GPU_WAIT, RENDER_WAIT) + 300
LOCAL_STUCK = 1800             # queued_local/running with no update
CLAIM_STALE = 600              # verification claim older than this releases

STATUS_FILE = DATA / "minibot-status.json"
LOG_FILE = DATA / "minibot.log"


def log(msg):
    DATA.mkdir(parents=True, exist_ok=True)
    line = f"{time.strftime('%Y-%m-%dT%H:%M:%S%z')} {msg}\n"
    try:
        if LOG_FILE.exists() and LOG_FILE.stat().st_size > 524288:
            LOG_FILE.replace(DATA / "minibot.log.1")
        with LOG_FILE.open("a") as f:
            f.write(line)
    except Exception:
        pass
    if "--once" in sys.argv:
        print(line, end="", file=sys.stderr)


def http_ok(url, needle='"ok": true', timeout=8):
    try:
        req = urllib.request.Request(url, headers=NGROK_HDR)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status == 200 and needle in r.read(65536).decode(
                "utf-8", "replace")
    except Exception:
        return False


def proc_alive(pattern):
    try:
        return subprocess.run(["pgrep", "-f", pattern],
                              capture_output=True, timeout=5).returncode == 0
    except Exception:
        return False


def spawn(cmd, cwd, logname):
    DATA.mkdir(parents=True, exist_ok=True)
    out = (DATA / logname).open("ab")
    subprocess.Popen(cmd, cwd=str(cwd), stdout=out, stderr=out,
                     start_new_session=True)


class MiniBot:
    def __init__(self):
        self.started = time.time()
        self.fails = {}          # check name -> consecutive fail count
        self.last_fix = {}       # fix name -> timestamp
        self.actions = []        # last 20 {at, action, detail}
        self.checks = {}

    # ---- bookkeeping -------------------------------------------------
    def record(self, name, ok, detail=""):
        prev = self.checks.get(name, {})
        self.fails[name] = 0 if ok else self.fails.get(name, 0) + 1
        self.checks[name] = {
            "ok": bool(ok), "detail": detail,
            "fails": self.fails[name],
            "last_ok": time.time() if ok else prev.get("last_ok"),
            "checked_at": time.time(),
        }
        if not ok and self.fails[name] == 1:
            log(f"⚠️ {name} check failed: {detail}")
        if ok and prev and not prev.get("ok"):
            log(f"✅ {name} recovered: {detail}")
        return ok

    def act(self, name, detail, fn, cooldown=None):
        """Run a fix if enabled and outside its cooldown. Returns bool."""
        now = time.time()
        if not FIXES:
            log(f"(fixes disabled) would fix {name}: {detail}")
            return False
        if now - self.last_fix.get(name, 0) < (cooldown or RESTART_COOLDOWN):
            return False
        self.last_fix[name] = now
        try:
            fn()
            log(f"🔧 fix {name}: {detail}")
            self.actions.append({"at": now, "action": name, "detail": detail})
            self.actions = self.actions[-20:]
            return True
        except Exception as e:
            log(f"❌ fix {name} failed: {type(e).__name__}: {e}")
            return False

    # ---- individual checks -------------------------------------------
    def check_backend(self):
        ok = http_ok(f"{BACKEND_URL}/api/health")
        self.record("backend", ok, BACKEND_URL)
        if not ok and self.fails["backend"] >= FAIL_LIMIT:
            def restart():
                # port-owner only: broad pkill also kills test servers
                subprocess.run(["fuser", "-k", "8765/tcp"],
                               capture_output=True)
                time.sleep(1)
                spawn(["bash", "tools/run_backend.sh"], ROOT, "server.log")
            if self.act("restart_backend",
                        f"backend down {self.fails['backend']} checks",
                        restart):
                self.fails["backend"] = 0

    def check_tunnel(self):
        url = ""
        try:
            url = (DATA / "tunnel-url.txt").read_text().strip()
        except Exception:
            pass
        ok = bool(url) and http_ok(f"{url}/api/health")
        if not ok:
            try:
                hb = int((DATA / "ngrok-heartbeat.txt").read_text().strip())
                if time.time() * 1000 - hb < 45000:
                    ok = True  # session alive; public check false-negative
            except Exception:
                pass
        self.record("tunnel", ok, url or "no tunnel-url.txt")
        backend_ok = self.checks.get("backend", {}).get("ok")
        if backend_ok and not ok and self.fails["tunnel"] >= TUNNEL_FAIL_LIMIT:
            def restart():
                # primary only — never the warm standby tunnel
                subprocess.run(["bash", "tools/kill_primary_tunnel.sh"],
                               cwd=str(ROOT), capture_output=True)
                # watchdog relaunches the tunnel; if it is also down,
                # check_watchdog() below restarts it first next cycle
            if self.act("restart_tunnel",
                        f"tunnel down {self.fails['tunnel']} checks "
                        "(watchdog relaunches)", restart, cooldown=60):
                self.fails["tunnel"] = 0

    def check_live(self):
        ok = http_ok(f"{LIVE_URL}/api/health")
        # needle in <head>: first exact "VicX" is ~666KB into the page,
        # past http_ok's 64KB read window (permanent false alarm)
        home = http_ok(LIVE_URL + "/", needle="vicx-version")
        self.record("live", ok and home,
                    f"{LIVE_URL} api={'ok' if ok else 'FAIL'} "
                    f"home={'ok' if home else 'FAIL'}")
        # live-only failure = stale Vercel rewrite; flag it, cannot deploy
        # (only after 2 consecutive fails — a backend restart flaps live)
        if (not ok and self.fails.get("live", 0) >= 2
                and self.checks.get("tunnel", {}).get("ok")):
            flag = DATA / "NEEDS_REDEPLOY.txt"
            if FIXES and not flag.exists():
                try:
                    flag.write_text(
                        "Live site cannot reach backend but tunnel is ok. "
                        "Push deploy-vercel/vercel.json to redeploy. "
                        f"(minibot {time.strftime('%Y-%m-%dT%H:%M:%S%z')})\n")
                    log("🔧 fix flag_redeploy: wrote NEEDS_REDEPLOY.txt")
                    self.actions.append(
                        {"at": time.time(), "action": "flag_redeploy",
                         "detail": "live down, tunnel ok"})
                    self.actions = self.actions[-20:]
                except Exception:
                    pass
        elif ok:
            try:
                (DATA / "NEEDS_REDEPLOY.txt").unlink(missing_ok=True)
            except Exception:
                pass

    def check_standby(self):
        """Warm standby tunnel: fallback URL ready if ngrok dies.
        Switching users to it still needs a vercel.json push+redeploy."""
        url = ""
        try:
            url = (DATA / "tunnel-standby-url.txt").read_text().strip()
        except Exception:
            pass
        ok = False
        if url:
            # Public check through the egress proxy false-negatives
            # often for tunnelmole (daemon check failed all evening
            # 2026-12-16 while manual/--once checks passed and the
            # tunnel served 200s). Retry, then fall back to proving
            # the standby path locally: wrapper process alive + relay
            # 8766 -> backend health + a fresh URL file. Restarting a
            # healthy standby every 2 min only churns its URL.
            for attempt in range(3):
                if http_ok(f"{url}/api/health"):
                    ok = True
                    break
                if attempt < 2:
                    time.sleep(2)
            if not ok:
                try:
                    fresh = time.time() - (DATA / "tunnel-standby-url.txt").stat().st_mtime < 900
                except Exception:
                    fresh = False
                ok = bool(fresh
                          and proc_alive(r"run_standby_tunnel\.sh")
                          and http_ok("http://127.0.0.1:8766/api/health"))
                if ok:
                    url = url + " (public check flaky, local relay ok)"
        self.record("standby_tunnel", ok, url or "no standby url yet")
        if not ok and self.fails["standby_tunnel"] >= 3:
            def start():
                # standby only — never the primary tunnel
                subprocess.run(["bash", "tools/kill_primary_tunnel.sh",
                                "--standby"], cwd=str(ROOT),
                               capture_output=True)
                time.sleep(1)
                spawn(["bash", "tools/run_standby_tunnel.sh"], ROOT,
                      "standby-tunnel.log")
            if self.act("restart_standby",
                        "standby tunnel down 3 checks", start, cooldown=120):
                self.fails["standby_tunnel"] = 0

    def check_watchdog(self):
        # pid-file check: pgrep "watchdog.sh" also matches orphan
        # subshells of a dead main watchdog (found 2026-12-16)
        ok = False
        try:
            pid = int((DATA / "watchdog.pid").read_text().strip())
            cmd = Path(f"/proc/{pid}/cmdline").read_bytes()
            ok = b"watchdog.sh" in cmd
        except Exception:
            ok = False
        self.record("watchdog", ok, "watchdog.sh process")
        if not ok:
            def start_watchdog():
                # Via systemd, NOT setsid/nohup: agent/cron-session
                # processes are killed when the session ends even when
                # detached (root cause of VicX deaths 2026-12-16/17).
                # vicx-watchdog.service is parented to PID 1.
                # Reinstall the unit first if a VM reboot wiped /etc.
                unit = Path("/etc/systemd/system/vicx-watchdog.service")
                src = ROOT / "tools/systemd/vicx-watchdog.service"
                if not unit.exists() and src.exists():
                    subprocess.run(["cp", str(src), str(unit)],
                                   timeout=10, check=False)
                    subprocess.run(["systemctl", "daemon-reload"],
                                   timeout=30, check=False)
                    subprocess.run(["systemctl", "enable",
                                    "vicx-watchdog.service"],
                                   timeout=30, check=False)
                subprocess.run(["systemctl", "start",
                                "vicx-watchdog.service"],
                               timeout=60, check=False)
            self.act("restart_watchdog", "watchdog process down",
                     start_watchdog)

    def check_discord(self):
        if not DISCORD_DIR.exists():
            self.record("discord", True, "no discord bot folder (skipped)")
            return
        # NOTE: pattern must NOT be plain "bot.py" — that matches this
        # very process ("tools/minibot.py"), so the check always passed
        # and a dead VicMod bot was never restarted (found 2026-12-16).
        # Match the bot's exact argv: .venv/bin/python -u bot.py, or its
        # run_bot.sh watchdog shell.
        ok = (proc_alive(r"python.* -u bot\.py$")
              or proc_alive(r"bash run_bot\.sh$"))
        self.record("discord", ok, "VicMod bot process")
        if not ok and self.fails["discord"] >= 2:
            def start():
                # Start via systemd, NOT setsid/nohup: processes spawned
                # from an agent/cron session are killed when that
                # session ends even when detached (root cause of the
                # bot dying every <15 min, found 2026-12-17). The
                # vicmod-bot.service process is parented to PID 1.
                # Reinstall the unit first if a VM reboot wiped /etc.
                unit = Path("/etc/systemd/system/vicmod-bot.service")
                src = DISCORD_DIR / "vicmod-bot.service"
                if not unit.exists() and src.exists():
                    subprocess.run(["cp", str(src), str(unit)],
                                   timeout=10, check=False)
                    subprocess.run(["systemctl", "daemon-reload"],
                                   timeout=30, check=False)
                    subprocess.run(["systemctl", "enable",
                                    "vicmod-bot.service"],
                                   timeout=30, check=False)
                subprocess.run(["systemctl", "start", "vicmod-bot.service"],
                               timeout=60, check=False)
            if self.act("restart_discord", "VicMod bot process down", start):
                self.fails["discord"] = 0

    def check_vicverify(self):
        # VicVerify daemon: process alive + heartbeat <180s old
        proc = proc_alive(r"tools/vicverify\.py")
        age = None
        try:
            st = json.loads((DATA / "vicverify-status.json").read_text())
            age = time.time() - float(st.get("checked_at") or 0)
        except Exception:
            pass
        ok = proc and age is not None and age < 180
        self.record("vicverify", ok,
                    f"VicVerify daemon proc={'ok' if proc else 'DOWN'} "
                    f"heartbeat_age={int(age) if age is not None else '?'}s")
        if not ok and self.fails["vicverify"] >= 2:
            def start():
                # Via systemd, never setsid/nohup (session-kill root
                # cause 2026-12-16/17). Reinstall unit if /etc wiped.
                unit = Path("/etc/systemd/system/vicx-vicverify.service")
                src = ROOT / "tools/systemd/vicx-vicverify.service"
                if not unit.exists() and src.exists():
                    subprocess.run(["cp", str(src), str(unit)],
                                   timeout=10, check=False)
                    subprocess.run(["systemctl", "daemon-reload"],
                                   timeout=30, check=False)
                    subprocess.run(["systemctl", "enable",
                                    "vicx-vicverify.service"],
                                   timeout=30, check=False)
                subprocess.run(["systemctl", "restart",
                                "vicx-vicverify.service"],
                               timeout=60, check=False)
            if self.act("restart_vicverify", "VicVerify daemon down/stale",
                        start):
                self.fails["vicverify"] = 0

    def db(self):
        c = sqlite3.connect(DATA / "vicx.db", timeout=5)
        c.row_factory = sqlite3.Row
        return c

    def check_database_and_queues(self):
        now = time.time()
        try:
            c = self.db()
            qc = c.execute("PRAGMA quick_check").fetchone()[0]
            self.record("database", qc == "ok", f"quick_check={qc}")
        except Exception as e:
            self.record("database", False, f"{type(e).__name__}: {e}")
            self.record("colab_queue", False, "db unreadable")
            self.record("outbox", False, "db unreadable")
            return
        try:
            self._fix_colab_queue(c, now)
            self._fix_outbox(c, now)
            c.commit()
        except Exception as e:
            log(f"❌ queue fix error: {type(e).__name__}: {e}")
        finally:
            c.close()

    def _fix_colab_queue(self, c, now):
        stuck_colab = [dict(r) for r in c.execute(
            "SELECT id,status,created_at,colab_queued_at,updated_at "
            "FROM render_jobs WHERE status IN "
            "('queued_colab_gpu','rendering_colab_gpu')")]
        stuck = [j for j in stuck_colab
                 if now - (j["colab_queued_at"] or j["created_at"])
                 > (COLAB_RENDER_STUCK
                    if j["status"] == "rendering_colab_gpu"
                    else COLAB_STUCK)]
        local = [dict(r) for r in c.execute(
            "SELECT id,status,updated_at FROM render_jobs WHERE status IN "
            "('queued_local','queued','running','running_cpu') "
            "AND updated_at<?", (now - LOCAL_STUCK,))]
        detail = (f"{len(stuck_colab)} waiting on Colab, "
                  f"{len(stuck)} stuck, {len(local)} local stuck")
        self.record("colab_queue", not stuck and not local, detail)
        for j in stuck:
            def mark(j=j):
                jid = j["id"]
                msg = "GPU on queue — using CPU cores"
                if j.get("interim_video_path"):
                    # CPU interim already playable: it becomes the final
                    c.execute(
                        "UPDATE render_jobs SET status='done',"
                        "backend='cpu_fallback',colab_status='gpu_full',"
                        "backend_message=?,stage=?,video_path=?,"
                        "output_path=?,log=log||?,updated_at=? WHERE id=? "
                        "AND status IN ('queued_colab_gpu',"
                        "'interim_ready_gpu_pending','rendering_colab_gpu')",
                        (msg, msg + ". CPU-cores render is the final video "
                         "(mini-bot: Colab wait exceeded). Video below "
                         "the chat.", j["interim_video_path"],
                         j["interim_video_path"],
                         "Mini-bot finalized CPU interim after stuck "
                         "Colab wait.\n", now, jid))
                else:
                    c.execute(
                        "UPDATE render_jobs SET colab_status='gpu_full',"
                        "backend_message=?,stage=?,log=log||?,updated_at=? "
                        "WHERE id=? AND status IN "
                        "('queued_colab_gpu','interim_ready_gpu_pending',"
                        "'rendering_colab_gpu')",
                        (msg, msg + " (mini-bot: Colab wait exceeded — "
                         "CPU-cores interim becomes the final)",
                         "Mini-bot marked gpu_full after stuck Colab wait.\n",
                         now, jid))
                c.commit()
            # per-job fix, no shared cooldown key collision
            self.last_fix.pop(f"colab_gpu_full_{j['id']}", None)
            self.act(f"colab_gpu_full_{j['id']}",
                     f"job #{j['id']} stuck on Colab -> CPU fallback", mark)
        if local:
            def requeue():
                for j in local:
                    c.execute(
                        "UPDATE render_jobs SET status='queued_local',"
                        "stage='Requeued by mini-bot after stuck render',"
                        "updated_at=? WHERE id=?", (now, j["id"]))
                c.commit()
                # port-owner only: broad pkill also kills test servers
                subprocess.run(["fuser", "-k", "8765/tcp"],
                               capture_output=True)
                time.sleep(1)
                spawn(["bash", "tools/run_backend.sh"], ROOT, "server.log")
            self.act("requeue_stuck_jobs",
                     f"{len(local)} stuck local job(s) requeued + "
                     "backend restarted for recover_jobs", requeue)

    def _fix_outbox(self, c, now):
        cols = [r[1] for r in c.execute(
            "PRAGMA table_info(verification_outbox)")]
        if not cols:
            self.record("outbox", True, "no outbox table")
            return
        pending = c.execute(
            "SELECT COUNT(*) n FROM verification_outbox "
            "WHERE status='pending_send'").fetchone()["n"]
        stale = 0
        if "claimed_at" in cols:
            stale = c.execute(
                "SELECT COUNT(*) n FROM verification_outbox "
                "WHERE status='sending' AND claimed_at<?",
                (now - CLAIM_STALE,)).fetchone()["n"]
        expired = c.execute(
            "SELECT COUNT(*) n FROM verification_outbox "
            "WHERE status IN ('pending_send','sending') AND expires_at<?",
            (now,)).fetchone()["n"]
        self.record("outbox", stale == 0 and expired == 0,
                    f"{pending} pending, {stale} stale claims, "
                    f"{expired} expired")
        if stale or expired:
            def clean():
                c.execute(
                    "UPDATE verification_outbox SET status='expired',code='' "
                    "WHERE status IN ('pending_send','sending') "
                    "AND expires_at<?", (now,))
                if "claimed_at" in cols:
                    c.execute(
                        "UPDATE verification_outbox SET "
                        "status='pending_send',claimed_at=NULL "
                        "WHERE status='sending' AND claimed_at<?",
                        (now - CLAIM_STALE,))
                c.execute(
                    "UPDATE verification_outbox SET status='superseded',"
                    "code='' WHERE status IN ('pending_send','sending') "
                    "AND id NOT IN (SELECT MAX(id) FROM verification_outbox "
                    "WHERE status IN ('pending_send','sending') "
                    "GROUP BY lower(email))")
                c.commit()
            self.last_fix.pop("clean_outbox", None)
            self.act("clean_outbox",
                     f"released {stale} stale claim(s), expired {expired}, "
                     "superseded duplicates", clean)

    def maybe_backup_db(self):
        """Daily SQLite backup (online backup API), keep last 7.
        The DB is the whole dataset; one copy = one disk event from gone."""
        try:
            bdir = DATA / "backups"; bdir.mkdir(exist_ok=True)
            dest = bdir / f"vicx-{time.strftime('%Y%m%d')}.db"
            if dest.exists() and time.time() - dest.stat().st_mtime < 86400:
                return
            src = sqlite3.connect(DATA / "vicx.db", timeout=5)
            dst = sqlite3.connect(dest)
            with dst:
                src.backup(dst)
            dst.close(); src.close()
            os.chmod(dest, 0o600)
            for old in sorted(bdir.glob("vicx-*.db"))[:-7]:
                old.unlink(missing_ok=True)
            log(f"💾 db backup {dest.name} ({dest.stat().st_size} bytes)")
        except Exception as e:
            log(f"❌ db backup failed: {type(e).__name__}: {e}")

    # ---- cycle ---------------------------------------------------------
    def cycle(self):
        self.check_backend()
        self.check_tunnel()
        self.check_standby()
        self.maybe_backup_db()
        self.check_live()
        self.check_watchdog()
        self.check_discord()
        self.check_vicverify()
        self.check_database_and_queues()
        status = {
            "pid": os.getpid(),
            "started_at": self.started,
            "checked_at": time.time(),
            "interval_sec": INTERVAL,
            "fixes_enabled": FIXES,
            "all_ok": all(v["ok"] for v in self.checks.values()),
            "checks": self.checks,
            "actions": self.actions,
        }
        DATA.mkdir(parents=True, exist_ok=True)
        tmp = STATUS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(status, indent=2))
        tmp.replace(STATUS_FILE)
        return status


def main():
    DATA.mkdir(parents=True, exist_ok=True)
    if "--status" in sys.argv:
        print(STATUS_FILE.read_text() if STATUS_FILE.exists()
              else '{"error":"minibot has not run yet"}')
        return
    bot = MiniBot()
    if "--once" in sys.argv:
        print(json.dumps(bot.cycle(), indent=2))
        return
    # single instance via flock held for process life
    lock = (DATA / "minibot.lock").open("w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        log("minibot already running (flock held), exiting")
        return
    (DATA / "minibot.pid").write_text(str(os.getpid()))
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    log(f"🤖 minibot started pid={os.getpid()} interval={INTERVAL}s "
        f"fixes={'on' if FIXES else 'off'}")
    while True:
        try:
            bot.cycle()
        except Exception as e:
            log(f"❌ cycle error: {type(e).__name__}: {e}")
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
