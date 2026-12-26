# Wraith roadmap

Status: the multi-workspace, offboarding, delivery and operations items below
are implemented; optional follow-ups remain at the bottom.

## Multi-workspace content structure — done

- [x] `workspace` is a first-class table with `id`, `name`, `slug`, `owner_id`,
  `created_at`, `updated_at` and `archived_at`; a default workspace
  (`id=1`, slug `default`) is created/backfilled for existing deployments.
- [x] `workspace_id` (non-null FK, indexed) was added to `sources`,
  `source_revisions`, `sample_snapshots`, `items`, `runs`, `run_sources`,
  `jobs`, `job_revisions`, `job_sources`, `job_channels`, `channels`,
  `deliveries`, `outbox_events`, `audit_events`, `user_invites`,
  `oauth_clients` and `oauth_codes`. `delivery_batches` and
  `workspace_members` were added.
- [x] `workspace_members` (`workspace_id`, `user_id`, `role`, `permissions`,
  `created_at`) allows different RBAC roles per workspace.
- [x] `api_tokens.workspace_id` scopes a personal/OAuth token to one workspace
  (`NULL` means all workspaces the owner can access, exposed as
  `all_workspaces` in the token API).
- [x] Alembic migration `a7b8c9d0e1f2` creates/backfills the default workspace,
  backfills `workspace_id`, memberships and unique-per-workspace names, then
  makes the columns non-null. `compose.quickstart` deployments remain
  single-workspace by default.

### Authorization and isolation — done

- [x] Active workspace resolution from `/api/v1/workspaces/<id|slug>/<resource>`
  paths, `X-Wraith-Workspace` header, `?workspace_id=`/`?workspace=` query,
  workspace-scoped tokens, and `/w/<id|slug>/...` web routes (cookie redirect).
- [x] Every workspace-owned query and mutation is scoped; cross-workspace IDs
  return 404 and non-members receive 403. RBAC uses membership
  role/permissions per workspace.
- [x] Delegated workspace admins manage members, invites and roles through
  `/api/v1/workspaces/{id}/members` and workspace-scoped invite calls without
  instance-admin rights. Instance-only operations (`/api/v1/users` mutations,
  permanent workspace deletion, OIDC env config, proxy pool policy) remain
  instance-admin only.

### API, MCP and UI — done

- [x] Workspace CRUD, archive/restore/permanent delete, membership APIs and
  SMTP-free workspace settings; `/settings/workspaces` UI and app-shell
  workspace switcher.
- [x] `workspace_id` in API payloads (`sources`, `jobs`, `runs`, `items`,
  `channels`, `deliveries`, `audit`, tokens) and workspace context in
  `wraith_overview`. Every MCP tool accepts an optional `workspace` (id/slug)
  argument; workspace-scoped OAuth tokens are enforced and OAuth consent asks
  which workspace to bind the token to.
- [x] Source, job and channel names are unique per workspace.
- [x] Delivery log, audit log, MCP tokens, invites and OAuth tokens are scoped
  per workspace.
- [x] Tests cover cross-workspace denial, membership role matrix, token
  scoping, workspace archival/deletion and audit isolation
  (`services/api/tests/test_multiworkspace.py`).

## Ownership and offboarding follow-ups — done

- [x] Admin offboarding flow with a target-user picker in Settings; handover
  supports any active target user, plus a `deprovision` action.
- [x] Owned-resource counts per user (`GET /api/v1/users/{id}/resources`) and an
  orphaned-resource view (`GET /api/v1/users/orphans`, Settings panel).
- [x] OIDC lifecycle-driven deprovisioning via `OIDC_ACTIVE_CLAIM`: an inactive
  claim disables the user, removes memberships and hands resources/ownership
  to workspace owners/admins; also available via the deprovision endpoint.
- [x] Native SCIM 2.0 Users endpoint (`/scim/v2/Users`, `WRAITH_SCIM_TOKEN`)
  supports list/filter, create, PATCH/PUT `active: false` and DELETE
  offboarding with the same ownership-handover behaviour.
- [x] Tests verify handover/deletion keeps historical runs/results intact when
  owned sources are referenced by jobs/channels
  (`services/api/tests/test_channels_enhancements.py`).

## Channel and delivery enhancements — done

- [x] Email/SMTP channels were explicitly rejected: Wraith delivers only to
  HTTP(S) API-like channels (signed generic webhooks, Slack, Discord).
- [x] Custom webhook headers (validated, encrypted at rest, name-only listing)
  and sandboxed Jinja body templates.
- [x] Digest UTC windows, digest batching windows (coalesced pending batches
  released by the orchestrator) and per-channel per-minute rate limits with
  snooze/deferral.
- [x] Signing-secret rotation overlap window with dual-key verification
  (`X-Wraith-Signature-Previous`, `verify_webhook_signature` accepts the
  current and previous key), optional secret expiry, and automatic
  secret-expiry audit reminders within seven days.
- [x] Delivery log search, status/date-range filters and CSV/JSON export
  (`GET /api/v1/deliveries`, `/api/v1/deliveries/export`).
- [x] Tests cover headers/templates, batching, rate limits, digest windows,
  dual-key rotation, secret reminders and delivery exports.

## Operations and releases — done

- [x] Pinned release bundle: `compose.release.yaml` requires `WRAITH_VERSION`,
  `.env.release.example`, Helm chart in `deploy/helm/wraith`, and
  [UPGRADE.md](UPGRADE.md).
- [x] Workspace backup/restore helpers: `scripts/backup_workspace.py` and
  `scripts/restore_workspace.py` (ID-remapping JSON backup/restore, tested
  against SQLite).
- [x] Playwright browser E2E specs for first-run setup, invite acceptance, SSO
  bootstrap entry and workspace switching (`services/web/e2e/`). They require
  a running stack and a browser; see `services/web/e2e/README.md`.

## Product vision guardrails — done

- [x] Removed AI enrichment from workflows: `type: ai` is rejected, delivery
  payloads no longer include `summary`/`category`/`tags`/`relevant`, and the
  web UI/docs describe Wraith as collection-only; enrichment belongs in the
  user's downstream tools after delivery/export.

## Per-resource actions — done

- [x] Duplicate and workspace-transfer APIs for sources, jobs and channels
  (`/duplicate`, `/transfer`), with target-workspace permission checks,
  conflict handling, job-dependency cloning, audit events on both workspaces
  and `ResourceActions` UI controls on Source, Job and Delivery pages.

## Remaining operational note

- [ ] Execute the Playwright specs in `services/web/e2e/` on a machine with a
  browser and a running stack; specs are authored but were not run in the
  browser-less build environment.
