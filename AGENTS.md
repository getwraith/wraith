# Wraith — repository instructions

Read these first (documentation source lives in
[`getwraith/wraith-website`](https://github.com/getwraith/wraith-website) under `docs/content/`):

1. [`architecture.md`](https://getwraith.github.io/wraith-website/docs/architecture/) — module boundaries and where code belongs.
2. [`coding-practices.md`](https://github.com/getwraith/wraith-website/blob/main/docs/content/coding-practices.md) — conventions, security/privacy rules, tests and verification.
3. [`agent-guide.md`](https://getwraith.github.io/wraith-website/docs/agent-guide/) — tool contracts, canonical MCP build sequence, recipe/workflow schemas and error handling.
4. [`staying-undetectable.md`](https://github.com/getwraith/wraith-website/blob/main/docs/content/staying-undetectable.md) — anonymity/proxy research, fingerprinting limits and scraping hygiene rules.

Hard rules for any change:

- Self-hosted Docker only; all target access goes through `anonymity.egress` and fails closed (Tor/proxy; no direct fallback).
- The MCP boundary **passes through raw data** by design: page text/HTML, item titles, item content, field values, samples and previews are returned to the connected agent. Keep internal infrastructure errors sanitized with `wraith_mcp.errors.clean_error`.
- Never expose internal architecture in UI copy, MCP output or agent-facing error text (no queue engine names, database/outbox details, transport/route details, worker names, env var names or internal tool names). Talk in product terms: sources, jobs, runs, items, channels, delivery.
- MCP is the primary agent surface: keep `wraith_mcp/server.py` and `wraith_mcp/remote.py` in parity, authenticate remote MCP with per-account personal tokens (no shared environment token), inherit RBAC, and pass API payloads through unchanged (no output sanitizer).
- Before creating a source through an agent/MCP flow, confirm the access mode for that source (Tor, proxy pool, or direct) with the operator unless they already specified it in their request; never assume Tor or switch modes silently, and pass `egress_mode` explicitly.
- Workflow YAML/Jinja/Python must stay sandboxed; no visual flow canvas.
- Repo layout: deployable services live under `services/<service>/` and shared Python libraries under `packages/core/`; each service owns its Dockerfile, config and tests where applicable.
- UI is dark-first with classes/tokens in `services/web/app/globals.css`; no hardcoded light surfaces or ad-hoc hexes. Runtime brand assets live in `services/web/public/brand/`; brand source/builders belong to the web service in `services/web/brand/`.
- Brand previews (`services/web/brand/brand-preview.png`, `services/web/brand/preview.html`, `services/web/brand/social-card.png`) are generated and ignored; runtime web assets are only the subset in `services/web/public/brand/`.
- Verify with `.venv/bin/python -m pytest -q`, `cd services/web && npm run build`, and `scripts/smoke_new_stack.py` (plus `scripts/scrape_matrix.py` for scraping changes). Report evidence, not assumptions.
