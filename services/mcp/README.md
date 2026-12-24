# MCP service

Official Python MCP SDK server exposing the 31 Wraith tools over stdio and
Streamable HTTP. The remote server authenticates per-account personal tokens
(`wraith_pat_…`) via the API, forwards the account RBAC role with each tool call,
and passes API payloads through unchanged (including raw page text, HTML, item
titles/content, field values and samples). Infrastructure errors are sanitized in
`errors.py`.

Layout: `wraith_mcp/` (`server.py`, `remote.py`, `errors.py`), `Dockerfile`,
`tests/`.

```bash
.venv/bin/python -m pytest -q services/mcp/tests
docker compose --env-file .env build mcp
```

The MCP image is intentionally slim (no browser/system libraries). For local
stdio fallback run `docker compose exec -T api python -m wraith_mcp.server`.
