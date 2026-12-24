# Coding practices & contributor instructions

These rules apply to backend, frontend, orchestrator, scripts and agents working in this repository. Read alongside `services/docs/content/architecture.md` and `services/docs/content/agent-guide.md`.

## 1. Non-negotiable product rules

1. **Self-hosted Docker only.** No managed SaaS dependency is required to run Wraith. Compose stack: `web`, `api`, `mcp`, `orchestrator`, `postgres`, `tor`.
2. **No visual flow canvas.** Workflows are YAML edited in CodeMirror with sandboxed Jinja + per-step preview.
3. **Anonymity is fail-closed per source.** Sources default to Tor (`tor`); an operator may explicitly choose the vetted `proxies` pool or `direct` (no anonymity, disable via `ALLOW_DIRECT_EGRESS=0`). Agents must confirm the access mode with the operator for each source when it is not already stated in their request; never assume Tor or switch modes silently. No silent fallback between modes; direct fallback disabled by default. Never add implicit direct/proxy fallback, environment-trusting HTTP client, or leaky header/cookie path. No bundled/free proxy lists.
4. **MCP passes payloads through.** Tool results return full API payloads, including scraped pages, item titles/content/field values and samples. Do not re-introduce an output sanitizer that strips scraped content. Keep infrastructure error details sanitized with `wraith_mcp.errors.clean_error()`.
5. **Do not expose architecture in product copy.** UI text, MCP output and tool descriptions use product terms only: sources, jobs, runs, items, channels, delivery, samples, workflows. Never mention queue engines (River), PostgreSQL, outbox, Tor/proxy/egress internals, workers, environment variable names, deployment wiring or internal tool names.
6. **No hardcoded credentials.** Secrets/settings come from `.env`/environment (`README.md`, `.env.example`). Never commit `.env*` or print secrets/tokens/keys in logs or reports.
7. **Writes are versioned.** Source recipes and job workflows create revisions; destructive tools require explicit operator intent.
8. **Workflow execution is sandboxed.** Jinja/custom Python run through `wraith_core.sandbox` with AST, size and time limits; do not bypass it.
9. **Encrypted transport for online hosting.** Web and MCP bind to loopback by default; never expose them on a public interface over plain HTTP. Use the `tls` Compose profile (`services/caddy/Caddyfile`) or an external TLS proxy with `WRAITH_MCP_REQUIRE_HTTPS=1`, `COOKIE_SECURE=1` and an `https://` MCP public URL. Plain HTTP is only for loopback development.

## 2. Repository structure

- `packages/core/wraith_core/` — shared domain: SQLAlchemy models, items, workflow engine, sandbox, auth, security.
- `services/api/wraith_api/` — FastAPI app factory (`main.py`), route modules (`routers/`), presenters, validation, schemas, auth dependencies.
- `services/worker/wraith_worker/` — scraping engines, recipe validation, extraction, browser runtime, consent handling, page tools, executor, delivery.
- `services/mcp/wraith_mcp/` — official MCP server (stdio + remote Streamable HTTP), raw API pass-through (`server.py`), error sanitization (`errors.py`), remote bearer auth (`remote.py`).
- `packages/core/anonymity/` — standalone egress layer (Tor controller, proxy pool, HTTP client, config, user agents). No app imports.
- `services/web/` — Next.js app router UI, runtime public assets, and web-owned brand sources/builders in `services/web/brand/`.
- `services/docs/` — documentation service: `content/` markdown guides, `site/` Docusaurus app, plus its Dockerfile/nginx config.
- `services/cli/` — zero-dependency Node companion CLI (`wraith setup` / `wraith status`).
- `services/orchestrator/` — Go scheduler/outbox dispatcher (River).
- `services/postgres/`, `services/tor/`, `services/caddy/` — support service images/config owned by each service; `compose.yaml` is root deployment config.
- `packages/core/` — shared Python domain (`wraith_core/`) and egress layer (`anonymity/`).
- Tests live next to the owning service/package (`packages/core/tests`, `services/*/tests`); `scripts/` holds operational scripts and live test runners.

See `services/docs/content/architecture.md` for module map and feature checklist.

## 3. Python conventions

- Target Python 3.11; start new modules with `from __future__ import annotations`.
- Use type hints for public/helper function signatures and structured return types (`Dict[str, Any]`, dataclasses, Pydantic schemas). Avoid untyped dictionaries for request bodies — define schemas in `wraith_api/schemas.py`.
- **API:** keep `wraith_api/main.py` as a thin app factory. Add endpoints to the owning router module (`auth`, `sources`, `pages`, `jobs`, `data`, `delivery`, `internal`). Shared response shapes belong in `presenters.py`, shared validation in `validation.py`; do not duplicate serializers or validators.
- **Scraping:** recipe validation belongs in `wraith_worker/recipe.py` and must not touch the network. CSS/JSON primitives belong in `extraction.py`. Engines orchestrate only (`engine.py` for http/json/sitemap, `browser_engine.py` for Patchright). Shared error/result types live in `errors.py`.
- **Browser:** use `browser_runtime.load_sync_playwright()` (Patchright preferred; Playwright dev fallback). When Patchright is active, do not inject custom user agents/headers or automation-leaking flags. Render through `settle_page()`/`dismiss_consent()` so JS shells and cookie walls are handled.
- **Errors:** infrastructure error details stay out of agent/operator-facing text (`clean_error`); keep technical detail in server logs. Never return raw exception type/trace/SOCKS/TLS/Tor/browser text to API clients or models.
- **Database:** SQLAlchemy 2.x style; models in `wraith_core/models.py`; schema changes need an Alembic migration and must keep `alembic check` clean. Wrap multi-step worker writes per source in a savepoint so one failing source cannot poison the job transaction.
- **Logging:** use module `logger`; never log credentials, authorization headers, raw private content or full environment values.
- **Lazy imports:** import Playwright/Patchright and heavy scraping helpers inside functions that need them so API/test startup stays fast.

## 4. Frontend conventions (Next.js + TypeScript)

- Next.js App Router under `services/web/app/`. Keep route files thin shells; shared UI belongs in `components/` (e.g. `components/McpConnect.tsx`). There is no built-in chat: the UI is for checking state, manual CSV/JSON exports and technical manual edits. Use `components/McpConnect.tsx` provider snippets as the source of truth for MCP client setup.
- Client components declare `"use client"`. Use the shared API helper `lib/api.ts` (handles auth/CSRF); avoid raw `fetch` for normal API calls.
- All styling is dark-first via CSS classes/variables in `app/globals.css`. Do not add inline light styles or ad-hoc hex colours; use brand tokens/classes.
- Use Space Grotesk for UI/display and IBM Plex Mono for routes, data tables, labels, code and MCP config snippets.
- **Icons:** follow standard icon-usability rules (Apple HIG / Nielsen Norman): an icon expresses one familiar concept, stays secondary to text, and has a visible label. Use `lucide-react` functional line icons only where they clarify an action or input (search, download, copy, refresh, play, add), at 14–16 px with `strokeWidth={2}`, `currentColor` and `aria-hidden="true"`. Do not put icons on navigation, status labels, or every button, and never mix 3D icons into controls. 3D icons (`services/web/public/3d/`, 3dicons.co CC0) are reserved for empty states, loading states and subtle ambient decoration; respect `prefers-reduced-motion` for all icon animation. Icon-only controls require an accessible name and tooltip; labels stay visible wherever space allows.
- Render user content safely: markdown only through `@assistant-ui/react-markdown` + `remark-gfm`; use `rel="noreferrer"` on external links; never expose raw HTML.
- Brand runtime assets live only in `services/web/public/brand/` (`logo-wraith.webp` final logo, `social-card.png`) and fonts in `services/web/public/fonts/`; source assets/builders are in `services/web/brand/`. The final logo is used for navigation, login, footer, favicons and every loading indicator. Empty states may use the CC0 3D icon set in `services/web/public/3d/`; loaders use the animated Wraith logo (`LogoLoader` in `components/State.tsx`).
- Do not expose architecture terms in UI copy. Status messages stay outcome-oriented.
- Chat: keep tool activity compact and labelled in product language; do not render internal tool names or raw backend errors.
- Run `npm run build` from `services/web` before finishing frontend changes.

## 5. Go orchestrator conventions

- `services/orchestrator`: standard Go formatting (`gofmt`), `go build ./... && go vet ./...`.
- River jobs and outbox handling stay in `river_jobs.go`; API calls to Python internal endpoints only with `X-Internal-Token`.
- No direct scraping/database business logic in Go beyond scheduling/dispatch state.

## 6. Tests & verification

Minimum before reporting a change complete:

```bash
.venv/bin/python -m pytest -q        # unit/API/raw pass-through/anonymity tests
cd services/web && npm run build         # production web build
node --test services/cli/test/*.test.mjs # companion CLI tests
cd services/docs/site && npm run build   # docs build
cd services/orchestrator && go build ./... && go vet ./...
```

Against the running stack:

```bash
.venv/bin/python scripts/smoke_new_stack.py    # web/API/queue/anonymous fetch/browser via Tor
.venv/bin/python scripts/scrape_matrix.py      # live public scraping matrix (cleans up)
```

- Add unit tests for new logic in the owning `services/<service>/tests/` or `packages/core/tests/` directory (API contracts, raw pass-through canaries, error sanitization, recipe/extraction, residency). Use tmp SQLite fixtures from existing tests; do not require network for unit tests.
- If a feature touches external sites or scraping behavior, add/update a target in `scripts/scrape_targets.json` so the matrix covers it.
- MCP pass-through regression tests use raw canary values and assert page text/HTML, item titles/content and field values are returned unchanged; error tests assert infrastructure details are still sanitized.
- Do not mark a change verified based on assumptions; include command output/evidence in the report.

## 7. Dependencies & images

- Pin versions in `requirements.txt` / `requirements-dev.txt`; web dependencies in `package.json`/`package-lock.json`.
- Browser image (`services/api/Dockerfile`) installs Patchright Chromium (`patchright install chromium`); keep `INSTALL_BROWSER=1` default for worker pages. The MCP image (`services/mcp/Dockerfile`) stays slim without browser/system dependencies.
- Rebuild changed services with `docker compose --env-file .env -f compose.yaml build <service>` and recreate only what changed; never reset data unless requested.
- Compose stack is the source of deployment truth; update `.env.example` when adding required env vars.

## 8. Documentation & brand

- All markdown docs live in `services/docs/content/` (README at root is the entry point); only technical and functional docs belong there, with `services/docs/content/agent-guide.md` as the compact MCP context reference. Keep Docusaurus sidebar/config in sync and `/llms.txt` current when agent-facing behavior changes.
- Brand sources/builders live in `services/web/brand/` (`logo-wraith.webp` final source, `logo-wraith.png` 1024px export, `build_social_card.py`, fonts); runtime copies live in `services/web/public/brand/` (`logo-wraith.webp`, `logo-wraith.png`, `social-card.png`), `services/docs/site/static/img/logo-wraith.webp` and app icons. Regenerate the social card with `services/web/brand/build_social_card.py` and render the resulting SVG to `services/web/public/brand/social-card.png`. Do not commit generated files (`services/web/brand/brand-preview.png`, `services/web/brand/preview.html`, `services/web/brand/social-card.svg`, `services/web/brand/social-card.png`).
- Update the relevant guides in `services/docs/content/` (`agent-guide.md`, `architecture.md`, `mcp.md`, `entities.md`, `extracting-fields.md`, `workflow-language.md`, `scraping-matrix.md`) when behaviour or conventions change. Keep `components/McpConnect.tsx`, `services/docs/content/mcp.md`, `services/docs/content/agent-guide.md` and `services/docs/site/static/llms.txt` consistent for provider setup and agent flow.

## 9. Change checklist

- [ ] Business logic placed in the owning module; no duplicated helpers/routes.
- [ ] No secrets leaked; MCP raw-content pass-through and error sanitization tests pass; no architecture terms in UI/MCP copy.
- [ ] Errors sanitized; new API routes have tests and (if tool-exposed) raw pass-through/error-sanitization coverage.
- [ ] Unit tests + web build + relevant smoke/matrix checks pass.
- [ ] Docs/brand guide updated; no preview/temp artifacts staged.
