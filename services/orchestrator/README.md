# Orchestrator service (Go)

Durable scheduling and delivery over PostgreSQL/River. Triggers source/job runs
through the internal API, relays outbox delivery events with retries, and exposes
`/healthz` and `/queue/health`.

```bash
cd services/orchestrator && go build ./... && go vet ./...
docker compose --env-file .env build orchestrator
```
