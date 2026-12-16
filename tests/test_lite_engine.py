#!/usr/bin/env python3
"""VicX two engines: vic (Blender) + lite (C++ fast local)."""
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import app, features, vicbots

engs = app.engines()
assert [e["id"] for e in engs] == ["vic", "lite"], engs
assert "Blender" in engs[0]["name"] and "Lite" in engs[1]["name"]

row = {"id": 1, "engine": "lite", "status": "done", "video_path": None,
       "interim_video_path": None, "gpu_final_path": None, "cast_json": "[]",
       "output_path": None, "colab_notebook_path": None, "log": "",
       "character_json": None, "set_json": None, "kaggle_slug": None,
       "kaggle_status": None, "user_id": 1}
assert app.job_public(row)["engine"] == "lite"
row["engine"] = "light"
assert app.job_public(row)["engine"] == "lite"  # legacy -> Lite

script = " ".join(["word"] * 20)
for eng, want in (("lite", "lite"), ("vic", "vic"), ("light", "lite")):
    reply, action = features.parse_vicx_action(
        'ok\n```vicx-action\n{"action":"make_video","title":"T","script":"'
        + script + '","engine":"' + eng + '"}\n```')
    assert action and action["engine"] == want, (eng, action)

assert vicbots.engine_info("lite")["key"] == "lite"
assert vicbots.engine_info("vic")["key"] == "vic"
assert list(vicbots.ENGINES) == ["vic", "lite"]
assert "Lite" in vicbots.plan_text("lite")
assert "cmake" in " ".join(vicbots.ENGINES["lite"]["install_steps"]).lower()

doc = app.lite_script_json(
    "Banana Jump",
    "In this town, saying banana makes everyone jump. Milo says banana at school. "
    "Mayor falls down. Mia waves and dances.",
    scene_set={"name": "School"})
assert doc["template"] == "school" and doc["fullscreen"] is True
assert doc["captions"]["style"] == "vic"
assert doc["captions"]["words_per_chunk"] == 3  # directing playbook: 1-3 words
for eng in (" lite ", "vic-lite"):
    reply, action = features.parse_vicx_action(
        'ok\n```vicx-action\n{"action":"make_video","title":"T","script":"'
        + script + '","engine":"' + eng + '"}\n```')
    assert action and action["engine"] == "lite", (eng, action)
assert doc["rule"]["trigger_word"] == "banana"
assert set(doc["cast"]) & {"milo", "mayor", "mia"}
assert all(l["speaker"] in doc["cast"] for l in doc["lines"])

for rel in ("public/index.html", "deploy-vercel/index.html"):
    html = (ROOT / rel).read_text()
    assert "maker-mode" in html and "Lite" in html and "Vic Engine Lite" in html, rel
    assert "Blender" in html and "engineOf" in html and "modeOptions" in html, rel
skill = (ROOT / "ai_skill.md").read_text()
assert "Vic Engine Lite" in skill and '"lite"' in skill and "cmake" in skill.lower()
print("ALL LITE ENGINE TESTS PASSED")
