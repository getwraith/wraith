# Web service

Next.js app UI for Wraith: Overview, Connect, Sources, Jobs, Results/Runs,
Delivery and Settings. The UI is intentionally narrow — inspection, CSV/JSON
exports, setup and manual edits; MCP is the primary agent surface.

- `app/` — routes; `components/` — shared UI; `lib/` — API/docs helpers.
- `public/brand/` — runtime brand assets served by the app.
- `brand/` — web-owned brand sources/builders/fonts (not served directly).
- `Dockerfile` — standalone Next.js image built from the repo root context.

```bash
cd services/web && npm run build
docker compose --env-file .env build web
```
