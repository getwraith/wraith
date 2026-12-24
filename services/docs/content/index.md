# Wraith documentation

Wraith is a self-hosted, MCP-first collector for public web data. Connect your
own agent over MCP; the web app is for setup, inspection, exports and manual edits.

## Quick start

Wraith is distributed as prebuilt Docker images and an npm CLI — no checkout is
required to use it.

1. **Start the stack.**

   ```bash
   mkdir wraith && cd wraith
   curl -fsSL https://raw.githubusercontent.com/getwraith/wraith/main/compose.release.yaml -o compose.yaml
   curl -fsSL https://raw.githubusercontent.com/getwraith/wraith/main/.env.example -o .env
   # Set unique values in .env: SESSION_SECRET, WRAITH_INTERNAL_TOKEN,
   # POSTGRES_PASSWORD, TOR_CONTROL_PASSWORD
   docker compose up -d
   # online with automatic HTTPS:
   # docker compose --profile tls up -d
   ```

   Open [http://localhost:3000](http://localhost:3000) and complete the
   first-run setup wizard to create the workspace, first admin account and
   optional team invitations — or continue with SSO if OIDC is configured. See
   [First-time setup](setup.md). Docs are at
   [http://localhost:3001/docs/](http://localhost:3001/docs/). Pin a release
   with `WRAITH_VERSION=app-v0.1.0` in `.env` or use `latest`.

2. **Install the CLI and connect an agent.**

   ```bash
   npm install -g @getwraith/cli
   wraith setup --client opencode   # or --client auto
   wraith status
   ```

   `wraith setup` signs in, creates a personal MCP token and writes your MCP
   client config. OAuth-capable clients can also use just the MCP URL and sign
   in through Wraith (local account or SSO). Create or revoke tokens under
   **Settings → Your MCP access tokens**; setup details are in
   [Connect an agent](mcp.md).

3. **Build a scraper.** Ask your agent to inspect a page, confirm the source
   access mode (Tor, proxy pool, or direct), create a source, refresh a sample,
   preview a workflow and run a job. Add delivery channels under **Delivery**
   when you want results pushed to Slack, Discord or a signed webhook.

### Contributors

To modify Wraith, clone the repository and run the stack from source instead:

```bash
git clone https://github.com/getwraith/wraith.git
cd wraith
cp .env.example .env
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
docker compose up -d --build
```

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
