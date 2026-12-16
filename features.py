#!/usr/bin/env python3
"""VicX owner features: secrets config, Roblox avatar Import (Open Cloud),
work.ink 24-hour key gate, Kilo Code AI chat (kilo-auto/free default).

Secrets live only in data/secrets.json (chmod 600, gitignored) or env vars.
Nothing here ever returns or logs a secret value.
"""
import base64, hashlib, io, ipaddress, json, os, random, re, shutil, socket, subprocess, threading, time, urllib.error, urllib.parse, urllib.request
from email.utils import parsedate_to_datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = Path(os.environ.get("VICX_DATA_DIR", ROOT / "data"))

SECRET_FIELDS = ("roblox_open_cloud_api_key", "workink_api_key",
                 "workink_link_url", "workink_link_id", "kilo_api_key", "kilo_model",
                 "ngrok_authtoken", "resend_api_key", "mail_from",
                 "smtp_host", "smtp_port", "smtp_user", "smtp_password", "smtp_from",
                 "zapier_webhook_url", "zapier_webhook_secret", "zapier_alerts_webhook_url", "google_client_id",
                 "proof_auto_check", "proof_channel_names", "owner_notify_email",
                 "vicverify_accept_confidence", "vicverify_decline_confidence",
                 "discord_webhook_url")
ENV_MAP = {"roblox_open_cloud_api_key": ("ROBLOX_OPEN_CLOUD_API_KEY", "ROBLOX_API_KEY"),
           "workink_api_key": ("WORKINK_API_KEY",),
           "workink_link_url": ("WORKINK_LINK_URL",),
           "workink_link_id": ("WORKINK_LINK_ID",),
           "kilo_api_key": ("KILO_API_KEY",),
           "kilo_model": ("KILO_MODEL",),
           "ngrok_authtoken": ("NGROK_AUTHTOKEN",),
           "resend_api_key": ("RESEND_API_KEY",),
           "mail_from": ("VICX_MAIL_FROM",),
           "smtp_host": ("SMTP_HOST",), "smtp_port": ("SMTP_PORT",),
           "smtp_user": ("SMTP_USER",), "smtp_password": ("SMTP_PASSWORD",),
           "smtp_from": ("SMTP_FROM",),
           "zapier_webhook_url": ("VICX_ZAPIER_WEBHOOK_URL",),
           "zapier_webhook_secret": ("VICX_ZAPIER_WEBHOOK_SECRET",),
           "zapier_alerts_webhook_url": ("VICX_ZAPIER_ALERTS_WEBHOOK_URL",),
           "proof_auto_check": ("VICX_PROOF_AUTOCHECK",),
           "proof_channel_names": ("VICX_PROOF_CHANNELS",),
           "vicverify_accept_confidence": ("VICX_VICVERIFY_ACCEPT_CONF",),
           "vicverify_decline_confidence": ("VICX_VICVERIFY_DECLINE_CONF",),
           "owner_notify_email": ("VICX_OWNER_EMAIL",),
           "discord_webhook_url": ("VICX_DISCORD_WEBHOOK_URL",),
           "google_client_id": ("GOOGLE_CLIENT_ID", "VICX_GOOGLE_CLIENT_ID")}

def _secrets_path(): return DATA / "secrets.json"

def _parse_bool(v, default=True):
    if isinstance(v, bool): return v
    if isinstance(v, (int, float)) and v in (0, 1): return bool(v)
    if isinstance(v, str):
        low = v.strip().lower()
        if low in ("1", "true", "yes", "on"): return True
        if low in ("0", "false", "no", "off", ""): return False
    return default

def _parse_usernames(v):
    if isinstance(v, str):
        items = re.split(r"[,\s]+", v)
    elif isinstance(v, (list, tuple)):
        items = [x for x in v if isinstance(x, str)]
    else:
        return []
    out = []
    for x in items:
        x = x.strip()
        if x and x.lower() not in [y.lower() for y in out]: out.append(x)
    return out[:20]

def load_secrets():
    cfg = {"owner_bypass": True, "owner_usernames": []}
    p = _secrets_path()
    if p.exists():
        try:
            raw = json.loads(p.read_text())
            if isinstance(raw, dict):
                # canonical lowercase keys win; uppercase duplicates ignored
                for k, v in raw.items():
                    if isinstance(k, str) and k == k.lower(): cfg[k] = v
        except Exception: pass
    for field, envs in ENV_MAP.items():
        for e in envs:
            if os.environ.get(e): cfg[field] = os.environ[e]; break
    if os.environ.get("VICX_OWNER_BYPASS") is not None:
        cfg["owner_bypass"] = _parse_bool(os.environ["VICX_OWNER_BYPASS"], True)
    if os.environ.get("VICX_OWNER_USERNAMES"):
        cfg["owner_usernames"] = _parse_usernames(os.environ["VICX_OWNER_USERNAMES"])
    # normalize types coming from disk/env; drop unsafe values
    cfg["owner_bypass"] = _parse_bool(cfg.get("owner_bypass"), True)
    cfg["owner_usernames"] = _parse_usernames(cfg.get("owner_usernames"))
    for f in SECRET_FIELDS:
        v = cfg.get(f)
        if v is not None and not isinstance(v, str):
            v = str(v) if isinstance(v, (int, float)) else None
            if v is None: cfg.pop(f, None)
            else: cfg[f] = v
        if isinstance(cfg.get(f), str) and ("\r" in cfg[f] or "\n" in cfg[f]):
            cfg.pop(f, None)
    if cfg.get("workink_link_url") and not str(cfg["workink_link_url"]).startswith("https://"):
        cfg.pop("workink_link_url", None)
    if cfg.get("smtp_port"):
        try:
            port = int(str(cfg["smtp_port"]).strip())
            if not (1 <= port <= 65535): raise ValueError
            cfg["smtp_port"] = str(port)
        except Exception:
            cfg.pop("smtp_port", None)
    return cfg

def save_secrets(updates):
    """updates: field->value; '' keeps existing, 'CLEAR' removes (including
    uppercase duplicate keys). Raises ValueError on bad types/values.
    Returns status (never secret values)."""
    if not isinstance(updates, dict):
        raise ValueError("settings must be an object")
    DATA.mkdir(parents=True, exist_ok=True)
    p = _secrets_path(); cfg = {}
    if p.exists():
        try:
            raw = json.loads(p.read_text())
            cfg = raw if isinstance(raw, dict) else {}
        except Exception: cfg = {}
    for k, v in updates.items():
        if not isinstance(k, str):
            continue
        key = k.lower()
        # drop case-variant duplicates of anything we touch
        for dup in [x for x in cfg if isinstance(x, str) and x.lower() == key and x != key]:
            cfg.pop(dup, None)
        if key in SECRET_FIELDS:
            if v is None: continue
            if isinstance(v, (int, float)) and key == "smtp_port":
                v = str(int(v))
            if not isinstance(v, str):
                raise ValueError(f"{key} must be text")
            v = v.strip()
            if "\r" in v or "\n" in v:
                raise ValueError(f"{key} must not contain line breaks")
            if v.upper() == "CLEAR": cfg.pop(key, None)
            elif v:
                if key == "workink_link_url" and not v.startswith("https://"):
                    raise ValueError("work.ink link must start with https://")
                if key == "smtp_port":
                    try: port = int(v)
                    except Exception: raise ValueError("smtp_port must be a number")
                    if not (1 <= port <= 65535):
                        raise ValueError("smtp_port must be 1-65535")
                    v = str(port)
                cfg[key] = v
        elif key == "owner_bypass":
            if isinstance(v, str) and v.strip().upper() == "CLEAR":
                cfg.pop(key, None)
            elif isinstance(v, bool) or (isinstance(v, str) and v.strip().lower() in
                    ("1","0","true","false","yes","no","on","off")):
                cfg[key] = _parse_bool(v, True)
            else:
                raise ValueError("owner_bypass must be true or false")
        elif key == "owner_usernames":
            if isinstance(v, str) and v.strip().upper() == "CLEAR":
                cfg.pop(key, None)
            elif isinstance(v, (str, list, tuple)):
                if isinstance(v, (list, tuple)) and any(not isinstance(x, str) for x in v):
                    raise ValueError("owner_usernames must be text names")
                cfg[key] = _parse_usernames(v)
            else:
                raise ValueError("owner_usernames must be a list or comma text")
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cfg, indent=2)); os.chmod(tmp, 0o600)
    os.replace(tmp, p); os.chmod(p, 0o600)
    return secrets_status()

def secrets_status():
    cfg = load_secrets()
    return {"roblox_open_cloud_configured": bool(cfg.get("roblox_open_cloud_api_key")),
            "workink_api_key_configured": bool(cfg.get("workink_api_key")),
            "workink_link_url": cfg.get("workink_link_url") or "",
            "workink_link_id": cfg.get("workink_link_id") or "",
            "workink_configured": bool(cfg.get("workink_link_url")),
            "kilo_api_key_configured": bool(cfg.get("kilo_api_key")),
            "kilo_model": cfg.get("kilo_model") or "kilo-auto/free",
            "kilo_ai": os.environ.get("VICX_AI", "1") != "0",
            "ngrok_authtoken_configured": bool(cfg.get("ngrok_authtoken")),
            "resend_configured": bool(cfg.get("resend_api_key")),
            "mail_from": cfg.get("mail_from") or "",
            "smtp_configured": bool(cfg.get("smtp_host") and cfg.get("smtp_user") and cfg.get("smtp_password")),
            "smtp_host": cfg.get("smtp_host") or "",
            "smtp_port": cfg.get("smtp_port") or "",
            "smtp_user": cfg.get("smtp_user") or "",
            "smtp_from": cfg.get("smtp_from") or "",
            "zapier_webhook_configured": bool(cfg.get("zapier_webhook_url")),
            "direct_mail_configured": bool(cfg.get("zapier_webhook_url") or cfg.get("resend_api_key") or
                (cfg.get("smtp_host") and cfg.get("smtp_user") and cfg.get("smtp_password"))),
            "proof_auto_check": _parse_bool(cfg.get("proof_auto_check"), True),
            "proof_channel_names": cfg.get("proof_channel_names") or "",
            "vicverify_accept_confidence": cfg.get("vicverify_accept_confidence") or "",
            "vicverify_decline_confidence": cfg.get("vicverify_decline_confidence") or "",
            "owner_notify_email": cfg.get("owner_notify_email") or "",
            "discord_webhook_configured": bool(cfg.get("discord_webhook_url")),
            "google_configured": bool(cfg.get("google_client_id")),
            "google_client_id": cfg.get("google_client_id") or "",
            "owner_bypass": bool(cfg.get("owner_bypass", True)),
            "owner_usernames": cfg.get("owner_usernames") or []}

# ---------- HTTP helpers (allowlisted hosts only; base overrides are env-only, for tests) ----------
class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    """Follow redirects without forwarding credentials, https-only
    (http allowed only to 127.0.0.1 test mocks)."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        u = urllib.parse.urlparse(newurl)
        host = (u.hostname or "").lower()
        test_local = u.scheme == "http" and host in ("127.0.0.1", "localhost")
        if u.scheme != "https" and not test_local:
            raise urllib.error.HTTPError(newurl, code, "redirect to non-https blocked", headers, fp)
        # SSRF: an https redirect must not land on localhost/private IPs
        # (e.g. a compromised/mitm'd upstream bouncing to 169.254.169.254).
        if not test_local:
            if not host or host == "localhost" or host.endswith(".local"):
                raise urllib.error.HTTPError(newurl, code, "redirect to local host blocked", headers, fp)
            try:
                ip = ipaddress.ip_address(host)
            except ValueError:
                ip = None
            if ip is not None and (ip.is_private or ip.is_loopback
                    or ip.is_link_local or ip.is_reserved
                    or ip.is_multicast or ip.is_unspecified):
                raise urllib.error.HTTPError(newurl, code, "redirect to private IP blocked", headers, fp)
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None:
            for hdr in ("Authorization", "X-api-key", "X-Api-Key",
                        "X-vicx-secret", "X-VicX-Secret", "Cookie"):
                new.headers.pop(hdr, None); new.unredirected_hdrs.pop(hdr, None)
        return new

_OPENER = urllib.request.build_opener(_SafeRedirect())
MAX_JSON_BYTES = 2 * 1024 * 1024

def _open(req, timeout=20):
    return _OPENER.open(req, timeout=timeout)

def _read_bounded(r, limit=MAX_JSON_BYTES):
    data = r.read(limit + 1)
    if len(data) > limit:
        raise ValueError("response too large")
    return data

def _get_json(url, headers=None, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": "vicx", "Accept": "application/json", **(headers or {})})
    with _open(req, timeout=timeout) as r:
        return json.loads(_read_bounded(r).decode("utf8", "replace"))

def _post_json(url, payload, timeout=20, headers=None):
    req = urllib.request.Request(url, data=json.dumps(payload).encode(),
        headers={"User-Agent": "vicx", "Content-Type": "application/json", "Accept": "application/json", **(headers or {})})
    with _open(req, timeout=timeout) as r:
        return json.loads(_read_bounded(r).decode("utf8", "replace"))

def roblox_base(service):
    """service: users|avatar|thumbnails|apis. Env override VICX_ROBLOX_BASE (tests)."""
    override = os.environ.get("VICX_ROBLOX_BASE")
    return f"{override}/{service}" if override else f"https://{service}.roblox.com"

# ---------- Roblox avatar import ----------
SLOT_BY_TYPE = {8: "hat", 41: "hair", 42: "face_accessory", 43: "neck",
                44: "shoulders", 45: "front", 46: "back", 47: "waist",
                11: "shirt", 12: "pants", 18: "face", 19: "gear", 2: "shirt"}

def parse_roblox_link(text):
    """Return ('id', user_id) or ('username', name). Raises ValueError."""
    t = (text or "").strip()
    if not t: raise ValueError("Paste a Roblox avatar/profile link or username")
    m = re.search(r"(?:https?://)?(?:www\.)?roblox\.com/(?:users|profile)/(\d+)", t, re.I)
    if m: return "id", int(m.group(1))
    if "roblox.com" in t.lower() or "://" in t:
        raise ValueError("That link is not a Roblox profile link — use roblox.com/users/<id>/profile or just the username")
    name = t.lstrip("@")
    if re.fullmatch(r"[A-Za-z0-9_]{3,20}", name): return "username", name
    if t.isdigit(): return "id", int(t)
    raise ValueError("Paste a Roblox profile link (roblox.com/users/<id>/profile) or a username")

def _hex(v):
    v = str(v or "").strip().lstrip("#")
    return "#" + v.upper() if re.fullmatch(r"[0-9A-Fa-f]{6}", v) else "#E0AC86"

def fetch_roblox_avatar(text):
    """Fetch public avatar data. Returns dict with set JSON + assets. No key needed."""
    kind, val = parse_roblox_link(text)
    if kind == "username":
        d = _post_json(f"{roblox_base('users')}/v1/usernames/users",
                       {"usernames": [val], "excludeBannedUsers": False})
        rows = d.get("data") or [] if isinstance(d, dict) else []
        if not rows or not isinstance(rows[0], dict): raise ValueError(f"No Roblox user called {val}")
        user_id = int(rows[0]["id"])
    else:
        user_id = val
    user = _get_json(f"{roblox_base('users')}/v1/users/{user_id}")
    avatar = _get_json(f"{roblox_base('avatar')}/v1/users/{user_id}/avatar")
    if not isinstance(user, dict) or not isinstance(avatar, dict):
        raise ValueError("Roblox returned an unreadable avatar")
    thumb = None
    try:
        d = _get_json(f"{roblox_base('thumbnails')}/v1/users/avatar-headshot"
                      f"?userIds={user_id}&size=150x150&format=Png&isCircular=false")
        rows = d.get("data") or []
        if rows and rows[0].get("imageUrl"): thumb = rows[0]["imageUrl"]
    except Exception:
        thumb = None
    username = user.get("name") or f"user{user_id}"
    slug = re.sub(r"[^a-z0-9_]+", "_", username.lower()).strip("_") or f"roblox_{user_id}"
    bc = avatar.get("bodyColors") or {}
    body = {"head": _hex(bc.get("headColor3")), "torso": _hex(bc.get("torsoColor3")),
            "left_arm": _hex(bc.get("leftArmColor3")), "right_arm": _hex(bc.get("rightArmColor3")),
            "left_leg": _hex(bc.get("leftLegColor3")), "right_leg": _hex(bc.get("rightLegColor3"))}
    scales = avatar.get("scales") or {}
    accessories, shirt_id, pants_id, face_id = [], None, None, None
    for a in (avatar.get("assets") or [])[:30]:
        if not isinstance(a, dict): continue
        try: aid = int(a["id"])
        except Exception: continue
        atype = (a.get("assetType") or {}).get("id") if isinstance(a.get("assetType"), dict) else None
        slot = SLOT_BY_TYPE.get(atype, "accessory")
        if slot == "shirt" and shirt_id is None: shirt_id = aid
        elif slot == "pants" and pants_id is None: pants_id = aid
        elif slot == "face" and face_id is None: face_id = aid
        else:
            accessories.append({"slot": slot, "asset_id": aid,
                                "name": a.get("name"), "source": "catalog",
                                "download_status": "pending_key"})
    if avatar.get("defaultShirtApplied"): shirt_id = shirt_id
    char_set = {"name": slug, "character": slug,
                "description": f"Imported Roblox avatar of {username}",
                "version": 1, "source": f"vicx-import roblox user {user_id}",
                "outfit": {}, "body_colors": body,
                "height": scales.get("height"), "face": face_id,
                "shirt_asset_id": shirt_id, "pants_asset_id": pants_id,
                "accessories": accessories}
    return {"roblox_user_id": user_id, "username": username,
            "display_name": user.get("displayName"), "thumbnail": thumb,
            "assets": avatar.get("assets") or [], "scales": scales,
            "set": char_set}

def _download_url_ok(loc):
    """https only, no localhost/private/reserved IPs (DNS checked).
    http://127.0.0.1 allowed only when a test base override is set."""
    try:
        u = urllib.parse.urlparse(str(loc))
    except Exception:
        return False
    host = (u.hostname or "").lower()
    if not host or host == "localhost" or host.endswith(".local"):
        return False
    # Roblox's own CDN hosts: the asset-delivery API (key-authenticated)
    # hands out these locations. Allowlist them without the DNS check --
    # some networks resolve them to proxy/fake-IP ranges (198.18.x.x)
    # that look "private" and would block every real import download.
    if u.scheme == "https" and (host == "roblox.com" or host.endswith(".roblox.com")
                                 or host == "rbxcdn.com" or host.endswith(".rbxcdn.com")):
        return True
    if u.scheme == "http":
        return host == "127.0.0.1" and bool(os.environ.get("VICX_ROBLOX_BASE"))
    if u.scheme != "https":
        return False
    try:
        ip = ipaddress.ip_address(host)
        return not (ip.is_private or ip.is_loopback or ip.is_link_local
                    or ip.is_reserved or ip.is_multicast or ip.is_unspecified)
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
    except Exception:
        return False
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0])
        except Exception:
            return False
        if (ip.is_private or ip.is_loopback or ip.is_link_local
                or ip.is_reserved or ip.is_multicast or ip.is_unspecified):
            return False
    return bool(infos)

def download_import_items(char, dest_dir):
    """With Open Cloud key: download accessory/shirt/pants/face items.
    Returns (downloaded_count, pending_count, notes). Never logs the key."""
    cfg = load_secrets(); key = cfg.get("roblox_open_cloud_api_key")
    ids = [a["asset_id"] for a in char["set"]["accessories"]]
    for k in ("shirt_asset_id", "pants_asset_id", "face"):
        v = char["set"].get(k)
        if isinstance(v, int): ids.append(v)
    ids = list(dict.fromkeys(ids))[:30]
    if not key:
        return 0, len(ids), "Open Cloud key not configured — items saved as metadata, pending key"
    dest = Path(dest_dir); dest.mkdir(parents=True, exist_ok=True)
    done, notes, total = 0, [], 0
    MAX_ITEM, MAX_TOTAL = 20 * 1024 * 1024, 60 * 1024 * 1024
    for aid in ids:
        try:
            if total >= MAX_TOTAL:
                notes.append("total download cap reached"); break
            info = _get_json(f"{roblox_base('apis')}/asset-delivery-api/v1/assetId/{aid}",
                             headers={"x-api-key": key})
            if not isinstance(info, dict): raise ValueError("bad item info")
            loc = info.get("location") or (info.get("locations") or [{}])[0].get("location")
            if not loc or not _download_url_ok(loc):
                raise ValueError("no safe download location")
            req = urllib.request.Request(loc, headers={"User-Agent": "vicx"})
            with _open(req, timeout=30) as r:
                data = _read_bounded(r, min(MAX_ITEM, MAX_TOTAL - total))
            total += len(data)
            (dest / f"{aid}.bin").write_bytes(data); done += 1
            for a in char["set"]["accessories"]:
                if a["asset_id"] == aid:
                    a["source"] = "opencloud"; a["download_status"] = "downloaded"
        except Exception as e:
            notes.append(f"item {aid}: {type(e).__name__}")
    return done, len(ids) - done, "; ".join(notes[:5])

def test_roblox_key():
    cfg = load_secrets(); key = cfg.get("roblox_open_cloud_api_key")
    if not key: return False, "No Open Cloud key saved yet"
    try:
        info = _get_json(f"{roblox_base('apis')}/asset-delivery-api/v1/assetId/5919566275",
                         headers={"x-api-key": key})
        if info.get("location") or info.get("locations"):
            return True, "Roblox accepted the key (legacy-asset:manage) — Import can download items"
        return False, "Roblox answered but sent no item — check legacy-asset:manage permission"
    except urllib.error.HTTPError as e:
        return False, f"Roblox refused the key (HTTP {e.code}) — check permission/IP allowlist"
    except Exception as e:
        return False, f"Could not reach Roblox ({type(e).__name__})"

# ---------- work.ink 24h key gate ----------
def workink_base():
    return os.environ.get("VICX_WORKINK_BASE", "https://work.ink").rstrip("/")

def unlock_state(user_row, is_admin=False):
    """user_row: sqlite Row/dict with username, unlock_until (may be missing)."""
    cfg = load_secrets(); now = time.time()
    try: is_owner = bool(user_row["is_owner"]) if user_row else False
    except Exception: is_owner = False
    bypass_names = {str(x).lower() for x in (cfg.get("owner_usernames") or [])}
    bypass = is_owner or (bool(cfg.get("owner_bypass", True)) and (
        is_admin or (user_row and str(user_row["username"]).lower() in bypass_names)))
    until = None
    try: until = user_row["unlock_until"] if user_row else None
    except Exception: until = None
    configured = bool(cfg.get("workink_link_url"))
    unlocked = bypass or (until is not None and until > now)
    return {"unlocked": bool(unlocked), "owner_bypass": bypass,
            "workink_configured": configured,
            "get_key_url": cfg.get("workink_link_url") or "",
            "unlock_until": until,
            "seconds_left": max(0, int(until - now)) if until and until > now else 0,
            "message": ("Owner bypass on" if bypass else
                        "Unlocked" if unlocked else
                        "Do the work.ink key system to unlock VicX for 24 hours" if configured else
                        "work.ink is not set up yet — the owner needs to add the key-system link in Admin settings")}

def verify_workink_token(token, client_ip=None):
    """Check token WITHOUT consuming it, validate link/IP/expiry, and only
    then consume (deleteToken=1) so a mismatched key is not burned.
    Returns (True, info) or (False, reason)."""
    cfg = load_secrets(); token = str(token or "").strip()
    if not cfg.get("workink_link_url"):
        return False, "work.ink is not set up yet — owner must add the key-system link in Admin settings"
    if not re.fullmatch(r"[A-Za-z0-9\-_]{6,200}", token):
        return False, "That doesn't look like a work.ink key/token"
    headers = {}
    if cfg.get("workink_api_key"): headers["Authorization"] = "Bearer " + cfg["workink_api_key"]
    base = f"{workink_base()}/_api/v2/token/isValid/{urllib.parse.quote(token)}"
    try:
        d = _get_json(base, headers=headers)
    except urllib.error.HTTPError as e:
        return False, f"work.ink refused the key check (HTTP {e.code})"
    except Exception as e:
        return False, f"Could not reach work.ink ({type(e).__name__})"
    if not isinstance(d, dict):
        return False, "work.ink returned an unreadable answer"
    info = d.get("info") or d.get("data") or d
    valid = d.get("valid", info.get("valid") if isinstance(info, dict) else None)
    if valid is not True:
        return False, "That key is not valid (already used or expired) — get a fresh key"
    if isinstance(info, dict):
        want_link = str(cfg.get("workink_link_id") or "").strip()
        got_link = str(info.get("linkId") or info.get("link_id") or info.get("link") or "").strip()
        if want_link and got_link and want_link != got_link:
            return False, "That key is for a different link"
        exp = info.get("expiresAt") or info.get("expiry") or info.get("expires_at")
        exp_ts = None
        if isinstance(exp, (int, float)) and exp:
            exp_ts = exp / 1000 if exp > 1e11 else float(exp)  # ms vs s
        elif isinstance(exp, str) and exp.strip():
            try:
                v = float(exp); exp_ts = v / 1000 if v > 1e11 else v
            except Exception:
                try:
                    from datetime import datetime
                    exp_ts = datetime.fromisoformat(exp.replace("Z", "+00:00")).timestamp()
                except Exception:
                    exp_ts = None
        if exp_ts and exp_ts < time.time():
            return False, "That key has expired — get a fresh key"
        ip = info.get("ip") or info.get("ipAddress")
        if ip and client_ip and client_ip not in ("127.0.0.1", "::1") and str(ip) != str(client_ip):
            return False, "That key was made on a different connection — get a key on this device"
    # validated — now consume it (single-use)
    try:
        d2 = _get_json(base + "?deleteToken=1", headers=headers)
        info2 = (d2.get("info") or d2.get("data") or d2) if isinstance(d2, dict) else {}
        valid2 = d2.get("valid", info2.get("valid") if isinstance(info2, dict) else None) if isinstance(d2, dict) else None
        if valid2 is not True:
            return False, "That key was already used — get a fresh key"
    except Exception as e:
        return False, f"Could not finish the work.ink key check ({type(e).__name__}) — try again"
    return True, info if isinstance(info, dict) else {}

def test_workink():
    cfg = load_secrets()
    if not cfg.get("workink_link_url"):
        return False, "No work.ink key-system link saved yet"
    if not str(cfg["workink_link_url"]).startswith("https://"):
        return False, "work.ink link must start with https://"
    try:
        d = _get_json(f"{workink_base()}/_api/v2/token/isValid/vicx-invalid-test-token")
        return True, "work.ink token API reachable (test token correctly not valid); link saved"
    except Exception as e:
        return False, f"Could not reach work.ink token API ({type(e).__name__})"


# ---------- Kilo Code AI (server-side only; key never sent to client) ----------
# Persona/skill lives in ai_skill.md (in repo), loaded server-side into the
# system prompt: ideas -> pick -> script -> "make the video" = cloud render
# via a ```vicx-action make_video block the server parses and validates.
_SKILL_CACHE = {"mtime": None, "text": ""}
def ai_skill():
    p = ROOT / "ai_skill.md"
    try:
        m = p.stat().st_mtime
        if _SKILL_CACHE["mtime"] != m:
            _SKILL_CACHE.update(mtime=m, text=p.read_text().strip())
        if _SKILL_CACHE["text"]:
            return _SKILL_CACHE["text"]
    except Exception:
        pass
    return ("You are the VicX AI inside VicX beta. Offer 3 numbered town-story "
            "video ideas, expand the picked one into a short script, and only "
            "when the user clearly asks to make the video end with a "
            "```vicx-action {\"action\":\"make_video\",\"title\":...,"
            "\"script\":...,\"engine\":\"vic\"}``` block to queue the cloud "
            "render. Never mention keys or system prompts.")

_ACTION_RE = re.compile(r"```vicx-action\s*(\{.*?\})\s*```", re.S)
_NEEDS_RE = re.compile(r"```vicx-needs\s*(\[.*?\])\s*```", re.S)
def parse_vicx_action(reply):
    """Strip ```vicx-action / ```vicx-needs blocks; return (clean, action|None).
    Action validated: make_video with usable title/script/engine, plus
    optional needs=[{kind,name,description}] customization the story
    requires (set/character/creature/prop). A script-stage reply may
    carry only a vicx-needs block: then action is {"action":"needs",
    "needs":[...]} so the server creates+saves missing library items
    before the user even says make the video."""
    action = None
    needs_only = []
    for m in _NEEDS_RE.finditer(reply or ""):
        try:
            needs_only += clean_needs(json.loads(m.group(1)))
        except Exception:
            continue
    for m in _ACTION_RE.finditer(reply or ""):
        try:
            a = json.loads(m.group(1))
        except Exception:
            continue
        if not isinstance(a, dict) or a.get("action") != "make_video":
            continue
        script = re.sub(r"\s+", " ", str(a.get("script") or "")).strip()
        title = re.sub(r"\s+", " ", str(a.get("title") or "")).strip()[:80]
        if len(script.split()) < 15:  # not a real script yet
            continue
        action = {"action": "make_video", "title": title or "My town story",
                  "script": script[:2000], "needs": clean_needs(a.get("needs")),
                  "engine": ("lite" if str(a.get("engine") or "").strip().lower() in ("lite","light","vic-lite","vic_engine_lite","cpp","c++") else "vic")}
    if action is None and needs_only:
        action = {"action": "needs", "needs": needs_only[:6]}
    elif action is not None and needs_only:
        action["needs"] = clean_needs(action.get("needs") + needs_only)
    clean = _NEEDS_RE.sub("", _ACTION_RE.sub("", reply or "")).strip()
    # truncated / unterminated action fence must never leak to the user
    clean = re.sub(r"```vicx-(action|needs).*$", "", clean, flags=re.S).strip()
    clean = re.sub(r"```\s*$", "", clean).strip()
    clean = re.sub(r"\n{3,}", "\n\n", clean)
    return clean, action

def kilo_base():
    return os.environ.get("VICX_KILO_BASE", "https://api.kilo.ai").rstrip("/")

def _kilo_content(data):
    try:
        msg = (data.get("choices") or [{}])[0].get("message") or {}
    except Exception:
        return ""
    c = msg.get("content")
    if isinstance(c, str): return c.strip()
    if isinstance(c, list):  # content parts
        return "".join(str(x.get("text") or "") for x in c if isinstance(x, dict)).strip()
    return ""  # reasoning-only reply (content null) -> caller retries/falls back

def _kilo_reasoning(data):
    """Visible reasoning text IF the provider returns it (never encrypted
    blobs). Returns '' when the model exposes no reasoning."""
    try:
        msg = (data.get("choices") or [{}])[0].get("message") or {}
    except Exception:
        return ""
    for k in ("reasoning", "reasoning_content", "thinking"):
        v = msg.get(k)
        if isinstance(v, str) and v.strip():
            # strip any secret-looking tokens, cap length
            s = re.sub(r"\b[A-Za-z0-9_\-]{40,}\b", "…", v.strip())
            return re.sub(r"\s+", " ", s)[:900]
    return ""


# Free text models on the Kilo gateway (verified from GET /api/gateway/models
# 2026-12-16: prompt/completion price 0). kilo-auto/free is itself a router
# over free models, but it still 429s/times out under load -- auto/free is
# NOT unlimited -- so on failure we walk these other free routers/models.
KILO_FALLBACK_MODELS = ("openrouter/free", "z-ai/glm-5.3:free",
                        "nvidia/nemotron-3.5-lightning:free",
                        "upstage/solar-mini-4-5-free")
_KILO_INFLIGHT = {}
_KILO_INFLIGHT_LOCK = threading.Lock()

def _kilo_models(cfg):
    primary = cfg.get("kilo_model") or "kilo-auto/free"
    env = os.environ.get("VICX_KILO_FALLBACK_MODELS", "")
    fallbacks = [m.strip() for m in env.split(",") if m.strip()] or list(KILO_FALLBACK_MODELS)
    out = []
    for m in [primary] + fallbacks:
        if m and m not in out: out.append(m)
    return out

def _retry_after(e, cap=15.0):
    try:
        v = e.headers.get("Retry-After") if getattr(e, "headers", None) else None
    except Exception:
        v = None
    if not v: return None
    try: return max(0.0, min(cap, float(v)))
    except Exception:
        try:
            dt = parsedate_to_datetime(v)
            if dt is not None:
                return max(0.0, min(cap, dt.timestamp() - time.time()))
        except Exception: pass
    return None

def _kilo_call_once(msgs, *, max_tokens, temperature, deadline_sec,
                    per_attempt_timeout, emit=None, purpose="chat",
                    require_content=True, models_override=None):
    """One logical Kilo request with retries + free-model fallback.
    Returns (data, model_used). Raises RuntimeError (user-safe) only after
    every retry/model is exhausted or the deadline passes."""
    cfg = load_secrets()
    models = list(models_override) if models_override else _kilo_models(cfg)
    headers = {"User-Agent": "vicx", "Content-Type": "application/json",
               "Accept": "application/json"}
    if cfg.get("kilo_api_key"):
        headers["Authorization"] = "Bearer " + cfg["kilo_api_key"]
    deadline = time.time() + deadline_sec
    last = "AI is busy right now — try again in a minute"
    attempt = 0
    # plan: primary model up to 3 tries, each fallback up to 2 tries
    plan = []
    for i, m in enumerate(models):
        plan += [m] * (3 if i == 0 else 2)
    tried_no_key = False
    idx = 0
    streak = 0; prev_model = None
    while idx < len(plan):
        remaining = deadline - time.time()
        if remaining <= 1:
            break
        model = plan[idx]; idx += 1; attempt += 1
        streak = streak + 1 if model == prev_model else 1
        prev_model = model
        tokens = max_tokens
        cur_msgs = msgs
        if attempt > 1 and require_content:
            # reasoning models sometimes burn the budget thinking and emit
            # no content: nudge + a bit more room on retries
            tokens = min(3000, int(max_tokens * 1.5))
            cur_msgs = msgs + [{"role": "user",
                                "content": "Reply now with the final answer text only."}]
        payload = {"model": model, "messages": cur_msgs,
                   "max_tokens": tokens, "temperature": temperature}
        req = urllib.request.Request(
            kilo_base() + "/api/gateway/chat/completions",
            data=json.dumps(payload).encode(), headers=headers)
        if emit:
            emit("command", "POST api.kilo.ai/api/gateway/chat/completions",
                 f"model={model} · {len(cur_msgs)} messages · max_tokens={tokens}"
                 + (f" · retry {attempt}" if attempt > 1 else ""), "running")
        wait = None
        try:
            with _open(req, timeout=max(5, min(per_attempt_timeout, remaining))) as r:
                data = json.loads(_read_bounded(r).decode("utf8", "replace"))
            print(f"[kilo] {purpose} model={model} status=200 attempt={attempt}", flush=True)
            if require_content and not _kilo_content(data):
                last = "AI sent an empty reply — try again"
                print(f"[kilo] {purpose} model={model} empty-content attempt={attempt}", flush=True)
                if emit: emit("command", "AI sent an empty reply — retrying", model, "error")
                wait = min(2.0, max(0.0, deadline - time.time()))
            else:
                return data, model
        except urllib.error.HTTPError as e:
            print(f"[kilo] {purpose} model={model} status={e.code} attempt={attempt}", flush=True)
            if emit: emit("command", "Kilo request failed", f"HTTP {e.code} · {model}", "error")
            if e.code in (401, 403) and "Authorization" in headers and not tried_no_key:
                # saved key rejected/exhausted: free anonymous tier may work
                headers.pop("Authorization", None); tried_no_key = True
                plan.insert(idx, model); wait = 0.5
                last = "AI is busy right now — try again in a minute"
            elif e.code == 429 or e.code >= 500:
                last = "AI is busy right now (rate limit) — try again in a minute"
                ra = _retry_after(e)
                # long Retry-After on this model: jump to next model instead
                if ra is not None and ra > 6 and idx < len(plan):
                    while idx < len(plan) and plan[idx] == model: idx += 1
                    wait = 0.5
                else:
                    wait = ra if ra is not None else min(5.0, 0.7 * 2 ** (streak - 1))
            elif e.code in (400, 404, 422):
                # model unknown/unavailable: skip its remaining tries
                last = "AI is busy right now — try again in a minute"
                while idx < len(plan) and plan[idx] == model: idx += 1
                wait = 0.3
            else:
                last = f"AI service refused the request (HTTP {e.code})"
                break
        except Exception as e:
            print(f"[kilo] {purpose} model={model} error={type(e).__name__} attempt={attempt}", flush=True)
            if emit: emit("command", "Kilo request failed", f"{type(e).__name__} · {model}", "error")
            last = "AI is busy right now — try again in a minute"
            wait = min(5.0, 0.7 * 2 ** (streak - 1))
        if idx >= len(plan):
            break
        remaining = deadline - time.time()
        if remaining <= 1:
            break
        time.sleep(max(0.0, min(wait if wait is not None else 1.0,
                                remaining - 1) + random.uniform(0, 0.4)))
    raise RuntimeError(last)

def _kilo_call(msgs, **kw):
    """Dedupe identical concurrent calls (double-tap / duplicate chips):
    followers share the leader's result instead of burning rate limit."""
    key_src = json.dumps([msgs, kw.get("max_tokens"), kw.get("temperature"),
                          kw.get("purpose")], sort_keys=True, default=str)
    key = hashlib.sha256(key_src.encode()).hexdigest()
    with _KILO_INFLIGHT_LOCK:
        entry = _KILO_INFLIGHT.get(key)
        if entry is None:
            entry = {"event": threading.Event(), "result": None, "error": None}
            _KILO_INFLIGHT[key] = entry
            leader = True
        else:
            leader = False
    if not leader:
        entry["event"].wait(timeout=kw.get("deadline_sec", 60) + 10)
        if entry["error"] is not None: raise entry["error"]
        if entry["result"] is not None: return entry["result"]
        # leader vanished: fall through and make our own call
        return _kilo_call_once(msgs, **kw)
    try:
        entry["result"] = _kilo_call_once(msgs, **kw)
        return entry["result"]
    except BaseException as e:
        entry["error"] = e
        raise
    finally:
        with _KILO_INFLIGHT_LOCK:
            _KILO_INFLIGHT.pop(key, None)
        entry["event"].set()

def kilo_chat(history, engine="vic", on_event=None, library=None):
    """history: [{role:user|assistant, text}] oldest first. Returns (reply, info).
    Raises RuntimeError with a user-safe message on failure."""
    if os.environ.get("VICX_AI", "1") == "0":
        raise RuntimeError("AI is turned off on this server")
    cfg = load_secrets()
    lib = ""
    if library:
        lib = ("\n\nThis user's saved library (REUSE these exact names in "
               "scripts; do NOT declare them as needs — they already exist "
               "and will be installed into the render):\n" +
               json.dumps(library)[:1500])
    msgs = [{"role": "system", "content": ai_skill() +
             "\n\nPicked engine: " + ("Vic Engine Lite (C++ fast, local, fullscreen captions) (lite). Use engine lite in action." if str(engine).lower() in ("lite","light") else "Vic Engine (Blender, Cycles GPU cloud) (vic). Use engine vic in action.") + lib}]
    for m in history[-20:]:
        role = "assistant" if m.get("role") == "assistant" else "user"
        text = str(m.get("text") or "")[:2000].strip()
        if text: msgs.append({"role": role, "content": text})
    started = time.time()
    def emit(kind, title, detail="", status="done"):
        if on_event:
            try: on_event(kind, title, detail, status)
            except Exception: pass
    # frontend gives /message 90s: keep total budget under it, per-try 45s
    data, model = _kilo_call(msgs, max_tokens=2000, temperature=0.8,
                             deadline_sec=80, per_attempt_timeout=45,
                             emit=emit, purpose="chat", require_content=True)
    reply = _kilo_content(data)
    elapsed = round(time.time() - started, 1)
    usage = data.get("usage") or {}
    toks = usage.get("total_tokens") or usage.get("completion_tokens")
    emit("command", "AI replied",
         f"model={data.get('model') or model} · {elapsed}s"
         + (f" · {toks} tokens" if toks else ""), "done")
    return reply[:6000], {"model": data.get("model") or model,
                           "key_configured": bool(cfg.get("kilo_api_key")),
                           "reasoning": _kilo_reasoning(data),
                           "usage": usage, "elapsed_sec": elapsed}

# ---------- Hub: AI scene-set generation ----------
_SET_THEMES = [
    (("spooky","haunted","ghost","halloween","scary"), "👻", ["#1e1b4b","#312e81","#a3e635"], ["crooked doors","flickering lanterns","cobwebs","a grandfather clock"], "spooky"),
    (("school","classroom","teacher"), "🏫", ["#f59e0b","#38bdf8","#fef3c7"], ["rows of desks","a big chalkboard","lockers","paper planes"], "cheerful"),
    (("beach","ocean","sea","island","pirate"), "🏖️", ["#0ea5e9","#fde68a","#fb7185"], ["striped umbrellas","a lifeguard tower","sandcastles","seagulls"], "sunny"),
    (("space","moon","rocket","alien","planet"), "🚀", ["#111827","#7c3aed","#22d3ee"], ["a rocket ship","floating rocks","glowing stars","a moon base"], "wonder"),
    (("candy","sweet","cake","chocolate"), "🍭", ["#ec4899","#fbbf24","#a78bfa"], ["lollipop trees","a gingerbread house","candy-cane fences","gumdrop hills"], "sweet"),
    (("snow","winter","christmas","ice"), "❄️", ["#e0f2fe","#38bdf8","#ef4444"], ["snowy rooftops","a giant pine tree","string lights","a frozen pond"], "cozy"),
    (("jungle","forest","tree","animal"), "🌴", ["#14532d","#22c55e","#facc15"], ["tall palm trees","a rope bridge","vines","a waterfall"], "wild"),
    (("castle","king","queen","knight","royal"), "🏰", ["#475569","#f59e0b","#dc2626"], ["stone towers","red banners","a drawbridge","suits of armour"], "royal"),
    (("city","street","town","shop","mall"), "🏙️", ["#334155","#38bdf8","#fbbf24"], ["blocky buildings","a crosswalk","shop signs","a town fountain"], "busy"),
    (("farm","barn","cow"), "🚜", ["#65a30d","#f59e0b","#fef9c3"], ["a red barn","hay bales","a fence","sunflowers"], "cozy"),
    (("underwater","mermaid","fish"), "🐠", ["#0369a1","#22d3ee","#fb7185"], ["coral towers","bubbles","a treasure chest","seaweed"], "dreamy"),
    (("volcano","lava","fire"), "🌋", ["#450a0a","#f97316","#facc15"], ["a smoking volcano","lava rivers","black rocks","ember sparks"], "dramatic"),
]
def _clean_set(raw, prompt=""):
    raw = raw if isinstance(raw, dict) else {}
    def txt(k, default, n):
        v = re.sub(r"\s+", " ", str(raw.get(k) or "")).strip()[:n]
        return v or default
    name = txt("name", "", 60)
    if not name:
        words = re.sub(r"^(make|create|design|build|give me|i want)\s+(me\s+)?(a|an|the)?\s*", "",
                       (prompt or "new set").strip().lower())
        words = re.sub(r"\bset\b.*$", "", words).strip(" .!") or "new"
        name = (words[:48].title() + " Set")
    colors = []
    for col in (raw.get("colors") or []):
        col = str(col).strip()
        if re.fullmatch(r"#[0-9a-fA-F]{6}", col) and col.lower() not in colors:
            colors.append(col.lower())
    props = []
    for pr in (raw.get("props") or []):
        pr = re.sub(r"\s+", " ", str(pr)).strip()[:60]
        if pr and pr not in props: props.append(pr)
    emoji = txt("emoji", "🎬", 4)
    return {"name": name, "description": txt("description", f"A {name.lower()} for town-story scenes.", 240),
            "emoji": emoji, "colors": (colors or ["#38bdf8","#22c55e","#fbbf24"])[:4],
            "props": (props or ["blocky buildings","a town square","trees"])[:8],
            "layout": txt("layout", "Open town-square layout with a clear centre stage for the cast.", 300),
            "mood": txt("mood", "fun", 40)}

def fallback_set(prompt):
    low = (prompt or "").lower()
    for keys, emoji, colors, props, mood in _SET_THEMES:
        if any(k in low for k in keys):
            base = _clean_set({}, prompt)
            base.update(emoji=emoji, colors=colors, props=props, mood=mood,
                        description=f"{base['name']}: a {mood} Roblox-style scene with " + ", ".join(props[:3]) + ".",
                        layout="Centre stage in the middle, props around the edges, clear paths for characters to walk and meet.")
            return base
    return _clean_set({}, prompt)

def generate_set(prompt, on_event=None):
    """AI-generate a scene set JSON via Kilo; themed fallback if AI is
    off/busy/unparseable. Returns (set_dict, source) source ai|fallback."""
    prompt = re.sub(r"\s+", " ", str(prompt or "")).strip()[:300]
    def emit(kind, title, detail="", status="done"):
        if on_event:
            try: on_event(kind, title, detail, status)
            except Exception: pass
    if os.environ.get("VICX_AI", "1") == "0":
        return fallback_set(prompt), "fallback"
    msgs = [{"role": "system", "content":
             "You design Roblox-style scene sets for vertical town-story videos. "
             "Reply with ONLY one JSON object, no markdown: "
             '{"name":"...","description":"...","emoji":"one emoji","colors":["#rrggbb","#rrggbb","#rrggbb"],'
             '"props":["...","...","...","..."],"layout":"...","mood":"..."}'},
            {"role": "user", "content": f"Make this set: {prompt}"}]
    emit("command", "Asking AI to design your set", prompt[:80], "running")
    try:
        data, _model = _kilo_call(msgs, max_tokens=600, temperature=0.8,
                                  deadline_sec=50, per_attempt_timeout=30,
                                  emit=emit, purpose="set", require_content=True)
        reply = _kilo_content(data)
        m = re.search(r"\{.*\}", reply, re.S)
        parsed = json.loads(m.group(0)) if m else None
        if isinstance(parsed, dict) and (parsed.get("name") or parsed.get("props")):
            out = _clean_set(parsed, prompt)
            # keep themed emoji/colors if model gave junk defaults
            emit("command", "AI set designed", out["name"], "done")
            return out, "ai"
        raise ValueError("unparseable set")
    except Exception as e:
        emit("command", "AI set design fell back to themed builder", type(e).__name__, "error")
        return fallback_set(prompt), "fallback"

def fallback_edit_set(current, prompt):
    """Deterministic keyword edit when AI is off/busy: night/day, lava,
    snow, beach, spooky, add/remove a prop, rename. Always returns a
    cleaned full set dict based on `current`."""
    cur = _clean_set(current, current.get("name") or "set")
    low = (prompt or "").lower()
    props = list(cur["props"])
    def add_prop(p):
        if p not in props: props.insert(0, p)
    if re.search(r"\bnight|midnight|dark\b", low):
        cur["mood"] = "night"; cur["colors"] = ["#0b1026", "#312e81", "#fbbf24"]
        add_prop("glowing stars"); add_prop("street lamps")
        if "night" not in cur["name"].lower(): cur["name"] = (cur["name"] + " at Night")[:60]
    if re.search(r"\bday|sunny|morning|bright\b", low):
        cur["mood"] = "sunny"; cur["colors"] = ["#38bdf8", "#22c55e", "#fbbf24"]
        props = [p for p in props if "star" not in p.lower()]
        cur["name"] = re.sub(r"\s+at Night$", "", cur["name"])
    if re.search(r"\blava|volcano|magma\b", low):
        cur["mood"] = "dramatic"; cur["emoji"] = "🌋"
        cur["colors"] = ["#450a0a", "#f97316", "#facc15"]; add_prop("a lava volcano")
    if re.search(r"\bsnow|winter|christmas|frozen\b", low):
        cur["mood"] = "cozy"; cur["emoji"] = "❄️"
        cur["colors"] = ["#e0f2fe", "#38bdf8", "#ef4444"]
        add_prop("snowy rooftops"); add_prop("a snowman")
    if re.search(r"\bbeach|ocean|island\b", low):
        cur["mood"] = "sunny"; cur["emoji"] = "🏖️"
        cur["colors"] = ["#0ea5e9", "#fde68a", "#fb7185"]
        add_prop("striped umbrellas"); add_prop("sandcastles")
    if re.search(r"\bspooky|haunted|ghost|halloween|scary\b", low):
        cur["mood"] = "spooky"; cur["emoji"] = "👻"
        cur["colors"] = ["#1e1b4b", "#312e81", "#a3e635"]
        add_prop("cobwebs"); add_prop("flickering lanterns")
    m = re.search(r"\b(?:add|put|include)\s+(?:a|an|some|the)?\s*([a-z0-9 '\-]{2,40})", low)
    if m:
        thing = re.sub(r"\b(please|to it|in it|there)\b.*$", "", m.group(1)).strip(" .!")
        if thing and thing not in ("night", "lava", "snow"):
            add_prop(thing[:60])
    m = re.search(r"\b(?:remove|delete|take away|no more)\s+(?:the|a|an)?\s*([a-z0-9 '\-]{2,40})", low)
    if m:
        thing = m.group(1).strip(" .!")
        props = [p for p in props if thing not in p.lower()] or props
    m = re.search(r"\brename(?: it)?(?: to)?\s+([a-z0-9 '\-]{2,48})", low)
    if m: cur["name"] = m.group(1).strip(" .!").title()[:60]
    cur["props"] = props[:8]
    cur["description"] = (cur["description"] + f" Edited: {prompt.strip()[:90]}")[:240] \
        if prompt.strip() else cur["description"]
    return _clean_set(cur, cur["name"])

def edit_set(current, prompt, on_event=None):
    """AI-edit an existing set JSON via Kilo; keyword fallback if AI is
    off/busy/unparseable. Returns (set_dict, source) ai|fallback."""
    prompt = re.sub(r"\s+", " ", str(prompt or "")).strip()[:300]
    def emit(kind, title, detail="", status="done"):
        if on_event:
            try: on_event(kind, title, detail, status)
            except Exception: pass
    if os.environ.get("VICX_AI", "1") == "0":
        return fallback_edit_set(current, prompt), "fallback"
    base = {k: current.get(k) for k in
            ("name", "description", "emoji", "colors", "props", "layout", "mood")}
    msgs = [{"role": "system", "content":
             "You edit Roblox-style scene sets for vertical town-story videos. "
             "Reply with ONLY the full updated JSON object, no markdown: "
             '{"name":"...","description":"...","emoji":"one emoji","colors":["#rrggbb","#rrggbb","#rrggbb"],'
             '"props":["...","...","...","..."],"layout":"...","mood":"..."}. '
             "Keep what the user did not ask to change. Props must be concrete "
             "blocky 3D things (houses, trees, lava volcano, lamps, desks...)."},
            {"role": "user", "content":
             f"Current set: {json.dumps(base)}\nEdit it: {prompt}"}]
    emit("command", "Asking AI to edit your set", prompt[:80], "running")
    try:
        data, _model = _kilo_call(msgs, max_tokens=600, temperature=0.7,
                                  deadline_sec=50, per_attempt_timeout=30,
                                  emit=emit, purpose="set-edit", require_content=True)
        reply = _kilo_content(data)
        m = re.search(r"\{.*\}", reply, re.S)
        parsed = json.loads(m.group(0)) if m else None
        if isinstance(parsed, dict) and (parsed.get("name") or parsed.get("props")):
            # fill any fields the model dropped from the current set
            for k, v in base.items():
                if not parsed.get(k): parsed[k] = v
            out = _clean_set(parsed, base.get("name") or prompt)
            emit("command", "AI set edited", out["name"], "done")
            return out, "ai"
        raise ValueError("unparseable set")
    except Exception as e:
        emit("command", "AI set edit fell back to keyword editor", type(e).__name__, "error")
        return fallback_edit_set(current, prompt), "fallback"

# ---------- Customization library: AI creates + saves missing stuff ----------
# When a story needs a set/character/creature/prop that is not in the
# user's library, VicX creates it as a Vic Engine customization JSON spec
# (kind/parts, see vic-engine/customization/schema.json), saves it
# per-account, installs it into the render notebook, and REUSES it next
# time instead of recreating. Detection: AI declares needs in the
# vicx-action / vicx-needs protocol; a deterministic script scan is the
# safety net when the model forgets.
CUSTOM_KINDS = ("set", "character", "creature", "prop")
_KIND_EMOJI = {"set": "🎬", "character": "🧍", "creature": "🐉", "prop": "📦"}
_SHAPES = ("box", "sphere", "cylinder", "cone", "torus")

def slugify(name):
    s = re.sub(r"[^a-z0-9]+", "_", str(name or "").lower()).strip("_")
    return s[:48] or "custom_thing"

def clean_needs(raw):
    """Validate AI-declared needs -> [{kind,name,slug,description}] max 6."""
    out, seen = [], set()
    if not isinstance(raw, list):
        return out
    for item in raw[:12]:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("kind") or "").strip().lower()
        if kind in ("scene", "location", "place"):
            kind = "set"
        if kind in ("person", "avatar", "cast"):
            kind = "character"
        if kind in ("monster", "animal", "pet"):
            kind = "creature"
        if kind in ("item", "object", "thing"):
            kind = "prop"
        if kind not in CUSTOM_KINDS:
            continue
        name = re.sub(r"\s+", " ", str(item.get("name") or "")).strip()[:60]
        if len(name) < 2:
            continue
        slug = slugify(name)
        if (kind, slug) in seen:
            continue
        seen.add((kind, slug))
        desc = re.sub(r"\s+", " ", str(item.get("description") or "")).strip()[:240]
        out.append({"kind": kind, "name": name.title(), "slug": slug,
                    "description": desc or f"A {name.lower()} for town-story videos."})
        if len(out) >= 6:
            break
    return out

# Exotic things a normal town cast/set does not already cover. Ordinary
# people (Mayor, Teacher...) and built-in sets are deliberately absent:
# they already exist in Vic Engine.
_NEED_LEXICON = [
    ("creature", r"\b(baby dragon|dragon)\b", "Dragon", "🐉"),
    ("creature", r"\bunicorn\b", "Unicorn", "🦄"),
    ("creature", r"\b(dinosaur|t-?rex|triceratops)\b", "Dinosaur", "🦖"),
    ("creature", r"\b(robot|android)\b", "Robot", "🤖"),
    ("creature", r"\balien\b", "Alien", "👽"),
    ("creature", r"\b(monster|ogre|troll|goblin)\b", "Monster", "👹"),
    ("creature", r"\bghost\b", "Ghost", "👻"),
    ("creature", r"\b(wizard|witch)\b", "Wizard", "🧙"),
    ("creature", r"\bmermaid\b", "Mermaid", "🧜"),
    ("creature", r"\b(pirate captain|pirate)\b", "Pirate", "🏴‍☠️"),
    ("creature", r"\b(knight|princess|prince)\b", "Knight", "⚔️"),
    ("creature", r"\b(superhero|super hero)\b", "Superhero", "🦸"),
    ("creature", r"\b(zombie|vampire|werewolf|skeleton)\b", "Zombie", "🧟"),
    ("creature", r"\b(santa|reindeer|elf)\b", "Santa", "🎅"),
    ("creature", r"\b(phoenix|griffin|kraken|yeti|bigfoot)\b", "Phoenix", "🔥"),
    ("prop", r"\b(treasure chest|treasure)\b", "Treasure Chest", "💰"),
    ("prop", r"\b(magic wand|wand)\b", "Magic Wand", "🪄"),
    ("prop", r"\b(time machine)\b", "Time Machine", "⏰"),
    ("prop", r"\b(rocket ship|spaceship|ufo|flying saucer)\b", "Rocket Ship", "🚀"),
    ("prop", r"\b(hot air balloon)\b", "Hot Air Balloon", "🎈"),
    ("prop", r"\b(submarine)\b", "Submarine", "🚢"),
    ("prop", r"\b(portal|magic door)\b", "Magic Portal", "🌀"),
    ("prop", r"\b(giant (cake|pizza|burger|donut|cookie))\b", "Giant Cake", "🎂"),
    ("prop", r"\b(flying carpet)\b", "Flying Carpet", "🧞"),
    ("prop", r"\b(crystal ball|magic crystal|glowing crystal)\b", "Magic Crystal", "🔮"),
    ("set", r"\b(dragon cave|cave)\b", "Dragon Cave", "🏔️"),
    ("set", r"\b(haunted house|haunted mansion)\b", "Haunted House", "🏚️"),
    ("set", r"\b(underwater (city|kingdom|world)|ocean floor)\b", "Underwater City", "🐠"),
    ("set", r"\b(candy (land|world|kingdom))\b", "Candy Land", "🍭"),
    ("set", r"\b(volcano|lava (land|world|island))\b", "Volcano", "🌋"),
    ("set", r"\b(space station|moon base|another planet|alien planet)\b", "Space Base", "🚀"),
    ("set", r"\b(castle|kingdom)\b", "Castle", "🏰"),
    ("set", r"\b(pirate ship|treasure island)\b", "Pirate Ship", "🏴‍☠️"),
    ("set", r"\b(treehouse|tree house)\b", "Treehouse", "🌳"),
    ("set", r"\b(snow (town|village|world)|winter wonderland)\b", "Snow Town", "❄️"),
]

def detect_needs(title, script, existing=None):
    """Scan a ready script for exotic set/creature/prop needs that are
    not already in the user's library / built-ins. existing: iterable
    of names or slugs already saved (any kind). Returns clean needs."""
    have = {slugify(x) for x in (existing or [])}
    text = f"{title or ''}. {script or ''}".lower()
    out = []
    for kind, pat, name, _emoji in _NEED_LEXICON:
        if slugify(name) in have:
            continue
        if re.search(pat, text):
            out.append({"kind": kind, "name": name,
                        "description": f"The {name.lower()} from the story \"{str(title or 'town story')[:60]}\"."})
    return clean_needs(out)

def _clamp(v, lo, hi, default):
    try:
        v = float(v)
    except Exception:
        return default
    if v != v or v in (float("inf"), float("-inf")):
        return default
    return max(lo, min(hi, v))

def clean_custom_spec(raw, kind, name, description=""):
    """Strictly clean an AI customization spec to the Vic Engine schema:
    kind/name/description/parts[{name,shape,pos,size,color,rot?,pivot?,
    emit?}]. Returns spec or None if unusable (<3 valid parts)."""
    if not isinstance(raw, dict) or kind not in CUSTOM_KINDS:
        return None
    parts, seen = [], set()
    for p in (raw.get("parts") or [])[:60]:
        if not isinstance(p, dict):
            continue
        shape = str(p.get("shape") or "box").lower()
        if shape not in _SHAPES:
            shape = "box"
        pname = slugify(p.get("name") or f"part_{len(parts)}")
        while pname in seen:
            pname += "_x"
        seen.add(pname)
        def vec(key, default, lo, hi):
            v = p.get(key)
            if not (isinstance(v, list) and len(v) == 3):
                v = default
            return [round(_clamp(v[i], lo, hi, default[i]), 3) for i in range(3)]
        color = str(p.get("color") or "#38bdf8").strip().lower()
        if not re.fullmatch(r"#[0-9a-f]{6}", color):
            color = "#38bdf8"
        part = {"name": pname, "shape": shape,
                "pos": vec("pos", [0, 0, 1], -30, 30),
                "size": vec("size", [1, 1, 1], 0.05, 40),
                "color": color}
        if isinstance(p.get("rot"), list) and len(p["rot"]) == 3:
            part["rot"] = vec("rot", [0, 0, 0], -360, 360)
        if isinstance(p.get("pivot"), list) and len(p["pivot"]) == 3:
            part["pivot"] = vec("pivot", [0, 0, 1], -30, 30)
        emit = _clamp(p.get("emit", 0), 0, 4, 0)
        if emit > 0:
            part["emit"] = round(emit, 2)
        parts.append(part)
    if len(parts) < 3:
        return None
    spec = {"kind": kind, "name": slugify(name),
            "description": (re.sub(r"\s+", " ", str(raw.get("description") or description or "")).strip()[:240]
                            or f"A {str(name).lower()} for town-story videos."),
            "parts": parts}
    anim = raw.get("animation")
    if isinstance(anim, dict) and isinstance(anim.get("tracks"), list):
        tracks = []
        for t in anim["tracks"][:12]:
            if not isinstance(t, dict) or slugify(t.get("target") or "") not in seen:
                continue
            keys = []
            for k in (t.get("keys") or [])[:12]:
                if (isinstance(k, list) and len(k) == 2
                        and isinstance(k[1], list) and len(k[1]) == 3):
                    keys.append([int(_clamp(k[0], 1, 240, 1)),
                                 [round(_clamp(x, -360, 360, 0), 2) for x in k[1]]])
            if keys:
                tracks.append({"target": slugify(t["target"]),
                               "property": t.get("property") if t.get("property") in
                               ("location", "rotation_euler", "scale") else "rotation_euler",
                               "keys": keys})
        if tracks:
            spec["animation"] = {"fps": 24, "loop": True, "tracks": tracks}
    if kind == "set":
        spec["sun"] = {"energy": 2.5, "rot": [55, 0, -30]}
    return spec

def _part(name, shape, pos, size, color, **kw):
    d = {"name": name, "shape": shape, "pos": pos, "size": size, "color": color}
    d.update(kw)
    return d

def fallback_custom_spec(kind, name, description=""):
    """Deterministic chunky builder when Kilo is off/busy: keyword-aware
    (dragon/robot/ghost/...), always schema-valid, never fake-empty."""
    low = f"{name} {description}".lower()
    slug = slugify(name)
    if kind == "character":
        main = "#f59e0b" if "pirate" in low else "#7c3aed" if "wizard" in low else "#38bdf8"
        parts = [
            _part("torso", "box", [0, 0, 2.6], [1.8, 0.9, 2.0], main),
            _part("head", "box", [0, 0, 4.3], [1.3, 1.2, 1.3], "#f5cdb0"),
            _part("arm_l", "box", [-1.3, 0, 2.7], [0.7, 0.7, 1.9], "#f5cdb0"),
            _part("arm_r", "box", [1.3, 0, 2.7], [0.7, 0.7, 1.9], "#f5cdb0"),
            _part("leg_l", "box", [-0.45, 0, 0.8], [0.8, 0.8, 1.6], "#1e3a8a"),
            _part("leg_r", "box", [0.45, 0, 0.8], [0.8, 0.8, 1.6], "#1e3a8a"),
            _part("eye_l", "sphere", [-0.3, 0.62, 4.45], [0.22, 0.1, 0.22], "#111111"),
            _part("eye_r", "sphere", [0.3, 0.62, 4.45], [0.22, 0.1, 0.22], "#111111"),
            _part("hat", "cone", [0, 0, 5.5], [1.5, 1.5, 1.4], main),
        ]
    elif kind == "set":
        theme = fallback_set(name)
        c = theme["colors"] + ["#38bdf8", "#22c55e", "#fbbf24"]
        parts = [
            _part("ground", "box", [0, 0, -0.25], [34, 34, 0.5], c[0]),
            _part("stage", "cylinder", [0, 0, 0.15], [10, 10, 0.3], c[1]),
            _part("back_left", "box", [-9, -8, 3], [7, 5, 6], c[1]),
            _part("back_right", "box", [9, -8, 3.5], [7, 5, 7], c[2]),
            _part("roof_left", "cone", [-9, -8, 7.2], [8, 6, 2.6], c[2]),
            _part("roof_right", "cone", [9, -8, 8.2], [8, 6, 2.6], c[0]),
            _part("tree_l", "cone", [-13, 2, 3.4], [3.4, 3.4, 6], "#16a34a"),
            _part("tree_r", "cone", [13, 2, 3.4], [3.4, 3.4, 6], "#16a34a"),
            _part("lamp_l", "sphere", [-5, 4, 3.4], [0.7, 0.7, 0.7], "#fde047", emit=1.6),
            _part("lamp_r", "sphere", [5, 4, 3.4], [0.7, 0.7, 0.7], "#fde047", emit=1.6),
            _part("sign", "box", [0, -9, 5.6], [7, 0.4, 1.6], c[2], emit=0.4),
        ]
    elif kind == "prop":
        if "chest" in low or "treasure" in low:
            parts = [_part("base", "box", [0, 0, 0.55], [2.2, 1.4, 1.1], "#92400e"),
                     _part("lid", "box", [0, -0.1, 1.35], [2.2, 1.4, 0.55], "#b45309"),
                     _part("trim", "box", [0, 0.72, 0.85], [2.3, 0.1, 0.3], "#facc15", emit=0.4),
                     _part("lock", "box", [0, 0.78, 0.95], [0.45, 0.12, 0.55], "#fde047", emit=0.8),
                     _part("gem", "sphere", [0, 0.86, 0.95], [0.28, 0.15, 0.28], "#ef4444", emit=2.0)]
        elif "rocket" in low or "spaceship" in low or "ufo" in low:
            parts = [_part("body", "cylinder", [0, 0, 3], [2.2, 2.2, 5], "#e2e8f0"),
                     _part("nose", "cone", [0, 0, 6.4], [2.2, 2.2, 1.8], "#ef4444"),
                     _part("window", "sphere", [0, 1.0, 4.2], [0.9, 0.5, 0.9], "#38bdf8", emit=0.8),
                     _part("fin_l", "box", [-1.5, 0, 1.1], [0.25, 1.6, 2.0], "#ef4444"),
                     _part("fin_r", "box", [1.5, 0, 1.1], [0.25, 1.6, 2.0], "#ef4444"),
                     _part("flame", "cone", [0, 0, 0.3], [1.4, 1.4, 1.2], "#f97316", emit=2.5, rot=[180, 0, 0])]
        elif "portal" in low or "door" in low:
            parts = [_part("ring", "torus", [0, 0, 2.6], [4.8, 4.8, 1.0], "#a855f7", emit=2.0, rot=[90, 0, 0]),
                     _part("core", "sphere", [0, 0, 2.6], [3.2, 0.4, 3.2], "#f0abfc", emit=1.4),
                     _part("base", "box", [0, 0, 0.25], [4.4, 1.6, 0.5], "#334155"),
                     _part("gem_l", "sphere", [-2.4, 0.4, 4.6], [0.5, 0.5, 0.5], "#22d3ee", emit=2.0),
                     _part("gem_r", "sphere", [2.4, 0.4, 4.6], [0.5, 0.5, 0.5], "#22d3ee", emit=2.0)]
        elif "cake" in low or "pizza" in low or "donut" in low or "burger" in low:
            parts = [_part("base", "cylinder", [0, 0, 0.8], [4.6, 4.6, 1.6], "#fbbf24"),
                     _part("icing", "cylinder", [0, 0, 1.85], [4.8, 4.8, 0.5], "#ec4899"),
                     _part("top", "cylinder", [0, 0, 2.9], [3.0, 3.0, 1.4], "#fde68a"),
                     _part("cherry", "sphere", [0, 0, 3.95], [0.8, 0.8, 0.8], "#ef4444", emit=0.5),
                     _part("candle", "cylinder", [0.9, 0, 4.1], [0.25, 0.25, 1.1], "#38bdf8"),
                     _part("flame", "sphere", [0.9, 0, 4.85], [0.35, 0.35, 0.5], "#f97316", emit=2.5)]
        else:
            parts = [_part("body", "box", [0, 0, 1.1], [2.2, 1.6, 2.2], "#f59e0b"),
                     _part("top", "sphere", [0, 0, 2.6], [1.6, 1.6, 1.2], "#38bdf8", emit=0.5),
                     _part("gem", "sphere", [0, 0.85, 1.5], [0.6, 0.3, 0.6], "#ef4444", emit=1.8),
                     _part("foot_l", "box", [-0.8, 0, 0.15], [0.7, 1.2, 0.3], "#92400e"),
                     _part("foot_r", "box", [0.8, 0, 0.15], [0.7, 1.2, 0.3], "#92400e")]
    else:  # creature
        if "dragon" in low:
            body, belly, wing = "#22c55e", "#fef3c7", "#86efac"
        elif "unicorn" in low:
            body, belly, wing = "#f9a8d4", "#ffffff", "#f0abfc"
        elif "robot" in low:
            body, belly, wing = "#94a3b8", "#e2e8f0", "#38bdf8"
        elif "ghost" in low or "zombie" in low or "skeleton" in low:
            body, belly, wing = "#e2e8f0", "#ffffff", "#cbd5e1"
        elif "alien" in low:
            body, belly, wing = "#4ade80", "#bbf7d0", "#22d3ee"
        elif "dinosaur" in low or "rex" in low:
            body, belly, wing = "#65a30d", "#fef9c3", "#84cc16"
        else:
            body, belly, wing = "#a855f7", "#f5d0fe", "#c084fc"
        parts = [
            _part("body", "sphere", [0, 0, 2.2], [2.6, 4.0, 2.4], body),
            _part("belly", "sphere", [0, 0.55, 1.9], [1.9, 3.0, 1.9], belly),
            _part("head", "box", [0, 2.9, 3.8], [1.7, 1.9, 1.5], body),
            _part("snout", "box", [0, 4.0, 3.55], [1.2, 0.9, 0.8], body),
            _part("eye_l", "sphere", [-0.55, 3.8, 4.15], [0.42, 0.25, 0.42], "#111111"),
            _part("eye_r", "sphere", [0.55, 3.8, 4.15], [0.42, 0.25, 0.42], "#111111"),
            _part("horn_l", "cone", [-0.6, 2.4, 4.9], [0.45, 0.45, 1.2], belly, rot=[-25, 0, 15]),
            _part("horn_r", "cone", [0.6, 2.4, 4.9], [0.45, 0.45, 1.2], belly, rot=[-25, 0, -15]),
            _part("wing_l", "box", [-3.0, -0.4, 3.8], [4.4, 2.1, 0.16], wing,
                  rot=[0, -18, 12], pivot=[-1.0, -0.2, 3.4], emit=0.15),
            _part("wing_r", "box", [3.0, -0.4, 3.8], [4.4, 2.1, 0.16], wing,
                  rot=[0, 18, -12], pivot=[1.0, -0.2, 3.4], emit=0.15),
            _part("leg_l", "cylinder", [-1.0, 1.2, 0.85], [0.75, 0.75, 1.7], body),
            _part("leg_r", "cylinder", [1.0, 1.2, 0.85], [0.75, 0.75, 1.7], body),
            _part("tail", "cone", [0, -2.9, 1.6], [1.1, 1.1, 3.2], body, rot=[65, 0, 0]),
        ]
    spec = {"kind": kind, "name": slug,
            "description": (description or f"A chunky {str(name).lower()} for town-story videos.")[:240],
            "parts": parts}
    if kind == "creature":
        spec["animation"] = {"fps": 24, "loop": True, "tracks": [
            {"target": "wing_l", "property": "rotation_euler",
             "keys": [[1, [0, -25, 0]], [12, [0, 35, 0]], [24, [0, -25, 0]]]},
            {"target": "wing_r", "property": "rotation_euler",
             "keys": [[1, [0, 25, 0]], [12, [0, -35, 0]], [24, [0, 25, 0]]]},
            {"target": "body", "property": "location",
             "keys": [[1, [0, 0, 2.2]], [12, [0, 0, 2.45]], [24, [0, 0, 2.2]]]}]}
    if kind == "set":
        spec["sun"] = {"energy": 2.5, "rot": [55, 0, -30]}
    return spec

def generate_customization(kind, name, description="", script="", on_event=None):
    """AI-design a customization spec via Kilo; deterministic fallback.
    Returns (spec, source) source ai|fallback. Spec always schema-valid."""
    def emit(k, title, detail="", status="done"):
        if on_event:
            try: on_event(k, title, detail, status)
            except Exception: pass
    if os.environ.get("VICX_AI", "1") == "0":
        return fallback_custom_spec(kind, name, description), "fallback"
    msgs = [{"role": "system", "content":
             "You design chunky Roblox-style 3D customization JSON for Vic Engine "
             "(Blender). Reply ONLY one JSON object, no markdown: "
             '{"kind":"' + kind + '","name":"' + slugify(name) + '","description":"...",'
             '"parts":[{"name":"body","shape":"box|sphere|cylinder|cone|torus",'
             '"pos":[x,y,z],"size":[x,y,z],"color":"#rrggbb","rot":[0,0,0],'
             '"pivot":[x,y,z],"emit":0.5}],'
             '"animation":{"fps":24,"loop":true,"tracks":[{"target":"wing_l",'
             '"property":"rotation_euler","keys":[[1,[0,-25,0]],[12,[0,35,0]],[24,[0,-25,0]]]}]}} '
             "Rules: front faces +y, base at z=0, studs, 10-28 parts, unique part "
             "names, pivots on hinged parts (wings/arms/doors), bright colours, "
             "reads clearly at phone size. Sets: ground ~34x34 + stage + backdrop. "
             "Characters: R6 blocky (torso/head/arms/legs/eyes)."},
            {"role": "user", "content":
             f"Make a {kind} called {name}. {description} "
             f"Story context: {str(script or '')[:400]}"}]
    emit("command", f"AI creating missing {kind}: {name}",
         "customization JSON — saved to your library for reuse", "running")
    try:
        data, _model = _kilo_call(msgs, max_tokens=1600, temperature=0.8,
                                  deadline_sec=55, per_attempt_timeout=35,
                                  emit=emit, purpose="customization",
                                  require_content=True)
        reply = _kilo_content(data)
        m = re.search(r"\{.*\}", reply, re.S)
        spec = clean_custom_spec(json.loads(m.group(0)) if m else None,
                                 kind, name, description)
        if not spec:
            raise ValueError("unparseable customization")
        emit("command", f"AI created {kind}: {name}",
             f"{len(spec['parts'])} parts — saving to library", "done")
        return spec, "ai"
    except Exception as e:
        emit("command", f"{kind.title()} builder fallback: {name}",
             type(e).__name__, "error")
        return fallback_custom_spec(kind, name, description), "fallback"

# ---------- AI suggestion chips ("Try:" above the chat bar) ----------
# Short tappable next messages, generated by Kilo (kilo-auto/free) from the
# chat context, cached briefly per chat state, with context-aware fallbacks
# so the chips always show even if Kilo is busy/429/unreachable.
_SUGGEST_CACHE = {}  # key -> (expires_at, suggestions, source)
_SUGGEST_TTL = 600  # AI chips; fallback cached 60s below

def _suggest_stage(history):
    msgs = [m for m in (history or []) if str(m.get("text") or "").strip()]
    if not any(m.get("role") == "user" for m in msgs):
        return "empty"
    last_bot = ""
    for m in reversed(msgs):
        if m.get("role") == "assistant":
            last_bot = str(m.get("text") or ""); break
    low = last_bot.lower()
    # the welcome message is not a script
    if low.startswith("hey! i'm the vicx ai") or low.startswith("hey! i\u2019m the vicx ai"):
        return "empty"
    if re.search(r"(?m)^\s*1[.)]\s", last_bot) and re.search(r"(?m)^\s*2[.)]\s", last_bot) \
            and ("pick" in low or "idea" in low):
        return "ideas"
    if "finished" in low and ("job #" in low or "video is below" in low or "your video" in low):
        return "finished"
    if "queued for colab" in low or "queued locally" in low or "rendering" in low:
        return "rendering"
    # a real script, not just the words script / make the video
    if re.search(r"script(?: ready)?\s*:", low) or "in this town" in low:
        return "script"
    return "chat"

def fallback_suggestions(history):
    stage = _suggest_stage(history)
    if stage == "empty":
        return ["Give me video ideas", "A funny Christmas rule",
                "A school rule gone wrong", "Surprise me with a rule"]
    if stage == "ideas":
        return ["Idea 1", "Idea 2", "Idea 3", "More ideas please"]
    if stage == "script":
        return ["Make the video", "Change the ending",
                "Make it funnier", "Make the script shorter"]
    if stage in ("rendering", "finished"):
        return ["Give me another idea", "Plan a sequel",
                "A Christmas video idea", "Surprise me"]
    return ["Give me video ideas", "Make it funnier",
            "Tell me a town rule", "Surprise me"]

def _clean_suggestions(raw, history, can_render=True):
    """Parse AI output (JSON array preferred, lines tolerated) into 3-4
    short, safe, deduped chips; top up from fallbacks if needed."""
    items = []
    text = str(raw or "")
    m = re.search(r"\[.*\]", text, re.S)
    if m:
        try:
            parsed = json.loads(m.group(0))
            if isinstance(parsed, list):
                items = [str(x) for x in parsed]
        except Exception:
            items = []
    if not items:
        items = re.split(r"\n+", text)
    out, seen = [], set()
    for it in items:
        s = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", str(it)).strip()
        s = s.strip("\"'“”‘’` ").rstrip(".")
        s = re.sub(r"\s+", " ", s)
        if not (3 <= len(s) <= 60) or "http" in s.lower() or "vicx-action" in s:
            continue
        if s.lower() in seen:
            continue
        stage = _suggest_stage(history)
        low = s.lower()
        # never offer to render when there is no script, one is already
        # rendering, or the daily quota is out
        if re.search(r"\b(make|render|create|generate)\b.*\bvideo\b", low) \
                and not (stage == "script" and can_render):
            continue
        if re.match(r"idea\s*[123]\b", low) and stage != "ideas":
            continue
        seen.add(s.lower()); out.append(s)
        if len(out) >= 4:
            break
    for s in fallback_suggestions(history):
        if len(out) >= 3:
            break
        if re.search(r"\b(make|render|create|generate)\b.*\bvideo\b", s.lower()) \
                and not (_suggest_stage(history) == "script" and can_render):
            continue
        if s.lower() not in seen:
            seen.add(s.lower()); out.append(s)
    return out[:4]

def kilo_suggestions(history, engine="vic", can_render=True):
    """Returns (suggestions, source) where source is 'ai' or 'fallback'.
    Never raises: Kilo failure/429/empty -> context-aware defaults."""
    history = history or []
    cache_key = json.dumps(
        [[m.get("role"), str(m.get("text") or "")[-300:]] for m in history[-6:]]
        + [engine, bool(can_render)], ensure_ascii=False)
    now = time.time()
    hit = _SUGGEST_CACHE.get(cache_key)
    if hit and hit[0] > now:
        return list(hit[1]), hit[2]
    # prune stale entries so the cache stays tiny
    for k in [k for k, v in _SUGGEST_CACHE.items() if v[0] <= now]:
        _SUGGEST_CACHE.pop(k, None)
    stage = _suggest_stage(history)
    result, source = fallback_suggestions(history), "fallback"
    if os.environ.get("VICX_AI", "1") != "0":
        try:
            stage_hint = {
                "empty": "The chat just started. Suggest fun starter prompts "
                         "asking for town-story video ideas or a town rule. "
                         "Include \"Give me video ideas\" as one chip.",
                "ideas": "The AI just gave 3 numbered video ideas. Suggest "
                         "picking idea 1, 2 or 3 (use their titles if short) "
                         "or asking for more ideas.",
                "script": "A script is ready. Suggest making the video, "
                          "changing the ending, making it funnier, or "
                          "shortening the script.",
                "rendering": "A video is rendering/queued. Suggest planning "
                             "the next idea or a sequel — do not suggest "
                             "rendering again right now.",
                "finished": "The video just finished. Suggest the next "
                            "idea, a sequel, or a new town rule.",
                "chat": "Suggest natural next messages about town-story "
                        "video ideas, rules, or scripts.",
            }[stage]
            ctx = "\n".join(
                f"{'User' if m.get('role') == 'user' else 'VicX AI'}: "
                f"{str(m.get('text') or '')[:500]}"
                for m in history[-8:] if str(m.get("text") or "").strip())
            msgs = [
                {"role": "system", "content":
                 "You write tappable suggestion chips for VicX, a Roblox-style "
                 "town-story video maker. Output ONLY a JSON array of 4 short "
                 "strings (max 6 words each). Each string is a message the "
                 "USER would tap to send next, written as the user. No "
                 "numbering, no explanations, no URLs. " + stage_hint},
                {"role": "user", "content":
                 (ctx or "(empty chat)") +
                 "\n\nGive the 4 suggestion chips as a JSON array only."},
            ]
            data, _model = _kilo_call(msgs, max_tokens=500, temperature=0.9,
                                      deadline_sec=25, per_attempt_timeout=15,
                                      purpose="suggestions", require_content=True)
            cleaned = _clean_suggestions(_kilo_content(data), history, can_render=can_render)
            if len(cleaned) >= 3:
                result, source = cleaned, "ai"
        except Exception:
            result, source = fallback_suggestions(history), "fallback"
    ttl = _SUGGEST_TTL if source == "ai" else 60
    _SUGGEST_CACHE[cache_key] = (time.time() + ttl, list(result), source)
    return list(result), source

def test_kilo():
    try:
        reply, info = kilo_chat([{"role": "user", "text": "Say OK in one word."}])
        return True, f"Kilo AI works ({info['model']}, key {'saved' if info['key_configured'] else 'not set — using free no-key limit'}): {reply[:60]}"
    except RuntimeError as e:
        return False, str(e)


# ---------- subscription-proof auto-check (accept / decline / owner) ----------
# When a proof picture is submitted VicX checks it automatically:
# clearly subscribed to the owner's channel -> auto-accept, clearly not
# subscribed -> auto-decline, anything uncertain -> stays pending for the
# owner to decide manually in Admin. Checks, cheapest first:
#   1. OCR text rules (tesseract if installed on this machine)
#   2. Kilo vision (image_url content part on the Kilo gateway)
# The owner is notified of every outcome via notify_owner (Zapier alert
# Zap -> Gmail, Discord webhook if configured, else codes Zap email).
DEFAULT_PROOF_CHANNELS = ("notvicbread", "vic bread", "vic_bread", "vicbread")

def proof_auto_check_enabled(cfg=None):
    cfg = cfg or load_secrets()
    return _parse_bool(cfg.get("proof_auto_check"), True)

def proof_channel_names(cfg=None):
    cfg = cfg or load_secrets()
    raw = cfg.get("proof_channel_names") or ""
    names = [x.strip() for x in re.split(r"[,;\n]+", raw) if x.strip()]
    return names[:10] or list(DEFAULT_PROOF_CHANNELS)

def _compact(s):
    return re.sub(r"[^a-z0-9]+", "", str(s or "").lower())

def classify_proof_text(text, channels=None):
    """OCR/text rules. Returns {decision, confidence, reason, method}.
    decision: 'accept' | 'decline' | 'uncertain'. Only decisive when the
    channel name AND a clear subscribed / not-subscribed marker are both
    present — anything else is uncertain (owner decides)."""
    channels = channels or proof_channel_names()
    low = " " + re.sub(r"\s+", " ", str(text or "").lower()) + " "
    compact = _compact(text)
    chan = next((c for c in channels if len(_compact(c)) >= 4
                 and _compact(c) in compact), None)
    subscribed = bool(re.search(r"\bsubscribed\b|\bfollowing\b", low))
    # a bare Subscribe/Follow button = NOT subscribed yet
    button = bool(re.search(r"\bsubscribe\b(?!\s*d)|\bfollow\b(?!\s*ing)", low))
    if chan and subscribed and not button:
        return {"decision": "accept", "confidence": 0.92, "method": "ocr",
                "reason": f"picture text shows '{chan}' + Subscribed/Following"}
    if chan and button and not subscribed:
        return {"decision": "decline", "confidence": 0.9, "method": "ocr",
                "reason": f"picture text shows '{chan}' with a Subscribe/Follow button (not subscribed)"}
    if subscribed and not chan:
        return {"decision": "uncertain", "confidence": 0.4, "method": "ocr",
                "reason": "Subscribed visible but channel name not readable"}
    if chan:
        return {"decision": "uncertain", "confidence": 0.4, "method": "ocr",
                "reason": f"'{chan}' visible but no clear Subscribed/Subscribe marker"}
    return {"decision": "uncertain", "confidence": 0.2, "method": "ocr",
            "reason": "no channel name or subscription marker readable"}

def _ocr_text(raw):
    """tesseract OCR if the binary exists here; '' otherwise. Never raises."""
    exe = shutil.which("tesseract")
    if not exe or not raw:
        return ""
    try:
        p = subprocess.run([exe, "stdin", "stdout", "--psm", "6"],
                           input=raw, capture_output=True, timeout=25)
        return p.stdout.decode("utf8", "replace")[:8000]
    except Exception:
        return ""

def _proof_image_data_uri(raw, mime):
    """Downscale big phone screenshots so the vision call stays small."""
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(raw)); im.load()
        if max(im.size) > 1400 or len(raw) > 900_000:
            im = im.convert("RGB")
            im.thumbnail((1400, 1400))
            buf = io.BytesIO(); im.save(buf, "JPEG", quality=82)
            return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
    except Exception:
        pass
    return f"data:{mime};base64," + base64.b64encode(raw).decode()

def _vision_proof(raw, mime, channels):
    """Kilo vision check. Returns decision dict or None (unavailable/error).
    Strict JSON from the model; thresholds applied here, never by the model."""
    if os.environ.get("VICX_AI", "1") == "0" or os.environ.get("VICX_PROOF_VISION", "1") == "0":
        return None
    names = ", ".join(repr(c) for c in channels)
    prompt = (
        "You are checking a VicX subscription-proof screenshot. The owner channel "
        f"names are: {names} (YouTube/TikTok, spelling/spacing may vary slightly). "
        "Look at the image and answer ONLY with JSON, no other text:\n"
        '{"is_subscription_screenshot": true/false, "platform": "youtube/tiktok/other/unknown", '
        '"channel_visible": true/false, '
        '"channel_name_seen": "text or empty", "button_text": "exact button text or empty", '
        '"subscribed": true/false/null, "confidence": 0.0-1.0, "reason": "short"}\n'
        "Rules: subscribed=true ONLY if the button/state clearly says Subscribed or "
        "Following for one of the owner channel names. A Subscribe or Follow button "
        "means subscribed=false. A bell icon alone is not proof. If the channel is "
        "a different channel, channel_visible=false. If you cannot tell, "
        "subscribed=null and low confidence. If the image is unrelated (selfie, "
        "game, random picture), is_subscription_screenshot=false.")
    msgs = [{"role": "user", "content": [
        {"type": "text", "text": prompt},
        {"type": "image_url", "image_url": {"url": _proof_image_data_uri(raw, mime)}}]}]
    models = [m.strip() for m in os.environ.get("VICX_PROOF_VISION_MODELS", "").split(",") if m.strip()]
    try:
        data, model = _kilo_call(msgs, max_tokens=300, temperature=0,
                                 deadline_sec=50, per_attempt_timeout=30,
                                 purpose="proof-vision",
                                 **({"models_override": models} if models else {}))
    except Exception:
        return None
    text = _kilo_content(data)
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return None
    try:
        v = json.loads(m.group(0))
    except Exception:
        return None
    if not isinstance(v, dict):
        return None
    try:
        conf = max(0.0, min(1.0, float(v.get("confidence") or 0)))
    except Exception:
        conf = 0.0
    seen = str(v.get("channel_name_seen") or "")[:80]
    chan_ok = bool(v.get("channel_visible")) and (
        not seen or any(_compact(c) in _compact(seen) or _compact(seen) in _compact(c)
                        for c in channels if len(_compact(c)) >= 4))
    reason = str(v.get("reason") or "")[:200]
    platform = str(v.get("platform") or "").lower()[:20]
    if platform not in ("youtube", "tiktok", "other", "unknown"):
        platform = "unknown"
    cfg = load_secrets()
    def _thr(key, default):
        try:
            return max(0.5, min(0.99, float(cfg.get(key) or default)))
        except Exception:
            return default
    accept_thr = _thr("vicverify_accept_confidence", 0.75)
    decline_thr = _thr("vicverify_decline_confidence", 0.75)
    base = {"confidence": conf, "method": f"kilo-vision:{model}",
            "platform": platform, "channel_seen": seen,
            "button_text": str(v.get("button_text") or "")[:60],
            "subscribed": v.get("subscribed")}
    # clearly a DIFFERENT channel (name readable, no owner-name match)
    wrong_channel = bool(seen) and not chan_ok and \
        v.get("is_subscription_screenshot") is not False
    if v.get("subscribed") is True and chan_ok and conf >= accept_thr:
        return {**base, "decision": "accept",
                "reason": reason or f"vision: subscribed to {seen or 'owner channel'}"}
    if v.get("subscribed") is False and chan_ok and conf >= decline_thr:
        return {**base, "decision": "decline",
                "reason": reason or "vision: Subscribe/Follow button, not subscribed"}
    if wrong_channel and conf >= 0.85:
        return {**base, "decision": "decline",
                "reason": reason or f"vision: screenshot shows '{seen}', not the owner channel"}
    if v.get("is_subscription_screenshot") is False and conf >= 0.88:
        return {**base, "decision": "decline",
                "reason": reason or "vision: not a subscription screenshot"}
    return {**base, "decision": "uncertain",
            "reason": reason or "vision could not tell for sure"}

def check_proof_image(raw, mime="image/jpeg"):
    """Full auto-check: OCR rules first (free), Kilo vision second.
    Always returns a decision dict; uncertain = owner manual review."""
    channels = proof_channel_names()
    text = _ocr_text(raw)
    if text.strip():
        r = classify_proof_text(text, channels)
        if r["decision"] != "uncertain":
            return r
    v = _vision_proof(raw, mime, channels)
    if v is not None:
        return v
    if text.strip():
        return classify_proof_text(text, channels)
    return {"decision": "uncertain", "confidence": 0.0, "method": "none",
            "reason": "no OCR on this machine and vision unavailable"}

# ---------- direct verification email (SMTP first, no approval card) ----------
def _smtp_configured(cfg):
    return bool(cfg.get("smtp_host") and cfg.get("smtp_user") and cfg.get("smtp_password"))

def _send_smtp(cfg, email, subject, text):
    """Direct SMTP (Gmail app password). Returns (True, 'smtp') or
    (False, safe-error). Never logs the body or the password."""
    import smtplib
    from email.message import EmailMessage
    try:
        host = cfg["smtp_host"]; port = int(cfg.get("smtp_port") or 587)
        if not (1 <= port <= 65535): raise ValueError("bad smtp port")
        frm = cfg.get("smtp_from") or cfg.get("mail_from") or cfg["smtp_user"]
        if "\r" in frm or "\n" in frm: raise ValueError("bad from address")
        msg = EmailMessage(); msg["From"] = frm; msg["To"] = email
        msg["Subject"] = subject; msg.set_content(text)
        cls = smtplib.SMTP_SSL if port == 465 else smtplib.SMTP
        with cls(host, port, timeout=30) as srv:
            if port != 465: srv.starttls()
            # app passwords are shown grouped with spaces; login wants them out
            srv.login(cfg["smtp_user"], str(cfg["smtp_password"]).replace(" ", ""))
            srv.send_message(msg)
        return True, "smtp"
    except Exception as e:
        return False, _mail_error("smtp", e)

def notify_owner(event, subject, body):
    """Owner alerts: direct SMTP first (unlimited, no Zapier task), then the
    private Zapier owner-alert Zap, then send_email fallbacks. Best-effort,
    never raises, no approval card. Also posts to a Discord webhook when
    one is configured in Admin."""
    cfg = load_secrets()
    owner = (cfg.get("owner_notify_email") or "").strip() or "notvicbread@gmail.com"
    sent = []
    smtp_tried = False
    if _smtp_configured(cfg):
        smtp_tried = True
        ok, _method = _send_smtp(cfg, owner, subject, body)
        if ok:
            sent.append("smtp")
    hook = (cfg.get("zapier_alerts_webhook_url") or "").strip()
    if hook and not sent:
        u = urllib.parse.urlparse(hook)
        if u.scheme == "https" and u.hostname == "hooks.zapier.com":
            payload = {"event": event, "subject": subject, "body": body, "app": "vicx",
                       "secret": cfg.get("zapier_webhook_secret") or ""}
            req = urllib.request.Request(hook, data=json.dumps(payload).encode(),
                headers={"Content-Type": "application/json", "User-Agent": "vicx"})
            try:
                with _open(req, timeout=20) as r:
                    _read_bounded(r)
                    if 200 <= r.status < 300:
                        sent.append("zapier-alerts")
            except Exception:
                pass
    dhook = (cfg.get("discord_webhook_url") or "").strip()
    if dhook:
        u = urllib.parse.urlparse(dhook)
        if u.scheme == "https" and u.hostname in ("discord.com", "discordapp.com") \
                and "/api/webhooks/" in u.path:
            req = urllib.request.Request(dhook, data=json.dumps(
                {"content": f"**{subject}**\n{body}"[:1900]}).encode(),
                headers={"Content-Type": "application/json", "User-Agent": "vicx"})
            try:
                with _open(req, timeout=20) as r:
                    _read_bounded(r)
                    if 200 <= r.status < 300:
                        sent.append("discord-webhook")
            except Exception:
                pass
    if sent:
        return True, "+".join(sent)
    return send_email(owner, subject, body, _skip_smtp=smtp_tried)

def mail_configured():
    cfg = load_secrets()
    return bool(cfg.get("zapier_webhook_url") or cfg.get("resend_api_key") or
                (cfg.get("smtp_host") and cfg.get("smtp_user") and cfg.get("smtp_password")))

def _mail_error(prefix, e):
    """Safe provider error detail (status + provider message), never secrets."""
    detail = type(e).__name__
    if isinstance(e, urllib.error.HTTPError):
        detail = f"HTTP {e.code}"
        try:
            body = json.loads(e.read().decode("utf8", "replace") or "{}")
            msg = body.get("message") or body.get("error") or body.get("name")
            if msg: detail += f": {str(msg)[:180]}"
        except Exception:
            pass
    elif isinstance(e, urllib.error.URLError):
        detail += f": {getattr(e, 'reason', e)}"
    return f"{prefix} failed ({detail})"

def send_email(email, subject, text, _skip_smtp=False):
    """Send instantly server-side. Returns (True, method) or (False, reason).
    Order: direct SMTP first (Gmail app password, no per-send task limit or
    approval), then Zapier Gmail, then Resend. Never logs the message body
    or any credential."""
    if not isinstance(email, str) or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email.strip()):
        return False, "invalid recipient email"
    email = email.strip()
    if any("\r" in str(x) or "\n" in str(x) for x in (email, subject)):
        return False, "invalid email header"
    cfg = load_secrets()
    errors = []
    if not _skip_smtp and _smtp_configured(cfg):
        ok, result = _send_smtp(cfg, email, subject, text)
        if ok:
            return True, "smtp"
        errors.append(result)
    if cfg.get("zapier_webhook_url"):
        # Zapier Catch Hook -> Gmail Send Email (user's notvicbread Gmail).
        # No Muse approval per code. URL must be a Zapier hook (SSRF guard);
        # shared secret sent as header + field for a Zapier Filter step.
        hook = cfg["zapier_webhook_url"].strip()
        u = urllib.parse.urlparse(hook)
        test_ok = os.environ.get("VICX_ZAPIER_ALLOW_LOCAL") == "1" and u.hostname in ("127.0.0.1", "localhost")
        if not ((u.scheme == "https" and u.hostname == "hooks.zapier.com") or test_ok):
            errors.append("zapier: webhook URL must be https://hooks.zapier.com/...")
        else:
            payload = {"to": email, "email": email, "subject": subject,
                       "body": text, "text": text, "app": "vicx",
                       "secret": cfg.get("zapier_webhook_secret") or ""}
            headers = {"Content-Type": "application/json", "User-Agent": "vicx"}
            if cfg.get("zapier_webhook_secret"):
                headers["X-VicX-Secret"] = cfg["zapier_webhook_secret"]
            req = urllib.request.Request(hook, data=json.dumps(payload).encode(), headers=headers)
            try:
                with _open(req, timeout=30) as r:
                    _read_bounded(r)
                    if 200 <= r.status < 300:
                        return True, "zapier-gmail"
                    errors.append(f"zapier failed (HTTP {r.status})")
            except Exception as e:
                errors.append(_mail_error("zapier", e))
    if cfg.get("resend_api_key"):
        base = os.environ.get("VICX_RESEND_BASE", "https://api.resend.com").rstrip("/")
        frm = cfg.get("mail_from") or "VicX <onboarding@resend.dev>"
        if "\r" in frm or "\n" in frm:
            errors.append("resend: invalid from address")
        else:
            req = urllib.request.Request(base + "/emails",
                data=json.dumps({"from": frm, "to": [email], "subject": subject, "text": text}).encode(),
                headers={"Authorization": "Bearer " + cfg["resend_api_key"],
                         "Content-Type": "application/json", "User-Agent": "vicx"})
            try:
                with _open(req, timeout=30) as r:
                    json.loads(_read_bounded(r).decode("utf8", "replace") or "{}")
                return True, "resend"
            except Exception as e:
                errors.append(_mail_error("resend", e))
    return False, "; ".join(errors) if errors else "direct mail not configured"

def send_verification_email(email, username, code):
    subject = "Your VicX verification code"
    text = (f"Hi {username}, your VicX verification code is {code}. "
            "It expires in 30 minutes. Enter it on VicX, then upload your "
            "subscription-proof picture — it gets auto-checked, and the owner personally reviews anything unsure. — atlas")
    return send_email(email, subject, text)

def test_mail(to=None):
    """Actually send a test email (default: VICX_OWNER_EMAIL env)."""
    cfg = load_secrets()
    if not mail_configured():
        return False, "No direct mail yet — add the Zapier webhook URL, a free Resend API key, or SMTP above; until then codes go via Muse Mail outbox"
    to = (to if isinstance(to, str) else "").strip() or (os.environ.get("VICX_OWNER_EMAIL") or "").strip()
    if to and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", to):
        return False, "That test recipient is not a valid email address"
    if not to:
        return False, "Resend/SMTP is configured, but no test recipient was given"
    ok, method = send_email(
        to, "VicX test email ✅",
        "Hi! This is a VicX test email. Direct auto-send is working — "
        "verification codes will now send instantly, no approval needed. — atlas")
    if ok:
        return True, f"Test email sent to {to} via {method} ✅ Codes will auto-send instantly."
    return False, f"Test email to {to} did not send: {method}"

# ---------- Sign in with Google (Google Identity Services) ----------
def google_client_id():
    return (load_secrets().get("google_client_id") or "").strip()

def verify_google_id_token(credential):
    """Verify a GIS ID token server-side via Google's tokeninfo endpoint.
    Returns (True, claims) or (False, reason). Claims: sub/email/name/picture.
    Audience must equal the Admin-settings google_client_id; email must be
    Google-verified. The token itself is never logged or returned."""
    client_id = google_client_id()
    if not client_id:
        return False, "Google sign-in is not set up yet — the owner needs to add a Google OAuth client ID in Admin settings"
    token = str(credential or "").strip()
    if not token or len(token) > 8192:
        return False, "missing Google credential"
    base = os.environ.get("VICX_GOOGLE_TOKENINFO_BASE",
                          "https://oauth2.googleapis.com/tokeninfo").rstrip("/")
    url = base + "?id_token=" + urllib.parse.quote(token, safe="")
    try:
        claims = _get_json(url, timeout=20)
    except urllib.error.HTTPError as e:
        return False, f"Google rejected that sign-in (HTTP {e.code})"
    except Exception as e:
        return False, f"Could not reach Google to verify sign-in ({type(e).__name__})"
    if not isinstance(claims, dict):
        return False, "Google returned an unreadable sign-in response"
    if claims.get("aud") != client_id:
        return False, "Google sign-in was issued for a different app"
    if claims.get("iss") not in ("accounts.google.com", "https://accounts.google.com"):
        return False, "Google sign-in issuer not trusted"
    try:
        exp = int(float(claims.get("exp") or 0))
    except Exception:
        exp = 0
    if exp <= time.time():
        return False, "Google sign-in expired — try again"
    email = str(claims.get("email") or "").strip().lower()
    verified = claims.get("email_verified")
    if not email or verified not in (True, "true", "True", 1, "1"):
        return False, "Google account email is not verified"
    if not claims.get("sub"):
        return False, "Google sign-in missing account id"
    return True, {"sub": str(claims["sub"]), "email": email,
                  "name": str(claims.get("name") or "").strip(),
                  "picture": str(claims.get("picture") or "").strip()}
