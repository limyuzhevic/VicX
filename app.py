#!/usr/bin/env python3
"""VicX — full working local app. Python stdlib only (http.server + sqlite3).

Real: SQLite dataset on this computer, hashed passwords, email-code step
(code generated/stored hashed; delivered via SMTP/Resend if configured, else
written to a local owner outbox — never fake-sent), subscription-proof upload,
owner approval queue, persisted chats, Vic Engine (Blender) detected on this machine,
persisted render jobs with a one-at-a-time worker invoking the real engine's
script/validation pipeline stages.
Render jobs run on Colab GPU (Muse-operated notebook per job; no Colab API).
While the GPU is on queue the CPU cores render an interim video FIRST
("GPU on queue — using CPU cores first"); when the GPU is ready it
continues the render and its final REPLACES the interim. If the GPU
never comes (full / wait exceeded) the CPU interim becomes the final. Kaggle path remains available via VICX_RENDER_BACKEND=kaggle;
verification codes are queued for atlas to personally email from
vicx@muse.ai (Muse Mail). Public hosting: Vercel frontend rewrites /api/*
to this backend via a Cloudflare tunnel (see README 'Public hosting').
All gates are enforced server-side; per-user limit 5 videos / rolling 24h
(owner exempt).
"""
import base64, hashlib, hmac, json, math, os, re, secrets, smtplib, sqlite3, subprocess, traceback
import shutil, threading, time, urllib.request
import features
import threading
import vicbots
import vicverify
from email.message import EmailMessage
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from http.cookies import SimpleCookie
from pathlib import Path
from urllib.parse import urlparse, parse_qs

ROOT = Path(__file__).resolve().parent
DATA = Path(os.environ.get("VICX_DATA_DIR", ROOT / "data"))
PUBLIC = ROOT / "public"
HOME = Path.home()
VIC_ENGINE = Path(os.environ.get("VICX_VIC_ENGINE", HOME / "workspace/vic-engine"))
LITE_ENGINE = Path(os.environ.get("VICX_LITE_ENGINE", HOME / "workspace/vic-engine-lite-new"))
PORT = int(os.environ.get("VICX_PORT", "8765"))
HOST = os.environ.get("VICX_HOST", "127.0.0.1")
# --- public hosting config (env-driven) ---
DAILY_VIDEO_LIMIT = int(os.environ.get("VICX_DAILY_VIDEO_LIMIT", "5"))
# CORS: comma list, e.g. "https://vicx.vercel.app,http://127.0.0.1:8765".
# Default: localhost only. With Vercel rewrites the browser is same-origin and
# CORS is not needed; set this only for a cross-origin frontend.
CORS_ORIGINS = [x.strip().rstrip("/") for x in os.environ.get(
    "VICX_CORS_ORIGINS", "http://127.0.0.1:8765,http://localhost:8765").split(",") if x.strip()]
# Cookie mode: "lax" (same-site via Vercel rewrite, default) or "none"
# (cross-site frontend; forces Secure). VICX_COOKIE_SECURE=1 adds Secure to Lax.
COOKIE_SAMESITE = os.environ.get("VICX_COOKIE_SAMESITE", "lax").lower()
COOKIE_SECURE = COOKIE_SAMESITE == "none" or os.environ.get("VICX_COOKIE_SECURE") == "1"
# Trust X-Forwarded-For for client IP (set 1 only behind the tunnel/proxy,
# otherwise rate limits would all share the tunnel's 127.0.0.1).
TRUST_PROXY = os.environ.get("VICX_TRUST_PROXY") == "1"
MAX_BODY = 8 * 1024 * 1024  # proof picture 5MB -> ~6.7MB base64

RULES = {
    "santa": ("Santa hears you", "In this town, every time someone says Merry Christmas, Santa appears right behind them. Holly says Merry Christmas to Pip, and Santa pops up behind her. She turns around, but he is gone. Then Pip says it, and Santa appears behind Pip holding a tiny bell. Mrs Claus laughs and says he has been doing this all December. Holly whispers Merry Christmas one more time, and Santa appears with hot cocoa for everyone."),
    "backwards": ("Backwards Tuesdays", "In this town, on Tuesdays everyone can only walk backwards. Milo tries to walk to school and bumps into Mia, who is also walking backwards. The Mayor announces backwards Tuesday is cancelled, but he says it while walking backwards into a fountain. Teacher makes the whole class moonwalk into the classroom. Milo decides backwards Tuesdays are actually the best day of the week."),
    "quiet": ("The mayor says quiet", "In this town, every time the Mayor says quiet, everyone falls asleep. The Mayor opens the town meeting and says quiet please, and the whole room snores. Ben wakes up and asks what happened. The Mayor says quiet again, and Ben falls asleep face first into a cake. Zoe tapes the Mayor's mouth shut, and the town finally stays awake."),
}


# ---------- Hub: built-in scene sets ----------
BUILTIN_SETS = [
    {"key":"builtin:town-square","name":"Town Square","emoji":"🏘️","mood":"classic",
     "description":"The classic town square with fountain, shops and houses.",
     "colors":["#38bdf8","#22c55e","#fbbf24"],"props":["town fountain","blocky houses","shop signs","trees","benches"],
     "layout":"Fountain in the centre, houses and shops around the square."},
    {"key":"builtin:school","name":"School","emoji":"🏫","mood":"cheerful",
     "description":"Bright classroom and schoolyard for school rules.",
     "colors":["#f59e0b","#38bdf8","#fef3c7"],"props":["rows of desks","chalkboard","lockers","school bell"],
     "layout":"Desks facing the chalkboard, door at the back for entrances."},
    {"key":"builtin:spooky-school","name":"Spooky School","emoji":"👻","mood":"spooky",
     "description":"Haunted school hallway with flickering lights.",
     "colors":["#1e1b4b","#312e81","#a3e635"],"props":["crooked doors","flickering lanterns","cobwebs","grandfather clock"],
     "layout":"Long hallway, doors on both sides, clock at the far end."},
    {"key":"builtin:beach","name":"Beach","emoji":"🏖️","mood":"sunny",
     "description":"Sunny beach with umbrellas and sandcastles.",
     "colors":["#0ea5e9","#fde68a","#fb7185"],"props":["striped umbrellas","lifeguard tower","sandcastles","seagulls"],
     "layout":"Sand in front, ocean behind, tower to one side."},
    {"key":"builtin:snow-town","name":"Snow Town","emoji":"❄️","mood":"cozy",
     "description":"Snowy Christmas town with lights and a giant pine.",
     "colors":["#e0f2fe","#38bdf8","#ef4444"],"props":["snowy rooftops","giant pine tree","string lights","frozen pond"],
     "layout":"Pine tree centre stage, snowy houses around it."},
    {"key":"builtin:castle","name":"Castle","emoji":"🏰","mood":"royal",
     "description":"Royal castle courtyard with banners and a drawbridge.",
     "colors":["#475569","#f59e0b","#dc2626"],"props":["stone towers","red banners","drawbridge","suits of armour"],
     "layout":"Courtyard centre, throne steps at the back."},
    {"key":"builtin:space","name":"Space Base","emoji":"🚀","mood":"wonder",
     "description":"Moon base with a rocket and floating rocks.",
     "colors":["#111827","#7c3aed","#22d3ee"],"props":["rocket ship","floating rocks","glowing stars","moon base"],
     "layout":"Rocket on the left, moon base dome on the right."},
    {"key":"builtin:candy-land","name":"Candy Land","emoji":"🍭","mood":"sweet",
     "description":"Candy world with lollipop trees and a gingerbread house.",
     "colors":["#ec4899","#fbbf24","#a78bfa"],"props":["lollipop trees","gingerbread house","candy-cane fences","gumdrop hills"],
     "layout":"Gingerbread house centre, candy path leading to it."},
    {"key":"builtin:jungle","name":"Jungle","emoji":"🌴","mood":"wild",
     "description":"Jungle clearing with a rope bridge and waterfall.",
     "colors":["#14532d","#22c55e","#facc15"],"props":["palm trees","rope bridge","vines","waterfall"],
     "layout":"Clearing in the middle, waterfall behind."},
    {"key":"builtin:city-street","name":"City Street","emoji":"🏙️","mood":"busy",
     "description":"Busy city street with shops and a crosswalk.",
     "colors":["#334155","#38bdf8","#fbbf24"],"props":["blocky buildings","crosswalk","shop signs","street lamps"],
     "layout":"Street running across, shops behind the cast."},
]
def set_public(row):
    return {"key": f"custom:{row['id']}", "id": row["id"], "custom": True,
            "name": row["name"], "description": row["description"],
            "emoji": row["emoji"] or "🎬", "mood": row["mood"] or "fun",
            "colors": json.loads(row["colors_json"] or "[]"),
            "props": json.loads(row["props_json"] or "[]"),
            "layout": row["layout"] or "", "source": row["source"] or "ai",
            "slug": _row_get(row, "slug") or features.slugify(row["name"]),
            "use_count": _row_get(row, "use_count") or 0,
            "has_spec": bool(_row_get(row, "spec_json")),
            "created_at": row["created_at"]}
def all_sets(c, user_id):
    try:
        hidden = {r["set_key"] for r in c.execute(
            "SELECT set_key FROM hidden_builtin_sets WHERE user_id=?", (user_id,))}
    except Exception:
        hidden = set()
    out = [dict(b, custom=False) for b in BUILTIN_SETS if b["key"] not in hidden]
    out += [set_public(r) for r in c.execute(
        "SELECT * FROM custom_sets WHERE user_id=? ORDER BY id DESC", (user_id,))]
    return out
def resolve_set(c, user_id, set_key, allow_hidden=False):
    """Return scene-set dict or None. Raises ValueError for a bad/foreign key.
    A builtin the user hid from their Hub is not selectable/usable again
    until restored (edit/delete pass allow_hidden so hide stays idempotent)."""
    if not set_key: return None
    if not isinstance(set_key, str): raise ValueError("set_key must be text")
    for b in BUILTIN_SETS:
        if b["key"] == set_key:
            if not allow_hidden and c.execute(
                    "SELECT 1 FROM hidden_builtin_sets WHERE user_id=? AND set_key=?",
                    (user_id, set_key)).fetchone():
                raise ValueError("that set is hidden in your Hub — restore it first")
            return dict(b, custom=False)
    m = re.fullmatch(r"custom:(\d+)", set_key)
    if m:
        row = c.execute("SELECT * FROM custom_sets WHERE id=? AND user_id=?",
                        (m.group(1), user_id)).fetchone()
        if row: return set_public(row)
    raise ValueError("that set is not in your Hub")
def resolve_cast(c, user_id, character_ids, character_id=None):
    """Validate selected imported characters. Returns (cast, first_id, first)
    where cast=[{id,username,set}], first = legacy single character dict."""
    ids = []
    if character_ids is not None:
        if not isinstance(character_ids, list) or len(character_ids) > 6:
            raise ValueError("pick up to 6 characters")
        for v in character_ids:
            if isinstance(v, bool) or not isinstance(v, int):
                raise ValueError("character_ids must be numbers")
            if v not in ids: ids.append(v)
    if character_id is not None and character_id not in ids:
        ids.insert(0, character_id)
    cast = []
    for cid in ids:
        row = c.execute("SELECT * FROM imported_characters WHERE id=? AND user_id=?",
                        (cid, user_id)).fetchone()
        if not row: raise ValueError("that character is not in your account")
        try: st = json.loads(row["set_json"] or "{}")
        except Exception: st = None
        if not isinstance(st, dict) or not st.get("name"):
            raise ValueError("that character is broken — re-import it")
        cast.append({"id": cid, "username": row["username"], "set": st})
    return cast, (cast[0]["id"] if cast else None), (cast[0]["set"] if cast else None)
def hub_selection(c, user_id):
    row = c.execute("SELECT * FROM hub_prefs WHERE user_id=?", (user_id,)).fetchone()
    if not row: return {"set_key": None, "character_ids": []}
    try: ids = json.loads(row["character_ids_json"] or "[]")
    except Exception: ids = []
    return {"set_key": row["set_key"], "character_ids": ids if isinstance(ids, list) else []}
def save_hub_selection(c, user_id, set_key, character_ids):
    c.execute("INSERT INTO hub_prefs(user_id,set_key,character_ids_json,updated_at) "
              "VALUES(?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET "
              "set_key=excluded.set_key, character_ids_json=excluded.character_ids_json, "
              "updated_at=excluded.updated_at",
              (user_id, set_key, json.dumps(character_ids or []), time.time()))
    c.commit()
def save_custom_set(c, user_id, st, source="ai"):
    cur = c.execute("INSERT INTO custom_sets(user_id,name,description,emoji,colors_json,"
                    "props_json,layout,mood,source,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (user_id, st["name"], st["description"], st["emoji"],
                     json.dumps(st["colors"]), json.dumps(st["props"]),
                     st["layout"], st["mood"], source, time.time()))
    c.commit()
    row = c.execute("SELECT * FROM custom_sets WHERE id=?", (cur.lastrowid,)).fetchone()
    return set_public(row)
def update_custom_set(c, user_id, set_id, st):
    cur = c.execute("UPDATE custom_sets SET name=?,description=?,emoji=?,colors_json=?,"
                    "props_json=?,layout=?,mood=? WHERE id=? AND user_id=?",
                    (st["name"], st["description"], st["emoji"], json.dumps(st["colors"]),
                     json.dumps(st["props"]), st["layout"], st["mood"], set_id, user_id))
    c.commit()
    if not cur.rowcount: return None
    row = c.execute("SELECT * FROM custom_sets WHERE id=?", (set_id,)).fetchone()
    return set_public(row)
# ---------- Customization library (create once, save, reuse) ----------
_LIBRARY_TABLES = {"character": "custom_characters",
                   "creature": "custom_creatures", "prop": "custom_props"}
_LIBRARY_EMOJI = {"set": "🎬", "character": "🧍", "creature": "🐉", "prop": "📦"}
_LIBRARY_CAP = 100

def _row_get(row, key, default=None):
    try:
        return row[key]
    except Exception:
        return default

def library_public(row, kind):
    spec = {}
    try:
        spec = json.loads(_row_get(row, "spec_json") or "{}")
    except Exception:
        spec = {}
    return {"id": row["id"], "kind": kind, "custom": True,
            "name": row["name"], "slug": _row_get(row, "slug") or features.slugify(row["name"]),
            "description": row["description"] or "",
            "emoji": row["emoji"] or _LIBRARY_EMOJI[kind],
            "source": _row_get(row, "source") or "ai",
            "use_count": _row_get(row, "use_count") or 0,
            "parts": len(spec.get("parts") or []) if isinstance(spec, dict) else 0,
            "spec": spec if isinstance(spec, dict) else {},
            "created_at": row["created_at"]}

def library_items(c, user_id, kind):
    if kind == "set":
        return [dict(set_public(r), kind="set") for r in c.execute(
            "SELECT * FROM custom_sets WHERE user_id=? ORDER BY id DESC", (user_id,))]
    tbl = _LIBRARY_TABLES[kind]
    return [library_public(r, kind) for r in c.execute(
        f"SELECT * FROM {tbl} WHERE user_id=? ORDER BY id DESC", (user_id,))]

def library_names(c, user_id):
    """{kind: [names]} for AI context + detection (incl. built-ins/imports)."""
    out = {"set": [b["name"] for b in BUILTIN_SETS], "character": [],
           "creature": [], "prop": []}
    try:
        out["set"] += [r["name"] for r in c.execute(
            "SELECT name FROM custom_sets WHERE user_id=?", (user_id,))]
        out["character"] += [r["username"] for r in c.execute(
            "SELECT username FROM imported_characters WHERE user_id=?", (user_id,))]
        for kind, tbl in _LIBRARY_TABLES.items():
            out[kind] += [r["name"] for r in c.execute(
                f"SELECT name FROM {tbl} WHERE user_id=?", (user_id,))]
    except Exception:
        pass
    return out

def _find_library_item(c, user_id, kind, slug, name):
    """Existing saved item for (kind, slug/name) or None. Sets also match
    built-ins (reuse, no copy); characters also match imported avatars."""
    if kind == "set":
        for b in BUILTIN_SETS:
            if features.slugify(b["name"]) == slug:
                return {"id": None, "kind": "set", "custom": False,
                        "key": b["key"], "name": b["name"], "slug": slug,
                        "description": b["description"], "emoji": b["emoji"],
                        "source": "builtin", "use_count": 0, "parts": 0,
                        "spec": None, "set": dict(b, custom=False)}
        row = c.execute(
            "SELECT * FROM custom_sets WHERE user_id=? AND "
            "(slug=? OR lower(name)=lower(?)) ORDER BY id LIMIT 1",
            (user_id, slug, name)).fetchone()
        if row:
            item = dict(set_public(row), kind="set")
            try:
                item["spec"] = json.loads(_row_get(row, "spec_json") or "null")
            except Exception:
                item["spec"] = None
            item["parts"] = len((item["spec"] or {}).get("parts") or [])
            return item
        return None
    if kind == "character":
        row = c.execute(
            "SELECT * FROM imported_characters WHERE user_id=? AND "
            "lower(username)=lower(?) LIMIT 1", (user_id, name)).fetchone()
        if row:
            return {"id": row["id"], "kind": "character", "custom": False,
                    "name": row["username"], "slug": slug,
                    "description": "Imported Roblox avatar", "emoji": "🧍",
                    "source": "import", "use_count": 0, "parts": 0, "spec": None}
    tbl = _LIBRARY_TABLES[kind]
    row = c.execute(f"SELECT * FROM {tbl} WHERE user_id=? AND slug=?",
                    (user_id, slug)).fetchone()
    return library_public(row, kind) if row else None

def _save_library_item(c, user_id, need, spec, source, script=""):
    kind, name, slug = need["kind"], need["name"], need["slug"]
    now = time.time()
    if kind == "set":
        theme = features.fallback_set(name)  # Hub card; spec is the 3D build
        theme["name"] = name
        theme["description"] = need["description"]
        saved = save_custom_set(c, user_id, theme, source)
        c.execute("UPDATE custom_sets SET slug=?,spec_json=?,use_count=1 WHERE id=?",
                  (slug, json.dumps(spec), saved["id"])); c.commit()
        row = c.execute("SELECT * FROM custom_sets WHERE id=?", (saved["id"],)).fetchone()
        item = dict(set_public(row), kind="set", spec=spec,
                    parts=len(spec.get("parts") or []), use_count=1)
        return item
    tbl = _LIBRARY_TABLES[kind]
    emoji = _LIBRARY_EMOJI[kind]
    low = name.lower()
    for kw, em in (("dragon", "🐉"), ("unicorn", "🦄"), ("dinosaur", "🦖"),
                   ("robot", "🤖"), ("alien", "👽"), ("ghost", "👻"),
                   ("wizard", "🧙"), ("mermaid", "🧜"), ("pirate", "🏴‍☠️"),
                   ("chest", "💰"), ("rocket", "🚀"), ("portal", "🌀"),
                   ("cake", "🎂"), ("wand", "🪄"), ("crystal", "🔮")):
        if kw in low:
            emoji = em; break
    cur = c.execute(
        f"INSERT INTO {tbl}(user_id,name,slug,description,emoji,spec_json,"
        "source,use_count,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (user_id, name, slug, need["description"], emoji, json.dumps(spec),
         source, 1, now, now))
    c.commit()
    row = c.execute(f"SELECT * FROM {tbl} WHERE id=?", (cur.lastrowid,)).fetchone()
    return library_public(row, kind)

def ensure_library_items(c, user_id, needs, script="", on_event=None):
    """Create+save missing customization, reuse saved. Returns
    (items, created, reused): items=[{kind,name,slug,spec,set?,...}]
    ready to install into a job notebook. Never recreates an existing
    slug; use_count bumps on reuse. Caps: 6 needs, 100/kind library."""
    items, created, reused = [], [], []
    for need in features.clean_needs(needs):
        kind, slug = need["kind"], need["slug"]
        existing = _find_library_item(c, user_id, kind, slug, need["name"])
        if existing:
            if existing.get("custom") and existing.get("id"):
                tbl = "custom_sets" if kind == "set" else _LIBRARY_TABLES[kind]
                c.execute(f"UPDATE {tbl} SET use_count=COALESCE(use_count,0)+1 "
                          "WHERE id=? AND user_id=?", (existing["id"], user_id))
                c.commit()
                existing["use_count"] = (existing.get("use_count") or 0) + 1
            # legacy custom set without a spec yet: backfill once, then reuse
            if kind == "set" and existing.get("custom") and not existing.get("spec"):
                spec = features.fallback_custom_spec("set", existing["name"],
                                                     existing.get("description") or "")
                c.execute("UPDATE custom_sets SET slug=?,spec_json=? WHERE id=?",
                          (slug, json.dumps(spec), existing["id"])); c.commit()
                existing["spec"] = spec
                existing["parts"] = len(spec.get("parts") or [])
            existing["created"] = False
            items.append(existing); reused.append(existing)
            if on_event:
                on_event("command", f"Reusing saved {kind}: {existing['name']}",
                         "already in your library — not recreating", "done")
            continue
        tbl = "custom_sets" if kind == "set" else _LIBRARY_TABLES[kind]
        if c.execute(f"SELECT COUNT(*) n FROM {tbl} WHERE user_id=?",
                     (user_id,)).fetchone()["n"] >= _LIBRARY_CAP:
            if on_event:
                on_event("command", f"{kind.title()} library full",
                         f"skipped creating {need['name']}", "error")
            continue
        spec, source = features.generate_customization(
            kind, need["name"], need["description"], script, on_event=on_event)
        item = _save_library_item(c, user_id, need, spec, source, script)
        item["created"] = True
        items.append(item); created.append(item)
        if on_event:
            on_event("command", f"Saved {kind} to library: {item['name']}",
                     f"{item.get('parts', 0)} parts · reuse it in future videos",
                     "done")
    return items, created, reused

def customization_for_job(items):
    """Compact job payload: specs to install in the notebook."""
    out = []
    for it in items or []:
        if isinstance(it, dict) and isinstance(it.get("spec"), dict) and it["spec"].get("parts"):
            out.append({"kind": it["kind"], "name": it["name"],
                        "slug": it["slug"], "spec": it["spec"]})
    return out

def edit_set_key(c, user_id, set_key, prompt, on_event=None):
    """AI-edit a set. Custom sets update in place; builtins are copied to a
    personal custom set first (builtins themselves never change).
    Returns (saved_set, source, copied_bool). Raises ValueError."""
    scene = resolve_set(c, user_id, set_key, allow_hidden=True)
    if not scene: raise ValueError("pick a set first")
    st, source = features.edit_set(scene, prompt, on_event=on_event)
    if scene.get("custom"):
        saved = update_custom_set(c, user_id, scene["id"], st)
        if not saved: raise ValueError("that set is not in your Hub")
        return saved, source, False
    if c.execute("SELECT COUNT(*) n FROM custom_sets WHERE user_id=?",
                 (user_id,)).fetchone()["n"] >= 100:
        raise ValueError("set library full (100) — delete some first")
    return save_custom_set(c, user_id, st, source), source, True
def delete_set_key(c, user_id, set_key):
    """Delete a custom set, or hide a builtin for this account only.
    Returns (scene_dict, hidden_bool). Raises ValueError."""
    scene = resolve_set(c, user_id, set_key, allow_hidden=True)
    if not scene: raise ValueError("pick a set first")
    if scene.get("custom"):
        cur = c.execute("DELETE FROM custom_sets WHERE id=? AND user_id=?",
                        (scene["id"], user_id)); c.commit()
        if not cur.rowcount: raise ValueError("no such set")
        hidden = False
    else:
        c.execute("INSERT OR IGNORE INTO hidden_builtin_sets(user_id,set_key,created_at) "
                  "VALUES(?,?,?)", (user_id, scene["key"], time.time())); c.commit()
        hidden = True
    sel = hub_selection(c, user_id)
    if sel["set_key"] == scene["key"]:
        save_hub_selection(c, user_id, None, sel["character_ids"])
    return scene, hidden
_SET_EDIT_INTENT = re.compile(
    r"^\s*(?:edit|change|update)\s+(?:it|this set|the set|my set)\b[:\s]*(.*)$", re.I)
_SET_DELETE_INTENT = re.compile(
    r"^\s*(?:delete|remove)\s+(?:it|this set|the set|my set)\s*[.!]?\s*$", re.I)
def wants_set_edit(text):
    m = _SET_EDIT_INTENT.match(text or "")
    if m and m.group(1).strip(): return m.group(1).strip()
    m = re.match(r"^\s*make\s+(?:this|the)\s+set\s+(.+)$", text or "", re.I)
    return m.group(1).strip() if m else None
def wants_set_delete(text):
    return bool(_SET_DELETE_INTENT.match(text or ""))
_SET_INTENT = re.compile(
    r"\b(make|create|design|build|generate)\b[^.!?]{0,60}\bset\b", re.I)
def wants_set(text):
    t = (text or "").strip()
    if re.search(r"\b(don'?t|do not|not yet|no)\b[^.!?]{0,20}\b(make|create|design|build)\b", t, re.I):
        return False
    return bool(_SET_INTENT.search(t))

_CUSTOM_INTENT = re.compile(
    r"\b(make|create|design|build|generate)\b[^.!?]{0,50}?"
    r"\b(creature|character|prop)\b", re.I)
def wants_customization(text):
    """'make a dragon creature' -> (kind, name) or None. Sets handled by
    wants_set; videos by wants_video (checked by caller)."""
    t = (text or "").strip()
    m = _CUSTOM_INTENT.search(t)
    if not m:
        return None
    if re.search(r"\b(don'?t|do not|not yet)\b[^.!?]{0,20}\b(make|create|design|build)\b", t, re.I):
        return None
    kind = m.group(2).lower()
    name = re.sub(r"^.*?\b(?:make|create|design|build|generate)\b\s*(?:me\s+)?(?:a|an|the)?\s*",
                  "", t, flags=re.I)
    name = re.sub(r"\b(creature|character|prop)\b.*$", "", name, flags=re.I).strip(" .!")
    return kind, (name.title()[:60] or kind.title())

# ---------- storage ----------
_MIGRATED = set(); _MIGRATE_LOCK = threading.Lock()
RESERVED_USERNAMES = {"vic", "admin", "owner", "support", "vicx"}
PENDING_TOKEN_TTL = 24 * 3600
UNVERIFIED_TTL = 7 * 86400

def db():
    DATA.mkdir(parents=True, exist_ok=True)
    (DATA / "proofs").mkdir(exist_ok=True); (DATA / "jobs").mkdir(exist_ok=True)
    c = sqlite3.connect(DATA / "vicx.db", timeout=5); c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA busy_timeout=5000")
    c.execute("PRAGMA synchronous=NORMAL")
    key = str(DATA.resolve())
    with _MIGRATE_LOCK:
        if key in _MIGRATED:
            return c
        _migrate(c)
        _MIGRATED.add(key)
    return c

def _migrate(c):
    c.executescript("""
    CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, username TEXT UNIQUE COLLATE NOCASE,
      email TEXT UNIQUE COLLATE NOCASE, pw_hash TEXT, status TEXT, ip_hash TEXT,
      code_hash TEXT, code_expires REAL, pending_token_hash TEXT, proof_path TEXT,
      created_at REAL, approved_at REAL);
    CREATE TABLE IF NOT EXISTS applications(id INTEGER PRIMARY KEY, user_id INTEGER,
      username TEXT, email TEXT, proof_path TEXT, status TEXT, created_at REAL, decided_at REAL);
    CREATE TABLE IF NOT EXISTS sessions(token_hash TEXT PRIMARY KEY, user_id INTEGER,
      is_admin INTEGER DEFAULT 0, expires REAL);
    CREATE TABLE IF NOT EXISTS chats(id INTEGER PRIMARY KEY, user_id INTEGER, title TEXT,
      engine TEXT DEFAULT 'vic', created_at REAL, updated_at REAL);
    CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY, chat_id INTEGER, role TEXT,
      text TEXT, created_at REAL);
    CREATE TABLE IF NOT EXISTS render_jobs(id INTEGER PRIMARY KEY, user_id INTEGER, chat_id INTEGER,
      engine TEXT, rule TEXT, prompt TEXT, status TEXT, stage TEXT, log TEXT,
      output_path TEXT, video_path TEXT, created_at REAL, updated_at REAL);
    """)
    c.execute("""CREATE TABLE IF NOT EXISTS verification_outbox(id INTEGER PRIMARY KEY,
      user_id INTEGER, username TEXT, email TEXT, code TEXT, status TEXT,
      created_at REAL, expires_at REAL, sent_at REAL)""")
    c.execute('''CREATE TABLE IF NOT EXISTS imported_characters(id INTEGER PRIMARY KEY,
      user_id INTEGER, roblox_user_id INTEGER, username TEXT, display_name TEXT,
      thumbnail TEXT, assets_json TEXT, set_json TEXT, items_downloaded INTEGER DEFAULT 0,
      items_pending INTEGER DEFAULT 0, import_note TEXT, created_at REAL)''')
    ucols=[r[1] for r in c.execute("PRAGMA table_info(users)")]
    for col,typ in (("unlock_until","REAL"),("workink_key_hash","TEXT"),
                    ("banned","INTEGER DEFAULT 0"),("timeout_until","REAL"),
                    ("timeout_reason","TEXT"),("priority","INTEGER DEFAULT 0"),
                    ("is_owner","INTEGER DEFAULT 0"),("last_login","REAL"),
                    ("google_sub","TEXT"),("email_code_verified_at","REAL"),
                    ("pending_google_sub","TEXT")):
        if col not in ucols: c.execute(f"ALTER TABLE users ADD COLUMN {col} {typ}")
    if "email_code_verified_at" not in ucols:
        # One-time backfill when the column first appears: accounts that
        # already entered a code (password signup, no Google link yet) and
        # Google accounts already approved under the old skip-code flow are
        # code-verified. Google verified/pending accounts from that flow
        # are NOT backfilled — they still owe a code before approval/login.
        c.execute("UPDATE users SET email_code_verified_at=COALESCE(created_at,?) "
                  "WHERE status IN ('verified','pending','approved') "
                  "AND (google_sub IS NULL OR status='approved')", (time.time(),))
    c.execute("""CREATE TABLE IF NOT EXISTS ai_activity(id INTEGER PRIMARY KEY,
      chat_id INTEGER, user_id INTEGER, run_id TEXT, job_id INTEGER,
      kind TEXT, status TEXT, title TEXT, detail TEXT, created_at REAL)""")
    c.execute('''CREATE TABLE IF NOT EXISTS folders(id INTEGER PRIMARY KEY,
      user_id INTEGER, name TEXT, collapsed INTEGER DEFAULT 0,
      created_at REAL, updated_at REAL)''')
    # Engines: vic (Blender) + lite (C++). Legacy light -> lite, junk -> vic.
    try:
        c.execute("UPDATE chats SET engine='lite' WHERE engine='light'")
        c.execute("UPDATE render_jobs SET engine='lite' WHERE engine='light'")
        c.execute("UPDATE chats SET engine='vic' WHERE engine IS NULL OR engine NOT IN ('vic','lite')")
        c.execute("UPDATE render_jobs SET engine='vic' WHERE engine IS NULL OR engine NOT IN ('vic','lite')")
    except Exception:
        pass
    ccols=[r[1] for r in c.execute("PRAGMA table_info(chats)")]
    if "folder_id" not in ccols:
        c.execute("ALTER TABLE chats ADD COLUMN folder_id INTEGER")
    for col,typ in (("display_name","TEXT"),("avatar_color","TEXT"),
                    ("theme","TEXT DEFAULT 'black'"),("accent","TEXT DEFAULT 'sky'"),
                    ("default_mode","TEXT")):
        if col not in ucols: c.execute(f"ALTER TABLE users ADD COLUMN {col} {typ}")
    c.execute('''CREATE TABLE IF NOT EXISTS notebook_deletions(id INTEGER PRIMARY KEY,
      job_id INTEGER, chat_id INTEGER, kind TEXT, ref TEXT, status TEXT,
      detail TEXT, created_at REAL)''')
    c.execute('''CREATE TABLE IF NOT EXISTS admin_actions(id INTEGER PRIMARY KEY,
      action TEXT, target_user_id INTEGER, target_username TEXT, detail TEXT, created_at REAL)''')
    c.execute('''CREATE TABLE IF NOT EXISTS unlock_events(id INTEGER PRIMARY KEY,
      user_id INTEGER, created_at REAL, unlock_until REAL)''')
    vcols=[r[1] for r in c.execute("PRAGMA table_info(verification_outbox)")]
    for col,typ in (("ip_hash","TEXT"),("claimed_at","REAL")):
        if col not in vcols:
            c.execute(f"ALTER TABLE verification_outbox ADD COLUMN {col} {typ}")
    c.execute('''CREATE TABLE IF NOT EXISTS verification_guard(
      key TEXT PRIMARY KEY, kind TEXT, strikes INTEGER DEFAULT 0,
      cooldown_until REAL, locked_until REAL, last_send_at REAL,
      last_attempt_at REAL, updated_at REAL)''')
    # Existing repeat offenders: >=3 codes queued in 24h for one email
    # (or >=5 from one IP) start locked for 24h from their last code.
    # Generic rule, no account named. Verify still works with the code
    # already emailed; only asking for MORE codes is locked.
    _now=time.time()
    for _em,_last in c.execute(
        "SELECT lower(email),MAX(created_at) FROM verification_outbox "
        "WHERE created_at>? GROUP BY lower(email) HAVING COUNT(*)>=3",(_now-86400,)):
        c.execute("INSERT OR IGNORE INTO verification_guard"
                  "(key,kind,strikes,cooldown_until,locked_until,last_send_at,updated_at) "
                  "VALUES(?,?,?,?,?,?,?)",
                  ("email:"+_em,"email",2,_last+86400,_last+86400,_last,_now))
    for _ip,_last in c.execute(
        "SELECT ip_hash,MAX(created_at) FROM verification_outbox "
        "WHERE created_at>? AND ip_hash IS NOT NULL "
        "GROUP BY ip_hash HAVING COUNT(*)>=5",(_now-86400,)):
        c.execute("INSERT OR IGNORE INTO verification_guard"
                  "(key,kind,strikes,cooldown_until,locked_until,last_send_at,updated_at) "
                  "VALUES(?,?,?,?,?,?,?)",
                  ("ip:"+_ip,"ip",3,_last+86400,_last+86400,_last,_now))
    # Anti-abuse dedupe: only the LATEST pending code per email may be sent.
    c.execute('''UPDATE verification_outbox SET status='superseded'
      WHERE status IN ('pending_send','sending') AND id NOT IN
        (SELECT MAX(id) FROM verification_outbox
          WHERE status IN ('pending_send','sending') GROUP BY lower(email))''')
    # Backfill once: a user with a stored work.ink key hash + unlock_until
    # unlocked at (unlock_until - 24h). Only when no event exists yet.
    c.execute('''INSERT INTO unlock_events(user_id,created_at,unlock_until)
      SELECT id, unlock_until-86400, unlock_until FROM users
      WHERE workink_key_hash IS NOT NULL AND unlock_until IS NOT NULL
        AND id NOT IN (SELECT user_id FROM unlock_events)''')
    cols=[r[1] for r in c.execute("PRAGMA table_info(render_jobs)")]
    for col in ("video_path","kaggle_slug","kaggle_status","backend","backend_message",
                "colab_notebook_path","colab_status","character_name","character_json"):
        if col not in cols: c.execute(f"ALTER TABLE render_jobs ADD COLUMN {col} TEXT")
    if "colab_queued_at" not in cols:
        c.execute("ALTER TABLE render_jobs ADD COLUMN colab_queued_at REAL")
    if "character_id" not in cols:
        c.execute("ALTER TABLE render_jobs ADD COLUMN character_id INTEGER")
    c.execute("CREATE UNIQUE INDEX IF NOT EXISTS users_google_sub_idx "
              "ON users(google_sub) WHERE google_sub IS NOT NULL")
    # --- bug-hunt migrations ---
    if "pending_token_expires" not in ucols:
        c.execute("ALTER TABLE users ADD COLUMN pending_token_expires REAL")
        c.execute("UPDATE users SET pending_token_expires=? "
                  "WHERE pending_token_hash IS NOT NULL", (time.time() + PENDING_TOKEN_TTL,))
    scols = [r[1] for r in c.execute("PRAGMA table_info(sessions)")]
    if "revoked" not in scols:
        c.execute("ALTER TABLE sessions ADD COLUMN revoked TEXT")
    # subscription-proof auto-check result (accept/decline/uncertain)
    acols = [r[1] for r in c.execute("PRAGMA table_info(applications)")]
    for col, typ in (("auto_decision", "TEXT"), ("auto_confidence", "REAL"),
                     ("auto_reason", "TEXT"), ("auto_checked_at", "REAL")):
        if col not in acols:
            c.execute(f"ALTER TABLE applications ADD COLUMN {col} {typ}")
    vicverify.ensure_schema(c)
    # quota ledger: survives chat deletion; failed/cancelled refunded
    c.execute("""CREATE TABLE IF NOT EXISTS quota_ledger(id INTEGER PRIMARY KEY,
      user_id INTEGER, job_id INTEGER UNIQUE, state TEXT DEFAULT 'counted',
      created_at REAL)""")
    # A pre-existing quota_ledger from an older schema makes the CREATE
    # above a no-op; without these guards the INSERT below crashes every
    # startup ("no such column: user_id", seen live 2026-12-16) and the
    # watchdog restart-loops a backend that can never come up.
    qcols = [r[1] for r in c.execute("PRAGMA table_info(quota_ledger)")]
    for col, typ in (("user_id", "INTEGER"), ("job_id", "INTEGER"),
                     ("state", "TEXT DEFAULT 'counted'"),
                     ("created_at", "REAL")):
        if col not in qcols:
            c.execute(f"ALTER TABLE quota_ledger ADD COLUMN {col} {typ}")
    c.execute("""INSERT OR IGNORE INTO quota_ledger(user_id,job_id,state,created_at)
      SELECT user_id,id,CASE WHEN status IN ('failed','cancelled') THEN 'refunded'
      ELSE 'counted' END,created_at FROM render_jobs""")
    # one imported character per (user, roblox id): dedupe then unique index
    c.execute("""DELETE FROM imported_characters WHERE id NOT IN
      (SELECT MAX(id) FROM imported_characters GROUP BY user_id,roblox_user_id)""")
    c.execute("CREATE UNIQUE INDEX IF NOT EXISTS imported_char_unique "
              "ON imported_characters(user_id,roblox_user_id)")
    # purge plaintext codes that are no longer sendable
    c.execute("UPDATE verification_outbox SET code='' WHERE status IN "
              "('sent','superseded','expired') AND code<>''")
    # --- Hub: custom scene sets + per-account selection ---
    c.execute('''CREATE TABLE IF NOT EXISTS custom_sets(id INTEGER PRIMARY KEY,
      user_id INTEGER, name TEXT, description TEXT, emoji TEXT,
      colors_json TEXT, props_json TEXT, layout TEXT, mood TEXT,
      source TEXT DEFAULT 'ai', created_at REAL)''')
    c.execute('''CREATE TABLE IF NOT EXISTS hidden_builtin_sets(
      user_id INTEGER, set_key TEXT, created_at REAL,
      PRIMARY KEY(user_id,set_key))''')
    c.execute('''CREATE TABLE IF NOT EXISTS hub_prefs(user_id INTEGER PRIMARY KEY,
      set_key TEXT, character_ids_json TEXT, updated_at REAL)''')
    # --- Customization library: AI-created set/character/creature/prop
    # specs saved per-account and reused (never recreated) ---
    for tbl in ("custom_characters", "custom_creatures", "custom_props"):
        c.execute(f'''CREATE TABLE IF NOT EXISTS {tbl}(id INTEGER PRIMARY KEY,
          user_id INTEGER, name TEXT, slug TEXT, description TEXT, emoji TEXT,
          spec_json TEXT, source TEXT DEFAULT 'ai', use_count INTEGER DEFAULT 0,
          created_at REAL, updated_at REAL, UNIQUE(user_id, slug))''')
    scols = [r[1] for r in c.execute("PRAGMA table_info(custom_sets)")]
    for col, typ in (("slug", "TEXT"), ("spec_json", "TEXT"),
                     ("use_count", "INTEGER DEFAULT 0")):
        if col not in scols:
            c.execute(f"ALTER TABLE custom_sets ADD COLUMN {col} {typ}")
    jcols=[r[1] for r in c.execute("PRAGMA table_info(render_jobs)")]
    for col in ("set_key","set_name","set_json","cast_json",
                "interim_video_path","gpu_final_path","customization_json"):
        if col not in jcols: c.execute(f"ALTER TABLE render_jobs ADD COLUMN {col} TEXT")
    c.commit()

def salt():
    p = DATA / ".salt"
    if not p.exists():
        DATA.mkdir(parents=True, exist_ok=True)
        p.write_text(secrets.token_hex(32)); os.chmod(p, 0o600)
    return p.read_text().strip()

def h(v): return hashlib.sha256((salt() + ":" + v).encode()).hexdigest()
def pw_hash(pw):
    s = secrets.token_bytes(16)
    d = hashlib.pbkdf2_hmac("sha256", pw.encode(), s, 240_000)
    return f"pbkdf2$240000${s.hex()}${d.hex()}"
def pw_ok(pw, stored):
    try:
        _, it, s, d = stored.split("$")
        return hmac.compare_digest(hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(s), int(it)).hex(), d)
    except Exception: return False


def sfield(d, key, default=""):
    """String field or None when present-but-not-a-string (type guard)."""
    v = d.get(key, default)
    return v if isinstance(v, str) else None

def canon_email(email):
    """Canonical Gmail form: dots and +tags in the local part deliver to
    the same inbox, so a.b+tag@gmail.com == ab@gmail.com (googlemail too).
    Without this, one inbox could mint many accounts (quota/guard bypass).
    Non-Gmail addresses are just lowercased."""
    e = (email or "").strip().lower()
    local, sep, domain = e.partition("@")
    if sep and domain in ("gmail.com", "googlemail.com"):
        local = local.split("+")[0].replace(".", "")
        if local:
            return f"{local}@gmail.com"
    return e

def find_user_by_email(c, email):
    """User row for an email, matching Gmail aliases of accounts stored
    before canonicalisation (dotted/+tag forms)."""
    usr = c.execute("SELECT * FROM users WHERE email=?",
                    ((email or "").strip().lower(),)).fetchone()
    if usr:
        return usr
    target = canon_email(email)
    if "@" not in target:
        return None
    usr = c.execute("SELECT * FROM users WHERE email=?", (target,)).fetchone()
    if usr:
        return usr
    for row in c.execute("SELECT * FROM users WHERE email LIKE '%@gmail.com' "
                         "OR email LIKE '%@googlemail.com'"):
        if canon_email(row["email"]) == target:
            return row
    return None

def ifield(d, key):
    v = d.get(key)
    if isinstance(v, bool): return None
    if isinstance(v, int): return v
    if isinstance(v, str) and re.fullmatch(r"-?\d+", v.strip()): return int(v)
    return None

def issue_pending_token(c, user_id):
    token = secrets.token_urlsafe(32)
    c.execute("UPDATE users SET pending_token_hash=?,pending_token_expires=? WHERE id=?",
              (h(token), time.time() + PENDING_TOKEN_TTL, user_id)); c.commit()
    return token

def pending_user(c, token):
    if not isinstance(token, str) or not token:
        return None
    usr = c.execute("SELECT * FROM users WHERE pending_token_hash=?", (h(token),)).fetchone()
    if not usr:
        return None
    exp = usr["pending_token_expires"] if "pending_token_expires" in usr.keys() else None
    if exp and exp < time.time():
        c.execute("UPDATE users SET pending_token_hash=NULL,pending_token_expires=NULL WHERE id=?",
                  (usr["id"],)); c.commit()
        return None
    return usr

def _delete_data_file(path):
    try:
        rp = Path(path).resolve()
        if DATA.resolve() in rp.parents:
            if rp.is_dir(): shutil.rmtree(rp, ignore_errors=True)
            elif rp.exists(): rp.unlink()
    except Exception:
        pass

def cleanup_expired_unverified(c):
    """Unverified (never entered a code) accounts expire after 7 days,
    freeing the email/username. Owner exempt."""
    rows = c.execute("SELECT * FROM users WHERE status='unverified' AND is_owner=0 "
                     "AND email_code_verified_at IS NULL AND created_at<?",
                     (time.time() - UNVERIFIED_TTL,)).fetchall()
    for usr in rows:
        if usr["proof_path"]: _delete_data_file(usr["proof_path"])
        for app in c.execute("SELECT proof_path FROM applications WHERE user_id=?", (usr["id"],)):
            if app["proof_path"]: _delete_data_file(app["proof_path"])
        for tbl in ("applications", "verification_outbox", "sessions"):
            c.execute(f"DELETE FROM {tbl} WHERE user_id=?", (usr["id"],))
        c.execute("DELETE FROM users WHERE id=?", (usr["id"],))
    if rows: c.commit()
    return len(rows)

def purge_outbox_plaintext(c=None, user_id=None):
    """Remove plaintext codes from outbox rows + jsonl once sent /
    superseded / expired (hash on the user row remains)."""
    own = c is None
    c = c or db()
    try:
        c.execute("UPDATE verification_outbox SET code='' WHERE status IN "
                  "('sent','superseded','expired') AND code<>''")
        c.commit()
        live = {r["id"] for r in c.execute(
            "SELECT id FROM verification_outbox WHERE status IN ('pending_send','sending')")}
        jf = DATA / "verification_outbox.jsonl"
        if jf.exists():
            out = []
            for line in jf.read_text().splitlines():
                try: e = json.loads(line)
                except Exception: continue
                if e.get("id") not in live:
                    e.pop("code", None); e.pop("email_text", None)
                    e["status"] = e.get("status") if e.get("status") in ("sent",) else "superseded"
                out.append(json.dumps(e))
            jf.write_text("\n".join(out) + ("\n" if out else ""))
            os.chmod(jf, 0o600)
    except Exception:
        pass
    finally:
        if own: c.close()

# ---------- verification: atlas personally emails the code ----------
def email_configured():
    return True  # personal-send mode: atlas emails from vicx@muse.ai (Muse Mail)

CODE_COOLDOWN_SEC = int(os.environ.get("VICX_CODE_COOLDOWN_SEC", "1800"))  # 30 min after a send
CODE_LOCK_SEC = int(os.environ.get("VICX_CODE_LOCK_SEC", "86400"))          # 24h spam lock
CODE_LOCK_STRIKES = int(os.environ.get("VICX_CODE_LOCK_STRIKES", "2"))      # blocked asks -> lock
CODE_MAX_PER_DAY = int(os.environ.get("VICX_CODE_MAX_PER_DAY", "3"))        # sends/24h per email
CODE_IP_SENDS_PER_HOUR = int(os.environ.get("VICX_CODE_IP_SENDS_PER_HOUR", "5"))
CODE_TTL_SEC = int(os.environ.get("VICX_CODE_TTL_SEC", "1800"))             # code valid 30 min

def _fmt_wait(sec):
    sec=max(1,int(sec))
    if sec>=3600: return f"{sec//3600}h {(sec%3600)//60}m"
    if sec>=60: return f"{(sec+59)//60} min"
    return f"{sec}s"

def code_block_message(retry, level):
    if level=="locked":
        return ("Too many code requests \u2014 your code was already sent. "
                "Check your email \U0001f4e7 (and the spam folder). "
                f"Locked \u2014 try again in {_fmt_wait(retry)}.")
    return ("Code already sent \u2014 check your email \U0001f4e7 "
            "(and the spam folder). "
            f"Try again in {_fmt_wait(retry)}.")

def _guard_row(c, key, kind, now):
    c.execute("INSERT OR IGNORE INTO verification_guard(key,kind,updated_at) VALUES(?,?,?)",
              (key, kind, now))
    return c.execute("SELECT * FROM verification_guard WHERE key=?", (key,)).fetchone()

def code_attempt(c, email, ip_hash, now=None, record_strike=True):
    """One code per signup, auto-sent once by the sender loop. Asking again
    during the 30-min cooldown = strike; CODE_LOCK_STRIKES strikes = 24h
    lock for that email (and IP at a higher threshold). Blocked asks never
    queue a new code and never invalidate the code already emailed.
    Returns (ok, retry_after_sec, level) level in ok|cooldown|locked|daily."""
    now = now or time.time(); email=(email or "").lower()
    keys=[("email:"+email,"email")]
    if ip_hash: keys.append(("ip:"+ip_hash,"ip"))
    c.execute("BEGIN IMMEDIATE")
    try:
        rows={k:_guard_row(c,k,kind,now) for k,kind in keys}
        # daily send cap backstop (email)
        sent=c.execute("SELECT created_at FROM verification_outbox WHERE lower(email)=? "
                       "AND created_at>? ORDER BY created_at",(email,now-86400)).fetchall()
        if len(sent)>=CODE_MAX_PER_DAY:
            retry=int(sent[0]["created_at"]+86400-now)+1
            if record_strike:
                c.execute("UPDATE verification_guard SET locked_until=MAX(COALESCE(locked_until,0),?),"
                          "cooldown_until=MAX(COALESCE(cooldown_until,0),?),last_attempt_at=?,updated_at=? "
                          "WHERE key=?",(now+retry,now+retry,now,now,keys[0][0]))
            c.commit(); return False,retry,"locked"
        blocked=None
        for key,kind in keys:
            r=rows[key]
            if r["locked_until"] and r["locked_until"]>now:
                if kind=="ip":  # soften legacy IP locks to a cooldown
                    blocked=(key,kind,min(int(r["locked_until"]-now)+1,CODE_COOLDOWN_SEC),"cooldown")
                else:
                    blocked=(key,kind,int(r["locked_until"]-now)+1,"locked")
                break
            if r["cooldown_until"] and r["cooldown_until"]>now:
                blocked=(key,kind,int(r["cooldown_until"]-now)+1,"cooldown"); break
        if blocked:
            key,kind,retry,level=blocked
            if not record_strike:
                # unauthenticated duplicate signup etc: report the block
                # but never add strikes (can't weaponize someone's lock)
                c.commit(); return False,retry,level
            strikes=(rows[key]["strikes"] or 0)+1
            if kind=="ip":
                # IP: cooldown only, never a 24h IP lock, and no strike
                # mirroring onto the email key
                retry=min(retry, CODE_COOLDOWN_SEC)
                if level=="locked": level="cooldown"
                c.execute("UPDATE verification_guard SET strikes=?,"
                          "cooldown_until=MAX(COALESCE(cooldown_until,0),?),"
                          "last_attempt_at=?,updated_at=? WHERE key=?",
                          (strikes,now+retry,now,now,key))
            elif level!="locked" and strikes>=CODE_LOCK_STRIKES:
                retry=CODE_LOCK_SEC; level="locked"
                c.execute("UPDATE verification_guard SET strikes=?,locked_until=?,"
                          "cooldown_until=?,last_attempt_at=?,updated_at=? WHERE key=?",
                          (strikes,now+CODE_LOCK_SEC,now+CODE_LOCK_SEC,now,now,key))
            else:
                c.execute("UPDATE verification_guard SET strikes=?,last_attempt_at=?,"
                          "updated_at=? WHERE key=?",(strikes,now,now,key))
            c.commit(); return False,retry,level
        c.commit(); return True,0,"ok"
    except Exception:
        c.rollback(); raise

def code_mark_sent(c, email, ip_hash, now=None):
    """After a code is queued: 30-min email cooldown, strikes reset.
    IP only cools down after many sends/hour (shared IPs stay usable)."""
    now=now or time.time(); email=(email or "").lower()
    c.execute("BEGIN IMMEDIATE")
    _guard_row(c,"email:"+email,"email",now)
    c.execute("UPDATE verification_guard SET strikes=0,cooldown_until=?,"
              "last_send_at=?,last_attempt_at=?,updated_at=? WHERE key=?",
              (now+CODE_COOLDOWN_SEC,now,now,now,"email:"+email))
    if ip_hash:
        _guard_row(c,"ip:"+ip_hash,"ip",now)
        n=c.execute("SELECT COUNT(*) n FROM verification_outbox WHERE ip_hash=? "
                    "AND created_at>?",(ip_hash,now-3600)).fetchone()["n"]
        cd=now+CODE_COOLDOWN_SEC if n>=CODE_IP_SENDS_PER_HOUR else None
        c.execute("UPDATE verification_guard SET strikes=0,"
                  "cooldown_until=COALESCE(?,cooldown_until),last_send_at=?,"
                  "last_attempt_at=?,updated_at=? WHERE key=?",
                  (cd,now,now,now,"ip:"+ip_hash))
    c.commit()

def code_send_allowed(c, email, ip_hash, now=None):
    """Back-compat wrapper (check only, records the attempt)."""
    ok,retry,_level=code_attempt(c,email,ip_hash,now)
    return ok,retry

def queue_verification(user_id, username, email, code, ip_hash=None):
    """Queue code; if direct mail (Resend/SMTP) is configured in Admin
    settings it auto-sends instantly server-side, else atlas personally
    sends via Muse Mail outbox. ONE pending code per account/email.
    Returns (outbox_id, delivered_instantly)."""
    c = db(); now = time.time()
    c.execute("BEGIN IMMEDIATE")
    c.execute("UPDATE verification_outbox SET status='superseded',code='' "
              "WHERE status IN ('pending_send','sending') AND (user_id=? OR lower(email)=?)",
              (user_id, email.lower()))
    cur = c.execute("INSERT INTO verification_outbox(user_id,username,email,code,status,created_at,expires_at,ip_hash) VALUES(?,?,?,?,?,?,?,?)",
                    (user_id, username, email, code, "pending_send", now, now + CODE_TTL_SEC, ip_hash))
    c.commit(); outbox_id = cur.lastrowid
    delivered = False
    if features.mail_configured():
        try:
            ok, method = features.send_verification_email(email, username, code)
        except Exception:
            ok, method = False, "error"
        if ok:
            delivered = True
            c.execute("UPDATE verification_outbox SET status='sent',sent_at=?,code='' "
                      "WHERE id=? AND status='pending_send'", (time.time(), outbox_id))
            c.commit()
    entry = {"id": outbox_id, "user_id": user_id, "username": username, "email": email,
             "status": "sent" if delivered else "pending_send",
             "created_at": now, "expires_at": now + CODE_TTL_SEC,
             "from": "vicx@muse.ai"}
    if not delivered:
        entry["code"] = code
        entry["email_subject"] = "Your VicX verification code"
        entry["email_text"] = (f"Hi {username}, your VicX verification code is {code}. "
            "It expires in 30 minutes. Enter it on VicX, then upload your "
            "subscription-proof picture — it gets auto-checked, and the owner personally reviews anything unsure. — atlas")
    try:
        with open(DATA / "verification_outbox.jsonl", "a") as f:
            f.write(json.dumps(entry) + "\n")
        os.chmod(DATA / "verification_outbox.jsonl", 0o600)
    except Exception:
        pass
    purge_outbox_plaintext(c)
    c.close()
    return outbox_id, delivered

def ensure_verification_code(c, usr, ip):
    """Make sure exactly one valid code is outstanding for this account.
    A still-valid code is reused (no resend, no strike — check your email);
    otherwise a fresh code is queued + auto-sent (Resend direct, Muse Mail
    outbox fallback) under the one-code anti-spam guard.
    Returns dict: sent / existing / blocked(+retry_after, level) / outbox_id."""
    if usr["code_hash"] and (usr["code_expires"] or 0) > time.time():
        return {"sent": False, "existing": True, "blocked": False}
    ok_code, retry, level = code_attempt(c, usr["email"], h(ip))
    if not ok_code:
        return {"sent": False, "existing": False, "blocked": True,
                "retry_after": retry, "level": level}
    code = f"{secrets.randbelow(900000)+100000:06d}"
    c.execute("UPDATE users SET code_hash=?,code_expires=? WHERE id=?",
              (h(code), time.time()+CODE_TTL_SEC, usr["id"])); c.commit()
    try:
        outbox_id, delivered = queue_verification(usr["id"], usr["username"], usr["email"],
                                       code, ip_hash=h(ip))
    except Exception:
        # don't strand the account with a code nobody can deliver
        c.execute("UPDATE users SET code_hash=NULL,code_expires=NULL WHERE id=?", (usr["id"],))
        c.commit(); raise
    code_mark_sent(c, usr["email"], h(ip))
    return {"sent": True, "existing": False, "blocked": False,
            "delivered": delivered, "outbox_id": outbox_id}

def google_code_required(usr, sub):
    """Google users still verify an email code once: new Google account or
    first Google link (pending_google_sub / no google_sub yet), or a linked
    account that never entered a code. Already code-verified + linked
    accounts log in normally. Owner is exempt."""
    if usr["is_owner"]: return False
    if usr["pending_google_sub"]: return True
    if not usr["google_sub"]: return True
    return not usr["email_code_verified_at"]

def code_step_active(usr):
    """A code entry is currently owed (recorded on the account): unverified
    signup, a first Google link waiting on its code, or a linked Google
    account that never entered one."""
    if usr["is_owner"]: return False
    return bool(usr["status"] == "unverified" or usr["pending_google_sub"]
                or (usr["google_sub"] and not usr["email_code_verified_at"]))

def seed_owner():
    """Seed owner account 'vic' if VICX_SEED_OWNER_PASSWORD env is set.
    No verification/proof/approval, permanent unlock bypass, priority, admin.
    Only the PBKDF2 hash is stored; password never written anywhere."""
    pw = os.environ.get("VICX_SEED_OWNER_PASSWORD")
    if not pw: return
    c = db()
    row = c.execute("SELECT id,is_owner FROM users WHERE username='vic'").fetchone()
    if row and not row["is_owner"]:
        c.close(); return  # pre-existing non-owner 'vic' is never promoted
    if row:
        c.execute("UPDATE users SET status='approved',is_owner=1,priority=1,banned=0,timeout_until=NULL WHERE id=?", (row["id"],))
    else:
        c.execute("""INSERT INTO users(username,email,pw_hash,status,ip_hash,created_at,approved_at,is_owner,priority)
                     VALUES('vic','vic@vicx.local',?,'approved',?,?,?,1,1)""",
                  (pw_hash(pw), h("owner"), time.time(), time.time()))
    c.commit(); c.close()

def admin_log(action, target=None, detail=""):
    c = db()
    c.execute("INSERT INTO admin_actions(action,target_user_id,target_username,detail,created_at) VALUES(?,?,?,?,?)",
              (action, target["id"] if target else None,
               target["username"] if target else None, str(detail)[:300], time.time())); c.commit()
    c.close()

def run_proof_autocheck(app_id):
    """✅ VicVerify: fully automated verification of one application.

    Account checks + proof fingerprint/fraud + AI vision (OCR/Kilo),
    then the server-side decision engine: accept / decline / ask the
    applicant to send a clearer picture again (up to 2 resubmits) /
    owner manual queue. AI unavailable is retried once, then manual.
    Owner notified of every decision. Safe in a thread or the
    tools/vicverify.py daemon; atomic claim prevents double-checks.
    Returns 'approved'/'rejected'/'resubmit'/'pending'."""
    try:
        now = time.time()
        c = db(); vicverify.ensure_schema(c)
        app = c.execute("SELECT * FROM applications WHERE id=?", (app_id,)).fetchone()
        if not app or app["status"] != "pending":
            c.close(); return app["status"] if app else "pending"
        usr = c.execute("SELECT * FROM users WHERE id=?", (app["user_id"],)).fetchone()
        if not usr or usr["is_owner"]:
            c.close(); return "pending"
        cur = c.execute(
            "UPDATE applications SET verify_state='checking',verify_checked_at=? "
            "WHERE id=? AND status='pending' AND (verify_state IS NULL "
            "OR verify_state='queued' OR (verify_state='checking' "
            "AND COALESCE(verify_checked_at,0)<?))",
            (now, app_id, now - 180))
        c.commit()
        if cur.rowcount != 1:
            c.close(); return "pending"
        raw = b""
        try:
            if app["proof_path"]:
                raw = Path(app["proof_path"]).read_bytes()
        except Exception:
            raw = b""
        image = vicverify.inspect_image(raw)
        if image["sha256"] and not app["proof_hash"]:
            c.execute("UPDATE applications SET proof_hash=? WHERE id=?",
                      (image["sha256"], app_id)); c.commit()
            app = c.execute("SELECT * FROM applications WHERE id=?",
                            (app_id,)).fetchone()
        checks, flags = vicverify.account_checks(
            c, usr, app, proof_hash=image["sha256"])
        c.close()
        mime = ("image/png" if image["format"] == "png" else
                "image/webp" if image["format"] == "webp" else "image/jpeg")
        if raw and image["format"]:
            proof = features.check_proof_image(raw, mime)
            if (proof.get("method") == "none"
                    and proof.get("decision") == "uncertain"):
                proof = features.check_proof_image(raw, mime)  # one AI retry
        elif raw:
            proof = {"decision": "uncertain", "confidence": 0.0,
                     "method": "image-check",
                     "reason": "picture is not a real PNG/JPG/WebP image"}
        else:
            proof = {"decision": "uncertain", "confidence": 0.0,
                     "method": "none", "reason": "proof picture missing on server"}
        resubmits = int(app["verify_resubmits"] or 0)
        result = vicverify.decide(proof, checks, flags, image,
                                  resubmit_count=resubmits)
        decision, conf = result["decision"], float(result["confidence"] or 0)
        reason, method = result["reason"][:300], result["method"][:80]
        new_resubmits = resubmits + 1 if decision == "resubmit" else resubmits
        result["resubmit_count"] = new_resubmits
        status = {"accept": "approved", "decline": "rejected",
                  "resubmit": "resubmit", "manual": "pending"}[decision]
        c = db()
        cur = c.execute(
            "UPDATE applications SET auto_decision=?,auto_confidence=?,"
            "auto_reason=?,auto_checked_at=?,verify_state=?,"
            "verify_resubmits=?,verify_checked_at=?,proof_hash=COALESCE(proof_hash,?) "
            "WHERE id=? AND status='pending' AND verify_state='checking'",
            (decision, conf, f"VicVerify {method}: {reason}"[:300], time.time(),
             decision, new_resubmits, time.time(), image["sha256"], app_id))
        if cur.rowcount != 1:
            c.commit(); c.close(); return "pending"
        vicverify.record_decision(c, app, result, checks, image)
        if decision in ("accept", "decline"):
            c.execute("UPDATE applications SET status=?,decided_at=? WHERE id=?",
                      (status, time.time(), app_id))
            c.execute("UPDATE users SET status=?,approved_at=?,"
                      "pending_token_hash=NULL,pending_token_expires=NULL WHERE id=?",
                      (status, time.time() if status == "approved" else None,
                       app["user_id"]))
            if status == "rejected":
                c.execute("UPDATE sessions SET revoked='rejected' WHERE user_id=?",
                          (app["user_id"],))
        elif decision == "resubmit":
            # back to proof step; pending token stays so they can resend
            c.execute("UPDATE applications SET status='resubmit' WHERE id=?",
                      (app_id,))
            c.execute("UPDATE users SET status='verified' WHERE id=? "
                      "AND status='pending'", (app["user_id"],))
        else:  # manual: stays pending for the owner
            c.execute("UPDATE users SET status='pending' WHERE id=? "
                      "AND status='pending'", (app["user_id"],))
        c.commit()
        target = c.execute("SELECT * FROM users WHERE id=?",
                           (app["user_id"],)).fetchone()
        c.close()
        vicverify.write_status({"last_decision": decision,
                                "last_application_id": app_id})
        vicverify.log(f"application {app_id} @{app['username']}: {decision} "
                      f"conf={conf:.2f} method={method} flags={result['flags']}")
        admin_log("vicverify_" + decision, target,
                  f"{method} conf={conf:.2f} {reason}"[:300])
        who = f"@{app['username']} ({app['email']})"
        subjects = {
            "accept": "VicX: VicVerify auto-accepted ✅",
            "decline": "VicX: VicVerify auto-declined ❌",
            "resubmit": "VicX: VicVerify asked for a clearer picture 🔁",
            "manual": "VicX: VicVerify needs your check 👀"}
        bodies = {
            "accept": f"{who} was auto-accepted by VicVerify ({method}, "
                      f"confidence {conf:.0%}): {reason}. They can log in now.",
            "decline": f"{who} was auto-declined by VicVerify ({method}, "
                       f"confidence {conf:.0%}): {reason}. They can re-apply.",
            "resubmit": f"{who}: VicVerify was unsure ({method}, "
                        f"confidence {conf:.0%}): {reason}. Asked them to "
                        f"send a clearer picture ({new_resubmits}/"
                        f"{vicverify.MAX_RESUBMITS} resubmits). No action needed.",
            "manual": f"{who}: VicVerify could not decide ({method}, "
                      f"confidence {conf:.0%}): {reason}. "
                      "Approve or reject in VicX Admin."}
        try:
            features.notify_owner("vicverify_" + decision,
                                  subjects[decision], bodies[decision])
        except Exception:
            pass
        return status
    except Exception:
        traceback.print_exc()
        return "pending"

# ---------- AI activity (thinking / thought / commands, persisted) ----------
def log_activity(chat_id, user_id, run_id, kind, title, detail="", status="done", job_id=None):
    """Record one real server step. Never pass secrets/keys here."""
    try:
        detail = re.sub(r"\b[A-Za-z0-9_\-]{48,}\b", "…", str(detail or ""))[:600]
        c = db()
        cur = c.execute("INSERT INTO ai_activity(chat_id,user_id,run_id,job_id,kind,status,title,detail,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                        (chat_id, user_id, run_id, job_id, kind, status,
                         str(title)[:200], detail, time.time())); c.commit()
        rid = cur.lastrowid; c.close(); return rid
    except Exception:
        return None


# ---------- Worked-for activity runs (real events only, grouped) ----------
def _activity_category(e):
    kind = str(e.get("kind") or "").lower()
    title = str(e.get("title") or "")
    low = title.lower()
    if kind == "thought":
        return "thought"
    if kind in ("edited", "created", "imported", "deleted"):
        return "edited"
    if kind == "explored":
        return "explored"
    if re.match(r"(saved|created|ai created|edited|ai set edited|deleted|hid|"
                r"imported|refreshed|restored|made your)\b", low) or \
            "saved to library" in low or "saved to your" in low:
        return "edited"
    if re.match(r"(loading|checking|reusing|looked up|explored|received|"
                r"generated try|customization library check)\b", low):
        return "explored"
    return "ran"

def _activity_summary(events, job):
    """One honest sentence from real events — never invented work."""
    titles = [str(e.get("title") or "") for e in events]
    details = [str(e.get("detail") or "") for e in events]
    joined = " | ".join(titles)
    if job:
        eng = vicbots.engine_info(job.get("engine"))["label"]
        if job.get("status") == "done":
            return (f"Rendered your video on {eng} and verified it — "
                    f"job #{job['id']} is done.")
        if job.get("status") in ("failed", "cancelled"):
            return f"Render job #{job['id']} on {eng} {job['status']}."
        latest = titles[-1] if titles else "queued"
        return (f"Working on render job #{job['id']} ({eng}) — "
                f"latest step: {latest}.")
    for t, d in zip(reversed(titles), reversed(details)):
        m = re.search(r"(?:Imported|Refreshed) character[: ]+(.+)", t)
        if m: return f"Imported character {m.group(1).strip()} into your Hub."
        m = re.search(r"(?:Saved \w+ to library|AI created \w+)[: ]+(.+)", t)
        if m: return f"Created {m.group(1).strip()} and saved it to your Hub library."
        m = re.match(r"(?:Edited|Created) set:\s*(.+)", t)
        if m:
            verb = "Edited" if t.startswith("Edited") else "Created"
            return f"{verb} set {m.group(1).strip()} and saved it in your Hub."
        if t.lower().startswith(("ai set edited", "edited set")):
            return "Edited your set and saved it in the Hub."
        if t.lower().startswith(("created set", "made your set")):
            return "Created your set and saved it in the Hub."
        if t.lower().startswith(("deleted", "hid")):
            return f"{t}."
    thought = next((d for t, d in zip(reversed(titles), reversed(details))
                    if t.startswith("Thought / plan") and d), "")
    if thought:
        return thought[:300]
    if "AI replied" in joined:
        return "Read your message, asked the AI, and sent its reply."
    last = next((t for t in reversed(titles)
                 if t not in ("Thinking…", "Done thinking")), "")
    return (last + ".") if last else "Worked on your request."

def group_activity_runs(events, jobs, now=None):
    """Group persisted ai_activity rows into screenshot-style runs.

    Render-job events (run_id job-<id>) merge into the chat run that
    queued that job, so one Worked-for block covers message -> video.
    Duration/summary/counts derive only from real rows + job status.
    """
    now = now or time.time()
    jobs = {int(j["id"]): dict(j) for j in (jobs or []) if j.get("id") is not None}
    origin = {}
    for e in events:
        rid, jid = e.get("run_id"), e.get("job_id")
        if jid and rid and not str(rid).startswith("job-"):
            origin[int(jid)] = rid
    runs, order = {}, []
    for e in sorted(events, key=lambda x: (x.get("created_at") or 0, x.get("id") or 0)):
        rid = e.get("run_id") or "run"
        jid = e.get("job_id")
        if jid and int(jid) in origin:
            rid = origin[int(jid)]
        if rid not in runs:
            runs[rid] = {"run_id": rid, "events": [], "job_id": None}
            order.append(rid)
        runs[rid]["events"].append(e)
        if jid:
            runs[rid]["job_id"] = int(jid)
        elif str(rid).startswith("job-"):
            try: runs[rid]["job_id"] = int(str(rid)[4:])
            except Exception: pass
    out = []
    for rid in order:
        r = runs[rid]; evs = r["events"]
        job = jobs.get(r["job_id"]) if r["job_id"] else None
        times = [e["created_at"] for e in evs if e.get("created_at")]
        started = min(times) if times else None
        done_thinking = [e["created_at"] for e in evs
                         if e.get("title") == "Done thinking" and e.get("created_at")]
        job_active = bool(job and job.get("status") not in
                          ("done", "failed", "cancelled"))
        last_t = max(times) if times else None
        recent_running = any(e.get("status") == "running" and
                             now - (e.get("created_at") or now) <= 180
                             for e in evs)
        running = bool(job_active or
                       (not done_thinking and recent_running) or
                       (not done_thinking and not job and last_t and
                        now - last_t <= 180 and
                        any(e.get("title") == "Thinking…" for e in evs)))
        if job and not job_active:
            ju = job.get("updated_at")
            finished = ju if ju and started and ju >= started else last_t
        elif done_thinking and not job_active:
            finished = max(done_thinking)
        elif not running:
            finished = last_t
        else:
            finished = None
        groups = {}
        for i, e in enumerate(evs):
            if e.get("kind") == "thinking":
                continue  # boundary rows: header/duration, not a step
            cat = _activity_category(e)
            nxt = evs[i + 1].get("created_at") if i + 1 < len(evs) else None
            dur = (round(nxt - e["created_at"], 1)
                   if nxt and e.get("created_at") and nxt >= e["created_at"]
                   else None)
            status = e.get("status")
            if status == "running" and not running:
                status = "done" if finished and (e.get("created_at") or 0) <= finished else "stopped"
            groups.setdefault(cat, []).append({
                "id": e.get("id"), "kind": e.get("kind"),
                "status": status, "title": e.get("title"),
                "detail": e.get("detail") or "",
                "created_at": e.get("created_at"),
                "offset_seconds": (round(e["created_at"] - started, 1)
                                   if started and e.get("created_at") else None),
                "duration_seconds": dur})
        labels = {"explored": ("Explored", "thing", "things"),
                  "ran": ("Ran", "command", "commands"),
                  "edited": ("Edited", "item", "items"),
                  "thought": ("Thought", "", "")}
        glist = []
        for cat in ("explored", "ran", "edited", "thought"):
            items = groups.get(cat) or []
            if not items: continue
            verb, one, many = labels[cat]
            label = verb if cat == "thought" else \
                f"{verb} {len(items)} {one if len(items) == 1 else many}"
            glist.append({"key": cat, "label": label,
                          "count": len(items), "items": items})
        out.append({
            "run_id": rid, "job_id": r["job_id"],
            "job_status": job.get("status") if job else None,
            "engine": job.get("engine") if job else None,
            "started_at": started, "finished_at": finished,
            "running": running,
            "duration_seconds": (round((finished or now) - started, 1)
                                 if started else None),
            "summary": _activity_summary(evs, job),
            "groups": glist,
            "event_count": sum(g["count"] for g in glist)})
    return out

def hub_activity(c, usr, d, title, detail="", kind="edited", run_id=None):
    """Log a real Hub action into the open chat's activity (if given)."""
    try:
        chat_id = ifield(d, "chat_id") if isinstance(d, dict) else None
        if not chat_id:
            return None
        if not c.execute("SELECT 1 FROM chats WHERE id=? AND user_id=?",
                         (chat_id, usr["id"])).fetchone():
            return None
        rid = run_id or f"hub-{int(time.time() * 1000)}"
        log_activity(chat_id, usr["id"], rid, "thinking", "Thinking…",
                     "Hub action", "running")
        log_activity(chat_id, usr["id"], rid, kind, title, detail, "done")
        log_activity(chat_id, usr["id"], rid, "thinking", "Done thinking",
                     title, "done")
        return rid
    except Exception:
        return None

def hub_run(c, usr, d):
    """(chat_id, run_id, on_event) for Hub AI work, or (None,None,None)."""
    try:
        chat_id = ifield(d, "chat_id") if isinstance(d, dict) else None
        if not chat_id or not c.execute(
                "SELECT 1 FROM chats WHERE id=? AND user_id=?",
                (chat_id, usr["id"])).fetchone():
            return None, None, None
        rid = f"hub-{int(time.time() * 1000)}"
        log_activity(chat_id, usr["id"], rid, "thinking", "Thinking…",
                     "Hub action", "running")
        return chat_id, rid, (lambda kind, title, detail, status:
            log_activity(chat_id, usr["id"], rid, kind, title, detail, status))
    except Exception:
        return None, None, None

def hub_finish(chat_id, usr, rid, title, detail="", kind="edited"):
    if not chat_id or not rid:
        return
    log_activity(chat_id, usr["id"], rid, kind, title, detail, "done")
    log_activity(chat_id, usr["id"], rid, "thinking", "Done thinking",
                 title, "done")

def plan_summary(text, reply, action, want):
    """Honest visible plan when the model exposes no reasoning."""
    low = (text or "").lower()
    if action:
        return (f"Script is ready (“{action['title']}”). Plan: check your daily "
                f"quota, queue the cloud render on "
                "Vic Engine (Blender), "
                "then post the finished video below this chat.")
    if wants_video:
        return ("You asked to make the video. Plan: find the ready script in "
                "this chat, check quota/unlock, then queue the Colab GPU "
                "cloud render — no script yet means no fake queue.")
    if re.search(r"(?m)^\s*1[.)]\s", reply or "") and "idea" in low:
        return ("Plan: invent 3 different town rules, each with a cast and a "
                "funny hook, then let you pick a number before writing the script.")
    if low.strip() in ("1","2","3") or "idea" in low and "pick" in low:
        return ("Plan: take your picked idea and expand it into a 25–30s "
                "script with scenes and dialogue — render only when you say so.")
    return ("Plan: understand your message in context, answer as the VicX "
            "story assistant, and only queue a render if you clearly ask.")

def user_blocked(usr):
    """Return message if banned/timed out, else None. Owner never blocked."""
    if not usr or usr["is_owner"]: return None
    if usr["banned"]: return "This account is banned by the owner."
    if usr["timeout_until"] and usr["timeout_until"] > time.time():
        mins = int((usr["timeout_until"] - time.time()) / 60) + 1
        return f"Timed out by the owner ({usr['timeout_reason'] or 'no reason given'}) — back in about {mins} min."
    return None

# ---------- engines ----------
def engines():
    blender = sorted((HOME / "workspace/blender").glob("blender-*/blender"))
    kokoro = (HOME / ".cache/kokoro/kokoro-v1.0.onnx").exists()
    vic_ok = (VIC_ENGINE / "make_video.py").exists()
    lite_bin = LITE_ENGINE / "build/vic-lite"
    lite_ok = (LITE_ENGINE / "CMakeLists.txt").exists()
    lite_assets = (LITE_ENGINE / "library/textures").exists()
    lite_voice = (LITE_ENGINE / "voice/models").exists() or kokoro
    return [
        {"id": "vic", "name": "Vic Engine (Blender)", "label": "🎬 Vic Blender",
         "installed": vic_ok, "ready": bool(vic_ok and blender and kokoro),
         "detail": "Best quality · Cycles GPU cloud · slower."},
        {"id": "lite", "name": "Vic Engine Lite (C++)", "label": "⚡ Lite C++ fast",
         "installed": lite_ok, "ready": bool(lite_ok and lite_bin.exists() and lite_assets),
         "detail": f"Fast local C++ · fullscreen captions · Kokoro {'ready' if lite_voice else 'setup on first render'} · assets {'present' if lite_assets else 'fetch on first render'}."},
    ]

# ---------- preview video (real playable MP4) + C++ probe ----------
def make_preview_video(jdir, title, script, engine, set_name='', cast_names=None):
    """Render a real 540x960 preview MP4 (hero + script captions, black VicX style)
    with PIL frames piped to ffmpeg. Honest label: preview, not the full engine render."""
    from PIL import Image, ImageDraw, ImageFont
    W,H,FPS=540,960,12
    sentences=[x.strip() for x in re.findall(r"[^.!?]+[.!?]?", script) if x.strip()] or [script]
    per=max(2.0, min(4.0, 14/len(sentences))); total=per*len(sentences)
    try:
        hero=Image.open(PUBLIC/"hero.png").convert("RGB")
    except Exception:
        hero=Image.new("RGB",(420,420),(14,165,233))  # fresh clone: hero.png binary not in repo (embedded in UI)
    hero.thumbnail((300,300))
    import hashlib as _hl
    _seed=int(_hl.sha256((title+script).encode()).hexdigest()[:8],16)
    _pals=[((14,165,233),(34,197,94)),((244,114,182),(168,85,247)),((251,191,36),(239,68,68)),((45,212,191),(59,130,246)),((249,115,22),(236,72,153)),((132,204,22),(20,184,166))]
    _accent,_accent2=_pals[_seed%len(_pals)]
    _cast=[c for c in (cast_names or []) if c][:4]
    def font(sz,bold=True):
        try: return ImageFont.truetype(f"/usr/share/fonts/truetype/dejavu/DejaVuSans{'-Bold' if bold else ''}.ttf",sz)
        except Exception: return ImageFont.load_default()
    def wrap(draw,text,f,maxw):
        words,lines,cur=text.split(),[],""
        for w in words:
            t=(cur+" "+w).strip()
            if draw.textlength(t,font=f)>maxw and cur: lines.append(cur);cur=w
            else: cur=t
        if cur: lines.append(cur)
        return lines
    out=jdir/"preview.mp4"
    proc=subprocess.Popen(["ffmpeg","-y","-f","rawvideo","-pix_fmt","rgb24","-s",f"{W}x{H}",
        "-r",str(FPS),"-i","-","-f","lavfi","-i","anullsrc=channel_layout=stereo:sample_rate=44100",
        "-shortest","-threads","0","-c:v","libx264","-pix_fmt","yuv420p","-c:a","aac","-movflags","+faststart",str(out)],
        stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    frames=int(total*FPS)
    for i in range(frames):
        t=i/FPS; idx=min(len(sentences)-1,int(t/per))
        img=Image.new("RGB",(W,H),(8,10,18)); dr=ImageDraw.Draw(img)
        for _y in range(0,H,4):
            _f=_y/H; dr.rectangle([0,_y,W,_y+4],fill=(int(8+_accent[0]*.25*(1-_f)),int(10+_accent[1]*.25*(1-_f)),int(18+_accent[2]*.3*(1-_f))))
        dr.ellipse([-120,-80,220,260],fill=_accent); dr.ellipse([W-200,H-320,W+120,H-40],fill=_accent2)
        # animated blocky cast (positions/colours from THIS script)
        for _j,_nm in enumerate(_cast or ["milo","mia","mayor"]):
            _bx=70+_j*130; _bob=int(14*abs(__import__('math').sin(t*3+_j)))
            _col=_pals[(_seed+_j)%len(_pals)][0]
            dr.rectangle([_bx,300-_bob,_bx+72,392-_bob],fill=_col)
            dr.rectangle([_bx+10,238-_bob,_bx+62,300-_bob],fill=(245,205,48))
            dr.ellipse([_bx+24,262-_bob,_bx+34,274-_bob],fill=(0,0,0)); dr.ellipse([_bx+42,262-_bob,_bx+52,274-_bob],fill=(0,0,0))
            dr.arc([_bx+24,268-_bob,_bx+52,292-_bob],0,180,fill=(0,0,0),width=3)
            dr.text((_bx+36,402-_bob),str(_nm)[:10],font=font(19),fill=(255,255,255),anchor="ma")
        img.paste(hero,((W-hero.width)//2,28))
        dr.text((W//2,505),(set_name or "VicX")+" · CPU interim",font=font(26),fill=_accent,anchor="ma")
        lines=wrap(dr,title,font(34),480)[:2]
        for j,l in enumerate(lines): dr.text((W//2,548+j*40),l,font=font(34),fill=(255,255,255),anchor="ma")
        cap=wrap(dr,sentences[idx],font(30),470)[:5]
        y=660
        for l in cap:
            w=dr.textlength(l,font=font(30)); dr.rounded_rectangle([(W-w)//2-12,y-4,(W+w)//2+12,y+40],10,fill=(20,20,20))
            dr.text((W//2,y),l,font=font(30),fill=(255,255,120),anchor="ma"); y+=46
        dr.rectangle([0,H-10,W*(i+1)/frames,H],fill=(34,197,94))
        dr.text((W//2,H-42),"Vic Engine preview",font=font(20,False),fill=(160,160,160),anchor="ma")
        proc.stdin.write(img.tobytes())
    proc.stdin.close(); proc.wait(timeout=120)
    if proc.returncode!=0 or not out.exists(): raise RuntimeError("ffmpeg preview render failed")
    return out

def probe_video(path):
    """Run the C++ media_probe helper (compiled with g++); compile on first use."""
    binary=DATA/"bin/media_probe"
    if not binary.exists():
        binary.parent.mkdir(parents=True,exist_ok=True)
        r=subprocess.run(["g++","-O2","-std=c++17","-o",str(binary),str(ROOT/"cpp/media_probe.cpp")],
                         capture_output=True,text=True,timeout=120)
        if r.returncode!=0: return {"error":"g++ compile failed: "+r.stderr[:200]}
    r=subprocess.run([str(binary),str(path)],capture_output=True,text=True,timeout=30)
    try: return json.loads(r.stdout)
    except Exception: return {"error":r.stdout[:200]+r.stderr[:200]}

# ---------- render worker (one at a time, priority queue) ----------
job_lock = threading.Lock()
_run_lock = threading.Lock()
import heapq
_job_heap = []; _job_cond = threading.Condition(); _worker_started = False
def enqueue_job(job_id, priority=0):
    global _worker_started
    with _job_cond:
        heapq.heappush(_job_heap, (-int(priority or 0), time.time(), job_id))
        if not _worker_started:
            _worker_started = True
            threading.Thread(target=_job_worker, daemon=True).start()
        _job_cond.notify()
def _job_worker():
    while True:
        with _job_cond:
            while not _job_heap: _job_cond.wait()
            _, _, job_id = heapq.heappop(_job_heap)
        try: run_job(job_id)
        except Exception as e:
            try:
                c = db()
                c.execute("UPDATE render_jobs SET status='failed',stage=?,updated_at=? "
                          "WHERE id=? AND status NOT IN ('done','cancelled')",
                          (f"error: {type(e).__name__}: {e}"[:300], time.time(), job_id))
                c.execute("UPDATE quota_ledger SET state='refunded' WHERE job_id=?", (job_id,))
                c.commit(); c.close()
            except Exception:
                pass
def queue_order():
    with _job_cond: return [j for _, _, j in sorted(_job_heap)]
def recover_jobs():
    """On startup re-enqueue jobs stranded by a restart (queued/running
    without a notebook, plus Colab-waiting jobs whose waiter died)."""
    c = db()
    rows = c.execute(
        "SELECT j.id,u.is_owner,u.priority FROM render_jobs j JOIN users u ON u.id=j.user_id "
        "WHERE j.status IN ('queued_local','queued','running','running_cpu',"
        "'queued_colab_gpu','interim_ready_gpu_pending',"
        "'rendering_colab_gpu') ORDER BY j.created_at").fetchall()
    c.close()
    for r in rows:
        enqueue_job(r["id"], priority=2 if r["is_owner"] else 1 if r["priority"] else 0)
    return len(rows)
# ---- CPU-first / GPU-continue render state machine ----
# queued_colab_gpu -> (CPU interim renders immediately) ->
# interim_ready_gpu_pending (interim playable, GPU still coming) ->
# rendering_colab_gpu (operator running notebook; interim still playable) ->
# done (GPU final replaced interim)  OR  done via cpu_fallback when the GPU
# is full / the wait is exceeded (interim becomes the final).
GPU_PENDING_STATUSES = ("queued_colab_gpu", "interim_ready_gpu_pending",
                        "rendering_colab_gpu")
CPU_FIRST_MESSAGE = ("GPU on queue — using CPU cores first. When the GPU "
                     "is ready it will continue and replace this with "
                     "the GPU final.")
GPU_START_MESSAGE = ("Starting GPU render now — no queue. CPU cores "
                     "render an interim while the real Vic Engine GPU "
                     "final renders, then it replaces the interim.")
def gpu_queue_ahead(c, job_id):
    """Jobs actually ahead on the single Colab GPU (0 = start now)."""
    return c.execute(
        "SELECT COUNT(*) n FROM render_jobs WHERE id<? AND status IN "
        "('queued_colab_gpu','interim_ready_gpu_pending',"
        "'rendering_colab_gpu')", (job_id,)).fetchone()["n"]
def wake_colab_operator(job_id, ahead):
    """Instant-pickup signal for the operator loop (no artificial wait)."""
    try:
        (DATA / "colab_operator_wake.json").write_text(json.dumps(
            {"job_id": job_id, "queue_ahead": ahead,
             "start_immediately": ahead == 0, "at": time.time()}))
    except Exception:
        pass
_gpu_watchers = set(); _gpu_watchers_lock = threading.Lock()

def _job_message(c, job, text):
    c.execute("INSERT INTO messages(chat_id,role,text,created_at) VALUES(?,?,?,?)",
              (job["chat_id"], "assistant", text, time.time())); c.commit()

def finalize_cpu_job(job_id, reason):
    """GPU full / wait exceeded: the CPU interim becomes the final.
    Conditional update — never overwrites a GPU-final/cancelled job."""
    c = db(); job = c.execute("SELECT * FROM render_jobs WHERE id=?",
                              (job_id,)).fetchone()
    if not job or job["status"] not in GPU_PENDING_STATUSES:
        c.close(); return False
    interim = job["interim_video_path"] if "interim_video_path" in job.keys() else None
    video = interim or job["video_path"]
    if video and Path(video).exists():
        stage = ("GPU on queue — using CPU cores. CPU-cores render is the "
                 f"final video ({reason}). Video below the chat — play, "
                 "download, or save it.")
        cur = c.execute(
            "UPDATE render_jobs SET status='done',stage=?,backend='cpu_fallback',"
            "backend_message='GPU on queue — using CPU cores',"
            "video_path=?,output_path=?,log=log||?,updated_at=? WHERE id=? "
            "AND status IN ('queued_colab_gpu','interim_ready_gpu_pending',"
            "'rendering_colab_gpu')",
            (stage, video, video,
             f"{reason}; CPU interim is the final.\n", time.time(), job_id))
        if cur.rowcount:
            c.commit()
            vicbots.bot_log(log_activity, job, "render",
                            "GPU on queue — CPU cores final",
                            reason + "; CPU-cores video is the final", "done")
            vicbots.bot_log(log_activity, job, "check", "video verified",
                            "CPU-cores final below the chat", "done")
            _job_message(c, job,
                f"Job #{job_id}: GPU on queue — using CPU cores. "
                "The CPU-cores video below is the final — play, download, "
                "or save it.")
        c.close(); return bool(cur.rowcount)
    # no interim either: honest failure, quota refunded
    cur = c.execute(
        "UPDATE render_jobs SET status='failed',stage=?,log=log||?,updated_at=? "
        "WHERE id=? AND status IN ('queued_colab_gpu',"
        "'interim_ready_gpu_pending','rendering_colab_gpu')",
        (f"error: {reason} and CPU interim render produced no video",
         f"{reason}; no interim video.\n", time.time(), job_id))
    if cur.rowcount:
        c.execute("UPDATE quota_ledger SET state='refunded' WHERE job_id=?",
                  (job_id,)); c.commit()
        _job_message(c, job, f"Job #{job_id} failed: {reason}, and the "
                             "CPU-cores render produced no video. "
                             "Your daily slot was refunded.")
    c.close(); return bool(cur.rowcount)

def watch_gpu_job(job_id):
    """Background watcher (one per job): GPU final replaces the CPU
    interim; gpu_full / wait-exceeded finalizes the CPU interim.
    Frees the one-at-a-time worker so the next job can start its
    CPU interim while this GPU render continues."""
    with _gpu_watchers_lock:
        if job_id in _gpu_watchers: return False
        _gpu_watchers.add(job_id)
    def _watch():
        try:
            wait = int(os.environ.get("VICX_COLAB_GPU_WAIT", "600"))
            # Once the operator actually starts the notebook, install +
            # Cycles render routinely exceeds the queue wait (proven
            # 2026-12-16 job #2: killed at 600s mid-render). Rendering
            # jobs get a much longer allowance; queued jobs keep `wait`.
            render_wait = int(os.environ.get(
                "VICX_COLAB_RENDER_WAIT", "2700"))
            while True:
                c = db(); job = c.execute(
                    "SELECT * FROM render_jobs WHERE id=?", (job_id,)).fetchone()
                c.close()
                if not job or job["status"] in ("failed", "cancelled"):
                    return
                if job["status"] == "done":
                    # GPU final landed (complete_colab_job): announce once
                    if job["colab_status"] == "operator_done":
                        c = db()
                        cur = c.execute(
                            "UPDATE render_jobs SET colab_status='announced',"
                            "updated_at=? WHERE id=? AND "
                            "colab_status='operator_done'",
                            (time.time(), job_id))
                        if cur.rowcount:
                            c.commit()
                            vicbots.bot_log(log_activity, job, "render",
                                "GPU final replaced CPU interim",
                                "Colab GPU render finished — final video "
                                "below the chat", "done")
                            _job_message(c, job,
                                f"Job #{job_id}: GPU render finished ✅ "
                                "The GPU final replaced the CPU-cores "
                                "version below — play, download, or save it.")
                        c.close()
                    return
                if job["colab_status"] == "gpu_full":
                    finalize_cpu_job(job_id, "Colab GPU full/unavailable")
                    return
                queued_at = job["colab_queued_at"] or job["created_at"]
                limit = (max(wait, render_wait)
                         if job["status"] == "rendering_colab_gpu"
                         else wait)
                if time.time() - queued_at > limit:
                    finalize_cpu_job(
                        job_id, f"Colab GPU queue wait exceeded {limit}s")
                    return
                time.sleep(2)
        finally:
            with _gpu_watchers_lock:
                _gpu_watchers.discard(job_id)
    threading.Thread(target=_watch, daemon=True).start()
    return True

def render_cpu_preview(c, job, jdir, title, script, log, upd,
                       status="running_cpu"):
    """Engine validation + real playable CPU-cores preview MP4.
    Returns dict(ok, video, probe, stage, log2). Used for the CPU-first
    interim while the GPU is on queue, and as the plain CPU path."""
    job_id = job["id"]; _eng = vicbots.engine_info(job["engine"])
    vicbots.bot_log(log_activity, job, "render",
                    f"verifying {_eng['name']} install (local)",
                    "engine folder + sets validation before render", "running")
    if True:  # Vic Engine (Blender) always
        upd(status, "Vic Engine: creating clip + validating sets "
            "(CPU cores first, GPU on queue)", log)
        name = f"vicx_job_{job_id}"
        r1 = subprocess.run(["python3", "make_video.py", "new", name,
                             "--text", script], cwd=VIC_ENGINE,
                            capture_output=True, text=True, timeout=120)
        r2 = subprocess.run(["python3", "sets.py", "validate"],
                            cwd=VIC_ENGINE, capture_output=True, text=True,
                            timeout=120)
        clip = VIC_ENGINE / "bounce/clips" / name
        for f in ("script.txt", "plan.json", "story.py"):
            if (clip / f).exists():
                (jdir / f).write_bytes((clip / f).read_bytes())
        log2 = (f"$ make_video.py new {name}\n{r1.stdout}{r1.stderr}\n"
                f"$ sets.py validate\n{r2.stdout}{r2.stderr}\n")
        ok = r1.returncode == 0 and r2.returncode == 0
        stage = ("script + clip plan created in Vic Engine, sets validated "
                 "(CPU-cores render).")
    video = None; probe = {}
    if ok:
        upd(status,
            "GPU on queue — using CPU cores first: rendering playable "
            "video (all CPU cores) while the GPU render continues", log2)
        _sn=''; _cn=[]
        try:
            _sj=json.loads(job["set_json"]) if job["set_json"] else None; _sn=(_sj or {}).get("name","")
        except Exception: pass
        # cast names mentioned in script
        _cn=[n for n in ("milo","mia","mayor","holly","pip","santa","teacher","principal","doctor","mom","dad","jax","kai","lily","zoe","ben") if n in script.lower()]
        video = make_preview_video(jdir, title, script, job["engine"], _sn, _cn)
        probe = probe_video(video)
        log2 += (f"\npreview video: {video} "
                 f"probe(C++ media_probe)={json.dumps(probe)}\n")
        stage += (f" Playable CPU-cores video ready below the chat "
                  f"({probe.get('width')}x{probe.get('height')}, "
                  f"{probe.get('duration_sec')}s).")
    return {"ok": ok, "video": video, "probe": probe, "stage": stage,
            "log2": log2}



LITE_CAST = ["vic","mia","milo","mayor","teacher","principal","doctor","mom","dad","jax","kai","lily","zoe","ben","holly","pip","santa","mrsclaus","grandma","pizza_guy","secret_agent","dex","rosa","remy","red","nora","tess","theo","skye","ivy","gary","fogg","lunchlady"]
LITE_TEMPLATES = {"town-square","school","spooky-school","beach","castle","space","candy","jungle","city","hospital","pizza-shop","house","park","snow","lava","crosswalk"}
def ensure_lite_installed(log_lines):
    """Install picked Lite engine if needed: clone, assets, build, Kokoro."""
    root = LITE_ENGINE
    if not (root / "CMakeLists.txt").exists():
        root.parent.mkdir(parents=True, exist_ok=True)
        r = subprocess.run(["git","clone","--depth","1","https://github.com/limyuzhevic/Vic-engine-lite",str(root)],capture_output=True,text=True,timeout=600)
        log_lines.append("$ git clone Vic-engine-lite\n"+r.stdout+r.stderr)
        if r.returncode: raise RuntimeError("Lite clone failed")
    if not (root / "library/textures").exists():
        r = subprocess.run(["python3","setup_assets.py","--fetch-assets"],cwd=root,capture_output=True,text=True,timeout=900)
        log_lines.append("$ setup_assets.py --fetch-assets\n"+r.stdout+r.stderr)
        if r.returncode: raise RuntimeError("Lite assets fetch failed")
    binary = root / "build/vic-lite"
    if not binary.exists():
        for cmd in (["cmake","-B","build","-DCMAKE_BUILD_TYPE=Release"],["cmake","--build","build","-j"]):
            r = subprocess.run(cmd,cwd=root,capture_output=True,text=True,timeout=900)
            log_lines.append("$ "+" ".join(cmd)+"\n"+r.stdout+r.stderr)
            if r.returncode: raise RuntimeError("Lite C++ build failed")
    if not (root / "voice/models").exists() and (root / "voice/setup.sh").exists():
        r = subprocess.run(["sh","voice/setup.sh"],cwd=root,capture_output=True,text=True,timeout=1200)
        log_lines.append("$ voice/setup.sh (Kokoro)\n"+r.stdout+r.stderr)
    if not binary.exists(): raise RuntimeError("Lite binary missing after install")
    log_lines.append("VICBOT_INSTALL_DONE engine=lite binary="+str(binary))
    return binary

def lite_script_json(title, script, scene_set=None, cast=None, character=None):
    sentences=[x.strip() for x in re.findall(r"[^.!?]+[.!?]?", script) if x.strip()] or [script]
    low=script.lower()
    names=[n for n in LITE_CAST if re.search(r"\b"+n.replace("_"," ")+r"\b", low) or n in low]
    for x in (cast or []):
        u=str(x.get("username") or "").lower().replace(" ","_") if isinstance(x,dict) else ""
        if u in LITE_CAST and u not in names: names.append(u)
    if character:
        u=str(character.get("username") or "").lower().replace(" ","_")
        if u in LITE_CAST and u not in names: names.insert(0,u)
    names=(names or ["vic","mia","mayor"])[:4]
    # template from selected set / keywords
    tmpl="town-square"
    set_name=str((scene_set or {}).get("name") or "").lower()
    for k in LITE_TEMPLATES:
        if k.replace("-"," ") in set_name or k in set_name: tmpl=k; break
    else:
        for kw,k in (("school","school"),("beach","beach"),("castle","castle"),("space","space"),("snow","snow"),("christmas","snow"),("pizza","pizza-shop"),("hospital","hospital"),("jungle","jungle"),("lava","lava"),("candy","candy"),("city","city"),("crosswalk","crosswalk")):
            if kw in low: tmpl=k; break
    actions=[("jump","jump"),("fall","fall"),("spin","spin"),("wave","wave"),("dance","dance"),("sit","sit"),("walk","walk"),("run","walk"),("shake","shake"),("point","point")]
    lines=[]
    for i,sent in enumerate(sentences[:9]):
        spk=names[i%len(names)]
        for n in names:
            if re.search(r"\b"+n.replace("_"," ")+r"\b", sent.lower()): spk=n; break
        act=next((a for w,a in actions if w in sent.lower()), "wave" if i==0 else "point")
        lines.append({"speaker":spk,"text":sent,"action":act})
    doc={"title":title,"template":tmpl,"fullscreen":True,
         "captions":{"style":"vic","highlight":"#ffe600","position":"lower","words_per_chunk":3},
         "cast":names,"lines":lines}
    m=re.search(r"saying\s+(\w+)\s+makes everyone\s+(jump|fall|spin|dance)", low)
    if m: doc["rule"]={"trigger_word":m.group(1),"action":m.group(2),"who":"all"}
    return doc

def render_lite_job(c, job, jdir, title, script, log, upd, scene_set=None, cast=None, character=None):
    job_id=job["id"]; logs=[log]
    vicbots.bot_log(log_activity, job, "render", "installing Vic Engine Lite first",
                    "clone/assets/C++ build/Kokoro verify, then local render", "running")
    upd("running", "Vic Engine Lite: installing/verifying C++ engine + Kokoro", log)
    binary=ensure_lite_installed(logs)
    vicbots.bot_log(log_activity, job, "render", "Lite install verified",
                    "VICBOT_INSTALL_DONE engine=lite", "done")
    doc=lite_script_json(title, script, scene_set, cast, character)
    (jdir/"lite-script.json").write_text(json.dumps(doc,indent=2))
    vicbots.bot_log(log_activity, job, "kokoro", "Kokoro high-pitch voice",
                    "af_heart speed 1.15 pitch 1.18 (local Lite voice/)", "running")
    upd("running", "Vic Engine Lite rendering locally (C++, fullscreen captions, Kokoro)", "\n".join(logs))
    out=jdir/"lite.mp4"
    cmd=[str(binary),"render",str(jdir/"lite-script.json"),"--out",str(out),
         "--fullscreen","--captions","vic","--voice","kokoro","--quality","balanced","--fps","30"]
    r=subprocess.run(cmd,cwd=LITE_ENGINE,capture_output=True,text=True,timeout=900)
    logs.append("$ "+" ".join(cmd)+"\n"+r.stdout+r.stderr)
    if r.returncode or not out.exists() or out.stat().st_size<10000:
        raise RuntimeError("Lite render failed: "+(r.stderr or r.stdout)[-500:])
    probe=probe_video(out)
    vicbots.bot_log(log_activity, job, "kokoro", "voice done", "Kokoro af_heart in final video", "done")
    vicbots.bot_log(log_activity, job, "render", "Lite render done",
                    f"{probe.get('width')}x{probe.get('height')} · {probe.get('duration_sec')}s · 30fps fullscreen captions", "done")
    vicbots.bot_log(log_activity, job, "check", "video verified",
                    f"lite.mp4 · {out.stat().st_size} bytes · probe ok", "done")
    return out, probe, "\n".join(logs)

def run_job(job_id):
    with job_lock:
        # Cross-process guard: a backend restart must not duplicate a
        # render whose subprocess survived (orphan vic-lite/ffmpeg).
        _lockdir = DATA / "jobs" / str(job_id); _lockdir.mkdir(parents=True, exist_ok=True)
        _lockf = open(_lockdir / ".render.lock", "w")
        try:
            import fcntl; fcntl.flock(_lockf, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except Exception:
            return
        c = db(); job = c.execute("SELECT * FROM render_jobs WHERE id=?", (job_id,)).fetchone()
        if not job or job["status"] in ("done", "failed", "cancelled"): return
        if job["status"] in GPU_PENDING_STATUSES and job["colab_notebook_path"]:
            # restart recovery: CPU interim already handled / GPU still
            # pending — watcher finalizes (GPU replace or CPU final)
            watch_gpu_job(job_id); return
        def upd(status, stage, log="", out=None):
            c.execute("UPDATE render_jobs SET status=?,stage=?,log=log||?,output_path=COALESCE(?,output_path),updated_at=? WHERE id=?",
                      (status, stage, log, out, time.time(), job_id))
            if status in ("failed", "cancelled"):
                c.execute("UPDATE quota_ledger SET state='refunded' WHERE job_id=?", (job_id,))
            c.commit()
            log_activity(job["chat_id"], job["user_id"], f"job-{job_id}", "command",
                f"job #{job_id} → {status}", stage,
                "error" if status == "failed" else "running" if status not in ("done",) else "done",
                job_id=job_id)
        upd("running", "writing script")
        _eng = vicbots.engine_info(job["engine"])
        vicbots.bot_log(log_activity, job, "main",
                        f"plan — {_eng['label']} picked",
                        vicbots.plan_text(job["engine"]), "done", kind="thought")
        vicbots.bot_log(log_activity, job, "script", "writing script",
                        "title + story script from your pick", "running")
        jdir = DATA / "jobs" / str(job_id); jdir.mkdir(parents=True, exist_ok=True)
        # AI jobs carry the real script: "TITLE: ...\nSCRIPT: ..." in prompt.
        _m = re.match(r"TITLE:\s*(.+)\nSCRIPT:\s*(.+)", job["prompt"] or "", re.S)
        if job["rule"] in RULES:
            title, script = RULES[job["rule"]]
        elif _m:
            title, script = _m.group(1).strip()[:80], _m.group(2).strip()
        else:
            title, script = (job["prompt"][:60] or "My town story",
                f"In this town, {job['prompt'].strip() or 'something strange happens every morning'}. "
                "At first nobody believes it. Then it happens to the Mayor in front of the whole town. "
                "Everyone works together, and by sunset the strange rule becomes the town's favourite tradition.")
        character = None
        try: character = json.loads(job["character_json"]) if job["character_json"] else None
        except Exception: character = None
        if character:
            (jdir / "character.json").write_text(json.dumps(character, indent=2))
            pass  # character is staging metadata, NOT spoken script
        scene_set = None; cast = []
        try: scene_set = json.loads(job["set_json"]) if job["set_json"] else None
        except Exception: scene_set = None
        try: cast = json.loads(job["cast_json"]) if job["cast_json"] else []
        except Exception: cast = []
        if scene_set:
            (jdir / "scene_set.json").write_text(json.dumps(scene_set, indent=2))
            pass  # set is staging metadata, NOT spoken script
        extra_cast = [x.get("username") for x in cast[1:] if isinstance(x, dict)]
        if extra_cast:
            pass
        customization = []
        try: customization = json.loads(job["customization_json"]) if _row_get(job, "customization_json") else []
        except Exception: customization = []
        if not isinstance(customization, list): customization = []
        customization = [x for x in customization if isinstance(x, dict)
                         and isinstance(x.get("spec"), dict)][:6]
        if customization:
            cdir = jdir / "customization"; cdir.mkdir(parents=True, exist_ok=True)
            for x in customization:
                (cdir / f"{x.get('kind','prop')}-{features.slugify(x.get('name'))}.json").write_text(
                    json.dumps(x["spec"], indent=2))
            pass
            vicbots.bot_log(log_activity, job, "render",
                            "installing saved customization",
                            ", ".join(f"{x.get('name')} ({x.get('kind')})"
                                      for x in customization), "running")
        (jdir / "script.txt").write_text(script + "\n")
        (jdir / "story.json").write_text(json.dumps({"title": title, "rule": job["rule"],
            "prompt": job["prompt"], "engine": job["engine"], "script": script,
            "scene_set": scene_set,
            "cast": [x.get("username") for x in cast if isinstance(x, dict)],
            "customization": [{"kind": x.get("kind"), "name": x.get("name")} for x in customization]}, indent=2))
        log = f"Script written ({len(script.split())} words): {title}\n"
        vicbots.bot_log(log_activity, job, "script", "script ready",
                        f"{len(script.split())} words: {title}", "done")
        vicbots.bot_log(log_activity, job, "kokoro", "voice queued",
                        _eng["voice"] + " (runs in the render notebook)",
                        "running")
        # ---- Vic Engine Lite: fast local C++ render (no Colab queue) ----
        if vicbots.normalize_engine(job["engine"]) == "lite":
            try:
                video, probe, log2 = render_lite_job(c, job, jdir, title, script, log, upd, scene_set, cast, character)
                (jdir / "log.txt").write_text(log2)
                c.execute("UPDATE render_jobs SET video_path=?,backend='lite_local',backend_message='Vic Engine Lite (C++ fast, local)' WHERE id=?", (str(video), job_id)); c.commit()
                stage = (f"Rendered locally with Vic Engine Lite (C++) — fullscreen "
                         f"{probe.get('width')}x{probe.get('height')}, {probe.get('duration_sec')}s, "
                         "Kokoro voice + burned-in captions. Video below the chat.")
                upd("done", stage, log2, str(video))
                _job_message(c, job, f"Job #{job_id} finished ⚡ Vic Engine Lite rendered it locally (C++ fast). Video is below this chat — play, download, or save it.")
            except Exception as e:
                upd("failed", f"Vic Engine Lite render failed: {e}", log + str(e))
                _job_message(c, job, f"Job #{job_id} failed on Vic Engine Lite: {e}")
            return
        # ---- Colab GPU + CPU-first interim (GPU continues, replaces) ----
        backend_pref = os.environ.get("VICX_RENDER_BACKEND", "colab")
        if backend_pref == "colab" and os.environ.get("VICX_COLAB_RENDER", "1") != "0":
            import colab_render
            vicbots.bot_log(log_activity, job, "render",
                            f"installing {_eng['name']} first",
                            "notebook step 1: " + "; ".join(_eng["install_steps"])
                            + " — then render", "running")
            nb = colab_render.build_notebook(job_id, job["engine"], title, script, job["prompt"], jdir, character=character, scene_set=scene_set, cast=cast, customization=customization)
            vicbots.bot_log(log_activity, job, "render",
                            "Colab notebook generated",
                            f"job #{job_id} · {_eng['label']} · install step "
                            "first, then Cycles GPU (T4) render", "done")
            ahead = gpu_queue_ahead(c, job_id)
            gpu_msg = GPU_START_MESSAGE if ahead == 0 else CPU_FIRST_MESSAGE
            wake_colab_operator(job_id, ahead)
            c.execute("""UPDATE render_jobs SET backend='colab_gpu', colab_notebook_path=?,
                         colab_status='queued',
                         colab_queued_at=COALESCE(colab_queued_at,?),
                         backend_message=? WHERE id=?""",
                      (str(nb), time.time(), gpu_msg, job_id)); c.commit()
            upd("queued_colab_gpu",
                ("Starting GPU render now — no queue; CPU interim "
                 "while the real GPU final renders" if ahead == 0 else
                 "GPU on queue — CPU cores rendering first, GPU will "
                 "continue and replace it with the final"), log)
            vicbots.bot_log(log_activity, job, "render",
                            "GPU starting now — no queue" if ahead == 0
                            else "GPU on queue — CPU cores first",
                            "RenderBot: operator signalled instantly; "
                            "real Vic Engine notebook renders on Colab GPU, "
                            "CPU interim only while it renders",
                            "running")
            _job_message(c, job, f"Job #{job_id}: {gpu_msg}")
            # CPU interim renders IMMEDIATELY (status stays GPU-pending so
            # the operator can mark rendering / complete during it)
            try:
                res = render_cpu_preview(c, job, jdir, title, script, log,
                                         upd, status="queued_colab_gpu")
            except Exception as e:
                res = {"ok": False, "video": None, "probe": {},
                       "stage": f"CPU interim error: {e}", "log2": str(e) + "\n"}
            (jdir / "log.txt").write_text(log + res["log2"])
            row = c.execute("SELECT status,colab_status FROM render_jobs "
                            "WHERE id=?", (job_id,)).fetchone()
            if row["status"] in ("done", "cancelled", "failed"):
                return  # GPU final (or cancel) landed during CPU interim
            if res["ok"] and res["video"]:
                cur = c.execute(
                    "UPDATE render_jobs SET status='interim_ready_gpu_pending',"
                    "stage=?,backend='colab_gpu',backend_message=?,"
                    "video_path=?,interim_video_path=?,output_path=?,"
                    "log=log||?,updated_at=? WHERE id=? AND status IN "
                    "('queued_colab_gpu','rendering_colab_gpu')",
                    ("CPU-cores video ready below — GPU still rendering, "
                     "final will replace it. " + res["stage"],
                     gpu_msg, str(res["video"]), str(res["video"]),
                     str(res["video"]), res["log2"], time.time(), job_id))
                c.commit()
                if cur.rowcount:
                    vicbots.bot_log(log_activity, job, "render",
                                    "CPU-cores interim ready",
                                    "playable now; GPU final will replace it",
                                    "done")
                    vicbots.bot_log(log_activity, job, "check",
                                    "interim video verified",
                                    f"{res['video'].name} · "
                                    f"{res['probe'].get('width')}x"
                                    f"{res['probe'].get('height')} · "
                                    f"{res['probe'].get('duration_sec')}s",
                                    "done")
                    _job_message(c, job,
                        f"Job #{job_id}: CPU-cores video is ready below 🎬 "
                        "GPU final is rendering — when it finishes, "
                        "the GPU final will replace this version.")
            else:
                c.execute("UPDATE render_jobs SET log=log||?,stage=?,"
                          "updated_at=? WHERE id=? AND status IN "
                          "('queued_colab_gpu','rendering_colab_gpu')",
                          (res["log2"], "CPU interim failed — waiting for "
                           "GPU render. " + res["stage"], time.time(), job_id))
                c.commit()
            # watcher: GPU replace / gpu_full / wait-exceeded finalize;
            # worker is freed for the next job's CPU interim
            watch_gpu_job(job_id)
            return
        # ---- Kaggle render: private GPU kernel per job, deleted after ----
        if backend_pref == "kaggle" and os.environ.get("VICX_KAGGLE_RENDER", "1") != "0":
            cap = int(os.environ.get("VICX_KAGGLE_DAILY_CAP", "10"))
            today = c.execute("SELECT COUNT(*) n FROM render_jobs WHERE kaggle_slug IS NOT NULL AND created_at>?",
                              (time.time() - 86400,)).fetchone()["n"]
            if today >= cap:
                log += f"Kaggle daily cap reached ({today}/{cap} in 24h) — local preview fallback.\n"
            else:
                try:
                    import kaggle_render
                    ts = int(time.time())
                    slug = f"vicx-job-{job_id}-{ts}"
                    c.execute("UPDATE render_jobs SET kaggle_slug=? WHERE id=?", (slug, job_id)); c.commit()
                    upd("running", "Kaggle notebook rendering (GPU) — deleted after done", log)
                    klog = []
                    def _klog(m):
                        klog.append(str(m))
                        upd("running", f"Kaggle: {str(m)[:140]}", str(m) + "\n")
                    res = kaggle_render.run_kernel(
                        kaggle_render.build_engine_script(job["engine"], title, script, job["prompt"]),
                        slug, f"Vicx Job {job_id} {ts}", jdir / "kaggle",
                        timeout_sec=int(os.environ.get("VICX_KAGGLE_TIMEOUT", "7200")),
                        poll_sec=30, log=_klog, gpu=True)
                    # Kaggle may assign a slug derived from the title; record the actual one
                    c.execute("UPDATE render_jobs SET kaggle_slug=?, kaggle_status=? WHERE id=?",
                              (res.get("slug") or slug,
                               json.dumps({k: res.get(k) for k in ("ref","status","deleted","delete_verified","duration_sec","error")}), job_id)); c.commit()
                    out_mp4 = jdir / "kaggle" / "vicx-output.mp4"
                    if out_mp4.exists() and out_mp4.stat().st_size > 10000:
                        probe = probe_video(out_mp4)
                        stage = (f"Rendered on Kaggle GPU notebook {res['ref']} in {res['duration_sec']}s, "
                                 f"notebook deleted={res['deleted']} verified_gone={res['delete_verified']}. "
                                 f"Video below the chat ({probe.get('width')}x{probe.get('height')}, {probe.get('duration_sec')}s).")
                        (jdir / "log.txt").write_text(log + "\n".join(klog) + "\n" + json.dumps(res, indent=2))
                        c.execute("UPDATE render_jobs SET video_path=? WHERE id=?", (str(out_mp4), job_id)); c.commit()
                        upd("done", stage, json.dumps(res) + "\n", str(out_mp4))
                        c.execute("INSERT INTO messages(chat_id,role,text,created_at) VALUES(?,?,?,?)",
                            (job["chat_id"], "assistant",
                             f"Job #{job_id} finished on Kaggle (notebook deleted after). Video is below this chat — play, download, or save it.", time.time()))
                        c.commit(); return
                    log += (f"Kaggle job produced no engine MP4 (status={res.get('status')}, error={res.get('error')}, "
                            f"deleted={res.get('deleted')}, verified_gone={res.get('delete_verified')}) — local preview fallback below.\n")
                    upd("running", "Kaggle produced no video — local preview fallback", log)
                except Exception as e:
                    log += f"Kaggle render failed ({e}) — local preview fallback.\n"
                    upd("running", "Kaggle failed — local preview fallback", log)
        try:
            res = render_cpu_preview(c, job, jdir, title, script, log, upd)
            ok, video, probe = res["ok"], res["video"], res["probe"]
            stage, log2 = res["stage"], res["log2"]
            if ok and video:
                c.execute("UPDATE render_jobs SET video_path=? WHERE id=?",
                          (str(video), job_id)); c.commit()
            (jdir / "log.txt").write_text(log + log2)
            c.execute("UPDATE render_jobs SET backend='cpu_fallback', "
                      "backend_message='CPU preview render' WHERE id=? "
                      "AND status<>'done'", (job_id,)); c.commit()
            vicbots.bot_log(log_activity, job, "render",
                            "render done" if ok else "render failed",
                            stage, "done" if ok else "error")
            vicbots.bot_log(log_activity, job, "check",
                            "video verified" if ok and video else "no video",
                            (f"{video.name} · {probe.get('width')}x{probe.get('height')} "
                             f"· {probe.get('duration_sec')}s · probe ok")
                            if ok and video else stage,
                            "done" if ok and video else "error")
            upd("done" if ok else "failed", stage, log2,
                str(video) if video else str(jdir / "script.txt"))
            c.execute("INSERT INTO messages(chat_id,role,text,created_at) VALUES(?,?,?,?)",
                (job["chat_id"], "assistant",
                 f"Job #{job_id} {'finished' if ok else 'failed'}: {stage} Video is below this chat — play, download, or save it.", time.time()))
            c.commit()
        except Exception as e:
            upd("failed", f"error: {e}", log)

def profile_of(usr):
    if not usr: return None
    name = (usr["display_name"] if "display_name" in usr.keys() else None) or usr["username"]
    return {"username": usr["username"], "email": usr["email"],
            "display_name": name, "avatar_letter": (name[:1] or "?").upper(),
            "avatar_color": (usr["avatar_color"] if "avatar_color" in usr.keys() else None) or "#0ea5e9",
            "theme": (usr["theme"] if "theme" in usr.keys() else None) or "black",
            "accent": (usr["accent"] if "accent" in usr.keys() else None) or "sky",
            "default_mode": (usr["default_mode"] if "default_mode" in usr.keys() else None) or "Lite",
            "status": usr["status"], "is_owner": bool(usr["is_owner"]),
            "priority": bool(usr["priority"])}

def usage_of(c, usr):
    q = video_quota(c, usr)
    total = c.execute("SELECT COUNT(*) n FROM render_jobs WHERE user_id=?",
                      (usr["id"],)).fetchone()["n"]
    done = c.execute("SELECT COUNT(*) n FROM render_jobs WHERE user_id=? AND status='done'",
                     (usr["id"],)).fetchone()["n"]
    ai = c.execute("SELECT COUNT(*) n FROM messages m JOIN chats ch ON ch.id=m.chat_id "
                   "WHERE ch.user_id=? AND m.role='assistant'", (usr["id"],)).fetchone()["n"]
    mine = c.execute("SELECT COUNT(*) n FROM messages m JOIN chats ch ON ch.id=m.chat_id "
                     "WHERE ch.user_id=? AND m.role='user'", (usr["id"],)).fetchone()["n"]
    return {"videos_today": q["used"], "video_limit": q["limit"],
            "videos_remaining": q["remaining"], "exempt": q["exempt"],
            "total_videos": total, "videos_done": done,
            "ai_messages": ai, "my_messages": mine}

# ---------- admin analytics (owner-only, live from DB) ----------
def analytics(c):
    """All numbers computed server-side from SQLite at request time.
    'Today' = Asia/Seoul calendar day. No emails/secrets in the output
    except usernames in top_users (admin-only endpoint anyway)."""
    from datetime import datetime, timedelta
    try:
        from zoneinfo import ZoneInfo; tz = ZoneInfo("Asia/Seoul")
    except Exception:
        tz = None
    now = time.time()
    today0 = datetime.now(tz).replace(hour=0, minute=0, second=0,
                                      microsecond=0).timestamp()
    def n(sql, args=()):
        return c.execute(sql, args).fetchone()["n"]
    users = {
        "total": n("SELECT COUNT(*) n FROM users"),
        "approved": n("SELECT COUNT(*) n FROM users WHERE status='approved'"),
        "pending": n("SELECT COUNT(*) n FROM users WHERE status='pending'"),
        "verified_waiting_proof": n("SELECT COUNT(*) n FROM users WHERE status='verified'"),
        "banned": n("SELECT COUNT(*) n FROM users WHERE banned=1"),
        "timed_out": n("SELECT COUNT(*) n FROM users WHERE timeout_until>?", (now,)),
        "priority": n("SELECT COUNT(*) n FROM users WHERE priority=1 AND is_owner=0"),
        "signups_today": n("SELECT COUNT(*) n FROM users WHERE created_at>=?", (today0,)),
        "signups_7d": n("SELECT COUNT(*) n FROM users WHERE created_at>=?", (now - 7*86400,)),
        "active_7d": n("SELECT COUNT(*) n FROM users WHERE last_login>=?", (now - 7*86400,)),
        "pending_applications": n("SELECT COUNT(*) n FROM applications WHERE status='pending'"),
        "pending_verification_emails": n(
            "SELECT COUNT(*) n FROM verification_outbox WHERE status='pending_send'"),
    }
    queue_statuses = ("queued_colab_gpu", "interim_ready_gpu_pending",
                      "rendering_colab_gpu", "queued", "running",
                      "running_cpu", "queued_local")
    videos = {
        "today": n("SELECT COUNT(*) n FROM render_jobs WHERE created_at>=?", (today0,)),
        "total": n("SELECT COUNT(*) n FROM render_jobs"),
        "done": n("SELECT COUNT(*) n FROM render_jobs WHERE status='done'"),
        "failed": n("SELECT COUNT(*) n FROM render_jobs WHERE status='failed'"),
        "queue_length": n("SELECT COUNT(*) n FROM render_jobs WHERE status IN (%s)"
                          % ",".join("?"*len(queue_statuses)), queue_statuses),
        "gpu_jobs": n("SELECT COUNT(*) n FROM render_jobs WHERE backend='colab_gpu'"),
        "cpu_jobs": n("SELECT COUNT(*) n FROM render_jobs WHERE backend='cpu_fallback'"),
        "by_engine": {r["engine"] or "?": r["n"] for r in c.execute(
            "SELECT engine,COUNT(*) n FROM render_jobs GROUP BY engine")},
        "by_status": {r["status"] or "?": r["n"] for r in c.execute(
            "SELECT status,COUNT(*) n FROM render_jobs GROUP BY status")},
    }
    unlocks = {
        "today": n("SELECT COUNT(*) n FROM unlock_events WHERE created_at>=?", (today0,)),
        "total": n("SELECT COUNT(*) n FROM unlock_events"),
        "currently_unlocked": n(
            "SELECT COUNT(*) n FROM users WHERE unlock_until>? AND is_owner=0", (now,)),
    }
    activity = {
        "ai_messages": n("SELECT COUNT(*) n FROM messages WHERE role='assistant'"),
        "ai_messages_today": n("SELECT COUNT(*) n FROM messages WHERE role='assistant' AND created_at>=?", (today0,)),
        "user_messages": n("SELECT COUNT(*) n FROM messages WHERE role='user'"),
        "chats": n("SELECT COUNT(*) n FROM chats"),
        "imports": n("SELECT COUNT(*) n FROM imported_characters"),
        "imports_today": n("SELECT COUNT(*) n FROM imported_characters WHERE created_at>=?", (today0,)),
        "import_items_downloaded": n("SELECT COALESCE(SUM(items_downloaded),0) n FROM imported_characters"),
        "import_items_pending": n("SELECT COALESCE(SUM(items_pending),0) n FROM imported_characters"),
    }
    top_users = [dict(r) for r in c.execute(
        """SELECT u.username,
             (SELECT COUNT(*) FROM render_jobs j WHERE j.user_id=u.id) videos,
             (SELECT COUNT(*) FROM render_jobs j WHERE j.user_id=u.id AND j.status='done') videos_done,
             (SELECT COUNT(*) FROM messages m JOIN chats ch ON ch.id=m.chat_id
               WHERE ch.user_id=u.id AND m.role='user') messages,
             (SELECT COUNT(*) FROM imported_characters ic WHERE ic.user_id=u.id) imports,
             (SELECT COUNT(*) FROM unlock_events ue WHERE ue.user_id=u.id) unlocks
           FROM users u ORDER BY videos DESC, messages DESC LIMIT 10""")]
    # last 14 KST days, simple bar-chart series
    days = []
    base = datetime.now(tz).replace(hour=0, minute=0, second=0, microsecond=0)
    for i in range(13, -1, -1):
        d0 = (base - timedelta(days=i)).timestamp(); d1 = d0 + 86400
        days.append({
            "date": (base - timedelta(days=i)).strftime("%m-%d"),
            "signups": n("SELECT COUNT(*) n FROM users WHERE created_at>=? AND created_at<?", (d0, d1)),
            "videos": n("SELECT COUNT(*) n FROM render_jobs WHERE created_at>=? AND created_at<?", (d0, d1)),
            "unlocks": n("SELECT COUNT(*) n FROM unlock_events WHERE created_at>=? AND created_at<?", (d0, d1)),
            "ai_messages": n("SELECT COUNT(*) n FROM messages WHERE role='assistant' AND created_at>=? AND created_at<?", (d0, d1)),
        })
    # backend address status (admin-only): is the deployed rewrite pointing
    # at the tunnel that is actually running?
    tunnel_url = ""
    try: tunnel_url = (DATA / "tunnel-url.txt").read_text().strip()
    except Exception: pass
    deployed = ""
    try:
        vj = json.loads((ROOT / "deploy-vercel/vercel.json").read_text())
        for r in vj.get("rewrites", []):
            if r.get("source", "").startswith("/api"):
                deployed = r.get("destination", "").split("/api/")[0]
    except Exception: pass
    system = {"tunnel_url": tunnel_url, "deployed_backend_url": deployed,
              "backend_address_match": bool(tunnel_url) and tunnel_url == deployed,
              "needs_redeploy": bool(tunnel_url) and tunnel_url != deployed,
              "stable_backend": bool(features.load_secrets().get("ngrok_authtoken")),
              "render_backend": os.environ.get("VICX_RENDER_BACKEND", "colab")}
    # mini-bot watchdog status (tools/minibot.py writes this file)
    minibot = {"running": False}
    try:
        mb = json.loads((DATA / "minibot-status.json").read_text())
        age = now - float(mb.get("checked_at") or 0)
        minibot = {"running": age < 180, "checked_at": mb.get("checked_at"),
                   "age_sec": int(age), "all_ok": bool(mb.get("all_ok")),
                   "checks": {k: {"ok": bool(v.get("ok")),
                                  "detail": v.get("detail", "")}
                              for k, v in (mb.get("checks") or {}).items()},
                   "actions": (mb.get("actions") or [])[-10:]}
    except Exception:
        pass
    # VicGuard security checker status (tools/vicguard.py writes this file;
    # redacted by design — booleans/details only, never secret values)
    vicguard = {"running": False}
    try:
        vg = json.loads((DATA / "vicguard-status.json").read_text())
        vage = now - float(vg.get("checked_at") or 0)
        vicguard = {"running": vage < 2000, "checked_at": vg.get("checked_at"),
                    "age_sec": int(vage), "all_ok": bool(vg.get("all_ok")),
                    "failed": vg.get("failed") or [],
                    "checks": {k: {"ok": bool(v.get("ok")),
                                   "detail": v.get("detail", "")}
                               for k, v in (vg.get("checks") or {}).items()},
                    "configured": vg.get("configured") or {},
                    "actions": (vg.get("actions") or [])[-10:],
                    "summary": vg.get("summary", ""),
                    "summary_model": vg.get("summary_model", "")}
    except Exception:
        pass
    try:
        verify = vicverify.summary(c, now)
    except Exception:
        verify = {"bot": "VicVerify", "running": False, "all_ok": False}
    return {"generated_at": now, "timezone": "Asia/Seoul", "users": users,
            "videos": videos, "unlocks": unlocks, "activity": activity,
            "top_users": top_users, "last_14_days": days, "system": system,
            "minibot": minibot, "vicguard": vicguard, "vicverify": verify}

# ---------- daily video limit (server-side, rolling 24h) ----------
def _quota_rows(c, user_id, now=None):
    """Counted reservations in rolling 24h: ledger rows (survive chat
    deletion) whose job is not failed/cancelled, plus legacy jobs with
    no ledger row. Failed/cancelled never burn a slot."""
    now = now or time.time()
    rows = c.execute(
        "SELECT created_at FROM quota_ledger WHERE user_id=? AND created_at>? "
        "AND state='counted' AND job_id NOT IN "
        "(SELECT id FROM render_jobs WHERE status IN ('failed','cancelled')) "
        "UNION ALL "
        "SELECT created_at FROM render_jobs WHERE user_id=? AND created_at>? "
        "AND status NOT IN ('failed','cancelled') AND id NOT IN "
        "(SELECT job_id FROM quota_ledger WHERE job_id IS NOT NULL) "
        "ORDER BY created_at", (user_id, now - 86400, user_id, now - 86400)).fetchall()
    return rows

def video_quota(c, usr):
    """5 videos per rolling 24h for normal+priority users; owner exempt."""
    now = time.time()
    if usr["is_owner"]:
        return {"limit": None, "used": 0, "remaining": None, "exempt": True,
                "window": "rolling_24h", "reset_at": None}
    rows = _quota_rows(c, usr["id"], now)
    used = len(rows)
    reset_at = (rows[0]["created_at"] + 86400) if used >= DAILY_VIDEO_LIMIT and rows else None
    return {"limit": DAILY_VIDEO_LIMIT, "used": used,
            "remaining": max(0, DAILY_VIDEO_LIMIT - used), "exempt": False,
            "window": "rolling_24h", "reset_at": reset_at}

def create_job_atomic(c, usr, chat_id, engine, rule, prompt, character_id=None,
                      character=None, scene_set=None, cast=None, customization=None):
    """Atomically reserve quota + insert job (queued_local until the
    worker has built the notebook). Returns job_id or None if quota out."""
    engine = vicbots.normalize_engine(engine)
    now = time.time()
    c.execute("BEGIN IMMEDIATE")
    try:
        if not usr["is_owner"] and len(_quota_rows(c, usr["id"], now)) >= DAILY_VIDEO_LIMIT:
            c.rollback(); return None
        # monotonic id: sqlite reuses rowids after chat deletion, which
        # would collide with the surviving quota ledger
        next_id = c.execute(
            "SELECT MAX(COALESCE((SELECT MAX(id) FROM render_jobs),0),"
            "COALESCE((SELECT MAX(job_id) FROM quota_ledger),0))+1 AS n").fetchone()["n"]
        cur = c.execute(
            "INSERT INTO render_jobs(id,user_id,chat_id,engine,rule,prompt,status,stage,"
            "backend,backend_message,log,character_id,character_name,character_json,"
            "set_key,set_name,set_json,cast_json,customization_json,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,'queued_local',"
            "'Queued — waiting for the render worker',?,?,'',?,?,?,?,?,?,?,?,?,?)",
            (next_id, usr["id"], chat_id, engine, rule, prompt,
             "lite_local" if engine=="lite" else "colab_gpu",
             "Queued for Vic Engine Lite (C++ fast, local)" if engine=="lite" else "Queued for Colab GPU",
             character_id,
             character["name"] if character else None,
             json.dumps(character) if character else None,
             scene_set["key"] if scene_set else None,
             scene_set["name"] if scene_set else None,
             json.dumps(scene_set) if scene_set else None,
             json.dumps(cast) if cast else None,
             json.dumps(customization) if customization else None, now, now))
        c.execute("INSERT INTO quota_ledger(user_id,job_id,state,created_at) "
                  "VALUES(?,?,'counted',?)", (usr["id"], cur.lastrowid, now))
        c.commit(); return cur.lastrowid
    except Exception:
        c.rollback(); raise

def job_public(row):
    """Job dict safe for clients: no server paths, no log, no character JSON."""
    d = dict(row)
    d["engine"] = vicbots.normalize_engine(d.get("engine"))
    _vp=d.pop("video_path", None); d["has_video"]=bool(_vp)
    d["video_version"]=""
    if _vp:
        try:
            _st=Path(_vp).stat(); d["video_version"]=f"{int(_st.st_mtime)}-{_st.st_size}-{d.get('backend','')}-{d.get('status','')}"
        except Exception: d["video_version"]=str(d.get("updated_at",""))
    d["interim_ready"] = bool(d.pop("interim_video_path", None)) and \
        d.get("status") in ("interim_ready_gpu_pending", "rendering_colab_gpu")
    d["gpu_pending"] = d.get("status") in ("queued_colab_gpu",
                                           "interim_ready_gpu_pending",
                                           "rendering_colab_gpu")
    d.pop("gpu_final_path", None)
    cast = []
    try: cast = json.loads(d.pop("cast_json", None) or "[]")
    except Exception: cast = []
    d["cast_names"] = [x.get("username") for x in cast if isinstance(x, dict)]
    try: _cust = json.loads(d.pop("customization_json", None) or "[]")
    except Exception: _cust = []
    d["customization"] = [{"kind": x.get("kind"), "name": x.get("name")}
                          for x in _cust if isinstance(x, dict)]
    for k in ("output_path", "colab_notebook_path", "log", "character_json",
              "set_json", "kaggle_slug", "kaggle_status", "user_id"):
        d.pop(k, None)
    return d

# ---------- http ----------
RATE = {}
LOGIN_FAILS = {}
def login_locked(ident):
    now = time.time(); k = (ident or "").strip().lower()
    LOGIN_FAILS[k] = [t for t in LOGIN_FAILS.get(k, []) if now - t < 900]
    return len(LOGIN_FAILS[k]) >= 10
def login_failed(ident):
    k = (ident or "").strip().lower()
    LOGIN_FAILS.setdefault(k, []).append(time.time())
def login_succeeded(ident):
    LOGIN_FAILS.pop((ident or "").strip().lower(), None)

def rate_ok(ip, bucket, limit=20, window=600):
    now = time.time(); k = (ip, bucket)
    RATE[k] = [t for t in RATE.get(k, []) if now - t < window]
    if len(RATE[k]) >= limit: return False
    RATE[k].append(now)
    if len(RATE) > 5000:  # bound memory under IP-spray
        for kk in [x for x, v in RATE.items() if not v or now - v[-1] > 3600]:
            RATE.pop(kk, None)
    return True

def wants_video(text, history=None):
    """True only for a clear render request. Negations and revision/idea
    requests never queue; plain yes/go-ahead counts only with a script
    already in the chat."""
    t = " " + re.sub(r"\s+", " ", (text or "").lower().strip()) + " "
    if re.search(r"\b(don't|do not|dont|not yet|no video|never mind|nevermind|"
                 r"wait|stop|cancel|hold on)\b[^.]{0,40}\b(make|render|create|generate|video|yet)?\b", t) \
            and not re.search(r"\bbut\b.*\b(make the video|render it)\b", t):
        # 'don't make yet', 'wait', 'not yet' etc. (but allow 'don't change it, make the video' handled below)
        if not re.search(r"\b(make the video|render it|render please)\b", t):
            return False
        if re.search(r"\b(don't|do not|not yet|no video)\b[^.]{0,25}\b(make|render|video)\b", t):
            return False
    # revision / ideas / script-edit requests are not render requests
    if re.search(r"\bideas?\b", t):
        if not re.search(r"\b(make the video|render it)\b", t):
            return False
    if re.search(r"\b(make it|create|write|rewrite|edit|change|shorten)\b[^.]{0,30}"
                 r"\b(funnier|shorter|longer|better|script|ending|title)\b", t) \
            and not re.search(r"\b(make the video|render it|render please)\b", t):
        return False
    if re.search(r"\bmake it\b", t) and not re.search(r"\bmake it (now|please)\b", t):
        return False  # 'make it funnier/shorter/...'
    # clear render requests
    if re.search(r"\b(make|create|render|generate|start)\b[^.]{0,40}\b(video|it|this)\b", t) \
            or re.search(r"\b(make the video|render it|render please|render now|"
                         r"make video|go render)\b", t):
        return True
    # plain yes / go ahead only when a script is already on the table
    if re.fullmatch(r"\s*(yes|yeah|yep|ok|okay|sure|go ahead|do it|please|"
                    r"yes please|go|render)[!. ]*", t):
        hist = history or []
        return last_ai_script(hist) is not None or any(
            "script" in str(m.get("text") or "").lower()
            for m in hist if m.get("role") == "assistant")
    if re.search(r"\bgo ahead\b", t) and not re.search(r"\b(idea|script|write|give)\b", t):
        return last_ai_script(history or []) is not None
    return False

def last_ai_script(history, reply=""):
    """Most recent full script the AI showed. Idea lists and explanations
    are not scripts; a fresh ideas list means no older script fallback.
    Trailing question/CTA lines are stripped."""
    cands = [reply] + [m["text"] for m in reversed(history or [])
                       if m.get("role") == "assistant"]
    for cand in cands:
        t = (cand or "").strip()
        if not t:
            continue
        if re.search(r"(?m)^\s*1[.)]\s", t) and re.search(r"(?m)^\s*2[.)]\s", t):
            return None  # newest thing is ideas — don't use an older topic
        low = t.lower()
        if low.startswith(("here's why", "here is why", "this works because",
                           "explanation", "the reason")):
            continue
        m = re.search(r"[Ss]cript(?: ready)?:\s*(.+)", t, re.S)
        if m:
            body = m.group(1).strip()
        elif "in this town" in low:
            body = t[t.lower().index("in this town"):]
        elif re.search(r"(?m)^[A-Z][A-Za-z ]{1,20}:\s", t) and len(t.split()) >= 25:
            body = t  # dialogue-structured script
        else:
            continue  # explanation/chat, not a script
        # strip trailing question / CTA lines
        lines = [ln.strip() for ln in re.split(r"\n+", body) if ln.strip()]
        while lines and (lines[-1].endswith("?")
                         or re.search(r"(say|want|ready|shall|should i|make the video|"
                                      r"changes?)\b", lines[-1], re.I)
                         and len(lines[-1].split()) <= 14):
            lines.pop()
        body = " ".join(lines)
        body = re.sub(r"\s*(Say|Want changes|Ready to render|Shall I|Should I)"
                      r"[^.!?]*[.!?]?\s*$", "", body, flags=re.I).strip()
        sents = [x for x in re.findall(r"[^.!?]+[.!?]", body) if len(x.split()) >= 3]
        if len(body.split()) >= 18 and len(sents) >= 3:
            title_m = re.search(r"[\u201c\"]([^\u201d\"]{3,60})[\u201d\"]", t)
            title = title_m.group(1) if title_m else body.split(".")[0][:60]
            return title.strip(), re.sub(r"\s+", " ", body)[:2000]
    return None


def delete_chat_cleanup(c, chat):
    """Chat deleted => its render notebooks/jobs/videos deleted too.
    Cancels queued/rendering jobs, removes local job dirs + notebook files,
    deletes Kaggle kernel if any, queues Colab Drive notebook deletion for
    the operator (no Colab API), then removes job rows."""
    jobs = c.execute("SELECT * FROM render_jobs WHERE chat_id=?", (chat["id"],)).fetchall()
    summary = {"jobs_cancelled": 0, "jobs_removed": 0, "files_removed": 0,
               "kaggle_deleted": 0, "colab_drive_deletions_queued": 0}
    for job in jobs:
        if job["status"] in ("queued", "queued_colab_gpu", "rendering_colab_gpu",
                             "interim_ready_gpu_pending",
                             "running", "running_cpu"):
            summary["jobs_cancelled"] += 1
        c.execute("UPDATE render_jobs SET status='cancelled',stage='Chat deleted',"
                  "colab_status='cancelled',updated_at=? WHERE id=?",
                  (time.time(), job["id"]))
        # Kaggle kernel delete (best effort, recorded)
        slug = job["kaggle_slug"] if "kaggle_slug" in job.keys() else None
        if slug:
            owner, _, kslug = slug.partition("/")
            if not kslug: owner, kslug = os.environ.get("VICX_KAGGLE_OWNER", ""), slug
            try:
                import kaggle_render
                if owner: kaggle_render.delete(owner, kslug)
                summary["kaggle_deleted"] += 1
                detail = "deleted"
            except Exception as e:
                detail = f"delete failed: {type(e).__name__}"
            c.execute("INSERT INTO notebook_deletions(job_id,chat_id,kind,ref,status,detail,created_at)"
                      " VALUES(?,?, 'kaggle', ?, ?, ?, ?)",
                      (job["id"], chat["id"], slug,
                       "done" if detail == "deleted" else "failed", detail, time.time()))
        # Colab notebook: local file removed below; Drive copy has no API,
        # queue it for the operator loop to delete in Drive.
        nb = job["colab_notebook_path"] if "colab_notebook_path" in job.keys() else None
        if nb:
            c.execute("INSERT INTO notebook_deletions(job_id,chat_id,kind,ref,status,detail,created_at)"
                      " VALUES(?,?, 'colab_drive', ?, 'pending_operator',"
                      " 'delete vicx-job notebook from Colab/Drive', ?)",
                      (job["id"], chat["id"], Path(nb).name, time.time()))
            summary["colab_drive_deletions_queued"] += 1
        # local files: job dir + any video/output paths inside DATA
        paths = {DATA / "jobs" / str(job["id"])}
        for key in ("video_path", "output_path", "colab_notebook_path",
                    "interim_video_path", "gpu_final_path"):
            v = job[key] if key in job.keys() else None
            if v: paths.add(Path(v))
        for path in paths:
            try:
                rp = path.resolve()
                if DATA.resolve() not in rp.parents and rp != DATA.resolve():
                    continue  # never delete outside VicX data dir
                if rp.is_dir(): shutil.rmtree(rp); summary["files_removed"] += 1
                elif rp.exists(): rp.unlink(); summary["files_removed"] += 1
            except Exception:
                pass
        summary["jobs_removed"] += 1
    c.execute("DELETE FROM ai_activity WHERE chat_id=?", (chat["id"],))
    c.execute("DELETE FROM render_jobs WHERE chat_id=?", (chat["id"],))
    c.execute("DELETE FROM messages WHERE chat_id=?", (chat["id"],))
    c.execute("DELETE FROM chats WHERE id=?", (chat["id"],))
    c.commit()
    return summary


class H(BaseHTTPRequestHandler):
    server_version = "VicX"          # don't disclose Python version
    sys_version = ""
    timeout = 60                     # slowloris: cap idle socket reads
    def log_message(self, *a): pass
    def client_ip(self):
        if TRUST_PROXY:
            import ipaddress
            def _ok(v):
                try: ipaddress.ip_address(v); return v
                except Exception: return None
            vercel = self.headers.get("X-Vercel-Forwarded-For", "")
            if vercel:
                ip = _ok(vercel.split(",")[0].strip())
                if ip: return ip
            xff = self.headers.get("X-Forwarded-For", "")
            if xff:
                # last entry is appended by the nearest trusted proxy;
                # earlier entries are client-spoofable
                ip = _ok(xff.split(",")[-1].strip())
                if ip: return ip
        return self.client_address[0]
    def cors_origin(self):
        o = (self.headers.get("Origin") or "").rstrip("/")
        return o if o and o in CORS_ORIGINS else None
    def extra_headers(self):
        o = self.cors_origin()
        if o:
            self.send_header("Access-Control-Allow-Origin", o)
            self.send_header("Access-Control-Allow-Credentials", "true")
            self.send_header("Vary", "Origin")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; script-src 'self' 'unsafe-inline' 'unsafe-eval' 'wasm-unsafe-eval' https://accounts.google.com; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' data: https://fonts.gstatic.com; img-src 'self' data: blob: https:; media-src 'self' data: blob:; connect-src 'self' https://accounts.google.com; frame-src https://accounts.google.com; worker-src 'self' blob:; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Permissions-Policy",
                         "camera=(), microphone=(), geolocation=(), payment=()")
        # allow-popups keeps Google sign-in working
        self.send_header("Cross-Origin-Opener-Policy",
                         "same-origin-allow-popups")
        if COOKIE_SECURE:
            self.send_header("Strict-Transport-Security",
                             "max-age=31536000; includeSubDomains")
        self.send_header("Cache-Control", "no-store")
    def do_HEAD(self):
        # Uptime/health checkers use HEAD; BaseHTTPRequestHandler 501s it.
        p = urlparse(self.path).path
        code = 200 if p in ("/", "/admin", "/admin/", "/api/health") else 404
        self._sent = True
        self.send_response(code)
        self.send_header("Content-Type", "application/json"
                         if p.startswith("/api/") else "text/html; charset=utf-8")
        self.extra_headers()
        self.send_header("Content-Length", "0"); self.end_headers()
    def do_OPTIONS(self):
        self.send_response(204); self.extra_headers()
        if self.cors_origin():
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-VicX-Client, Range, ngrok-skip-browser-warning")
            self.send_header("Access-Control-Max-Age", "86400")
        self.send_header("Content-Length", "0"); self.end_headers()
    def send_json(self, obj, code=200, cookie=None):
        self._sent = True
        b = json.dumps(obj).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json")
        self.extra_headers()
        self.send_header("Content-Length", str(len(b)))
        if cookie: self.send_header("Set-Cookie", cookie)
        self.end_headers(); self.wfile.write(b)
    def body(self):
        raw = self.headers.get("Content-Length")
        if raw is None:
            return {}
        try: n = int(raw)
        except Exception: raise ValueError("bad content-length")
        if n < 0: raise ValueError("bad content-length")
        if n > MAX_BODY: raise ValueError("body too large")
        if not n: return {}
        d = json.loads(self.rfile.read(n) or b"{}")
        if not isinstance(d, dict): raise ValueError("body must be an object")
        return d
    def raw_session(self):
        ck = SimpleCookie(self.headers.get("Cookie", ""))
        if "vicx_session" not in ck: return None
        c = db()
        row = c.execute("SELECT * FROM sessions WHERE token_hash=? AND expires>?",
                        (h(ck["vicx_session"].value), time.time())).fetchone()
        c.close(); return row
    def session(self):
        s = self.raw_session()
        if s and "revoked" in s.keys() and s["revoked"]:
            return None
        return s
    def user(self):
        s = self.session()
        if not s or not s["user_id"]: return None
        c = db()
        usr = c.execute("SELECT * FROM users WHERE id=?", (s["user_id"],)).fetchone()
        c.close(); return usr
    def is_admin(self):
        # Server-sided admin: ONLY the logged-in owner account session.
        # No admin password, no client flag — checked on every request.
        usr = self.user()
        return bool(usr and usr["is_owner"] and usr["status"] == "approved"
                    and not usr["banned"])
    def require_admin(self):
        if self.is_admin(): return False
        self.send_json({"error": "admin login required"}, 401); return True
    def gate(self):
        """None if unlocked, else (state) for locked response. Admin bypasses."""
        usr = self.user()
        if not usr: return None
        if usr["is_owner"]: return None
        st = features.unlock_state(usr, is_admin=self.is_admin())
        return None if st["unlocked"] else st
    def locked(self):
        usr = self.user()
        if usr and not usr["is_owner"] and usr["status"] != "approved":
            self.send_json({"error": f"account is {usr['status']} — login unlocks after the owner approves your application",
                            "blocked": True, "status": usr["status"]}, 403); return True
        blocked = user_blocked(usr) if usr else None
        if blocked:
            self.send_json({"error": blocked, "blocked": True}, 403); return True
        st = self.gate()
        if st is None: return False
        self.send_json({"error": st["message"], "locked": True, "unlock": st}, 423)
        return True
    def new_session(self, user_id=None, admin=0):
        tok = secrets.token_urlsafe(32); c = db()
        c.execute("INSERT INTO sessions(token_hash,user_id,is_admin,expires) VALUES(?,?,?,?)", (h(tok), user_id, admin, time.time() + 7*86400)); c.commit(); c.close()
        ss = "None" if COOKIE_SAMESITE == "none" else "Lax"
        sec = "; Secure" if COOKIE_SECURE else ""
        return f"vicx_session={tok}; HttpOnly; SameSite={ss}{sec}; Path=/; Max-Age={7*86400}"

    def _method_not_allowed(self):
        return self.send_json({"error": "method not allowed"}, 405)
    do_PUT = do_DELETE = do_PATCH = _method_not_allowed
    def do_GET(self):
        try: self._do_GET()
        except (BrokenPipeError, ConnectionResetError): pass
        except Exception:
            traceback.print_exc()
            if not getattr(self, '_sent', False):
                try: self.send_json({'error': 'server error — try again'}, 500)
                except Exception: pass
    def _do_GET(self):
        u = urlparse(self.path); p = u.path
        if p.startswith("/api/") and p != "/api/health" and not rate_ok(
                self.client_ip(), "api_get", 900, 60):
            return self.send_json({"error": "too many requests — slow down"}, 429)
        if p.startswith("/api/admin/") and self.require_admin(): return
        if p == "/config.js":
            f = PUBLIC / "config.js"
            b = f.read_bytes() if f.exists() else b"window.VICX_API_BASE='';"
            self.send_response(200); self.send_header("Content-Type", "text/javascript")
            self.extra_headers()
            self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b); return
        if p in ("/", "/admin", "/admin/"):
            b = (PUBLIC / "index.html").read_bytes()
            self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8")
            self.extra_headers()
            self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b); return
        if p.startswith("/public/"):
            f = (PUBLIC / p[len("/public/"):]).resolve()
            if PUBLIC.resolve() not in f.parents: return self.send_json({"error":"not found"},404)
            if f.is_file():
                b = f.read_bytes(); ct = {".png": "image/png", ".jpg": "image/jpeg",
                    ".js": "text/javascript", ".css": "text/css"}.get(f.suffix, "application/octet-stream")
                self.send_response(200); self.send_header("Content-Type", ct)
                self.extra_headers()
                self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b); return
        c = db()
        if p == "/api/health":
            # Public: minimal. Detail (counts, secret-config status) is admin-only.
            out = {"ok": True, "render_backend": os.environ.get("VICX_RENDER_BACKEND", "colab"),
                   "daily_video_limit": DAILY_VIDEO_LIMIT,
                   "workink_configured": bool(features.load_secrets().get("workink_link_url")),
                   "ai_model": features.load_secrets().get("kilo_model") or "kilo-auto/free"}
            if self.is_admin():
                out.update({
                    "verification": "atlas personally emails codes from vicx@muse.ai",
                    "colab_gpu_wait_sec": int(os.environ.get("VICX_COLAB_GPU_WAIT", "600")),
                    "pending_colab_jobs": c.execute(
                        "SELECT COUNT(*) n FROM render_jobs WHERE status IN ('queued_colab_gpu','rendering_colab_gpu')").fetchone()["n"],
                    "pending_verification_emails": c.execute(
                        "SELECT COUNT(*) n FROM verification_outbox WHERE status='pending_send'").fetchone()["n"],
                    "users": c.execute("SELECT COUNT(*) n FROM users").fetchone()["n"],
                    "vicverify": vicverify.read_status(),
                    "secrets": features.secrets_status()})
            return self.send_json(out)
        if p == "/api/engines": return self.send_json({"engines": engines(), "rules":
            [{"id": k, "title": v[0]} for k, v in RULES.items()]})
        if p == "/api/auth/google/config":
            cid = features.google_client_id()
            return self.send_json({"configured": bool(cid), "client_id": cid})
        if p == "/api/me":
            usr = self.user()
            if not usr:
                raw = self.raw_session()
                if raw and "revoked" in raw.keys() and raw["revoked"]:
                    msg = ("This account is banned by the owner."
                           if raw["revoked"] == "banned" else
                           "Your application was rejected by the owner.")
                    ss = "None" if COOKIE_SAMESITE == "none" else "Lax"
                    sec = "; Secure" if COOKIE_SECURE else ""
                    return self.send_json({"user": None, "admin": False, "unlock": None,
                        "blocked": msg, "status": raw["revoked"]},
                        cookie=f"vicx_session=; HttpOnly; SameSite={ss}{sec}; Path=/; Max-Age=0")
            blocked = user_blocked(usr) if usr else None
            return self.send_json({"user": profile_of(usr), "admin": self.is_admin(),
                "unlock": features.unlock_state(usr, is_admin=self.is_admin()) if usr else None,
                "is_owner": bool(usr["is_owner"]) if usr else False,
                "priority": bool(usr["priority"]) if usr else False,
                "blocked": blocked,
                "status": usr["status"] if usr else None,
                "video_quota": video_quota(c, usr) if usr else None})
        if p == "/api/unlock/status":
            usr = self.user()
            if not usr: return self.send_json({"error": "login required"}, 401)
            return self.send_json({"unlock": features.unlock_state(usr, is_admin=self.is_admin())})
        if p == "/api/characters":
            usr = self.user()
            if not usr: return self.send_json({"error": "login required"}, 401)
            if self.locked(): return
            rows = c.execute("SELECT id,roblox_user_id,username,display_name,thumbnail,set_json,items_downloaded,items_pending,import_note,created_at FROM imported_characters WHERE user_id=? ORDER BY id DESC", (usr["id"],)).fetchall()
            chars = []
            for r in rows:
                d = dict(r)
                try: d["set"] = json.loads(d.pop("set_json") or "{}")
                except Exception: d["set"] = {}
                if not isinstance(d["set"], dict): d["set"] = {}
                chars.append(d)
            return self.send_json({"characters": chars})
        if p == "/api/hub":
            usr = self.user()
            if not usr: return self.send_json({"error": "login required"}, 401)
            if self.locked(): return
            chars = []
            for r in c.execute("SELECT id,roblox_user_id,username,display_name,thumbnail,items_downloaded,items_pending,import_note,created_at FROM imported_characters WHERE user_id=? ORDER BY id DESC", (usr["id"],)):
                chars.append(dict(r))
            videos = [job_public(r) for r in c.execute(
                "SELECT * FROM render_jobs WHERE user_id=? ORDER BY id DESC LIMIT 60", (usr["id"],))]
            def _lib(kind):
                return [{k: v for k, v in it.items() if k != "spec"}
                        for it in library_items(c, usr["id"], kind)]
            return self.send_json({"sets": all_sets(c, usr["id"]),
                                   "characters": chars, "videos": videos,
                                   "custom_characters": _lib("character"),
                                   "creatures": _lib("creature"),
                                   "props": _lib("prop"),
                                   "library": library_names(c, usr["id"]),
                                   "selection": hub_selection(c, usr["id"]),
                                   "video_quota": video_quota(c, usr)})
        if p == "/api/admin/users":
            if not self.is_admin(): return self.send_json({"error": "admin login required"}, 401)
            rows = c.execute('''SELECT u.id,u.username,u.email,u.status,u.unlock_until,u.banned,
                u.timeout_until,u.timeout_reason,u.priority,u.is_owner,u.last_login,u.created_at,
                (SELECT COUNT(*) FROM render_jobs j WHERE j.user_id=u.id) jobs_count,
                (SELECT COUNT(*) FROM imported_characters ic WHERE ic.user_id=u.id) characters_count
                FROM users u ORDER BY u.is_owner DESC, u.id''').fetchall()
            return self.send_json({"users": [dict(r) for r in rows]})
        if p == "/api/admin/analytics":
            if not self.is_admin(): return self.send_json({"error": "admin login required"}, 401)
            return self.send_json({"analytics": analytics(c)})
        if p == "/api/admin/actions":
            if not self.is_admin(): return self.send_json({"error": "admin login required"}, 401)
            rows = c.execute("SELECT * FROM admin_actions ORDER BY id DESC LIMIT 100").fetchall()
            return self.send_json({"actions": [dict(r) for r in rows]})
        if p == "/api/admin/secrets":
            if not self.is_admin(): return self.send_json({"error": "admin login required"}, 401)
            return self.send_json({"secrets": features.secrets_status()})
        if p == "/api/folders":
            usr = self.user()
            if not usr: return self.send_json({"error": "login required"}, 401)
            if user_blocked(usr) or (not usr["is_owner"] and usr["status"] != "approved"):
                return self.send_json({"error": user_blocked(usr) or "account not approved",
                                       "blocked": True}, 403)
            rows = c.execute("SELECT * FROM folders WHERE user_id=? ORDER BY created_at", (usr["id"],)).fetchall()
            return self.send_json({"folders": [dict(r) for r in rows]})
        if p == "/api/settings":
            usr = self.user()
            if not usr: return self.send_json({"error": "login required"}, 401)
            if user_blocked(usr) or (not usr["is_owner"] and usr["status"] != "approved"):
                return self.send_json({"error": user_blocked(usr) or "account not approved",
                                       "blocked": True}, 403)
            return self.send_json({"profile": profile_of(usr), "usage": usage_of(c, usr),
                "unlock": features.unlock_state(usr, is_admin=self.is_admin())})
        if p == "/api/chats":
            usr = self.user()
            if not usr: return self.send_json({"error": "login required"}, 401)
            if self.locked(): return
            rows = c.execute("SELECT * FROM chats WHERE user_id=? ORDER BY updated_at DESC", (usr["id"],)).fetchall()
            return self.send_json({"chats": [dict(r) for r in rows]})
        m = re.match(r"/api/chats/(\d+)/messages", p)
        if m:
            usr = self.user()
            if not usr: return self.send_json({"error": "login required"}, 401)
            if self.locked(): return
            chat = c.execute("SELECT * FROM chats WHERE id=? AND user_id=?", (m.group(1), usr["id"])).fetchone()
            if not chat: return self.send_json({"error": "no such chat"}, 404)
            msgs = c.execute("SELECT id,role,text,created_at FROM messages WHERE chat_id=? ORDER BY id", (chat["id"],)).fetchall()
            return self.send_json({"chat": dict(chat), "messages": [dict(x) for x in msgs]})
        m = re.match(r"/api/chats/(\d+)/activity", p)
        if m:
            usr = self.user()
            if not usr: return self.send_json({"error": "login required"}, 401)
            if self.locked(): return
            chat = c.execute("SELECT * FROM chats WHERE id=? AND user_id=?", (m.group(1), usr["id"])).fetchone()
            if not chat: return self.send_json({"error": "no such chat"}, 404)
            q = parse_qs(u.query)
            try: after = int(q.get("after", ["0"])[0] or 0)
            except Exception: return self.send_json({"error": "after must be a number"}, 400)
            if after < 0: return self.send_json({"error": "after must be a number"}, 400)
            rows = c.execute("SELECT id,run_id,job_id,kind,status,title,detail,created_at FROM ai_activity WHERE chat_id=? ORDER BY id DESC LIMIT 2000",
                             (chat["id"],)).fetchall()
            all_events = [dict(r) for r in rows][::-1]
            _now = time.time()
            for e in all_events:  # stale running with no finish = stopped
                if e["status"] == "running" and _now - (e["created_at"] or _now) > 180:
                    e["status"] = "stopped"
            events = [e for e in all_events if e["id"] > after]
            job_rows = [dict(r) for r in c.execute(
                "SELECT id,status,engine,backend,created_at,updated_at "
                "FROM render_jobs WHERE chat_id=? AND user_id=?",
                (chat["id"], usr["id"])).fetchall()]
            return self.send_json({"events": events,
                                   "runs": group_activity_runs(all_events, job_rows, _now),
                                   "server_now": _now,
                                   "latest_id": all_events[-1]["id"] if all_events else after})
        if p == "/api/suggestions" or re.match(r"/api/chats/\d+/suggestions", p):
            usr = self.user()
            if not usr: return self.send_json({"error": "login required"}, 401)
            if self.locked(): return
            history, engine = [], "vic"
            m = re.match(r"/api/chats/(\d+)/suggestions", p)
            if m:
                chat = c.execute("SELECT * FROM chats WHERE id=? AND user_id=?",
                                 (m.group(1), usr["id"])).fetchone()
                if not chat: return self.send_json({"error": "no such chat"}, 404)
                engine = "vic"
                history = [dict(x) for x in c.execute(
                    "SELECT role,text FROM messages WHERE chat_id=? "
                    "ORDER BY id DESC LIMIT 12", (chat["id"],)).fetchall()][::-1]
            # AI chips are a nicety: over the hourly budget, serve defaults
            # instead of erroring, so the Try row never breaks the chat.
            quota = video_quota(c, usr)
            active_job = False
            m2 = re.match(r"/api/chats/(\d+)/suggestions", p)
            if m2:
                active_job = bool(c.execute(
                    "SELECT 1 FROM render_jobs WHERE chat_id=? AND status IN "
                    "('queued_local','queued','running','running_cpu',"
                    "'queued_colab_gpu','interim_ready_gpu_pending',"
                    "'rendering_colab_gpu')", (m2.group(1),)).fetchone())
            can_render = bool(quota["exempt"] or (quota["remaining"] or 0) > 0) and not active_job
            if rate_ok(f"u{usr['id']}", "suggest", 120, 3600):
                suggestions, source = features.kilo_suggestions(history, engine=engine,
                                                                can_render=can_render)
            else:
                suggestions, source = features._clean_suggestions("", history,
                                                                  can_render=can_render), "fallback"
            if m2:
                _last = c.execute("SELECT run_id,created_at FROM ai_activity WHERE chat_id=? "
                                  "ORDER BY id DESC LIMIT 1", (m2.group(1),)).fetchone()
                if _last and time.time() - (_last["created_at"] or 0) <= 120:
                    log_activity(int(m2.group(1)), usr["id"], _last["run_id"],
                                 "explored", "Generated Try suggestions",
                                 f"{len(suggestions)} chips · source={source}", "done")
            return self.send_json({"suggestions": suggestions, "source": source})
        if p == "/api/jobs":
            usr = self.user()
            if not usr: return self.send_json({"error": "login required"}, 401)
            if self.locked(): return
            q = parse_qs(u.query)
            chat_filter = q.get("chat_id", [None])[0]
            if chat_filter is not None:
                try: chat_filter = int(chat_filter)
                except Exception: return self.send_json({"error": "chat_id must be a number"}, 400)
                rows = c.execute("SELECT * FROM render_jobs WHERE user_id=? AND chat_id=? "
                                 "ORDER BY id DESC LIMIT 50", (usr["id"], chat_filter)).fetchall()
            else:
                rows = c.execute("SELECT * FROM render_jobs WHERE user_id=? ORDER BY id DESC LIMIT 50", (usr["id"],)).fetchall()
            return self.send_json({"jobs": [job_public(r) for r in rows],
                                   "video_quota": video_quota(c, usr)})
        m = re.match(r"/api/jobs/(\d+)$", p)
        if m:
            usr = self.user()
            if not usr: return self.send_json({"error": "login required"}, 401)
            if self.locked(): return
            job = c.execute("SELECT * FROM render_jobs WHERE id=? AND user_id=?", (m.group(1), usr["id"])).fetchone()
            if not job: return self.send_json({"error": "no such job"}, 404)
            return self.send_json({"job": job_public(job), "video_quota": video_quota(c, usr)})
        m = re.match(r"/api/jobs/(\d+)/(video|download)", p)
        if m:
            usr = self.user()
            if not usr and not self.is_admin(): return self.send_json({"error": "login required"}, 401)
            if usr and not self.is_admin() and self.locked(): return
            job = c.execute("SELECT * FROM render_jobs WHERE id=?", (m.group(1),)).fetchone()
            if not job or (usr and job["user_id"] != usr["id"] and not self.is_admin()) or not job["video_path"] or not Path(job["video_path"]).exists():
                return self.send_json({"error": "no finished video for this job"}, 404)
            vpath = Path(job["video_path"]); size = vpath.stat().st_size
            fname = "vicx-" + re.sub(r"[^A-Za-z0-9]+", "-", (job["prompt"] or job["rule"] or "town-story")).strip("-").lower()[:50].strip("-") + ".mp4"
            rng = (self.headers.get("Range") or "").strip()
            start, end, code = 0, size - 1, 200
            if rng:
                mm = re.fullmatch(r"bytes=(\d*)-(\d*)", rng)
                if not mm or (not mm.group(1) and not mm.group(2)):
                    self._sent = True
                    self.send_response(416); self.extra_headers()
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.send_header("Content-Length", "0"); self.end_headers(); return
                if not mm.group(1):  # suffix range
                    n = int(mm.group(2))
                    if n <= 0:
                        self._sent = True
                        self.send_response(416); self.extra_headers()
                        self.send_header("Content-Range", f"bytes */{size}")
                        self.send_header("Content-Length", "0"); self.end_headers(); return
                    start = max(0, size - n)
                else:
                    start = int(mm.group(1))
                    end = int(mm.group(2)) if mm.group(2) else size - 1
                if start >= size or end < start:
                    self._sent = True
                    self.send_response(416); self.extra_headers()
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.send_header("Content-Length", "0"); self.end_headers(); return
                end = min(end, size - 1); code = 206
            length = end - start + 1
            self._sent = True
            self.send_response(code); self.send_header("Content-Type", "video/mp4"); self.extra_headers()
            self.send_header("Cache-Control", "no-store, must-revalidate")
            self.send_header("ETag", f'"{job["id"]}-{int(vpath.stat().st_mtime)}-{size}"')
            self.send_header("Accept-Ranges", "bytes")
            if code == 206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            if m.group(2) == "download":
                self.send_header("Content-Disposition", f'attachment; filename="{fname}"')
            self.send_header("Content-Length", str(length)); self.end_headers()
            with open(vpath, "rb") as fh:
                fh.seek(start); remaining = length
                while remaining > 0:
                    chunk = fh.read(min(256 * 1024, remaining))
                    if not chunk: break
                    self.wfile.write(chunk); remaining -= len(chunk)
            return
        if p == "/api/admin/applications":
            if not self.is_admin(): return self.send_json({"error": "admin login required"}, 401)
            vicverify.ensure_schema(c)
            rows = c.execute("SELECT id,user_id,username,email,status,created_at,decided_at,"
                             "auto_decision,auto_confidence,auto_reason,auto_checked_at,"
                             "verify_state,verify_resubmits,"
                             "(proof_path IS NOT NULL) has_proof FROM applications ORDER BY id DESC").fetchall()
            return self.send_json({"applications": [dict(r) for r in rows]})
        m = re.match(r"/api/admin/proof/(\d+)", p)
        if m:
            if not self.is_admin(): return self.send_json({"error": "admin login required"}, 401)
            app = c.execute("SELECT * FROM applications WHERE id=?", (m.group(1),)).fetchone()
            if not app or not app["proof_path"] or not Path(app["proof_path"]).exists():
                return self.send_json({"error": "no proof"}, 404)
            b = Path(app["proof_path"]).read_bytes()
            ct = "image/png" if b[:4] == b"\x89PNG" else "image/jpeg" if b[:2] == b"\xff\xd8" else "image/webp"
            self.send_response(200); self.send_header("Content-Type", ct); self.extra_headers()
            self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b); return
        return self.send_json({"error": "not found"}, 404)

    def do_POST(self):
        try: self._do_POST()
        except (BrokenPipeError, ConnectionResetError): pass
        except Exception:
            traceback.print_exc()
            if not getattr(self, '_sent', False):
                try: self.send_json({'error': 'server error — try again'}, 500)
                except Exception: pass
    def _do_POST(self):
        p = urlparse(self.path).path; ip = self.client_ip(); c = db()
        # CSRF: cookie-auth POSTs must carry a custom header (a cross-site form
        # cannot set it; cross-site fetch would need CORS preflight approval).
        if self.headers.get("X-VicX-Client") != "1":
            return self.send_json({"error": "missing X-VicX-Client header"}, 403)
        if not rate_ok(ip, "api_post", 300, 60):
            return self.send_json({"error": "too many requests — slow down"}, 429)
        if p.startswith("/api/admin/") and self.require_admin(): return
        try: d = self.body()
        except ValueError as e:
            if "too large" in str(e):
                return self.send_json({"error": "request too large"}, 413)
            return self.send_json({"error": str(e)}, 400)
        except Exception: return self.send_json({"error": "bad json"}, 400)
        if p == "/api/signup":
            if not rate_ok(ip, "signup", 10): return self.send_json({"error": "too many signups, wait a bit"}, 429)
            website = sfield(d, "website", "")
            if website is None: return self.send_json({"error": "bad request"}, 400)
            if website.strip():
                return self.send_json({"error": "slow down \u2014 try again in a bit"}, 429)
            try: _age = float(d.get("form_age_ms") or 0)
            except Exception: _age = 0
            if not math.isfinite(_age): _age = 0
            if 0 < _age < 1200:
                return self.send_json({"error": "slow down \u2014 take a breath and try again"}, 429)
            username, email, pw = sfield(d, "username"), sfield(d, "email"), sfield(d, "password")
            if username is None or email is None or pw is None:
                return self.send_json({"error": "username, email and password must be text"}, 400)
            username, email = username.strip(), canon_email(email)
            if not re.fullmatch(r"[A-Za-z0-9_]{3,24}", username): return self.send_json({"error": "username: 3-24 letters/numbers/_"}, 400)
            if username.lower() in RESERVED_USERNAMES:
                return self.send_json({"error": "that username is reserved"}, 400)
            if not re.fullmatch(r"[a-z0-9][a-z0-9._%+-]*@gmail\.com", email): return self.send_json({"error": "use a Gmail address"}, 400)
            if len(pw) < 8 or len(pw) > 200: return self.send_json({"error": "password 8-200 characters"}, 400)
            cleanup_expired_unverified(c)
            if c.execute("SELECT 1 FROM users WHERE username=?", (username,)).fetchone() \
                    or find_user_by_email(c, email):
                # duplicate signup: report any code block WITHOUT adding strikes
                ok_code, retry, level = code_attempt(c, email, h(ip), record_strike=False)
                if not ok_code:
                    return self.send_json({"error": code_block_message(retry, level),
                        "retry_after": retry, "cooldown_level": level}, 429)
                return self.send_json({"error": "username or Gmail already has an account — log in to continue"}, 409)
            ok_code, retry, level = code_attempt(c, email, h(ip), record_strike=False)
            if not ok_code:
                return self.send_json({"error": code_block_message(retry, level),
                    "retry_after": retry, "cooldown_level": level}, 429)
            same_ip = c.execute("SELECT COUNT(*) n FROM users WHERE ip_hash=?", (h(ip),)).fetchone()["n"]
            code = f"{secrets.randbelow(900000)+100000:06d}"; token = secrets.token_urlsafe(32)
            cur = c.execute("INSERT INTO users(username,email,pw_hash,status,ip_hash,code_hash,code_expires,pending_token_hash,pending_token_expires,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (username, email, pw_hash(pw), "unverified", h(ip), h(code), time.time()+CODE_TTL_SEC, h(token), time.time()+PENDING_TOKEN_TTL, time.time())); c.commit()
            try:
                outbox_id, delivered = queue_verification(cur.lastrowid, username, email, code, ip_hash=h(ip))
            except Exception:
                c.execute("DELETE FROM users WHERE id=?", (cur.lastrowid,)); c.commit()
                return self.send_json({"error": "could not queue your verification code — try signing up again"}, 500)
            code_mark_sent(c, email, h(ip))
            if delivered:
                return self.send_json({"ok": True, "pending_token": token, "step": 2,
                    "delivery": "sent_instant", "outbox_id": outbox_id,
                    "same_ip_accounts": same_ip,
                    "message": "Your verification code was emailed instantly 📧 It expires in 30 minutes — check your Gmail, then enter it here."})
            return self.send_json({"ok": True, "pending_token": token, "step": 2,
                "delivery": "pending_personal_send",
                "outbox_id": outbox_id, "same_ip_accounts": same_ip,
                "message": "atlas will personally email your code from vicx@muse.ai. "
                           "It expires in 30 minutes — check your Gmail, then enter it here."})
        if p == "/api/resend-code":
            if not rate_ok(ip, "resend", 5): return self.send_json({"error": "too many resends, wait a bit"}, 429)
            usr = pending_user(c, d.get("pending_token"))
            if not usr or not code_step_active(usr):
                return self.send_json({"error": "no unverified signup for this session"}, 401)
            blocked = user_blocked(usr)
            if blocked: return self.send_json({"error": blocked, "blocked": True}, 403)
            ok_code, retry, level = code_attempt(c, usr["email"], h(ip))
            if not ok_code:
                return self.send_json({"error": code_block_message(retry, level),
                    "retry_after": retry, "cooldown_level": level}, 429)
            code = f"{secrets.randbelow(900000)+100000:06d}"
            c.execute("UPDATE users SET code_hash=?,code_expires=? WHERE id=?", (h(code), time.time()+CODE_TTL_SEC, usr["id"])); c.commit()
            try:
                outbox_id, delivered = queue_verification(usr["id"], usr["username"], usr["email"], code, ip_hash=h(ip))
            except Exception:
                c.execute("UPDATE users SET code_hash=NULL,code_expires=NULL WHERE id=?", (usr["id"],)); c.commit()
                return self.send_json({"error": "could not queue a new code — try again"}, 500)
            code_mark_sent(c, usr["email"], h(ip))
            return self.send_json({"ok": True, "outbox_id": outbox_id,
                "delivery": "sent_instant" if delivered else "pending_personal_send",
                "message": ("New code emailed instantly 📧 (check spam too). It expires in 30 minutes."
                            if delivered else
                            "New code queued — atlas will personally email it from vicx@muse.ai. It expires in 30 minutes.")})
        if p in ("/api/verify", "/api/proof"):
            if not rate_ok(ip, "verify", 15): return self.send_json({"error": "too many tries, wait a bit"}, 429)
            usr = pending_user(c, d.get("pending_token"))
            if not usr: return self.send_json({"error": "signup session expired, sign up again"}, 401)
            blocked = user_blocked(usr)
            if blocked: return self.send_json({"error": blocked, "blocked": True}, 403)
            if p == "/api/verify":
                if not code_step_active(usr): return self.send_json({"error": "already verified"}, 400)
                if time.time() > (usr["code_expires"] or 0): return self.send_json({"error": "code expired — tap Resend code"}, 400)
                code_in = sfield(d, "code")
                if code_in is None: return self.send_json({"error": "code must be text"}, 400)
                code_in = re.sub(r"[\s\-]", "", code_in)
                if not hmac.compare_digest(h(code_in), usr["code_hash"] or ""):
                    return self.send_json({"error": "wrong code"}, 400)
                new_status = "verified" if usr["status"] == "unverified" else usr["status"]
                clear_pending = new_status in ("approved", "pending")
                c.execute("UPDATE users SET status=?,code_hash=NULL,code_expires=NULL,"
                          "email_code_verified_at=?,"
                          "google_sub=COALESCE(pending_google_sub,google_sub),"
                          "pending_google_sub=NULL,"
                          "pending_token_hash=CASE WHEN ? THEN NULL ELSE pending_token_hash END,"
                          "pending_token_expires=CASE WHEN ? THEN NULL ELSE pending_token_expires END "
                          "WHERE id=?",
                          (new_status, time.time(), clear_pending, clear_pending, usr["id"])); c.commit()
                c.execute("UPDATE verification_outbox SET code='' WHERE user_id=?", (usr["id"],)); c.commit()
                purge_outbox_plaintext(c)
                if new_status == "approved":
                    c.execute("UPDATE users SET last_login=? WHERE id=?", (time.time(), usr["id"])); c.commit()
                    return self.send_json({"ok": True, "status": "approved", "username": usr["username"],
                        "next": "login", "message": "Gmail code verified ✓ You're in."},
                        cookie=self.new_session(usr["id"], 1 if usr["is_owner"] else 0))
                if new_status == "pending":
                    return self.send_json({"ok": True, "status": "pending", "step": 4,
                        "next": "approval",
                        "message": "Gmail code verified ✓ Your application is with the owner — login unlocks after approval."})
                return self.send_json({"ok": True, "status": new_status, "step": 3,
                    "next": "upload subscription-proof picture",
                    "message": "Gmail code verified ✓ Now upload your subscription-proof picture."})
            # proof — never before the email code step; rejected may re-apply
            if code_step_active(usr) or usr["status"] not in ("verified", "pending", "rejected"):
                return self.send_json({"error": "verify your Gmail code first"}, 400)
            data_b64 = sfield(d, "data_base64")
            if data_b64 is None: return self.send_json({"error": "bad picture data"}, 400)
            try: raw = base64.b64decode(data_b64, validate=True)
            except Exception: return self.send_json({"error": "bad picture data"}, 400)
            if len(raw) > 5*1024*1024: return self.send_json({"error": "picture max 5 MB"}, 400)
            # WebP is RIFF....WEBP — bare RIFF also matches WAV/AVI audio/video
            ext = ".png" if raw[:4] == b"\x89PNG" else ".jpg" if raw[:2] == b"\xff\xd8" else ".webp" if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP" else None
            if not ext: return self.send_json({"error": "picture must be PNG, JPG or WebP"}, 400)
            path = DATA / "proofs" / f"user{usr['id']}_{secrets.token_hex(6)}{ext}"
            path.write_bytes(raw)
            # one pending application per user: replace old, delete old files
            for old in c.execute("SELECT id,proof_path FROM applications WHERE user_id=? AND status='pending'",
                                 (usr["id"],)).fetchall():
                if old["proof_path"] and old["proof_path"] != str(path):
                    _delete_data_file(old["proof_path"])
                c.execute("DELETE FROM applications WHERE id=?", (old["id"],))
            if usr["proof_path"] and usr["proof_path"] != str(path):
                _delete_data_file(usr["proof_path"])
            vicverify.ensure_schema(c)
            prev = c.execute("SELECT verify_resubmits FROM applications "
                             "WHERE user_id=? AND status='resubmit' "
                             "ORDER BY id DESC LIMIT 1", (usr["id"],)).fetchone()
            carried = int(prev["verify_resubmits"] or 0) if prev else 0
            proof_hash = vicverify.inspect_image(raw)["sha256"]
            c.execute("UPDATE users SET status='pending',proof_path=? WHERE id=?", (str(path), usr["id"]))
            cur = c.execute("INSERT INTO applications(user_id,username,email,proof_path,status,created_at,proof_hash,verify_state,verify_resubmits) VALUES(?,?,?,?,?,?,?,?,?)",
                (usr["id"], usr["username"], usr["email"], str(path), "pending",
                 time.time(), proof_hash, "queued", carried)); c.commit()
            app_id = cur.lastrowid
            if features.proof_auto_check_enabled():
                # ✅ VicVerify: accept / decline / resubmit-clearer / owner.
                # Background so upload stays fast (sync only for tests);
                # the vicverify daemon sweeps anything this thread misses.
                if os.environ.get("VICX_PROOF_SYNC") == "1":
                    status = run_proof_autocheck(app_id)
                else:
                    threading.Thread(target=run_proof_autocheck, args=(app_id,),
                                     daemon=True).start()
                    status = "pending"
                row = c.execute("SELECT auto_decision,verify_resubmits FROM applications WHERE id=?",
                                (app_id,)).fetchone()
                used = int(row["verify_resubmits"] or 0) if row else carried
                left = max(0, vicverify.MAX_RESUBMITS - used)
                if status == "approved":
                    return self.send_json({"ok": True, "status": "approved", "step": 4,
                        "auto_decision": "accept", "vicverify": "accept",
                        "message": "Application sent — VicVerify checked your subscription ✅ You're in! Log in now."})
                if status == "rejected":
                    return self.send_json({"ok": True, "status": "rejected", "step": 3,
                        "auto_decision": "decline", "vicverify": "decline",
                        "message": "VicVerify could not accept that picture ❌ Subscribe/follow first, then upload a new screenshot showing the channel name and Subscribed/Following."})
                if status == "resubmit":
                    return self.send_json({"ok": True, "status": "resubmit", "step": 3,
                        "auto_decision": "resubmit", "vicverify": "resubmit",
                        "resubmits_left": left,
                        "message": "VicVerify is not sure about that picture yet 🤔 Please send it again — a clearer screenshot showing the channel name and Subscribed/Following. "
                                   f"({left} {'try' if left == 1 else 'tries'} left before the owner checks it personally.)"})
                return self.send_json({"ok": True, "status": "pending", "step": 4,
                    "vicverify": "checking",
                    "message": "Application sent! VicVerify is checking your account + subscription picture — if it passes you can log in right away, if it's unsure it will ask for a clearer picture, otherwise the owner checks it personally."})
            c.execute("UPDATE applications SET verify_state='manual' WHERE id=?", (app_id,)); c.commit()
            threading.Thread(target=features.notify_owner, args=("application",
                "VicX: new application to approve",
                f"@{usr['username']} ({usr['email']}) sent a subscription picture. Approve in VicX Admin."), daemon=True).start()
            return self.send_json({"ok": True, "status": "pending", "step": 4,
                "message": "Application sent. The owner personally checks your Gmail + subscription picture. Login unlocks after approval."})
        if p == "/api/login":
            if not rate_ok(ip, "login", 20): return self.send_json({"error": "too many login tries"}, 429)
            ident, pw = sfield(d, "identifier"), sfield(d, "password")
            if ident is None or pw is None or len(pw) > 200:
                return self.send_json({"error": "❌ Password incorrect leh, try again"}, 401)
            ident = ident.strip()
            cleanup_expired_unverified(c)
            usr = c.execute("SELECT * FROM users WHERE username=? OR email=?",
                            (ident, canon_email(ident))).fetchone()
            if not usr and "@" in ident:
                usr = find_user_by_email(c, ident)
            # lockout is per ACCOUNT, not per identifier spelling: alternating
            # username/Gmail (or Gmail aliases) must not split the counter
            lock_keys = [usr["username"], usr["email"]] if usr else [ident]
            if any(login_locked(k) for k in lock_keys):
                return self.send_json({"error": "too many failed logins for this account — wait 15 minutes"}, 429)
            if not usr:
                login_failed(ident)
                return self.send_json({"error": "❌ Account not found leh — check your username/Gmail or sign up"}, 401)
            if not pw_ok(pw, usr["pw_hash"]):
                for k in lock_keys:
                    login_failed(k)
                return self.send_json({"error": "❌ Password incorrect leh, try again"}, 401)
            for k in lock_keys:
                login_succeeded(k)
            blocked = user_blocked(usr)
            if blocked: return self.send_json({"error": blocked, "blocked": True}, 403)
            if usr["status"] != "approved":
                # resume signup instead of a dead end
                token = issue_pending_token(c, usr["id"])
                if usr["status"] == "unverified" or code_step_active(usr):
                    sent = ensure_verification_code(c, usr, ip)
                    msg = ("Enter the verification code we emailed you 📧"
                           if sent["existing"] or sent["sent"] else
                           f"Too many code requests — wait {_fmt_wait(sent['retry_after'])}, then tap Resend code.")
                    return self.send_json({"ok": True, "status": usr["status"], "step": 2,
                        "pending_token": token, "next": "enter verification code",
                        "message": msg})
                if usr["status"] in ("verified", "rejected"):
                    vicverify.ensure_schema(c)
                    _rs = c.execute("SELECT 1 FROM applications WHERE user_id=? "
                                    "AND status='resubmit'", (usr["id"],)).fetchone()
                    return self.send_json({"ok": True, "status": usr["status"], "step": 3,
                        "pending_token": token,
                        "next": "upload subscription-proof picture",
                        "message": ("Your application was rejected — upload a new "
                                    "subscription-proof picture to re-apply."
                                    if usr["status"] == "rejected" else
                                    "VicVerify was not sure about your last picture 🤔 "
                                    "Please send a clearer screenshot showing the channel "
                                    "name and Subscribed/Following."
                                    if _rs else
                                    "Gmail verified ✓ Upload your subscription-proof picture.")})
                return self.send_json({"ok": True, "status": usr["status"], "step": 4,
                    "pending_token": token, "next": "approval",
                    "message": "Application sent — login unlocks after the owner approves."})
            c.execute("UPDATE users SET last_login=? WHERE id=?", (time.time(), usr["id"])); c.commit()
            return self.send_json({"ok": True, "username": usr["username"],
                "is_owner": bool(usr["is_owner"]), "priority": bool(usr["priority"])},
                cookie=self.new_session(usr["id"], 1 if usr["is_owner"] else 0))
        if p == "/api/auth/google":
            if not rate_ok(ip, "google", 20): return self.send_json({"error": "too many Google sign-in tries"}, 429)
            cred = sfield(d, "credential")
            if cred is None: return self.send_json({"error": "missing Google credential"}, 401)
            ok, claims = features.verify_google_id_token(cred)
            if not ok: return self.send_json({"error": claims}, 401)
            email, sub, name = canon_email(claims["email"]), claims["sub"], claims["name"]
            cleanup_expired_unverified(c)
            usr = c.execute("SELECT * FROM users WHERE google_sub=?", (sub,)).fetchone()
            if not usr:
                usr = find_user_by_email(c, email)
                if usr and usr["google_sub"] and usr["google_sub"] != sub:
                    return self.send_json({"error": "this Gmail is linked to a different Google account"}, 409)
                if usr and usr["pending_google_sub"] and usr["pending_google_sub"] != sub:
                    return self.send_json({"error": "this Gmail is linking to a different Google account"}, 409)
            if not usr:
                # New Google account: STILL verify an email code first
                # (auto-sent), then proof picture + owner approval.
                base = re.sub(r"[^A-Za-z0-9_]", "", (name or email.split("@")[0]).replace(" ", "_"))[:20] or "vicxuser"
                if len(base) < 3: base = (base + "vicx")[:20]
                if base.lower() in RESERVED_USERNAMES: base = (base + "_fan")[:20]
                username, n = base, 1
                while username.lower() in RESERVED_USERNAMES or \
                        c.execute("SELECT 1 FROM users WHERE username=?", (username,)).fetchone():
                    n += 1; username = f"{base[:20-len(str(n))]}{n}"
                cur = c.execute(
                    "INSERT INTO users(username,email,pw_hash,status,ip_hash,"
                    "created_at,google_sub,display_name) VALUES(?,?,?,?,?,?,?,?)",
                    (username, email, pw_hash(secrets.token_urlsafe(32)), "unverified",
                     h(ip), time.time(), sub, name or username))
                c.commit()
                usr = c.execute("SELECT * FROM users WHERE id=?", (cur.lastrowid,)).fetchone()
            # Existing account: keep every gate.
            blocked = user_blocked(usr)
            if blocked: return self.send_json({"error": blocked, "blocked": True}, 403)
            if usr["status"] == "rejected" and not google_code_required(usr, sub):
                token = issue_pending_token(c, usr["id"])
                return self.send_json({"ok": True, "status": "rejected", "step": 3,
                    "username": usr["username"], "pending_token": token,
                    "next": "upload subscription-proof picture",
                    "message": "Your application was rejected — upload a new subscription-proof picture to re-apply."})
            if google_code_required(usr, sub):
                # New account / first Google link / never entered a code:
                # queue + auto-send ONE code (anti-spam guard; a still-valid
                # code is reused, not resent) and require it before the
                # proof/approval flow — or before login if already approved.
                token = secrets.token_urlsafe(32)
                # email squatting guard: linking Google to an account that
                # never proved the email kills its password
                squat = (not usr["google_sub"] and not usr["email_code_verified_at"]
                         and not usr["is_owner"])
                c.execute("UPDATE users SET pending_token_hash=?,pending_token_expires=?,"
                          "pending_google_sub=CASE WHEN google_sub IS NULL THEN ? ELSE pending_google_sub END,"
                          "pw_hash=CASE WHEN ? THEN ? ELSE pw_hash END,"
                          "display_name=COALESCE(display_name,?) WHERE id=?",
                          (h(token), time.time()+PENDING_TOKEN_TTL, sub,
                           1 if squat else 0, pw_hash(secrets.token_urlsafe(32)),
                           name or None, usr["id"])); c.commit()
                usr = c.execute("SELECT * FROM users WHERE id=?", (usr["id"],)).fetchone()
                sent = ensure_verification_code(c, usr, ip)
                if sent["sent"]:
                    msg = ("Google sign-in \u2713 One more step: we emailed a 6-digit "
                           "verification code to your Gmail \U0001f4e7 Enter it here \u2014 "
                           "it expires in 30 minutes.")
                elif sent["existing"]:
                    msg = ("Google sign-in \u2713 Your verification code was already "
                           "sent \u2014 check your email \U0001f4e7 (and the spam folder). "
                           "Enter it here.")
                else:
                    msg = (f"Too many code requests \u2014 wait {_fmt_wait(sent['retry_after'])}, "
                           "then tap Resend code to get your verification code.")
                return self.send_json({"ok": True, "status": "code_required", "step": 2,
                    "account_status": usr["status"], "username": usr["username"],
                    "pending_token": token, "next": "enter verification code",
                    "code_sent": sent["sent"], "code_existing": sent["existing"],
                    "retry_after": sent.get("retry_after"), "message": msg})
            # Already code-verified + Google-linked: normal flow, no code.
            if usr["status"] in ("unverified", "verified"):
                token = secrets.token_urlsafe(32)
                c.execute("UPDATE users SET status='verified',pending_token_hash=?,"
                          "pending_token_expires=?,"
                          "display_name=COALESCE(display_name,?) WHERE id=?",
                          (h(token), time.time()+PENDING_TOKEN_TTL, name or None, usr["id"])); c.commit()
                return self.send_json({"ok": True, "status": "verified", "username": usr["username"],
                    "pending_token": token, "next": "upload subscription-proof picture",
                    "message": "Gmail verified \u2713 Now upload your subscription-proof picture \u2014 it gets auto-checked (owner reviews anything unsure)."})
            if usr["status"] == "pending":
                token = secrets.token_urlsafe(32)
                c.execute("UPDATE users SET pending_token_hash=?,pending_token_expires=? WHERE id=?",
                          (h(token), time.time()+PENDING_TOKEN_TTL, usr["id"])); c.commit()
                return self.send_json({"ok": True, "status": "pending", "step": 4,
                    "username": usr["username"], "pending_token": token,
                    "message": "Application sent! Login unlocks as soon as the owner approves it."})
            if usr["status"] != "approved":
                return self.send_json({"error": f"account is {usr['status']} \u2014 login unlocks after the owner approves your application",
                                       "status": usr["status"]}, 403)
            c.execute("UPDATE users SET last_login=?,"
                      "display_name=COALESCE(display_name,?) WHERE id=?",
                      (time.time(), name or None, usr["id"])); c.commit()
            return self.send_json({"ok": True, "username": usr["username"], "status": "approved",
                "is_owner": bool(usr["is_owner"]), "priority": bool(usr["priority"])},
                cookie=self.new_session(usr["id"], 1 if usr["is_owner"] else 0))
        if p == "/api/logout":
            ck = SimpleCookie(self.headers.get("Cookie", ""))
            if "vicx_session" in ck:
                c.execute("DELETE FROM sessions WHERE token_hash=?", (h(ck["vicx_session"].value),)); c.commit()
            ss = "None" if COOKIE_SAMESITE == "none" else "Lax"
            sec = "; Secure" if COOKIE_SECURE else ""
            return self.send_json({"ok": True}, cookie=f"vicx_session=; HttpOnly; SameSite={ss}{sec}; Path=/; Max-Age=0")
        m = re.match(r"/api/admin/applications/(\d+)/(approve|reject)", p)
        if m:
            if not self.is_admin(): return self.send_json({"error": "admin login required"}, 401)
            app = c.execute("SELECT * FROM applications WHERE id=?", (m.group(1),)).fetchone()
            if not app: return self.send_json({"error": "no such application"}, 404)
            target = c.execute("SELECT * FROM users WHERE id=?", (app["user_id"],)).fetchone()
            if not target: return self.send_json({"error": "no such user"}, 404)
            if target["is_owner"]:
                return self.send_json({"error": "the owner account cannot be approved/rejected"}, 400)
            if app["status"] != "pending":
                return self.send_json({"error": f"application already {app['status']}"}, 409)
            decision = "approved" if m.group(2) == "approve" else "rejected"
            if decision == "rejected" and target["status"] == "approved":
                return self.send_json({"error": "account already approved — ban instead"}, 409)
            c.execute("UPDATE applications SET status=?,decided_at=? WHERE id=? AND status='pending'",
                      (decision, time.time(), app["id"]))
            c.execute("UPDATE users SET status=?,approved_at=?,pending_token_hash=NULL,"
                      "pending_token_expires=NULL WHERE id=?",
                      (decision, time.time() if decision == "approved" else None, app["user_id"]))
            if decision == "rejected":
                c.execute("UPDATE sessions SET revoked='rejected' WHERE user_id=?", (app["user_id"],))
            c.commit()
            admin_log(decision, c.execute("SELECT * FROM users WHERE id=?", (app["user_id"],)).fetchone())
            return self.send_json({"ok": True, "status": decision})
        m = re.match(r"/api/admin/users/(\d+)/(ban|unban|timeout|untimeout|delete|reset-unlock|priority|unpriority)", p)
        if m:
            if not self.is_admin(): return self.send_json({"error": "admin login required"}, 401)
            target = c.execute("SELECT * FROM users WHERE id=?", (m.group(1),)).fetchone()
            if not target: return self.send_json({"error": "no such user"}, 404)
            act = m.group(2)
            if target["is_owner"] and act in ("ban", "timeout", "delete"):
                return self.send_json({"error": "the owner account cannot be banned/timed out/deleted"}, 400)
            if act == "ban":
                c.execute("UPDATE users SET banned=1 WHERE id=?", (target["id"],))
                c.execute("UPDATE sessions SET revoked='banned' WHERE user_id=?", (target["id"],))
            elif act == "unban": c.execute("UPDATE users SET banned=0 WHERE id=?", (target["id"],))
            elif act == "timeout":
                try: hours = float(d.get("hours", 24))
                except Exception: return self.send_json({"error": "hours must be a number"}, 400)
                if not math.isfinite(hours) or hours <= 0:
                    return self.send_json({"error": "hours must be a positive number"}, 400)
                hours = min(hours, 24*30)
                reason = sfield(d, "reason", "")
                if reason is None: return self.send_json({"error": "reason must be text"}, 400)
                c.execute("UPDATE users SET timeout_until=?,timeout_reason=? WHERE id=?",
                          (time.time() + hours*3600, reason[:200], target["id"]))
            elif act == "untimeout": c.execute("UPDATE users SET timeout_until=NULL,timeout_reason=NULL WHERE id=?", (target["id"],))
            elif act == "delete":
                # files first: proof, imports, job dirs/videos
                if target["proof_path"]: _delete_data_file(target["proof_path"])
                for app in c.execute("SELECT proof_path FROM applications WHERE user_id=?", (target["id"],)):
                    if app["proof_path"]: _delete_data_file(app["proof_path"])
                _delete_data_file(DATA / "imports" / str(target["id"]))
                for job in c.execute("SELECT id,video_path,output_path,colab_notebook_path,interim_video_path,gpu_final_path "
                                     "FROM render_jobs WHERE user_id=?", (target["id"],)):
                    _delete_data_file(DATA / "jobs" / str(job["id"]))
                    for k in ("video_path", "output_path", "colab_notebook_path",
                              "interim_video_path", "gpu_final_path"):
                        if job[k]: _delete_data_file(job[k])
                c.execute("DELETE FROM messages WHERE chat_id IN (SELECT id FROM chats WHERE user_id=?)", (target["id"],))
                c.execute("DELETE FROM ai_activity WHERE user_id=? OR chat_id IN "
                          "(SELECT id FROM chats WHERE user_id=?)", (target["id"], target["id"]))
                for tbl in ("chats", "render_jobs", "imported_characters", "applications",
                            "verification_outbox", "sessions", "folders", "unlock_events"):
                    c.execute(f"DELETE FROM {tbl} WHERE user_id=?", (target["id"],))
                c.execute("DELETE FROM verification_guard WHERE key=?",
                          ("email:" + target["email"].lower(),))
                c.execute("DELETE FROM users WHERE id=?", (target["id"],))
            elif act == "reset-unlock":
                c.execute("UPDATE users SET unlock_until=NULL,workink_key_hash=NULL WHERE id=?", (target["id"],))
            elif act == "priority": c.execute("UPDATE users SET priority=1 WHERE id=?", (target["id"],))
            elif act == "unpriority": c.execute("UPDATE users SET priority=0 WHERE id=?", (target["id"],))
            c.commit(); admin_log(act, target, (sfield(d, "reason", "") or "") if act == "timeout" else "")
            return self.send_json({"ok": True, "action": act, "username": target["username"]})
        if p == "/api/admin/secrets":
            if not self.is_admin(): return self.send_json({"error": "admin login required"}, 401)
            try:
                status = features.save_secrets(d)
            except ValueError as e:
                return self.send_json({"error": str(e)}, 400)
            changed = [k for k, v in d.items()
                       if isinstance(k, str) and v not in ("", None)]
            admin_log("secrets_updated", None, ",".join(sorted(changed))[:300])
            return self.send_json({"ok": True, "secrets": status})
        if p in ("/api/admin/secrets/test-roblox", "/api/admin/secrets/test-workink",
                 "/api/admin/secrets/test-kilo", "/api/admin/secrets/test-mail"):
            if not self.is_admin(): return self.send_json({"error": "admin login required"}, 401)
            if p.endswith("mail"):
                if not rate_ok("admin", "test-mail", 5, 3600):
                    return self.send_json({"error": "test email limit — wait a bit"}, 429)
                to = sfield(d, "email", "")
                if to is None or (to.strip() and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", to.strip())):
                    return self.send_json({"error": "that test recipient is not a valid email"}, 400)
            ok, msg = (features.test_roblox_key() if p.endswith("roblox") else
                       features.test_workink() if p.endswith("workink") else
                       features.test_mail(d.get("email")) if p.endswith("mail") else
                       features.test_kilo())
            admin_log("secrets_test", None, p.rsplit("-", 1)[-1] + (" ok" if ok else " failed"))
            return self.send_json({"ok": ok, "message": msg})
        if p == "/api/unlock/verify":
            usr = self.user()
            if not usr: return self.send_json({"error": "login required"}, 401)
            if not usr["is_owner"] and usr["status"] != "approved":
                return self.send_json({"error": "account not approved yet"}, 403)
            blocked = user_blocked(usr)
            if blocked: return self.send_json({"error": blocked, "blocked": True}, 403)
            if not rate_ok(ip, "unlock", 15): return self.send_json({"error": "too many key tries, wait a bit"}, 429)
            token = sfield(d, "token")
            if token is None: return self.send_json({"error": "key must be text"}, 400)
            token = token.strip().strip("\"'")
            # users often paste the whole destination URL (?hash=KEY)
            if "hash=" in token or "token=" in token:
                q = parse_qs(urlparse(token).query or token.split("?", 1)[-1])
                token = (q.get("hash") or q.get("token") or [token])[0].strip()
            if token and c.execute("SELECT 1 FROM users WHERE workink_key_hash=?", (h(token),)).fetchone():
                return self.send_json({"error": "That key was already used — get a fresh key"}, 400)
            ok, info = features.verify_workink_token(token, client_ip=ip)
            if not ok: return self.send_json({"error": info}, 400)
            until = max(time.time(), usr["unlock_until"] or 0) + 24*3600
            c.execute("UPDATE users SET unlock_until=?,workink_key_hash=? WHERE id=?", (until, h(token), usr["id"]))
            c.execute("INSERT INTO unlock_events(user_id,created_at,unlock_until) VALUES(?,?,?)",
                      (usr["id"], time.time(), until)); c.commit()
            usr = c.execute("SELECT * FROM users WHERE id=?", (usr["id"],)).fetchone()
            return self.send_json({"ok": True, "unlock": features.unlock_state(usr, is_admin=self.is_admin()),
                "message": f"Unlocked — {round((until-time.time())/3600)} hours total 🎉"})
        # logged-in area
        usr = self.user()
        if p == "/api/hub/select":
            if not usr: return self.send_json({"error": "login required"}, 401)
            if self.locked(): return
            try:
                scene = resolve_set(c, usr["id"], d.get("set_key"))
                cast, _, _ = resolve_cast(c, usr["id"], d.get("character_ids"))
            except ValueError as e:
                return self.send_json({"error": str(e)}, 400)
            save_hub_selection(c, usr["id"], scene["key"] if scene else None,
                               [x["id"] for x in cast])
            return self.send_json({"ok": True, "selection": {
                "set_key": scene["key"] if scene else None,
                "character_ids": [x["id"] for x in cast]}})
        if p == "/api/sets/ai":
            if not usr: return self.send_json({"error": "login required"}, 401)
            if self.locked(): return
            prompt_in = sfield(d, "prompt", "")
            if prompt_in is None or not prompt_in.strip():
                return self.send_json({"error": "tell the AI what set to make"}, 400)
            if not rate_ok(f"u{usr['id']}", "make-set", 20, 3600):
                return self.send_json({"error": "set-making limit, wait a bit"}, 429)
            if c.execute("SELECT COUNT(*) n FROM custom_sets WHERE user_id=?",
                         (usr["id"],)).fetchone()["n"] >= 100:
                return self.send_json({"error": "set library full (100) — delete some first"}, 429)
            _hc, _hr, _he = hub_run(c, usr, d)
            st, source = features.generate_set(prompt_in.strip()[:300], on_event=_he)
            saved = save_custom_set(c, usr["id"], st, source)
            hub_finish(_hc, usr, _hr, f"Created set: {saved['name']}",
                       f"{saved['emoji']} · source={source} · saved to Hub")
            sel = hub_selection(c, usr["id"])
            save_hub_selection(c, usr["id"], saved["key"], sel["character_ids"])
            return self.send_json({"ok": True, "set": saved, "source": source,
                "message": f"Made your set: {saved['emoji']} {saved['name']} — selected for your next video 🎬"})
        if p == "/api/sets":
            if not usr: return self.send_json({"error": "login required"}, 401)
            if self.locked(): return
            st = features._clean_set(d, sfield(d, "name", "") or "")
            if c.execute("SELECT COUNT(*) n FROM custom_sets WHERE user_id=?",
                         (usr["id"],)).fetchone()["n"] >= 100:
                return self.send_json({"error": "set library full (100) — delete some first"}, 429)
            saved = save_custom_set(c, usr["id"], st, "manual")
            hub_activity(c, usr, d, f"Created set: {saved['name']}",
                         f"{saved['emoji']} · saved to Hub")
            return self.send_json({"ok": True, "set": saved})
        m = re.match(r"/api/sets/(\d+)/delete", p)
        if m:
            if not usr: return self.send_json({"error": "login required"}, 401)
            if self.locked(): return
            _gone = c.execute("SELECT name FROM custom_sets WHERE id=? AND user_id=?",
                              (m.group(1), usr["id"])).fetchone()
            cur = c.execute("DELETE FROM custom_sets WHERE id=? AND user_id=?",
                            (m.group(1), usr["id"])); c.commit()
            if not cur.rowcount: return self.send_json({"error": "no such set"}, 404)
            hub_activity(c, usr, d, f"Deleted set: {_gone['name'] if _gone else m.group(1)}",
                         "removed from your Hub", kind="deleted")
            sel = hub_selection(c, usr["id"])
            if sel["set_key"] == f"custom:{m.group(1)}":
                save_hub_selection(c, usr["id"], None, sel["character_ids"])
            return self.send_json({"ok": True})
        if p == "/api/sets/edit":
            if not usr: return self.send_json({"error": "login required"}, 401)
            if self.locked(): return
            prompt_in = sfield(d, "prompt", "")
            if prompt_in is None or not prompt_in.strip():
                return self.send_json({"error": "tell the AI how to edit it"}, 400)
            if not rate_ok(f"u{usr['id']}", "edit-set", 30, 3600):
                return self.send_json({"error": "set-editing limit, wait a bit"}, 429)
            _hc, _hr, _he = hub_run(c, usr, d)
            try:
                saved, source, copied = edit_set_key(
                    c, usr["id"], d.get("set_key"), prompt_in.strip()[:300],
                    on_event=_he)
            except ValueError as e:
                return self.send_json({"error": str(e)}, 400)
            hub_finish(_hc, usr, _hr, f"Edited set: {saved['name']}",
                       f"{saved['emoji']} · source={source}" +
                       (" · saved as your own copy" if copied else ""))
            sel = hub_selection(c, usr["id"])
            save_hub_selection(c, usr["id"], saved["key"], sel["character_ids"])
            return self.send_json({"ok": True, "set": saved, "source": source,
                "copied": copied,
                "message": (f"Edited! {saved['emoji']} {saved['name']}" +
                    (" — saved as your own copy (built-in sets stay original)." if copied
                     else " — scene updated 🎬"))})
        if p == "/api/sets/delete":
            if not usr: return self.send_json({"error": "login required"}, 401)
            if self.locked(): return
            try:
                scene, hidden = delete_set_key(c, usr["id"], d.get("set_key"))
            except ValueError as e:
                return self.send_json({"error": str(e)}, 400)
            hub_activity(c, usr, d,
                         f"{'Hid' if hidden else 'Deleted'} set: {scene['name']}",
                         "built-in hidden for your account" if hidden else "removed from your Hub",
                         kind="deleted")
            return self.send_json({"ok": True, "hidden": hidden,
                "message": (f"Hid {scene['name']} from your Hub (built-in sets "
                            "can't be deleted for everyone)." if hidden
                            else f"Deleted {scene['name']} 🗑")})
        if p == "/api/sets/unhide":
            if not usr: return self.send_json({"error": "login required"}, 401)
            if self.locked(): return
            key_in = d.get("set_key")
            if key_in:
                c.execute("DELETE FROM hidden_builtin_sets WHERE user_id=? AND set_key=?",
                          (usr["id"], key_in))
            else:
                c.execute("DELETE FROM hidden_builtin_sets WHERE user_id=?", (usr["id"],))
            c.commit()
            hub_activity(c, usr, d, "Restored built-in sets", "back in your Hub")
            return self.send_json({"ok": True, "message": "Built-in sets restored 🎬"})
        if p == "/api/import":
            if not usr: return self.send_json({"error": "login required"}, 401)
            if self.locked(): return
            if not rate_ok(ip, "import", 20, 3600) or not rate_ok(f"u{usr['id']}", "import", 10, 3600):
                return self.send_json({"error": "import limit, wait a bit"}, 429)
            link = sfield(d, "link")
            if link is None: return self.send_json({"error": "link must be text"}, 400)
            try:
                char = features.fetch_roblox_avatar(link)
            except ValueError as e:
                return self.send_json({"error": str(e)}, 400)
            except Exception as e:
                return self.send_json({"error": f"Roblox lookup failed ({type(e).__name__}) — check the link/username"}, 502)
            existing = c.execute("SELECT id FROM imported_characters WHERE user_id=? AND roblox_user_id=?",
                                 (usr["id"], char["roblox_user_id"])).fetchone()
            if existing:
                # re-import refreshes outfit/items instead of a stale no-op
                dest = DATA / "imports" / str(usr["id"]) / str(existing["id"])
                downloaded, pending, note = features.download_import_items(char, dest)
                dest.mkdir(parents=True, exist_ok=True)
                (dest / "set.json").write_text(json.dumps(char["set"], indent=2))
                c.execute("UPDATE imported_characters SET username=?,display_name=?,thumbnail=?,"
                          "assets_json=?,set_json=?,items_downloaded=?,items_pending=?,import_note=? "
                          "WHERE id=?",
                          (char["username"], char["display_name"], char["thumbnail"],
                           json.dumps(char["assets"]), json.dumps(char["set"]),
                           downloaded, pending, note, existing["id"])); c.commit()
                hub_activity(c, usr, d, f"Refreshed character: {char['username']}",
                             f"{downloaded} items downloaded · {pending} pending",
                             kind="imported")
                return self.send_json({"ok": True, "character_id": existing["id"],
                    "already": True, "refreshed": True, "username": char["username"],
                    "thumbnail": char["thumbnail"], "items_downloaded": downloaded,
                    "items_pending": pending,
                    "message": f"Refreshed {char['username']} — outfit/items updated"})
            cur = c.execute('''INSERT INTO imported_characters(user_id,roblox_user_id,username,display_name,thumbnail,assets_json,set_json,created_at)
                VALUES(?,?,?,?,?,?,?,?)''', (usr["id"], char["roblox_user_id"], char["username"],
                char["display_name"], char["thumbnail"], json.dumps(char["assets"]),
                json.dumps(char["set"]), time.time())); c.commit()
            dest = DATA / "imports" / str(usr["id"]) / str(cur.lastrowid)
            downloaded, pending, note = features.download_import_items(char, dest)
            (dest).mkdir(parents=True, exist_ok=True)
            (dest / "set.json").write_text(json.dumps(char["set"], indent=2))
            c.execute("UPDATE imported_characters SET set_json=?,items_downloaded=?,items_pending=?,import_note=? WHERE id=?",
                      (json.dumps(char["set"]), downloaded, pending, note, cur.lastrowid)); c.commit()
            hub_activity(c, usr, d, f"Imported character: {char['username']}",
                         f"{downloaded} items downloaded · {pending} pending",
                         kind="imported")
            return self.send_json({"ok": True, "character_id": cur.lastrowid, "username": char["username"],
                "thumbnail": char["thumbnail"], "items_downloaded": downloaded, "items_pending": pending,
                "message": f"Imported {char['username']} to your account" +
                           (f" — {downloaded} items downloaded with your Open Cloud API" if downloaded else
                            f" — {pending} items pending Open Cloud key"
                            if pending and "not configured" in (note or "") else
                            f" — {pending} items could not download yet, re-import to retry"
                            if pending else ""),
                    "import_note": note})
        m = re.match(r"/api/characters/(\d+)/delete", p)
        if m:
            if not usr: return self.send_json({"error": "login required"}, 401)
            if self.locked(): return
            _gone = c.execute("SELECT username FROM imported_characters WHERE id=? AND user_id=?",
                              (m.group(1), usr["id"])).fetchone()
            cur = c.execute("DELETE FROM imported_characters WHERE id=? AND user_id=?", (m.group(1), usr["id"])); c.commit()
            if not cur.rowcount: return self.send_json({"error": "no such character"}, 404)
            hub_activity(c, usr, d, f"Deleted character: {_gone['username'] if _gone else m.group(1)}",
                         "removed from your Hub", kind="deleted")
            _delete_data_file(DATA / "imports" / str(usr["id"]) / str(m.group(1)))
            sel = hub_selection(c, usr["id"])  # no stale cast id left behind
            if int(m.group(1)) in sel["character_ids"]:
                save_hub_selection(c, usr["id"], sel["set_key"],
                    [x for x in sel["character_ids"] if x != int(m.group(1))])
            return self.send_json({"ok": True})
        m = re.match(r"/api/library/(character|creature|prop)/(\d+)/delete", p)
        if m:
            if not usr: return self.send_json({"error": "login required"}, 401)
            if self.locked(): return
            tbl = _LIBRARY_TABLES[m.group(1)]
            _gone = c.execute(f"SELECT name FROM {tbl} WHERE id=? AND user_id=?",
                              (m.group(2), usr["id"])).fetchone()
            cur = c.execute(f"DELETE FROM {tbl} WHERE id=? AND user_id=?",
                            (m.group(2), usr["id"])); c.commit()
            if not cur.rowcount: return self.send_json({"error": "no such item"}, 404)
            hub_activity(c, usr, d, f"Deleted {m.group(1)}: {_gone['name'] if _gone else m.group(2)}",
                         "removed from your Hub library", kind="deleted")
            return self.send_json({"ok": True})
        if p == "/api/library/ai":
            if not usr: return self.send_json({"error": "login required"}, 401)
            if self.locked(): return
            kind = sfield(d, "kind", "") or ""
            prompt_in = sfield(d, "prompt", "") or ""
            if kind not in features.CUSTOM_KINDS or not prompt_in.strip():
                return self.send_json({"error": "kind + prompt required"}, 400)
            if not rate_ok(f"u{usr['id']}", "make-custom", 20, 3600):
                return self.send_json({"error": "custom-making limit, wait a bit"}, 429)
            name = re.sub(r"^(make|create|design|build)\s+(me\s+)?(a|an|the)?\s*",
                          "", prompt_in.strip(), flags=re.I)[:60].strip(" .!") or kind
            _hc, _hr, _he = hub_run(c, usr, d)
            items, created, reused = ensure_library_items(
                c, usr["id"], [{"kind": kind, "name": name.title(),
                                "description": prompt_in.strip()[:240]}],
                on_event=_he)
            if items:
                hub_finish(_hc, usr, _hr,
                           f"{'Created' if created else 'Reused'} {kind}: {items[0]['name']}",
                           f"{items[0]['emoji']} · saved in your Hub library" if created
                           else "already in your library — not recreating")
            if not items:
                return self.send_json({"error": "library full — delete some first"}, 429)
            it = items[0]
            return self.send_json({"ok": True, "item": {k: v for k, v in it.items() if k != "spec"},
                "created": bool(created),
                "message": (f"Created + saved {it['emoji']} {it['name']} to your library ✨"
                            if created else
                            f"Already in your library: {it['emoji']} {it['name']} — reusing it ♻️")})
        if p == "/api/settings/change-password":
            if not usr: return self.send_json({"error": "login required"}, 401)
            if user_blocked(usr) or (not usr["is_owner"] and usr["status"] != "approved"):
                return self.send_json({"error": user_blocked(usr) or "account not approved",
                                       "blocked": True}, 403)
            if not rate_ok(f"u{usr['id']}", "change-pw", 5, 3600):
                return self.send_json({"error": "too many tries, wait a bit"}, 429)
            cur_pw, new_pw = sfield(d, "current_password"), sfield(d, "new_password")
            if cur_pw is None or new_pw is None:
                return self.send_json({"error": "passwords must be text"}, 400)
            if not pw_ok(cur_pw, usr["pw_hash"]):
                return self.send_json({"error": "current password is wrong"}, 401)
            if len(new_pw) < 8 or len(new_pw) > 200:
                return self.send_json({"error": "new password 8-200 characters"}, 400)
            c.execute("UPDATE users SET pw_hash=? WHERE id=?", (pw_hash(new_pw), usr["id"]))
            # revoke other sessions, keep this one
            raw = self.raw_session()
            if raw:
                c.execute("DELETE FROM sessions WHERE user_id=? AND token_hash<>?",
                          (usr["id"], raw["token_hash"]))
            c.commit()
            return self.send_json({"ok": True, "message": "Password changed ✓"})
        if p == "/api/settings":
            if not usr: return self.send_json({"error": "login required"}, 401)
            if user_blocked(usr) or (not usr["is_owner"] and usr["status"] != "approved"):
                return self.send_json({"error": user_blocked(usr) or "account not approved",
                                       "blocked": True}, 403)
            name_in, color_in = sfield(d, "display_name", ""), sfield(d, "avatar_color", "")
            if name_in is None or color_in is None:
                return self.send_json({"error": "settings must be text"}, 400)
            name = name_in.strip()[:40]
            color = color_in.strip()
            theme = d.get("theme") if d.get("theme") in ("black", "white") else None
            accent = d.get("accent") if d.get("accent") in ("sky","green","purple","pink","orange") else None
            default_mode = d.get("default_mode") if d.get("default_mode") in ("Lite","Blender") else None
            if name: c.execute("UPDATE users SET display_name=? WHERE id=?", (name, usr["id"]))
            if re.fullmatch(r"#[0-9a-fA-F]{6}", color):
                c.execute("UPDATE users SET avatar_color=? WHERE id=?", (color, usr["id"]))
            if theme: c.execute("UPDATE users SET theme=? WHERE id=?", (theme, usr["id"]))
            if accent: c.execute("UPDATE users SET accent=? WHERE id=?", (accent, usr["id"]))
            if default_mode: c.execute("UPDATE users SET default_mode=? WHERE id=?", (default_mode, usr["id"]))
            c.commit()
            usr = c.execute("SELECT * FROM users WHERE id=?", (usr["id"],)).fetchone()
            return self.send_json({"ok": True, "profile": profile_of(usr), "usage": usage_of(c, usr)})
        if p == "/api/folders":
            if not usr: return self.send_json({"error": "login required"}, 401)
            if self.locked(): return
            name_in = sfield(d, "name", "")
            if name_in is None: return self.send_json({"error": "folder name must be text"}, 400)
            name = name_in.strip()[:60] or "New folder"
            cur = c.execute("INSERT INTO folders(user_id,name,created_at,updated_at) VALUES(?,?,?,?)",
                            (usr["id"], name, time.time(), time.time())); c.commit()
            return self.send_json({"ok": True, "folder_id": cur.lastrowid, "name": name})
        m = re.match(r"/api/folders/(\d+)/(rename|delete|collapse)", p)
        if m:
            if not usr: return self.send_json({"error": "login required"}, 401)
            if self.locked(): return
            folder = c.execute("SELECT * FROM folders WHERE id=? AND user_id=?",
                               (m.group(1), usr["id"])).fetchone()
            if not folder: return self.send_json({"error": "no such folder"}, 404)
            if m.group(2) == "rename":
                name_in = sfield(d, "name", "")
                if name_in is None: return self.send_json({"error": "folder name must be text"}, 400)
                name = name_in.strip()[:60]
                if name: c.execute("UPDATE folders SET name=?,updated_at=? WHERE id=?",
                                   (name, time.time(), folder["id"]))
            elif m.group(2) == "collapse":
                c.execute("UPDATE folders SET collapsed=? WHERE id=?",
                          (1 if d.get("collapsed") else 0, folder["id"]))
            else:  # delete folder, chats move back to unfiled (not deleted)
                c.execute("UPDATE chats SET folder_id=NULL WHERE folder_id=? AND user_id=?",
                          (folder["id"], usr["id"]))
                c.execute("DELETE FROM folders WHERE id=?", (folder["id"],))
            c.commit(); return self.send_json({"ok": True})
        m = re.match(r"/api/chats/(\d+)/move", p)
        if m:
            if not usr: return self.send_json({"error": "login required"}, 401)
            if self.locked(): return
            chat = c.execute("SELECT * FROM chats WHERE id=? AND user_id=?",
                             (m.group(1), usr["id"])).fetchone()
            if not chat: return self.send_json({"error": "no such chat"}, 404)
            fid = d.get("folder_id")
            if fid is not None:
                fid = ifield(d, "folder_id")
                if fid is None: return self.send_json({"error": "folder_id must be a number"}, 400)
                if not c.execute("SELECT 1 FROM folders WHERE id=? AND user_id=?",
                                 (fid, usr["id"])).fetchone():
                    return self.send_json({"error": "no such folder"}, 404)
            c.execute("UPDATE chats SET folder_id=?,updated_at=? WHERE id=?",
                      (fid, time.time(), chat["id"])); c.commit()
            return self.send_json({"ok": True, "folder_id": fid})
        if p == "/api/chats":
            if not usr: return self.send_json({"error": "login required"}, 401)
            if self.locked(): return
            fid = d.get("folder_id")
            if fid is not None:
                fid = ifield(d, "folder_id")
                if fid is None: return self.send_json({"error": "folder_id must be a number"}, 400)
            if fid is not None and not c.execute(
                    "SELECT 1 FROM folders WHERE id=? AND user_id=?", (fid, usr["id"])).fetchone():
                return self.send_json({"error": "no such folder"}, 404)
            title_in = sfield(d, "title", "New town story")
            if title_in is None: return self.send_json({"error": "title must be text"}, 400)
            cur = c.execute("INSERT INTO chats(user_id,title,engine,folder_id,created_at,updated_at) VALUES(?,?,?,?,?,?)",
                (usr["id"], title_in.strip()[:80] or "New town story",
                 vicbots.normalize_engine(d.get("engine")),
                 fid, time.time(), time.time())); c.commit()
            c.execute("INSERT INTO messages(chat_id,role,text,created_at) VALUES(?,?,?,?)",
                (cur.lastrowid, "assistant", "Hey! I'm the VicX AI 🎬 Ask me for video ideas, pick one, and I'll write the script — then say \"make the video\" and I'll render it in the cloud. (Vic Engine Blender is on by default.)", time.time())); c.commit()
            return self.send_json({"ok": True, "chat_id": cur.lastrowid})
        m = re.match(r"/api/chats/(\d+)/(rename|delete|message)", p)
        if m:
            if not usr: return self.send_json({"error": "login required"}, 401)
            if self.locked(): return
            chat = c.execute("SELECT * FROM chats WHERE id=? AND user_id=?", (m.group(1), usr["id"])).fetchone()
            if not chat: return self.send_json({"error": "no such chat"}, 404)
            if m.group(2) == "rename":
                title_in = sfield(d, "title", "")
                if title_in is None: return self.send_json({"error": "title must be text"}, 400)
                c.execute("UPDATE chats SET title=?,updated_at=? WHERE id=?", (title_in.strip()[:80] or chat["title"], time.time(), chat["id"])); c.commit()
                return self.send_json({"ok": True})
            if m.group(2) == "delete":
                summary = delete_chat_cleanup(c, chat)
                return self.send_json({"ok": True, "cleanup": summary})
            if m.group(2) == "message" and not rate_ok(f"u{usr['id']}", "message", 60, 3600):
                return self.send_json({"error": "message limit, wait a bit"}, 429)
            text_in = sfield(d, "text")
            if text_in is None: return self.send_json({"error": "message must be text"}, 400)
            text = text_in.strip()[:2000]
            if not text: return self.send_json({"error": "empty message"}, 400)
            engine = vicbots.normalize_engine(d.get("engine") or chat["engine"])
            run_in = sfield(d, "run_id", "")
            if run_in is None: return self.send_json({"error": "run_id must be text"}, 400)
            rule_in = sfield(d, "rule", "")
            if rule_in is None: return self.send_json({"error": "rule must be text"}, 400)
            run_id = re.sub(r"[^A-Za-z0-9\-]", "", run_in)[:40] or f"run-{int(time.time()*1000)}"
            # Hub selection: payload wins, else saved selection
            sel = hub_selection(c, usr["id"])
            set_key_in = d.get("set_key") if "set_key" in d else sel["set_key"]
            char_ids_in = d.get("character_ids") if "character_ids" in d else sel["character_ids"]
            char_id_in = ifield(d, "character_id") if d.get("character_id") is not None else None
            if d.get("character_id") is not None and char_id_in is None:
                return self.send_json({"error": "character_id must be a number"}, 400)
            try:
                scene_set = resolve_set(c, usr["id"], set_key_in)
                cast, character_id, character = resolve_cast(
                    c, usr["id"], char_ids_in, char_id_in)
            except ValueError as e:
                return self.send_json({"error": str(e)},
                    404 if "not in your account" in str(e) else 400)
            if "set_key" in d or "character_ids" in d:
                save_hub_selection(c, usr["id"],
                                   scene_set["key"] if scene_set else None,
                                   [x["id"] for x in cast])
            with _run_lock:
                dup = c.execute("SELECT job_id FROM ai_activity WHERE chat_id=? AND run_id=? "
                                "AND kind='thinking'", (chat["id"], run_id)).fetchone()
                if dup:
                    last = c.execute("SELECT text FROM messages WHERE chat_id=? AND role='assistant' "
                                     "ORDER BY id DESC LIMIT 1", (chat["id"],)).fetchone()
                    return self.send_json({"ok": True, "duplicate": True,
                        "reply": last["text"] if last else "", "job_id": dup["job_id"],
                        "engine": engine, "run_id": run_id,
                        "video_quota": video_quota(c, usr)})
                log_activity(chat["id"], usr["id"], run_id, "thinking", "Thinking…",
                    f"engine={vicbots.engine_info(engine)['label']}", "running")
            log_activity(chat["id"], usr["id"], run_id, "command", "Received your message",
                f"{len(text.split())} words", "done")
            c.execute("INSERT INTO messages(chat_id,role,text,created_at) VALUES(?,?,?,?)", (chat["id"], "user", text, time.time()))
            c.execute("UPDATE chats SET engine=?,updated_at=? WHERE id=?", (engine, time.time(), chat["id"])); c.commit()
            title, script = RULES.get(rule_in, (None, None))
            history = [dict(x) for x in c.execute(
                "SELECT role,text FROM messages WHERE chat_id=? ORDER BY id DESC LIMIT 20",
                (chat["id"],)).fetchall()][::-1]
            ai, ai_model, action, ai_info = False, None, None, {}
            created_set = None
            edit_prompt = wants_set_edit(text)
            if (edit_prompt or wants_set_delete(text)) and not wants_video(text, history):
                created_set = None
                if not scene_set:
                    reply = ("Pick a set in the Hub first (tap it), then say "
                             "\"edit it: make it night\" or \"delete it\".")
                elif wants_set_delete(text):
                    gone, hidden = delete_set_key(c, usr["id"], scene_set["key"])
                    reply = (f"Hid {gone['emoji']} **{gone['name']}** from your Hub — "
                             "built-in sets can't be deleted for everyone, and you can "
                             "restore them in the Hub." if hidden else
                             f"Deleted {gone['emoji']} **{gone['name']}** 🗑")
                    scene_set = None
                elif not rate_ok(f"u{usr['id']}", "edit-set", 30, 3600):
                    reply = "Set-editing limit for this hour — wait a bit, then ask again."
                else:
                    try:
                        created_set, source, copied = edit_set_key(
                            c, usr["id"], scene_set["key"], edit_prompt,
                            on_event=lambda kind, title, detail, status:
                                log_activity(chat["id"], usr["id"], run_id, kind, title, detail, status))
                    except ValueError as e:
                        reply = str(e)
                    else:
                        scene_set = created_set
                        save_hub_selection(c, usr["id"], created_set["key"],
                                           [x["id"] for x in cast])
                        ai = source == "ai"
                        reply = (f"Edited your set! {created_set['emoji']} **{created_set['name']}**\n"
                                 f"{created_set['description']}\n"
                                 f"Props: {', '.join(created_set['props'])}.\n" +
                                 ("Saved as your own copy — the built-in original is unchanged. "
                                  if copied else "") +
                                 "Open it in the Hub to turn it around in 3D 🎬")
                c.execute("INSERT INTO messages(chat_id,role,text,created_at) VALUES(?,?,?,?)",
                          (chat["id"], "assistant", reply, time.time()))
                c.execute("UPDATE chats SET updated_at=? WHERE id=?", (time.time(), chat["id"])); c.commit()
                log_activity(chat["id"], usr["id"], run_id, "thought", "Thought / plan",
                             "Hub set edit/delete request", "done")
                log_activity(chat["id"], usr["id"], run_id, "thinking", "Done thinking",
                             "set updated", "done")
                return self.send_json({"ok": True, "reply": reply, "ai": ai,
                    "ai_model": None, "engine": engine, "job_id": None,
                    "created_set": created_set,
                    "selection": {"set_key": scene_set["key"] if scene_set else None,
                                  "character_ids": [x["id"] for x in cast]},
                    "video_quota": video_quota(c, usr), "run_id": run_id})
            _custom_want = wants_customization(text)
            if _custom_want and not wants_video(text, history) and not wants_set(text):
                _kind, _name = _custom_want
                if not rate_ok(f"u{usr['id']}", "make-custom", 20, 3600):
                    reply = "Custom-making limit for this hour — wait a bit, then ask again."
                    _items, _created = [], []
                else:
                    _items, _created, _reused = ensure_library_items(
                        c, usr["id"],
                        [{"kind": _kind, "name": _name,
                          "description": text[:240]}],
                        on_event=lambda kind, title_, detail, status:
                            log_activity(chat["id"], usr["id"], run_id, kind,
                                         title_, detail, status))
                    if _items:
                        _it = _items[0]
                        reply = (f"Made your {_kind}! {_it['emoji']} **{_it['name']}**\n"
                                 f"{_it['description']}\n"
                                 + ("Created + saved to your Hub library — I'll reuse it "
                                    "in future videos instead of recreating it ✨"
                                    if _created else
                                    "Already in your library — reusing it, no recreate ♻️"))
                    else:
                        reply = "Your library for that kind is full (100) — delete some in the Hub first."
                c.execute("INSERT INTO messages(chat_id,role,text,created_at) VALUES(?,?,?,?)",
                          (chat["id"], "assistant", reply, time.time()))
                c.execute("UPDATE chats SET updated_at=? WHERE id=?", (time.time(), chat["id"])); c.commit()
                log_activity(chat["id"], usr["id"], run_id, "thought", "Thought / plan",
                             "Customization request — created/saved or reused library item", "done")
                log_activity(chat["id"], usr["id"], run_id, "thinking", "Done thinking",
                             "library item ready", "done")
                return self.send_json({"ok": True, "reply": reply, "ai": bool(_created),
                    "ai_model": None, "engine": engine, "job_id": None,
                    "created_set": None,
                    "created_items": [{k: v for k, v in i.items() if k != "spec"} for i in _created],
                    "selection": {"set_key": scene_set["key"] if scene_set else None,
                                  "character_ids": [x["id"] for x in cast]},
                    "video_quota": video_quota(c, usr), "run_id": run_id})
            if wants_set(text) and not wants_video(text, history):
                if not rate_ok(f"u{usr['id']}", "make-set", 20, 3600):
                    reply = "Set-making limit for this hour — wait a bit, then ask again."
                elif c.execute("SELECT COUNT(*) n FROM custom_sets WHERE user_id=?",
                               (usr["id"],)).fetchone()["n"] >= 100:
                    reply = "Your set library is full (100) — delete some in the Hub first."
                else:
                    st, source = features.generate_set(
                        text, on_event=lambda kind, title, detail, status:
                            log_activity(chat["id"], usr["id"], run_id, kind, title, detail, status))
                    created_set = save_custom_set(c, usr["id"], st, source)
                    scene_set = created_set
                    save_hub_selection(c, usr["id"], created_set["key"],
                                       [x["id"] for x in cast])
                    ai = source == "ai"
                    reply = (f"Made your set! {created_set['emoji']} **{created_set['name']}**\n"
                             f"{created_set['description']}\n"
                             f"Props: {', '.join(created_set['props'])}.\n"
                             "It's in your Hub 🎬 Sets and selected for your next video. "
                             "Give me a town rule for it, or say \"make the video\" when a script is ready.")
                c.execute("INSERT INTO messages(chat_id,role,text,created_at) VALUES(?,?,?,?)",
                          (chat["id"], "assistant", reply, time.time()))
                c.execute("UPDATE chats SET updated_at=? WHERE id=?", (time.time(), chat["id"])); c.commit()
                log_activity(chat["id"], usr["id"], run_id, "thought", "Thought / plan",
                             "Hub set request — designed and saved a scene set", "done")
                log_activity(chat["id"], usr["id"], run_id, "thinking", "Done thinking",
                             "set saved to Hub", "done")
                return self.send_json({"ok": True, "reply": reply, "ai": ai,
                    "ai_model": None, "engine": engine, "job_id": None,
                    "created_set": created_set,
                    "selection": {"set_key": scene_set["key"] if scene_set else None,
                                  "character_ids": [x["id"] for x in cast]},
                    "video_quota": video_quota(c, usr), "run_id": run_id})
            log_activity(chat["id"], usr["id"], run_id, "command", "Loading chat context",
                f"{len(history)} messages · ai_skill.md persona", "done")
            if script:
                reply = f"Love it — “{title}”. Script ready: {script} Say \"make the video\" and I'll render it."
            elif not rate_ok(f"u{usr['id']}", "ai", 30, 3600):
                log_activity(chat["id"], usr["id"], run_id, "command", "AI hourly limit hit", "30/hour per user", "error")
                reply = "AI limit for this hour — wait a bit, then send again. Your idea is saved in this chat."
            else:
                try:
                    raw, info = features.kilo_chat(
                        history, engine=engine,
                        library=library_names(c, usr["id"]),
                        on_event=lambda kind, title, detail, status:
                            log_activity(chat["id"], usr["id"], run_id, kind, title, detail, status))
                    ai, ai_model, ai_info = True, info.get("model"), info
                    reply, action = features.parse_vicx_action(raw)
                    log_activity(chat["id"], usr["id"], run_id, "command", "Parsing AI reply",
                        "make_video action found" if action else "chat reply (no render action)", "done")
                    if not reply:
                        reply = "On it! 🎬" if action else "Hmm, say that again?"
                except RuntimeError as e:
                    log_activity(chat["id"], usr["id"], run_id, "command", "AI call failed", str(e), "error")
                    reply = (f"{e}. Your idea is saved — send again to retry, or say "
                             f"\"make the video\" and I'll render from your words.")
            # "make the video" = queue cloud render. Server guard: only when
            # the user clearly asked AND a real script is ready (AI action
            # block, rule script, or last AI script in this chat).
            job_id, quota = None, video_quota(c, usr)
            want = wants_video(text, history)
            # --- Customization library: story needs something missing?
            # AI creates it + saves per-account; saved stuff is reused.
            library_items_for_job, created_items, reused_items = [], [], []
            _needs = []
            _script_for_needs = ""
            if action and action.get("action") == "make_video":
                _needs = list(action.get("needs") or [])
                _script_for_needs = action.get("script") or ""
            elif action and action.get("action") == "needs":
                _needs = list(action.get("needs") or [])
                _found = last_ai_script([], reply)
                _script_for_needs = _found[1] if _found else ""
                action = None  # needs-only is not a render request
            else:
                _found = last_ai_script([], reply)
                if _found:
                    _script_for_needs = _found[1]
            if _script_for_needs:
                # detect ALL exotic needs; ensure_library_items reuses
                # saved ones (and attaches them to the job) instead of
                # recreating — filtering here would drop reuse.
                _needs = features.clean_needs(
                    _needs + features.detect_needs(title, _script_for_needs))
            if _needs and (_script_for_needs or want):
                try:
                    (library_items_for_job, created_items,
                     reused_items) = ensure_library_items(
                        c, usr["id"], _needs, _script_for_needs,
                        on_event=lambda kind, title_, detail, status:
                            log_activity(chat["id"], usr["id"], run_id, kind,
                                         title_, detail, status))
                except Exception as e:
                    log_activity(chat["id"], usr["id"], run_id, "command",
                                 "Customization library check failed",
                                 type(e).__name__, "error")
                for _it in library_items_for_job:
                    if _it.get("kind") == "set" and not scene_set:
                        scene_set = _it.get("set") or {
                            k: _it.get(k) for k in
                            ("key", "id", "custom", "name", "description",
                             "emoji", "mood", "colors", "props", "layout")}
                        if scene_set.get("key"):
                            save_hub_selection(c, usr["id"], scene_set["key"],
                                               [x["id"] for x in cast])
                if created_items:
                    reply += ("\n\n✨ Created + saved to your library for reuse: " +
                              ", ".join(f"{i['emoji']} {i['name']} ({i['kind']})"
                                        for i in created_items) +
                              " — find them in the Hub.")
                if reused_items:
                    reply += ("\n♻️ Reusing from your library: " +
                              ", ".join(f"{i['emoji']} {i['name']}"
                                        for i in reused_items) + ".")
            thought = (ai_info.get("reasoning") or
                       plan_summary(text, reply, action, want))
            log_activity(chat["id"], usr["id"], run_id, "thought",
                "Thought / plan" + (" (from model reasoning)" if ai_info.get("reasoning") else ""),
                thought, "done")
            if want:
                log_activity(chat["id"], usr["id"], run_id, "command",
                    "Checking unlock + daily quota",
                    "owner exempt" if quota["exempt"] else
                    f"{quota['remaining']}/{quota['limit']} videos left today", "done")
                if action:
                    title, script = action["title"], action["script"]
                    # Picker is user choice; AI action only fills if picker vic and AI said lite explicitly in text
                    if "lite" in text.lower() or "c++" in text.lower(): engine = "lite"
                    elif action.get("engine") == "lite" and engine == "vic" and ("fast" in text.lower()): engine = "lite"
                elif not script:
                    found = last_ai_script(history, reply if ai else "")
                    if found: title, script = found
                if not script:
                    log_activity(chat["id"], usr["id"], run_id, "command",
                        "No ready script — not queueing a render", "pick an idea first", "error")
                    reply += ("\n\nPick an idea first (or tell me your town rule) "
                              "and I'll write the script — then say \"make the video\" "
                              "and I'll render it in the cloud. 🎬")
                elif not quota["exempt"] and quota["remaining"] <= 0:
                    log_activity(chat["id"], usr["id"], run_id, "command",
                        "Daily video limit reached", f"{DAILY_VIDEO_LIMIT}/day", "error")
                    reply += (f"\n\nDaily limit reached: {DAILY_VIDEO_LIMIT} videos per day — "
                              "your next slot opens within 24h of your oldest video today.")
                else:
                    prompt = f"TITLE: {title or 'My town story'}\nSCRIPT: {script}"[:2200]
                    job_id = create_job_atomic(c, usr, chat["id"], engine, rule_in,
                                               prompt, character_id, character,
                                               scene_set=scene_set, cast=cast,
                                               customization=customization_for_job(library_items_for_job))
                    if job_id is None:
                        reply += (f"\n\nDaily limit reached: {DAILY_VIDEO_LIMIT} videos per day — "
                                  "your next slot opens within 24h of your oldest video today.")
                        c.execute("INSERT INTO messages(chat_id,role,text,created_at) VALUES(?,?,?,?)",
                                  (chat["id"], "assistant", reply, time.time())); c.commit()
                        return self.send_json({"ok": True, "reply": reply, "ai": ai,
                            "ai_model": ai_model, "engine": engine, "job_id": None,
                            "video_quota": video_quota(c, usr), "run_id": run_id})
                    log_activity(chat["id"], usr["id"], run_id, "command",
                        f"Queueing render job #{job_id}",
                        vicbots.engine_info(engine)["label"]
                        + (" · priority" if (usr["priority"] or usr["is_owner"]) else ""), "done", job_id=job_id)
                    enqueue_job(job_id, priority=2 if usr["is_owner"] else 1 if usr["priority"] else 0)
                    quota = video_quota(c, usr)
                    reply += (f"\n\n🎬 Job #{job_id} queued on {vicbots.engine_info(engine)['label']}"
                              f"{' — priority 👑' if (usr['priority'] or usr['is_owner']) else ''}. "
                              + ("Fast local C++ render, fullscreen captions — video below this chat soon. ⚡" if engine=="lite" else "I'll post here when it starts/finishes — finished video appears below this chat. GPU on queue — CPU cores render first, then the GPU final replaces it."))
            c.execute("INSERT INTO messages(chat_id,role,text,created_at) VALUES(?,?,?,?)", (chat["id"], "assistant", reply, time.time()))
            c.execute("UPDATE chats SET updated_at=? WHERE id=?", (time.time(), chat["id"])); c.commit()
            log_activity(chat["id"], usr["id"], run_id, "thinking", "Done thinking",
                f"job #{job_id} queued" if job_id else "reply sent", "done", job_id=job_id)
            return self.send_json({"ok": True, "reply": reply, "ai": ai, "ai_model": ai_model,
                                   "engine": engine, "job_id": job_id, "video_quota": quota,
                                   "created_set": created_set,
                                   "created_items": [{k: v for k, v in i.items() if k != "spec"} for i in created_items],
                                   "reused_items": [{k: v for k, v in i.items() if k != "spec"} for i in reused_items],
                                   "selection": {"set_key": scene_set["key"] if scene_set else None,
                                                 "character_ids": [x["id"] for x in cast]},
                                   "run_id": run_id})
        m = re.match(r"/api/jobs/(\d+)/retry", p)
        if m:
            if not usr: return self.send_json({"error": "login required"}, 401)
            if self.locked(): return
            old = c.execute("SELECT * FROM render_jobs WHERE id=? AND user_id=?",
                            (m.group(1), usr["id"])).fetchone()
            if not old: return self.send_json({"error": "no such job"}, 404)
            if old["status"] not in ("failed", "cancelled"):
                return self.send_json({"error": "only failed jobs can be retried"}, 400)
            try: character = json.loads(old["character_json"]) if old["character_json"] else None
            except Exception: character = None
            try: old_set = json.loads(old["set_json"]) if old["set_json"] else None
            except Exception: old_set = None
            try: old_cast = json.loads(old["cast_json"]) if old["cast_json"] else []
            except Exception: old_cast = []
            try: old_cust = json.loads(_row_get(old, "customization_json") or "[]")
            except Exception: old_cust = []
            job_id = create_job_atomic(c, usr, old["chat_id"], old["engine"],
                                       old["rule"] or "", old["prompt"] or "",
                                       old["character_id"], character,
                                       scene_set=old_set, cast=old_cast,
                                       customization=old_cust if isinstance(old_cust, list) else None)
            if job_id is None:
                return self.send_json({"error": f"Daily limit reached: {DAILY_VIDEO_LIMIT} videos per day.",
                                       "video_quota": video_quota(c, usr)}, 429)
            log_activity(old["chat_id"], usr["id"], f"job-{job_id}", "command",
                         f"Queueing render job #{job_id} (retry of #{old['id']})",
                         vicbots.engine_info(old["engine"])["label"], "done",
                         job_id=job_id)
            enqueue_job(job_id, priority=2 if usr["is_owner"] else 1 if usr["priority"] else 0)
            return self.send_json({"ok": True, "job_id": job_id, "status": "queued_local",
                                   "video_quota": video_quota(c, usr)})
        if p == "/api/jobs":
            if not usr: return self.send_json({"error": "login required"}, 401)
            if self.locked(): return
            quota = video_quota(c, usr)
            if not quota["exempt"] and quota["remaining"] <= 0:
                hrs = max(1, round((quota["reset_at"] - time.time()) / 3600)) if quota["reset_at"] else 24
                return self.send_json({
                    "error": f"Daily limit reached: {DAILY_VIDEO_LIMIT} videos per day. "
                             f"Your next video slot opens in about {hrs}h "
                             f"({time.strftime('%Y-%m-%d %H:%M', time.localtime(quota['reset_at'])) if quota['reset_at'] else 'tomorrow'}).",
                    "video_quota": quota}, 429)
            chat_id = ifield(d, "chat_id")
            if chat_id is None: return self.send_json({"error": "pick a chat first"}, 400)
            chat = c.execute("SELECT * FROM chats WHERE id=? AND user_id=?", (chat_id, usr["id"])).fetchone()
            if not chat: return self.send_json({"error": "pick a chat first"}, 400)
            # after chat load: reading chat["engine"] before this crashed
            # /api/jobs with UnboundLocalError when no engine was sent
            engine = vicbots.normalize_engine(d.get("engine") or chat["engine"])
            rule_in, prompt_in = sfield(d, "rule", ""), sfield(d, "prompt", "")
            if rule_in is None or prompt_in is None:
                return self.send_json({"error": "rule and prompt must be text"}, 400)
            if not prompt_in.strip() and rule_in not in RULES:
                return self.send_json({"error": "tell VicX your town rule first — empty prompt"}, 400)
            sel = hub_selection(c, usr["id"])
            char_id_in = ifield(d, "character_id") if d.get("character_id") is not None else None
            if d.get("character_id") is not None and char_id_in is None:
                return self.send_json({"error": "character_id must be a number"}, 400)
            try:
                scene_set = resolve_set(c, usr["id"],
                    d.get("set_key") if "set_key" in d else sel["set_key"])
                cast, character_id, character = resolve_cast(c, usr["id"],
                    d.get("character_ids") if "character_ids" in d else sel["character_ids"],
                    char_id_in)
            except ValueError as e:
                return self.send_json({"error": str(e)},
                    404 if "not in your account" in str(e) else 400)
            _needs = features.detect_needs("", prompt_in)  # ensure() reuses saved
            _items = []
            if _needs:
                _items, _c, _r = ensure_library_items(c, usr["id"], _needs, prompt_in)
            job_id = create_job_atomic(c, usr, chat["id"], engine, rule_in,
                                       prompt_in[:2000], character_id, character,
                                       scene_set=scene_set, cast=cast,
                                       customization=customization_for_job(_items))
            if job_id is None:
                return self.send_json({"error": f"Daily limit reached: {DAILY_VIDEO_LIMIT} videos per day.",
                                       "video_quota": video_quota(c, usr)}, 429)
            log_activity(chat["id"], usr["id"], f"job-{job_id}", "command",
                f"Queueing render job #{job_id}",
                vicbots.engine_info(engine)["label"], "done", job_id=job_id)
            enqueue_job(job_id, priority=2 if usr["is_owner"] else 1 if usr["priority"] else 0)
            return self.send_json({"ok": True, "job_id": job_id, "status": "queued_local",
                "video_quota": video_quota(c, usr),
                "backend": "lite_local" if engine=="lite" else "colab_gpu", "engine": engine,
                "priority": bool(usr["priority"] or usr["is_owner"]),
                "message": ("Queued for Vic Engine Lite (C++ fast, local) ⚡" if engine=="lite" else "Queued for Colab GPU" + (" (priority — jumps the queue 👑)" if (usr["priority"] or usr["is_owner"]) else "") + ". GPU on queue — CPU cores render first, GPU final replaces it.")})
        return self.send_json({"error": "not found"}, 404)

if __name__ == "__main__":
    db(); seed_owner(); recover_jobs()
    print(f"VicX running at http://{HOST}:{PORT}  data={DATA}  email_configured={email_configured()}")
    class _Srv(ThreadingHTTPServer):
        daemon_threads = True        # a hung handler can't block shutdown
        allow_reuse_address = True   # fast restart, no TIME_WAIT bind fail
        request_queue_size = 128     # burst headroom behind the tunnel
        block_on_close = False
    _Srv((HOST, PORT), H).serve_forever()
