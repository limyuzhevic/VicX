# Vic Engine Lite — AI Skill Guide ⭐ READ THIS FIRST

You are working in **Vic Engine Lite**: a from-scratch **C++17** engine that
renders Roblox R6 story Shorts (540×960 or native 1080×1920 full-screen, **30fps**) with its own software
renderer (**VicCpp**). No Blender, no Node, no Python runtime. This file
teaches you the whole kit so you can make videos and extend it correctly.

> **Small-context rule:** before reading lots of code, run
> `./build/vic-lite vicbots summary` (tiny context summary) and
> `./build/vic-lite vicbots check` (finds tiny bugs). `vicbots fix`
> auto-fixes the safe ones. Only read engine source when you must change it.

---

## 1. Golden rules (do not break these)

1. **Run everything from the repo root.** Paths (`templates/`, `library/`,
   `characters/`) are resolved from the current directory.
2. **C++17 only for the engine.** Python is only for setup/fetch tools
   (`setup_assets.py`, `tools/*.py`). Three.js is only the preview viewer.
3. **30fps default.** `--fps N` exists; do not change the default.
4. **Real R6, exact proportions.** Torso 2×2×1 studs, arms/legs 1×2×1 flush,
   head 1.2×1.2 barrel. **Never widen/chunkify the mesh** — that made it look
   wrong before. Mesh: `assets/roblox_r6/` (Sketchfab "Roblox r6" by
   mrduckys, CC-BY-4.0 — keep the credit in README/LICENSE).
5. **Secrets never leave the machine.** Open Cloud key lives in `keys.env`
   (git-ignored). Never print it, commit it, put it in argv/logs/chat.
   `vicfet` needs **no** API key — keep it that way.
6. **`library/` cache is git-ignored** (textures, accessory meshes, body
   atlases, generated characters). It ships in the Release `assets.zip`,
   installed by `setup_assets.py --fetch-assets`. Don't commit it, don't
   delete it to "clean up".
7. **Reuse before creating.** If a character/set/template/effect already
   exists in `library/`, reuse it by name. Creating saves it for later.
8. **Prove it, don't claim it.** After a render, check the mp4 with
   `ffprobe` (540×960, 30/1 fps, duration) and look at a frame. After code
   changes run `sh tests/test.sh` — it must print `ALL TESTS PASSED`.
9. **Flagship ≠ Lite.** Vic Engine (Blender/Cycles) is the best version;
   Lite is the fast free one. Don't oversell Lite as equal, don't talk it down.
10. **Safe fixes only.** Never delete user creations, never overwrite a
    saved template/character without `--force`/explicit ask.

## 2. Install + first video

```sh
python3 setup_assets.py --fetch-assets   # once: textures/accessories/library from Release
python3 setup_assets.py --check          # verify assets are installed
cmake -B build && cmake --build build    # needs C++17 compiler, CMake, ffmpeg, libpng
./build/vic-lite render examples/10sec-demo.json --out out/demo.mp4 --quality high
ffprobe -v error -show_entries stream=width,height,r_frame_rate -of csv=p=0 out/demo.mp4
```

Quality presets: `fast` (no shadows) · `balanced` (default) · `high`
(2× SSAA, soft shadows — use for finals) · `ultra` (high + ground studs).
`--threads N`, `--renderer old` (legacy painter, fallback only).
**Full-screen + captions:** `--fullscreen` (native 1080×1920, scene fills
every edge, no letterbox/caption bar) or `--resolution 1080x1920`.
Captions are burned into the frames by `engine/captions.*` (chunked
phrases, spoken-word highlight, outline, backing pill, safe area):
`--captions vic|karaoke|bold|minimal|off`, or in the script
`"fullscreen": true, "captions": {"style":"vic","highlight":"#ffe600",
"position":"lower","words_per_chunk":4}`. Never add a subtitle sidecar
or a black caption bar — captions belong in the video.
`./build/vic-lite bench examples/jump-demo.json --frames 90` benchmarks VicCpp.

Voice is Kokoro TTS high-pitch af_heart (voice/, `sh voice/setup.sh` once;
render auto-syncs line durations to the real voice, blip fallback if not set up). For other TTS, generate a
wav externally and mux it over the mp4 with ffmpeg.

## 3. Making a video (the main workflow)

A video is one JSON script. Write it, check it, render it:

```json
{"title": "In this school, saying homework makes everyone jump",
 "template": "school",
 "cast": ["vic", "teacher", "mia"],
 "rule": {"trigger_word": "homework", "action": "jump", "who": "all"},
 "lines": [
   {"speaker": "teacher", "text": "Class! No homework talk!", "action": "wave"},
   {"speaker": "vic", "text": "Wait... homework?", "react": {"teacher": "fall"}},
   {"speaker": "mia", "text": "Homework homework!", "action": "dance"}]}
```

```sh
./build/vic-lite vicbots check                 # broken refs? bad JSON?
./build/vic-lite logic myscript.json           # action timeline sanity check
./build/vic-lite render myscript.json --out out/video.mp4 --quality high
```

Story recipe that works: **one funny rule** ("saying X makes everyone Y"),
4–7 short lines, someone says the trigger word, chaos, punchline. ~10–16s.
Title states the rule. Keep lines short — captions must be readable.

### Script fields
- `title` (string), `template` **or** `set` (template wins), `cast` (names).
- `rule` / `rules[]`: `{trigger_word, action, who}` — fires every time the
  word is said. `who`: `speaker` | `all` | `others` | a cast name.
- `lines[]`: `{speaker, text, action?, actions?[], react?{name: action}}`.
  `action` is a string or `{type, who, delay, duration, height, distance}`.
- Actions: `jump walk fall spin wave sit dance shake point grow shrink`
  (aliases: hop/bounce→jump, trip→fall, turn→spin, run→walk, hello→wave).
- Speaker/react names **must be in `cast`** (vicbots check catches this).
- `fullscreen` (bool), `resolution` ([w,h] or "1080x1920"), `captions`
  (style string, false, or object — see full-screen note above).

## 4. Cast / avatars (real Roblox R6)

35 characters: the 33 sheet cast (grandma, gary, fogg, doctor_suit, doctor,
dex, dad_rain, dad, ben, milo, mia, mayor, lunchlady, lily, kai, jax, ivy,
holly, rosa, remy, red, principal, pizza_guy, pip, nora, mrsclaus, mom,
zoe, theo, tess, teacher, skye, santa) **+ vic + secret_agent**.
Use names in `cast` (`secret-agent` also works). Definitions:
`characters/core-cast.json`; generated per-character JSON with real worn-item
asset ids: `library/characters/<name>.json`. Clothing = each character's
real classic shirt/pants template texture; hair/hats/glasses = real catalog
accessory meshes (`library/accessories/<id>.json`, fetched via Open Cloud).

```sh
./build/vic-lite avatars            # rebuild cast + sheet (Open Cloud + public APIs)
./build/vic-lite avatars --offline  # local definitions only, no network
./build/vic-lite sheet --demo-frame out/frame.png   # character sheet PNG
./build/vic-lite import-user builderman   # any Roblox avatar -> library/characters/
python3 tools/fetch_textures.py     # real shirt/pants textures (Open Cloud)
python3 tools/fetch_accessories.py  # real accessory meshes (Open Cloud)
```

Missing texture/mesh = shaped-box/flat fallback, render still works;
`vicbots check` lists what's missing and how to fetch it.

## 5. Sets + templates

16 built-in templates in `templates/`: school, crosswalk, town-square,
beach, castle, space, candy, jungle, city, spooky-school, hospital,
pizza-shop, house, park, snow, lava. AI-created ones live in
`library/templates/` and are reused forever. Plain sets live in `sets/` +
`library/sets/`. A script picks any of them with `"template"` or `"set"`.

```sh
./build/vic-lite templates                              # list all
./build/vic-lite template school                        # show + validate
./build/vic-lite create-template dragon-cave "dark cave with lava and gold"
./build/vic-lite templates-sheet                        # contact sheet PNG
python3 tools/fetch_template_props.py                   # Roblox items via Open Cloud
```

Template JSON (schema: `templates/schema.json`): `name` (= file name),
`display`, `emoji`, `sky` [top, bottom] hex, `ground` hex, `props[]`
`{kind, x, z, y?, w?, h?, d?, scale?, color?, roof?, accent?}`.
**Layout:** cast stands at z≈0.4; keep z<1 mostly clear, backdrop props
z=1.5–4.5, x=-4.5–4.5. Prop kinds are a fixed enum (building, school,
tree, car, crosswalk, desk, rocket, snowman, volcano, fireball, portal…)
— full list in `templates/schema.json`; unknown kinds fail validation.
Hand-writing a template JSON into `library/templates/` is fine; validate
with `vic-lite template <name>`.

## 6. Customization — create + save + reuse

When the story needs something that doesn't exist, **create it and save it**
so later videos reuse it by name:

```sh
./build/vic-lite create creature dragon "green dragon with gold wings"
./build/vic-lite create character robot "silver robot kid"
./build/vic-lite create set spooky "night lava set"
./build/vic-lite create-template pirate-ship "wooden ship, sea, treasure"
./build/vic-lite import-user <roblox-username>     # real avatar as character
```

Creations land in `library/characters|sets|templates/` and are picked up
automatically by name in scripts. Check first (`vicbots summary` lists cast
+ templates) so you don't duplicate an existing one.

## 7. vicfet — fetch Roblox stuff, NO API key

Public endpoints only (catalog search, economy details, thumbnails).
Use it when you need a marketplace item, a set built from items, or an effect:

```sh
./build/vic-lite search fireball                 # marketplace search
./build/vic-lite fetch "dragon wings"            # fetch + cache (or fetch <id>)
./build/vic-lite effect fireball                 # fireball portal lightning
                                                 # explosion magic snow hearts stars
./build/vic-lite fetch-set dragon-cave "dragon castle"
./build/vic-lite vicfet-list                     # cached items
```

Cache: `library/vicfet/` (metadata + thumbnail + procedural prop spec),
sets in `library/sets/`, effects in `library/effects/`. Effects are props:
`{"kind":"fireball","x":0,"y":2.2,"z":1.4}`. Raw mesh delivery needs Open
Cloud, so vicfet falls back to a name-guessed procedural prop — renders
never break. **Never add an API key to vicfet.**

## 8. Engine map (only read what you must change)

| Folder/file | What |
|---|---|
| `src/main.cpp` | thin CLI dispatch only |
| `engine/core.*` | config 540×960/30fps, script/set/cast loading, timing |
| `engine/viccpp.*` | **VicCpp** core renderer: rasterizer, z-buffer, thread pool, shadows, SSAA, quality presets |
| `engine/renderer.*` | old painter renderer (`--renderer old`) |
| `engine/logic.*` | actions/reactions/rule triggers, deterministic `stateAt(t)` |
| `engine/animation.*` | poses (bob, arm swing, face), camera sway |
| `engine/audio.*` | Kokoro voice + blip fallback |
| `voice/` | Kokoro TTS setup/models/cache (git-ignored), af_heart pitch ×1.18 |
| `engine/engine.*` | render pipeline (ffmpeg pipe), `create` |
| `engine/r6.*` + `r6_mesh.hpp` | real R6 rig/mesh, clothing textures (libpng) |
| `engine/avatars.*`, `avatar_render.hpp` | cast building, outfit/accessory dressing |
| `engine/accessories.*` | real accessory mesh loader/renderer |
| `engine/templates.*` | template list/validate/AI-create/sheet |
| `vicfet/` | no-key fetching system |
| `vicbots/` | InspectorBot/FixBot/SummaryBot (check/fix/summary) |
| `templates/` | 16 built-in set templates + schema |
| `characters/` | `core-cast.json` (35 cast), `cast.json` |
| `examples/` | demo scripts (10sec, jump, avatars, templates, vicfet) |
| `preview/` | Three.js viewer (vendored three.js, works offline) |
| `container/` | stripped Chromium headless shell + Xvfb virtual display |
| `tools/*.py` | fetch textures/accessories/template props, R6 mesh import |
| `library/` | git-ignored cache: characters/textures/body/accessories/… |
| `include/json.hpp` | vendored header-only JSON parser |

New CLI command? Add it in `src/main.cpp` + a module, document it here and
in README, add a test in `tests/test.sh`.

## 9. Preview + container (Chromium, virtual display)

```sh
./build/vic-lite preview examples/jump-demo.json  # exports preview/scene.json
python3 -m http.server 8000                       # then open /preview/
cd container && ./setup.sh                        # once: stripped chrome-headless-shell
./launch.sh file://$PWD/../preview/index.html out.png 540 960
./display.sh capture http://localhost:8000/preview/ out.png   # Xvfb :99
./bench.sh                                        # startup/capture timing
```

Container = real Chromium, only the needed parts (headless shell, locales
stripped, SwiftShader WebGL, no GPU needed) + Xvfb virtual display. The
browser binary is git-ignored; `setup.sh` downloads it. Don't rewrite
Chromium, don't commit the binary.

## 10. vicbots — tiny helper bots (use these first!)

```sh
./build/vic-lite vicbots summary          # 🧾 small context summary for an AI
./build/vic-lite vicbots check            # 🔍 InspectorBot: list tiny bugs
./build/vic-lite vicbots fix              # 🛠️ FixBot: auto-fix SAFE ones
./build/vic-lite vicbots check --json     # machine-readable
./build/vic-lite vicbots check --root <dir>
```

InspectorBot finds missing files/assets, bad JSON, broken refs (cast,
speaker, template, action, prop kind), template errors, missing
textures/meshes, non-executable scripts, .gitignore holes. FixBot only:
creates folders, chmod +x, repairs trailing-comma/BOM JSON, fixes typo
refs with one close match, adds a speaking character to cast, fills
template defaults, nulls dead thumbnail refs, appends .gitignore lines.
It never deletes, never edits engine code, never touches secrets.
Exit code 1 while errors remain. **Workflow: summary → check → fix →
check again → then work.**

## 11. Troubleshooting

| Symptom | Fix |
|---|---|
| Grey/flat characters, missing hats | `python3 setup_assets.py --fetch-assets`, then `vicbots check` |
| "unknown kind/action/character" | `vicbots check` names it; `vicbots fix` for typos, else create it (§6) |
| Script renders wrong set | `template` beats `set`; check spelling with `vic-lite templates` |
| Speaker invisible / not talking | speaker must be in `cast` |
| JSON parse error | trailing comma is common — `vicbots fix` repairs it |
| Preview blank | serve over http (module CORS), not file://; or use container capture |
| Render slow | `--quality balanced`, `--threads N`; `vic-lite bench <script>` |
| Assets zip hash mismatch | zip was rebuilt: update SHA in `setup_assets.py` + re-upload same bytes to Release |
| Open Cloud fetch fails | key in `keys.env`? (`ROBLOX_API_KEY=...`) — never print it |

## 12. Shipping changes

```sh
sh tests/test.sh        # must print ALL TESTS PASSED
./build/vic-lite vicbots check
```

Commit text files only — never `library/` cache, `build/`, `out/`,
`assets.zip`, `keys.env`, container browser binary. Assets changes go in a
new Release zip + updated SHA in `setup_assets.py`. Update README + this
SKILL.md when you add commands/features. Keep R6/accessory credits.
Discord: https://discord.gg/Vt2Gv4EPs

## Directing playbook (learned from roblox-shorts v3.8, adapted — not its engine)
- **Pace:** ~1 shot/second, typical shot 1.0-1.4s, never hold framing >2.5s
  except final payoff. Cut on phrases/words, not sentences: a 3s line gets
  2-3 sub-shots (wide -> close -> insert/reaction). First 3s: 2-3 changes,
  show the rule happening on a person, never an empty set.
- **Every shot:** something visibly happens (verb), one clear subject big on
  phone, a reason for the framing. "Stands and talks" is not a shot.
- **Camera:** vary distance/height/side every cut, never two wides in a row;
  slow push-in on ~half the shots; close-up = head ~half frame width, face in
  upper half clear of captions; low angle = big/scary/power, top-down =
  small/lost/papers; falling/flying = camera still+wide so they cross frame.
- **Acting/faces:** nobody frozen — idle breathe/look, talk gestures, pop
  squash on cut-in, reaction face on the key word, build neutral->oh->scared
  ->scream (don't open biggest). Falls/jumps are one continuous arc across
  cuts, land with squash+bounce+reaction.
- **Places:** new place every 2-4 lines / 5-8s, first shot wider, places
  dressed full (6-10 belonging props + sign naming it), last line may return
  to first place (loop). Colour mood carries story (night/danger/memory).
- **Things carry story:** named object is in frame when named; punch word
  gets literal insert proof; signs/cards carry facts (rule, number, name).
- **Captions:** 1-3 words at a time (default chunk 3), key/rule word
  highlighted yellow every time, faces out of caption band, counted numbers
  big. One caption style per video.
- **Sound:** voice + music from frame 1, music well under voice; one SFX per
  visible event on its frame, never louder than voice, min 0.18s apart.
- **Script shape:** line 1 = whole premise as fact; 2-3 quick proofs;
  escalating encounters (scale/authority/count); list of three = 3 tightening
  shots; twist reuses premise; end on twist or comment question. Sentences
  3-10 words, ~4 words/sec, no pause >0.15s. Followable with sound off.
