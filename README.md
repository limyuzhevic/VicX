# VicX beta — full working app (local)

Rebuilt from the ground up (2026-12-15). Not a UI preview: real backend +
dataset on this computer.

## Stack (what is what)
- **React frontend:** React 18 UI in `public/index.html`, modern black theme,
  mobile + desktop. No-build setup: React/ReactDOM/Babel-standalone are
  vendored in `public/vendor/` (downloaded once from unpkg, MIT), so the app
  runs offline with the single command below — no npm install, no Vite build.
- **Python backend + worker:** `app.py` (stdlib http.server + sqlite3) —
  accounts, approval, chats, jobs, and it runs Vic Engine
  (Python/Blender, Cycles GPU) or Vic Engine Lite (C++ fast, local).
  Old Vic Engine Light is deleted and not in VicX.
- **C++ helper:** `cpp/media_probe.cpp`, compiled with g++ to
  `data/bin/media_probe`; the worker runs it on every finished video to
  verify MP4 duration/dimensions/size (result in the job log).

## Run (one command)
```
python3 app.py
```
Then open http://127.0.0.1:8765 — first screen is the VicX picture + login /
get-an-account. Owner approval page: http://127.0.0.1:8765/admin
(admin password in `data/ADMIN.txt`, chmod 600, or set `VICX_ADMIN_PASSWORD`).
Env: `VICX_PORT`, `VICX_HOST`, `VICX_DATA_DIR`, `VICX_VIC_ENGINE`.

## What's real
- **Dataset on this computer:** SQLite `data/vicx.db` (users, applications,
  sessions, chats, messages, render_jobs), proof pictures in `data/proofs/`,
  job scripts/logs in `data/jobs/<id>/`.
- **Accounts:** username + Gmail + password (PBKDF2-hashed), one account per
  username/Gmail, secure HttpOnly session cookies, rate limits, salted IP-hash
  anti-abuse signal (counted, not a hard block — shared IPs stay usable).
- **Verification code — atlas personally sends it:** real 6-digit code,
  stored hashed, 15-min expiry. Signup/resend queues an entry in the
  `verification_outbox` DB table + `data/verification_outbox.jsonl`
  (username, Gmail, code, expiry, `pending_send`). UI says "atlas will
  personally email your code from vicx@muse.ai". Muse sends each one
  personally via Muse Mail, then marks it sent:
  `python3 tools/check_verification_outbox.py` (list pending, with ready
  email subject/text) and `python3 tools/mark_verification_sent.py <id>`.
  Resend button creates a fresh code + new outbox entry. Proof picture +
  owner approval still follow verification.
- **Owner approval:** subscription-proof picture upload (PNG/JPG/WebP, ≤5 MB,
  magic-byte checked) → status `pending`, login blocked (403) until approved.
- **✅ VicVerify (automated verification bot):** `vicverify.py` +
  `tools/vicverify.py` daemon (systemd `vicx-vicverify.service`, swept by
  MiniBot/VicGuard/watchdog). On proof upload it checks the account
  (email code verified, Gmail alias duplicates, IP-hash abuse), the
  picture (real image, SHA-256 fingerprint — same picture reused by
  another account = fraud decline, edited/low-res signals), then AI
  vision (OCR rules if tesseract is installed, else Kilo vision strict
  JSON: platform/channel/Subscribed state). Server-side decision:
  clearly subscribed → auto-accept; clearly not / wrong channel /
  reused proof → auto-decline (re-apply); **unsure → applicant is asked
  to send a clearer picture again (up to 2 resubmits)**; still unsure,
  AI down after one retry, or abuse flags → owner manual queue at
  `/admin`. Never fake-accepts. Every decision is logged in
  `vicverify_decisions` + shown on the Admin VicVerify card (counts,
  recent decisions, heartbeat); owner notified of every decision
  (SMTP/Zapier/Discord webhook). Settings in Admin → API keys:
  auto-check on/off, VicVerify channel names (default notvicbread/vic
  bread/vic_bread/vicbread), accept/decline confidence thresholds,
  owner notify email, Discord webhook. Manual:
  `python3 tools/vicverify.py --once|--status`.
- **Kilo Code AI chat:** real AI replies via Kilo legacy gateway
  `https://api.kilo.ai/api/gateway/chat/completions`, model `kilo-auto/free`
  (server-side only). Works with no key (free limit); owner can paste a Kilo
  Code API key at **login as vic → Admin → Owner settings → Kilo Code API key
  → Save keys** (masked, `data/secrets.json` chmod 600, or env `KILO_API_KEY`;
  model env `KILO_MODEL`). Decluttered black chat: one input, only Send;
  Every video uses Vic Engine (Blender, Cycles GPU); say "make the
  video" to queue a render. AI rate limit 30/hour/user.
- **Chat app:** mobile (hamburger sidebar) + desktop; chats rename/delete/new,
  persisted; rule ideas (Santa hears you / Backwards Tuesdays / mayor says
  quiet) + free-text "tell it what to make".
- **Engines auto-detected on this computer:** Vic Engine (Blender +
  Kokoro) and Vic Engine Lite (C++). Picker offers vic/lite only —
  no old Light engine.
- **Render jobs — Colab GPU, CPU-cores fallback when GPU is full:**
  persisted jobs, one at a time, statuses
  `queued_colab_gpu → rendering_colab_gpu → done` (or `running_cpu` on
  fallback). Each job generates a ready-to-run Colab notebook
  `data/jobs/<id>/vicx-job-<id>.ipynb` (+ `.py`) via `colab_render.py`:
  clones Vic Engine, fetches assets, installs Blender/deps, renders
  Cycles GPU, prints `VICX_JOB_DONE {...}` and
  downloads `out.mp4`. **There is no Colab API — Muse operates Colab in
  the browser** (operator loop below). Finished video appears **below the
  chat**, playable, with **Download** and **Save to Pictures**; the job
  card shows backend (☁️ Colab GPU), stage, and queue
  message. Kaggle path remains available with
  `VICX_RENDER_BACKEND=kaggle` (blocked on phone verification, see below).
- **VicBots pipeline** (`vicbots.py`): every make-video job is run by
  named mini-bots shown in the chat Thinking/Ran panel — 🤖 VicBot-Main
  (plan) → 📝 ScriptBot (script) →
  🎙️ KokoroBot (voice) → 🎬 RenderBot (**installs Vic Engine
  first** in the notebook: clone + fetch assets + deps, verified with
  `VICBOT_INSTALL_DONE`, then renders) → ✅ CheckBot (verifies video
  size/format/duration). Notebook prints `VICBOT <Bot> <step>` markers
  in the same order.

### Colab operator loop (Muse)
Muse's scheduled check runs this loop for pending jobs:
1. `python3 tools/check_colab_jobs.py` — pending Colab jobs as JSON
   (notebook path, engine, waiting time). Empty = nothing to do.
2. Open Colab signed in as the owner, set runtime to **GPU (T4)**, upload
   the job notebook, Run all. Optionally
   `python3 tools/mark_colab_rendering.py <id>`.
3. **Real engine only — no interim/placeholder video.** While the job
   queues/renders the chat shows status only (Worked-for events); no
   video card exists until the real GPU final lands. The notebook
   clones `https://github.com/limyuzhevic/Vic-engine`, reads its
   `.claude/skills/make-vic-video` + `vic-story-scripts` SKILL.md and
   `bounce/STORY_PIPELINE.md` (logs `VICX_SKILL_READ`), installs
   Blender 5.3.1/deps, fetches SHA-checked assets, stages, runs
   `make_video.py check`, voices with Kokoro, renders
   `make_video.py hd --renderer cycles-gpu`.
   **GPU full/unavailable** (no GPU runtime, notebook prints
   `VICX_GPU_FULL`, or queue too long):
   `python3 tools/mark_colab_gpu_full.py <id> (GPU unavailable only); notebook/render error with GPU available: tools/mark_colab_failed.py <id> "<reason>" — job fails honestly, refund, Retry, never stuck rendering` — the job **fails
   honestly**, quota refunded, user told no video was made. Same if a
   job waits longer than `VICX_COLAB_GPU_WAIT` seconds (default 600).
   Suggestions/Try chips were removed entirely (2026-12-17).
4. On `VICX_JOB_DONE`, retrieve `out.mp4` (browser download from
   `files.download`, or Drive) and run
   `python3 tools/complete_colab_job.py <id> <path-to-out.mp4>` — copies
   it to `data/jobs/<id>/colab-output.mp4`, marks the job done
   (backend `colab_gpu`), video appears below the chat.

Proven 2026-12-15 on free Colab T4: Vic Engine Cycles GPU preview
~1.4 s/frame, full demo 9.4 min, `out.mp4` downloaded via browser.
Operator-dependent: actually running the notebook in Colab and retrieving
the MP4 (no direct API); custom-script staging in the notebook is the
engine's skeleton plan (one beat per sentence) until staged properly.

## Honest limits / needs external config for public launch
1. **Colab execution is Muse-operated, not an API** — jobs wait in
   `queued_colab_gpu` until Muse's operator loop runs the notebook in
   the browser and retrieves the MP4; GPU-full/timeout fails the job
   honestly with quota refunded — no placeholder/CPU video ever.
   Kaggle remains blocked on phone verification (evidence below).
2. **Verification emails depend on atlas's sending loop** — codes queue in
   the outbox until Muse personally sends them from vicx@muse.ai and
   marks them sent (tools above). 15-min expiry starts at signup, so
   sending must be prompt; resend if expired.
3. **Public hosting** not done (fixed later, per owner): this binds
   localhost. Going public needs a host with persistent disk + HTTPS
   (Vercel serverless alone can't hold the SQLite dataset/proofs).
4. Screenshot proof is a soft gate (fakeable); owner review is the real gate.
   Delete proof pictures after review if you want (files in `data/proofs/`).

## Test
```
python3 ~/workspace/vicx-app/tests/test_e2e.py
```
Temp dataset: signup → code via verification outbox + tools → proof → login blocked → admin approve → login →
chat → Vic job queued_colab_gpu (status only, no video) → simulated GPU-full → honest failure + refund →
second Vic job (legacy engine=light request, forced to Vic Engine) → operator checker/rendering/complete tools → done (backend colab_gpu). Test data deleted after; the Vic test job
also creates `bounce/clips/vicx_job_<id>` inside Vic Engine (harmless).

## Kaggle test evidence (2026-12-15)
- Access proven: datasets list + profile list (account `viclimvic`).
- Tiny private GPU kernel `viclimvic/vicx-test-1797295950` pushed OK
  (machineShape NvidiaTeslaT4, private, internet on) but stayed `queued`
  ~27 min without starting; a CPU tiny kernel also stayed queued ~15 min.
  Both were then deleted via DeleteKernel and verified gone (profile list
  search empty; status then 403 `kernels.get` denied).
- So push/status/output/delete plumbing is proven, but kernel EXECUTION is
  not yet: likely Kaggle phone verification is required to run
  internet/GPU kernels, or a long GPU queue. Owner action: verify phone
  number on Kaggle, then re-run a tiny job. Until a kernel completes and
  an engine MP4 downloads, Kaggle jobs fail honestly (no preview).

## Security / what is NOT in this repo
Runtime data lives in `data/` and is gitignored: SQLite database, admin
password (`data/ADMIN.txt`), subscription-proof pictures, verification
outbox (contains live codes), job outputs/logs, compiled binaries. No
tokens or passwords are in the code; Kaggle auth is via the owner's
secure connector, email/admin secrets via environment variables
(`VICX_ADMIN_PASSWORD`, Resend/SMTP env). The hero picture is embedded
in `public/index.html` as a data URI.

## Hub (▦): Sets, Characters, My Videos + chat below
- **Hub icon** in the sidebar and top bar opens the Hub: clickable cards on
  top — 🎬 **Sets**, 🧍 **Characters**, 📦 **My Videos** — with the same AI
  chat below it. Only the Hub grid / chat scroll; Liquid Glass black/white.
- **Sets** (scenes, split neatly from characters): 10 built-in sets (Town
  Square, School, Spooky School, Beach, Snow Town, Castle, Space Base,
  Candy Land, Jungle, City Street) + the user's own AI-made sets, searchable
  grid with emoji, colours and props. Tap to select for the next video.
- **Ask AI to make a set:** type in the chat "make a spooky school set" —
  Kilo designs set JSON (name, description, emoji, colours, props, layout,
  mood), saved per-account (`custom_sets`), auto-selected, shown in the grid.
  Themed fallback builder if the AI is busy/off. Also `POST /api/sets/ai`.
- **3D set viewer:** tap a set to open it in a lightweight game-engine
  viewer (`public/vendor/vicx3d.js`, ~28KB, no downloads): native
  **WebGPU** instanced renderer with honest **WebGL fallback** badge, plus
  a tiny embedded **WebAssembly** module (placement hashing + character
  bounce) with a WASM ✓ badge. Procedural blocky Roblox-style scene from
  the set JSON (ground/studs, props as houses/trees/rocket/lava/…, cast
  placeholders, mood sky). Drag to turn around, pinch/scroll zoom,
  two-finger/right-drag pan, auto-rotate toggle, reset view, back to Hub.
- **Tell AI to edit/delete a set:** in the viewer chat or main chat —
  "edit it: make it night / add lava" (`POST /api/sets/edit`, Kilo with
  keyword fallback) updates the set JSON and the 3D scene re-renders live;
  "delete it" (`POST /api/sets/delete`) deletes custom sets. Built-in sets
  are never changed for everyone: editing one saves your own copy, deleting
  one hides it for your account only (`hidden_builtin_sets`, restore button
  in the Hub / `POST /api/sets/unhide`).
- **Characters:** imported Roblox avatars in their own grid; import by
  username/link inside the Hub, tap to add/remove from the cast (up to 6),
  delete. **My Videos:** finished videos with Download / Save to Pictures.
- **Customization library (create once, save, reuse):** when a script
  needs a set/character/creature/prop that is not in the user's library,
  the AI declares it (`needs` in the `vicx-action` block, or a
  `vicx-needs` block at script stage; a deterministic script scan is the
  safety net), VicX AI-creates a Vic Engine customization JSON spec
  (Kilo, deterministic fallback builder), and saves it per-account:
  sets in `custom_sets` (+`slug`/`spec_json`), characters/creatures/props
  in `custom_characters`/`custom_creatures`/`custom_props`
  (`UNIQUE(user_id,slug)`, `use_count` bumps on reuse — never recreated).
  Hub gains 🐉 Creatures + 📦 Props tabs and AI-made characters;
  `GET /api/hub` returns them + `library` names (also injected into the
  AI system prompt so it reuses exact saved names).
  `POST /api/library/ai` creates/reuses directly;
  `POST /api/library/<kind>/<id>/delete` deletes. Jobs carry
  `customization_json`; the Colab notebook installs specs into
  `customization/library/<kind>/<slug>.json` in the cloned Vic Engine,
  validates (`customization.py validate`, asserted) and builds them
  before rendering. Direct chat: "make a dragon creature" creates+saves.
- **Selection chips** (🎬 set, 🧍 cast) sit above the chat bar, persist
  server-side per account (`hub_prefs`), and are passed into render jobs:
  script gets Set/props/layout + cast, notebook gets `VICX_SCENE_SET` /
  `VICX_CAST` (+ `/content/vicx_scene_set.json`, `vicx_cast.json`).
  Gates/quota unchanged; other accounts' sets/characters are unreachable.

## Import characters (Roblox Open Cloud) + work.ink 24h key + owner/admin
- **Owner account `vic`**: seeded only when `VICX_SEED_OWNER_PASSWORD` env is
  set at startup (only the PBKDF2 hash is stored). No verification code, no
  proof picture, no approval, permanent 24h-key bypass, GPU priority
  (jobs jump the queue), admin rights. Never hardcode its password.
- **Owner settings (Admin page)**: paste Roblox Open Cloud API key
  (`legacy-asset:manage`, create at create.roblox.com/dashboard/credentials,
  IP allowlist 0.0.0.0/0), work.ink key-system link, optional link ID/API
  key, owner usernames, owner-bypass toggle. Saved only in
  `data/secrets.json` (chmod 600, gitignored, never shown back/logged);
  env overrides `ROBLOX_OPEN_CLOUD_API_KEY`, `WORKINK_API_KEY`,
  `WORKINK_LINK_URL`, `WORKINK_LINK_ID`. Test buttons check both services.
- **⬇ Import button** (chat app): paste a Roblox profile link
  (`roblox.com/users/<id>/profile`) or username → public avatar fetched
  (wearing assets, body colors, scales, thumbnail), saved per-account as a
  Vic Engine set JSON (`imported_characters` table + `data/imports/`).
  With the Open Cloud key, accessory/shirt/pants/face items download via
  the legacy-asset endpoint; without it they are honestly marked pending.
  Pick an imported character in the chat — it is passed into the job
  script/notebook (`character.json`, `VICX_CHARACTER_SET`).
- **work.ink 24-hour key gate**: approved accounts are locked after 24h.
  Locked screen: "Get key" opens the owner's work.ink key-system link
  (set its destination back to VicX with `?hash={TOKEN}`), paste the key,
  backend verifies server-side via
  `GET https://work.ink/_api/v2/token/isValid/<token>?deleteToken=1`
  (single-use; link ID/IP checked when returned), unlocks 24h, stores only
  the key hash. Countdown shown in the top bar. If work.ink is not
  configured the gate says setup is needed — no fake unlock (owner bypass
  excepted, default ON for admin/owner usernames).
- **Admin panel**: all users (Gmail, status, unlock expiry, jobs, last
  login, characters count), approve/reject, ban/unban, timeout
  1h/24h/7d with reason (auto-expires, message shown), delete user,
  reset unlock, grant/revoke priority. Every action logged in
  `admin_actions`. Job queue: owner > priority > FIFO.
- Tests: `python3 tests/test_features.py` (mocked Roblox + work.ink).

## Public hosting (Vercel frontend + backend on Muse's computer)

Approved by owner 2026-12-15. Architecture:

```
Browser -> Vercel (deploy-vercel/, static UI)
             /api/* rewrite -> https tunnel -> backend 127.0.0.1:8765 (this VM)
```

Same-origin through the rewrite, so session cookies are first-party
(`HttpOnly; SameSite=Lax; Secure`). Cross-origin mode is also supported:
set `window.VICX_API_BASE` in `public/config.js`, `VICX_CORS_ORIGINS=<exact
frontend origin>` and `VICX_COOKIE_SAMESITE=none` on the backend.

Run/restart (backend + tunnel; both must stay up or the site is down):

```bash
tools/run_backend.sh    # env: TRUST_PROXY, cookie flags, 5/day limit
tools/run_tunnel.sh     # prints the public https URL
```

Tunnel notes: Cloudflare quick tunnel is blocked by this VM's egress proxy
(`api.trycloudflare.com` 403/TLS intercept); SSH tunnels (localhost.run,
serveo) and localtunnel raw TCP are blocked too. Working tunnel is
Tunnelmole (websocket through the proxy CONNECT; client in
`~/workspace/tools/lt`, rebuild with `tools/setup_tunnel.sh`). The free
tunnel URL **changes on every restart** — update the one destination line
in `deploy-vercel/vercel.json` and redeploy the frontend.

Server-side enforcement (never UI-only): approval/ban/timeout/work.ink
unlock checked on chats/jobs/import/characters/video APIs; admin APIs
owner/admin only; **5 videos per user per rolling 24h** (`VICX_DAILY_VIDEO_LIMIT`,
owner exempt, priority still 5) with reset time in the error and
`video_quota` in `/api/me` + `/api/jobs` for the UI counter; CSRF
`X-VicX-Client: 1` header required on all POSTs; CORS exact-origin
allowlist; per-client-IP rate limits (real IP via `X-Forwarded-For`,
`VICX_TRUST_PROXY=1`) on login/signup/verify-code/resend/unlock/import/
messages; public `/api/health` is minimal (detail admin-only); job/engine
responses contain no server paths or logs; secrets/hashes/codes never in
responses. Tests: `python3 tests/test_hosting.py`.

## Run in background (supervised, no chat open needed)

```bash
tools/install_services.sh   # install+start systemd units (PID 1 parent)
tools/watchdog.sh           # health-checks backend+tunnel every 20s, auto-restarts
python3 tools/minibot.py    # mini-bot: sees errors, fixes them itself
```

**Mini-bot** (`tools/minibot.py`, systemd `vicx-minibot.service`;
mutual supervision — it restarts the watchdog via systemd): every 15s checks backend,
tunnel, live site, DB, watchdog, VicMod Discord bot, Colab render queue
and verification outbox. Auto-fixes with cooldowns: restart
backend/tunnel/watchdog/Discord bot, stuck Colab job → `gpu_full`
CPU-cores fallback, stuck local job → requeue + backend restart, stale
verification claims released, expired/duplicate codes purged. Pure
stdlib, no Muse/AI usage. Status in `data/minibot-status.json` (Admin →
Analytics → 🤖 Mini-bot watchdog card), log in `data/minibot.log`.
`--once` runs one cycle, `--status` prints last status,
`MINIBOT_DISABLE_FIXES=1` = check+log only.

Units in `tools/systemd/` (`vicx-watchdog`, `vicx-minibot`, system
units parented to PID 1, `Restart=always`; see `tools/systemd/README.md`).
Agent/cron-session-spawned processes are killed when the session ends
even with setsid/nohup (killed VicX + VicMod bot 2026-12-16/17), so
supervision must live in systemd, never in a chat/cron session. A VM
replacement wipes `/etc/systemd/system` — rerun
`tools/install_services.sh` once to reinstall from `tools/systemd/`.
Render queue state is in SQLite, so queued Colab jobs and
the operator loops continue without any chat open. Honest limit: when
the tunnel restarts its URL changes — `run_tunnel.sh` auto-updates
`deploy-vercel/vercel.json` locally, but pushing that to GitHub/Vercel
still needs the owner's approval card, so the live site can point at a
dead tunnel until that push is approved.

Deleting a chat also deletes its render notebooks/jobs/videos:
queued/rendering jobs are cancelled, local job dirs and notebook files
removed, Kaggle kernels deleted, and Colab Drive notebooks queued in
`notebook_deletions` for the operator (`tools/check_notebook_deletions.py`,
Colab has no delete API).

## Admin analytics + verification anti-abuse (2026-12-16)

- **Analytics** (`GET /api/admin/analytics`, owner session only, shown at
  the top of Admin): users total/approved/pending/banned, signups
  today/7d (Asia/Seoul), videos today/total/done/failed, queue length,
  GPU vs CPU jobs, work.ink unlocks today/total (logged in
  `unlock_events` on every successful verify), AI messages, imports,
  top users, 14-day bar chart, backend-address status.
- **One code per signup, auto-sent once**: a new code supersedes any
  older pending one for that account/email in the same transaction;
  existing duplicates are deduped to the latest. The code is valid
  30 min. Asking again during the 30-min cooldown
  (`VICX_CODE_COOLDOWN_SEC`) gets "Code already sent — check your
  email 📧 (and the spam folder)"; asking again while cooling down
  (2 blocked asks, `VICX_CODE_LOCK_STRIKES`) locks that email for
  24h (`VICX_CODE_LOCK_SEC`), max 3 sends per rolling 24h per email
  (`VICX_CODE_MAX_PER_DAY`), IP guard at a higher threshold so shared
  IPs stay usable. Blocked asks queue nothing and never invalidate
  the code already emailed. Repeat offenders already in the DB
  (>=3 codes/24h for one email) start locked. Signup also has a
  honeypot field + too-fast-form timing check. The sender claims
  atomically (`pending_send -> sending` in
  `tools/check_verification_outbox.py`; `mark_verification_sent.py`
  only transitions pending/claimed), so two sender runs cannot email
  the same code twice. Tests: `tests/test_analytics_abuse.py`,
  `tests/test_verification_spam.py`.

## Stable backend address

Current free Tunnelmole URL changes on tunnel restart. The watchdog
now detects address changes, self-checks local/tunnel/live health
(`tools/health_check.sh` -> `data/health-status.json`), and flags
`data/NEEDS_REDEPLOY.txt` when the live site points at a stale
tunnel — but pushing `vercel.json` still needs owner approval, so
this is **not** fully stable yet.

Truly stable free route: **ngrok free dev domain** (assigned to the
account, never changes; limits 20k requests/mo + 1GB/mo, browser
warning page for direct visits — API rewrites unaffected). Owner
action: create a free account at ngrok.com, copy the authtoken,
paste it in Admin -> Settings -> ngrok authtoken, Save. Then
`tools/run_ngrok.sh` (watchdog prefers it automatically) serves the
backend on the static domain; one final `vercel.json` push, then
restarts no longer break the site. Note: ngrok binary download was
proxy-blocked (403) on this VM when checked 2026-12-16, so the
binary may need another install route; the script exits honestly
if it is missing. Alternatives evaluated: Cloudflare named tunnel
(free but needs your own domain on Cloudflare DNS), Tunnelmole
reserved subdomain (paid, ~$9.99/mo), Vercel serverless migration
(would move dataset/secrets off this computer and break the
Colab/Kaggle operator + personal-email loops — not done).

## Direct email auto-send + Sign in with Google (2026-12-16)

- **Resend auto-send**: Admin -> Settings -> Resend API key. When saved,
  verification codes send instantly server-side via `api.resend.com`
  (urllib honours the VM egress proxy), no Muse approval card; the
  **Test email** button actually sends a test message to an address you
  enter. Without a key, codes fall back to the Muse Mail outbox.
  Note: Resend's `onboarding@resend.dev` test sender only delivers to
  the Resend account owner's email — verify a domain in Resend and set
  Mail-from to send codes to everyone.
- **Sign in with Google** (Google Identity Services button on the login
  page): the browser gets an ID token, the backend verifies it
  server-side via Google's tokeninfo endpoint (audience must equal the
  configured client ID, issuer + expiry + verified email checked).
  Google users STILL verify an email code once: a new Google account or
  the first Google link on an existing account queues + auto-sends one
  code (Resend direct, Muse Mail outbox fallback, one-code anti-spam
  guard; a still-valid code is reused, never resent) and requires code
  entry before the proof/approval flow — or before login if already
  approved (entering it links Google and logs straight in). Already
  code-verified + approved Google accounts log in normally, no code
  each time. Subscription-proof picture + owner approval still required
  for new accounts. Pending/rejected/banned/timed-out accounts stay
  gated exactly as with password login.
  Setup: Google Cloud Console -> APIs & Services -> Credentials ->
  Create OAuth client ID -> **Web application**; Authorized JavaScript
  origin `https://vicx-pi.vercel.app` (add `http://127.0.0.1:8765` for
  local testing); paste the client ID in Admin -> Settings ->
  Google Sign-In client ID -> Save keys. Until then the login page
  honestly shows setup-needed and no Google button. Tests:
  `tests/test_google_auth.py` (mocked tokeninfo), `tests/test_direct_mail.py`.

## 💬 Join the Discord

Come hang out in **VicMod** — announcements, leaks/teasers, video ideas, showcase, help, and updates for Vic Engine and VicX:

**https://discord.gg/Vt2Gv4EPs**

## 🛡️ VicGuard (security mini-bot)

`vicguard.py` + `tools/vicguard.py` (daemon, started by the watchdog,
every `VICGUARD_INTERVAL` sec, default 900): checks secrets-file perms
(0600), data/secrets not in git or deploy folders, admin endpoints
refuse unauthenticated probes, rate limits/login lockout present,
backend/tunnel/live/watchdog/mini-bot/Discord bot connected, DB
integrity, configured-service **booleans only** (work.ink, mail,
Google, Kilo, Open Cloud, ngrok), and required files/frontends in
sync. Safe auto-fixes: chmod 0600, restart dead backend/watchdog/
mini-bot/Discord bot (cooldowns). Each cycle the **redacted** status
(no secret values, emails or codes — ever) goes through the Kilo
free-model fallback chain for a risk/action summary (local summary if
Kilo is busy). Status: `data/vicguard-status.json`, shown as the
🛡️ VicGuard card in Admin → Analytics; log `data/vicguard.log`.
Manual: `python3 tools/vicguard.py --once|--status`.
