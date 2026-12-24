<p align="center">
  <img src="services/web/public/brand/logo-wraith.png" alt="Wraith logo" width="128" height="128">
</p>

<h1 align="center">Wraith</h1>

<p align="center">Self-hosted, MCP-first web collection without a trace.</p>

<p align="center">
  <a href="https://github.com/getwraith/wraith/actions/workflows/ci.yml"><img src="https://github.com/getwraith/wraith/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI"></a>
  <a href="https://github.com/getwraith/wraith/actions/workflows/app-release.yml"><img src="https://github.com/getwraith/wraith/actions/workflows/app-release.yml/badge.svg" alt="App release"></a>
  <a href="https://github.com/getwraith/wraith/actions/workflows/cli-release.yml"><img src="https://github.com/getwraith/wraith/actions/workflows/cli-release.yml/badge.svg" alt="CLI release"></a>
  <a href="https://www.npmjs.com/package/@getwraith/cli"><img src="https://img.shields.io/npm/v/@getwraith/cli?label=cli" alt="@getwraith/cli npm version"></a>
  <a href="LICENSE"><img src="https://img.shields.io/github/license/getwraith/wraith" alt="MIT License"></a>
</p>

Wraith is a self-hosted, MCP-first collector for public web data. Connect your
own agent over MCP; the agent inspects pages anonymously, writes source recipes
and workflows, previews results, and creates scheduled jobs with durable
delivery. The web app is intentionally small: setup, inspection, CSV/JSON
exports and manual edits. No built-in chat.

<p align="center">
  <img src="services/web/brand/readme-opencode-demo.gif" alt="Actual OpenCode TUI session using Wraith MCP to retrieve the 14 turtle families from the Scrape This Site iframe demo" width="840">
</p>

<p align="center"><sub>Actual OpenCode TUI capture · 5× speed · sanitized public demo data · <a href="services/web/brand/readme-opencode-demo.webm">60 fps WebM</a></sub></p>

The same Turtle run in the web UI — source recipe, job workflow, and selected results:

![Turtle source recipe in Wraith with Tor egress and 14 sampled items](services/web/brand/readme-turtle-source.webp)

![Turtle job workflow and results timeline in Wraith](services/web/brand/readme-turtle-job.webp)

![Turtle job results table with 14 selected items in Wraith](services/web/brand/readme-turtle-results.webp)

Everything runs in Docker: web app, API, MCP server, docs, PostgreSQL, Tor,
Caddy (optional TLS edge) and a Go scheduler/delivery worker.

## Why Wraith

- **Agent-native** — MCP is the primary interface, with a compact web app for
  setup, inspection, exports and manual edits.
- **Anonymous by default** — target access goes through Tor or a vetted proxy
  pool and fails closed; direct access is an explicit opt-in per source.
- **Repeatable collection** — recipes, versioned workflows, previews, scheduled
  jobs, persisted results and webhook/Slack/Discord delivery.
- **Self-hosted** — one Docker Compose stack; your data and credentials stay on
  your infrastructure.

## Quick start

Wraith ships as a **single all-in-one Docker image** — web app, API, MCP server,
scheduler, PostgreSQL, Tor, docs and reverse proxy are inside one container.
No clone, `.env` file or manual secret setup is required for a local run:
internal secrets and the database are generated on first start under `/data`.

```bash
docker run -d --name wraith -p 8080:8080 -v wraith-data:/data \
  ghcr.io/getwraith/wraith:latest
```

Open [http://localhost:8080](http://localhost:8080) and complete the first-run
`/setup` wizard to create the workspace, first admin account and optional team
invitations. Docs are at [/docs/](http://localhost:8080/docs/), MCP is at
`http://localhost:8080/mcp`, and all state lives in the `wraith-data` volume.

Prefer Compose? One service, one command:

```bash
curl -fsSL https://raw.githubusercontent.com/getwraith/wraith/main/compose.quickstart.yaml -o compose.quickstart.yaml
docker compose -f compose.quickstart.yaml up -d
```

Pin a release with `ghcr.io/getwraith/wraith:app-v0.2.0` (or
`WRAITH_VERSION=app-v0.2.0`). For optional one-time setup protection add
`-e WRAITH_SETUP_TOKEN=…` before first start.

### Install the CLI and connect an agent

```bash
npm install -g @getwraith/cli
wraith setup --client opencode \
  --app-url http://localhost:8080 --mcp-url http://localhost:8080/mcp
wraith status --token <personal-token> --app-url http://localhost:8080
```

OAuth-capable MCP clients (Claude Code, OpenCode, etc.) can instead connect to
`http://localhost:8080/mcp` with OAuth sign-in — including SSO when configured.
Create or revoke personal tokens under **Settings → Your MCP access tokens**.
The **Connect** page in the app also has copyable setup for every supported
client.

### Host online

Run the same single container behind your TLS reverse proxy (or a load
balancer on your infrastructure):

```bash
docker run -d --name wraith -p 127.0.0.1:8080:8080 -v wraith-data:/data \
  -e WRAITH_PUBLIC_URL=https://wraith.example.com \
  -e WRAITH_MCP_PUBLIC_URL=https://wraith.example.com/mcp \
  -e WRAITH_SETUP_TOKEN=choose-a-one-time-setup-code \
  ghcr.io/getwraith/wraith:latest
```

If you change the host port, set `WRAITH_PUBLIC_URL` to the public origin so
OAuth discovery, invite links and SSO redirects match. For teams with OIDC SSO,
add the usual `OIDC_*` environment variables plus
`WRAITH_PUBLIC_URL=https://wraith.example.com`.

Prefer the bundled Caddy edge with separately scaled services? The composable
stack is still available:

```bash
curl -fsSL https://raw.githubusercontent.com/getwraith/wraith/main/compose.release.yaml -o compose.yaml
curl -fsSL https://raw.githubusercontent.com/getwraith/wraith/main/.env.example -o .env
# Set unique values in .env, then:
docker compose up -d
# or with bundled TLS (Caddy on 80/443):
docker compose --profile tls up -d
```

All-in-one and component images are published to GHCR for each `app-v*`
release (`ghcr.io/getwraith/wraith` plus `wraith-api`, `wraith-mcp`,
`wraith-web`, `wraith-docs`, `wraith-orchestrator`, `wraith-postgres`,
`wraith-tor`, `wraith-caddy`).

### Contributors: clone and build

For development, clone the repository and run the stack from source:

```bash
git clone https://github.com/getwraith/wraith.git
cd wraith
cp .env.example .env
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
docker compose up -d --build
```

To build and run the single-container image locally:

```bash
docker build -f services/allinone/Dockerfile -t wraith-allinone:local .
docker run -d --name wraith -p 8080:8080 -v wraith-data:/data wraith-allinone:local
```

See [`CONTRIBUTING.md`](CONTRIBUTING.md) for the checks to run before opening a
pull request.

## Connect your agent

MCP is the primary interface. There is **no shared server MCP token in `.env`**.
OAuth-capable clients can connect with just the endpoint URL and sign in through
Wraith (including SSO). Static-header clients can sign in, open **Settings → Your
MCP access tokens**, and create a personal token for their account. Tokens:

- start with `wraith_pat_` and are shown once (stored hashed);
- inherit your RBAC role and per-user permissions (`viewer` read-only, `operator`, `admin`, plus admin-managed custom permissions);
- can be narrowed or revoked at any time; OAuth tokens expire after 30 days by default.

Endpoint and auth:

```
URL:    http://localhost:8765/mcp        (loopback)
        https://<your-domain>/mcp        (with the tls profile)
Header: Authorization: Bearer <personal token>
```

Example (Claude Code):

```bash
claude mcp add --transport http wraith http://localhost:8765/mcp \
  --header "Authorization: Bearer $WRAITH_PAT"
```

Example (Codex CLI, `~/.codex/config.toml`):

```toml
[mcp_servers.wraith]
url = "http://localhost:8765/mcp"
bearer_token_env_var = "WRAITH_PAT"
```

![Actual OpenCode TUI session showing Wraith MCP retrieving the 14 turtle families from the Scrape This Site iframe demo](services/web/brand/readme-opencode-terminal.webp)

The **Connect** page in the app has copyable setup for every provider. Full
client setup, HTTPS hosting and stdio fallback are in
[`services/docs/content/mcp.md`](services/docs/content/mcp.md).

### Companion CLI

For a one-command setup, use the zero-dependency Node 20+ CLI in `services/cli/`:

```bash
node services/cli/bin/wraith.mjs setup --client opencode
node services/cli/bin/wraith.mjs setup --client claude-desktop
node services/cli/bin/wraith.mjs status
```

`wraith setup` signs in with a local account, mints a personal MCP token,
merges the Wraith server entry into the chosen client config (backing up any
existing file to `*.bak-<timestamp>` with mode `0600`), or runs `claude mcp add`
for Claude Code. Supported clients: `opencode`, `claude-code`,
`claude-desktop`, `codex`, `cursor`, `vscode`, `windsurf`, `gemini`, `mistral`.

Useful flags: `--client auto` (detect an installed client), `--token <pat>` /
`WRAITH_PAT` (skip login; good for SSO-only users), `--rotate` (replace an
existing config token), `--mcp-url`, `--app-url`, `--config <path>`, `--print`,
`--yes`. Re-running setup for JSON/JSONC clients reuses the token already in the
client config and edits it in place, preserving comments and formatting. Pass
`--token`/`WRAITH_PAT` for environment-based Codex and Mistral configs. `wraith
doctor` (or `status --token`) validates the endpoint and personal token.
`wraith uninstall --client <id|auto>` removes only the Wraith entry.

Operational commands use your personal token over MCP: `wraith sources`,
`wraith jobs`, `wraith run <job_id> [--wait]`, `wraith results <job_id>`, and
`wraith export <job_id> --format csv|json [--output file]`. Codex and Mistral
configs reference `WRAITH_PAT`, so the CLI prints the `export` line once.

The package is `@getwraith/cli` (`npm install -g @getwraith/cli`, or `npm link
services/cli` from a checkout). The release workflow publishes on a
`cli-v*` tag using the `NPM_TOKEN` repository secret. The CLI never prints
minted tokens for JSON clients.

## Using the app

- **Overview** — workspace jobs, recent runs and quick-start actions.
- **Connect** — MCP endpoint and provider setup snippets.
- **Sources** — recipes, schedules, per-source network egress badges and route checks, sample outputs. Agents ask which access mode to use (Tor, proxy pool, or direct) for each source when the request does not already specify it.
- **Jobs** — workflows, manual runs (reprocessing existing job items by default; scheduled runs stay incremental), previews with full sample content and timestamps, a results timeline graph in the job header, run history with selected results and CSV/JSON export, retry/cancel controls, delivery channels, revisions.
- **Results** (with **Runs** tab) — results grouped by job with per-job detail pages: an interactive table (search, source filter, sortable columns, pagination, expandable rows) plus CSV/JSON export.
- **Delivery** — HTTPS-only webhook/Slack/Discord destinations with encrypted URLs, one-time HMAC signing secrets, test/pause/rotate/edit/delete controls, per-channel health, and a filterable delivery log with attempts, payload size, duration, sanitized errors and manual retry. See [Channels & delivery](services/docs/content/delivery.md).
- **Settings** — workspace/account, personal MCP tokens, team users with roles and per-user permissions, team invitation links, ownership handover/delete, proxy pool, audit log.

Per-source egress options: **Tor** (default, anonymous, fails closed),
**Vetted proxy pool** (operator-supplied proxies only; fails closed), or
**Direct** (no anonymity, explicit warning; disable with `ALLOW_DIRECT_EGRESS=0`).
No free proxy lists are bundled.

## Typical agent flow

1. Inspect a page (`fetch_page` / `browser_render`) and analyze its structure.
2. Confirm the source access mode (Tor, proxy pool, or direct), create it with a validated recipe, and refresh a sample.
3. Validate and preview a workflow (filter/dedupe/sort/set/limit/condition/ai/python).
4. Create a job, run it, inspect runs and results, then export CSV/JSON or deliver to a channel.

See the [agent reference](services/docs/content/agent-guide.md), [recipes & fields](services/docs/content/extracting-fields.md)
and [workflows & jobs](services/docs/content/workflow-language.md).

## Documentation

Start at [`services/docs/content/index.md`](services/docs/content/index.md):

- [First-time setup](services/docs/content/setup.md) — setup wizard, team invites, SSO claiming, ownership handover
- [Connect an agent](services/docs/content/mcp.md)
- [Team, SSO and access](services/docs/content/team-and-access.md) — roles, OIDC SSO, tokens, egress, proxy pool
- [Recipes & fields](services/docs/content/extracting-fields.md)
- [Workflows & jobs](services/docs/content/workflow-language.md)
- [Channels & delivery](services/docs/content/delivery.md) — signed webhooks, Slack/Discord, verification and retries
- [Data model](services/docs/content/entities.md)
- [Agent reference](services/docs/content/agent-guide.md)
- [Architecture](services/docs/content/architecture.md) — Mermaid service, run-flow and ER diagrams

Docusaurus lives in `services/docs/site/` and serves `services/docs/content/` at `/docs/`:

```bash
cd services/docs/site && npm install && npm run build
```

## Releases

Wraith has two independent GitHub release tracks, both versioned automatically
from Conventional Commits:

- Write commits as Conventional Commits (`feat:`, `fix:`, `feat(cli):`,
  `fix(cli):`, `BREAKING CHANGE:`). On every push to `main`, the
  `Automatic Versioning` workflow computes the next semantic version from
  commits since the latest `app-v*` / `cli-v*` tag (pre-1.0: breaking and `feat`
  bump minor, `fix`/`perf` bump patch; other types do not bump), creates and
  pushes the new prefixed tag(s), and dispatches the matching release workflow.
  Release tags are the version source of truth; the CLI release workflow aligns
  the packaged `package.json` version to its tag before publishing. There is no
  manual bump or tag step, and no direct push to protected `main`.
- **Wraith App** — tag `app-vX.Y.Z` (or `app-vX.Y.Z-rc.1`). The
  `Wraith App release` workflow runs Python/Go verification, builds and pushes
  the app images to GHCR (`wraith-api`, `wraith-mcp`, `wraith-web`,
  `wraith-docs`, `wraith-orchestrator`, `wraith-postgres`, `wraith-tor`), and
  creates a GitHub Release titled `Wraith App vX.Y.Z` with generated notes and
  source archives.
- **Wraith CLI** — tag `cli-vX.Y.Z`. The `Wraith CLI release` workflow runs CLI
  tests, verifies the tag matches `package.json`, publishes `@getwraith/cli` to
  npm with provenance (falling back to an idempotent `npm stage publish` for
  staging-only tokens), verifies the registry version or staged listing, and
  creates a separate GitHub Release titled `Wraith CLI vX.Y.Z` with the
  standalone `getwraith-cli-X.Y.Z.tgz` offline package.

Repository secrets:
- `NPM_TOKEN` — publishes the CLI npm package when present (a publish-capable
  token publishes immediately; a staging-only token stages the version for
  approval in npm). Without it, the `Wraith CLI` GitHub Release and offline
  tarball are still created.
- `GITHUB_TOKEN` — built in; used for GHCR image pushes and GitHub Release creation.

The app and CLI workflows never create or update each other's releases.

## Verification

```bash
.venv/bin/python -m pytest -q                  # unit/API/raw pass-through/RBAC tests
cd services/web && npm run build                 # web production build
cd services/docs/site && npm run build           # docs build
node --test services/cli/test/*.test.mjs      # companion CLI tests
cd services/orchestrator && go build ./... && go vet ./...
.venv/bin/python scripts/smoke_new_stack.py    # full-stack smoke
```

`make test`, `make smoke` and `make matrix` wrap these. For live scraping checks
see `scripts/scrape_matrix.py`.

## Security & license

Please do not open public issues containing secrets, personal data or exploit
details. See [`SECURITY.md`](SECURITY.md) for private vulnerability reporting
and secret-handling guidance.

Wraith is released under the [MIT License](LICENSE).

## Contributing

Read [`CONTRIBUTING.md`](CONTRIBUTING.md), [`AGENTS.md`](AGENTS.md) and
[`services/docs/content/coding-practices.md`](services/docs/content/coding-practices.md).
Key rules: all target access goes through `anonymity.egress`; MCP tool results
pass through raw scraped data (page text/HTML, item titles/content, field values
and samples) to the connected agent.

Project layout (per-service monorepo):

```
services/
  api/             FastAPI app, auth/RBAC/audit, migrations, API Dockerfile
  worker/          Python scraping/recipe/workflow/delivery modules + tests
  mcp/             MCP server (stdio + Streamable HTTP) + slim Dockerfile
  orchestrator/    Go scheduler + River delivery worker
  web/             Next.js UI; brand/ sources/builders; public/brand runtime assets
  docs/            content/ Markdown guides; site/ Docusaurus; Dockerfile/nginx
  cli/             zero-dependency Node companion CLI (`wraith setup/status`)
  allinone/        single-container image (web, API, MCP, scheduler, PostgreSQL, Tor, docs, nginx)
  postgres/        PostgreSQL image + entrypoint
  tor/             Tor sidecar image/config
  caddy/           optional TLS edge Caddyfile
packages/
  core/            shared Python: wraith_core/ domain + anonymity/ egress
scripts/           smoke test, scraping matrix, helper scripts
compose.yaml       service wiring and local ports
```
