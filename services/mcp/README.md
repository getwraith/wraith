# MCP service

Official Python MCP SDK server exposing 38 Wraith tools, MCP resources
(`wraith://guide/*`, `wraith://examples/*`, `wraith://capabilities`) and MCP
prompts (`build_scraper`, `fix_recipe`, `review_workflow`, `troubleshoot_run`)
over stdio and Streamable HTTP. The remote endpoint supports the modern stateless protocol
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
and samples). Tool failures use MCP `isError` results with sanitized messages and
structured remediation metadata (`field`, `expected`, `hint`, `docs_resource`,
`retryable`); run error/warning fields are sanitized separately from raw content.

Guidance is layered onto tool outputs without changing raw payloads:
- `validate_recipe` / `validate_workflow` add normalized artifacts, lint
  `warnings`/`suggestions`, available extractors/transforms/step types, examples
  and `docs_resource`.
- `create_source`, `update_source`, `refresh_sample`, `preview_workflow`,
  `preview_job`, `create_job`, `update_job` and `run_job` add `next_steps` and
  stale-state hints; `list_sources`, `get_source`, previews and job creation
  report `sample_state` freshness.
- `wraith_overview`, `wraith_capabilities`, resources and prompts point agents
  to the canonical source-to-job flow, egress confirmation policy, formats and
  limits, and `extract_lines` options.
- Tool schemas use enums for egress modes, engines, proxy sessions and export
  formats, and descriptions include usage guidance.

`WRAITH_MCP_HOST` defaults to `127.0.0.1` outside Compose; the Compose MCP
service explicitly binds `0.0.0.0` inside the container and publishes the port
on `${WRAITH_MCP_BIND_ADDRESS:-127.0.0.1}`.

Layout: `wraith_mcp/` (`server.py`, `remote.py`, `errors.py`, `guidance.py`), `Dockerfile`,
`tests/`.

```bash
.venv/bin/python -m pytest -q services/mcp/tests
docker compose --env-file .env build mcp
```

The MCP image is intentionally slim (no browser/system libraries). For local
stdio fallback run `docker compose exec -T api python -m wraith_mcp.server`.
