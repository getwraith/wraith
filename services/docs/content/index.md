# Wraith documentation

Wraith is a self-hosted, MCP-first collector for public web data. Connect your
own agent over MCP; the web app is for setup, inspection, exports and manual edits.

## Quick start

1. **Configure.** Copy `.env.example` to `.env` and set `ADMIN_PASSWORD`,
   `SESSION_SECRET`, `WRAITH_INTERNAL_TOKEN`, `POSTGRES_PASSWORD` and
   `TOR_CONTROL_PASSWORD` to unique values.
2. **Start.**

   ```bash
   # local / loopback
   docker compose up -d --build
   # online with automatic HTTPS (Caddy on 80/443)
   docker compose --profile tls up -d --build
   ```

3. **Sign in** at [http://localhost:3000](http://localhost:3000) with `ADMIN_USERNAME` / `ADMIN_PASSWORD`.
4. **Create an MCP token.** Open **Settings → Your MCP access tokens** and
   create a personal token. It inherits your role and can be revoked anytime.
5. **Connect your agent.** Follow [Connect an agent](mcp.md), run the companion
   CLI (`node services/cli/bin/wraith.mjs setup --client opencode`), or copy a client
   snippet from **Connect** in the app.
6. **Build a scraper.** Ask your agent to inspect a page, confirm the source
   access mode (Tor, proxy pool, or direct), create a source, refresh a sample,
   preview a workflow and run a job. Or add a source/job manually in the app.

For team SSO, roles, per-source egress (`tor` / vetted proxy pool / direct) and
the operator-supplied proxy pool, see [Team, SSO and access](team-and-access.md).

## Guides

| Guide | What it covers |
|---|---|
| [Connect an agent](mcp.md) | Remote MCP endpoint, personal tokens, client setup and HTTPS hosting |
| [Team, SSO and access](team-and-access.md) | Roles, OIDC SSO, personal tokens, per-source egress, proxy pool and audit log |
| [Recipes & fields](extracting-fields.md) | Source recipes, CSS/JSON extraction, custom fields, transforms and exports |
| [Workflows & jobs](workflow-language.md) | Workflow YAML steps, Jinja expressions, preview and job runs |
| [Data model](entities.md) | Sources, samples, items, workflows, jobs, runs, channels and deliveries |
| [Agent reference](agent-guide.md) | Compact MCP tool contract, canonical flow and error handling for agents |
| [Architecture](architecture.md) | Runtime services, request flow and module boundaries (Mermaid) |

## Documentation site

This folder (`services/docs/content/`) holds the Markdown guides. The Docusaurus site lives in `services/docs/site/`:

```bash
cd services/docs/site
npm install
npm start          # local dev
npm run build      # static site -> services/docs/site/build
```

The Compose stack serves the docs at [http://localhost:3001/docs/](http://localhost:3001/docs/).
Contributor conventions live in the repository (`AGENTS.md`,
`services/docs/content/coding-practices.md`); they are not part of the user documentation site.
