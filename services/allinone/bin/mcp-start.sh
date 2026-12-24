#!/bin/sh
set -eu
until curl -fsS http://127.0.0.1:8000/api/v1/health >/dev/null 2>&1; do sleep 1; done
export WRAITH_API_INTERNAL_URL=http://127.0.0.1:8000
export WRAITH_MCP_HOST=127.0.0.1 WRAITH_MCP_PORT=8765
export WRAITH_MCP_PUBLIC_URL
exec python3 -m wraith_mcp.remote
