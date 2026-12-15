# VicX frontend (Vercel) — deploy this folder only

Static React UI. All `/api/*` calls are rewritten by Vercel to the backend
running on Muse's computer via a public tunnel, so the browser stays
same-origin (cookies just work, no CORS).

- `index.html` — the whole UI (hero picture embedded)
- `config.js` — `window.VICX_API_BASE` (empty = same-origin via rewrite)
- `public/vendor/` — React/ReactDOM/Babel (vendored, no CDN)
- `vercel.json` — `/api/:path*` rewrite to the tunnel + `/admin` route

## When the tunnel URL changes (every tunnel restart)
1. Get the new https URL from the tunnel output.
2. Replace the destination host in `vercel.json` (one line).
3. Redeploy this folder to Vercel. Nothing else changes.

No secrets, data, or backend code in this folder — safe to publish.
