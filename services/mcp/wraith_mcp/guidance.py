"""Agent guidance, capability schemas, resources and validation lints for MCP."""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

import yaml

CAPABILITY_VERSION = "2026.12.1"

EXTRACTORS: Dict[str, Dict[str, Any]] = {
    "http": {
        "label": "HTTP + CSS",
        "description": "Static HTML pages with CSS selectors; supports follow/article_fields, JSON-LD and pagination metadata.",
        "recipe_key": "steps + extract",
    },
    "browser": {
        "label": "Stealth browser",
        "description": "JavaScript-rendered pages; supports click, scroll, eval, follow_concurrency and paginate.",
        "recipe_key": "steps + extract",
    },
    "sitemap": {
        "label": "Sitemap",
        "description": "Read a sitemap or sitemap index and fetch matching article pages.",
        "recipe_key": "sitemap",
    },
    "json": {
        "label": "JSON API",
        "description": "Extract items from a JSON response using dotted paths and optional lookups.",
        "recipe_key": "json",
    },
    "feed": {
        "label": "Atom/RSS/XML feed",
        "description": "Parse Atom, RSS or generic XML feeds with element paths and attributes.",
        "recipe_key": "feed",
    },
}

TRANSFORMS: Dict[str, Dict[str, Any]] = {
    "trim": {"description": "Strip leading/trailing whitespace.", "options": False},
    "collapse_whitespace": {"description": "Collapse runs of whitespace into single spaces.", "options": False},
    "lower": {"description": "Lowercase the value.", "options": False},
    "upper": {"description": "Uppercase the value.", "options": False},
    "strip_html": {"description": "Strip HTML tags and normalize text.", "options": False},
    "absolute_url": {"description": "Resolve a relative URL against the page URL.", "options": False},
    "unescape": {"description": "Decode HTML entities.", "options": False},
    "date": {"description": "Normalize common date formats to ISO date.", "options": False},
    "date_iso": {"description": "Alias of date.", "options": False},
    "location": {"description": "Normalize location whitespace.", "options": False},
    "number": {"description": "Extract a number and normalize separators, preserving decimals.", "options": False},
    "extract_lines": {
        "description": "Generic per-line regex extractor returning filename:line: value references; options configure format-specific rules.",
        "options": True,
        "option_schema": {
            "pattern": {"type": "string", "required": True, "description": "Regex searched on each line; use named/numbered capture groups."},
            "group": {"type": "integer|string", "default": 0, "description": "Capture group index or name to output."},
            "ignore_blocks": {"type": "list[{start,end}]", "description": "Regex start/end pairs; lines inside blocks are skipped."},
            "ignore_inline": {"type": "list[string]", "description": "Regex spans masked with spaces before matching (span-preserving)."},
            "strip": {"type": "string", "description": "Regex removed from the extracted value."},
            "trim": {"type": "boolean", "default": True, "description": "Trim surrounding whitespace from the value."},
            "ignore_empty": {"type": "boolean", "default": True, "description": "Skip empty extracted values."},
            "skip": {"type": "list[string]", "description": "Regexes; skip a value when any matches."},
            "max_matches": {"type": "integer", "default": 200, "description": "Maximum lines per file."},
            "max_chars": {"type": "integer", "default": 20000, "description": "Maximum output characters per file."},
            "prefix": {"type": "string", "description": "Custom prefix template using {filename} and {line}; defaults to filename:line: or line:."},
        },
        "example": {
            "transform": "extract_lines",
            "options": {
                "pattern": "(?:^|[^\\\\])(?:\\\\\\\\)*%(?P<value>.*)$",
                "group": "value",
                "strip": "^[%\\s]+",
                "trim": True,
                "max_matches": 200,
            },
        },
    },
}

FILE_FORMATS: Dict[str, Any] = {
    "archives": ["zip", "7z", "tar", "tar.gz", "tar.bz2", "tar.xz", "tar.lzma", "tar.zst"],
    "single_compressed": ["gzip", "bzip2", "xz", "lzma", "zstd"],
    "documents": ["docx", "xlsx", "pptx", "odt", "ods", "epub", "pdf (text layer)"],
    "structured_text": ["utf-8 text", "csv", "tsv", "jsonl", "ndjson", "json", "xml"],
    "limitations": [
        "RAR and password-protected ZIP/7z archives are not supported.",
        "Nested archives inside archives are skipped by default.",
        "Password-protected/encrypted entries are skipped with warnings.",
        "Image-only/scanned PDFs need downstream OCR; HTML/RTF are not converted.",
        "Macro-enabled or embedded-object Office documents are skipped.",
        "Malicious-content scanning (files.scan) is heuristic, not antivirus.",
        "Deep JSON/XML validation is skipped above 1 MB to bound memory.",
    ],
}

FILE_LIMITS: Dict[str, Dict[str, Any]] = {
    "max_archive_bytes": {"default": 20_000_000, "max": 200_000_000, "description": "Compressed response payload cap."},
    "max_uncompressed_bytes / max_total_bytes": {"default": 20_000_000, "max": 500_000_000, "description": "Total uncompressed archive cap."},
    "max_file_bytes": {"default": 2_000_000, "max": 100_000_000, "description": "Per selected file/document cap."},
    "max_members": {"default": 500, "max": 10_000, "description": "Maximum archive entries."},
    "max_files": {"default": 25, "max": 500, "description": "Maximum selected files per item."},
    "max_output_chars": {"default": 100_000, "max": 2_000_000, "description": "Combined output cap."},
    "scan": {"default": True, "description": "Heuristic malicious-content scanning; false is an explicit operator-risk opt-out."},
}

EGRESS: Dict[str, Any] = {
    "modes": {
        "tor": "Default anonymous route; fails closed if unavailable.",
        "proxies": "Operator-supplied vetted proxy pool; proxy_selector filters provider/tag/country/ASN/name.",
        "direct": "Explicit operator override; bypasses anonymity. Only use when the operator asks for it.",
    },
    "policy": "Before creating each source, confirm the operator's access mode unless already stated. Never assume or switch modes silently. Pass egress_mode explicitly to create_source.",
}

WORKFLOW_STEP_TYPES = ["filter", "set", "dedupe", "sort", "limit", "condition", "python"]

EXAMPLES: Dict[str, str] = {
    "http_recipe": """steps:
  - goto: /
  - wait_for: body
extract:
  item: article
  fields:
    title: { from: [h2, h1], transforms: [collapse_whitespace] }
    url: { from: "h2 a", attribute: href, transforms: [absolute_url] }
    content: { from: [".summary", "p"], transforms: [strip_html] }
    published: { from: "time", attribute: datetime, transforms: [date] }
  follow: false
  max_items: 20
""",
    "json_recipe": """json:
  url: "/api/items"
  items: "results"
  fields:
    title: "name"
    content: "description"
    url: "/items/{id}"
    score: "metrics.score"
  max_items: 100
""",
    "feed_files_recipe": """extractor: feed
throttle:
  min_interval_seconds: 3
  max_concurrency: 1
  max_requests_per_run: 100
feed:
  url: "https://example.com/feed.xml"
  item: "entry"
  fields:
    title: { from: "title", transforms: [collapse_whitespace] }
    url: "id"
    published: { from: "published", transforms: [date] }
    content: "summary"
    item_id: { from: "id", regex: "/([^/]+)$", group: 1 }
  max_items: 20
files:
  url: "https://example.com/archive/{item_id}"
  include: ["**/*.txt"]
  exclude: ["**/.*"]
  mode: merge
  content:
    transform: extract_lines
    options:
      pattern: '(?P<value>.*)$'
      group: value
  scan: true
  max_archive_bytes: 20000000
""",
    "workflow": """version: 1
inputs:
  max_items: 20
steps:
  - id: keep
    type: filter
    when: "{{ item.title | length > 0 or item.content | length > 0 }}"
  - id: dedupe
    type: dedupe
    by: [url, title]
  - id: order
    type: sort
    by: published
    order: desc
  - id: cap
    type: limit
    max: "{{ inputs.max_items }}"
""",
    "tex_comments_transform": """transform: extract_lines
options:
  pattern: '(?:^|[^\\\\])(?:\\\\\\\\)*%(?P<value>.*)$'
  group: "value"
  ignore_blocks:
    - start: '\\\\begin\\{(verbatim\\*?|Verbatim|lstlisting|minted|alltt)\\}'
      end: '\\\\end\\{(verbatim\\*?|Verbatim|lstlisting|minted|alltt)\\}'
  ignore_inline:
    - '(?<!\\\\)\\\\verb\\*?([^\\sA-Za-z])(.*?)\\1'
  strip: '^[%\\s]+'
  trim: true
  ignore_empty: true
  skip:
    - '^(?:!TEX\\b|!BIB\\b|-\\*-)'
    - '^[-=_*~#.\\s]{2,}$'
  max_matches: 200
  max_chars: 20000
""",
}

GUIDE_RESOURCES: Dict[str, Dict[str, str]] = {
    "wraith://guide/canonical-flow": {
        "title": "Canonical source-to-job flow",
        "description": "Recommended tool sequence and quality gates for building a Wraith source and job.",
        "text": """# Canonical flow

1. `wraith_overview()` — inspect workspace, sources/jobs counts and delivery state.
2. `list_sources()` / `list_jobs()` — avoid duplicate names and reuse existing sources.
3. `fetch_page(url)` — start here. If the result is thin/empty or JS-rendered, use `browser_render(url, wait_ms=1500)`.
4. `analyze_page(url)` — get candidate selectors/fields and a draft recipe. Rename fields deliberately.
   Use `inspect_dom(url, selector, render=...)` to verify selectors without mutations.
5. `validate_recipe(recipe)` → `probe_recipe(url, recipe, engine=...)` — validate and test extraction
   without creating a source. Fix validation errors before creating anything.
6. Ask the operator which access mode this source should use (`tor`, `proxies`, or `direct`) unless
   already stated. Then `create_source(...)` with `egress_mode` explicitly set.
7. `refresh_sample(source_id)` — require a sane non-zero sample count. If zero/warnings, fix the
   recipe or selector and refresh again. Samples become stale after recipe edits.
8. `validate_workflow(workflow)` → `preview_workflow(workflow, [source_id])` — check per-step counts,
   final count, warnings and sample freshness. Refresh stale samples before relying on previews.
9. `create_job(name, source_ids=[...], workflow=workflow, ...)`.
10. `run_job(job_id, wait=true, timeout=120)` or poll `list_runs`/`get_run`/`wait_for_run` until
    status is `success`, `partial`, `error`, or `cancelled`. `wait=true` correlates the run to this request.
11. `list_job_results(job_id)` / `export_job_results(job_id, format=...)` / `list_items(...)` — inspect or export.
12. Only if requested: `create_channel(...)` → `test_channel(channel_id)` → attach channels, then
    `queue_status()` / `list_deliveries()`. Do not create channels or delete resources without an explicit request.

Quality gates: validated recipe, non-zero fresh sample, previewed workflow, successful/understood run.
Read `wraith://guide/recipes`, `wraith://guide/transforms`, `wraith://guide/workflows`,
`wraith://guide/formats`, and `wraith://guide/egress` for details.
""",
    },
    "wraith://guide/recipes": {
        "title": "Recipe best practices",
        "description": "How to choose extractors, write selectors/fields, handle files/archives and test recipes.",
        "text": """# Recipe best practices

## Choose the extractor
- Static HTML/CSS: `http` (default) with `steps` + `extract`.
- JavaScript-heavy/needs clicks/scroll: `browser` (`browser_render` first to confirm).
- Sitemap: `sitemap: {url, url_prefix, url_contains, sort_lastmod, max_items, max_age_days}`.
- JSON API: `json: {url, items, fields, lookups, max_items}`.
- Atom/RSS/XML: `extractor: feed` with `feed: {url, item, fields, max_items}`.

## Fields
- Core keys: `title`, `url`, `content`, `published`/`date`; every other key is a custom field in
  `item.fields.<name>`. Prefer lowercase snake_case.
- Use selector fallbacks (`from: [h2, h1]`), `@attribute`, `regex`/`group`, `default`, and built-in transforms.
- HTML recipes: `follow: true` opens each item URL and merges `article_fields`; use `follow_concurrency: 1`
  and a `throttle` for polite sources.
- If the item URL is itself an archive/file (e.g. a `.tar.gz` link), set `extract.follow: false` and use `files`.
- Set `max_items` deliberately; do not rely on defaults for large listings.

## Files/archives
- `files.url` supports `{field}` placeholders from item/core/custom fields.
- Select with globs `include`/`exclude`; choose `mode: merge` or `per_file`; write to `content` or named `fields`.
- `extract_lines` is the generic line extractor (`filename:line: value`); format rules belong in its options
  (pattern/group/ignore_blocks/ignore_inline/strip/skip/caps), not in core code.
- Keep `scan: true` and set limits appropriate to the source (`max_archive_bytes`, `max_uncompressed_bytes`,
  `max_file_bytes`, `max_members`, `max_files`, `max_output_chars`).
- For multi-request/archive sources add `throttle: {min_interval_seconds, max_concurrency, max_requests_per_run}`.

## Validation checklist
- Run `validate_recipe` → `probe_recipe` before `create_source`.
- Refresh a sample and verify fields/count; refresh again after any recipe edit.
- Ask for egress mode explicitly before creating the source.
""",
    },
    "wraith://guide/transforms": {
        "title": "Transform reference",
        "description": "Built-in field transforms and generic extract_lines options.",
        "text": """# Transforms

Built-ins: `trim`, `collapse_whitespace`, `lower`, `upper`, `strip_html`, `absolute_url`,
`unescape`, `date`, `date_iso`, `location`, `number`, and `extract_lines`.

Fields/feed recipes use `transforms: [trim, number]` etc. Files stage uses
`transform: extract_lines` with `options`.

## extract_lines options
- `pattern` (required): per-line regex; use a capture group.
- `group`: capture group index or name (default 0).
- `ignore_blocks`: list of `{start, end}` regex pairs; skip lines inside blocks.
- `ignore_inline`: list of regexes masked with spaces before matching (preserves spans).
- `strip`: regex removed from the extracted value.
- `trim` (default true), `ignore_empty` (default true).
- `skip`: list of regexes; skip a value when any matches.
- `max_matches` (default 200), `max_chars` (default 20000).
- `prefix`: custom template using `{filename}` and `{line}`; defaults to `filename:line: ` (or `line: `).

Output is deterministic `filename:line: value` references. Format-specific behavior is recipe
configuration only; Wraith core has no TeX-specific transformer. See
`wraith://examples/tex-comments` for a complete TeX-comment configuration.
""",
    },
    "wraith://guide/workflows": {
        "title": "Workflow and job best practices",
        "description": "Collection-only workflow rules, preview semantics and run handling.",
        "text": """# Workflows and jobs

Workflows are collection-only YAML (`version: 1`) with ordered steps. There is no AI step;
`type: ai` is rejected. Do enrichment downstream after delivery/export.

Standard steps: `filter`, `set`, `dedupe`, `sort`, `limit`, `condition`, `python`.
- Start with a `filter` to drop empty title/content rows.
- Use `dedupe` with `[url, title]` or explicit keys.
- Use `sort` and a bounded `limit` (prefer a Jinja `inputs.max_items`).
- Prefer built-in steps over sandboxed `python`; Python has no imports, file, network or dunder access.
- Jinja expressions can read `item.title`, `item.content`, `item.published`, `item.fields.*` and `inputs.*`.

Before `create_job`: `validate_workflow` → `preview_workflow` against a fresh source sample.
Check per-step `in`/`out`, duplicates, final count, warnings and `sample_freshness`; refresh stale samples.
Manual `run_job` defaults to `reprocess_existing=true` (evaluates stored items); scheduled runs are incremental.
Use `run_job(wait=true)` or poll `list_runs`/`get_run` so you report the actual outcome.
""",
    },
    "wraith://guide/formats": {
        "title": "File formats and limits",
        "description": "Supported archives, documents, text formats, limits, scanning and limitations.",
        "text": """# Files, archives and formats

Supported payloads:
- Archives/compression: ZIP, 7z, TAR, TAR.GZ, TAR.BZ2, TAR.XZ, TAR.LZMA, TAR.ZST;
  single GZIP, BZIP2, XZ, LZMA, ZSTD.
- Documents: DOCX, XLSX, PPTX, ODT, ODS, EPUB, text-based PDF.
- Structured/plain text: UTF-8, CSV, TSV, JSONL/NDJSON, JSON, XML.

`files` stage supports `url` templates, `include`/`exclude`, `mode: merge|per_file`, `content` and
named `fields` with `extract_lines`, `scan`, and limits: `max_archive_bytes` (20 MB default),
`max_uncompressed_bytes`/`max_total_bytes` (20 MB), `max_file_bytes` (2 MB), `max_members` (500),
`max_files` (25), `max_output_chars` (100k). Responses above the 25 MB network ceiling are rejected.

Limitations: no RAR or password-protected ZIP/7z; nested archives skipped; malformed/oversized/encrypted/
suspicious files skip with warnings while preserving the discovery item; Office macro/embedded objects
and active PDFs skipped; PDFs need a text layer (no OCR); HTML/RTF not converted; structured text has no
column/record mapping yet; XML DTD/entities rejected; deep validation skipped >1 MB; scanning is heuristic,
not antivirus (`scan: false` is an operator risk opt-out).
""",
    },
    "wraith://guide/egress": {
        "title": "Egress and operator confirmation",
        "description": "How to choose and ask about Tor, proxy pool, or direct access.",
        "text": """# Egress policy

Modes: `tor` (default, anonymous, fails closed), `proxies` (operator-vetted pool; optional
`proxy_selector` by provider/tag/country/ASN/name), and `direct` (explicit operator override; bypasses
anonymity).

Before creating each source, confirm the operator's access mode unless they already stated it in their
request. Ask one concise question per source; never assume Tor or switch modes silently. Pass `egress_mode`
explicitly to `create_source`. For inspection tools `fetch_page`/`browser_render`/`analyze_page` the default
is Tor; use another mode only when the operator intends it. Never bypass `Wraith` tools with direct
network calls.
""",
    },
    "wraith://guide/delivery": {
        "title": "Delivery best practices",
        "description": "Channel types, safe setup, testing and delivery verification.",
        "text": """# Channels and delivery

Supported native channels: generic HTTPS webhook (HMAC-SHA256 signed), Slack incoming webhook,
Discord incoming webhook. No email/SMTP channel. Delivery payloads contain collected fields only;
no AI enrichment.

- Prefer `mode: digest` for Slack/Discord and most webhooks; use `per_item` only when a receiver expects
  one request per selected result.
- Create channels only when requested. Generic webhooks return a one-time `signing_secret`; store it securely.
- Use `test_channel(channel_id)` before attaching a channel to a job.
- Digest windows (`digest_window_start`/`digest_window_end` are UTC minutes), batching windows, rate limits
  and secret expiry/rotation overlap are supported.
- Verify deliveries with `list_deliveries`/`queue_status`; retry failed or skipped deliveries with
  `retry_delivery(delivery_id)`.
- Delete/rotate-secret operations are destructive and require explicit operator confirmation.
""",
    },
}


def guide_resource(uri: str) -> Optional[Dict[str, str]]:
    return GUIDE_RESOURCES.get(uri)


def capabilities() -> Dict[str, Any]:
    return {
        "capability_version": CAPABILITY_VERSION,
        "canonical_flow": [step.strip() for step in GUIDE_RESOURCES["wraith://guide/canonical-flow"]["text"].splitlines() if step.strip() and step.strip()[0].isdigit()],
        "extractors": EXTRACTORS,
        "transforms": TRANSFORMS,
        "workflow_step_types": WORKFLOW_STEP_TYPES,
        "formats": FILE_FORMATS,
        "files_limits": FILE_LIMITS,
        "egress": EGRESS,
        "resources": {
            uri: {"title": meta["title"], "description": meta["description"]}
            for uri, meta in GUIDE_RESOURCES.items()
        },
        "prompts": ["build_scraper", "fix_recipe", "review_workflow", "troubleshoot_run"],
        "examples": EXAMPLES,
    }


def _recipe_dict(recipe: str | Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if isinstance(recipe, dict):
        return recipe
    if not isinstance(recipe, str) or not recipe.strip():
        return None
    try:
        data = yaml.safe_load(recipe)
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def _suggestion(code: str, severity: str, message: str, *, field: str = "", docs: str = "wraith://guide/recipes", example: Any = None) -> Dict[str, Any]:
    payload: Dict[str, Any] = {
        "code": code,
        "severity": severity,
        "message": message,
        "field": field,
        "docs_resource": docs,
    }
    if example is not None:
        payload["example"] = example
    return payload


def recipe_coaching(recipe: str | Dict[str, Any], data: Optional[Dict[str, Any]], errors: List[str]) -> Dict[str, Any]:
    raw_text = recipe if isinstance(recipe, str) else yaml.safe_dump(recipe, sort_keys=False)
    parsed = data if isinstance(data, dict) and data else _recipe_dict(recipe)
    suggestions: List[Dict[str, Any]] = []
    warnings: List[str] = []
    if "tex_comments" in str(raw_text):
        suggestions.append(_suggestion(
            "replaced_transform", "error",
            "The tex_comments transform was removed; configure extract_lines for format-specific extraction.",
            field="files", example=EXAMPLES["tex_comments_transform"],
        ))
    if isinstance(parsed, dict):
        extractor = str(parsed.get("extractor") or "").strip().lower()
        if not extractor:
            if "feed" in parsed:
                extractor = "feed"
            elif "sitemap" in parsed:
                extractor = "sitemap"
            elif "json" in parsed:
                extractor = "json"
            else:
                extractor = "http"
        files_cfg = parsed.get("files") if isinstance(parsed.get("files"), dict) else None
        extract_cfg = parsed.get("extract") if isinstance(parsed.get("extract"), dict) else None
        feed_cfg = parsed.get("feed") if isinstance(parsed.get("feed"), dict) else None
        json_cfg = parsed.get("json") if isinstance(parsed.get("json"), dict) else None
        sitemap_cfg = parsed.get("sitemap") if isinstance(parsed.get("sitemap"), dict) else None
        if files_cfg is not None:
            if extractor == "http" and extract_cfg is not None and extract_cfg.get("follow") is not False:
                warnings.append("files is used with an HTTP recipe whose follow setting is not false.")
                suggestions.append(_suggestion(
                    "archive_follow_false", "warning",
                    "If the item URL is the archive/file itself, set extract.follow: false so it is not also parsed as HTML.",
                    field="extract.follow",
                ))
            if not parsed.get("throttle"):
                warnings.append("files source has no throttle.")
                suggestions.append(_suggestion(
                    "archive_throttle", "warning",
                    "Add throttle (min_interval_seconds, max_concurrency: 1, max_requests_per_run) for multi-request archive sources.",
                    field="throttle",
                ))
            if "scan" not in files_cfg:
                suggestions.append(_suggestion(
                    "files_scan_default", "info",
                    "files.scan defaults to true; keep it enabled unless the operator explicitly accepts the risk.",
                    field="files.scan", docs="wraith://guide/formats",
                ))
            limit_keys = ("max_archive_bytes", "max_uncompressed_bytes", "max_total_bytes", "max_file_bytes", "max_members", "max_files", "max_output_chars")
            present_limits = [key for key in limit_keys if key in files_cfg]
            if not present_limits:
                suggestions.append(_suggestion(
                    "archive_limits", "info",
                    "Set explicit archive/file limits suited to the source (max_archive_bytes, max_uncompressed_bytes or max_total_bytes, max_file_bytes, max_members, max_files, max_output_chars).",
                    field="files", docs="wraith://guide/formats",
                ))
            for key in present_limits:
                value = files_cfg.get(key)
                limit_meta = FILE_LIMITS.get(key) or FILE_LIMITS.get("max_uncompressed_bytes")
                if isinstance(value, (int, float)) and value > (limit_meta or {}).get("max", 0):
                    suggestions.append(_suggestion(
                        "archive_limit_too_high", "error",
                        f"files.{key}={value} exceeds the supported maximum of {limit_meta.get('max')}.",
                        field=f"files.{key}", docs="wraith://guide/formats",
                    ))
            _check_extract_lines(files_cfg, "files", suggestions, raw_text)
        if not extract_cfg and not feed_cfg and not json_cfg and not sitemap_cfg:
            suggestions.append(_suggestion(
                "recipe_missing_extractor", "error",
                "Define steps+extract (HTTP/browser), json, sitemap, or extractor: feed with a feed block.",
                docs="wraith://guide/recipes", example=EXAMPLES["http_recipe"],
            ))
        if extract_cfg is not None:
            fields = extract_cfg.get("fields") if isinstance(extract_cfg.get("fields"), dict) else {}
            if "url" not in fields and extractor in ("http", "browser"):
                suggestions.append(_suggestion(
                    "recipe_missing_url", "warning",
                    "Add an explicit url field so items deduplicate and link correctly; otherwise a fallback URL is generated.",
                    field="extract.fields.url",
                ))
            if not extract_cfg.get("max_items"):
                suggestions.append(_suggestion(
                    "recipe_max_items", "warning",
                    "Set extract.max_items intentionally (HTML/browser capped at 200).",
                    field="extract.max_items",
                ))
            _check_core_fields(fields, "extract.fields", suggestions)
            if extract_cfg.get("follow") and not (extract_cfg.get("article_fields") or extract_cfg.get("jsonld") or extract_cfg.get("js")):
                warnings.append("extract.follow is true but no article_fields/jsonld/js are configured.")
                suggestions.append(_suggestion(
                    "follow_without_article_fields", "warning",
                    "With follow: true, add article_fields or jsonld to merge useful details from followed pages.",
                    field="extract.article_fields",
                ))
            if extract_cfg.get("follow") and not parsed.get("throttle"):
                suggestions.append(_suggestion(
                    "follow_throttle", "warning",
                    "Add throttle when following item pages; start with min_interval_seconds and max_concurrency: 1.",
                    field="throttle",
                ))
        if feed_cfg is not None:
            if not feed_cfg.get("max_items"):
                suggestions.append(_suggestion(
                    "feed_max_items", "warning",
                    "Set feed.max_items deliberately (1..500).",
                    field="feed.max_items",
                ))
            fields = feed_cfg.get("fields") if isinstance(feed_cfg.get("fields"), dict) else {}
            if "url" not in fields:
                suggestions.append(_suggestion(
                    "feed_missing_url", "warning",
                    "Add a feed.fields.url mapping (for example link@href or id).",
                    field="feed.fields.url",
                ))
            _check_core_fields(fields, "feed.fields", suggestions)
        if json_cfg is not None:
            if not json_cfg.get("max_items"):
                suggestions.append(_suggestion(
                    "json_max_items", "warning",
                    "Set json.max_items deliberately (1..500).",
                    field="json.max_items",
                ))
            _check_core_fields(json_cfg.get("fields") if isinstance(json_cfg.get("fields"), dict) else {}, "json.fields", suggestions)
        if sitemap_cfg is not None:
            if not sitemap_cfg.get("max_items"):
                suggestions.append(_suggestion(
                    "sitemap_max_items", "warning",
                    "Set sitemap.max_items deliberately (1..200).",
                    field="sitemap.max_items",
                ))
            if not parsed.get("throttle"):
                suggestions.append(_suggestion(
                    "sitemap_throttle", "warning",
                    "Add throttle (min_interval_seconds, max_concurrency: 1, max_requests_per_run) for sitemap multi-request sources.",
                    field="throttle",
                ))
        egress = parsed.get("egress")
        if egress and str(egress).lower() == "direct":
            suggestions.append(_suggestion(
                "direct_egress", "info",
                "Direct egress is explicit; confirm the operator requested it and never switch modes silently.",
                field="egress", docs="wraith://guide/egress",
            ))
    if errors:
        for error in errors[:10]:
            text = str(error)
            lower = text.lower()
            handled = True
            if "tex_comments" in text:
                suggestions.append(_suggestion(
                    "removed_transform", "error",
                    "Replace tex_comments with extract_lines options (see example).",
                    field="transform", example=EXAMPLES["tex_comments_transform"],
                ))
            elif "unknown transform" in lower:
                suggestions.append(_suggestion(
                    "unknown_transform", "error",
                    "Use one of the available transforms; for file line extraction use extract_lines with options.pattern.",
                    field="transform",
                ))
            elif "pattern" in lower and "extract_lines" in lower:
                suggestions.append(_suggestion(
                    "extract_lines_pattern", "error",
                    "extract_lines requires options.pattern; add group/ignore_* as needed.",
                    field="options.pattern", example=EXAMPLES["tex_comments_transform"],
                ))
            else:
                handled = False
            if not handled:
                suggestions.append(_suggestion(
                    "validation_error", "error", text, field="recipe", docs="wraith://guide/recipes",
                ))
    # De-duplicate by code/field.
    unique: List[Dict[str, Any]] = []
    seen = set()
    for item in suggestions:
        key = (item.get("code"), item.get("field"))
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)
    return {
        "normalized": parsed,
        "warnings": warnings,
        "suggestions": unique,
        "available_extractors": sorted(EXTRACTORS),
        "available_transforms": sorted(TRANSFORMS),
        "examples": {key: value for key, value in EXAMPLES.items() if key != "workflow"},
        "docs_resource": "wraith://guide/recipes",
    }


def _check_core_fields(fields: Any, prefix: str, suggestions: List[Dict[str, Any]]) -> None:
    if not isinstance(fields, dict) or not fields:
        return
    missing = [name for name in ("title", "content") if name not in fields]
    if missing:
        suggestions.append(_suggestion(
            "recipe_missing_fields", "warning",
            f"{prefix} does not map {', '.join(missing)}; add them when the source provides them so items, previews and exports are useful.",
            field=prefix,
        ))


def _check_extract_lines(config: Any, label: str, suggestions: List[Dict[str, Any]], raw_text: str) -> None:
    if not isinstance(config, dict):
        return
    for key in ("content",):
        spec = config.get(key)
        if isinstance(spec, dict):
            transforms = spec.get("transforms") or ([spec["transform"]] if spec.get("transform") else [])
            options = spec.get("options") if isinstance(spec.get("options"), dict) else {}
            if "extract_lines" in transforms and "pattern" not in options:
                suggestions.append(_suggestion(
                    "extract_lines_pattern", "error",
                    f"{label}.{key} uses extract_lines without options.pattern.",
                    field=f"{label}.{key}.options.pattern", example=EXAMPLES["tex_comments_transform"],
                ))
    fields = config.get("fields")
    if isinstance(fields, dict):
        for name, spec in fields.items():
            if not isinstance(spec, dict):
                continue
            transforms = spec.get("transforms") or ([spec["transform"]] if spec.get("transform") else [])
            options = spec.get("options") if isinstance(spec.get("options"), dict) else {}
            if "extract_lines" in transforms and "pattern" not in options:
                suggestions.append(_suggestion(
                    "extract_lines_pattern", "error",
                    f"{label}.fields.{name} uses extract_lines without options.pattern.",
                    field=f"{label}.fields.{name}.options.pattern", example=EXAMPLES["tex_comments_transform"],
                ))


def workflow_coaching(workflow: str, errors: Optional[List[str]] = None) -> Dict[str, Any]:
    parsed: Any = None
    try:
        parsed = yaml.safe_load(workflow) if isinstance(workflow, str) and workflow.strip() else None
    except Exception:
        parsed = None
    suggestions: List[Dict[str, Any]] = []
    warnings: List[str] = []
    if isinstance(parsed, dict):
        raw_steps = parsed.get("steps") if isinstance(parsed.get("steps"), list) else []
        types: List[str] = []
        for step in raw_steps:
            if isinstance(step, dict):
                types.append(str(step.get("type") or "").strip())
                if isinstance(step.get("then"), list):
                    types.extend(str(s.get("type") or "") for s in step["then"] if isinstance(s, dict))
                if isinstance(step.get("else"), list):
                    types.extend(str(s.get("type") or "") for s in step["else"] if isinstance(s, dict))
        if "filter" not in types:
            warnings.append("Workflow has no filter step.")
            suggestions.append(_suggestion(
                "workflow_filter", "warning",
                "Start with a filter step to drop empty title/content rows.",
                field="steps", docs="wraith://guide/workflows",
            ))
        if "dedupe" not in types:
            suggestions.append(_suggestion(
                "workflow_dedupe", "warning",
                "Add a dedupe step (for example by [url, title]) to prevent duplicate results.",
                field="steps", docs="wraith://guide/workflows",
            ))
        if "limit" not in types:
            suggestions.append(_suggestion(
                "workflow_limit", "warning",
                "Add a bounded limit step (prefer a Jinja inputs.max_items).",
                field="steps", docs="wraith://guide/workflows",
            ))
        if "python" in types:
            suggestions.append(_suggestion(
                "workflow_python_sandbox", "info",
                "Python steps are sandboxed (no imports/file/network/dunder); prefer built-in steps when sufficient.",
                field="steps", docs="wraith://guide/workflows",
            ))
        if "ai" in types:
            suggestions.append(_suggestion(
                "workflow_ai_not_supported", "error",
                "Wraith workflows are collection-only; type: ai is rejected. Enrich downstream.",
                field="steps", docs="wraith://guide/workflows",
            ))
        raw_inputs = parsed.get("inputs")
        if isinstance(raw_inputs, dict):
            for key, value in raw_inputs.items():
                if isinstance(value, int) and key == "max_items" and value > 500:
                    suggestions.append(_suggestion(
                        "workflow_limit_high", "warning",
                        "Limit values above 500 are clamped; use a smaller cap.",
                        field=f"inputs.{key}", docs="wraith://guide/workflows",
                    ))
    else:
        warnings.append("Workflow could not be parsed as a YAML mapping.")
    if isinstance(parsed, dict):
        for error in (errors or [])[:10]:
            text = str(error)
            lower = text.lower()
            if "ai" in lower and "not supported" in lower or "type: ai" in lower or "'ai'" in lower:
                suggestions.append(_suggestion(
                    "workflow_ai_not_supported", "error",
                    "Wraith workflows are collection-only; remove the AI step and enrich downstream.",
                    field="steps", docs="wraith://guide/workflows",
                ))
            else:
                suggestions.append(_suggestion(
                    "workflow_validation_error", "error", text,
                    field="workflow", docs="wraith://guide/workflows",
                ))
    return {
        "normalized_workflow": parsed,
        "warnings": warnings,
        "suggestions": suggestions,
        "available_step_types": list(WORKFLOW_STEP_TYPES),
        "examples": {"workflow": EXAMPLES["workflow"]},
        "docs_resource": "wraith://guide/workflows",
    }
