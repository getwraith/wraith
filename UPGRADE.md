# Upgrading Wraith

Wraith app releases are tagged `app-vX.Y.Z` and publish pinned images for every
service (`wraith`, `wraith-api`, `wraith-mcp`, `wraith-orchestrator`,
`wraith-web`, `wraith-postgres`, `wraith-tor`, `wraith-caddy`).

## Before you upgrade

1. Pick the target release tag from the [releases page](https://github.com/getwraith/wraith/releases) and read its notes.
2. Back up PostgreSQL and the data volume. For a single workspace or a full
   instance use the helper scripts:

   ```bash
   # Workspace-scoped logical backup (JSON; includes encrypted secrets as stored)
   python3 scripts/backup_workspace.py --workspace default --output backups/default-$(date +%F).json

   # Full database dump (recommended before every app upgrade)
   docker compose -f compose.release.yaml exec -T postgres \
     pg_dump -U "${POSTGRES_USER:-wraith}" "${POSTGRES_DB:-wraith}" | gzip > wraith-$(date +%F).sql.gz
   ```

   Keep `SESSION_SECRET` unchanged across a restore: webhook URLs, header
   values, signing secrets and SMTP credentials are encrypted with it.

3. Pin the target release in `.env`:

   ```dotenv
   WRAITH_VERSION=0.5.0
   ```

   `compose.release.yaml` refuses to start without `WRAITH_VERSION`, so an
   accidental `:latest` pull cannot happen. `.env.release.example` is a
   complete starting point.

## Docker Compose release bundle

```bash
cp .env.release.example .env
# edit secrets and set WRAITH_VERSION to the target release
docker compose -f compose.release.yaml pull
docker compose -f compose.release.yaml up -d
```

The API container runs Alembic migrations at startup. The multi-workspace
release (`0.5.0+`) creates a default workspace, backfills every existing row
and membership from `users`, and keeps single-workspace behaviour unchanged:
clients that do not send a workspace selector continue to use the default
workspace.

Rollback is pinning the previous tag and restoring the pre-upgrade dump if a
migration is not backwards compatible:

```bash
WRAITH_VERSION=<previous> docker compose -f compose.release.yaml up -d
gunzip -c wraith-YYYY-MM-DD.sql.gz | docker compose -f compose.release.yaml exec -T postgres \
  psql -U "${POSTGRES_USER:-wraith}" "${POSTGRES_DB:-wraith}"
```

## Helm

A chart lives in `deploy/helm/wraith`. Images default to the pinned chart
`appVersion` (`0.5.0`):

```bash
helm upgrade --install wraith deploy/helm/wraith \
  --namespace wraith --create-namespace \
  --set image.tag=0.5.0 \
  --set postgres.password='...' \
  --set secrets.internalToken='...' \
  --set secrets.sessionSecret='...' \
  --set secrets.setupToken='...'
```

The chart deploys PostgreSQL, Tor, API, MCP, orchestrator and web workloads
with a shared Secret and persistent volumes. Set `ingress.enabled=true` and
`config.publicUrl` / `config.mcpPublicUrl` when exposing it through an ingress;
terminate TLS before Wraith and set `config.mcpRequireHttps=1` and
`config.cookieSecure=1` for public deployments.

## Restoring a workspace backup

```bash
# Restore into a fresh or matching instance. Existing rows with the same IDs
# are replaced inside the target workspace; use --target-workspace-id to land
# the data in another workspace id.
python3 scripts/restore_workspace.py backups/default-YYYY-MM-DD.json --database-url "$WRAITH_DATABASE_URL"
```

Backups contain channel destinations, custom header values and signing secrets
in Wraith's encrypted-at-rest form, so treat them as secrets. See
[README.md](README.md#backup-and-restore) for details and current limitations.
