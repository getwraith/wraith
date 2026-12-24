# Wraith roadmap

## Multi-workspace content structure

Today Wraith runs as one shared workspace per instance, with per-user ownership
on sources, jobs/workflows and channels. The next structural step is to let a
team create and switch between multiple workspaces inside one deployment, where
each workspace contains its own sources, jobs, runs, items, channels, invites,
tokens/scopes and delivery log.

### Data model

- Promote `workspace` to a first-class table with `id`, `name`, `slug`, `owner_id`,
  `created_at`, `updated_at`, `archived_at`.
- Add `workspace_id` (non-null FK, indexed) to:
  - `sources`, `source_revisions`, `sample_snapshots`
  - `items`, `runs`, `run_sources`
  - `jobs`, `job_revisions`, `job_sources`, `job_channels`
  - `channels`, `deliveries`, `outbox_events`
  - `audit_events`, `user_invites`, `oauth_clients`, `oauth_codes`
- Add a `workspace_members` join table (`workspace_id`, `user_id`, `role`,
  `permissions`, `created_at`) so a user can have different RBAC roles in
  different workspaces.
- Scope `api_tokens` to a workspace (or allow a token to be limited to one
  workspace / all accessible workspaces).
- Migration: create a default workspace, backfill every existing row to it,
  backfill membership from the existing users table, then make `workspace_id`
  non-null. Keep the default workspace for single-workspace deployments.

### Authorization and isolation

- Resolve the active workspace for every authenticated request (`/w/:id` web
  routes, API header/path or token-selected workspace, MCP context/tool
  argument).
- Enforce workspace scoping in every query and in RBAC permission checks;
  never rely on UI filtering alone.
- Delegated workspace admins can manage members/invites/SSO mappings for their
  workspace without being instance-wide admins.
- Keep instance-level operations (OIDC provider env config, proxy pool policy,
  global settings, instance owner) separate from workspace-level operations.

### API, MCP and UI

- Workspace CRUD and membership APIs; workspace switcher in the app shell;
  `/settings/workspaces`; workspace-scoped Settings pages.
- Include `workspace_id` in API payloads and `workspace` context in MCP
  responses; add workspace selection to `wraith_overview`/tools and OAuth
  consent.
- Make job/source/channel name uniqueness per workspace rather than global.
- Scope delivery log, audit log, MCP tokens, invites, and OAuth tokens per
  workspace.
- Add tests for cross-workspace access denial, membership role matrix, workspace
  deletion/archival, and MCP token scoping.

## Ownership and offboarding follow-ups

- Add an admin offboarding flow with a target user picker (transfer to another
  workspace admin/member rather than only “to me”/acting admin).
- Show owned-resource counts and an orphaned-resource view for disabled users.
- Consider scheduled/SCIM-driven offboarding: on IdP deprovision, disable user
  and queue ownership handover to the workspace owner.
- Audit and test deleting users who own sources referenced by jobs/channels and
  ensure historical runs/results remain intact after handover.
- Consider per-resource transfer/duplicate actions from Sources, Jobs and
  Delivery detail pages once workspaces are separate.

## Channel and delivery enhancements

- Optional email channel (SMTP) with per-workspace sender configuration.
- Custom webhook headers/templates with explicit secrets management.
- Delivery digest schedules/batching windows and per-channel rate limits.
- Receiver signature rotation overlap window (dual-key verification) and
  automatic secret-expiry reminders.
- Delivery search/filter by date range and export of delivery logs.

## Operations and releases

- Add a Helm chart / compose release bundle with pinned image versions and an
  upgrade guide.
- Add workspace backup/restore helper scripts.
- Add browser-level E2E tests for first-run setup, invites, SSO bootstrap and
  workspace switching once multi-workspace lands.
