import pathlib
root=pathlib.Path(__file__).resolve().parent.parent
html=(root/"public/index.html").read_text()
dep=(root/"deploy-vercel/index.html").read_text()
assert html==dep, "deploy-vercel index.html not synced"
for s in ["viewport-fit=cover","interactive-widget=resizes-content",
 ".workspace{position:relative;display:flex;height:100dvh",
 ".ws-feed{min-height:0;flex:1;overflow-y:auto}",
 ".ws-chats{min-height:0;flex:1;overflow:auto",
 ".ws-side{position:absolute","width:min(88vw,300px)","width:284px",
 'className="ws-side"','id="chat-sidebar"','aria-label="Open chat sidebar"',
 "Chat history","nearBottomRef","openSeq",
 "localStorage.getItem('vicx-theme')","timeoutFor","queued_local",
 "history.replaceState","Retry loading video",
 "function Workspace","function Reply","function HubPanel"]:
    assert s in html, f"missing: {s}"
for banned in ["Liquid Glass","backdrop-filter",'className="sendrow"',"sideicons","engineswitch"]:
    assert banned not in html, f"old UI still present: {banned}"
print("figma workspace sidebar + feed scroll UI OK")
print("ALL SIDEBAR/SCROLL TESTS PASSED")
