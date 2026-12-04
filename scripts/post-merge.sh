#!/bin/bash
set -euo pipefail
pnpm install --frozen-lockfile
uv pip install --python "$(command -v python)" -r artifacts/sajilo/requirements.txt
# Sajilo uses its existing SQL schema, not the unrelated generated Drizzle schema.
# This reconciliation script runs only in the development workspace after merges.
if [ "${SAJILO_ENV:-}" = "production" ]; then
  echo "Refusing to run workspace schema reconciliation in production." >&2
  exit 1
fi
PYTHONPATH=artifacts/sajilo python - <<'PY'
from server.database import connect, SCHEMA_FILE
with connect() as db:
    db._conn.execute(SCHEMA_FILE.read_text())
print("Sajilo development schema reconciled.")
PY
