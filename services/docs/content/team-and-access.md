# Team, SSO and access

Wraith is a shared, open-source team workspace. There are no tenants, pricing,
billing or per-source quotas: every signed-in user works on the same sources,
jobs, runs, items, channels and proxy pool.

## Roles and per-user permissions

Roles are permission presets; admins can also override permissions per user
under **Settings → Team users & permissions**.

| Permission | Viewer | Operator | Admin |
|---|---:|---:|---:|
| `workspace:read` — view workspace, items, runs, delivery and export CSV/JSON | yes | yes | yes |
| `pages:inspect` — inspect pages, validate recipes/workflows and preview | yes | yes | yes |
| `sources:write` — create/edit/run/delete sources and refresh samples | no | yes | yes |
| `jobs:write` — create/edit/run/delete jobs, retry or cancel runs | no | yes | yes |
| `channels:write` — create delivery channels | no | yes | yes |
| `proxies:manage` — manage and test the proxy pool | no | no | yes |
| `users:manage` — manage users, roles and per-user permissions | no | no | yes |
| `audit:view` — view the audit log | no | no | yes |

- A user's role supplies the default permission set. Saving custom permissions
  replaces that baseline for that user; **Reset to role defaults** clears the
  override. Unknown permissions are rejected.
- The API enforces permissions for both web sessions and MCP tool calls. MCP
  OAuth tokens and personal tokens resolve the owner's current effective
  permissions on every request, so permission changes, disabling a user or
  revoking a token takes effect immediately.
- A personal token's optional role override can only narrow the owner's
  permissions (a viewer token stays read-only; an operator token cannot manage
  users or proxies). Wraith prevents locking out the last enabled user with
  `users:manage` and prevents admins from removing their own user-management
  permission or demoting/disabling their own admin account.
- SSO group mappings set the role baseline on login; per-user custom
  permissions are preserved across SSO logins.

On a fresh database, open `/setup` to create the workspace and first admin
account through the first-run wizard — see [First-time setup](setup.md). That
local account stays available as break-glass access even when SSO is enabled.
Legacy deployments can still set `ADMIN_USERNAME` / `ADMIN_PASSWORD` (or
`ADMIN_PASSWORD_HASH`) to bootstrap an admin automatically.

Manage additional local users, roles, permissions, invitations and enabled
state under **Settings → Team users & permissions**. Team invitations create
one-time `/invite/<token>` links with a role; an invited email also receives
that role on first SSO sign-in. Admins can transfer a user's owned sources,
jobs and channels to themselves, or delete a user with automatic handover to
the acting admin.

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

## MCP authentication: OAuth, SSO and personal tokens

There is no shared environment/server MCP token. Remote MCP clients can
authenticate in either of two ways:

### OAuth browser sign-in (including SSO)

The remote MCP endpoint advertises standard OAuth protected-resource metadata at
`/.well-known/oauth-protected-resource` and points clients to Wraith's
authorization server metadata at `/.well-known/oauth-authorization-server`
(served by the API and proxied by the web app). OAuth-capable MCP clients can
connect with just the endpoint URL:

1. The client registers a public PKCE client via `POST /api/v1/oauth/register`
   and opens `/api/v1/oauth/authorize`.
2. If there is no web session, Wraith redirects to `/login` and preserves the
   authorization request. Sign in with a local account or **Sign in with SSO**.
3. Wraith shows a consent page for the client. Approving issues a short-lived
   authorization code bound to PKCE; the client exchanges it at
   `POST /api/v1/oauth/token` for a bearer token.
4. The token is a personal account token (shown once, hashed at rest) and
   appears under **Settings → Your MCP access tokens** as `OAuth: <client>`.
   It expires after `WRAITH_OAUTH_TOKEN_DAYS` (default 30) and can be revoked at
   any time.

OAuth tokens are tied to the signed-in user and inherit their current role and
per-user permissions. Because the browser authorization flow uses the same
session cookie as the web app, SSO users get MCP access without copying a
token, and SSO group/role changes, per-user permission edits, user disabling
and token revocation apply on the next MCP request. Existing sessions are
redirected back to the pending authorization after login.

### Personal tokens

Static-header MCP clients use personal account bearer tokens. Each user creates
tokens under **Settings → Your MCP access tokens**, or via the companion CLI
(`node services/cli/bin/wraith.mjs setup`), which can also write the selected
MCP client config. SSO-only users can create tokens after signing in with SSO,
or pass an existing token with `--token` / `WRAITH_PAT`.

- Tokens start with `wraith_pat_` and are shown once; only a SHA-256 hash and
  display prefix are stored.
- A token inherits the owner's effective permissions. An optional role override
  can only narrow or match the owner's own role — a viewer token can call read
  tools but mutating tools return 403; operator/admin tokens can mutate as their
  role and per-user permissions allow.
- Manual tokens created in Settings do not expire unless revoked. Disabling the
  owner invalidates all tokens (personal and OAuth).
- MCP passes raw collected content and item values through to any authorized
  agent token (subject to the effective permissions).

## Egress per source

Each source chooses its network path:

- **Tor (default):** anonymous via Tor, fails closed. No proxy or direct
  fallback. Tor exits are public and widely blocklisted by anti-bot/CDN
  providers, so Tor is best for privacy-sensitive low/medium-volume public
  pages, not high-volume scraping of protected sites. Use HTTPS only, never
  send credentials through a scraping route, and do not treat Tor as
  undetectable or as a way around access controls.
  - Wraith isolates Tor streams per source/job by passing a hashed SOCKS auth
    token (`IsolateSOCKSAuth`), so separate sources/jobs do not share circuits
    by accident. Set `TOR_STREAM_ISOLATION=0` only for diagnosis.
  - Circuit rotation waits out Tor's `NEWNYM` rate limit
    (`TOR_MIN_RENEW_INTERVAL`, default 10.5s; request/interval thresholds default
    to 20 requests / 120s) and rotates on failures per host rather than
    disabling Tor globally. Bridges help with censorship of Tor itself, not with
    target-side exit blocking.
- **Vetted proxy pool:** rotates through enabled proxy endpoints from
  **Settings → Proxy pool**. If no matching proxy is available, the run fails;
  it never silently falls back to Tor or direct.
  - Each endpoint can carry a **provider**, **tags** (for example `eu`,
    `residential`, `sticky`), **country** and **ASN**. Testing a proxy checks
    reachability through an IP-info endpoint, updates latency, and fills empty
    country/ASN fields when the provider returns them.
  - Endpoints are **health-scored** from success/failure history and latency;
    failures trigger exponential cool-downs, and selection favours healthier
    proxies. Health counters, cool-down expiry and last success/failure are
    stored per endpoint and shown in Settings.
  - Per-source **proxy selector** (optional): comma-separated terms matched
    against provider, tags, country, ASN or proxy name. Leave blank to use all
    enabled endpoints. Example: `residential, DE`; a source with no matching
    endpoint fails closed.
  - Per-job **proxy session**: `rotate` (default) picks a health-weighted proxy
    per request; `sticky` keeps one proxy for the whole job run, which is safer
    for consent flows, multi-step pagination or session consistency. A manual
    run can override the job setting; per-source selectors and cool-downs still
    apply.
  - **Vetting and lawful use:** only add proxies you are authorised to use.
    Check the provider's IP provenance and user consent, contract/terms, data
    logging and residency, geography and applicable law. Avoid unconsented
    residential/botnet proxies and free proxy lists; they are unreliable and
    can intercept or inject traffic. Wraith ships **no** bundled/free proxy
    lists and never fetches them automatically. A proxy operator can see your
    origin address and traffic metadata even when the target does not.
- **Direct (no anonymity):** bypasses anonymous egress. Target sites see the
  server's address. Use only for public/trusted targets. Set
  `ALLOW_DIRECT_EGRESS=0` to disable this option for the whole instance.

When an agent sets up a source, it should ask which access mode that source
should use unless the operator already specified it, then pass the choice
explicitly (including `proxy_selector` for `proxies`). Agents must not silently
assume Tor or change modes.

Proxy credentials are encrypted at rest with the session secret; the UI shows
host, port, status, latency, provider/tags/geo/ASN and health, never passwords.
Test errors are sanitized before display. Run egress metrics (`requests`,
`block_rate`, `challenge_rate`, `tor_renews`, per-route counts) are stored on
runs for tuning and diagnostics.

The global `EGRESS_MODE`, `PROXY_POOL_ENABLED` and
`EGRESS_ALLOW_PROXY_FALLBACK` defaults affect non-source operations (page
inspection tools) and legacy paths; compose defaults proxy fallback off.


## Audit log

Key actions record actor, action, entity and time: logins, source/job/channel
create/update/delete, sample refresh, manual runs, user changes, token
create/revoke and proxy changes. Admins see the latest events under
**Settings → Audit log**.
