# MCP service

Official Python MCP SDK server exposing the 37 Wraith tools over stdio and
Streamable HTTP. The remote endpoint supports the modern stateless protocol
(`2026-07-28`: `server/discover` and per-request `_meta`/headers) as well as
legacy initialized sessions (`2025-06-18` and earlier) for existing clients.

Tools return MCP structured content objects (with matching JSON text) and
carry standard tool annotations (`readOnlyHint`, `destructiveHint`,
`idempotentHint`, `openWorldHint`). The remote server authenticates per-account
personal tokens (`wraith_pat_…`) via the API, forwards the account RBAC role
with each tool call, validates `Host`/`Origin` headers (DNS-rebinding
protection), rate limits authenticated requests per account
(`WRAITH_MCP_RATE_LIMIT`, default 120/minute), and passes API payloads through
unchanged (including raw page text, HTML, item titles/content, field values
and samples). Tool failures use MCP `isError` results with sanitized messages;
run error/warning fields are sanitized separately from raw content.

`WRAITH_MCP_HOST` defaults to `127.0.0.1` outside Compose; the Compose MCP
service explicitly binds `0.0.0.0` inside the container and publishes the port
on `${WRAITH_MCP_BIND_ADDRESS:-127.0.0.1}`.

Layout: `wraith_mcp/` (`server.py`, `remote.py`, `errors.py`), `Dockerfile`,
`tests/`.

```bash
.venv/bin/python -m pytest -q services/mcp/tests
docker compose --env-file .env build mcp
```

The MCP image is intentionally slim (no browser/system libraries). For local
stdio fallback run `docker compose exec -T api python -m wraith_mcp.server`.
