#!/usr/bin/env python3
"""✅ VicVerify — VicX's automated account-verification bot.

Runs inside VicX on every subscription-proof application, plus a
background daemon (tools/vicverify.py, systemd-supervised) that sweeps
any application the instant check missed. Fully automated pipeline:

  1. Account checks — email code verified, Gmail canonical/alias
     duplicates, IP-hash abuse signals, application rate.
  2. Proof image checks — real image format/size, SHA-256 fingerprint
     (same picture reused by a DIFFERENT account = fraud), low-res /
     edited-image signals.
  3. AI vision (features.check_proof_image: OCR rules, then Kilo vision
     strict JSON — platform, channel name, Subscribed/Following state).
  4. Decision engine (server-side thresholds, never the model):
       clearly subscribed to the owner channel -> auto-accept
       clearly not subscribed / wrong channel / reused proof
                                                -> auto-decline (re-apply)
       unsure (blurry/unreadable/channel unclear)
                                                -> ask applicant to send
                                                   a clearer picture again
                                                   (up to 2 resubmits)
       still unsure after resubmits, AI down after one retry, or
       abuse flags                              -> owner manual queue
     Never fake-accepts: anything not clearly proven does not unlock.

Every decision is logged in vicverify_decisions (checks, confidence,
reason, flags — never secrets/codes). Heartbeat/status lives in
data/vicverify-status.json; MiniBot + VicGuard watch it and restart
the daemon via systemd if it dies.
"""
import hashlib
import io
import json
import os
import re
import time
from pathlib import Path

BOT_NAME = "VicVerify"
MAX_RESUBMITS = 2
ROOT = Path(__file__).resolve().parent
DATA = Path(os.environ.get("VICX_DATA_DIR", ROOT / "data"))
STATUS_FILE = DATA / "vicverify-status.json"
LOG_FILE = DATA / "vicverify.log"


def log(msg):
    DATA.mkdir(parents=True, exist_ok=True)
    try:
        if LOG_FILE.exists() and LOG_FILE.stat().st_size > 524288:
            LOG_FILE.replace(DATA / "vicverify.log.1")
        with LOG_FILE.open("a") as f:
            f.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S%z')} {msg}\n")
    except Exception:
        pass


# ---------- schema ----------
def ensure_schema(c):
    """Idempotent: decision log table + application tracking columns."""
    c.execute("""CREATE TABLE IF NOT EXISTS vicverify_decisions(
      id INTEGER PRIMARY KEY, application_id INTEGER, user_id INTEGER,
      username TEXT, bot TEXT DEFAULT 'VicVerify', decision TEXT,
      confidence REAL, reason TEXT, checks_json TEXT, flags_json TEXT,
      resubmit_count INTEGER DEFAULT 0, created_at REAL)""")
    cols = [r[1] for r in c.execute("PRAGMA table_info(applications)")]
    for col, typ in (("proof_hash", "TEXT"),
                     ("verify_state", "TEXT"),
                     ("verify_resubmits", "INTEGER DEFAULT 0"),
                     ("verify_checked_at", "REAL")):
        if col not in cols:
            c.execute(f"ALTER TABLE applications ADD COLUMN {col} {typ}")


def canon_email(email):
    """Same Gmail canonicalisation as app.canon_email (dots/+tags)."""
    e = (email or "").strip().lower()
    local, sep, domain = e.partition("@")
    if sep and domain in ("gmail.com", "googlemail.com"):
        local = local.split("+")[0].replace(".", "")
        if local:
            return f"{local}@gmail.com"
    return e


def _get(row, key, default=None):
    try:
        return row[key] if key in row.keys() else default
    except Exception:
        return default


# ---------- 2. proof image checks ----------
def inspect_image(raw):
    """Format/size/fingerprint + edited/low-res signals. Never raises.
    Flags are signals for the decision engine, not proof by themselves
    (except invalid format, which the upload endpoint already rejects)."""
    raw = raw or b""
    fmt = ("png" if raw[:4] == b"\x89PNG" else
           "jpeg" if raw[:2] == b"\xff\xd8" else
           "webp" if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP" else None)
    info = {"format": fmt, "bytes": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest() if raw else None,
            "width": None, "height": None, "flags": []}
    if not raw:
        info["flags"].append("proof_missing")
        return info
    if not fmt:
        info["flags"].append("not_a_real_image")
    if len(raw) < 8000:
        info["flags"].append("tiny_file")
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(raw))
        im.load()
        info["width"], info["height"] = im.size
        if im.size[0] < 300 or im.size[1] < 300:
            info["flags"].append("low_resolution")
        ratio = im.size[0] / max(1, im.size[1])
        if ratio > 3.2 or ratio < 0.22:
            info["flags"].append("odd_aspect_ratio")
        # editor fingerprints: PNG text chunks / JPEG EXIF Software tag
        meta = " ".join(str(v) for v in (getattr(im, "text", {}) or {}).values())
        try:
            exif = im.getexif() or {}
            meta += " " + " ".join(str(exif.get(k, "")) for k in (305, 270, 315))
        except Exception:
            pass
        if re.search(r"photoshop|gimp|picsart|snapseed|canva|pixlr|paint\.net",
                     meta, re.I):
            info["flags"].append("edited_image_metadata")
    except Exception:
        if fmt:
            info["flags"].append("image_unreadable")
    return info


# ---------- 1. account checks ----------
def account_checks(c, usr, app_row, proof_hash=None, now=None):
    """Abuse/fraud signals from the DB. Returns (checks, flags).
    Hard flags block auto-accept; reused-proof is a decline."""
    now = now or time.time()
    checks, flags = {}, []
    checks["email_code_verified"] = bool(
        _get(usr, "email_code_verified_at")
        or _get(usr, "status") in ("verified", "pending", "rejected", "approved"))
    if not checks["email_code_verified"]:
        flags.append("email_code_not_verified")
    checks["banned_or_timed_out"] = bool(
        _get(usr, "banned")
        or ((_get(usr, "timeout_until") or 0) > now))
    if checks["banned_or_timed_out"]:
        flags.append("account_blocked")
    # Gmail alias duplicate: another account with the same canonical inbox
    target = canon_email(_get(usr, "email") or _get(app_row, "email") or "")
    dup = 0
    for row in c.execute("SELECT id,email FROM users WHERE id<>?", (usr["id"],)):
        if canon_email(row["email"]) == target and target:
            dup += 1
    checks["gmail_alias_duplicates"] = dup
    if dup:
        flags.append("gmail_alias_duplicate")
    # IP-hash abuse: many accounts / applications from one connection
    ip_hash = _get(usr, "ip_hash")
    same_ip_users = 0
    if ip_hash:
        same_ip_users = c.execute(
            "SELECT COUNT(*) n FROM users WHERE ip_hash=? AND is_owner=0",
            (ip_hash,)).fetchone()["n"]
    checks["same_ip_accounts"] = same_ip_users
    if same_ip_users >= 8:
        flags.append("many_accounts_same_ip")
    recent_apps = c.execute(
        "SELECT COUNT(*) n FROM applications WHERE user_id=? AND created_at>?",
        (usr["id"], now - 86400)).fetchone()["n"]
    checks["applications_24h"] = recent_apps
    if recent_apps >= 6:
        flags.append("many_applications_24h")
    # proof fingerprint reuse
    reused_by_other = reused_by_self = 0
    if proof_hash:
        rows = c.execute(
            "SELECT user_id,COUNT(*) n FROM applications "
            "WHERE proof_hash=? AND id<>? GROUP BY user_id",
            (proof_hash, app_row["id"])).fetchall()
        for r in rows:
            if r["user_id"] == usr["id"]:
                reused_by_self += r["n"]
            else:
                reused_by_other += r["n"]
    checks["proof_reused_by_other_account"] = reused_by_other
    checks["proof_resubmitted_same_picture"] = reused_by_self
    if reused_by_other:
        flags.append("proof_reused_by_other_account")
    if reused_by_self:
        flags.append("same_picture_sent_again")
    return checks, flags


# ---------- 4. decision engine ----------
def decide(proof, checks, flags, image, resubmit_count=0,
           max_resubmits=MAX_RESUBMITS):
    """Combine AI/OCR proof result + account/image signals into one
    decision: accept | decline | resubmit | manual. Server-side only."""
    proof = proof or {}
    decision = proof.get("decision") or "uncertain"
    conf = float(proof.get("confidence") or 0)
    reason = str(proof.get("reason") or "")[:300]
    method = str(proof.get("method") or "none")
    flags = list(flags or []) + [f for f in (image or {}).get("flags", [])
                                if f not in (flags or [])]
    out = {"bot": BOT_NAME, "confidence": conf, "method": method,
           "platform": proof.get("platform") or "",
           "channel_seen": proof.get("channel_seen") or "",
           "flags": flags, "resubmit_count": int(resubmit_count or 0)}

    if "proof_reused_by_other_account" in flags:
        return {**out, "decision": "decline", "confidence": 0.99,
                "reason": "this exact subscription picture was already used "
                          "by another account — send your own screenshot"}
    if "account_blocked" in flags:
        return {**out, "decision": "manual",
                "reason": "account is banned/timed out — owner decides"}
    if "email_code_not_verified" in flags:
        return {**out, "decision": "manual",
                "reason": "email code not verified yet — owner decides"}
    if decision == "accept":
        hard = [f for f in flags if f in ("gmail_alias_duplicate",
                                          "many_accounts_same_ip",
                                          "many_applications_24h",
                                          "edited_image_metadata")]
        if hard:
            return {**out, "decision": "manual",
                    "reason": f"AI saw a subscription ({reason}) but abuse "
                              f"flags need the owner: {', '.join(hard)}"}
        return {**out, "decision": "accept", "reason": reason}
    if decision == "decline":
        return {**out, "decision": "decline", "reason": reason}
    # unsure from here
    if method == "none":
        # AI/OCR unavailable even after the caller's one retry
        return {**out, "decision": "manual",
                "reason": "AI check unavailable — owner reviews manually"}
    if int(resubmit_count or 0) < int(max_resubmits):
        clearer = ("send a different, clearer screenshot — that exact "
                   "picture was already sent" if "same_picture_sent_again" in flags
                   else "upload a clearer screenshot showing the channel "
                        "name and Subscribed/Following")
        return {**out, "decision": "resubmit",
                "reason": f"not sure yet ({reason}) — {clearer}"}
    return {**out, "decision": "manual",
            "reason": f"still unsure after {max_resubmits} resubmits "
                      f"({reason}) — owner reviews manually"}


def user_message(result):
    """Clear applicant-facing message. No codes/proof details leak."""
    d = result.get("decision")
    left = MAX_RESUBMITS - int(result.get("resubmit_count") or 0)
    if d == "accept":
        return ("VicVerify checked your subscription ✅ You're in — log in now!")
    if d == "decline":
        return ("VicVerify could not accept that picture ❌ Subscribe/follow "
                "first, then upload a new screenshot showing the channel "
                "name and Subscribed/Following.")
    if d == "resubmit":
        return ("VicVerify is not sure about that picture yet 🤔 Please send "
                "it again — a clearer screenshot showing the channel name "
                f"and Subscribed/Following. ({left} "
                f"{'try' if left == 1 else 'tries'} left before the owner "
                "checks it personally.)")
    return ("Application sent! VicVerify sent it to the owner for a "
            "personal check — login unlocks after approval.")


# ---------- decision log + status ----------
def record_decision(c, app_row, result, checks, image):
    ensure_schema(c)
    safe_checks = {k: v for k, v in (checks or {}).items()
                   if isinstance(v, (bool, int, float, str))}
    safe_image = {k: (image or {}).get(k)
                  for k in ("format", "bytes", "width", "height")}
    c.execute(
        "INSERT INTO vicverify_decisions(application_id,user_id,username,bot,"
        "decision,confidence,reason,checks_json,flags_json,resubmit_count,"
        "created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (app_row["id"], app_row["user_id"], _get(app_row, "username"),
         BOT_NAME, result.get("decision"), result.get("confidence"),
         str(result.get("reason") or "")[:300],
         json.dumps({"account": safe_checks, "image": safe_image,
                     "method": result.get("method"),
                     "platform": result.get("platform"),
                     "channel_seen": result.get("channel_seen")}),
         json.dumps(result.get("flags") or []),
         int(result.get("resubmit_count") or 0), time.time()))


def write_status(extra=None):
    DATA.mkdir(parents=True, exist_ok=True)
    status = {"bot": BOT_NAME, "pid": os.getpid(),
              "checked_at": time.time(), "all_ok": True}
    if extra:
        status.update(extra)
    try:
        tmp = STATUS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(status, indent=2))
        tmp.replace(STATUS_FILE)
    except Exception:
        pass
    return status


def read_status(now=None):
    now = now or time.time()
    try:
        st = json.loads(STATUS_FILE.read_text())
        age = now - float(st.get("checked_at") or 0)
        return {"running": age < 180, "age_sec": int(age),
                "checked_at": st.get("checked_at"),
                "all_ok": bool(st.get("all_ok")),
                "last_decision": st.get("last_decision"),
                "pending_queued": st.get("pending_queued")}
    except Exception:
        return {"running": False, "age_sec": None, "all_ok": False}


def summary(c, now=None):
    """Admin card data: heartbeat, counts, recent decisions."""
    ensure_schema(c)
    now = now or time.time()
    counts = {r["decision"]: r["n"] for r in c.execute(
        "SELECT decision,COUNT(*) n FROM vicverify_decisions GROUP BY decision")}
    recent = [dict(r) for r in c.execute(
        "SELECT id,application_id,username,decision,confidence,reason,"
        "flags_json,resubmit_count,created_at FROM vicverify_decisions "
        "ORDER BY id DESC LIMIT 10")]
    for r in recent:
        try:
            r["flags"] = json.loads(r.pop("flags_json") or "[]")
        except Exception:
            r["flags"] = []
    def n(sql, args=()):
        return c.execute(sql, args).fetchone()["n"]
    return {
        "bot": BOT_NAME,
        **read_status(now),
        "auto_accepted": counts.get("accept", 0),
        "auto_declined": counts.get("decline", 0),
        "asked_resubmit": counts.get("resubmit", 0),
        "sent_to_owner": counts.get("manual", 0),
        "waiting_resubmit": n(
            "SELECT COUNT(*) n FROM applications WHERE status='resubmit'"),
        "waiting_owner": n(
            "SELECT COUNT(*) n FROM applications WHERE status='pending' "
            "AND verify_state='manual'"),
        "queued": n(
            "SELECT COUNT(*) n FROM applications WHERE status='pending' "
            "AND (verify_state IS NULL OR verify_state='queued')"),
        "recent": recent,
        "max_resubmits": MAX_RESUBMITS,
    }
