#!/usr/bin/env python3
"""Kaggle render worker for VicX.

Every render job runs in its own private Kaggle script kernel (GPU), the
output MP4 is downloaded, and the kernel is ALWAYS deleted afterwards
(success or failure) with deletion verified.

Auth: custom.kaggle connector via dynamic_credentials surrogate only.
The real token never appears in files, logs, env, or argv.
Endpoints (verified against Kaggle API docs/swagger + live behaviour):
  POST /api/v1/kernels/push                              create+run kernel
  POST /api/v1/kernels.KernelsApiService/GetKernelSessionStatus
  POST /api/v1/kernels.KernelsApiService/ListKernelSessionOutput
  POST /api/v1/kernels.KernelsApiService/DeleteKernel
  GET  /api/v1/kernels/list?group=profile                own kernels / username
Rate limits: 429 is a hard stop (KaggleRateLimit), never retried in a loop.
"""
import json, os, re, sys, time, urllib.error, urllib.parse, urllib.request
from pathlib import Path

sys.path.insert(0, "/opt/muse/skills/custom-connector-setup/bin")
from dynamic_credentials import add_surrogate_to_request  # noqa: E402

BASE = "https://www.kaggle.com/api/v1"
HOSTS = ["www.kaggle.com", "api.kaggle.com"]


class KaggleError(RuntimeError):
    pass


class KaggleRateLimit(KaggleError):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a):
        raise RuntimeError("redirect refused on authenticated Kaggle request")


def _request(method, path, data=None, params=None):
    url = BASE + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(
        url,
        data=json.dumps(data).encode() if data is not None else None,
        method=method,
        headers={"Content-Type": "application/json"},
    )
    add_surrogate_to_request(req, "custom.kaggle", allowed_hosts=HOSTS)
    try:
        with urllib.request.build_opener(_NoRedirect()).open(req, timeout=60) as resp:
            body = resp.read().decode(errors="replace")
            return resp.status, (json.loads(body) if body.strip() else {})
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")[:2000]
        if e.code == 429:
            raise KaggleRateLimit(f"Kaggle 429 rate limit on {method} {path}: {body}")
        raise KaggleError(f"Kaggle {e.code} on {method} {path}: {body}")


def username():
    _, data = _request("GET", "/kernels/list", params={"group": "profile", "pageSize": 1})
    if isinstance(data, list) and data and "/" in data[0].get("ref", ""):
        return data[0]["ref"].split("/")[0]
    raise KaggleError(f"could not determine Kaggle username from profile list: {str(data)[:300]}")


def list_mine(search=""):
    _, data = _request("GET", "/kernels/list",
                       params={"group": "profile", "pageSize": 50, "search": search})
    return data if isinstance(data, list) else []


def slugify(title):
    """Kaggle derives a kernel's slug from its title: lowercase, runs of
    non-alphanumerics become single hyphens, no leading/trailing hyphen."""
    return re.sub(r"[^a-z0-9]+", "-", str(title).lower()).strip("-")


def title_for_slug(slug):
    """A title that slugifies back to exactly `slug`."""
    return slug.replace("-", " ").title()


def parse_push_ref(resp, fallback_owner, fallback_slug):
    """Extract the ACTUAL (owner, slug) Kaggle assigned from a push response.

    Kaggle derives the slug from the title, so it can differ from the slug
    we requested. The push response carries the real ref, e.g.
    {"ref": "/code/<owner>/<slug>", "url": "https://www.kaggle.com/code/<owner>/<slug>"}
    (shape varies by API generation, so search every string value).
    Falls back to the intended owner/slug when no ref is present.
    """
    found = []

    def walk(v):
        if isinstance(v, str):
            found.append(v)
        elif isinstance(v, dict):
            # prefer explicit ref/url fields, in that order
            for k in ("ref", "url", "kernelRef", "kernel_ref"):
                if isinstance(v.get(k), str):
                    found.append(v[k])
            for val in v.values():
                walk(val)
        elif isinstance(v, list):
            for val in v:
                walk(val)

    walk(resp)
    for s in found:
        m = re.search(r"(?:^|/)code/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)", s)
        if m:
            return m.group(1), m.group(2)
    for s in found:
        # bare "<owner>/<slug>" ref without the /code/ prefix
        m = re.fullmatch(r"([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)", s.strip().strip("/"))
        if m:
            return m.group(1), m.group(2)
    return fallback_owner, fallback_slug


def push(owner, slug, title, code, gpu=True, internet=True):
    body = {
        "slug": f"{owner}/{slug}", "newTitle": title, "text": code,
        "language": "python", "kernelType": "script", "isPrivate": True,
        "enableGpu": gpu, "enableInternet": internet,
        "datasetDataSources": [], "competitionDataSources": [],
        "kernelDataSources": [], "categoryIds": [],
    }
    if gpu:
        # Kaggle server keys GPU allocation off machineShape (CLI docs:
        # machine_shape NvidiaTeslaT4 = GPU T4 x2); enableGpu alone can
        # be accepted-but-not-honoured. Set both.
        body["machineShape"] = "NvidiaTeslaT4"
    _, data = _request("POST", "/kernels/push", body)
    if isinstance(data, dict) and data.get("error"):
        raise KaggleError(f"kernel push rejected: {json.dumps(data)[:1000]}")
    return data


def status(owner, slug):
    # REST form verified live 2026-12-15 (RPC form: 403 kernels.get with this token)
    _, data = _request("GET", "/kernels/status",
                       params={"userName": owner, "kernelSlug": slug})
    return data


def status_str(data):
    if isinstance(data, dict):
        for k in ("status", "sessionStatus", "state"):
            if data.get(k):
                return str(data[k]).upper()
        # nested shapes
        for v in data.values():
            if isinstance(v, dict):
                s = status_str(v)
                if s:
                    return s
    return ""


def outputs(owner, slug):
    _, data = _request("GET", "/kernels/output",
                       params={"userName": owner, "kernelSlug": slug})
    return data


def _collect_files(data, out):
    if isinstance(data, dict):
        url = data.get("url") or data.get("downloadUrl") or data.get("download_url")
        name = data.get("fileName") or data.get("name") or data.get("path")
        if url and name:
            out.append((str(name), str(url)))
        for v in data.values():
            _collect_files(v, out)
    elif isinstance(data, list):
        for v in data:
            _collect_files(v, out)
    return out


def download_outputs(owner, slug, dest: Path, log=lambda m: None):
    dest.mkdir(parents=True, exist_ok=True)
    data = outputs(owner, slug)
    (dest / "kaggle-output-list.json").write_text(json.dumps(data, indent=2)[:200000])
    files = _collect_files(data, [])
    log(f"kaggle outputs listed: {[n for n, _ in files]}")
    saved = []
    for name, url in files:
        safe = re.sub(r"[^A-Za-z0-9._-]", "_", Path(name).name)
        target = dest / safe
        # signed URL: plain fetch, no Kaggle credential attached
        with urllib.request.urlopen(url, timeout=300) as resp:
            target.write_bytes(resp.read())
        saved.append(target)
        log(f"downloaded {safe} ({target.stat().st_size} bytes)")
    # kernel log text, when present in the response
    if isinstance(data, dict):
        for k in ("log", "kernelLog", "logText"):
            if isinstance(data.get(k), str) and data[k]:
                (dest / "kernel.log").write_text(data[k])
    return saved


def delete(owner, slug):
    # RPC DeleteKernel; body field naming varies by API generation
    # (ownerSlug vs userName) — try both, surface the real error if both fail.
    errors = []
    for body in ({"ownerSlug": owner, "kernelSlug": slug},
                 {"userName": owner, "kernelSlug": slug}):
        try:
            _, data = _request("POST", "/kernels.KernelsApiService/DeleteKernel", body)
            return data
        except KaggleRateLimit:
            raise
        except KaggleError as e:
            errors.append(str(e))
    raise KaggleError("DeleteKernel failed: " + " | ".join(errors))


def verify_gone(owner, slug):
    """True if kernel no longer appears / status errors as not-found."""
    try:
        mine = list_mine(search=slug)
        if any(k.get("ref") == f"{owner}/{slug}" for k in mine):
            return False
    except KaggleRateLimit:
        raise
    except KaggleError:
        pass
    try:
        st = status(owner, slug)
        s = status_str(st)
        # a deleted kernel should error or report no session; a live one reports a state
        return s in ("", "NOT_FOUND", "DELETED", "ERROR") and "complete" not in json.dumps(st).lower()
    except KaggleRateLimit:
        raise
    except KaggleError as e:
        # verified live 2026-12-15: after DeleteKernel, status returns
        # 403 "Permission 'kernels.get' was denied" and list search is empty
        return any(w in str(e).lower() for w in
                   ("404", "not found", "does not exist", "no kernel", "kernels.get"))


def run_kernel(code, slug, title, dest: Path, timeout_sec=3600, poll_sec=20,
               log=lambda m: None, gpu=True, internet=True):
    """Push -> poll -> download outputs -> ALWAYS delete + verify. Returns dict."""
    owner = username()
    dest = Path(dest); dest.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    result = {"owner": owner, "slug": slug, "ref": f"{owner}/{slug}",
              "pushed_at": t0, "status": None, "files": [], "deleted": False,
              "delete_verified": False, "error": None}
    pushed = False
    # Kaggle derives the slug from the title — make the title slugify to the
    # intended unique slug so the assigned slug matches what we poll/delete.
    if slugify(title) != slug:
        fixed = title_for_slug(slug)
        log(f"title {title!r} would slugify to {slugify(title)!r}, not {slug!r}; using title {fixed!r}")
        title = fixed
    try:
        log(f"pushing private Kaggle kernel {owner}/{slug} (gpu={gpu}, internet={internet})")
        resp = push(owner, slug, title, code, gpu=gpu, internet=internet)
        pushed = True
        log(f"push response: {json.dumps(resp)[:500]}")
        # Trust the ref Kaggle actually assigned over the requested slug for
        # every later call (status/output/download/delete/verify).
        actual_owner, actual_slug = parse_push_ref(resp, owner, slug)
        if (actual_owner, actual_slug) != (owner, slug):
            log(f"Kaggle assigned {actual_owner}/{actual_slug} (requested {owner}/{slug}); using assigned ref")
        owner, slug = actual_owner, actual_slug
        result.update({"owner": owner, "slug": slug, "ref": f"{owner}/{slug}"})
        deadline = t0 + timeout_sec
        while True:
            st = status(owner, slug)
            s = status_str(st)
            result["status"] = s or json.dumps(st)[:300]
            log(f"kaggle status: {result['status']} ({int(time.time()-t0)}s)")
            if s in ("COMPLETE", "COMPLETED", "SUCCESS", "SUCCEEDED"):
                break
            if s in ("ERROR", "FAILED", "FAILURE", "CANCELLED", "CANCELED"):
                result["error"] = f"kernel ended with status {s}: {json.dumps(st)[:500]}"
                break
            if time.time() > deadline:
                result["error"] = f"timeout after {timeout_sec}s (last status {s})"
                break
            time.sleep(poll_sec)
        try:
            saved = download_outputs(owner, slug, dest, log=log)
            result["files"] = [str(p) for p in saved]
        except KaggleRateLimit:
            raise
        except Exception as e:
            log(f"output download failed: {e}")
            if not result["error"]:
                result["error"] = f"output download failed: {e}"
    except KaggleRateLimit:
        result["error"] = "kaggle rate limit (429) — stopped, no retries"
        raise
    except Exception as e:
        result["error"] = str(e)[:1000]
        log(f"kaggle error: {result['error']}")
    finally:
        if pushed:
            try:
                log(f"deleting Kaggle kernel {owner}/{slug}")
                delete(owner, slug)
                result["deleted"] = True
            except Exception as e:
                log(f"DELETE FAILED for {owner}/{slug}: {e}")
                result["error"] = (result["error"] or "") + f" | delete failed: {e}"
            if result["deleted"]:
                try:
                    result["delete_verified"] = verify_gone(owner, slug)
                except Exception as e:
                    log(f"delete verification error: {e}")
                log(f"delete verified gone: {result['delete_verified']}")
    result["duration_sec"] = round(time.time() - t0, 1)
    return result


# ---------- engine render script that runs ON Kaggle ----------
def build_engine_script(engine, title, script, prompt):
    payload = json.dumps({"engine": engine, "title": title, "script": script, "prompt": prompt})
    return '''
import json, os, shutil, subprocess, sys, time
from pathlib import Path
JOB = json.loads(%r)
WORK = Path("/kaggle/working"); WORK.mkdir(parents=True, exist_ok=True)
stages = []
def run(cmd, cwd=None, timeout=1800):
    print("$", " ".join(cmd), flush=True)
    t = time.time()
    try:
        r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)
        print((r.stdout or "")[-4000:]); print((r.stderr or "")[-2000:], file=sys.stderr)
        stages.append({"cmd": " ".join(cmd)[:200], "rc": r.returncode, "sec": round(time.time()-t,1)})
        return r.returncode
    except Exception as e:
        print("FAILED", cmd, e); stages.append({"cmd": " ".join(cmd)[:200], "error": str(e)[:300]})
        return 1
run(["nvidia-smi"], timeout=60)
(WORK/"script.txt").write_text(JOB["script"])
video = None
try:
    if JOB["engine"] == "vic":
        run(["git","clone","--depth","1","https://github.com/limyuzhevic/Vic-engine.git","/kaggle/working/vic-engine"], timeout=600)
        eng = "/kaggle/working/vic-engine"
        run([sys.executable,"-m","pip","install","-q","numpy","pillow","scipy","opencv-python-headless","soundfile","pocketsphinx","kokoro-onnx","onnxruntime","phonemizer"], timeout=1200)
        run([sys.executable,"setup_check.py","--fetch-assets"], cwd=eng, timeout=1200)
        # Blender (GPU Cycles auto-selected by engine renderer="auto")
        run(["bash","-lc","cd /kaggle/working && wget -q https://download.blender.org/release/Blender5.3/blender-5.3.1-linux-x64.tar.xz && tar -xf blender-5.3.1-linux-x64.tar.xz && ls blender-5.3.1-linux-x64/blender"], timeout=1200)
        blender = "/kaggle/working/blender-5.3.1-linux-x64/blender"
        Path(eng,"settings.json").write_text(json.dumps({"blender_path": blender, "renderer": "auto",
            "voice": {"provider": "kokoro", "kokoro_voice": "af_heart", "speed": 1.15}}))
        run([sys.executable,"make_video.py","new","vicx_job","--text",JOB["script"]], cwd=eng, timeout=600)
        run([sys.executable,"make_video.py","voice","vicx_job"], cwd=eng, timeout=1200)
        rc = run([sys.executable,"make_video.py","preview","vicx_job"], cwd=eng, timeout=5400)
        for cand in sorted(Path(eng).rglob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True):
            if cand.stat().st_size > 10000:
                video = cand; break
    else:
        run(["git","clone","--depth","1","https://github.com/limyuzhevic/Vic-engine-light.git","/kaggle/working/vic-engine-light"], timeout=600)
        tpl = "/kaggle/working/vic-engine-light/template"
        run([sys.executable,"setup.mjs","--fetch-assets"] if False else ["node","setup.mjs","--fetch-assets"], cwd=tpl, timeout=1200)
        run(["npm","install","--no-audit","--no-fund"], cwd=tpl, timeout=1800)
        run(["node","sets.mjs","check"], cwd=tpl, timeout=300)
        # Light render needs a story.json plan; attempt the documented video command if a plan exists
        if Path(tpl,"story.json").exists():
            run(["node","render.mjs","video"], cwd=tpl, timeout=5400)
        for cand in sorted(Path(tpl).rglob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True):
            if "node_modules" not in str(cand) and cand.stat().st_size > 10000:
                video = cand; break
except Exception as e:
    print("ENGINE SCRIPT ERROR", repr(e))
result = {"engine": JOB["engine"], "title": JOB["title"], "stages": stages,
          "video_found": str(video) if video else None}
if video:
    shutil.copy(video, WORK/"vicx-output.mp4")
    result["output"] = "vicx-output.mp4"; result["output_bytes"] = (WORK/"vicx-output.mp4").stat().st_size
(WORK/"result.json").write_text(json.dumps(result, indent=2))
print("VICX_RESULT", json.dumps(result))
''' % payload
