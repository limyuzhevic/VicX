# VicX beta — full working app (local)

Rebuilt from the ground up (2026-12-15). Not a UI preview: real backend +
dataset on this computer.

## Stack (what is what)
- **React frontend:** React 18 UI in `public/index.html`, modern black theme,
  mobile + desktop. No-build setup: React/ReactDOM/Babel-standalone are
  vendored in `public/vendor/` (downloaded once from unpkg, MIT), so the app
  runs offline with the single command below — no npm install, no Vite build.
- **Python backend + worker:** `app.py` (stdlib http.server + sqlite3) —
  accounts, approval, chats, jobs, and it runs the engines (Vic Engine is
  Python/Blender, Light is Node; Python is what actually drives both).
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
Env: `VICX_PORT`, `VICX_HOST`, `VICX_DATA_DIR`, `VICX_VIC_ENGINE`, `VICX_VIC_LIGHT`.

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
  magic-byte checked) → status `pending`, login blocked (403) until the owner
  approves/rejects at `/admin` seeing Gmail + picture.
- **Chat app:** mobile (hamburger sidebar) + desktop; chats rename/delete/new,
  persisted; rule ideas (Santa hears you / Backwards Tuesdays / mayor says
  quiet) + free-text "tell it what to make".
- **Both engines auto-detected on this computer:** Vic Engine
  (Blender + Kokoro — ready) and Vic Engine Light
  ( code + 38 sets present; Node render deps
  NOT installed yet). Status shown honestly in the picker.
- **Render jobs — Kaggle notebook per job, deleted after:** persisted
  queued→running→done/failed, one at a time. Each job pushes a private
  Kaggle GPU script kernel (`vicx-job-<id>-<ts>`) via
  `kaggle_render.py` (custom.kaggle surrogate auth, token never in files):
  the kernel clones the chosen engine repo (limyuzhevic/Vic-engine or
  Vic-engine-light), fetches assets, installs deps, attempts the render,
  and outputs `vicx-output.mp4`. Worker polls status, downloads output to
  `data/jobs/<id>/kaggle/`, then ALWAYS deletes the notebook (success or
  failure) and verifies it's gone; slug/status/deletion are in the DB
  (`kaggle_slug`, `kaggle_status`) and job log. Guards: 1 concurrent,
  daily cap `VICX_KAGGLE_DAILY_CAP` (default 10/24h), timeout
  `VICX_KAGGLE_TIMEOUT` (default 7200s), 429 = hard stop no retries,
  `VICX_KAGGLE_RENDER=0` disables. If Kaggle fails/produces no MP4, it
  falls back to the local engine stages + playable 540×960 preview MP4,
  clearly logged. Finished video appears **below the chat**, playable,
  with **Download** and **Save to Pictures**.

## Honest limits / needs external config for public launch
1. **Full Vic Blender render on Kaggle is attempted, not yet proven** —
   the kernel script logs every stage and only a downloaded engine MP4
   counts as success; otherwise the job honestly falls back to preview.
   Kaggle GPU quota (~30h/week) caps public use; one job at a time.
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
Temp dataset (Kaggle disabled in tests): signup → code via verification outbox + tools → proof → login blocked → admin approve → login →
chat → jobs on BOTH engines → done. Test data deleted after; the Vic test job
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
  an engine MP4 downloads, jobs honestly fall back to local preview.

## Security / what is NOT in this repo
Runtime data lives in `data/` and is gitignored: SQLite database, admin
password (`data/ADMIN.txt`), subscription-proof pictures, verification
outbox (contains live codes), job outputs/logs, compiled binaries. No
tokens or passwords are in the code; Kaggle auth is via the owner's
secure connector, email/admin secrets via environment variables
(`VICX_ADMIN_PASSWORD`, Resend/SMTP env). The hero picture is embedded
in `public/index.html` as a data URI; `public/hero.png` (local only)
is used for preview-video frames when present.
