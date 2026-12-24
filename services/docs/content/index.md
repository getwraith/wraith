# Wraith documentation

Wraith is a self-hosted, MCP-first collector for public web data. Connect your
own agent over MCP; the web app is for setup, inspection, exports and manual edits.

## Quick start

Wraith ships as a **single all-in-one Docker image** — web app, API, MCP server,
scheduler, PostgreSQL, Tor, docs and reverse proxy in one container. No clone
or `.env` is needed: internal secrets and the database are generated under
`/data` on first start.

1. **Start Wraith.**

   ```bash
   docker run -d --name wraith -p 8080:8080 -v wraith-data:/data \
     ghcr.io/getwraith/wraith:latest
   ```

   Open [http://localhost:8080](http://localhost:8080) and complete the
   `/setup` wizard to create the workspace, first admin account and optional
   team invitations. Docs are at `/docs/`; MCP is at `http://localhost:8080/mcp`.
   The image is published for `linux/amd64` and `linux/arm64`. No browser? The
   [setup guide](setup.md#headless-setup-http-api) covers the same flow over
   HTTP. If port 8080 is taken, map another host port and set
   `WRAITH_PUBLIC_URL` to that origin.

   Or with one-service Compose:

   ```bash
   curl -fsSL https://raw.githubusercontent.com/getwraith/wraith/main/compose.quickstart.yaml -o compose.quickstart.yaml
   docker compose -f compose.quickstart.yaml up -d
   ```

2. **Install the CLI and connect an agent.**

   ```bash
   npm install -g @getwraith/cli
   wraith setup --client opencode \
     --app-url http://localhost:8080 --mcp-url http://localhost:8080/mcp
   wraith status --client opencode --app-url http://localhost:8080
   ```

   `wraith setup` signs in, creates a personal MCP token and writes your MCP
   client config. `wraith status --client opencode` reads that saved token and
   checks the app, MCP endpoint and token. The CLI defaults to
   `http://localhost:8080`; for the composable stack pass
   `--app-url http://localhost:3000 --mcp-url http://localhost:8765/mcp`.
   OAuth-capable clients can instead connect to the MCP URL and sign in through
   Wraith (local account or SSO). Tokens can be created or revoked under
   **Settings → Your MCP access tokens**.

3. **Build a scraper.** Ask your agent to inspect a page, confirm the source
   access mode (Tor, proxy pool, or direct), create a source, refresh a sample,
   preview a workflow and run a job. Add signed delivery channels under
   **Delivery** when you want results pushed to Slack, Discord or a webhook.

### Hosting and advanced deployments

Run the same single container behind your TLS reverse proxy with
`-e WRAITH_PUBLIC_URL=https://wraith.example.com` and
`-e WRAITH_MCP_PUBLIC_URL=https://wraith.example.com/mcp`; set
`WRAITH_SETUP_TOKEN` for a protected first start. For the bundled Caddy TLS
edge with separate component services, use `compose.release.yaml` and
`.env.example` from the repository:

```bash
docker compose up -d                    # composable HTTP stack
docker compose --profile tls up -d      # Caddy on 80/443 with automatic HTTPS
```

### Contributors

To modify Wraith, clone the repository and run from source:

```bash
git clone https://github.com/getwraith/wraith.git
cd wraith
cp .env.example .env
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
docker compose up -d --build
```

The all-in-one image can also be built locally with
`docker build -f services/allinone/Dockerfile -t wraith-allinone:local .`.
Contributor conventions live in the repository (`AGENTS.md`,
`services/docs/content/coding-practices.md`); they are not part of the user
documentation site.

For team SSO, roles, per-source egress (`tor` / vetted proxy pool / direct) and
the operator-supplied proxy pool, see [Team, SSO and access](team-and-access.md).

## Guides

| Guide | What it covers |
|---|---|
| [First-time setup](setup.md) | Wizard, first admin, team invitations, SSO claiming, ownership and offboarding |
| [Connect an agent](mcp.md) | Remote MCP endpoint, personal tokens, client setup and HTTPS hosting |
| [Team, SSO and access](team-and-access.md) | Roles, OIDC SSO, personal tokens, per-source egress, proxy pool and audit log |
| [Recipes & fields](extracting-fields.md) | Source recipes, CSS/JSON extraction, custom fields, transforms and exports |
| [Workflows & jobs](workflow-language.md) | Workflow YAML steps, Jinja expressions, preview and job runs |
| [Channels & delivery](delivery.md) | Signed webhooks, Slack/Discord, safe setup, retries and delivery log |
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
