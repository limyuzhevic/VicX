#!/bin/bash
# VicX backend on Muse's computer (public via tunnel; frontend on Vercel).
cd "$(dirname "$0")/.." || exit 1
# Production backend always uses ./data. A leaked VICX_DATA_DIR from a
# test shell once made the watchdog restart the live backend against a
# /tmp test DB (crash-loop, connection refused — 2026-12-16).
unset VICX_DATA_DIR
export VICX_HOST=127.0.0.1 VICX_PORT=8765
export VICX_TRUST_PROXY=1                 # real client IP via tunnel X-Forwarded-For
export VICX_COOKIE_SAMESITE=lax           # same-site through Vercel /api rewrite
export VICX_COOKIE_SECURE=1               # site is https on Vercel
# Exact frontend origins for cross-origin mode (rewrite mode does not need CORS).
# Update after Vercel deploy, e.g. VICX_CORS_ORIGINS=https://vicx.vercel.app,...
export VICX_CORS_ORIGINS="${VICX_CORS_ORIGINS:-http://127.0.0.1:8765,http://localhost:8765}"
export VICX_DAILY_VIDEO_LIMIT="${VICX_DAILY_VIDEO_LIMIT:-5}"
exec python3 app.py
