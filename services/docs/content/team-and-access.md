# Team, SSO and access

Wraith is a shared, open-source team workspace. There are no tenants, pricing,
billing or per-source quotas: every signed-in user works on the same sources,
jobs, runs, items, channels and proxy pool.

## Roles

| Action | Viewer | Operator | Admin |
|---|---:|---:|---:|
| View workspace, items, runs, delivery | yes | yes | yes |
| Export CSV/JSON | yes | yes | yes |
| Create/edit/delete sources, jobs and channels; run/preview | no | yes | yes |
| Manage the proxy pool and team users | no | no | yes |
| View the audit log | no | no | yes |

The first admin is bootstrapped from `ADMIN_USERNAME` / `ADMIN_PASSWORD` (or
`ADMIN_PASSWORD_HASH`) when the database has no users. That local account stays
available as break-glass access even when SSO is enabled. Manage additional
local users, roles and enabled state under **Settings → Team users**.

## Single sign-on (OIDC)

SSO uses OpenID Connect Authorization Code + PKCE. Configure one provider per
instance (Keycloak, Authentik, Entra ID, Google Workspace, Okta, etc.):

```bash
WRAITH_PUBLIC_URL=https://wraith.example.com
OIDC_ENABLED=1
OIDC_ISSUER=https://sso.example.com/realms/main
OIDC_CLIENT_ID=wraith
OIDC_CLIENT_SECRET=...
OIDC_SCOPES=openid profile email groups
OIDC_BUTTON_LABEL=Sign in with company SSO
OIDC_DEFAULT_ROLE=viewer
OIDC_OPERATOR_GROUPS=wraith-operators
OIDC_ADMIN_GROUPS=wraith-admins
OIDC_ALLOWED_EMAIL_DOMAINS=example.com
OIDC_AUTO_PROVISION=1
OIDC_GROUPS_CLAIM=groups
```

Register this redirect URI at the provider:

```
https://wraith.example.com/api/v1/auth/oidc/callback
```

- Users are matched by issuer + subject (`sub`), never by email alone.
- First login provisions a user (`OIDC_AUTO_PROVISION=1`) with the configured
  default role. If group mapping is configured, matching admin/operator groups
  set the role on each login; otherwise the user's existing role is preserved.
- `email_verified: false` is rejected. Use `OIDC_ALLOWED_EMAIL_DOMAINS` to
  restrict access to company domains.
- ID tokens are verified against the provider's JWKS (RS256/384/512) with
  issuer, audience, expiry, issued-at and nonce checks.
- ID tokens and provider access tokens are not stored. Sessions use Wraith's
  signed session cookie; `COOKIE_SECURE=1` is required for HTTPS deployments.
- Disabling a user in Settings takes effect on their next request. Deprovision
  by disabling the local user and/or removing the IdP group.
- Set `OIDC_AUTO_PROVISION=0` to require an admin-created user first.

## Personal MCP tokens

SSO covers the web UI only. Agents authenticate to the remote MCP endpoint with
personal account bearer tokens. There is no shared environment/server MCP
token. Each user creates tokens under **Settings → Your MCP access tokens**, or
via the companion CLI (`node services/cli/bin/wraith.mjs setup`), which can also write the
selected MCP client config. SSO-only users can pass an existing token with
`--token` / `WRAITH_PAT`.

- Tokens start with `wraith_pat_` and are shown once; only a SHA-256 hash and
  display prefix are stored.
- A token inherits the owner's RBAC role. An optional role override can only
  narrow or match the owner's own role — a viewer token can call read tools but
  mutating tools return 403; operator/admin tokens can mutate as their role
  allows.
- Revoking a token takes effect immediately. Disabling the owner invalidates
  their tokens.
- MCP passes raw collected content and item values through to any authorized agent token (subject to the role’s read/write permissions).

## Egress per source

Each source chooses its network path:

- **Tor (default):** anonymous via Tor, fails closed. No proxy or direct
  fallback.
- **Vetted proxy pool:** rotates through enabled proxy endpoints from
  **Settings → Proxy pool**. If no proxy is enabled, the run fails; it never
  silently falls back to Tor or direct.
- **Direct (no anonymity):** bypasses anonymous egress. Target sites see the
  server's address. Use only for public/trusted targets. Set
  `ALLOW_DIRECT_EGRESS=0` to disable this option for the whole instance.

When an agent sets up a source, it should ask which access mode that source
should use unless the operator already specified it, then pass the choice
explicitly. Agents must not silently assume Tor or change modes.

Wraith ships no free/bundled proxy lists. Only add proxies you trust. Proxy
credentials are encrypted at rest with the session secret; the UI shows only
host, port, status and latency. Test checks reachability through the proxy to an
IP echo endpoint without exposing credentials.

The global `EGRESS_MODE`, `PROXY_POOL_ENABLED` and
`EGRESS_ALLOW_PROXY_FALLBACK` defaults affect non-source operations (page
inspection tools) and legacy paths; compose defaults proxy fallback off.

## Audit log

Key actions record actor, action, entity and time: logins, source/job/channel
create/update/delete, sample refresh, manual runs, user changes, token
create/revoke and proxy changes. Admins see the latest events under
**Settings → Audit log**.
