# VicX beta

Phase 1 static beta site: landing page, account UI preview, chat app preview.
The hero image and favicon are embedded in `index.html` as data URIs, so the
site is a single self-contained page with no build step.

Deploy: import this repository into Vercel as a static site (framework preset:
Other, no build command, output directory: root). Every push to `main` then
publishes automatically.

See ARCHITECTURE.md for the auth / email / chat / Kaggle render plan and what
is not live yet. Accounts, email verification, IP limits, the chat backend and
cloud rendering are preview/planned only in this phase; the sign-up form sends
and stores nothing.
