# VicX architecture

Full working app (rebuilt 2026-12-15), replacing the earlier UI preview.

- `public/index.html` — React 18 modern black UI (vendored React/Babel in
  `public/vendor/`, hero picture embedded as data URI), mobile + desktop.
- `app.py` — Python stdlib backend/worker: SQLite dataset in `data/`
  (gitignored), PBKDF2 passwords, sessions, verification-code outbox
  (atlas personally emails codes from vicx@muse.ai), subscription-proof
  upload, owner approval at `/admin`, persisted chats, Vic Engine
  (Blender, Cycles GPU) for every video, render jobs with video below chat +
  Download / Save to Pictures.
- `kaggle_render.py` — per-job private Kaggle GPU notebook: push, poll,
  download output, always delete + verify gone. Local preview fallback,
  clearly logged. Auth via owner's secure connector; no tokens in code.
- `cpp/media_probe.cpp` — C++ helper verifying finished MP4s.
- `tools/` — verification outbox checker / mark-sent for atlas.
- `tests/` — e2e (Kaggle disabled) + Kaggle slug unit tests.

Security: `data/` (DB, admin password, proofs, live codes, jobs) is
gitignored and never committed. Secrets come from environment variables
or the secure connector only. See README for run instructions and
honest limits (public hosting + full GPU render proof still pending).
