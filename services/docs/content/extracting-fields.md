# Recipes and fields

You decide what an item looks like in two places:

1. **The source recipe** decides which selectors/paths are read and what each resulting key is called.
2. **The job workflow** can normalize, add or rename values before delivery/storage.

Nothing hard-codes a fixed schema beyond the four core fields. Every extra key is stored in the item's `fields` map and appears in the UI, API, CSV/JSON export, delivery payload and workflow templates under that exact name.

## Core vs custom fields

| Recipe key | Stored as | Behaviour |
|---|---|---|
| `title` | `item.title` | Optional; falls back to the item URL when omitted |
| `url` | `item.url` | Recommended; used for deduplication. If omitted, a fallback URL is generated per item |
| `content` | `item.content` | Main text/value; optional |
| `published` or `date` | `item.published` | Optional date string, truncated to 100 chars |
| any other key (e.g. `price_eur`, `location`, `author`) | `item.fields.<key>` | Preserved exactly as named by you |

A recipe may extract **only custom fields** — `title` and `content` are not required. In that case the item title falls back to the URL and the custom fields carry the useful data.

Use lowercase `snake_case` names without spaces or dots for custom fields. Avoid putting a dot in a field name: workflows address custom fields as `item.fields.<name>`, and `sort`/`dedupe` accept core names or `fields.<name>`. Do not name custom fields `fields` or `metadata`.

## HTML / browser recipe fields

In an HTML recipe (`http` or `browser` engine), `extract.fields` is a map from **your output field name** to a selector rule:

```yaml
extract:
  item: article.vacancy
  fields:
    title: h2
    url: h2 a@href
    content: p.summary
    location: span.location
    price_eur: span.salary@data-amount
    published: time@datetime
  max_items: 50
```

The keys `location`, `price_eur` etc. become the item's custom field names. The rule can be:

- `"selector"` — text content of the first match
- `"selector@attribute"` — read an attribute (`href`, `src`, `datetime`, `data-*`, …); `href`, `src` and `action` are absolutised against the page URL
- a list of selectors — first non-empty match wins (fallback)
- an object for full control:

```yaml
fields:
  headline:
    from: [h1, h2, span.title]
    transforms: [collapse_whitespace, unescape]
  price:
    from: ".price"
    regex: "([0-9]+[.,][0-9]{2})"
    group: 1
    transforms: [number]
    default: "0"
  link:
    from: "a"
    attribute: href
    transforms: [absolute_url]
```

Built-in transforms (applied in order after regex/default): `trim`, `collapse_whitespace`, `lower`, `upper`, `strip_html`, `absolute_url`, `unescape`, `date`, `number`. `number` keeps decimal places (for example `468.0` stays `468.0`), strips currency symbols and normalises comma/dot thousands separators (`1,336,718,015` → `1336718015`, `468,0` → `468.0`). Workflow `sort` treats numeric values and numeric strings numerically.

- `regex`/`group` extract a capture group from the raw value. If the pattern does not match, the value becomes empty (then `default` applies only before regex).
- Empty selector matches become empty fields and are omitted from `fields`; they are not stored as empty strings.
- Extra fields never affect which elements match; they only shape each matched item.

## JSON API fields

For the `json` engine, `json.fields` maps **your output field name** to a dotted path in the response object (with `{path}` interpolation):

```yaml
json:
  url: /posts
  items: ""
  fields:
    title: title
    content: body
    url: /posts/{id}
    author_id: userId
    score: metrics.score
  max_items: 50
```

All extra keys (`author_id`, `score`) land in `item.fields` under those names. `url` is resolved relative to the recipe URL.

## Renaming and reshaping in a workflow

If you want to standardize outputs across different sources, use a workflow step after extraction. With the `set` step, core keys update core fields and other keys are written or overwritten in `fields`:

```yaml
version: 1
steps:
  - id: rename_fields
    type: set
    fields:
      headline: "{{ item.title }}"
      price_eur: "{{ item.fields.price | default('0') | trim }}"
      city: "{{ item.fields.location | default('') | title }}"
```

To fully control the output shape with logic, use the sandboxed `python` step. `transform(item, ctx)` receives a dict with `title`, `url`, `content`, `published`, `source`, `fields` and returns the item (or `None` to drop it):

```yaml
  - id: shape
    type: python
    code: |
      def transform(item, ctx):
          fields = item.get("fields") or {}
          return {
              "title": item.get("title") or item.get("url"),
              "url": item.get("url"),
              "content": item.get("content", ""),
              "fields": {
                  "product": fields.get("headline", ""),
                  "price_eur": fields.get("price", ""),
              },
          }
```

A `python` step can remove unwanted fields, rename keys, compute derived values or drop items. Workflows are sandboxed: no imports, file or network access.

## Checking and exporting the output

- **Sample table:** open a source and click **Refresh sample**. The Sample output table builds its columns from your custom field names, so you can confirm the shape before creating a job. A source sample snapshot keeps up to 50 extracted items for previews; HTML/browser recipes extract up to 200 items per page (`json`/`sitemap` up to 500). For complete datasets, inspect a job run's stored results or use pagination in the recipe.
- **Results page:** items are grouped by **job** (with a separate **Source samples** group); field chips show the names and values present. Open a job result to get an interactive table with search, source filtering, sortable field columns, pagination and expandable row details.
- **Exports:** on **Results** and its job detail table use **Export CSV** or **Export JSON** (current search/source/job filter applied). CSV has fixed columns for core fields and a `fields` JSON column; JSON contains the same keys per item. Runs can be exported from the **Runs** tab, and on a job page each selected run can be exported as CSV/JSON via `/api/v1/runs/{id}/results/export` or the MCP `export_job_results` tool.
- **MCP agents:** `list_items`, `get_run` and `list_job_results` return full stored titles, content and field values; `analyze_page` suggests selectors and a draft recipe with field names you can rename before creating the source. `probe_recipe` tests a draft against a URL without creating a source.

## Naming guidelines

- Prefer clear, unit-qualified names: `price_eur`, `published_at`, `author_name`, `location_city`.
- Keep names stable across recipe revisions; workflows and consumers refer to them by exact string.
- Use core fields for the four canonical values and custom fields for everything else.
- If two sources use different names for the same concept, normalize them in the job workflow so delivery payloads are consistent.
