# Security policy

## Reporting a vulnerability

Please report security issues privately through GitHub's **Report a
vulnerability** / Security Advisories feature for this repository. Do not open a
public issue with exploit details, credentials, personal data, or a working
proof of concept.

Include the affected version or commit, a short description, impact and the
minimum steps needed to reproduce. We will acknowledge the report and coordinate
a fix and disclosure timeline.

## Secrets and personal data

- Never commit `.env` files, personal MCP tokens (`wraith_pat_…`), database
  passwords, OIDC client secrets, proxy credentials, webhook URLs or private
  keys. `.env.example` contains placeholders only.
- If a credential is committed or published, rotate/revoke it immediately.
  Removing it from a later commit does not remove it from history.
- Use a unique `SESSION_SECRET`, `WRAITH_INTERNAL_TOKEN`, `POSTGRES_PASSWORD`,
  `TOR_CONTROL_PASSWORD` and admin password in every deployment.
- Keep the web and MCP ports bound to `127.0.0.1` unless you use the bundled
  TLS profile or an HTTPS reverse proxy with `COOKIE_SECURE=1` and
  `WRAITH_MCP_REQUIRE_HTTPS=1`.
- Do not paste scraped personal data, credentials or production logs into
  public issues. Wraith MCP passes raw collected content to authorized agents
  by design; only connect trusted agents and tokens.

## Supported versions

Security fixes are provided for the latest released `0.0.x` line.
