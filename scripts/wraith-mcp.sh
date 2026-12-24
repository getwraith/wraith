#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
exec docker compose --env-file .env -f compose.yaml exec -T api python -m wraith_mcp.server
