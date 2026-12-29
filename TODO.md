# Wraith roadmap

## Current features

### Collection and extraction

- MCP-first sources built by an agent over remote MCP with personal tokens or
  OAuth/SSO; web UI for inspection, exports and manual edits.
- Extractors: HTTP + CSS, stealth browser, sitemap, JSON API and Atom/RSS/XML
  feeds.
- Versioned recipes with custom fields, regex/group, transforms, `follow` /
  `article_fields`, JSON-LD and pagination.
- Generic per-item `files` stage for attachments, archives and documents:
  - archives/compression: ZIP, 7z, TAR, TAR.GZ, TAR.BZ2, TAR.XZ, TAR.LZMA,
    TAR.ZST, plus single GZIP, BZIP2, XZ, LZMA and ZSTD;
  - documents: DOCX, XLSX, PPTX, ODT, ODS, EPUB and text-based PDF;
  - structured/plain text: UTF-8, CSV, TSV, JSONL/NDJSON, JSON and XML;
  - generic `extract_lines` regex transformer for extracting `filename:line: value` matches from text files (recipe-configured for formats such as TeX comments);
  - safe bounded in-memory processing, optional malware heuristics
    (`files.scan`), path-traversal/symlink protection and clear skip warnings.
- Source-level request throttling: start-to-start interval, max concurrency and
  per-run request budget; configurable long-run timeout
  (`WRAITH_RUN_TIMEOUT_SECONDS`).
- Live-tested, licensed example recipes and fixtures (`examples/`) with a live
  format check through Wraith egress (`scripts/live_format_check.py`).

### Workflows, jobs and data

- Collection-only versioned workflows: filter, set, dedupe, sort, limit,
  condition and sandboxed Python; no in-workflow AI enrichment.
- Jobs with schedules, manual runs, retries/cancellation, run correlation,
  revision restore, persistent results and CSV/JSON exports.
- Multiple workspaces per instance with isolated sources, jobs, runs, items,
  channels, invites, tokens, audit events and per-workspace RBAC roles.

### Delivery

- HTTPS-only signed generic webhooks (HMAC-SHA256, rotation overlap,
  timestamp/delivery headers, custom headers and sandboxed body templates),
  Slack and Discord incoming webhooks.
- Digest/per-item modes, UTC digest windows, cross-run batching windows,
  per-channel rate limits, durable retries, delivery health, search/filter,
  CSV/JSON export of delivery logs, channel duplication/transfer and
  secret-expiry reminders.
- First-run setup wizard, invitations, OIDC SSO, SCIM offboarding, ownership
  handover and audit logging.

### Operations

- Single all-in-one Docker image (web, API, MCP, scheduler, PostgreSQL, Tor,
  nginx) or composable Compose stack, plus Helm chart, pinned release workflow,
  workspace backup/restore helpers and smoke/browser tests.
- Collection-only egress boundary: Tor default over SOCKS5 with fail-closed
  behaviour, vetted proxy pool with per-source selection, explicit direct
  override and request pacing.
- Companion CLI (`@getwraith/cli`) for MCP client setup/status and API
  operations.

## Open roadmap

### Delivery channel expansion

- Expand supported delivery channels with an all-in-one notification fan-out
  such as **Apprise** as an optional channel/adapter backend. This should expose
  destinations like email/SMTP, Microsoft Teams, Telegram, Matrix, Mattermost,
  Pushover, ntfy, Gotify and other Apprise-supported services without adding a
  custom integration for every provider.
- Keep channel configuration per workspace with encrypted credentials/secrets,
  explicit operator opt-in for outbound services, test delivery, rate limits,
  delivery health and consistent retry/audit behaviour.
- Preserve existing native signed webhooks, Slack and Discord channels; Apprise
  should be additive and optional, not a dependency for core delivery.
- Document supported Apprise destinations, security/credential handling,
  network-egress behaviour and any services that require callbacks or special
  hosting.

### File formats follow-ups

- Optional RAR support (requires external `unrar`/libarchive) and
  password-protected archive support only if key handling can be made safe.
- Opt-in recursive nested-archive extraction with depth/member/byte limits.
- OCR for image-only/scanned PDFs and optional HTML/RTF-to-text conversion.
- Richer structured-text extractors (CSV/TSV column mapping, JSON/JSONL path
  selection) and optional Parquet/Arrow support.

### Platform and operations

- Per-workspace quotas/retention policies and cross-workspace import/export.
- Additional scheduled/SCIM-driven ownership handover automation and orphaned
  resource dashboards.
- Further deployment targets and observability integrations beyond the current
  all-in-one/Compose/Helm releases.
