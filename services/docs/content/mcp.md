# Connect an agent

For the compact agent-oriented tool contract and build sequence, see
[`agent-guide.md`](agent-guide.md) (also mirrored at `/llms.txt` on the docs site).

Wraith is MCP-first and MCP-only for agents: users connect their own agent to
the remote MCP endpoint and build scrapers from there. The web UI is for
checking state, manual CSV/JSON exports and manual edits by technical users.
There is no built-in chat.

The MCP server exposes the same operations as the web UI: inspect pages,
analyze recipes, create sources, refresh samples, validate and preview
workflows, create and run jobs, and inspect items and delivery. Tool results
pass through the full API payloads, including raw page text, HTML, item
titles/content, field values and sample previews.

## Remote MCP (default)

With the all-in-one quick start the MCP endpoint is
`http://localhost:8080/mcp` on the same origin as the app. The composable
Compose stack runs a dedicated `mcp` service on port 8765 and is what the
examples below use.

```bash
# in .env — no shared MCP token is configured
WRAITH_MCP_PORT=8765
WRAITH_MCP_BIND_ADDRESS=127.0.0.1
WRAITH_MCP_PUBLIC_URL=http://localhost:8765/mcp

docker compose --env-file .env -f compose.yaml up -d --build
```

- Endpoint: `http://localhost:8765/mcp`
- Transport: Streamable HTTP (stateful sessions)
- Authentication: OAuth browser sign-in (including SSO) **or** static
  `Authorization: Bearer <personal token>`. Create personal tokens under
  **Settings → Your MCP access tokens**; every token inherits the owner's
  effective role and per-user permissions and is stored hashed. There is no
  environment/server token.
- OAuth discovery: `GET /.well-known/oauth-protected-resource` on the MCP
  origin and `GET /.well-known/oauth-authorization-server` on the web/API
  origin. OAuth-capable clients can connect with just the endpoint URL, sign in
  through the browser (local account or SSO), and approve the client consent
  page. Issued tokens expire after `WRAITH_OAUTH_TOKEN_DAYS` (default 30) and
  are listed/revocable in Settings.
- Health check (unauthenticated, no secrets): `GET http://localhost:8765/healthz`
- The endpoint fails closed: missing, revoked, expired or unknown tokens return
  401 with `WWW-Authenticate: Bearer resource_metadata="..."`; role and
  per-user permissions are enforced at the API/tool boundary. With
  `WRAITH_MCP_REQUIRE_HTTPS=1`, plain-HTTP requests return 403.
- Loopback binding (`127.0.0.1`) is the default; use the TLS profile below when
  hosting online.

The **Agent** page in the web UI shows the endpoint, readiness, and a copyable
client configuration snippet. It never displays the token value.

### Companion CLI

Install the published CLI with Node.js 20+:

```bash
npm install -g @getwraith/cli
wraith setup --client opencode
wraith setup --client claude-desktop
wraith status --client opencode
```

From a repository checkout you can also run `node services/cli/bin/wraith.mjs`
with the same arguments.

`setup` signs in with a local account, mints a personal token, and merges the
Wraith MCP entry into the selected client config (backing up existing files to
`*.bak-<timestamp>` with mode `0600`). JSON/JSONC files are edited in place so
comments and formatting survive. Supported clients: `opencode`, `claude-code`,
`claude-desktop`, `codex`, `cursor`, `vscode`, `windsurf`, `gemini`, `mistral`,
plus `--client auto` detection.

The CLI defaults to `http://localhost:8080` and derives the MCP URL from the
app URL, matching the all-in-one quick start. For the composable stack pass
`--app-url http://localhost:3000 --mcp-url http://localhost:8765/mcp`.
Re-running setup for JSON/JSONC clients checks the token already in the client
config against the target MCP endpoint and reuses it only if accepted; a stale
or foreign token is replaced with a freshly minted one. Add `--rotate` to force
a new token. For Codex/Mistral TOML configs, pass `--token`/`WRAITH_PAT` to
reuse an existing token. Use `--token <personal-token>` (or `WRAITH_PAT`) to
skip sign-in, `--config <path>` to choose a file, `--print` to preview, or
`--yes` for non-interactive setup. Codex and Mistral use `WRAITH_PAT` as an
env reference and print the export line.

`wraith doctor` / `wraith status` validates the app, MCP health and the personal
token. Pass `--token`/`WRAITH_PAT` or `--client <id|auto>` to read the saved
token from that client config without copying it by hand. `wraith uninstall --client <id|auto>` removes only the Wraith
entry. Operational commands use the personal token over MCP:

```bash
wraith sources
wraith jobs
wraith run 15 --wait
wraith results 15
wraith export 15 --format csv --output results.csv
```

The package is published as `@getwraith/cli`; install with `npm install -g
@getwraith/cli` or run from a checkout with `node services/cli/bin/wraith.mjs`.

### Provider setup

Any client that supports MCP Streamable HTTP with request headers works. The
same instructions are shown on the **MCP** page in the web UI. Replace
`<WRAITH_PAT>` / the env-var reference with a personal token from **Settings →
Your MCP access tokens**.

#### Claude Code (Anthropic CLI)

```bash
claude mcp add --transport http wraith http://localhost:8765/mcp \
  --header "Authorization: Bearer $WRAITH_PAT"
```

#### Claude Desktop (Anthropic desktop)

Add to `claude_desktop_config.json`, then restart:

```json
{
  "mcpServers": {
    "wraith": {
      "type": "http",
      "url": "http://localhost:8765/mcp",
      "headers": { "Authorization": "Bearer <WRAITH_PAT>" }
    }
  }
}
```

#### Codex CLI (OpenAI)

Export `WRAITH_PAT` in the shell that starts Codex, then add to
`~/.codex/config.toml` (or a project `.codex/config.toml`):

```toml
[mcp_servers.wraith]
url = "http://localhost:8765/mcp"
bearer_token_env_var = "WRAITH_PAT"
```

#### OpenCode

Add to `opencode.jsonc` (project or global):

```jsonc
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "servers": {
      "wraith": {
        "type": "remote",
        "url": "http://localhost:8765/mcp",
        "oauth": false,
        "headers": { "Authorization": "Bearer {env:WRAITH_PAT}" }
      }
    }
  }
}
```

Export `WRAITH_PAT` in the environment where OpenCode runs. The
`oauth: false` prevents OpenCode from attempting OAuth discovery on a
static-token server.

#### Mistral Vibe CLI

Add to `~/.vibe/config.toml` (or use `vibe mcp add`):

```toml
[[mcp_servers]]
name = "wraith"
transport = "streamable-http"
url = "http://localhost:8765/mcp"

[mcp_servers.auth]
type = "static"
api_key_env = "WRAITH_PAT"
api_key_header = "Authorization"
api_key_format = "Bearer {token}"
```

Export `WRAITH_PAT` in the environment where Vibe runs.

#### Cursor

Add to `.cursor/mcp.json` (project) or `~/.cursor/mcp.json` (global):

```json
{
  "mcpServers": {
    "wraith": {
      "url": "http://localhost:8765/mcp",
      "headers": { "Authorization": "Bearer ${env:WRAITH_PAT}" }
    }
  }
}
```

#### VS Code / GitHub Copilot

Add to `.vscode/mcp.json` (or use **Chat: Open Customizations → MCP Servers →
Add Server → HTTP**), then replace the token placeholder:

```json
{
  "servers": {
    "wraith": {
      "type": "http",
      "url": "http://localhost:8765/mcp",
      "headers": { "Authorization": "Bearer <WRAITH_PAT>" }
    }
  }
}
```

#### Gemini CLI (Google)

```bash
gemini mcp add --transport http \
  --header "Authorization: Bearer $WRAITH_PAT" \
  wraith http://localhost:8765/mcp
```

Or in `~/.gemini/settings.json` under `mcpServers` use `httpUrl` for
Streamable HTTP with the same `headers` object.

#### Windsurf

Add to `~/.codeium/windsurf/mcp_config.json`, then refresh the MCP panel:

```json
{
  "mcpServers": {
    "wraith": {
      "serverUrl": "http://localhost:8765/mcp",
      "headers": { "Authorization": "Bearer ${env:WRAITH_PAT}" }
    }
  }
}
```

#### Other MCP clients

Use the endpoint URL with `Authorization: Bearer <token>`. Some clients use
`type: "http"`, others `streamable-http`. If a field name differs in a newer
client version, follow that client's current MCP docs; the transport and header
are the stable part.

Restart the client after editing its MCP config.

### Hosting online with TLS (required beyond localhost)

The remote MCP endpoint and web UI bind to `127.0.0.1` by default. A bearer
token sent over plain HTTP on a public interface can be intercepted, so plain
HTTP is only acceptable on loopback. For online hosting use the bundled Caddy
TLS profile:

```bash
# .env
WRAITH_DOMAIN=wraith.example.com
WRAITH_MCP_PUBLIC_URL=https://wraith.example.com/mcp
WRAITH_MCP_REQUIRE_HTTPS=1
COOKIE_SECURE=1
WRAITH_BIND_ADDRESS=127.0.0.1

docker compose --profile tls up -d --build
```

What this does:

- Caddy listens on ports 80 and 443, obtains/renews a Let's Encrypt certificate
  for `WRAITH_DOMAIN`, and redirects HTTP to HTTPS.
- `/mcp`, `/.well-known/oauth-protected-resource*` and `/healthz` are proxied
  to `mcp:8765`; all other paths (including
  `/.well-known/oauth-authorization-server` and the API) go to `web:3000`.
  Ports 3000, 3001 and 8765 stay bound to loopback.
- HSTS, `X-Content-Type-Options: nosniff` and a referrer policy are added.
- Caddy sends `X-Forwarded-Proto: https`. With
  `WRAITH_MCP_REQUIRE_HTTPS=1`, the MCP service rejects plain-HTTP `/mcp`
  requests with `403` and `{"detail":"HTTPS is required for the remote MCP endpoint."}`.
  `/healthz` remains reachable for container health checks; it exposes no data.

Set every provider snippet above to the HTTPS URL
(`https://wraith.example.com/mcp`). The web UI runs at
`https://wraith.example.com` and uses secure cookies (`COOKIE_SECURE=1`).

If using Caddy for a local test domain, set `WRAITH_DOMAIN=localhost`; Caddy
then uses its local internal CA, which clients must trust.

#### External reverse proxy or native TLS

If TLS terminates elsewhere (Nginx, Traefik, a cloud load balancer):

1. Forward `https://wraith.example.com/mcp` and
   `https://wraith.example.com/.well-known/oauth-protected-resource*` to
   `mcp:8765` / the private host, preserving paths and setting
   `X-Forwarded-Proto: https`. Forward
   `https://wraith.example.com/.well-known/oauth-authorization-server` and
   `/api/*` to the web/API origin.
2. Set `WRAITH_PUBLIC_URL=https://wraith.example.com`,
   `WRAITH_MCP_PUBLIC_URL=https://wraith.example.com/mcp` and
   `WRAITH_MCP_REQUIRE_HTTPS=1`. Keep `WRAITH_MCP_BIND_ADDRESS=127.0.0.1` when
   the proxy runs on the same host, or bind to a private interface only.
3. Enable `COOKIE_SECURE=1` so the web session cookie is HTTPS-only.

Alternatively, give the MCP service its own certificate and key and enable
native TLS:

```bash
WRAITH_MCP_TLS_CERT=/path/in/container/tls.crt
WRAITH_MCP_TLS_KEY=/path/in/container/tls.key
```

Both paths must be set together; the service refuses to start with only one.

Treat personal tokens as account credentials: they inherit your role and can
create or delete sources and jobs when permitted. Revoke and re-create a token
if exposed, and never put it in URLs. Do not publish ports 3000, 8765 or 3001
directly to the internet.

The MCP endpoint is intentionally separate from the web login/session. The web
UI uses session cookies and CSRF; MCP clients use the bearer token.

## Local stdio fallback

If you do not want to expose a port at all, the same server runs over stdio
inside the API container:

```bash
docker compose --env-file .env -f compose.yaml exec -T api \
  python -m wraith_mcp.server
```

Example local client config:

```json
{
  "mcpServers": {
    "wraith": {
      "command": "docker",
      "args": [
        "compose",
        "--env-file", "/absolute/path/to/wraith/.env",
        "-f", "/absolute/path/to/wraith/compose.yaml",
        "exec", "-T", "api",
        "python", "-m", "wraith_mcp.server"
      ]
    }
  }
}
```

`scripts/wraith-mcp.sh` wraps this stdio command. Remote Streamable HTTP is the
recommended path; stdio is for local-only setups.

## Tools

37 tools are exposed; the main flow is:

1. `wraith_overview` — counts of sources, jobs and pending/sent delivery.
2. `list_sources`, `get_source`, `list_jobs`, `get_job` — understand current state.
3. `fetch_page`, `browser_render`, `analyze_page` — inspect a target anonymously;
   returns page text, optional HTML, DOM structure/counts, links and analysis data.
   Pass `egress_mode` (`tor` default for inspection, `proxies`, or `direct`)
   when diagnosing a target. `inspect_dom` returns matching elements for a CSS
   selector without creating anything.
4. `validate_recipe` / `probe_recipe` → `create_source` / `update_source` — build
   and test the recipe without creating a revision until it extracts items.
   Before creating a source, ask the operator which access mode that source
   should use (**Tor**, **proxy pool**, or **direct**) unless they already
   stated it in their request; agents must pass `egress_mode` explicitly and
   must not assume Tor or silently switch modes. For `proxies`, optionally pass
   `proxy_selector` (provider, tag, country, ASN or proxy name) to select a
   subset of the vetted pool.
5. `refresh_sample` — run the source once and store a sample snapshot for previews.
6. `validate_workflow` → `preview_workflow` / `preview_job` — shape the workflow
   with per-step counts against samples; previews evaluate full sample content
   and include sample timestamps plus truncation warnings when `sample_limit`
   omits sampled items.
7. `create_job` / `update_job` → `run_job` (optionally `wait=true`;
   `reprocess_existing=true` by default for manual runs; `proxy_session=rotate`
   per request or `sticky` one proxy per job run, overridable per run) /
   `wait_for_run` →
   `list_runs` / `get_run` → `list_job_results` / `export_job_results` — run and
   verify; manual reruns and workflow revisions evaluate existing job items,
   while scheduled runs remain incremental. `get_run` and `list_job_results`
   include the workflow-selected items with full field values and run
   `egress_metrics` (requests, block/challenge rates, status counts), and job
   pages expose retry/cancel history in the UI.
8. `list_items` — inspect stored items with full titles, content and field values.
9. `list_channels`, `create_channel`, `update_channel`, `test_channel`,
   `rotate_channel_secret`, `queue_status`, `list_deliveries`,
   `retry_delivery` — delivery. Channels accept HTTPS destinations only and
   generic webhooks return a one-time `signing_secret` for HMAC verification
   (`X-Wraith-Signature`, `X-Wraith-Timestamp`, `X-Wraith-Delivery`). See
   [Channels & delivery](delivery.md) for payloads and verification.
10. `delete_source`, `delete_job`, `delete_channel` — only on explicit operator
    request; source/job/channel edits are versioned/audited, deletes are not.

Tool failures return `{"ok": false, "error": "...", "error_type": "..."}`. Error
categories are stable and non-sensitive (`timeout`, `blocked`, `unreachable`,
`selector_not_found`, `empty_page`, `validation_error`, `not_found`,
`permission_denied`, `conflict`, `run_failed`, `browser_render_failed`, and
similar); internal route, proxy and infrastructure details are not exposed.

Recommended agent prompt:

> Use Wraith MCP to build and verify a scraper for this public listing page. Inspect
> it anonymously, propose and validate a recipe, refresh a sample and check the
> extracted fields, preview a workflow that drops empty titles, dedupes by URL and
> caps at 20, then create the job and run it once. Do not create delivery channels
> or delete anything unless I ask.

## UI role

The web UI is not a chat client. It exists for humans to:

- inspect sources, jobs, runs, items and delivery state (read-only checks),
- export results and runs as **CSV or JSON** from the **Results** and **Runs**
  views (current filters applied; exports stream the raw collected rows for
  offline analysis),
- manually edit recipes/workflows in CodeMirror or create sources/jobs for
  technical users who prefer explicit control.

All agent-driven creation and iteration should go through MCP.

## Verification

```bash
curl -s http://127.0.0.1:8765/healthz
# {"ok":true,"service":"wraith-mcp","configured":true,"transport":"streamable-http","auth":"account-token","require_https":false}

curl -s -o /dev/null -w '%{http_code}\n' -X POST http://127.0.0.1:8765/mcp \
  -H 'Content-Type: application/json' -d '{"jsonrpc":"2.0","id":1,"method":"initialize"}'
# 401 without the bearer token
```

`scripts/smoke_new_stack.py` also checks the web-reported MCP status.

## Security boundary

- The remote MCP endpoint (and stdio server) passes API payloads through
  unchanged, including raw scraped content, item values and samples. Internal
  infrastructure errors are still sanitized by `clean_error`.
- Keep `WRAITH_INTERNAL_TOKEN` out of git; MCP credentials are per-account
  personal tokens managed in Settings (hashed at rest, revocable).
- Never expose the MCP port or web UI over plain HTTP on a public interface.
  Use the TLS profile with `WRAITH_MCP_REQUIRE_HTTPS=1` and `COOKIE_SECURE=1`.
- Team deployments use per-user personal MCP tokens (`wraith_pat_…`) with
  viewer/operator/admin roles. There is no shared environment token. See
  [Team, SSO and access](team-and-access.md) for OIDC SSO and RBAC.
