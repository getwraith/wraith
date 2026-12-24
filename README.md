<p align="center">
  <img src="services/web/public/brand/logo-wraith.png" alt="Wraith logo" width="128" height="128">
</p>

<h1 align="center">Wraith</h1>

<p align="center">Self-hosted, MCP-first web collection without a trace.</p>

<p align="center">
  <a href="https://getwraith.github.io/wraith-website/"><img src="https://img.shields.io/badge/Website-getwraith.github.io-3ed9c6?labelColor=0a1114" alt="Wraith website"></a>
  <a href="https://getwraith.github.io/wraith-website/docs/"><img src="https://img.shields.io/badge/Docs-getwraith.github.io-3ed9c6?labelColor=0a1114" alt="Wraith docs"></a>
  <a href="https://github.com/getwraith/wraith/actions/workflows/ci.yml"><img src="https://github.com/getwraith/wraith/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI"></a>
  <a href="https://github.com/getwraith/wraith/releases"><img src="https://github.com/getwraith/wraith/actions/workflows/app-release.yml/badge.svg" alt="App release"></a>
  <a href="https://www.npmjs.com/package/@getwraith/cli"><img src="https://img.shields.io/npm/v/@getwraith/cli?label=cli" alt="@getwraith/cli"></a>
  <a href="LICENSE"><img src="https://img.shields.io/github/license/getwraith/wraith" alt="MIT License"></a>
</p>

Wraith gives your own MCP agent a private place to collect public web data. Connect
Claude Code, OpenCode, Codex or another MCP client, point it at a page, and let it
inspect the site over Tor, write a repeatable recipe and workflow, run a job and
send the results to Slack, Discord or your own webhook. Everything runs on your
laptop or server, with your data and credentials staying under your control.

## Why we built Wraith

Web scraping is one of the oldest jobs on the web, and somehow it never gets
easier. Every site has its own markup, its own quirks and its own defenses.
Selectors break when a class name changes, pages render content with JavaScript
after the first request, pagination and rate limits get in the way, and a
scraper that worked last month quietly starts returning nothing.

Agents changed the hard part. Give an LLM a URL and it can read the page,
understand the layout and pull out the fields you asked for. The catch is that
it has to do that for every single page. Re-reading the same HTML on every run
burns tokens on scripts, styles and boilerplate just to get a few values —
expensive, slow and unnecessary when the page is already understood.

Wraith splits that work in two. Your agent uses its reasoning once to explore a
site and build a repeatable scraper for it; from then on, the scraper runs as
plain code. Collection becomes cheap, deterministic and schedulable, and when a
site changes, your agent can update the recipe instead of starting over. Agent
intelligence where it helps, code where it belongs.

<p align="center">
  <img src="services/web/brand/readme-opencode-demo.gif" alt="OpenCode using Wraith MCP to retrieve the 14 turtle families from the Scrape This Site iframe demo" width="840">
</p>

<p align="center"><sub>OpenCode using Wraith over MCP · 5× speed · <a href="services/web/brand/readme-opencode-demo.webm">60 fps WebM</a></sub></p>

That same turtle run shows up in the web app as a source recipe, a job workflow and
a results table:

<p align="center">
  <img src="services/web/brand/readme-turtle-source.webp" alt="Turtle source recipe in Wraith" width="840">
</p>
<p align="center">
  <img src="services/web/brand/readme-turtle-job.webp" alt="Turtle job workflow and timeline in Wraith" width="840">
</p>
<p align="center">
  <img src="services/web/brand/readme-turtle-results.webp" alt="Turtle job results in Wraith" width="840">
</p>

## What you can do with it

- **Work through your agent** — the remote MCP server handles OAuth/SSO sign-in and
  personal tokens. The web app is there when you want to check state, inspect
  results, export data or make manual edits.
- **Choose how traffic leaves** — each source can use Tor, a vetted proxy pool or an
  explicit direct connection. Tor and the proxy pool fail closed, and the choice is
  made per source.
- **Build collections that repeat** — turn a page into a versioned recipe and
  workflow, preview the output against a sample, schedule jobs and keep results in
  one place. Export anything as CSV or JSON.
- **Deliver results safely** — send output to Slack, Discord or a generic webhook.
  Webhook destinations are encrypted at rest and their requests are signed with a
  timestamped HMAC so your receiver can verify them.
- **Bring your team** — give people viewer, operator or admin roles, narrow their
  permissions per user, connect an OIDC provider and map groups to roles. Invitation
  links help teammates join, and an admin can take over a departing user's sources,
  jobs and channels.
- **Run it as one container** — the web app, API, MCP server, scheduler, PostgreSQL,
  Tor and reverse proxy are all bundled in a single image.

## Quick start

You need Docker. The container creates its own internal secrets, database and
Tor state under `/data` the first time it starts.

```bash
docker run -d --name wraith -p 8080:8080 -v wraith-data:/data \
  ghcr.io/getwraith/wraith:latest
```

Open **http://localhost:8080** and the setup wizard will help you create your
workspace, the first admin account and any initial team invitations. No browser
or scripting the first run? The [setup guide](https://getwraith.github.io/wraith-website/docs/setup/#headless-setup-http-api)
documents the same flow over HTTP.

If port 8080 is already in use, publish another host port and set
`WRAITH_PUBLIC_URL` to match so links, OAuth discovery and invite URLs stay
correct:

```bash
docker run -d --name wraith -p 8090:8080 -v wraith-data:/data \
  -e WRAITH_PUBLIC_URL=http://localhost:8090 \
  ghcr.io/getwraith/wraith:latest
```

- Docs live at https://getwraith.github.io/wraith-website/docs/
- The MCP endpoint is `http://localhost:8080/mcp`
- The all-in-one image is published for `linux/amd64` and `linux/arm64`
- To pin a version, use `ghcr.io/getwraith/wraith:app-v0.3.2`
- For an extra layer of protection during first-run setup, start with
  `-e WRAITH_SETUP_TOKEN=…`

If you prefer Compose, it's one service and one command:

```bash
curl -fsSL https://raw.githubusercontent.com/getwraith/wraith/main/compose.quickstart.yaml -o compose.quickstart.yaml
docker compose -f compose.quickstart.yaml up -d
```

### Connect the CLI and an agent

```bash
npm install -g @getwraith/cli
wraith setup --client opencode \
  --app-url http://localhost:8080 --mcp-url http://localhost:8080/mcp
wraith status --client opencode --app-url http://localhost:8080
```

`wraith setup` works with `opencode`, `claude-code`, `claude-desktop`, `codex`,
`cursor`, `vscode`, `windsurf`, `gemini` and `mistral`; `--client auto` picks an
installed client for you. The CLI defaults to `http://localhost:8080`; pass
`--app-url http://localhost:3000 --mcp-url http://localhost:8765/mcp` when using
the composable stack. Clients that support OAuth can also connect straight to
`http://localhost:8080/mcp` and sign in through Wraith, including SSO. You can
create or revoke personal tokens anytime under **Settings → Your MCP access tokens**.

### Put it online

Run the same container behind your TLS reverse proxy and tell it your public URLs:

```bash
docker run -d --name wraith -p 127.0.0.1:8080:8080 -v wraith-data:/data \
  -e WRAITH_PUBLIC_URL=https://wraith.example.com \
  -e WRAITH_MCP_PUBLIC_URL=https://wraith.example.com/mcp \
  ghcr.io/getwraith/wraith:latest
```

Add your `OIDC_*` variables to enable SSO. If you'd rather run separate services
behind the bundled Caddy TLS edge, `compose.release.yaml` and `.env.example` are
ready for that — see the [Quick start guide](https://getwraith.github.io/wraith-website/docs/#quick-start).

## Documentation

Read the documentation at **[getwraith.github.io/wraith-website/docs](https://getwraith.github.io/wraith-website/docs/)**, or visit the **[Wraith website](https://getwraith.github.io/wraith-website/)** for the product tour and demo. The documentation source lives in the [`getwraith/wraith-website`](https://github.com/getwraith/wraith-website) repository under `docs/`.

- [First-time setup](https://getwraith.github.io/wraith-website/docs/setup/) — wizard, invites, SSO on first login, ownership handover
- [Connect an agent](https://getwraith.github.io/wraith-website/docs/mcp/) — MCP clients, OAuth/SSO and tokens
- [Team, SSO and access](https://getwraith.github.io/wraith-website/docs/team-and-access/) — roles, per-user permissions, groups and egress
- [Recipes and fields](https://getwraith.github.io/wraith-website/docs/extracting-fields/)
- [Workflows and jobs](https://getwraith.github.io/wraith-website/docs/workflow-language/)
- [Channels and delivery](https://getwraith.github.io/wraith-website/docs/delivery/) — signed webhooks, Slack/Discord, payloads and retries
- [Agent reference](https://getwraith.github.io/wraith-website/docs/agent-guide/) — the MCP tools and a typical build flow
- [Architecture](https://getwraith.github.io/wraith-website/docs/architecture/) — services, request flow and data model

## Contributing

Contributions are welcome! Please read [`CONTRIBUTING.md`](CONTRIBUTING.md),
our [`Code of Conduct`](CODE_OF_CONDUCT.md), [`AGENTS.md`](AGENTS.md) and
[`coding-practices.md`](https://github.com/getwraith/wraith-website/blob/main/docs/content/coding-practices.md)
before opening a pull request.

To run Wraith from source:

```bash
git clone https://github.com/getwraith/wraith.git
cd wraith
cp .env.example .env
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
docker compose up -d --build
make test
```

Services live under `services/` (api, worker, mcp, orchestrator, web, cli,
allinone) and shared Python code lives in `packages/core/`. Documentation lives
in [`getwraith/wraith-website`](https://github.com/getwraith/wraith-website).

## Contributors

Thanks to everyone who has contributed to Wraith!

<p align="center">
  <a href="https://github.com/navigator2504">
    <img src="https://github.com/navigator2504.png?size=120" width="100" height="100" alt="navigator2504">
    <br>
    <sub><b>navigator2504</b></sub>
  </a>
</p>

Want to see your name and avatar here? Check out the
[contributing guide](CONTRIBUTING.md).

## Releases

Releases are cut automatically from Conventional Commits:

- **App** — `app-vX.Y.Z` tags build and push the all-in-one image and the component
  images to `ghcr.io/getwraith/wraith*`, including the Caddy edge image.
- **CLI** — `cli-vX.Y.Z` tags publish `@getwraith/cli` to npm and attach an offline
  tarball to the GitHub Release.

Head to [Releases](https://github.com/getwraith/wraith/releases) for notes and
downloads.

## Security and license

Think you've found a vulnerability? Please follow [`SECURITY.md`](SECURITY.md) for
private reporting and secret handling.

Wraith is released under the [MIT License](LICENSE).

## Thank you, open source

Wraith stands on the shoulders of these open-source projects and the people who
maintain them. Thank you!

**Runtime & infrastructure** — [PostgreSQL](https://www.postgresql.org/) · [Tor](https://www.torproject.org/) · [nginx](https://nginx.org/) · [Caddy](https://caddyserver.com/) · [Supervisor](https://supervisord.org/) · [tini](https://github.com/krallin/tini) · [Alpine Linux](https://alpinelinux.org/) · [Debian](https://www.debian.org/) · [Python](https://www.python.org/) · [Node.js](https://nodejs.org/) · [Go](https://go.dev/)

**Backend & worker** — [FastAPI](https://fastapi.tiangolo.com/) · [Uvicorn](https://www.uvicorn.org/) · [Pydantic](https://docs.pydantic.dev/) · [SQLAlchemy](https://www.sqlalchemy.org/) · [psycopg](https://www.psycopg.org/) / [psycopg-pool](https://www.psycopg.org/psycopg3/docs/advanced/pool.html) · [Alembic](https://alembic.sqlalchemy.org/) · [itsdangerous](https://itsdangerous.palletsprojects.com/) · [cryptography](https://cryptography.io/) · [Requests](https://requests.readthedocs.io/) · [PySocks](https://github.com/Anorov/PySocks) · [HTTPX](https://www.python-httpx.org/) · [Jinja](https://jinja.palletsprojects.com/) · [PyYAML](https://pyyaml.org/) · [Beautiful Soup](https://www.crummy.com/software/BeautifulSoup/) · [lxml](https://lxml.de/) · [defusedxml](https://github.com/tiran/defusedxml) · [python-multipart](https://github.com/Kludex/python-multipart) · [Patchright](https://github.com/Kaliiiiiiiiii-Vinyzu/patchright-python) / [Playwright](https://playwright.dev/python/) / [Chromium](https://www.chromium.org/) · [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk)

**Web app** — [Next.js](https://nextjs.org/) · [React](https://react.dev/) · [TypeScript](https://www.typescriptlang.org/) · [CodeMirror](https://codemirror.net/) ([@uiw/react-codemirror](https://github.com/uiwjs/react-codemirror), [@codemirror](https://github.com/codemirror), [Lezer](https://lezer.codemirror.net/)) · [Lucide](https://lucide.dev/) · [Recharts](https://recharts.org/) · [react-markdown](https://github.com/remarkjs/react-markdown) · [remark-gfm](https://github.com/remarkjs/remark-gfm) · [Assistant UI](https://github.com/assistant-ui/assistant-ui)

**Docs** — [Docusaurus](https://docusaurus.io/) · [MDX](https://mdxjs.com/) · [Mermaid](https://mermaid.js.org/) · [@mermaid-js/layout-elk](https://www.npmjs.com/package/@mermaid-js/layout-elk) · [Prism React Renderer](https://github.com/FormidableLabs/prism-react-renderer)

**Orchestrator** — [River](https://riverqueue.com/) · [pgx](https://github.com/jackc/pgx) · [tidwall/gjson](https://github.com/tidwall/gjson) / [sjson](https://github.com/tidwall/sjson) · [golang.org/x/sync](https://pkg.go.dev/golang.org/x/sync) · [golang.org/x/text](https://pkg.go.dev/golang.org/x/text)

**Testing** — [pytest](https://pytest.org/) · [pytest-asyncio](https://github.com/pytest-dev/pytest-asyncio) · [pytest-cov](https://github.com/pytest-dev/pytest-cov) · [pytest-mock](https://github.com/pytest-dev/pytest-mock) · [Node.js test runner](https://nodejs.org/api/test.html)

The CLI is intentionally zero-dependency and uses only Node.js built-ins.
Transitive dependencies are pinned in `requirements.txt`, `services/web/package-lock.json`,
`docs/site/package-lock.json` (in `getwraith/wraith-website`) and `services/orchestrator/go.sum`.
