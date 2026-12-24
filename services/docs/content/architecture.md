# Architecture

Wraith is a small set of single-purpose services around one PostgreSQL database.
The browser and agent surfaces stay thin; all target access happens in the Python
worker through the anonymity egress layer.

## Services

```mermaid
flowchart TB
    agent["MCP client / agent"] -->|"Streamable HTTP + personal token"| mcp["mcp service"]
    browser["Operator browser"] --> web["web (Next.js)"]
    web -->|"/api proxy"| api["api (FastAPI)"]
    mcp -->|"internal + actor role"| api
    api --> db[("PostgreSQL")]
    db --> orchestrator["orchestrator (Go + River)"]
    orchestrator -->|"trigger runs / deliver"| api
    api --> worker["Python worker"]
    worker --> egress["anonymity.egress"]
    egress --> tor["Tor (default)"]
    egress -.->|"per-source explicit"| proxy["Vetted proxy pool / direct"]
    web -.-> docs["docs (Docusaurus)"]
    caddy["Caddy TLS edge (optional profile)"] -.-> web
    caddy -.-> mcp
    caddy -.-> docs
```

- **`web` (`services/web`)** — Next.js app UI: Overview, Connect, Sources, Jobs,
  Results, Delivery, Settings. No built-in chat.
- **`api` (`services/api/wraith_api`)** — FastAPI routes, auth sessions, RBAC,
  personal MCP tokens, proxy endpoints, audit log and internal worker endpoints.
- **`mcp` (`services/mcp/wraith_mcp`)** — Streamable HTTP MCP server. Verifies
  personal tokens, forwards the account role to every tool call, and passes API
  payloads through to the agent (including page text, HTML, items and samples).
- **`orchestrator` (`services/orchestrator`)** — Go + River scheduling, retries
  and outbox relay.
- **`worker` (`services/worker/wraith_worker`)** — Python scraping, extraction,
  workflows, previews and delivery formatting.
- **`anonymity`** — fail-closed egress (`tor`, vetted `proxies`, explicit
  `direct`) with header scrubbing and circuit rotation.
- **`postgres`** — durable state for sources, jobs, runs, items, delivery,
  users, tokens, proxies and audit events.

## Scrape and run flow

```mermaid
sequenceDiagram
    participant A as MCP client / UI
    participant M as MCP server
    participant API as API
    participant DB as PostgreSQL
    participant O as Orchestrator
    participant W as Worker
    participant E as anonymity.egress
    A->>M: tool call with personal token
    M->>API: internal call with actor identity and role
    API->>DB: store source, workflow, job or outbox event
    O->>API: trigger queued run
    API->>W: execute_source / execute_job
    W->>E: resolve per-source egress policy
    E-->>W: page or rendered HTML
    W->>DB: items, sample snapshot, run counts
    W->>DB: delivery outbox events
    O->>API: relay delivery
    API->>E: send channel webhook
```

Per-source egress is explicit: `tor` (default, fails closed), `proxies`
(operator-supplied vetted pool only, fails closed) or `direct` (no anonymity;
can be disabled with `ALLOW_DIRECT_EGRESS=0`). There is no implicit fallback
between modes.

## Data model

```mermaid
erDiagram
    SOURCE ||--o{ SOURCE_REVISION : versions
    SOURCE ||--o{ SAMPLE_SNAPSHOT : samples
    SOURCE ||--o{ ITEM : collects
    JOB ||--o{ JOB_REVISION : versions
    JOB }o--o{ SOURCE : runs
    JOB }o--o{ CHANNEL : delivers
    JOB ||--o{ RUN : produces
    SOURCE ||--o{ RUN : produces
    RUN ||--o{ DELIVERY : records
    USER ||--o{ API_TOKEN : owns
    USER ||--o{ AUDIT_EVENT : acts
    RUN ||--o{ RUN_SOURCE : summarizes
```

## Module layout

```mermaid
flowchart TB
    subgraph web["services/web"]
      pages["app routes"] --> components["components + lib"]
    end
    subgraph api["services/api"]
      main["main.py"] --> routers["routers/*"]
      routers --> presenters["presenters.py"]
      routers --> schemas["schemas.py"]
      routers --> validation["validation.py"]
      deps["deps.py (auth, RBAC, audit)"]
      routers --> deps
    end
    subgraph core["packages/core"]
      models["models.py"]
      workflow["workflow.py + sandbox.py"]
      auth["auth.py + oidc.py + security.py"]
      secrets["secrets.py"]
    end
    subgraph workerw["services/worker"]
      executor["executor.py"] --> engine["engine.py"]
      engine --> browser["browser_engine.py"]
      engine --> recipe["recipe.py + extraction.py"]
      executor --> resolver["egress_resolver.py"]
      executor --> delivery["delivery.py + channels.py"]
    end
    subgraph mcpw["services/mcp"]
      server["server.py (31 tools)"] --> client["wraith_core.api_client"]
      remote["remote.py (Streamable HTTP + personal tokens)"]
    end
    subgraph gor["services/orchestrator"]
      gomain["main.go (River jobs)"]
    end
    subgraph anon["packages/core/anonymity"]
      egress["egress.py"] --> tor["tor.py + proxy_pool.py"]
    end
    routers --> core
    executor --> core
    server --> api
    remote --> server
    gor --> api
    resolver --> anon
```

## Conventions

- **API routes stay thin.** `wraith_api/main.py` wires state and registers
  routers; routers own one resource area. Response shapes live in
  `presenters.py`, validation in `validation.py`.
- **Scraping split by concern.** Recipe validation (`recipe.py`) does no I/O;
  extraction primitives are shared (`extraction.py`); engines (`engine.py`,
  `browser_engine.py`) orchestrate; `executor.py` persists runs and items.
- **Data over code for fixtures.** Live scrape targets and recipes live in
  `scripts/scrape_targets.json`; `scripts/scrape_matrix.py` is the runner.
- **Frontend composition.** Route files under `services/web/app/` are shells;
  shared UI lives in `components/`, docs links in `lib/docs.ts`.
- **MCP is the only agent surface.** `wraith_mcp.server` defines the 31 tools
  once; `wraith_mcp.remote` wraps them in Streamable HTTP using per-account
  personal tokens (no shared env token). The verified account role is forwarded
  to API calls so viewer tokens are read-only.
- **Online hosting uses TLS.** Web and MCP bind loopback by default; the
  `tls` Compose profile adds Caddy on 80/443 with `WRAITH_MCP_REQUIRE_HTTPS=1`
  and `COOKIE_SECURE=1`.
- **Tests by layer.** Unit tests (`packages/core/tests`, `services/*/tests`) cover parsing,
  workflow, raw MCP pass-through, anonymity, auth/RBAC and API contracts without
  network; `scripts/smoke_new_stack.py` verifies the full stack.

## Adding a feature

1. Add/extend an SQLAlchemy model in `wraith_core/models.py` + Alembic migration.
2. Add request schema in `wraith_api/schemas.py` and route in the matching
   `wraith_api/routers/*.py`; use presenters for response shape.
3. Add worker/domain logic in the owning module (`wraith_core` or `wraith_worker`).
4. Add unit tests; if it touches external sites, add a target to
   `scripts/scrape_targets.json`.
5. For UI, add the page under `app/<route>/page.tsx` and shared logic in
   `components/`.
