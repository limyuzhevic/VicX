#!/usr/bin/env python3
"""Colab GPU render wiring for VicX.

There is no Colab API/connector: Muse operates Colab in the browser.
For each render job this module generates a ready-to-run notebook
(data/jobs/<id>/vicx-job-<id>.ipynb) plus the same code as a .py script.
Muse's operator loop (tools/check_colab_jobs.py) opens Colab, uploads/runs
the notebook on a T4 GPU runtime, retrieves out.mp4, and completes the job
with tools/complete_colab_job.py. If the GPU is full/unavailable, the
operator marks it (tools/mark_colab_gpu_full.py) or the wait times out and
the app falls back to CPU-cores rendering, telling the user
"GPU on queue — using CPU cores".

Proven 2026-12-15 on free Colab T4 (limyuzhevic@gmail.com): Vic Engine
Cycles GPU preview ~1.4 s/frame, full demo 9.4 min, out.mp4 downloaded.
"""
import json
from pathlib import Path

import vicbots

GPU_QUEUE_MESSAGE = "GPU on queue — using CPU cores"


def _vic_code(job_id, title, script, prompt):
    return f'''
# VicX job {job_id} — Vic Engine on Colab GPU (Cycles, GPU-only)
import json, os, subprocess, sys
def run(cmd, **kw):
    print("+", " ".join(map(str, cmd)), flush=True)
    subprocess.run(cmd, check=True, **kw)
gpu = subprocess.run(["nvidia-smi", "-L"], capture_output=True, text=True)
print(gpu.stdout or gpu.stderr)
if "GPU" not in (gpu.stdout or ""):
    print("VICX_GPU_FULL no GPU on this runtime — operator: mark gpu_full, job falls back to CPU cores")
    raise SystemExit("no GPU")
vicbot("RenderBot", "installing Vic Engine",
       "clone + fetch assets + Blender + pip deps (before any render)")
os.chdir("/content")
if not os.path.exists("Vic-engine"):
    run(["git", "clone", "--depth", "1", "https://github.com/limyuzhevic/Vic-engine"])
else:
    run(["git", "-C", "Vic-engine", "pull", "--ff-only"])
os.chdir("/content/Vic-engine")
# Blender + pip deps + settings FIRST: setup_check.py --fetch-assets exits 1
# if anything is missing (even when assets fetched OK), so it must run last.
if not os.path.exists("/content/blender-5.3.1-linux-x64/blender"):
    run(["bash", "-lc", "curl -fsSL -o /content/blender.tar.xz https://download.blender.org/release/Blender5.3/blender-5.3.1-linux-x64.tar.xz && tar -xf /content/blender.tar.xz -C /content"])
run([sys.executable, "-m", "pip", "install", "-q", "-r", "requirements.txt"])
json.dump({{"blender": "/content/blender-5.3.1-linux-x64/blender", "renderer": "cycles-gpu"}},
          open("settings.json", "w"), indent=2)
run([sys.executable, "setup_check.py", "--fetch-assets"])
assert os.path.exists("/content/blender-5.3.1-linux-x64/blender"), "Blender install failed"
assert os.path.exists("make_video.py"), "Vic Engine install incomplete"
vicbot("RenderBot", "install verified",
       "VICBOT_INSTALL_DONE engine=vic blender+assets+deps ok")
name = "vicx_job_{job_id}"
script = {script!r}
vicbot("ScriptBot", "script ready", f"{{len(script.split())}} words: {title!r}")
run([sys.executable, "make_video.py", "new", name, "--text", script])
vicbot("KokoroBot", "voice", "verify Kokoro + generate narration (af_heart)")
run([sys.executable, "setup_check.py", "--kokoro"])
run([sys.executable, "make_video.py", "voice", name, "--target", "15"])
vicbot("RenderBot", "rendering", "Cycles GPU preview")
run([sys.executable, "-u", "make_video.py", "preview", name, "--renderer", "cycles-gpu"])
out = f"/content/Vic-engine/bounce/clips/{{name}}/out.mp4"
vicbot("CheckBot", "verifying video", out)
assert os.path.exists(out), "out.mp4 missing after render"
assert os.path.getsize(out) > 10000, "out.mp4 too small"
size = os.path.getsize(out)
dur = None
try:
    dur = float(subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "csv=p=0", out], text=True).strip())
except Exception as e:
    print("ffprobe failed:", e)
print("VICX_JOB_DONE " + json.dumps({{"job_id": {job_id}, "engine": "vic",
      "title": {title!r}, "out": out, "size_bytes": size, "duration_sec": dur}}))
try:
    from google.colab import files
    files.download(out)
except Exception as e:
    print("files.download unavailable (retrieve via Drive/browser):", e)
'''


def _light_code(job_id, title, script, prompt):
    return f'''
# VicX job {job_id} — Vic Engine Light on Colab GPU runtime
import glob, json, os, subprocess, sys
def run(cmd, **kw):
    print("+", " ".join(map(str, cmd)), flush=True)
    subprocess.run(cmd, check=True, **kw)
gpu = subprocess.run(["nvidia-smi", "-L"], capture_output=True, text=True)
print(gpu.stdout or gpu.stderr)
if "GPU" not in (gpu.stdout or ""):
    print("VICX_GPU_FULL no GPU on this runtime — operator: mark gpu_full, job falls back to CPU cores")
    raise SystemExit("no GPU")
vicbot("RenderBot", "installing Vic Engine Light",
       "clone + fetch assets + npm deps + Chrome (before any render)")
os.chdir("/content")
if not os.path.exists("Vic-engine-light"):
    run(["git", "clone", "--depth", "1", "https://github.com/limyuzhevic/Vic-engine-light"])
else:
    run(["git", "-C", "Vic-engine-light", "pull", "--ff-only"])
os.chdir("/content/Vic-engine-light/template")
run(["node", "setup.mjs", "--fetch-assets"])
run(["npm", "install", "--no-audit", "--no-fund"])
run(["npx", "puppeteer", "browsers", "install", "chrome"])
assert os.path.isdir("node_modules"), "npm install failed"
assert os.path.exists("render.mjs"), "Light install incomplete"
vicbot("RenderBot", "install verified",
       "VICBOT_INSTALL_DONE engine=light assets+deps+chrome ok")
script = {script!r}
vicbot("ScriptBot", "script ready", f"{{len(script.split())}} words: {title!r}")
open("/content/vicx_story.txt", "w").write(script + "\\n")
vicbot("KokoroBot", "voice", "voice handled inside Light renderer")
run(["node", "sets.mjs", "check"])
vicbot("RenderBot", "rendering", "Light render.mjs video")
run(["node", "render.mjs", "video"])
mp4s = sorted(glob.glob("/content/Vic-engine-light/template/**/*.mp4", recursive=True),
              key=os.path.getmtime)
vicbot("CheckBot", "verifying video", f"{{len(mp4s)}} mp4 candidate(s)")
assert mp4s, "no mp4 produced by Light render"
assert os.path.getsize(mp4s[-1]) > 10000, "Light mp4 too small"
out = mp4s[-1]
size = os.path.getsize(out)
print("VICX_JOB_DONE " + json.dumps({{"job_id": {job_id}, "engine": "light",
      "title": {title!r}, "out": out, "size_bytes": size}}))
try:
    from google.colab import files
    files.download(out)
except Exception as e:
    print("files.download unavailable (retrieve via Drive/browser):", e)
'''


def build_notebook(job_id, engine, title, script, prompt, jdir, character=None, scene_set=None, cast=None):
    """Write vicx-job-<id>.ipynb + .py into jdir; return notebook Path."""
    jdir = Path(jdir); jdir.mkdir(parents=True, exist_ok=True)
    code = vicbots.notebook_header(engine) + (
        _vic_code(job_id, title, script, prompt) if engine == "vic"
        else _light_code(job_id, title, script, prompt))
    if character:
        # Write the imported character into the cloned engine as a real
        # set (Vic: sets/<name>.json; Light: template/sets/<name>.json
        # converted to Light look format) so the cast can use it, and
        # reference it as available cast in the script (done by app.py).
        slug = "".join(ch if ch.isalnum() or ch == "_" else "_"
                       for ch in str(character.get("name") or "imported")).strip("_") or "imported"
        bc = character.get("body_colors") or {}
        light_set = {"name": slug, "body": "normal", "face": "happy",
                     "hair": {"style": "none"},
                     "skin": bc.get("head") or "#f5d0a9",
                     "top": {"kind": "plain", "color": bc.get("torso") or "#38bdf8"},
                     "pants": {"kind": "plain", "color": bc.get("left_leg") or "#334155"},
                     "scale": character.get("height") or 1.0, "wear": [],
                     "why": character.get("description") or f"imported Roblox character {slug}"}
        header = (
            f"# Imported Roblox character (Vic Engine set format): {slug}\n"
            f"VICX_CHARACTER_SET = {character!r}\n"
            f"VICX_CHARACTER_SLUG = {slug!r}\n"
            f"VICX_LIGHT_SET = {light_set!r}\n"
            "import json as _json, os as _os, subprocess as _sp\n"
            "open('/content/vicx_character.json','w').write(_json.dumps(VICX_CHARACTER_SET, indent=2))\n"
            "def _vicx_install_character():\n"
            "    for _dir, _data in (('/content/Vic-engine/sets', VICX_CHARACTER_SET),\n"
            "                        ('/content/Vic-engine-light/template/sets', VICX_LIGHT_SET)):\n"
            "        if _os.path.isdir(_dir):\n"
            "            _path = _os.path.join(_dir, VICX_CHARACTER_SLUG + '.json')\n"
            "            open(_path, 'w').write(_json.dumps(_data, indent=2))\n"
            "            print('VICX_CHARACTER_SET_INSTALLED', _path)\n"
            "    print('VICX_CHARACTER available cast:', VICX_CHARACTER_SLUG,\n"
            "          len(VICX_CHARACTER_SET.get('accessories', [])), 'accessories')\n"
        )
        # install right after the engine clone / cd, before rendering
        marker_vic = 'os.chdir("/content/Vic-engine")\n'
        marker_light = 'os.chdir("/content/Vic-engine-light/template")\n'
        if marker_vic in code:
            code = header + code.replace(marker_vic, marker_vic + "_vicx_install_character()\n", 1)
        elif marker_light in code:
            code = header + code.replace(marker_light, marker_light + "_vicx_install_character()\n", 1)
        else:
            code = header + "_vicx_install_character()\n" + code
    if scene_set or cast:
        hub_header = (
            f"# Hub selection: set + cast for this render\n"
            f"VICX_SCENE_SET = {scene_set!r}\n"
            f"VICX_CAST = {[{'username': x.get('username'), 'set': x.get('set')} for x in (cast or []) if isinstance(x, dict)]!r}\n"
            "import json as _hjson\n"
            "open('/content/vicx_scene_set.json','w').write(_hjson.dumps(VICX_SCENE_SET, indent=2))\n"
            "open('/content/vicx_cast.json','w').write(_hjson.dumps(VICX_CAST, indent=2))\n"
            "print('VICX_HUB set:', (VICX_SCENE_SET or {}).get('name'), '| cast:', [c['username'] for c in VICX_CAST])\n"
            "if VICX_SCENE_SET: print('VICX_HUB props:', ', '.join(VICX_SCENE_SET.get('props') or []), '| layout:', VICX_SCENE_SET.get('layout'))\n"
        )
        code = hub_header + code
    (jdir / f"vicx-job-{job_id}.py").write_text(code)
    nb = {
        "nbformat": 4, "nbformat_minor": 0,
        "metadata": {
            "accelerator": "GPU",
            "colab": {"name": f"vicx-job-{job_id}.ipynb", "provenance": []},
            "kernelspec": {"name": "python3", "display_name": "Python 3"},
            "language_info": {"name": "python"},
        },
        "cells": [
            {"cell_type": "markdown", "metadata": {}, "source": [
                f"# VicX job {job_id} — {title}\n",
                f"Engine: **{'Vic Engine (Cycles GPU)' if engine == 'vic' else 'Vic Engine Light'}**. "
                "Runtime must be **GPU (T4)**. Run all cells. "
                "VicBots: 🤖 VicBot-Main plan → 📝 ScriptBot → 🎙️ KokoroBot voice → "
                "🎬 RenderBot installs the engine first, then renders → ✅ CheckBot verifies. "
                "On success it prints `VICX_JOB_DONE {...}` and downloads `out.mp4`. "
                "If no GPU: it prints `VICX_GPU_FULL` — operator marks the job gpu_full "
                "and VicX falls back to CPU cores (\"GPU on queue — using CPU cores\")."]},
            {"cell_type": "code", "metadata": {}, "execution_count": None,
             "outputs": [], "source": code.splitlines(keepends=True)},
        ],
    }
    path = jdir / f"vicx-job-{job_id}.ipynb"
    path.write_text(json.dumps(nb, indent=1))
    return path
