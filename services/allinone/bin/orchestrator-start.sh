#!/bin/sh
set -eu
until pg_isready -h 127.0.0.1 -p 5432 -U "$POSTGRES_USER" >/dev/null 2>&1; do sleep 1; done
export WRAITH_DATABASE_URL="postgres://${POSTGRES_USER}:${POSTGRES_PASSWORD}@127.0.0.1:5432/${POSTGRES_DB}?sslmode=disable"
export WRAITH_API_INTERNAL_URL=http://127.0.0.1:8000
export WRAITH_ORCHESTRATOR_PORT=18080
export WRAITH_SCAN_SECONDS=15 WRAITH_RELAY_SECONDS=2
export WRAITH_RUN_TIMEOUT_SECONDS="${WRAITH_RUN_TIMEOUT_SECONDS:-1800}"
exec /usr/local/bin/orchestrator
