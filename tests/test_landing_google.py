#!/usr/bin/env python3
"""Landing first: features + Discord, no login form until Sign in/Sign up/
Get started. Google callback must land on verification code step."""
import pathlib
APP=pathlib.Path(__file__).resolve().parent.parent
for rel in ("public/index.html","deploy-vercel/index.html"):
    h=(APP/rel).read_text()
    for m in ("Automated VicGuard 24/7 security","VicBots pipeline","Join our Discord",
              "const [showAuth,setShowAuth]=useState","function openAuth",
              "openAuth('login')","openAuth('signup')","{showAuth&&<div className=\"card\" id=\"auth\"",
              "itp_support:true","ux_mode:'popup'","googleDoneRef","Retry Google",
              "d.status==='code_required'","scrollAuth(st===2)","ref={codeRef}"):
        assert m in h,(rel,m)
    # features/discord are in landing, before conditional auth card
    assert h.index("Automated VicGuard") < h.index("{showAuth&&")
    assert h.index("Join our Discord") < h.index("{showAuth&&")
    # no always-visible auth card / no discord inside auth
    assert '</div><div className="card" id="auth">' not in h
    assert h.count("Join our Discord")>=1
    print(rel,"landing+google ok")
app=(APP/"app.py").read_text()
assert '"status": "code_required", "step": 2' in app
print("backend code_required step=2 ok")
for rel in ("public/index.html","deploy-vercel/index.html"):
    h=(APP/rel).read_text()
    for m in ("Figma purple inside logged-in app",".bubble.me{",".hubcard.on{",".sendrow{",".side{"):
        assert m in h,(rel,m)
print("purple logged-in app ok")
print("ALL LANDING GOOGLE TESTS PASSED")
for rel in ("public/index.html","deploy-vercel/index.html"):
    h=(APP/rel).read_text()
    for m in ("figma-source-exact","Space Grotesk","#0d0b11","#a486ff","#150d29","#34254a","#18131f","#1a1423",
              "Build with a conversation","Two ways to create","See what happened","From prompt to play.",
              "An independent creator workspace. Not affiliated with Roblox.","lart","picbox"):
        assert m in h,(rel,m)
print("figma source exact ok")
