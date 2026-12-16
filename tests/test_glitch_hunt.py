#!/usr/bin/env python3
"""Regression tests for the 2026-12-16 new-UI glitch hunt fixes.

Covers: activity cursor reset across chats, send-completion chat guard,
initial jobs race, command-log error status, Hub dismiss/refresh/search
empty states, delete confirms, dead Accent setting removal, default mode
persisted server-side, avatar colour pickable, settings refresh on open,
admin error styling + SMTP status fields, blocked/timeout screen,
work.ink auto-unlock error surfacing, safe locked-token decode, logout
failure honesty, POST non-JSON retry duplicate prevention, Google
pending-account resume, and 3D viewer load-failure retry.
"""
import os, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
a = (ROOT / "public/index.html").read_text()
b = (ROOT / "deploy-vercel/index.html").read_text()
assert a == b, "frontend copies out of sync"
app = (ROOT / "app.py").read_text()
feat = (ROOT / "features.py").read_text()

# activity cursor must not leak across chats
assert "currentRef.current=id;activityCursor.current=0" in a
assert "if(reset)activityCursor.current=d.latest_id||0" in a
assert "if(id!==currentRef.current)return;" in a
# send completion guarded by current chat; Try chips keep the draft
assert "if(id===currentRef.current){setMsgs(d2.messages)" in a
assert "if(textArg===undefined)setDraft('')" in a
assert "Your prompt is back in the box" in a
# no mount-time all-jobs race; jobs loads are sequence-guarded
assert "loadJobs(null)" not in a
assert "jobsSeq" in a
# worked-for rows: non-done statuses (error/failed/stopped/running) pill-shown
assert "!['done','completed'].includes(it.status)" in a
assert "WorkedFor" in a and "fmtWorked" in a and "setRuns(d.runs)" in a
# Hub: dismiss wired, refresh button, filtered empty states, confirms
assert "onDismissJob" in a and "Refresh Hub" in a
assert "No characters match your search." in a
assert "No videos match your search." in a
assert "confirm('Delete this set?')" in a
assert "confirm('Delete this character?')" in a
assert "saving the cast failed" in a
# settings: dead Accent control gone, default mode server-persisted
assert ">Accent<" not in a
assert "default_mode:mode" in a
assert "maxLength={40}" in a
assert "loadSettings();setModal({kind:'settings'})" in a
assert "profile.avatar_color!=='#0ea5e9'" not in a
assert '"default_mode"' in app and "UPDATE users SET default_mode=?" in app
# admin: errors use err state, SMTP non-secret fields shown, inputs clear
assert "setMsg('');setErr(e.message)" in a
assert "saveNonce" in a
for key in ("smtp_port", "smtp_user", "smtp_from"):
    assert f"sec.{key}" in a, key
    assert f'"{key}": cfg.get("{key}")' in feat, key
# blocked/timeout screen, auto-unlock error, safe decode, logout honesty
assert "if(blocked&&me)" in a
assert "initialMsg={unlockErr}" in a
assert "That key link looks broken" in a
assert "Logout failed — you are still signed in" in a
assert "Admin is owner-only" in a
# POSTs are not retried on non-JSON (duplicate prevention); GETs are
assert "(rest.method||'GET').toUpperCase()==='GET'&&attempt<NONJSON_RETRY_DELAYS.length" in a
# Google pending account resumes to the sent step instead of a dead end
assert '"status": "pending", "step": 4' in app
# 3D viewer: failed script load can be retried
assert "window.__vicx3dLoading=null;reject(e)" in a
# unlock countdown ticks and re-checks at expiry
assert "setUnlockLeft" in a and "refreshMe&&refreshMe()" in a
print("frontend/backend glitch-hunt markers OK")

# backend unit: secrets_status exposes SMTP config (not the password)
tmp = tempfile.mkdtemp(prefix="vicx-glitch-")
os.environ["VICX_DATA_DIR"] = tmp
sys.path.insert(0, str(ROOT))
import features  # noqa: E402

orig = features.load_secrets
features.load_secrets = lambda: {
    "smtp_host": "smtp.gmail.com", "smtp_port": 587,
    "smtp_user": "owner@example.com", "smtp_from": "vicX <owner@example.com>",
    "smtp_password": "should-never-appear",
}
try:
    st = features.secrets_status()
finally:
    features.load_secrets = orig
assert st["smtp_port"] == 587 and st["smtp_user"] == "owner@example.com"
assert st["smtp_from"] == "vicX <owner@example.com>"
assert "should-never-appear" not in str(st)
print("smtp status fields OK")
print("PASS test_glitch_hunt")
