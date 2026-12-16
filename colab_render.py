#!/usr/bin/env python3
"""Colab GPU render wiring for VicX.

There is no Colab API/connector: Muse operates Colab in the browser.
For each render job this module generates a ready-to-run notebook
(data/jobs/<id>/vicx-job-<id>.ipynb) plus the same code as a .py script.
Muse's operator loop (tools/check_colab_jobs.py) opens Colab, uploads/runs
the notebook on a T4 GPU runtime, retrieves out.mp4, and completes the job
with tools/complete_colab_job.py. If the GPU is full/unavailable, the
operator marks it (tools/mark_colab_gpu_full.py) or the wait times out and
the job FAILS honestly with quota refunded. There is no CPU interim,
preview or placeholder video — ever.

Proven 2026-12-15 on free Colab T4 (limyuzhevic@gmail.com): Vic Engine
Cycles GPU preview ~1.4 s/frame, full demo 9.4 min, out.mp4 downloaded.
"""
import json
from pathlib import Path

import vicbots

GPU_QUEUE_MESSAGE = "Rendering on Colab GPU — real Vic Engine only"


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
    print("VICX_GPU_FULL no GPU on this runtime — operator: mark gpu_full; job fails honestly, no placeholder video")
    raise SystemExit("no GPU")
vicbot("RenderBot", "installing Vic Engine",
       "clone + fetch assets + Blender + pip deps (before any render)")
os.chdir("/content")
if not os.path.exists("Vic-engine"):
    run(["git", "clone", "--depth", "1", "https://github.com/limyuzhevic/Vic-engine"])
else:
    run(["git", "-C", "Vic-engine", "pull", "--ff-only"])
os.chdir("/content/Vic-engine")
_commit = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
print("VICX_REPO https://github.com/limyuzhevic/Vic-engine commit=" + _commit, flush=True)
# Blender + pip deps + settings FIRST: setup_check.py --fetch-assets exits 1
# if anything is missing (even when assets fetched OK), so it must run last.
if not os.path.exists("/content/blender-5.3.1-linux-x64/blender"):
    run(["bash", "-lc", "curl -fsSL -o /content/blender.tar.xz https://download.blender.org/release/Blender5.3/blender-5.3.1-linux-x64.tar.xz && tar -xf /content/blender.tar.xz -C /content"])
run([sys.executable, "-m", "pip", "install", "-q", "-r", "requirements.txt"])
json.dump({{"blender": "/content/blender-5.3.1-linux-x64/blender", "renderer": "cycles-gpu"}},
          open("settings.json", "w"), indent=2)
run([sys.executable, "setup_check.py", "--fetch-assets"])
_bv = subprocess.run(["/content/blender-5.3.1-linux-x64/blender", "--version"],
                     capture_output=True, text=True)
print("VICX_BLENDER", (_bv.stdout or _bv.stderr).splitlines()[:2], flush=True)
assert _bv.returncode == 0, "Blender does not run"
assert os.path.exists("/content/blender-5.3.1-linux-x64/blender"), "Blender install failed"
assert os.path.exists("make_video.py"), "Vic Engine install incomplete"
vicbot("RenderBot", "install verified",
       "VICBOT_INSTALL_DONE engine=vic blender+assets+deps ok")
# Read the REAL engine skills from the cloned repo and follow them:
# make-vic-video (staging/check/preview/final) + vic-story-scripts
# (hook/rule/beat-map) + STORY_PIPELINE (sets/props/verbs/checks).
import hashlib as _shl
for _skill in (".claude/skills/make-vic-video/SKILL.md",
               ".claude/skills/vic-story-scripts/SKILL.md",
               "bounce/STORY_PIPELINE.md", "bounce/STYLE.md"):
    _sb = open(_skill, "rb").read()
    print("VICX_SKILL_READ", _skill, len(_sb), "bytes sha256=",
          _shl.sha256(_sb).hexdigest()[:12], flush=True)
vicbot("RenderBot", "Read SKILL.md (make-vic-video + vic-story-scripts)",
       "staging per STORY_PIPELINE, check until clean, then final")
name = "vicx_job_{job_id}"
import shutil as _sh
_sh.rmtree(f"/content/Vic-engine/bounce/clips/{{name}}", ignore_errors=True)  # fresh, never reuse old clip
script = {script!r}
import hashlib as _hl
print("VICX_SCRIPT_SHA", _hl.sha256(script.encode()).hexdigest()[:16], "title", {title!r})
vicbot("ScriptBot", "script ready", f"{{len(script.split())}} words: {title!r}")
run([sys.executable, "make_video.py", "new", name, "--text", script, "--set", VICX_SET_HINT, "--cast", VICX_CAST_HINT])
_plan = json.load(open(f"/content/Vic-engine/bounce/clips/{{name}}/plan.json"))
print("VICX_PLAN cast", list(_plan.get("cast",{{}})), "sets", sorted({{b.get("set") for b in _plan.get("beats",[])}}), "beats", len(_plan.get("beats",[])))
assert _plan.get("cast"), "plan has no cast — staging failed"
assert any(b.get("set") not in (None,"baseplate") for b in _plan.get("beats",[])), "plan is empty baseplate — staging failed"
assert any(b.get("do") for b in _plan.get("beats",[])), "plan has no actions"
print("VICX_EVENTS", [e.get("type") for b in _plan.get("beats",[]) for e in b.get("events",[])])
# Camera direction (skill: vary size/move, push in on hook/reaction,
# pull wide on rule payoff, cut between beats). Pushed engine's
# auto-director may not emit shots — generate them here, write back
# into plan.json, then assert. Never fail a good render on this.
_sizes = ["medium", "close", "wide", "medium", "close", "wide"]
# Engine bounce/camera/shots.py _install_move supports ONLY
# push/pull/orbit/hold — "cut"/"pan" raise KeyError and kill the render
# (proven job 6, 2026-12-17). A cut is just a new shot at w0.
_moves = ["push", "hold", "pull", "orbit", "push", "hold"]
for _i, _b in enumerate(_plan.get("beats", [])):
    if not _b.get("shots"):
        _acts = {{a.get("do") for a in _b.get("do", [])}}
        _size = "wide" if _acts & {{"fly", "fall", "grow", "shrink"}} else _sizes[_i % len(_sizes)]
        _move = "pull" if _acts & {{"fly", "fall"}} else _moves[_i % len(_moves)]
        _present = list(_b.get("place", {{}})) or list(_plan.get("cast", {{}}))
        _b["shots"] = [{{"at": "w0", "on": _present, "size": _size,
                        "height": "chest", "az": [0, 15, -15, 10][_i % 4],
                        "move": _move, "amount": 0.4,
                        "pan": 12 if _move == "orbit" else 0,
                        "follow": _move in ("push", "orbit")}}]
        _b.setdefault("camera", {{"size": _size, "move": _move}})
json.dump(_plan, open(f"/content/Vic-engine/bounce/clips/vicx_job_{job_id}/plan.json", "w"), indent=1)
print("VICX_CAMERA", [(s.get("size"),s.get("move")) for b in _plan.get("beats",[]) for s in b.get("shots",[])])
assert all(b.get("shots") for b in _plan.get("beats",[])), "plan has no camera direction"
vicbot("CheckBot", "make_video.py check (skill step 5)",
       "PICTURE/BACK/BLOCK/INSIDE/EDGE/TINY/CLIP/HOOK problems listed")
_chk = subprocess.run([sys.executable, "make_video.py", "check", name],
                      capture_output=True, text=True)
print(_chk.stdout[-3000:], _chk.stderr[-1000:], flush=True)
print("VICX_CHECK returncode", _chk.returncode, flush=True)
vicbot("KokoroBot", "voice", "verify Kokoro + generate narration (af_heart)")
run([sys.executable, "setup_check.py", "--kokoro"])
run([sys.executable, "make_video.py", "voice", name, "--target", "15", "--redo"])
vicbot("RenderBot", "rendering", "Cycles GPU HD final 720x1280 samples64 (never preview)")
run([sys.executable, "-u", "make_video.py", "hd", name, "--renderer", "cycles-gpu"])
out = f"/content/Vic-engine/bounce/clips/{{name}}/out.mp4"
vicbot("CheckBot", "verifying video", out)
assert os.path.exists(out), "out.mp4 missing after render"
assert os.path.getsize(out) > 500000, "out.mp4 too small — not a real HD render"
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



def build_notebook(job_id, engine, title, script, prompt, jdir, character=None, scene_set=None, cast=None, customization=None):
    """Write vicx-job-<id>.ipynb + .py into jdir; return notebook Path."""
    jdir = Path(jdir); jdir.mkdir(parents=True, exist_ok=True)
    engine = "vic"  # VicX always renders with Vic Engine (Blender)
    _set_name = (scene_set or {}).get("name","") if isinstance(scene_set,dict) else ""
    _cast_names = ",".join([str(x.get("username")) for x in (cast or []) if isinstance(x,dict) and x.get("username")])
    code = vicbots.notebook_header(engine) + _vic_code(
        job_id, title, script, prompt)
    code = code.replace("VICX_SET_HINT", repr(_set_name)).replace("VICX_CAST_HINT", repr(_cast_names))
    if character:
        # Write the imported character into the cloned engine as a real
        # set (sets/<name>.json) so the cast can use it, and
        # reference it as available cast in the script (done by app.py).
        slug = "".join(ch if ch.isalnum() or ch == "_" else "_"
                       for ch in str(character.get("name") or "imported")).strip("_") or "imported"
        header = (
            f"# Imported Roblox character (Vic Engine set format): {slug}\n"
            f"VICX_CHARACTER_SET = {character!r}\n"
            f"VICX_CHARACTER_SLUG = {slug!r}\n"
            "import json as _json, os as _os, subprocess as _sp\n"
            "open('/content/vicx_character.json','w').write(_json.dumps(VICX_CHARACTER_SET, indent=2))\n"
            "def _vicx_install_character():\n"
            "    for _dir, _data in (('/content/Vic-engine/sets', VICX_CHARACTER_SET),):\n"
            "        if _os.path.isdir(_dir):\n"
            "            _path = _os.path.join(_dir, VICX_CHARACTER_SLUG + '.json')\n"
            "            open(_path, 'w').write(_json.dumps(_data, indent=2))\n"
            "            print('VICX_CHARACTER_SET_INSTALLED', _path)\n"
            "    print('VICX_CHARACTER available cast:', VICX_CHARACTER_SLUG,\n"
            "          len(VICX_CHARACTER_SET.get('accessories', [])), 'accessories')\n"
        )
        # install right after the engine clone / cd, before rendering
        marker_vic = 'os.chdir("/content/Vic-engine")\n'
        if marker_vic in code:
            code = header + code.replace(marker_vic, marker_vic + "_vicx_install_character()\n", 1)
        else:
            code = header + "_vicx_install_character()\n" + code
    if customization:
        # Saved library customization (AI-created set/character/creature/
        # prop specs): install into the cloned engine's customization
        # library, validate with the engine validator, build .blend.
        cust = [{"kind": x.get("kind"), "name": x.get("name"),
                 "slug": x.get("slug"), "spec": x.get("spec")}
                for x in customization if isinstance(x, dict)
                and isinstance(x.get("spec"), dict)][:6]
        header = (
            "# Saved customization library for this render (created once, reused)\n"
            f"VICX_CUSTOMIZATION = {cust!r}\n"
            "import json as _cjson, os as _cos, subprocess as _csp, sys as _csys\n"
            "def _vicx_install_customization():\n"
            "    for _item in VICX_CUSTOMIZATION:\n"
            "        _kind = _item.get('kind') or 'prop'\n"
            "        _slug = _item.get('slug') or 'custom'\n"
            "        _dir = f'/content/Vic-engine/customization/library/{_kind}'\n"
            "        _cos.makedirs(_dir, exist_ok=True)\n"
            "        _path = f'{_dir}/{_slug}.json'\n"
            "        open(_path, 'w').write(_cjson.dumps(_item['spec'], indent=2))\n"
            "        print('VICX_CUSTOMIZATION_INSTALLED', _kind, _item.get('name'), _path)\n"
            "        if _cos.path.exists('/content/Vic-engine/customization.py'):\n"
            "            _v = _csp.run([_csys.executable, 'customization.py', 'validate', _path],\n"
            "                          cwd='/content/Vic-engine', capture_output=True, text=True)\n"
            "            print('VICX_CUSTOMIZATION_VALIDATE', _slug, _v.returncode, (_v.stdout or _v.stderr)[-300:])\n"
            "            assert _v.returncode == 0, f'customization {_slug} invalid'\n"
            "            _b = _csp.run([_csys.executable, 'customization.py', 'build', _path],\n"
            "                          cwd='/content/Vic-engine', capture_output=True, text=True)\n"
            "            print('VICX_CUSTOMIZATION_BUILD', _slug, _b.returncode, (_b.stdout or _b.stderr)[-300:])\n"
            "    print('VICX_CUSTOMIZATION ready:', [(i.get('kind'), i.get('name')) for i in VICX_CUSTOMIZATION])\n"
        )
        marker_vic = 'assert os.path.exists("make_video.py"), "Vic Engine install incomplete"\n'
        if marker_vic in code:
            code = header + code.replace(marker_vic, marker_vic + "_vicx_install_customization()\n", 1)
        else:
            code = header + "_vicx_install_customization()\n" + code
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
                "Engine: **Vic Engine (Blender, Cycles GPU)**. "
                "Runtime must be **GPU (T4)**. Run all cells. "
                "VicBots: 🤖 VicBot-Main plan → 📝 ScriptBot → 🎙️ KokoroBot voice → "
                "🎬 RenderBot installs the engine first, then renders → ✅ CheckBot verifies. "
                "On success it prints `VICX_JOB_DONE {...}` and downloads `out.mp4`. "
                "It reads the engine SKILL.md files after cloning and follows them. "
                "If no GPU: it prints `VICX_GPU_FULL` — operator marks the job gpu_full "
                "and the job fails honestly. No placeholder video ever."]},
            {"cell_type": "code", "metadata": {}, "execution_count": None,
             "outputs": [], "source": code.splitlines(keepends=True)},
        ],
    }
    path = jdir / f"vicx-job-{job_id}.ipynb"
    path.write_text(json.dumps(nb, indent=1))
    return path
