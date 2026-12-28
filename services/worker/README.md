# Worker library

Python scraping, extraction, workflow execution and delivery code used by the API
service (there is no separate worker container). It owns:

- recipe validation and HTML/JSON/sitemap/feed engines,
- safe in-memory archive/text file following with TeX comment extraction,
- per-source request pacing (interval, concurrency and request budget),
- stealth browser engine (Patchright), consent dismissal and page inspection,
- executor/persistence for source samples and job runs,
- per-source egress resolution and channel delivery formatting.

## Recipes: feeds, files, TeX comments and pacing

Source recipes can discover items with `feed` (Atom/RSS/XML), `json`, `http` or
`sitemap`, then follow a per-item file or archive URL with the generic `files`
stage. `files` supports zip, tar, tar.gz, single gzip and plain UTF-8 text,
sniffs formats by magic bytes, never extracts to disk, skips unsafe paths and
special entries, and enforces compressed/uncompressed/member/file/output limits.
Malicious-content scanning is on by default (`files.scan: true`): suspicious
archive members are skipped with a warning when their names or contents match
executable/script formats, OLE/active PDFs, nested archives or the EICAR test
signature. This is a lightweight heuristic, not an antivirus guarantee; set
`scan: false` only when an operator accepts that risk. Selected files can be
merged into `content` or exposed as named `fields`, with any registered
transform (including `tex_comments`).

```yaml
extractor: feed
throttle:
  min_interval_seconds: 3
  max_concurrency: 1
  max_requests_per_run: 100
feed:
  url: "https://example.com/api/feed.xml"
  item: "entry"
  fields:
    title: "title"
    url: "link@href"
    published: { from: "published", transforms: [date] }
    item_id: { from: "id", regex: "/([^/]+)$", group: 1 }
files:
  url: "https://example.com/archive/{item_id}"
  scan: true
  include: ["**/*.tex"]
  exclude: ["**/.*"]
  mode: merge
  content:
    transform: tex_comments
  max_archive_bytes: 20000000
  max_uncompressed_bytes: 2000000
```

`tex_comments` extracts real TeX comments with `file.tex:<line>:` references,
ignoring escaped `%`, verbatim-like environments, inline `\verb` and tooling
directives. It does not classify comments; filter for TODOs or review notes in
a workflow step so operators can tune it.

A complete arXiv configuration using only these generic features is in
[`examples/arxiv-source.yaml`](../../examples/arxiv-source.yaml). Scheduled runs use
`WRAITH_RUN_TIMEOUT_SECONDS` (default `1800`; `0` disables the timeout) so a
paced source is not cut off mid-run.

Tests: `services/worker/tests/` (run from repo root with
`.venv/bin/python -m pytest -q`). Browser-page tools depend on the API image's
Chromium install (`INSTALL_BROWSER=1`).
