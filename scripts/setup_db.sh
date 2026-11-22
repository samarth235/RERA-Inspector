#!/usr/bin/env bash
# Start PostgreSQL + MongoDB, scrape the K-RERA portal (resumable; skips pages already stored)
# and (re)build the rera schema from the scraped data. Re-running resets all Postgres data.
set -euo pipefail
cd "$(dirname "$0")/.."
PY="${PY:-.venv/bin/python}"; [ -x "$PY" ] || PY=.venv/Scripts/python
docker compose up -d --wait
"$PY" -m scraper lists
"$PY" -m scraper index
"$PY" -m scraper details --limit "${DETAIL_LIMIT:-1000}"
"$PY" -m etl
"$PY" -m ml
"$PY" -m backend classify     # Gemini; responses cached in Mongo ai_cache, so rebuilds are free
