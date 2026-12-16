import pathlib
root=pathlib.Path(__file__).resolve().parent.parent
html=(root/"public/index.html").read_text()
dep=(root/"deploy-vercel/index.html").read_text()
assert html==dep, "deploy-vercel index.html not synced"
for s in ["viewport-fit=cover","interactive-widget=resizes-content","--app-h","visualViewport",
 ".app{position:fixed;inset:0","height:var(--app-h,100dvh)","overflow:hidden",
 ".main{min-height:0",".msgs{flex:1 1 auto;min-height:0;overflow-y:auto",
 ".chatlist{flex:1 1 auto;min-height:0;overflow-y:auto",
 ".top,.composer,.charrow{flex:none}","overscroll-behavior:contain",
 'className="chatlist"','className="sideicons"','className="sidehead"',
 'className="profilewrap"','panelmodal{z-index:60}',
 "scrim","Your chats","aria-label=\"Rename chat\"","e.stopPropagation()",
 "cubic-bezier(.32,.72,.24,1)","nearBottomRef","openSeq",
 "localStorage.getItem('vicx-theme')","timeoutFor","queued_local",
 "history.replaceState","Retry loading video"]:
    assert s in html, f"missing: {s}"
print("sidebar + fixed-shell scroll UI OK")
print("ALL SIDEBAR/SCROLL TESTS PASSED")
