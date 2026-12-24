# Docs service

Documentation lives in two deliberately separate folders:

- `content/` — Markdown guides (the single source for user/agent docs).
- `site/` — Docusaurus configuration, theme assets and static files.

The Docker image builds the Docusaurus site from both folders and serves it with
nginx. Contributor-only guides (`coding-practices.md`, `staying-undetectable.md`,
`scraping-matrix.md`) stay in `content/` for repository readers but are excluded
from the public docs site config.

```bash
cd services/docs/site && npm install && npm run build
docker compose --env-file .env build docs
```

Compose serves the site at <http://localhost:3001/docs/>.
