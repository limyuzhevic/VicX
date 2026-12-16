#!/usr/bin/env python3
"""Suggestions/Try chips removed entirely (user 2026-12-17): no UI,
no endpoint, no generator. Real engine skills loaded instead."""
import pathlib, re, sys
ROOT = pathlib.Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))
import features
html = (ROOT/"public/index.html").read_text()
assert html == (ROOT/"deploy-vercel/index.html").read_text()
for bad in ("suggestion", "try-row", "try-above", "sourcePrompts",
            "loadSuggestions"):
    assert bad.lower() not in re.sub(r"data:image[^\"]+","",html).lower(), bad
assert not re.search(r"(?<![A-Za-z])Try:", re.sub(r"data:image[^\"]+","",html))
app_src = (ROOT/"app.py").read_text()
assert "/api/suggestions" not in app_src and "kilo_suggestions" not in app_src
assert not hasattr(features, "kilo_suggestions")
assert not hasattr(features, "fallback_suggestions")
# real skills embedded per engine
vic = features.ai_skill("vic"); lite = features.ai_skill("lite")
assert "vic-story-scripts" in vic and "make-vic-video" in vic
assert "first sentence" in vic.lower() and "loophole" in vic.lower()
assert "vic-engine-lite" in lite and "Directing playbook" in lite
assert features.engine_skill_names("vic") == ["vic-story-scripts", "make-vic-video"]
assert features.engine_skill_names("lite") == ["vic-engine-lite"]
print("suggestions removed + real engine skills loaded OK")
