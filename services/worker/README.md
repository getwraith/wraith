# Worker library

Python scraping, extraction, workflow execution and delivery code used by the API
service (there is no separate worker container). It owns:

- recipe validation and HTML/JSON/sitemap/feed engines,
- safe in-memory archive, document (Office/OpenDocument/EPUB/PDF) and structured-text following with a generic file line/extraction transformer,
- per-source request pacing (interval, concurrency and request budget),
- stealth browser engine (Patchright), consent dismissal and page inspection,
- executor/persistence for source samples and job runs,
- per-source egress resolution and channel delivery formatting.

## Recipes: feeds, files, TeX comments and pacing

Source recipes can discover items with `feed` (Atom/RSS/XML), `json`, `http` or
`sitemap`, then follow a per-item file or archive URL with the generic `files`
stage. `files` supports archives (zip, 7z, tar, tar.gz, tar.bz2, tar.xz, tar.zst,
tar.lzma), single compressed files (gzip, bzip2, xz/lzma, zstd), documents
(DOCX, XLSX, PPTX, ODT, ODS, EPUB and PDF text), and validated structured text
payloads (CSV, TSV, JSONL/NDJSON, JSON and XML alongside plain UTF-8 text). It
sniffs formats by magic bytes/container structure, never extracts to disk, skips
unsafe paths and special entries, and enforces compressed/uncompressed/member/
file/output limits. Document extraction reads only bounded XML/PDF content in
memory and skips macro-enabled or embedded-object containers.
Malicious-content scanning is on by default (`files.scan: true`): suspicious
archive members are skipped with a warning when their names or contents match
executable/script formats, OLE/active PDFs, nested archives or the EICAR test
signature. This is a lightweight heuristic, not an antivirus guarantee; set
`scan: false` only when an operator accepts that risk. Selected files can be
merged into `content` or exposed as named `fields`, with any registered
transform (including `extract_lines`).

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
    transform: extract_lines
    options:
      pattern: '(?P<value>.*)$'
      group: value
  max_archive_bytes: 20000000
  max_uncompressed_bytes: 2000000
```

`extract_lines` is a generic per-line regex transformer: it returns
`filename:line: value` references (or `line: value` when no filename is
available) and supports `pattern`, `group`, `ignore_blocks`, `ignore_inline`,
`strip`, `skip`, `trim`, `ignore_empty`, `max_matches`, `max_chars` and
`prefix`. File-format specifics live in the recipe options, not core code:
[`examples/arxiv-source.yaml`](../../examples/arxiv-source.yaml) configures it
for TeX comments (escaped `%`, verbatim-like environments, inline `\verb`,
tooling directives and separators). Filter for TODOs or review notes in a
workflow step so operators can tune it.

### Memory and archive limits

All archive work stays bounded in memory by design:

- `EGRESS_MAX_BYTES` caps every HTTP response (default 25 MB).
- `files.max_archive_bytes` caps the compressed payload before parsing.
- `files.max_uncompressed_bytes` / `max_total_bytes`, `max_file_bytes`,
  `max_members`, `max_files` and `max_output_chars` bound decompression,
  member selection, document text and final output.
- Compressed tar readers stream members; tar.zst uses a single streaming pass
  instead of materializing the decompressed archive.
- `stream.BytesReader` wraps response bytes without copying them for zip, tar,
  gzip, bzip2, lzma, zstd, 7z and document containers.
- Only selected archive members are read. Documents parse bounded XML members
  and stop accumulating text at `max_output_chars`; PDF pages/text are bounded;
  large structured-text payloads skip expensive deep JSON/XML validation.
- The malware scanner checks bounded slices/signatures without copying large
  payloads.

For large sources, lower `max_file_bytes`, `max_total_bytes` and
`max_output_chars` to the smallest values that fit the expected records. A
single selected compressed/plain file is still materialized up to
`min(max_file_bytes, max_total_bytes)` while it is decoded and transformed.

Live, licensed fixtures for every supported format are listed in
[`examples/live-format-sources.yaml`](../../examples/live-format-sources.yaml)
and can be fetched through Wraith egress with
`scripts/live_format_check.py`.

Live-tested example configurations for different sources and archive formats:

- [`examples/arxiv-source.yaml`](../../examples/arxiv-source.yaml) — Atom feed + tar.gz source bundle + generic `extract_lines` configured for TeX comments
- [`examples/gnu-hello-targz.yaml`](../../examples/gnu-hello-targz.yaml) — HTTP directory listing + tar.gz with merged files/README
- [`examples/github-zipball.yaml`](../../examples/github-zipball.yaml) — JSON API + redirected zipball
- [`examples/cran-packages-gz.yaml`](../../examples/cran-packages-gz.yaml) — HTTP listing + single gzip plain text
- [`examples/rfc-plaintext.yaml`](../../examples/rfc-plaintext.yaml) — JSON discovery + plain UTF-8 text

For HTTP listings whose item URL is the archive/file itself, set
`extract.follow: false` so the HTTP engine does not also parse the binary as an
article. Tune archive limits for the source (for example, real arXiv bundles
often include figures, so the example raises the compressed/total envelope while
keeping selected `.tex` limits tight; check `EGRESS_MAX_BYTES`, default 25 MB).

Known limitations: RAR archives and password-protected ZIP/7z archives are not
supported; nested archives inside archives are skipped by default; image-only
PDFs need OCR downstream; HTML/RTF are not converted; Office macro-enabled and
embedded-object containers are skipped; deep JSON/XML validation is skipped
above 1 MB to bound memory; malicious-content scanning is heuristic, not an
antivirus guarantee.

Scheduled runs use
`WRAITH_RUN_TIMEOUT_SECONDS` (default `1800`; `0` disables the timeout) so a
paced source is not cut off mid-run.

Tests: `services/worker/tests/` (run from repo root with
`.venv/bin/python -m pytest -q`). Browser-page tools depend on the API image's
Chromium install (`INSTALL_BROWSER=1`).
