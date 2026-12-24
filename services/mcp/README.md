# MCP service

Official Python MCP SDK server exposing the 37 Wraith tools over stdio and
Streamable HTTP. Tools return structured content objects (and matching JSON text)
so agents can consume API payloads without re-parsing embedded strings. The
remote server authenticates per-account personal tokens (`wraith_pat_…`) via the
API, forwards the account RBAC role with each tool call, and passes API payloads
through unchanged (including raw page text, HTML, item titles/content, field
values and samples). Tool failures use MCP `isError` results with sanitized
messages; run error/warning fields are sanitized separately from raw content.

Layout: `wraith_mcp/` (`server.py`, `remote.py`, `errors.py`), `Dockerfile`,
`tests/`.

```bash
.venv/bin/python -m pytest -q services/mcp/tests
docker compose --env-file .env build mcp
```

The MCP image is intentionally slim (no browser/system libraries). For local
stdio fallback run `docker compose exec -T api python -m wraith_mcp.server`.
