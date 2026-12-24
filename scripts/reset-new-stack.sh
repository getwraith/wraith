#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
docker compose --env-file .env -f compose.yaml down -v --remove-orphans
docker compose --env-file .env -f compose.yaml up -d --build
echo "Wraith reset. UI: http://localhost:${WRAITH_WEB_PORT:-3000}"
