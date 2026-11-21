#!/usr/bin/env bash
# Creates (or recreates) the RERA Inspector database and loads schema, logic and data.
set -euo pipefail
DB="${PGDATABASE:-rera_inspector}"
cd "$(dirname "$0")/.."
createdb "$DB" 2>/dev/null || true
python3 scripts/generate_sample_data.py
for f in db/01_schema.sql db/02_logic.sql db/03_reference.sql db/04_sample_data.sql; do
  echo "-> $f"
  psql -q -v ON_ERROR_STOP=1 -d "$DB" -f "$f"
done
psql -d "$DB" -c "SELECT name, total_score, risk_band, flag_count FROM rera.v_project_overview ORDER BY total_score DESC;"
