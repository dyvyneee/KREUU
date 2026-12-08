#!/usr/bin/env bash
set -euo pipefail

if [ "${RUN_MIGRATIONS:-0}" = "1" ]; then
  echo "[kreuu] Applying Alembic database migrations..."
  alembic upgrade head
fi

exec "$@"
