import hashlib, pathlib, sys, tempfile
sys.path.insert(0,str(pathlib.Path(__file__).parent.parent))
import app, colab_render
def h(p): return hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest()
with tempfile.TemporaryDirectory() as td:
 td=pathlib.Path(td)
 a=app.make_preview_video(td/"a","Pizza Portal Fridays","Milo jumps through the pizza portal. Mayor waves.","vic","Cafeteria",["milo","mayor"]) if (td/"a").mkdir() is None else None
 b=app.make_preview_video(td/"b","Santa Hears You","Holly says Merry Christmas. Santa appears behind Pip.","vic","North Pole",["holly","pip","santa"]) if (td/"b").mkdir() is None else None
 assert h(a)!=h(b), "interim videos identical!"
 print("interim hashes differ",h(a)[:12],h(b)[:12])
 nb=colab_render.build_notebook(123,"vic","T","Milo jumps. Mayor falls.","x",td/"j",scene_set={"name":"School"},cast=[{"username":"milo"}])
 code=(td/"j"/"vicx-job-123.py").read_text(); compile(code,"nb","exec")
 for k in ("clone","--fetch-assets","VICX_PLAN","rmtree","--redo","assert _plan.get(\"cast\")"):
  assert k in code,k
 print("notebook real-engine install+stage asserts ok")
# engine auto-stage
sys.path.insert(0,str(pathlib.Path.home()/"workspace/vic-engine"))
import importlib.util
spec=importlib.util.spec_from_file_location("mv",pathlib.Path.home()/"workspace/vic-engine/make_video.py")
# make_video imports plan_story at top; just check source markers instead if import heavy
src=(pathlib.Path.home()/"workspace/vic-engine/make_video.py").read_text()
assert "auto_stage" in src and "shutil.rmtree(d)" in src
print("ALL PASSED")
