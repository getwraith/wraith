# First-time setup

Wraith starts unclaimed on a fresh database. No admin password is required in
`.env`; the browser setup wizard creates the workspace and its first
administrator.

## Local or hosted stack

Start the single all-in-one container as shown in the [quick start](index.md):

```bash
docker run -d --name wraith -p 8080:8080 -v wraith-data:/data ghcr.io/getwraith/wraith:latest
```

Open `http://localhost:8080` (or your public URL). An empty instance redirects
to `/setup`. The composable stack exposes the same wizard on port 3000.

### Step 1 — workspace and first admin

Enter:

- **Workspace name** — the team workspace label (default `Wraith`)
- **Admin username**, display name and optional email
- **Password** — at least 8 characters
- **Setup token** — only shown if `WRAITH_SETUP_TOKEN` is set on the server

Completing setup creates the workspace, the first `admin` account with the full
permission set, and signs you in automatically. The setup endpoint refuses to
run again once any user exists.

### Step 2 — team and SSO

Invite teammates during setup or later under **Settings → Team invitations**.
Each invitation has a role (`viewer`, `operator`, or `admin`) and optional email
address. The wizard returns one-time invite links (`/invite/<token>`); share
them directly. Invitations expire after 7 days by default and can be revoked.

If OIDC SSO is configured (`OIDC_ENABLED=1`), the wizard shows the provider
button and how first-time SSO claiming works:

- **SSO-first team:** when the database has no users, the first successful SSO
  login claims the workspace as an `admin`. If `OIDC_ADMIN_GROUPS` is set, only a
  user belonging to one of those groups may claim it.
- **Invited SSO users:** an invitation with an email address matches the
  verified email from the IdP on first SSO login and gives that user the invited
  role, even when `OIDC_AUTO_PROVISION=0`. Existing SSO group mappings can
  promote the role; otherwise the invited role is kept.
- **Open SSO provisioning:** after setup, users from allowed domains/groups are
  provisioned as configured by `OIDC_DEFAULT_ROLE` / group mappings.
- **Local break-glass admin:** the local admin created in the wizard remains
  available even when SSO is enabled.

### Step 3 — ready

If invitations were added, the final step lists their one-time links. Open the
workspace to continue, create tokens for agents under **Settings → Your MCP
access tokens**, or connect an agent through [MCP](mcp.md).

## Headless setup (HTTP API)

The wizard calls the same public HTTP endpoints, so agents and scripted installs
can claim a fresh instance without a browser. The endpoints are only open while
the database has no users; after setup completes they refuse further claims.

```bash
# Check whether this instance still needs setup
curl -s http://localhost:8080/api/v1/setup/status

# Create the workspace, first admin and optional invitations.
# Replace the password and include "setup_token": "..." if WRAITH_SETUP_TOKEN is set.
curl -sS -c cookies.txt -X POST http://localhost:8080/api/v1/setup \
  -H 'Content-Type: application/json' \
  -d '{
    "workspace_name": "My Workspace",
    "username": "admin",
    "display_name": "Admin",
    "email": null,
    "password": "choose-a-strong-password",
    "setup_token": null,
    "invites": []
  }'
```

A successful setup returns `201` and sets the session cookie (so the same
`curl` cookie jar is signed in as the new admin). Verify that session with:

```bash
curl -s -b cookies.txt http://localhost:8080/api/v1/auth/session
```

`display_name`, `email`, `setup_token` and `invites` are optional; each invite
takes `{"role": "viewer|operator|admin", "email": "person@example.com"}` and the
response includes its one-time invite URL. The same endpoints are used by the
wizard at `/setup`.

## Protecting a public first run

The wizard is only available while no users exist. For an internet-facing host,
either complete setup immediately after starting the container or set
`WRAITH_SETUP_TOKEN` to a one-time secret before first start; the wizard will
require it for local admin creation. SSO-first claiming is protected by your
identity provider and optional admin group mapping.

## Legacy environment bootstrap

Existing deployments that set `ADMIN_PASSWORD` (or `ADMIN_PASSWORD_HASH`) keep
the previous behavior: that local admin is created automatically on an empty
database and the setup wizard is skipped. New deployments can leave
`ADMIN_PASSWORD` unset and use the wizard.

## Ownership and offboarding

Sources, jobs (workflows) and channels are owned by the user who created them,
including resources created by an agent using that user's token.

- **Transfer ownership:** admins can transfer all of a user's owned sources,
  jobs and channels to themselves from **Settings → Team users** (`Transfer to
  me`), or use the user handover action to choose another active user.
- **Delete a user:** deleting a user automatically hands over every owned
  source, job and channel to the acting admin before the account and its tokens
  are removed. You cannot delete your own account or the last active admin.
- **Disable a user:** disabling immediately revokes access and tokens; resources
  stay attributed to that user until an admin transfers or deletes the account.
- **Audit:** handover and deletion record the counts transferred and the
  receiving user in the audit log.

Multi-workspace content organization is on the [roadmap](../../../TODO.md) in
the repository.
