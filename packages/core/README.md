# Wraith core packages

Shared Python libraries used by the Wraith services. They are imported by package
name (`wraith_core`, `anonymity`); the service images add this directory to
`PYTHONPATH`.

- `wraith_core/` — SQLAlchemy models, auth/session/OIDC helpers, workflow engine
  and sandbox, secrets encryption, URL security, items and internal API client.
- `anonymity/` — fail-closed egress layer: Tor controller, vetted proxy pool,
  HTTP egress client, user-agent rotation and header scrubbing.

Tests: `packages/core/tests/` (run from repo root with `.venv/bin/python -m pytest -q`).
