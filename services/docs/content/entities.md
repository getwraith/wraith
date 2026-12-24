# Data model

Wraith has a small, explicit data model. Understanding it makes two questions easy to answer:

1. **What does a source collect, and what does a job deliver?**
2. **Which fields exist, what are they called, and where does each one come from?**

## Entity overview

| Entity | Owns | Related to |
|---|---|---|
| **Source** | Name, base URL, engine (`http`/`browser`), egress mode (`tor`/`proxies`/`direct`), optional proxy selector, schedule, enabled flag, recipe YAML | Has many revisions, sample snapshots, items and runs; belongs to many jobs via `job_sources` |
| **SourceRevision** | Versioned copy of the recipe, note, author, timestamp | Belongs to one source |
| **SampleSnapshot** | Cached last-run sample (up to 50 items), notices/warnings, capture time | Belongs to one source; used for workflow previews |
| **Item** | One collected record: URL, title, content, published date, custom fields, fetch time | Belongs to one source; created by one run (`run_id`) |
| **Job** | Name, schedule, workflow YAML, dispatch mode, proxy session (`rotate`/`sticky`), enabled flag | Selects sources (`job_sources`) and channels (`job_channels`); has many revisions and runs |
| **JobRevision** | Versioned workflow YAML, note, author, timestamp | Belongs to one job |
| **Run** | One execution of a job or source refresh: status, counts, step stats, egress metrics (requests, block/challenge rates), selected results, warnings, error, timing | Belongs to one job and/or source; creates items and deliveries |
| **Channel** | Delivery destination: name, type (`webhook`/`slack`/`discord`), encrypted URL and signing secret, mode (`digest`/`per_item`), enabled flag, last delivery/test health and error | Used by many jobs via `job_channels`; receives deliveries |
| **Delivery** | One delivery record: status, HTTP status, item count, attempts, bytes sent, duration, sanitized error, stable delivery key, timestamps | Belongs to one channel, job and run |
| **ProxyEndpoint** | Operator-supplied vetted proxy: protocol, host/port, encrypted credentials, provider/tags/country/ASN, enabled flag, health score/counters and cool-down | Used by sources with `egress_mode: proxies`; filterable by per-source `proxy_selector` |
| **OutboxEvent** | Internal work queue for scheduled runs and deliveries (not exposed as a product entity) | Produced by job/source runs; consumed by the orchestrator |

## Relations

```text
Source 1 ── * SourceRevision
Source 1 ── * SampleSnapshot
Source 1 ── * Item
Source 1 ── * Run (source refreshes)
Source * ── * Job                         (job_sources)

Job 1 ── * JobRevision
Job 1 ── * Run (job executions)
Job * ── * Channel                        (job_channels)

Run 1 ── * Item (run_id)
Run 1 ── * Delivery
Channel 1 ── * Delivery
```

Key rules:

- **Items are deduplicated by `(source_id, url)`.** Re-running a source or job updates nothing silently: an item with the same source and URL is skipped. A job that selects multiple sources stores items from each source separately.
- **A job selects sources, not items.** A job run reads each selected source, applies the workflow, and then delivers the resulting items. Items from a source show under a job in the UI when their creating run belonged to that job; source-refresh items show under *Source sample*.
- **Workflows are versioned with the job.** Editing a workflow creates a new `JobRevision`; editing a recipe creates a new `SourceRevision`. Existing items keep their data; revisions are the audit trail.
- **Channels are many-to-many with jobs.** A job can deliver to zero or more channels; a channel can be shared by several jobs.
- **Delivery is durable and signed.** A run writes items and delivery work first; failures are retried with backoff, each attempt updates the delivery record, and generic webhooks carry a timestamped HMAC signature and stable delivery key. See [Channels & delivery](delivery.md).

## Item shape

Every item has canonical core fields plus a free-form map of custom fields:

| Field | Type | Notes |
|---|---|---|
| `title` | string | Display title; falls back to the item URL if the recipe omits it |
| `url` | string | Canonical item URL; used for deduplication and linking |
| `content` | string | Main text/value extracted for the item (can be empty) |
| `published` | string or null | Optional date; recipe keys `published` and `date` both map here |
| `fields` | object/JSON | Every other named field extracted by the recipe, or produced by workflow `set` steps |
| `source` | string | Source name (derived) |
| `id`, `source_id`, `run_id`, `fetched_at` | storage metadata | Used for grouping, exports and joins |

The API/UI add storage metadata where relevant; delivery payloads include core fields, `fields` and optional AI analysis fields (`summary`, `category`, `tags`, `relevant`). CSV export flattens core columns and exports `fields` as a JSON column; JSON export keeps the same columns as named keys.

## Product view

Sources, jobs and channels are **configuration**. Runs, items and deliveries are **outputs**. The UI is arranged around that split:

- **Sources** show the recipe, revisions, egress mode, sample table with one column per custom field, sample capture route/time and a route check button.
- **Jobs** show a results timeline graph in the header (stacked bars: timeline on the x-axis, selected results per day on the y-axis, split into new and existing results), the workflow editor, sample-aware previews, revisions, run history with retry/cancel and per-run selected results exports, plus attached channels.
- **Results** groups collected items by **job** (with a separate **Source samples** group for items collected outside a job run), with filters and CSV/JSON export of the current view. Each job links to a detail page with an interactive results table: search, source filter, sortable columns, pagination, expandable row details and filtered CSV/JSON export. The **Runs** tab shows run history with its own export.
- **Delivery** shows destination health cards (HTTPS status, masked endpoint, last delivery/test, job attachments), add/edit/pause/test/rotate-secret/delete controls, one-time signing secrets, and a filterable delivery log with HTTP status, attempts, bytes, duration, sanitized errors and manual retry. See [Channels & delivery](delivery.md).
- **Connect** exposes the same entities and operations to external agents over MCP; **Settings** covers tokens, team users, proxies and audit. Tool results pass through the full stored records, including titles, content and field values.

## Designing a new source/job

1. Pick a source base URL and engine (`http` for static pages, `browser` for JS-rendered pages).
2. Choose the repeating item selector and the fields you want. Name fields deliberately (see [Extracting fields and naming them](extracting-fields.md)).
3. Refresh a sample and check the Sample output table: columns are your field names; values should be meaningful and non-empty.
4. Write a workflow that filters, normalizes, renames or adds fields; preview it per step against the sample.
5. Create a job selecting the source(s), workflow and optional channel(s), then run it once and inspect **Runs** and **Results**.
