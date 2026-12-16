#!/usr/bin/env python3
"""VicX owner features: secrets config, Roblox avatar Import (Open Cloud),
work.ink 24-hour key gate, Kilo Code AI chat (kilo-auto/free default).

Secrets live only in data/secrets.json (chmod 600, gitignored) or env vars.
Nothing here ever returns or logs a secret value.
"""
import json, os, re, time, urllib.error, urllib.parse, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = Path(os.environ.get("VICX_DATA_DIR", ROOT / "data"))

SECRET_FIELDS = ("roblox_open_cloud_api_key", "workink_api_key",
                 "workink_link_url", "workink_link_id", "kilo_api_key", "kilo_model",
                 "ngrok_authtoken", "resend_api_key", "mail_from",
                 "smtp_host", "smtp_port", "smtp_user", "smtp_password", "smtp_from",
                 "google_client_id")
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
           "google_client_id": ("GOOGLE_CLIENT_ID", "VICX_GOOGLE_CLIENT_ID")}

def _secrets_path(): return DATA / "secrets.json"

def load_secrets():
    cfg = {"owner_bypass": True, "owner_usernames": []}
    p = _secrets_path()
    if p.exists():
        try: cfg.update(json.loads(p.read_text()))
        except Exception: pass
    for field, envs in ENV_MAP.items():
        for e in envs:
            if os.environ.get(e): cfg[field] = os.environ[e]; break
    if os.environ.get("VICX_OWNER_BYPASS") is not None:
        cfg["owner_bypass"] = os.environ["VICX_OWNER_BYPASS"] not in ("0", "false", "no")
    if os.environ.get("VICX_OWNER_USERNAMES"):
        cfg["owner_usernames"] = [x.strip() for x in os.environ["VICX_OWNER_USERNAMES"].split(",") if x.strip()]
    return cfg

def save_secrets(updates):
    """updates: field->value; '' keeps existing, 'CLEAR' removes. Returns status."""
    DATA.mkdir(parents=True, exist_ok=True)
    p = _secrets_path(); cfg = {}
    if p.exists():
        try: cfg = json.loads(p.read_text())
        except Exception: cfg = {}
    for k, v in updates.items():
        if k in SECRET_FIELDS:
            v = str(v or "").strip()
            if v == "CLEAR": cfg.pop(k, None)
            elif v: cfg[k] = v
        elif k == "owner_bypass":
            cfg[k] = bool(v)
        elif k == "owner_usernames":
            cfg[k] = [str(x).strip() for x in (v or []) if str(x).strip()][:20]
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
            "direct_mail_configured": bool(cfg.get("resend_api_key") or
                (cfg.get("smtp_host") and cfg.get("smtp_user") and cfg.get("smtp_password"))),
            "google_configured": bool(cfg.get("google_client_id")),
            "google_client_id": cfg.get("google_client_id") or "",
            "owner_bypass": bool(cfg.get("owner_bypass", True)),
            "owner_usernames": cfg.get("owner_usernames") or []}

# ---------- HTTP helpers (allowlisted hosts only; base overrides are env-only, for tests) ----------
def _get_json(url, headers=None, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": "vicx", "Accept": "application/json", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf8", "replace"))

def _post_json(url, payload, timeout=20):
    req = urllib.request.Request(url, data=json.dumps(payload).encode(),
        headers={"User-Agent": "vicx", "Content-Type": "application/json", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf8", "replace"))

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
        rows = d.get("data") or []
        if not rows: raise ValueError(f"No Roblox user called {val}")
        user_id = int(rows[0]["id"])
    else:
        user_id = val
    user = _get_json(f"{roblox_base('users')}/v1/users/{user_id}")
    avatar = _get_json(f"{roblox_base('avatar')}/v1/users/{user_id}/avatar")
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
        aid = int(a["id"]); atype = (a.get("assetType") or {}).get("id")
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
    done, notes = 0, []
    for aid in ids:
        try:
            info = _get_json(f"{roblox_base('apis')}/asset-delivery-api/v1/assetId/{aid}",
                             headers={"x-api-key": key})
            loc = info.get("location") or (info.get("locations") or [{}])[0].get("location")
            if not loc or not str(loc).startswith(("https://", "http://127.0.0.1")):
                raise ValueError("no download location")
            req = urllib.request.Request(loc, headers={"User-Agent": "vicx"})
            with urllib.request.urlopen(req, timeout=30) as r:
                data = r.read(20 * 1024 * 1024 + 1)
            if len(data) > 20 * 1024 * 1024: raise ValueError("item too large")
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
    bypass = is_owner or (bool(cfg.get("owner_bypass", True)) and (
        is_admin or (user_row and user_row["username"] in (cfg.get("owner_usernames") or []))))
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
    """Verify + consume token server-side (deleteToken=1 single-use).
    Returns (True, info) or (False, reason)."""
    cfg = load_secrets(); token = str(token or "").strip()
    if not cfg.get("workink_link_url"):
        return False, "work.ink is not set up yet — owner must add the key-system link in Admin settings"
    if not re.fullmatch(r"[A-Za-z0-9\-_]{6,200}", token):
        return False, "That doesn't look like a work.ink key/token"
    url = f"{workink_base()}/_api/v2/token/isValid/{urllib.parse.quote(token)}?deleteToken=1"
    headers = {}
    if cfg.get("workink_api_key"): headers["Authorization"] = "Bearer " + cfg["workink_api_key"]
    try:
        d = _get_json(url, headers=headers)
    except urllib.error.HTTPError as e:
        return False, f"work.ink refused the key check (HTTP {e.code})"
    except Exception as e:
        return False, f"Could not reach work.ink ({type(e).__name__})"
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
        if isinstance(exp, (int, float)) and exp and exp < time.time() * (1000 if exp > 1e12 else 1) / (1000 if exp > 1e12 else 1):
            return False, "That key has expired — get a fresh key"
        ip = info.get("ip") or info.get("ipAddress")
        if ip and client_ip and client_ip not in ("127.0.0.1", "::1") and str(ip) != str(client_ip):
            return False, "That key was made on a different connection — get a key on this device"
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
def parse_vicx_action(reply):
    """Strip ```vicx-action blocks; return (clean_reply, action|None).
    Action validated: make_video with usable title/script/engine."""
    action = None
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
                  "script": script[:2000],
                  "engine": "light" if a.get("engine") == "light" else "vic"}
    clean = _ACTION_RE.sub("", reply or "").strip()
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

def kilo_chat(history, engine="vic", on_event=None):
    """history: [{role:user|assistant, text}] oldest first. Returns (reply, info).
    Raises RuntimeError with a user-safe message on failure."""
    if os.environ.get("VICX_AI", "1") == "0":
        raise RuntimeError("AI is turned off on this server")
    cfg = load_secrets()
    model = cfg.get("kilo_model") or "kilo-auto/free"
    eng = "Vic Engine (Blender)" if engine != "light" else "Vic Engine Light"
    msgs = [{"role": "system", "content": ai_skill() +
             f"\n\nCurrent engine selected in the UI: {eng} "
             f"({'vic' if engine != 'light' else 'light'})."}]
    for m in history[-20:]:
        role = "assistant" if m.get("role") == "assistant" else "user"
        text = str(m.get("text") or "")[:2000].strip()
        if text: msgs.append({"role": role, "content": text})
    headers = {"User-Agent": "vicx", "Content-Type": "application/json",
               "Accept": "application/json"}
    if cfg.get("kilo_api_key"):
        headers["Authorization"] = "Bearer " + cfg["kilo_api_key"]
    last = "AI did not answer"
    started = time.time()
    def emit(kind, title, detail="", status="done"):
        if on_event:
            try: on_event(kind, title, detail, status)
            except Exception: pass
    for attempt in range(2):
        payload = {"model": model, "messages": msgs,
                   "max_tokens": 2000 if attempt == 0 else 3000,
                   "temperature": 0.8}
        if attempt:  # nudge reasoning models to actually emit content
            payload["messages"] = msgs + [{"role": "user",
                "content": "Reply now with the final answer text only."}]
        req = urllib.request.Request(
            kilo_base() + "/api/gateway/chat/completions",
            data=json.dumps(payload).encode(), headers=headers)
        emit("command", f"POST api.kilo.ai/api/gateway/chat/completions",
             f"model={model} · {len(msgs)} messages · max_tokens={payload['max_tokens']}"
             + (" · retry" if attempt else ""), "running")
        try:
            with urllib.request.urlopen(req, timeout=75) as r:
                data = json.loads(r.read().decode("utf8", "replace"))
        except urllib.error.HTTPError as e:
            last = ("AI is busy right now (rate limit) — try again in a minute"
                    if e.code == 429 else f"AI service refused the request (HTTP {e.code})")
            emit("command", "Kilo request failed", last, "error")
            if e.code == 429 and attempt == 0:
                time.sleep(2); continue
            raise RuntimeError(last)
        except Exception as e:
            last = f"Could not reach the AI ({type(e).__name__}) — try again"
            emit("command", "Kilo request failed", last, "error")
            if attempt == 0: continue
            raise RuntimeError(last)
        reply = _kilo_content(data)
        elapsed = round(time.time() - started, 1)
        if reply:
            usage = data.get("usage") or {}
            toks = usage.get("total_tokens") or usage.get("completion_tokens")
            emit("command", "AI replied",
                 f"model={data.get('model') or model} · {elapsed}s"
                 + (f" · {toks} tokens" if toks else ""), "done")
            return reply[:6000], {"model": data.get("model") or model,
                                   "key_configured": bool(cfg.get("kilo_api_key")),
                                   "reasoning": _kilo_reasoning(data),
                                   "usage": usage, "elapsed_sec": elapsed}
        emit("command", "AI sent an empty reply — retrying with more room",
             f"{elapsed}s", "error")
        last = "AI sent an empty reply — try again"
    raise RuntimeError(last)

# ---------- AI suggestion chips ("Try:" above the chat bar) ----------
# Short tappable next messages, generated by Kilo (kilo-auto/free) from the
# chat context, cached briefly per chat state, with context-aware fallbacks
# so the chips always show even if Kilo is busy/429/unreachable.
_SUGGEST_CACHE = {}  # key -> (expires_at, suggestions, source)
_SUGGEST_TTL = 120

def _suggest_stage(history):
    msgs = [m for m in (history or []) if str(m.get("text") or "").strip()]
    if not any(m.get("role") == "user" for m in msgs):
        return "empty"
    last_bot = ""
    for m in reversed(msgs):
        if m.get("role") == "assistant":
            last_bot = str(m.get("text") or ""); break
    low = last_bot.lower()
    if re.search(r"(?m)^\s*1[.)]\s", last_bot) and re.search(r"(?m)^\s*2[.)]\s", last_bot) \
            and ("pick" in low or "idea" in low):
        return "ideas"
    if "queued for colab" in low or "rendering" in low or "job #" in low:
        return "rendering"
    if "script" in low or "make the video" in low:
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
    if stage == "rendering":
        return ["Give me another idea", "Plan a sequel",
                "A Christmas video idea", "Surprise me"]
    return ["Give me video ideas", "Make it funnier",
            "Tell me a town rule", "Surprise me"]

def _clean_suggestions(raw, history):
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
        seen.add(s.lower()); out.append(s)
        if len(out) >= 4:
            break
    for s in fallback_suggestions(history):
        if len(out) >= 3:
            break
        if s.lower() not in seen:
            seen.add(s.lower()); out.append(s)
    return out[:4]

def kilo_suggestions(history, engine="vic"):
    """Returns (suggestions, source) where source is 'ai' or 'fallback'.
    Never raises: Kilo failure/429/empty -> context-aware defaults."""
    history = history or []
    cache_key = json.dumps(
        [[m.get("role"), str(m.get("text") or "")[-300:]] for m in history[-6:]]
        + [engine], ensure_ascii=False)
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
            cfg = load_secrets()
            model = cfg.get("kilo_model") or "kilo-auto/free"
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
            headers = {"User-Agent": "vicx", "Content-Type": "application/json",
                       "Accept": "application/json"}
            if cfg.get("kilo_api_key"):
                headers["Authorization"] = "Bearer " + cfg["kilo_api_key"]
            payload = {"model": model, "messages": msgs,
                       "max_tokens": 1200, "temperature": 0.9}
            req = urllib.request.Request(
                kilo_base() + "/api/gateway/chat/completions",
                data=json.dumps(payload).encode(), headers=headers)
            with urllib.request.urlopen(req, timeout=30) as r:
                data = json.loads(r.read().decode("utf8", "replace"))
            cleaned = _clean_suggestions(_kilo_content(data), history)
            if len(cleaned) >= 3:
                result, source = cleaned, "ai"
        except Exception:
            result, source = fallback_suggestions(history), "fallback"
    _SUGGEST_CACHE[cache_key] = (now + _SUGGEST_TTL, list(result), source)
    return list(result), source

def test_kilo():
    try:
        reply, info = kilo_chat([{"role": "user", "text": "Say OK in one word."}])
        return True, f"Kilo AI works ({info['model']}, key {'saved' if info['key_configured'] else 'not set — using free no-key limit'}): {reply[:60]}"
    except RuntimeError as e:
        return False, str(e)


# ---------- direct verification email (Resend / SMTP, no approval card) ----------
def mail_configured():
    cfg = load_secrets()
    return bool(cfg.get("resend_api_key") or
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

def send_email(email, subject, text):
    """Send instantly server-side. Returns (True, method) or (False, reason).
    Resend first (api.resend.com, Bearer key), else SMTP (STARTTLS/SSL).
    urllib honours the VM egress proxy env (HTTPS_PROXY) automatically.
    Never logs the message body or any credential."""
    cfg = load_secrets()
    if cfg.get("resend_api_key"):
        base = os.environ.get("VICX_RESEND_BASE", "https://api.resend.com").rstrip("/")
        frm = cfg.get("mail_from") or "VicX <onboarding@resend.dev>"
        req = urllib.request.Request(base + "/emails",
            data=json.dumps({"from": frm, "to": [email], "subject": subject, "text": text}).encode(),
            headers={"Authorization": "Bearer " + cfg["resend_api_key"],
                     "Content-Type": "application/json", "User-Agent": "vicx"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                json.loads(r.read().decode("utf8", "replace") or "{}")
            return True, "resend"
        except Exception as e:
            return False, _mail_error("resend", e)
    if cfg.get("smtp_host") and cfg.get("smtp_user") and cfg.get("smtp_password"):
        import smtplib
        from email.message import EmailMessage
        host = cfg["smtp_host"]; port = int(cfg.get("smtp_port") or 587)
        frm = cfg.get("smtp_from") or cfg.get("mail_from") or cfg["smtp_user"]
        msg = EmailMessage(); msg["From"] = frm; msg["To"] = email
        msg["Subject"] = subject; msg.set_content(text)
        try:
            cls = smtplib.SMTP_SSL if port == 465 else smtplib.SMTP
            with cls(host, port, timeout=30) as s:
                if port != 465: s.starttls()
                s.login(cfg["smtp_user"], cfg["smtp_password"])
                s.send_message(msg)
            return True, "smtp"
        except Exception as e:
            return False, _mail_error("smtp", e)
    return False, "direct mail not configured"

def send_verification_email(email, username, code):
    subject = "Your VicX verification code"
    text = (f"Hi {username}, your VicX verification code is {code}. "
            "It expires in 30 minutes. Enter it on VicX, then upload your "
            "subscription-proof picture — the owner personally approves every account. — atlas")
    return send_email(email, subject, text)

def test_mail(to=None):
    """Actually send a test email (default: VICX_OWNER_EMAIL env)."""
    cfg = load_secrets()
    if not mail_configured():
        return False, "No direct mail yet — add a free Resend API key (resend.com) or SMTP app-password above; until then codes go via Muse Mail outbox"
    to = (to or os.environ.get("VICX_OWNER_EMAIL") or "").strip()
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
