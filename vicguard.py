#!/usr/bin/env python3
"""🛡️ VicGuard — VicX security / integrity mini-bot.

Periodic checker (daemon: tools/vicguard.py, started by the watchdog)
that makes sure everything is secure, in place and connected properly:

  secrets_perms    data/secrets.json + .salt are owner-only (0600)
  data_not_in_git  .gitignore covers data/secrets; no data/secrets files
                   inside the deployable frontend folders
  admin_guarded    /api/admin/* refuses unauthenticated requests (live probe)
  rate_limits      login lockout + rate limiter + daily video limit in code
  connected        backend / tunnel / live site / watchdog / mini-bot /
                   VicMod Discord bot all reachable or running
  database         SQLite quick_check + core tables present
  configured       work.ink / Resend-or-SMTP / Google / Kilo / Open Cloud /
                   ngrok — BOOLEANS ONLY, values never read into output
  files            app modules, frontend copies in sync, vendor assets,
                   engine folders present

Safe auto-fixes only: chmod 0600 on secret files, restart a dead
backend / watchdog / mini-bot / Discord bot (with cooldowns). Anything
else is reported, never "fixed" destructively.

Kilo review: each cycle the REDACTED status (check names, ok booleans,
short details, configured booleans — never a secret value, email, code
or path with credentials) is sent through the Kilo free-model fallback
chain (features._kilo_call) for a short risk/action summary. If Kilo is
busy/off, a deterministic local summary is used instead. The summary is
scrubbed for secret-looking tokens before it is stored.

State: data/vicguard-status.json (Admin analytics card reads it),
log:   data/vicguard.log (rotated ~512KB). No secret values in either.

Env: VICX_DATA_DIR, VICX_BACKEND_URL, VICX_LIVE_URL,
     VICGUARD_INTERVAL (daemon, default 900), VICGUARD_KILO=0 (no Kilo),
     VICGUARD_DISABLE_FIXES=1 (check + report only),
     VICGUARD_DISCORD_DIR.
"""
import contextlib
import json
import os
import re
import sqlite3
import stat
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = Path(os.environ.get("VICX_DATA_DIR", ROOT / "data"))
BACKEND_URL = os.environ.get("VICX_BACKEND_URL", "http://127.0.0.1:8765")
LIVE_URL = os.environ.get("VICX_LIVE_URL", "https://vicx-pi.vercel.app")
DISCORD_DIR = Path(os.environ.get(
    "VICGUARD_DISCORD_DIR", Path.home() / "workspace/vicx-discord-bot"))
FIXES = os.environ.get("VICGUARD_DISABLE_FIXES") != "1"
NGROK_HDR = {"ngrok-skip-browser-warning": "true"}
STATUS_FILE = DATA / "vicguard-status.json"
LOG_FILE = DATA / "vicguard.log"
RESTART_COOLDOWN = 600

_SECRETISH = re.compile(r"\b[A-Za-z0-9_\-]{32,}\b")


def scrub(text):
    """Remove anything secret-looking from text before storage/display."""
    return _SECRETISH.sub("…", str(text or ""))[:1200]


def log(msg):
    DATA.mkdir(parents=True, exist_ok=True)
    line = f"{time.strftime('%Y-%m-%dT%H:%M:%S%z')} 🛡️ {scrub(msg)}\n"
    try:
        if LOG_FILE.exists() and LOG_FILE.stat().st_size > 524288:
            LOG_FILE.replace(DATA / "vicguard.log.1")
        with LOG_FILE.open("a") as f:
            f.write(line)
    except Exception:
        pass


def _http(url, timeout=8):
    """(status, body-prefix) or (None, '') — never raises. Uses
    features' opener (proxy-aware in this VM) with one retry on
    transient disconnects so a flaky egress proxy is not a false alarm."""
    for attempt in (1, 2):
        try:
            req = urllib.request.Request(url, headers=NGROK_HDR)
            try:
                import features
                opener = features._open
            except Exception:
                opener = urllib.request.urlopen
            with opener(req, timeout=timeout) as r:
                return r.status, r.read(65536).decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            try:
                return e.code, e.read(4096).decode("utf-8", "replace")
            except Exception:
                return e.code, ""
        except Exception:
            if attempt == 2:
                return None, ""
            time.sleep(1)


def _proc_alive(pattern):
    try:
        return subprocess.run(["pgrep", "-f", pattern],
                              capture_output=True, timeout=5).returncode == 0
    except Exception:
        return False


class VicGuard:
    def __init__(self, kilo=True):
        self.started = time.time()
        self.kilo = kilo and os.environ.get("VICGUARD_KILO", "1") != "0"
        self.checks = {}       # name -> {ok, severity, detail}
        self.actions = []      # last 20 {at, action, detail}
        self.last_fix = {}

    # ---- bookkeeping -------------------------------------------------
    def record(self, name, ok, detail="", severity="high"):
        self.checks[name] = {"ok": bool(ok), "severity": severity,
                             "detail": scrub(detail)[:300]}
        return ok

    def act(self, name, detail, fn):
        now = time.time()
        if not FIXES:
            log(f"(fixes disabled) would fix {name}: {detail}")
            return False
        if now - self.last_fix.get(name, 0) < RESTART_COOLDOWN:
            return False
        self.last_fix[name] = now
        try:
            fn()
            log(f"🔧 fix {name}: {detail}")
            self.actions.append({"at": now, "action": name,
                                 "detail": scrub(detail)[:200]})
            self.actions = self.actions[-20:]
            return True
        except Exception as e:
            log(f"❌ fix {name} failed: {type(e).__name__}")
            return False

    def _spawn(self, cmd, cwd, logname, logdir=None):
        out = ((logdir or DATA) / logname).open("ab")
        subprocess.Popen(cmd, cwd=str(cwd), stdout=out, stderr=out,
                         start_new_session=True)

    # ---- checks --------------------------------------------------------
    def check_secrets_perms(self):
        bad = []
        for name in ("secrets.json", ".salt"):
            p = DATA / name
            if not p.exists():
                continue
            mode = stat.S_IMODE(p.stat().st_mode)
            if mode & 0o077:
                bad.append(name)
                self.act(f"chmod_{name}", f"{name} was {oct(mode)}, set 0600",
                         lambda p=p: os.chmod(p, 0o600))
        # re-check after fix attempt
        still = [n for n in bad
                 if stat.S_IMODE((DATA / n).stat().st_mode) & 0o077]
        self.record("secrets_perms", not still,
                    "owner-only (0600)" if not bad else
                    ("fixed perms: " + ",".join(bad) if not still
                     else "STILL world/group readable: " + ",".join(still)))

    def check_data_not_in_git(self):
        problems = []
        gi = ROOT / ".gitignore"
        text = gi.read_text() if gi.exists() else ""
        for needle in ("data/", "secrets.json"):
            if needle not in text:
                problems.append(f".gitignore missing {needle}")
        # nothing secret/data-shaped inside deployable folders
        for folder in (ROOT / "deploy-vercel", ROOT / "public"):
            if not folder.exists():
                continue
            for p in folder.rglob("*"):
                if p.is_file() and p.name in ("secrets.json", "vicx.db",
                                              ".salt", "ADMIN.txt"):
                    problems.append(f"{folder.name}/{p.name} must not deploy")
        self.record("data_not_in_git", not problems,
                    "; ".join(problems) or
                    "data/ + secrets ignored, deploy folders clean")

    def check_admin_guarded(self):
        codes = {}
        for path in ("/api/admin/analytics", "/api/admin/secrets",
                     "/api/admin/users"):
            code, _ = _http(BACKEND_URL + path)
            codes[path.rsplit("/", 1)[-1]] = code
        if all(c is None for c in codes.values()):
            self.record("admin_guarded", False,
                        "backend unreachable, cannot probe admin guard",
                        severity="medium")
            return
        leaked = [k for k, c in codes.items() if c == 200]
        self.record("admin_guarded", not leaked,
                    "unauthenticated admin probes denied " +
                    str(codes) if not leaked else
                    "ADMIN ENDPOINT OPEN WITHOUT LOGIN: " + ",".join(leaked),
                    severity="critical")

    def check_rate_limits(self):
        try:
            src = (ROOT / "app.py").read_text()
        except Exception:
            src = ""
        need = {"login_lockout": "def login_locked" in src,
                "rate_limiter": "def rate_ok" in src,
                "daily_video_limit": "DAILY_VIDEO_LIMIT" in src,
                "password_hashing": "pbkdf2_hmac" in src}
        missing = [k for k, v in need.items() if not v]
        self.record("rate_limits", not missing,
                    "login lockout, rate limiter, 5/day limit, PBKDF2 present"
                    if not missing else "missing in code: " + ",".join(missing))

    def check_connected(self):
        code, body = _http(BACKEND_URL + "/api/health")
        backend = code == 200 and '"ok": true' in body
        tunnel_url = ""
        try:
            tunnel_url = (DATA / "tunnel-url.txt").read_text().strip()
        except Exception:
            pass
        tcode, tbody = _http(tunnel_url + "/api/health") if tunnel_url \
            else (None, "")
        tunnel = tcode == 200 and '"ok": true' in tbody
        lcode, lbody = _http(LIVE_URL + "/api/health")
        live = lcode == 200 and '"ok": true' in lbody
        # pid-file for watchdog (pgrep also matches orphan subshells);
        # anchored discord pattern ("bot.py" matches minibot.py itself)
        try:
            _wpid = int((DATA / "watchdog.pid").read_text().strip())
            watchdog = b"watchdog.sh" in Path(
                f"/proc/{_wpid}/cmdline").read_bytes()
        except Exception:
            watchdog = False
        minibot = _proc_alive("tools/minibot.py")
        vicverify = _proc_alive("tools/vicverify.py")
        discord = (not DISCORD_DIR.exists()) or _proc_alive(
            r"python.* -u bot\.py$") or _proc_alive(r"bash run_bot\.sh$")
        parts = {"backend": backend, "tunnel": tunnel, "live": live,
                 "watchdog": watchdog, "minibot": minibot,
                 "vicverify": vicverify, "discord_bot": discord}
        down = [k for k, v in parts.items() if not v]
        self.record("connected", not down,
                    "all connected: " + ",".join(parts) if not down
                    else "down: " + ",".join(down), severity="high")
        # safe restarts (mini-bot/watchdog usually beat us to it)
        if not backend:
            def restart_backend():
                subprocess.run(["pkill", "-f", "python3 app.py"],
                               capture_output=True)
                time.sleep(1)
                self._spawn(["bash", "tools/run_backend.sh"], ROOT,
                            "server.log")
            self.act("restart_backend", "backend health failing",
                     restart_backend)
        if not watchdog:
            self.act("restart_watchdog", "watchdog process down",
                     lambda: self._spawn(["bash", "tools/watchdog.sh"],
                                         ROOT, "watchdog.log"))
        if not minibot:
            self.act("restart_minibot", "mini-bot process down",
                     lambda: self._spawn(
                         ["python3", "tools/minibot.py"], ROOT,
                         "minibot.log"))
        if not vicverify:
            self.act("restart_vicverify", "VicVerify daemon down",
                     lambda: subprocess.run(
                         ["systemctl", "start", "vicx-vicverify.service"],
                         capture_output=True, timeout=60))
        if DISCORD_DIR.exists() and not discord:
            self.act("restart_discord", "VicMod bot process down",
                     lambda: self._spawn(["bash", "run_bot.sh"],
                                         DISCORD_DIR, "bot.log",
                                         logdir=DISCORD_DIR))
        return parts

    def check_database(self):
        try:
            c = sqlite3.connect(DATA / "vicx.db", timeout=5)
            qc = c.execute("PRAGMA quick_check").fetchone()[0]
            tables = {r[0] for r in c.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
            c.close()
            need = {"users", "chats", "messages", "render_jobs",
                    "verification_outbox", "sessions"}
            missing = sorted(need - tables)
            self.record("database", qc == "ok" and not missing,
                        f"quick_check={qc}" +
                        (f", missing tables {missing}" if missing else
                         ", core tables present"),
                        severity="critical")
        except Exception as e:
            self.record("database", False,
                        f"unreadable: {type(e).__name__}",
                        severity="critical")

    def check_configured(self):
        """Booleans only — values are never copied into status/log/Kilo."""
        cfg = {}
        try:
            import features
            cfg = features.load_secrets()
        except Exception:
            pass
        conf = {
            "workink": bool(cfg.get("workink_link_url")),
            "mail_resend_or_smtp": bool(
                cfg.get("resend_api_key") or
                (cfg.get("smtp_host") and cfg.get("smtp_user")
                 and cfg.get("smtp_password"))),
            "google_signin": bool(cfg.get("google_client_id")),
            "kilo_key": bool(cfg.get("kilo_api_key")),
            "open_cloud": bool(cfg.get("roblox_open_cloud_api_key")),
            "ngrok_stable": bool(cfg.get("ngrok_authtoken")),
        }
        missing = [k for k, v in conf.items() if not v]
        # missing optional config is a warning, not a security failure
        self.record("configured", True,
                    "configured: " + ",".join(k for k, v in conf.items() if v)
                    + ("; not set: " + ",".join(missing) if missing else ""),
                    severity="info")
        return conf

    def check_files(self):
        problems = []
        for rel in ("app.py", "features.py", "vicbots.py", "vicguard.py",
                    "vicverify.py", "colab_render.py", "ai_skill.md",
                    "tools/minibot.py", "tools/vicverify.py",
                    "tools/watchdog.sh",
                    "deploy-vercel/index.html", "public/index.html",
                    "deploy-vercel/vercel.json"):
            if not (ROOT / rel).exists():
                problems.append(f"missing {rel}")
        try:
            a = (ROOT / "deploy-vercel/index.html").read_bytes()
            b = (ROOT / "public/index.html").read_bytes()
            if a != b:
                problems.append("frontend copies differ (deploy vs public)")
        except Exception:
            pass
        for env, default in (("VICX_VIC_ENGINE", "workspace/vic-engine"),):
            p = Path(os.environ.get(env, Path.home() / default))
            if not p.exists():
                problems.append(f"engine folder missing: {p.name}")
        self.record("files", not problems,
                    "; ".join(problems) or
                    "modules, synced frontends, engine folders present",
                    severity="medium")

    # ---- Kilo review (redacted) -----------------------------------------
    def redacted_status(self, configured):
        """The ONLY shape sent to Kilo / stored: names, booleans, counts.
        No secret values, emails, codes, tokens or credential paths."""
        return {
            "service": "VicX",
            "checks": {k: {"ok": v["ok"], "severity": v["severity"],
                           "detail": v["detail"]}
                       for k, v in self.checks.items()},
            "configured_booleans": configured,
            "auto_fixes_applied": [a["action"] for a in self.actions[-5:]],
        }

    def kilo_summary(self, redacted):
        failed = [k for k, v in self.checks.items() if not v["ok"]]
        local = ("✅ VicGuard: everything secure and connected."
                 if not failed else
                 "⚠️ VicGuard found problems: " + ", ".join(failed) +
                 ". Safe auto-fixes were applied where possible; "
                 "check the Admin card.")
        if not self.kilo:
            return local, "local (kilo disabled)"
        try:
            import features
            msgs = [
                {"role": "system", "content":
                 "You are VicGuard, the security mini-bot for VicX. Review "
                 "this redacted status JSON (booleans only, no secrets). "
                 "Reply in max 90 words: overall verdict first, then the "
                 "top risks and the exact action for each. If all ok, say "
                 "so briefly. Never invent values not in the JSON."},
                {"role": "user", "content": json.dumps(redacted)}]
            # features prints [kilo] status lines to stdout; keep
            # --once JSON clean by sending them to stderr
            with contextlib.redirect_stdout(sys.stderr):
                data, model = features._kilo_call(
                    msgs, max_tokens=350, temperature=0.2, deadline_sec=45,
                    per_attempt_timeout=20, purpose="vicguard")
            text = scrub(features._kilo_content(data))
            if text:
                return text, model
        except Exception as e:
            log(f"kilo review unavailable ({type(e).__name__}), local summary")
        return local, "local fallback"

    # ---- cycle -----------------------------------------------------------
    def cycle(self):
        self.check_secrets_perms()
        self.check_data_not_in_git()
        self.check_admin_guarded()
        self.check_rate_limits()
        self.check_connected()
        self.check_database()
        configured = self.check_configured()
        self.check_files()
        redacted = self.redacted_status(configured)
        summary, model = self.kilo_summary(redacted)
        failed = [k for k, v in self.checks.items() if not v["ok"]]
        status = {
            "pid": os.getpid(),
            "started_at": self.started,
            "checked_at": time.time(),
            "fixes_enabled": FIXES,
            "all_ok": not failed,
            "failed": failed,
            "checks": self.checks,
            "configured": configured,
            "actions": self.actions,
            "summary": summary,
            "summary_model": model,
        }
        DATA.mkdir(parents=True, exist_ok=True)
        tmp = STATUS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(status, indent=2))
        tmp.replace(STATUS_FILE)
        log(("✅ all ok — " if not failed else
             f"⚠️ failed {failed} — ") + summary[:200])
        return status


if __name__ == "__main__":
    print(json.dumps(VicGuard().cycle(), indent=2))
