#!/usr/bin/env python3
"""VicX is Vic Engine (Blender, Cycles GPU) only: no Light in UI/API/
jobs/notebooks; legacy 'light' values are forced to 'vic'."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import app, features, kaggle_render, vicbots

# API engines list: exactly one, Vic Engine Blender
engs = app.engines()
assert [e["id"] for e in engs] == ["vic"], engs
assert "Blender" in engs[0]["name"], engs

# legacy job rows display as vic
row = {"id": 1, "engine": "light", "status": "done", "video_path": None,
       "interim_video_path": None, "gpu_final_path": None, "cast_json": "[]",
       "output_path": None, "colab_notebook_path": None, "log": "",
       "character_json": None, "set_json": None, "kaggle_slug": None,
       "kaggle_status": None, "user_id": 1}
assert app.job_public(row)["engine"] == "vic"

# AI action with engine light -> vic
script = " ".join(["word"] * 20)
reply, action = features.parse_vicx_action(
    'ok\n```vicx-action\n{"action":"make_video","title":"T","script":"'
    + script + '","engine":"light"}\n```')
assert action and action["engine"] == "vic", action

# Kaggle script: Blender only, no Light repo
ks = kaggle_render.build_engine_script("light", "T", script, "p")
assert "Vic-engine-light" not in ks and "Vic-engine.git" in ks
assert '"engine": "vic"' in ks

# VicBots: light normalises to Vic Engine
assert vicbots.engine_info("light")["key"] == "vic"
assert list(vicbots.ENGINES) == ["vic"]

# UI + skill: no picker, no Light engine
for rel in ("public/index.html", "deploy-vercel/index.html"):
    html = (ROOT / rel).read_text()
    assert "engineswitch" not in html and ">Light<" not in html, rel
    assert "setEngine" not in html and "Vic Engine Light" not in html, rel
skill = (ROOT / "ai_skill.md").read_text()
assert "Vic Engine Light" not in skill and 'always `"vic"`' in skill

print("ALL NO-LIGHT TESTS PASSED")
