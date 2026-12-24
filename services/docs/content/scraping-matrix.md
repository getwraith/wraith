# Public scraping test matrix

`scripts/scrape_matrix.py` (fixtures in `scripts/scrape_targets.json`) exercises the real stack (anonymity egress, worker
engines, API persistence, workflow preview) against public test sites covering
different content types:

| Slug | Site | Type | Engine |
|---|---|---|---|
| `quotes-static` | quotes.toscrape.com | static HTML list | http |
| `quotes-js` | quotes.toscrape.com/js/ | client-rendered list | browser |
| `countries-table` | scrapethissite.com/pages/simple/ | static table | http |
| `hacker-news` | news.ycombinator.com | link feed | http |
| `json-posts` | jsonplaceholder.typicode.com/posts | JSON API | json |
| `ecommerce-static` | scrapingcourse.com/ecommerce/ | static product grid | http |
| `ecommerce-browser` | webscraper.io/test-sites/e-commerce/allinone | JS product grid | browser |
| `spa-web-table` | demoqa.com/webtables | React SPA table | browser |

Run it against the local stack:

```bash
.venv/bin/python scripts/scrape_matrix.py                 # verify + clean up
.venv/bin/python scripts/scrape_matrix.py --install       # keep Demo: sources/jobs and run them
.venv/bin/python scripts/scrape_matrix.py --only quotes-js
```

Each case validates the recipe, refreshes a sample, asserts a minimum item
count and expected extracted fields, and previews the standard workflow.

## Browser engine

- Uses **Patchright** (`patchright==1.64.4`, `patchright install chromium` in the
  api image) for stealth Chromium automation, with vanilla Playwright fallback
  for local development.
- With Patchright active no custom user agent/headers or automation-detection
  launch flags are injected.
- Page loads retry on transient network errors with a fresh Tor circuit.
- `settle_page()` waits for JavaScript content to fill in and rejects thin
  placeholder renders.
- `consent.py` dismisses common cookie/consent walls (OneTrust, Cookiebot,
  Didomi, Quantcast and generic accept buttons inside cookie/consent containers)
  before extraction.
- Extracted non-core recipe fields (author, price, tags, capital, population…)
  are stored on each item and shown in the Results view.
- For anonymity/proxy trade-offs and detection-layer guidance, see
  [`staying-undetectable.md`](staying-undetectable.md).
