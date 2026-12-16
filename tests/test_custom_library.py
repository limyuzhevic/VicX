#!/usr/bin/env python3
"""Customization library: AI/script needs -> create + save per-account ->
reuse next time (never recreate) -> Hub lists -> job + notebook install."""
import http.cookiejar, json, os, sqlite3, subprocess, sys, tempfile, time
import urllib.request, urllib.error
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["VICX_AI"] = "0"  # deterministic fallback builder, no Kilo call
import features, colab_render

# --- unit: protocol parsing ---
clean, action = features.parse_vicx_action(
    'Script ready!\n```vicx-needs\n[{"kind":"creature","name":"Baby Dragon",'
    '"description":"small green dragon"}]\n```')
assert clean == "Script ready!" and action["action"] == "needs", (clean, action)
assert action["needs"][0]["slug"] == "baby_dragon"
clean, action = features.parse_vicx_action(
    'Rendering!\n```vicx-action\n{"action":"make_video","title":"Dragon Day",'
    '"script":"In this town a dragon lands in the square. Milo feeds it '
    'pancakes. The Mayor rides it to school. Everyone cheers loudly today.",'
    '"engine":"vic","needs":[{"kind":"creature","name":"Dragon"}]}\n```')
assert action["needs"][0]["kind"] == "creature", action
assert "vicx" not in clean
print("needs protocol OK")

# --- unit: detection (missing only, ordinary town stuff ignored) ---
needs = features.detect_needs(
    "Dragon Day",
    "In this town a dragon guards a treasure chest in a cave. "
    "The Mayor and Teacher walk to school in the town square.")
kinds = {(n["kind"], n["slug"]) for n in needs}
assert ("creature", "dragon") in kinds and ("prop", "treasure_chest") in kinds, needs
assert ("set", "dragon_cave") in kinds, needs
assert not any(n["slug"] in ("mayor", "teacher", "school") for n in needs)
needs2 = features.detect_needs("Dragon Day", "A dragon lands.", existing=["Dragon"])
assert needs2 == [], needs2
print("detection OK:", sorted(kinds))

# --- unit: specs schema-valid (engine validator when present) ---
for kind, name in [("creature", "Dragon"), ("set", "Dragon Cave"),
                   ("character", "Wizard"), ("prop", "Treasure Chest")]:
    spec, source = features.generate_customization(kind, name, "test")
    assert source == "fallback" and len(spec["parts"]) >= 5, spec
    eng = Path.home() / "workspace/vic-engine"
    if (eng / "customization/validate.py").exists():
        sys.path.insert(0, str(eng))
        from customization.validate import validate
        assert validate(spec) == [], (kind, validate(spec))
print("specs valid OK")

# --- unit: notebook installs saved customization ---
tmp_nb = tempfile.mkdtemp(prefix="vicx-nb-")
spec = features.fallback_custom_spec("creature", "Dragon")
nb = colab_render.build_notebook(
    7, "vic", "Dragon Day", "In this town a dragon lands.", "x", tmp_nb,
    customization=[{"kind": "creature", "name": "Dragon", "slug": "dragon",
                    "spec": spec}])
code = Path(str(nb).replace(".ipynb", ".py")).read_text()
compile(code, "notebook", "exec")
assert "VICX_CUSTOMIZATION_INSTALLED" in code
assert "customization/library/" in code
assert code.index("_vicx_install_customization()\nvicbot") > code.index("fetch-assets")
print("notebook install OK")

# --- server: create/save/reuse/Hub/job ---
tmp = tempfile.mkdtemp(prefix="vicx-library-")
env = {**os.environ, "VICX_DATA_DIR": tmp, "VICX_PORT": "8879",
       "VICX_AI": "0", "VICX_KAGGLE_RENDER": "0", "VICX_COLAB_RENDER": "0",
       "VICX_SEED_OWNER_PASSWORD": "owner-test-pw-123"}
proc = subprocess.Popen([sys.executable, str(ROOT / "app.py")], env=env,
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
def opener():
    cj = http.cookiejar.CookieJar()
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
def call(op, path, data=None):
    req = urllib.request.Request("http://127.0.0.1:8879" + path,
        data=json.dumps(data).encode() if data is not None else None,
        headers={"Content-Type": "application/json", "X-VicX-Client": "1"})
    try:
        with op.open(req, timeout=90) as r: return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e: return e.code, json.loads(e.read())
try:
    vic, anon = opener(), opener()
    for _ in range(60):
        try:
            s, d = call(anon, "/api/health"); assert d["ok"]; break
        except Exception: time.sleep(0.2)
    s, d = call(anon, "/api/library/ai", {"kind": "creature", "prompt": "dragon"})
    assert s == 401, (s, d)
    s, d = call(vic, "/api/login", {"identifier": "vic", "password": "owner-test-pw-123"})
    assert s == 200, d

    # direct create, then reuse (same id, use_count bumps, no recreate)
    s, d1 = call(vic, "/api/library/ai", {"kind": "creature", "prompt": "baby dragon"})
    assert s == 200 and d1["created"] and d1["item"]["slug"] == "baby_dragon", d1
    assert "spec" not in d1["item"] and d1["item"]["parts"] >= 5
    s, d2 = call(vic, "/api/library/ai", {"kind": "creature", "prompt": "baby dragon"})
    assert s == 200 and not d2["created"] and d2["item"]["id"] == d1["item"]["id"], d2
    assert d2["item"]["use_count"] == 2, d2
    print("create + reuse OK")

    # chat direct intent
    s, d = call(vic, "/api/chats", {"title": "Library test"})
    chat_id = d["chat_id"]
    s, d = call(vic, f"/api/chats/{chat_id}/message",
                {"text": "make a treasure chest prop"})
    assert s == 200 and d["created_items"] and \
        d["created_items"][0]["slug"] == "treasure_chest", d
    assert "saved" in d["reply"].lower(), d["reply"]
    s, d = call(vic, f"/api/chats/{chat_id}/message",
                {"text": "make a treasure chest prop"})
    assert s == 200 and not d["created_items"] and "reusing" in d["reply"].lower(), d
    print("chat create/reuse OK")

    # job whose prompt needs missing stuff: dragon + dragon cave created,
    # treasure chest reused; customization attached to the job
    s, d = call(vic, "/api/jobs", {"chat_id": chat_id,
                "prompt": "a dragon guards a treasure chest in a dragon cave"})
    assert s == 200 and d["job_id"], d
    job_id = d["job_id"]
    s, hub = call(vic, "/api/hub")
    assert s == 200, hub
    assert any(x["slug"] == "dragon" for x in hub["creatures"]), hub["creatures"]
    assert any(x["slug"] == "baby_dragon" for x in hub["creatures"])
    assert any(x["slug"] == "treasure_chest" for x in hub["props"]), hub["props"]
    assert any(x["name"] == "Dragon Cave" and x.get("has_spec")
               for x in hub["sets"]), [x["name"] for x in hub["sets"]]
    assert "Dragon" in hub["library"]["creature"]
    vid = [v for v in hub["videos"] if v["id"] == job_id][0]
    cust_names = {x["name"] for x in vid["customization"]}
    assert {"Dragon", "Treasure Chest", "Dragon Cave"} <= cust_names, vid
    assert "customization_json" not in vid  # specs never leak to clients
    print("hub + job customization OK:", sorted(cust_names))

    # second identical job reuses everything: no new rows
    db = sqlite3.connect(Path(tmp) / "vicx.db")
    before = {t: db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
              for t in ("custom_creatures", "custom_props", "custom_sets")}
    s, d = call(vic, "/api/jobs", {"chat_id": chat_id,
                "prompt": "a dragon guards a treasure chest in a dragon cave"})
    assert s == 200, d
    after = {t: db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
             for t in before}
    assert before == after, (before, after)
    uses = db.execute("SELECT use_count FROM custom_creatures WHERE slug='dragon'").fetchone()[0]
    assert uses >= 2, uses
    print("second job reuses, no recreate OK", before, "dragon uses", uses)

    # delete + foreign/unknown delete
    cid = [x for x in hub["creatures"] if x["slug"] == "baby_dragon"][0]["id"]
    s, d = call(vic, f"/api/library/creature/{cid}/delete", {})
    assert s == 200, d
    s, d = call(vic, f"/api/library/creature/{cid}/delete", {})
    assert s == 404, (s, d)
    s, hub = call(vic, "/api/hub")
    assert not any(x["slug"] == "baby_dragon" for x in hub["creatures"])
    print("delete OK")
    print("ALL CUSTOM LIBRARY TESTS PASSED")
finally:
    proc.terminate()
    try: proc.wait(timeout=10)
    except Exception: proc.kill()
