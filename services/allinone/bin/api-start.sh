#!/bin/sh
set -eu
export WRAITH_DATABASE_URL="postgresql+psycopg://${POSTGRES_USER}:${POSTGRES_PASSWORD}@127.0.0.1:5432/${POSTGRES_DB}"
export WRAITH_HOST=127.0.0.1 WRAITH_PORT=8000
export WRAITH_ORCHESTRATOR_INTERNAL_URL=http://127.0.0.1:18080
export WRAITH_MCP_PUBLIC_URL="${WRAITH_MCP_PUBLIC_URL}"
until pg_isready -h 127.0.0.1 -p 5432 -U "$POSTGRES_USER" >/dev/null 2>&1; do sleep 1; done
cd /app/services/api
alembic -c /app/services/api/alembic.ini upgrade head
exec uvicorn wraith_api.main:create_app --factory --host 127.0.0.1 --port 8000
