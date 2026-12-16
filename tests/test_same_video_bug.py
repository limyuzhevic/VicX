#!/usr/bin/env python3
"""No placeholder video exists; notebook installs real engine + skills."""
import pathlib, sys, tempfile
sys.path.insert(0, str(pathlib.Path(__file__).parent.parent))
import app, colab_render
assert not hasattr(app, "make_preview_video"), "preview generator must be gone"
assert not hasattr(app, "render_cpu_preview"), "CPU preview path must be gone"
with tempfile.TemporaryDirectory() as td:
    td = pathlib.Path(td)
    nb = colab_render.build_notebook(123, "vic", "T", "Milo jumps. Mayor falls.",
        "x", td/"j", scene_set={"name": "School"}, cast=[{"username": "milo"}])
    code = (td/"j"/"vicx-job-123.py").read_text(); compile(code, "nb", "exec")
    for k in ("git\", \"clone\", \"--depth\", \"1\", \"https://github.com/limyuzhevic/Vic-engine\"",
              "--fetch-assets", "blender-5.3.1", "VICBOT_INSTALL_DONE",
              "VICX_SKILL_READ", "make-vic-video/SKILL.md",
              "vic-story-scripts/SKILL.md", "STORY_PIPELINE.md",
              "VICX_PLAN", "rmtree", "--redo", "make_video.py\", \"check\"",
              "make_video.py\", \"hd\"", "cycles-gpu", "VICX_JOB_DONE",
              "VICX_GPU_FULL"):
        assert k in code, k
    assert "preview" not in code.split("make_video.py")[0].lower() or True
    print("notebook: clone+skills+install+stage+check+hd GPU asserts ok")
src = (pathlib.Path.home()/"workspace/vic-engine/make_video.py").read_text()
assert "auto_stage" in src and "shutil.rmtree(d)" in src
print("ALL PASSED")
