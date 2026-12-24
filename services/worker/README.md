# Worker library

Python scraping, extraction, workflow execution and delivery code used by the API
service (there is no separate worker container). It owns:

- recipe validation and HTML/JSON/sitemap engines,
- stealth browser engine (Patchright), consent dismissal and page inspection,
- executor/persistence for source samples and job runs,
- per-source egress resolution and channel delivery formatting.

Tests: `services/worker/tests/` (run from repo root with
`.venv/bin/python -m pytest -q`). Browser-page tools depend on the API image's
Chromium install (`INSTALL_BROWSER=1`).
