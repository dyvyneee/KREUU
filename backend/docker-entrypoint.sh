#!/usr/bin/env bash
set -euo pipefail

if [ "${RUN_MIGRATIONS:-0}" = "1" ]; then
  echo "[kreuu] Applying Alembic database migrations..."
  alembic upgrade head

  if [ "${KREUU_CHECKPOINTER:-memory}" = "postgres" ]; then
    echo "[kreuu] Initializing LangGraph Postgres checkpointer tables..."
    python -c "
import asyncio
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from app.core.config import Settings

async def init_cp():
    async with AsyncPostgresSaver.from_conn_string(Settings().postgres_psycopg_dsn()) as cp:
        await cp.setup()

asyncio.run(init_cp())
"
  fi
fi

exec "$@"
