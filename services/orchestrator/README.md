# Orchestrator service (Go)

Durable scheduling and delivery over PostgreSQL/River. Triggers source/job runs
through the internal API, relays outbox delivery events with retries, and exposes
`/healthz` and `/queue/health`.

```bash
cd services/orchestrator && go build ./... && go vet ./...
docker compose --env-file .env build orchestrator
```

Source runs triggered through the scheduler receive a worker timeout from
`WRAITH_RUN_TIMEOUT_SECONDS` (default `1800`, i.e. 30 minutes; set `0` to
disable the timeout). This leaves room for paced sources with multi-second
intervals between requests without cancelling legitimate runs.
