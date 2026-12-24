<p align="center">
  <img src="services/web/public/brand/logo-wraith.png" alt="Wraith logo" width="128" height="128">
</p>

<h1 align="center">Wraith</h1>

<p align="center">Self-hosted, MCP-first web collection without a trace.</p>

<p align="center">
  <a href="https://github.com/getwraith/wraith/actions/workflows/ci.yml"><img src="https://github.com/getwraith/wraith/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI"></a>
  <a href="https://github.com/getwraith/wraith/releases"><img src="https://github.com/getwraith/wraith/actions/workflows/app-release.yml/badge.svg" alt="App release"></a>
  <a href="https://www.npmjs.com/package/@getwraith/cli"><img src="https://img.shields.io/npm/v/@getwraith/cli?label=cli" alt="@getwraith/cli"></a>
  <a href="LICENSE"><img src="https://img.shields.io/github/license/getwraith/wraith" alt="MIT License"></a>
</p>

Wraith turns your own MCP agent into an anonymous web-collection workspace. Your
agent inspects pages over Tor, writes repeatable recipes and workflows, runs
scheduled jobs, and delivers signed results to Slack, Discord or your webhook —
while Wraith keeps the data, credentials and delivery history on your
infrastructure. No built-in chat, no per-seat quotas.

<p align="center">
  <img src="services/web/brand/readme-opencode-demo.gif" alt="OpenCode using Wraith MCP to retrieve the 14 turtle families from the Scrape This Site iframe demo" width="840">
</p>

<p align="center"><sub>Actual OpenCode TUI capture · 5× speed · <a href="services/web/brand/readme-opencode-demo.webm">60 fps WebM</a></sub></p>

The same Turtle run in Wraith — source recipe, job workflow and results:

<p align="center">
  <img src="services/web/brand/readme-turtle-source.webp" alt="Turtle source recipe in Wraith" width="840">
</p>
<p align="center">
  <img src="services/web/brand/readme-turtle-job.webp" alt="Turtle job workflow and timeline in Wraith" width="840">
</p>
<p align="center">
  <img src="services/web/brand/readme-turtle-results.webp" alt="Turtle job results in Wraith" width="840">
</p>

## Why Wraith

- **Agent-native MCP** — remote MCP with OAuth/SSO or personal tokens; the web
  app is for setup, inspection, exports and manual edits.
- **Anonymous by default** — per-source Tor egress (or a vetted proxy pool,
  or explicit direct) enforced by a shared egress layer; no silent fallbacks.
- **Repeatable collection** — versioned recipes and workflows, previews,
  scheduled jobs, persisted results and CSV/JSON export.
- **Safe delivery** — encrypted webhook/Slack/Discord destinations, HMAC-signed
  webhooks, timestamped signatures, retries and idempotency keys.
- **Built for teams** — roles and per-user permissions, OIDC SSO with group
  mapping, invitation links, ownership handover on offboarding and an audit log.
- **One container** — web, API, MCP, scheduler, PostgreSQL, Tor, docs and
  reverse proxy all run as a single self-hosted image.

## Quick start

Requires Docker with Compose v2. No clone or `.env` is needed — internal
secrets, the database and Tor state are created under `/data` on first start.

```bash
docker run -d --name wraith -p 8080:8080 -v wraith-data:/data \
  ghcr.io/getwraith/wraith:latest
```

Open **http://localhost:8080** and complete the `/setup` wizard to create the
workspace, first admin account and optional team invitations.

- Docs: http://localhost:8080/docs/
- MCP endpoint: `http://localhost:8080/mcp`
- Pin a release: `ghcr.io/getwraith/wraith:app-v0.3.0`
- Optional setup protection: add `-e WRAITH_SETUP_TOKEN=…` before first start

Prefer Compose? One service, one command:

```bash
curl -fsSL https://raw.githubusercontent.com/getwraith/wraith/main/compose.quickstart.yaml -o compose.quickstart.yaml
docker compose -f compose.quickstart.yaml up -d
```

### Install the CLI and connect an agent

```bash
npm install -g @getwraith/cli
wraith setup --client opencode \
  --app-url http://localhost:8080 --mcp-url http://localhost:8080/mcp
wraith status --token <personal-token> --app-url http://localhost:8080
```

Supported clients: `opencode`, `claude-code`, `claude-desktop`, `codex`, `cursor`,
`vscode`, `windsurf`, `gemini`, `mistral`, plus `--client auto` detection.
OAuth-capable clients can instead connect to `http://localhost:8080/mcp` and
sign in through Wraith (including SSO). Create or revoke personal tokens under
**Settings → Your MCP access tokens**.

### Hosting

Run the same container behind your TLS reverse proxy and set the public URLs:

```bash
docker run -d --name wraith -p 127.0.0.1:8080:8080 -v wraith-data:/data \
  -e WRAITH_PUBLIC_URL=https://wraith.example.com \
  -e WRAITH_MCP_PUBLIC_URL=https://wraith.example.com/mcp \
  ghcr.io/getwraith/wraith:latest
```

Add the usual `OIDC_*` variables for SSO. For the bundled Caddy TLS profile with
separately scaled services, use `compose.release.yaml` and `.env.example`
(see [Quick start](services/docs/content/index.md#quick-start)).

## Documentation

- [First-time setup](services/docs/content/setup.md) — wizard, invites, SSO claiming, ownership handover
- [Connect an agent](services/docs/content/mcp.md) — MCP clients, OAuth/SSO and tokens
- [Team, SSO and access](services/docs/content/team-and-access.md) — roles, per-user permissions, groups, egress
- [Recipes and fields](services/docs/content/extracting-fields.md)
- [Workflows and jobs](services/docs/content/workflow-language.md)
- [Channels and delivery](services/docs/content/delivery.md) — signed webhooks, Slack/Discord, payloads and retries
- [Agent reference](services/docs/content/agent-guide.md) — tool contract and canonical agent flow
- [Architecture](services/docs/content/architecture.md) — services, run flow and data model

## Contributing

Contributions are welcome. Read [`CONTRIBUTING.md`](CONTRIBUTING.md),
[`AGENTS.md`](AGENTS.md) and
[`services/docs/content/coding-practices.md`](services/docs/content/coding-practices.md)
before opening a pull request.

For local development, clone the repository and build the stack from source:

```bash
git clone https://github.com/getwraith/wraith.git
cd wraith
cp .env.example .env
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
docker compose up -d --build
make test
```

The monorepo keeps services under `services/` (api, worker, mcp, orchestrator,
web, docs, cli, allinone) and shared Python under `packages/core/`.

## Releases

Releases follow Conventional Commits and are created automatically:

- **App** — `app-vX.Y.Z` tags publish the all-in-one image and component images
  to `ghcr.io/getwraith/wraith*` (including the bundled Caddy edge).
- **CLI** — `cli-vX.Y.Z` tags publish `@getwraith/cli` to npm and attach an
  offline tarball to the GitHub Release.

See [Releases](https://github.com/getwraith/wraith/releases) for notes and
artefacts.

## Security and license

Please report vulnerabilities privately as described in [`SECURITY.md`](SECURITY.md).
Do not open public issues containing secrets, personal data or exploit details.

Wraith is released under the [MIT License](LICENSE).
