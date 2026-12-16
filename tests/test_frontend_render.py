#!/usr/bin/env python3
"""Regression: frontend JSX must compile AND mount (black-screen guard).

Compiles the text/babel block with vendored Babel, then executes it in a
Node vm with stubbed React/ReactDOM/browser globals and asserts
ReactDOM.createRoot(...).render(<Root/>) is called and Root() returns a
real element tree (hero/Auth), not a crash.
"""
import pathlib, subprocess, sys, tempfile

APP = pathlib.Path(__file__).resolve().parent.parent

NODE = r"""
const fs=require('fs'), vm=require('vm');
const html=fs.readFileSync(process.argv[2],'utf8');
const m=html.match(/<script type="text\/babel"[^>]*>([\s\S]*)<\/script><\/body>/);
if(!m){console.error('no babel block');process.exit(1)}
const Babel=require(process.argv[3]);
let code;
try{ code=Babel.transform(m[1],{presets:['react']}).code; }
catch(e){ console.error('COMPILE ERROR',e.message); process.exit(1); }
console.log('compile ok',code.length);

// --- stubs ---
let rendered=null;
const React={
  createElement:(type,props,...kids)=>({type,props:props||{},kids}),
  useState:(init)=>[typeof init==='function'?init():init,()=>{}],
  useEffect:()=>{}, useRef:(v)=>({current:v}), useMemo:(f)=>f(),
  useCallback:(f)=>f, Fragment:'Fragment',
};
const sandbox={
  console, setTimeout, clearTimeout, setInterval, clearInterval,
  React, ReactDOM:{createRoot:(el)=>({render:(tree)=>{rendered=tree}})},
  document:{getElementById:()=>({style:{}}),documentElement:{style:{setProperty(){},},dataset:{}},body:{style:{}},querySelector:()=>null,addEventListener(){}},
  location:{pathname:'/',search:'',href:'https://vicx-pi.vercel.app/'},
  localStorage:{getItem:()=>null,setItem(){},removeItem(){}},
  fetch:()=>Promise.reject(new Error('offline in test')),
  navigator:{}, URL, URLSearchParams, FormData:class{}, FileReader:class{},
  matchMedia:()=>({matches:false,addEventListener(){}}),
  visualViewport:null, innerHeight:800, innerWidth:400,
  addEventListener(){}, requestAnimationFrame:(f)=>setTimeout(f,0),
};
sandbox.window=sandbox; sandbox.globalThis=sandbox; sandbox.self=sandbox;
vm.createContext(sandbox);
try{ vm.runInContext(code,sandbox,{filename:'vicx-frontend.js'}); }
catch(e){ console.error('RUNTIME ERROR',e.stack); process.exit(1); }
if(!rendered){console.error('createRoot render never called');process.exit(1)}
console.log('mount ok, root type=',typeof rendered.type);
// Invoke Root component: hooks stubbed, me===undefined -> hero section element
const tree=rendered.type({});
if(!tree||!tree.type){console.error('Root returned empty tree');process.exit(1)}
console.log('Root renders element:',tree.type);
console.log('ALL FRONTEND RENDER TESTS PASSED');
"""

def check_auth_layout(rel):
    """Auth screen: picture top, Log in/Sign up tabs, Google container, form below;
    hero must be a scrollable block (grid place-items:center clipped the tall card)."""
    html = (APP / rel).read_text()
    for marker in ('className="pic authpic"', '>Log in</button>', '>Sign up</button>',
                   'className="googlebox"', 'Continue with Google',
                   'or log in / sign up below', 'placeholder="Username or Gmail"',
                   '.hero{display:block', '.googlebox{'):
        assert marker in html, f"{rel} missing auth marker {marker!r}"
    order = [html.index(m) for m in ('className="pic authpic"', '>Log in</button>',
             'className="googlebox"', 'placeholder="Username or Gmail"')]
    assert order == sorted(order), f"{rel} auth order wrong: {order}"
    print(rel, "auth layout ok (picture -> tabs -> Google box -> login form)")
    # ngrok free warning interstitial: every API fetch must send skip header;
    # media via src/href cannot set headers, so it must go through apiBlob.
    assert "'ngrok-skip-browser-warning':'true'" in html, f"{rel} missing ngrok skip header"
    assert '...NGROK_HDR' in html and 'apiBlob' in html, f"{rel} api/apiBlob must spread NGROK_HDR"
    assert 'src={API_BASE' not in html and 'href={API_BASE' not in html, \
        f"{rel} direct /api src/href would hit ngrok warning page"
    print(rel, "ngrok skip-header ok (api + blob media, no direct /api src/href)")


def check_one_chat(rel):
    html = (APP / rel).read_text()
    assert html.count('className="sendrow"') == 1, f"{rel} must have exactly ONE chat input"
    assert 'data-vicx-single-chat="1"' in html, f"{rel} missing single chatpane"
    assert html.index('className="hubcards"') < html.index('data-vicx-single-chat'), \
        f"{rel} hub cards must be above the one chat"
    assert html.index('data-vicx-single-chat') < html.index('className="sendrow"')
    print(rel, "one-chat ok (hub cards top, single working chat below)")


def main():
    for rel in ("public/index.html", "deploy-vercel/index.html"):
        check_auth_layout(rel)
        check_one_chat(rel)
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
            f.write(NODE); script = f.name
        r = subprocess.run(
            ["node", script, str(APP / rel), str(APP / "public/vendor/babel.min.js")],
            capture_output=True, text=True, timeout=120)
        print(rel, r.stdout.strip())
        if r.returncode != 0:
            print(r.stderr); sys.exit(1)

if __name__ == "__main__":
    main()
