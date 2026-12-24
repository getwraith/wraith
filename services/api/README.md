# API service

FastAPI application and PostgreSQL migrations for Wraith. It owns:

- session login + OIDC SSO and RBAC (`admin` / `operator` / `viewer`),
- personal MCP/API token management and token verification for the MCP service,
- source/job/channel CRUD, samples, previews, runs, items, exports and audit log,
- operator-supplied proxy endpoints and per-source egress validation,
- internal endpoints invoked by the orchestrator and MCP service.

Layout: `wraith_api/` (app + `routers/`), `migrations/`, `alembic.ini`,
`Dockerfile`, `entrypoint.sh`, `tests/`.

```bash
.venv/bin/python -m pytest -q services/api/tests
docker compose --env-file .env build api
```

The image includes the shared `packages/core`, `services/worker` (run execution)
and `services/mcp` (local stdio fallback). It is the browser-capable worker
image when `INSTALL_BROWSER=1`.
