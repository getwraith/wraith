# Contributing to Wraith

Thanks for your interest in improving Wraith. This guide covers the local
setup, checks and conventions we expect for pull requests. By participating in
this project you agree to follow our [Code of Conduct](CODE_OF_CONDUCT.md).

## Development setup

Requirements: Docker with Compose v2, Python 3.11+, Node 20+ and Go 1.26+ for
the orchestrator checks.

```bash
cp .env.example .env
# Fill in the required local secrets in .env (never commit it)
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt -r requirements-dev.txt
npm install --prefix services/web
```

Start the stack with `docker compose up -d --build`. The app is at
http://localhost:3000. Documentation is hosted at
https://getwraith.github.io/wraith-website/docs/; its source lives in the
[`getwraith/wraith-website`](https://github.com/getwraith/wraith-website) repository.

## Before opening a pull request

Run the checks that cover your change:

```bash
.venv/bin/python -m pytest -q
node --test services/cli/test/*.test.mjs
(cd services/orchestrator && go build ./... && go vet ./...)
(cd services/web && npm run build)
.venv/bin/python scripts/smoke_new_stack.py   # when you change the stack or API
```

`make test` wraps the unit, web and CLI checks. Documentation changes belong in
[`getwraith/wraith-website`](https://github.com/getwraith/wraith-website) and are
built with `npm ci && npm run build` in `docs/site`. For live scraping checks,
see `scripts/scrape_matrix.py`.

## Pull request guidelines

- Keep changes focused and include tests for bug fixes and new behavior.
- Follow the conventions in [`AGENTS.md`](AGENTS.md) and
  [`coding-practices.md`](https://github.com/getwraith/wraith-website/blob/main/docs/content/coding-practices.md).
- Target access must go through `anonymity.egress` and fail closed; never add a
  direct-network fallback.
- MCP is the primary agent surface. Keep `wraith_mcp/server.py` and
  `wraith_mcp/remote.py` in parity and never expose internal architecture in
  UI copy, MCP output or agent-facing errors.
- Do not commit secrets, credentials, personal data, private URLs, `.env`
  files or generated brand previews.
- Use human, product-oriented language in UI copy and documentation.
- Confirm the source access mode (Tor, proxy pool or direct) in any agent flow
  that creates a source when the operator has not specified it.

## Security

Please report vulnerabilities privately as described in
[`SECURITY.md`](SECURITY.md). Do not open public issues containing secrets,
personal data or exploit details.

## License

By contributing, you agree that your contributions are licensed under the
[MIT License](LICENSE).
