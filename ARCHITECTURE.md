# VicX — architecture and phase plan

Status at Phase 1 (2026-12-14): static beta site in the GitHub repo
`limyuzhevic/VicX` for Vercel import. The account application flow
(username/Gmail/password, verification code, subscription-proof picture,
pending owner approval, login) and the chat app on the page are a front-end
preview. No passwords or pictures are collected, sent or stored, no
verification or approval email is sent, no IP limit is enforced, and no
video is rendered from the website yet. This file is the honest plan for
turning each preview into the real thing.

## 1. Secure accounts (username / email / password)

Do not hand-roll password auth. Use a hosted auth + database provider and let
it own password hashing, sessions, resets and email confirmation:

- Recommended first pick: **Supabase Auth + Postgres** (free tier, works well
  from Vercel). Email/password sign-up, email confirmation / 6-digit OTP,
  row-level security for per-user chats and videos. Username can be a unique
  profile column checked server-side; login stays email + password (or
  username resolved to email server-side).
- Alternatives: Clerk or Kinde (polished hosted UI, free tiers, less DB
  included), Auth.js + a Postgres host (more code to own), Firebase Auth.
- Whatever is chosen, the browser must never see service-role keys; Vercel
  serverless functions hold secrets in environment variables. Sessions via
  httpOnly secure cookies. Add rate limiting on sign-up/login/code attempts,
  generic error messages (no "email already exists" oracle beyond what the
  provider does), and CAPTCHA/bot protection (e.g. Cloudflare Turnstile) on
  sign-up before opening to the public.
- Decision needed from the user: create the provider account (Supabase
  recommended) and connect it, the same way Vercel/Kaggle were connected.
  No paid plan is needed to start.


### Manual owner-approval flow (requested 2026-12-14)

VicX is invite-by-approval, not open sign-up. The owner personally approves
every account after seeing the applicant's Gmail and a picture proving they
subscribed. Login/chat/rendering stay locked until approval.

Application flow (real backend):

1. Applicant submits username + Gmail + password. Password goes only to the
   hosted auth provider (hashed there, never in VicX tables or logs).
2. Gmail ownership is proven with the 6-digit email code (section 3).
   Applications without a verified Gmail never reach the owner.
3. Applicant uploads a subscription-proof picture (screenshot showing
   subscribed). Server validates type/size (JPG/PNG/WebP, e.g. <= 5 MB),
   strips EXIF/metadata, and stores it in **private** object storage
   (e.g. Supabase Storage private bucket / Vercel Blob private) under a
   random key. It is never publicly listable or guessable; the owner views
   it through short-lived signed URLs only.
4. An application record is created: id, username, email (Gmail), auth user
   id, proof image key, status `pending` (later `approved` / `rejected`),
   created/decided timestamps, decided-by, optional rejection reason, and
   anti-abuse signals (salted IP hash, sign-up/code rate-limit counters,
   user-agent). One pending application per verified Gmail; re-applying
   after rejection is rate-limited.
5. Owner is notified with the applicant's Gmail + picture so they can
   personally review. Options, in order of robustness:
   - **Admin review page** (owner-only login): queue of pending
     applications with username, Gmail, proof picture, signals, and
     Approve / Reject buttons. This is the real source of truth.
   - **Transactional email to the owner** via the same provider as
     section 3 (Resend etc.): "New VicX application" with username, Gmail
     and the proof picture attached or linked via signed URL, plus a link
     to the admin page. Owner notification address lives only in server
     environment variables / provider config — never in public front-end
     code or this repo.
   - **Muse relay (closed beta only)**: Muse Mail (`vicx@muse.ai`) is
     not a transactional API and the website backend cannot call it per
     application. But once a backend/admin queue exists, the owner could
     ask Muse in chat to list pending applications, and say "approve
     <username>" in chat for Muse to relay through an authenticated admin
     API. That matches "once I say approve, then approve the account"
     without making email the security boundary. Approval actions must
     still be authenticated server-side, logged, and idempotent — an
     unauthenticated email saying "approve" must never approve anyone.
6. Owner approves or rejects. On approval: status flips to `approved`,
   applicant gets an approval email, and login unlocks (auth session plus
   a server-side check that profile status is `approved` on every
   chat/render API call — hiding UI is not enforcement). On rejection:
   applicant gets a polite rejection email and may re-apply after a
   cooldown with a better picture.
7. Proof pictures are deleted after the decision (or within a short
   retention window, e.g. 7 days) — VicX has no reason to keep people's
   screenshots. Keep only the decision record (who/when/status).

Abuse and honesty notes:

- A screenshot is a **soft gate**: it can be faked, borrowed or edited, and
  it does not prove the Gmail owner is the subscriber. It works as a
  friction/loyalty check for a small beta because a human reviews it, not
  as strong identity proof. Do not oversell it.
- Screenshots can contain personal info (names, avatars, notifications).
  Tell applicants to crop to the subscribed button, store privately,
  strip metadata, restrict owner-only access, and delete after review.
- Pending/rejected users must not reach chat/render APIs; enforce status
  server-side. Rate-limit applications, code sends and uploads per Gmail
  and per IP-hash; add Turnstile before public opening.
- Owner review is a bottleneck by design: fine for beta, needs a queue,
  notifications and eventually trusted moderators if applications grow.

## 2. "One account per IP" anti-abuse — honest limits

A hard one-account-per-IP rule is weak and will hurt real users:

- Shared IPs are normal: families, schools, offices, mobile carrier NAT and
  CGNAT put many different people behind one public IP. They would be locked
  out after the first sign-up.
- IPs are easy to change: VPNs, proxies, mobile data toggling, IPv6 rotation.
  Abusers route around it; honest users on shared networks pay the price.
- IP addresses are personal data in many jurisdictions; storing them needs a
  retention policy and care.

Recommended layered approach instead of a hard IP block:

1. Verified email required before rendering (the strongest cheap signal).
2. Soft IP signals: store a salted hash of the sign-up IP (not the raw IP
   forever), rate-limit sign-ups and code sends per IP and per email, and
   flag (not auto-ban) clusters of accounts from one IP for review.
3. CAPTCHA on sign-up, disposable-email domain blocking, per-account render
   quotas (e.g. N videos/day) — quotas stop abuse value even if extra
   accounts exist.
4. If the user still wants a strict rule, make it "one *rendering* account
   per IP at a time" with a clear appeal/unlock path, and expect support
   complaints from schools/families.

## 3. Email verification codes

- Muse Mail (`vicx@muse.ai`) is the assistant's mailbox for mail the user
  sends/forwards to Muse and for emails Muse sends at the user's request. It
  is **not** a transactional email API: there is no documented way for the
  VicX website backend to call it per sign-up, no delivery webhooks, no
  SPF/DKIM control for the site's domain, and using an assistant mailbox to
  blast automated codes to strangers is outside its purpose. Do not build
  sign-up verification on it.
- Use the auth provider's email flow with a transactional sender:
  Supabase Auth built-in mailer is heavily rate-limited (a few messages/hour,
  meant for testing only). For real sign-ups configure custom SMTP via
  **Resend** (free tier ~100/day, 3,000/month) or similar (Postmark, SES).
  Production sending needs a domain the user owns, verified with SPF/DKIM DNS
  records — so a domain purchase/decision is a Phase 2 blocker if branded
  `noreply@…` mail is wanted. Testing can start on provider sandbox senders.
- Code rules: 6 digits, hashed at rest, 10-minute expiry, max ~5 attempts,
  resend cooldown, one active code per email. The auth provider handles most
  of this if its OTP/confirmation flow is used as-is.

## 4. Chat backend and "Muse as the engine"

The website cannot literally embed this Muse conversation. Options:

- **API-backed engine service**: a backend (Vercel functions + a job queue)
  that talks to an LLM API with a VicX system prompt (ask for the town rule,
  offer ideas, produce a structured story script in Vic Engine's scene
  format). Needs an LLM API key/account and per-message cost control; keys
  stay server-side. This is the scalable path.
- **Operator-in-the-loop beta**: early on, render requests queue up and Muse
  (the assistant, in chat with the owner) processes them manually/semi-
  automatically. Fine for a tiny closed beta, not a public product.
- Data model (Postgres): users, chats (owner, title, engine, timestamps),
  messages, render_jobs (chat, status, script JSON, output URL, error).
  Sidebar rename/delete and mobile/desktop layouts are already previewed in
  Phase 1 and map directly onto this.
- Safety: user prompts become scripts rendered with bundled assets; keep the
  engine constrained to its character/set library, moderate prompts, and
  never execute arbitrary user code on the render worker.

## 5. Kaggle cloud render — feasibility

What exists today: Kaggle is connected to Muse via the `custom.kaggle`
Bearer-token connector, verified only for a datasets-list read. That
credential lives in Muse's secure storage and is swapped in only on approved
requests from Muse's environment — **the public VicX website cannot use it**.
A production render worker would need its own Kaggle token stored as a server
secret, which means the site renders under the owner's single Kaggle account.

How a render job would work (per Kaggle API / CLI behaviour):

1. Backend creates a private script kernel (`kernel-metadata.json` +
   `render.py`) with GPU enabled (`machine_shape` NvidiaTeslaT4 = T4 x2) and
   internet enabled, then pushes it (`POST /api/v1/kernels/push` /
   `kaggle kernels push`), which starts the run.
2. The script clones `limyuzhevic/Vic-engine`, runs
   `setup_check.py --fetch-assets` (downloads the ~109 MB release assets),
   installs Blender (large download, no apt root guarantees — use a portable
   Blender tarball; this is the riskiest setup step and must be proven),
   installs Kokoro models (~338 MB), writes the story script, renders with
   renderer `auto` (Cycles on the T4), and writes the MP4 to
   `/kaggle/working`.
3. Backend polls session status (KernelsApiService RPC), downloads output
   files when complete, stores the video (e.g. Vercel Blob / Supabase
   Storage), then deletes the kernel (`DeleteKernel`) — "instant delete
   after done" is possible at the API level once output is retrieved.
4. Push the result into the user's chat with status updates
   (queued → rendering → done/failed).

Limits and risks (must be tested, not assumed):

- **Quota**: free Kaggle GPU is roughly 30 GPU-hours per rolling week on the
  owner's one account, sessions up to 12h. That caps total public renders
  hard — a handful of users could exhaust a week. Per-user quotas and a
  queue are mandatory; a paid GPU host is the eventual answer if VicX grows.
- **Terms**: Kaggle notebooks are for the account holder's own work; running
  a public multi-user render service off one personal account may violate
  Kaggle's terms and risks the account. Treat Kaggle as a beta/prototype
  renderer, not production infrastructure.
- **Phone verification** is required for GPU/internet kernels on the account.
- **Cold start**: clone + assets + Blender + Kokoro download every job
  (notebooks are ephemeral) — expect many minutes before frame 1, plus
  render time. Cycles on T4 for a full 1080×1920 Short is unproven for Vic
  Engine (real-GPU render has never been verified yet, even on Colab).
- **No cancel API** worth relying on; stuck jobs burn quota until timeout —
  set hard timeouts in metadata and in the script.
- **Privacy**: kernels must be private; user scripts/prompts transit Kaggle.
- Output size limits and download reliability need a real end-to-end test.

Recommended proof before promising renders: one manual end-to-end Kaggle run
(owner-approved) of a tiny Vic Engine scene — clone, fetch assets, install
Blender, render a few seconds on GPU, download the MP4, delete the kernel,
measure wall time and quota use. Only then wire it behind the website queue.

## 6. Suggested phases

- **Phase 1 (done)**: VicX beta landing + account/chat UI preview on Vercel.
- **Phase 2**: Supabase Auth + Postgres + private storage, real
  sign-up/login/email codes via Resend SMTP, subscription-proof upload,
  owner approval queue (admin page + owner notification email, optional
  Muse chat relay for approve/reject), login gated on `approved` status,
  per-user chats with rename/delete persisted, rate limits + Turnstile,
  soft IP anti-abuse signals.
- **Phase 3**: Chat engine API (LLM) that interviews for the rule and emits a
  Vic Engine script; render queue with quotas and status in chat.
- **Phase 4**: Kaggle render worker proof-of-concept, then integration with
  auto-delete; evaluate paid GPU hosting before any public launch.
- **Phase 5**: Custom domain, branded email, abuse dashboard, launch.
