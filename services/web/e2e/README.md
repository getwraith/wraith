# Browser E2E tests

These Playwright specs cover first-run setup, invite acceptance, SSO bootstrap
entry, workspace switching and the `/w/:workspace/...` route selector.

```bash
# Start a fresh stack (quickstart image, or `docker compose up -d --build`)
WRAITH_SETUP_TOKEN=... docker compose -f compose.quickstart.yaml up -d

cd services/web
npx playwright install chromium
WRAITH_E2E_BASE_URL=http://localhost:8080 WRAITH_SETUP_TOKEN=... npx playwright test
```

Set `WRAITH_E2E_SKIP_SETUP=1` against an instance that is already initialised
(the admin is then signed in with `WRAITH_E2E_ADMIN_USERNAME` and the default
`e2e-password-123` password from a prior setup run). The SSO spec stubs the
provider discovery and redirect; a real IdP login remains environment-specific.
