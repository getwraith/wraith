# Caddy TLS edge (optional)

Caddyfile for the optional `tls` Compose profile (`docker compose --profile tls
up -d --build`). It automatically provisions HTTPS for `WRAITH_DOMAIN`, adds
HSTS/security headers, routes `/mcp` and `/healthz` to the MCP service, `/docs*`
plus docs assets to the docs service, and everything else to the web app.
