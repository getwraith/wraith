# Workflows and jobs

A workflow is YAML with ordered steps. Conditions, field values and limits may use sandboxed Jinja expressions. The canonical source is text stored with a revision; the agent and the operator edit the same artifact.

```yaml
version: 1
inputs:
  max_items: 40
  required_word: cel

steps:
  - id: keep_relevant
    type: filter
    when: "{{ 'cel' in (item.title | lower) }}"

  - id: normalize
    type: set
    fields:
      title: "{{ item.title | trim }}"
      category: "{{ item.category | default('uncategorised') }}"

  - id: dedupe
    type: dedupe
    by: [url, title]

  - id: branch
    type: condition
    when: "{{ 'update' in (item.title | lower) }}"
    then:
      - id: enrich
        type: ai
        instruction: "Summarise and score this item."
    else:
      - id: drop_short
        type: filter
        when: "{{ item.content | length >= 120 }}"

  - id: newest
    type: sort
    by: published
    order: desc

  - id: cap
    type: limit
    max: "{{ inputs.max_items }}"

  - id: cleanup
    type: python
    code: |
      def transform(item, ctx):
          item["title"] = " ".join(item["title"].split())
          return item
```

## Items

```json
{
  "title": "Title",
  "url": "https://…",
  "content": "Readable text",
  "published": "2026-01-01",
  "source": "Source name",
  "fields": {"price": "€19.95", "location": "Amsterdam"}
}
```

## Expressions

- Jinja sandbox with allowlisted global functions and filters.
- Strings render to strings; `when` and numeric fields coerce `true/false` and numbers.
- No imports, file access, network, dunder access or arbitrary object methods.
- Limits: max template length, max output size, max render time, max steps, max items.
- Errors reference step id and line/column where possible.

Filters (initial): `lower`, `upper`, `trim`, `replace`, `default`, `length`, `join`, `split`, `int`, `float`, `string`, `contains`, `startswith`, `endswith`, `regex_search`, `regex_replace`, `date`, `urljoin`.

## Steps

| Type | Fields | Behaviour |
|---|---|---|
| `filter` | `when` | Keep item when expression is true. |
| `set` | `fields` map | Render each value; keys in core fields are replaced, others go into `fields`. |
| `dedupe` | `by` list | Keep first item per key tuple. |
| `sort` | `by`, `order` | Stable sort by core field or `fields.*`. Numeric values and numeric strings sort numerically; missing values and other strings sort lexicographically. |
| `limit` | `max` | Keep first N. |
| `condition` | `when`, `then`, `else` | Run nested steps; branches merge after. |
| `ai` | `instruction`, `model`, `keep_unrelated` | Optional LLM enrichment; no key → warning, items pass through. |
| `python` | `code` | Sandboxed `transform(item, ctx)`; return item or `None`. |

## Preview contract

For each step: input count, output count, duration, warnings, representative samples. Conditions expose `yes`/`no` counts plus nested results. Final items and a delivery payload preview are included. Previews run on a cached source sample and report `sample_freshness` (`sample_id`, `created_at`, `item_count`, `previewed_count`, `truncated`) per source. Sample snapshots preserve full item content so preview rules see the same text as live runs; if `sample_limit` omits sampled items, the preview returns a warning. Refresh is explicit.

## Runs and selected results

- Job runs persist workflow-selected results (`selected_items`, up to 1,000 per run) alongside step stats, warnings and per-source outcomes.
- The job page header shows a stacked results timeline graph (x-axis time, y-axis results per day, split into new and existing results); the **Results** section groups items by job and links to a per-job interactive results table.
- `get_run` and the job detail endpoint return them with full field values; `/api/v1/runs/{id}/results/export?format=csv|json` exports one run's selected results.
- Manual job runs (`POST /api/v1/jobs/{id}/run` with `reprocess_existing=true`, the default) and retries evaluate all current items for the job, including already-stored ones. Scheduled runs remain incremental and evaluate only newly stored items, avoiding duplicate daily deliveries. Set `reprocess_existing=false` to force an incremental manual run.
- Operators can retry a run (`POST /api/v1/runs/{id}/retry`) or cancel a running/queued run (`POST /api/v1/runs/{id}/cancel`); the job page auto-refreshes while a run is active and lets you inspect earlier runs.
- Duplicate idempotency keys are race-safe and return the existing run.
