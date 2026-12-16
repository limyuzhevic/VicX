#!/usr/bin/env python3
"""api() must reject ngrok warning HTML / bad shapes / hangs, never return {}."""
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

HARNESS = r"""
const fs=require('fs');
const html=fs.readFileSync(process.argv[1],'utf8');
const start=html.indexOf('const API_BASE=');
const end=html.indexOf('function useApiObjectUrl');
if(start<0||end<0)throw new Error('api block not found');
let code=html.slice(start,end);
// Skip the huge HERO line is before API_BASE, so this slice is small.
let mode='html';
let calls=0;
global.window={};
global.fetch=async(url,opts)=>{calls++;
  if(mode==='flaky')return calls<=2?{ok:true,status:200,headers:{get:()=>'text/html'},text:async()=>'ngrok offline'}:{ok:true,status:200,headers:{get:()=>'application/json'},text:async()=>JSON.stringify({user:null,unlock:null})};
  if(mode==='html')return {ok:true,status:200,headers:{get:()=>'text/html; charset=utf-8'},
    text:async()=>'<!doctype html><title>ngrok warning</title>'};
  if(mode==='badjson')return {ok:true,status:200,headers:{get:()=>'application/json'},
    text:async()=>'not json'};
  if(mode==='array')return {ok:true,status:200,headers:{get:()=>'application/json'},
    text:async()=>'[]'};
  if(mode==='hang')return new Promise((_,rej)=>{
    opts.signal.addEventListener('abort',()=>{
      const e=new Error('aborted');e.name='AbortError';rej(e);});});
  if(mode==='ok')return {ok:true,status:200,headers:{get:()=>'application/json'},
    text:async()=>JSON.stringify({user:null,unlock:null})};
  if(mode==='err')return {ok:false,status:401,headers:{get:()=>'application/json'},
    text:async()=>JSON.stringify({error:'nope'})};
  throw new Error('bad mode');
};
// Fire the 8s timeout immediately in hang mode only.
const realSetTimeout=setTimeout;
global.setTimeout=(fn,ms,...a)=>realSetTimeout(fn,mode==='hang'?5:(ms>=2500&&ms<=10000?1:ms),...a);
eval(code);
(async()=>{
  const out={};
  for(const m of ['html','flaky','badjson','array','hang','ok','err']){calls=0;
    mode=m;
    try{out[m]={resolved:await api('/api/me')};}
    catch(e){out[m]={rejected:String(e.message||e),nonJson:!!e.nonJson,status:e.status||null};}
    out[m].calls=calls;
  }
  console.log(JSON.stringify(out));
})().catch(e=>{console.error(e);process.exit(1);});
"""


def run(path):
    r = subprocess.run(
        ["node", "-e", HARNESS, str(path)],
        capture_output=True, text=True, timeout=60,
    )
    assert r.returncode == 0, r.stderr + r.stdout
    return json.loads(r.stdout.strip().splitlines()[-1])


def main():
    for rel in ["public/index.html", "deploy-vercel/index.html"]:
        p = ROOT / rel
        t = p.read_text()
        # Root can never sit on undefined after a failed /api/me.
        assert "setMe(d.user??null)" in t, rel
        assert "setBootErr" in t and ">Retry</button>" in t, rel
        assert "vicx-version" in t and "no-store" in t, rel
        out = run(p)
        assert "non-JSON" in out["html"]["rejected"] and out["html"]["nonJson"], out
        # non-JSON auto-retries 3x (4 attempts total) before erroring;
        # a tunnel flap that recovers within retries never errors.
        assert out["html"]["calls"] == 4, out
        assert out["flaky"]["resolved"] == {"user": None, "unlock": None} and out["flaky"]["calls"] == 3, out
        assert "NONJSON_RETRY_DELAYS=[2500,5000,10000]" in t, rel
        assert "invalid JSON" in out["badjson"]["rejected"], out
        assert "unexpected response" in out["array"]["rejected"], out
        assert "too long" in out["hang"]["rejected"], out
        assert out["ok"]["resolved"] == {"user": None, "unlock": None}, out
        assert out["err"]["rejected"] == "nope" and out["err"]["status"] == 401, out
        print(rel, "OK", out)
    vj = json.loads((ROOT / "deploy-vercel/vercel.json").read_text())
    cc = {h["source"]: {x["key"]: x["value"] for x in h["headers"]}
          for h in vj["headers"]}
    for src in ["/", "/index.html", "/admin", "/config.js"]:
        assert "no-store" in cc[src]["Cache-Control"], (src, cc)
    print("test_api_robust PASSED")


if __name__ == "__main__":
    main()
