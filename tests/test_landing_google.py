#!/usr/bin/env python3
"""Landing first: source features + VicGuard + Discord, no login form until
Sign in/Sign up/Get started opens the Onboarding modal. Google callback must
land on verification code step. Inner Workspace is the Figma source UI."""
import pathlib
APP=pathlib.Path(__file__).resolve().parent.parent
for rel in ("public/index.html","deploy-vercel/index.html"):
    h=(APP/rel).read_text()
    for m in ("Automated VicGuard 24/7 security","VicBots pipeline","Join our Discord",
              "const [onboarding,setOnboarding]=useState","begin={setOnboarding}",
              "begin('signin')","begin('signup')",
              "{onboarding&&<Onboarding",
              "itp_support:true","ux_mode:'popup'","googleDoneRef","Retry Google",
              "d.status==='code_required'","ref={codeRef}",
              "Build with a conversation","Two ways to create","See what happened",
              "From prompt to play.","An independent creator workspace. Not affiliated with Roblox.",
              "What are we building?","Chat history","maker-mode","Worked","Working","worked-group"):
        assert m in h,(rel,m)
    assert h.index("Automated VicGuard") < h.index("function Onboarding")
    assert h.index("Join our Discord") < h.index("function Onboarding")
    # no old UI anywhere, including inner chat page
    for banned in ("Liquid Glass","backdrop-filter",'className="sendrow"','className="bubble',
                   "sideicons","engineswitch",'className="picbox"'):
        assert banned not in h,(rel,banned)
    print(rel,"landing+google+workspace figma ok")
app=(APP/"app.py").read_text()
assert '"status": "code_required", "step": 2' in app
print("backend code_required step=2 ok")
print("ALL LANDING GOOGLE TESTS PASSED")
