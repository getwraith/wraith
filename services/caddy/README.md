# Caddy TLS edge (optional)

Caddyfile for the optional `tls` Compose profile (`docker compose --profile tls
up -d --build`). It automatically provisions HTTPS for `WRAITH_DOMAIN`, adds
HSTS/security headers, routes `/mcp`, OAuth protected-resource discovery and
`/healthz` to the MCP service, and everything else to the web app.
