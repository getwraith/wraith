# Wraith all-in-one image

`ghcr.io/getwraith/wraith` is a single-container build of Wraith aimed at
one-command local runs and simple hosting.

It bundles:

- Next.js web app, FastAPI API, remote MCP server, Go scheduler/delivery worker
- PostgreSQL database (data under `/data/pg`)
- Tor SOCKS + control ports (data under `/data/tor`)
- nginx reverse proxy on port `8080`

## Run

```bash
docker run -d --name wraith -p 8080:8080 -v wraith-data:/data \
  ghcr.io/getwraith/wraith:latest
```

Open http://localhost:8080 and complete `/setup`. The published image supports
`linux/amd64` and `linux/arm64` (including Apple Silicon Docker).

- API + web + MCP: `http://localhost:8080`
- Docs: https://getwraith.github.io/wraith-website/docs/
- MCP endpoint: `http://localhost:8080/mcp`
- All persistent state: `/data` (`wraith-data` volume)

Internal secrets (`POSTGRES_PASSWORD`, `WRAITH_INTERNAL_TOKEN`,
`SESSION_SECRET`, `TOR_CONTROL_PASSWORD`) are generated on first start in
`/data/config/secrets.env` (mode `0600`). No `.env` file is required.

## Configuration

Pass environment variables to `docker run` when needed:

| Variable | Default | Purpose |
|---|---|---|
| `WRAITH_PUBLIC_URL` | `http://localhost:<port>` | Public origin used for OAuth discovery, invite links and SSO redirects |
| `WRAITH_MCP_PUBLIC_URL` | `<public-url>/mcp` | Public MCP URL advertised in OAuth metadata |
| `WRAITH_SETUP_TOKEN` | empty | Optional one-time code required by the first-run wizard on public hosts |
| `OIDC_*` | disabled | Standard OIDC SSO variables; keep `WRAITH_PUBLIC_URL` set to the public origin |
| `WRAITH_MCP_RATE_LIMIT` | `120` | Per-account MCP requests per minute; set `0` to disable |
| `ALLOW_DIRECT_EGRESS` | `1` | Set to `0` to disable direct (no anonymity) per-source egress |
| `WRAITH_ALLOW_PRIVATE_WEBHOOKS` | `0` | Allow delivery to private/loopback channels in trusted networks |

If you expose the container on a different host port or domain, set
`WRAITH_PUBLIC_URL` to that public origin. For TLS, terminate HTTPS at your
reverse proxy and forward to `127.0.0.1:8080` (or use the composable
`compose.release.yaml` TLS profile).

## Build locally

```bash
docker build -f services/allinone/Dockerfile -t wraith-allinone:local .
docker run -d --name wraith -p 8080:8080 -v wraith-data:/data wraith-allinone:local
```

Back up and restore by archiving the `wraith-data` volume; it contains the
database, Tor state and generated secrets in one place.
