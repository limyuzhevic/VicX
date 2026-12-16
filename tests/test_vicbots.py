#!/usr/bin/env python3
"""VicBots pipeline: named bots, engine detection, install-first
notebook order (clone+fetch assets+deps verified before render),
bot activity logging, app integration markers."""
import json, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import vicbots, colab_render

# bot roster exact
names = [n for _, n, _ in vicbots.BOTS]
assert names == ["🤖 VicBot-Main", "📝 ScriptBot", "🎙️ KokoroBot",
                 "🎬 RenderBot", "✅ CheckBot"], names
# engine detection
assert vicbots.engine_info("vic")["name"] == "Vic Engine"
assert vicbots.engine_info("light")["name"] == "Vic Engine"  # Light removed
assert vicbots.engine_info("LIGHT")["key"] == "vic"
assert vicbots.engine_info(None)["key"] == "vic"
assert vicbots.engine_info("bogus")["key"] == "vic"
plan = vicbots.plan_text("light", "Cats Fly")
assert "Vic Engine (Blender, Cycles GPU)" in plan and "RenderBot installs" in plan, plan
assert "Light" not in plan, plan
print("bot roster + Vic-Engine-only OK")

# bot_log writes Thinking/Ran-shaped activity rows
rows = []
def fake_log(chat_id, user_id, run_id, kind, title, detail, status, job_id=None):
    rows.append(dict(chat_id=chat_id, run_id=run_id, kind=kind,
                     title=title, detail=detail, status=status,
                     job_id=job_id))
job = {"id": 7, "chat_id": 3, "user_id": 2}
for key, step in [("main", "plan"), ("script", "script ready"),
                  ("kokoro", "voice"), ("render", "installing"),
                  ("check", "video verified")]:
    vicbots.bot_log(fake_log, job, key, step, "detail", "done")
titles = [r["title"] for r in rows]
assert titles[0].startswith("🤖 VicBot-Main: plan"), titles
assert titles[3].startswith("🎬 RenderBot:"), titles
assert all(r["run_id"] == "job-7" and r["job_id"] == 7 for r in rows)
print("bot activity logging OK:", titles)

# notebooks: install FIRST (clone+fetch+deps+verify), then script/voice/
# render/check, markers in order, code compiles; legacy "light" input
# must still produce a Vic Engine Blender notebook (Light removed)
for engine, repo, install_bits in [
    ("vic", "limyuzhevic/Vic-engine",
     ["git\", \"clone\"", "setup_check.py\", \"--fetch-assets\"",
      "blender-5.3.1", "pip\", \"install\"", "VICBOT_INSTALL_DONE engine=vic"]),
    ("light", "limyuzhevic/Vic-engine",
     ["git\", \"clone\"", "setup_check.py\", \"--fetch-assets\"",
      "blender-5.3.1", "pip\", \"install\"", "VICBOT_INSTALL_DONE engine=vic"]),
]:
    d = Path(tempfile.mkdtemp())
    nb_path = colab_render.build_notebook(
        42, engine, "Cats Fly", "In this town, cats fly every morning.",
        "cats fly", d)
    code = (d / "vicx-job-42.py").read_text()
    compile(code, "notebook", "exec")
    nb = json.loads(nb_path.read_text())
    md = "".join(nb["cells"][0]["source"])
    assert "VicBots" in md and "RenderBot installs" in md, md
    assert repo in code and "Vic-engine-light" not in code and "Light" not in code
    for bit in install_bits:
        assert bit in code, (engine, bit)
    order = [code.index(x) for x in [
        'vicbot("VicBot-Main", "plan"',
        'vicbot("RenderBot", "installing',
        "VICBOT_INSTALL_DONE",
        'vicbot("ScriptBot", "script ready"',
        'vicbot("KokoroBot", "voice"',
        'vicbot("RenderBot", "rendering"',
        'vicbot("CheckBot", "verifying video"',
        "VICX_JOB_DONE",
    ]]
    assert order == sorted(order), (engine, order)
    # render command only after install verified
    assert code.index("VICBOT_INSTALL_DONE") < code.index('"preview"')
    print(f"{engine} notebook: install-first VicBots order OK")

# app.py integration: every bot logs in run_job
app = (ROOT / "app.py").read_text()
for marker in ['vicbots.bot_log(log_activity, job, "main"',
               'vicbots.bot_log(log_activity, job, "script"',
               'vicbots.bot_log(log_activity, job, "kokoro"',
               'vicbots.bot_log(log_activity, job, "render"',
               'vicbots.bot_log(log_activity, job, "check"',
               "installing {_eng['name']} first",
               "import vicbots"]:
    assert marker in app, marker
complete = (ROOT / "tools/complete_colab_job.py").read_text()
assert "✅ CheckBot: video verified" in complete
assert "🎬 RenderBot: render done" in complete
skill = (ROOT / "ai_skill.md").read_text()
assert "VicBots pipeline" in skill and "KokoroBot" in skill
# Kilo skill must teach actually installing+using the real Vic Engine.
for marker in ["REAL Vic Engine install + use skill",
               "git clone --depth 1",
               "https://github.com/limyuzhevic/Vic-engine",
               "setup_check.py --fetch-assets",
               "cycles-gpu", "VICBOT_INSTALL_DONE", "VICX_PLAN",
               "baseplate", "setup_check.py --kokoro",
               "make_video.py voice", "--renderer cycles-gpu",
               "VICX_JOB_DONE", "Never placeholder rule"]:
    assert marker in skill, marker
print("app + complete-tool + ai_skill integration OK")
print("ALL VICBOTS TESTS PASSED")
