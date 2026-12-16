#!/usr/bin/env python3
"""VicBots pipeline for VicX make-video.

The main agent (VicBot-Main) orchestrates named mini-bots; every bot
logs its status to ai_activity so the chat Thinking/Ran panel shows
exactly who did what:

  🤖 VicBot-Main  plan: detect picked engine, assign the bots
  📝 ScriptBot    script: title + story script written
  🎙️ KokoroBot    voice: Kokoro TTS verified + voice generated
  🎬 RenderBot    install engine (clone + fetch assets + deps, verified)
                  FIRST, then render
  ✅ CheckBot     verify finished video (exists, size, duration, probe)

The Colab notebook prints `VICBOT <Bot> <step> ...` markers in the
same order, so the operator (and the user, watching Colab) sees the
install step actually happen before any rendering.
"""

BOTS = [
    ("main", "🤖 VicBot-Main", "plan"),
    ("script", "📝 ScriptBot", "script"),
    ("kokoro", "🎙️ KokoroBot", "voice"),
    ("render", "🎬 RenderBot", "install engine + render"),
    ("check", "✅ CheckBot", "verify video"),
]
BOT_NAMES = {k: name for k, name, _ in BOTS}

ENGINES = {
    "vic": {
        "key": "vic",
        "name": "Vic Engine",
        "label": "Vic Engine (Blender, Cycles GPU)",
        "repo": "https://github.com/limyuzhevic/Vic-engine",
        "dir": "Vic-engine",
        "install_steps": [
            "git clone limyuzhevic/Vic-engine",
            "setup_check.py --fetch-assets (release assets zip, SHA-checked)",
            "download Blender 5.3.1",
            "pip install -r requirements.txt",
            "verify install: blender binary + assets present",
        ],
        "voice": "Kokoro af_heart via make_video.py voice",
        "render": "make_video.py preview --renderer cycles-gpu",
    },
    "light": {
        "key": "light",
        "name": "Vic Engine Light",
        "label": "Vic Engine Light (free, R6 blocky)",
        "repo": "https://github.com/limyuzhevic/Vic-engine-light",
        "dir": "Vic-engine-light",
        "install_steps": [
            "git clone limyuzhevic/Vic-engine-light",
            "node setup.mjs --fetch-assets (release assets zip)",
            "npm install",
            "npx puppeteer browsers install chrome",
            "verify install: node_modules + Chrome present",
        ],
        "voice": "voice inside Light renderer (render.mjs)",
        "render": "node render.mjs video",
    },
}


def engine_info(engine):
    """Detect/normalise the picked engine. Unknown -> Vic Engine."""
    return ENGINES.get(str(engine or "vic").lower(), ENGINES["vic"])


def plan_text(engine, title=""):
    e = engine_info(engine)
    steps = " → ".join(f"{name} ({role})" for _, name, role in BOTS)
    return (f"Engine picked: {e['label']}. Pipeline: {steps}. "
            f"RenderBot installs {e['name']} first "
            f"({'; '.join(e['install_steps'])}), then renders. "
            + (f"Title: {title}" if title else ""))


def bot_title(bot_key, step):
    return f"{BOT_NAMES[bot_key]}: {step}"


def bot_log(log_activity, job, bot_key, step, detail="", status="done",
            kind="command"):
    """Log one bot step to ai_activity (shows in Thinking/Ran)."""
    return log_activity(job["chat_id"], job["user_id"],
                        f"job-{job['id']}", kind,
                        bot_title(bot_key, step), detail, status,
                        job_id=job["id"])


def notebook_header(engine):
    """Python source prepended to the Colab job: bot banner + helper."""
    e = engine_info(engine)
    return f'''
# ===== VicBots pipeline =====
# 🤖 VicBot-Main (plan) -> 📝 ScriptBot (script) -> 🎙️ KokoroBot (voice)
# -> 🎬 RenderBot (install {e["name"]} + render) -> ✅ CheckBot (verify)
def vicbot(bot, step, detail=""):
    print(f"VICBOT {{bot}} {{step}} {{detail}}", flush=True)
vicbot("VicBot-Main", "plan",
       "engine={e["key"]} ({e["label"]}); bots: ScriptBot, KokoroBot, "
       "RenderBot (install first), CheckBot")
'''
