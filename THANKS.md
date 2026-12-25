# Thank you, open source

Wraith stands on the shoulders of these open-source projects and the people who
maintain them. Thank you!

**Runtime & infrastructure** — [PostgreSQL](https://www.postgresql.org/) · [Tor](https://www.torproject.org/) · [nginx](https://nginx.org/) · [Caddy](https://caddyserver.com/) · [Supervisor](https://supervisord.org/) · [tini](https://github.com/krallin/tini) · [Alpine Linux](https://alpinelinux.org/) · [Debian](https://www.debian.org/) · [Python](https://www.python.org/) · [Node.js](https://nodejs.org/) · [Go](https://go.dev/)

**Backend & worker** — [FastAPI](https://fastapi.tiangolo.com/) · [Uvicorn](https://www.uvicorn.org/) · [Pydantic](https://docs.pydantic.dev/) · [SQLAlchemy](https://www.sqlalchemy.org/) · [psycopg](https://www.psycopg.org/) / [psycopg-pool](https://www.psycopg.org/psycopg3/docs/advanced/pool.html) · [Alembic](https://alembic.sqlalchemy.org/) · [itsdangerous](https://itsdangerous.palletsprojects.com/) · [cryptography](https://cryptography.io/) · [Requests](https://requests.readthedocs.io/) · [PySocks](https://github.com/Anorov/PySocks) · [HTTPX](https://www.python-httpx.org/) · [Jinja](https://jinja.palletsprojects.com/) · [PyYAML](https://pyyaml.org/) · [Beautiful Soup](https://www.crummy.com/software/BeautifulSoup/) · [lxml](https://lxml.de/) · [defusedxml](https://github.com/tiran/defusedxml) · [python-multipart](https://github.com/Kludex/python-multipart) · [Patchright](https://github.com/Kaliiiiiiiiii-Vinyzu/patchright-python) / [Playwright](https://playwright.dev/python/) / [Chromium](https://www.chromium.org/) · [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk)

**Web app** — [Next.js](https://nextjs.org/) · [React](https://react.dev/) · [TypeScript](https://www.typescriptlang.org/) · [CodeMirror](https://codemirror.net/) ([@uiw/react-codemirror](https://github.com/uiwjs/react-codemirror), [@codemirror](https://github.com/codemirror), [Lezer](https://lezer.codemirror.net/)) · [Lucide](https://lucide.dev/) · [Recharts](https://recharts.org/) · [react-markdown](https://github.com/remarkjs/react-markdown) · [remark-gfm](https://github.com/remarkjs/remark-gfm) · [Assistant UI](https://github.com/assistant-ui/assistant-ui)

**Docs** — [Docusaurus](https://docusaurus.io/) · [MDX](https://mdxjs.com/) · [Mermaid](https://mermaid.js.org/) · [@mermaid-js/layout-elk](https://www.npmjs.com/package/@mermaid-js/layout-elk) · [Prism React Renderer](https://github.com/FormidableLabs/prism-react-renderer)

**Orchestrator** — [River](https://riverqueue.com/) · [pgx](https://github.com/jackc/pgx) · [tidwall/gjson](https://github.com/tidwall/gjson) / [sjson](https://github.com/tidwall/sjson) · [golang.org/x/sync](https://pkg.go.dev/golang.org/x/sync) · [golang.org/x/text](https://pkg.go.dev/golang.org/x/text)

**Testing** — [pytest](https://pytest.org/) · [pytest-asyncio](https://github.com/pytest-dev/pytest-asyncio) · [pytest-cov](https://github.com/pytest-dev/pytest-cov) · [pytest-mock](https://github.com/pytest-dev/pytest-mock) · [Node.js test runner](https://nodejs.org/api/test.html)

The CLI is intentionally zero-dependency and uses only Node.js built-ins.
Transitive dependencies are pinned in `requirements.txt`, `services/web/package-lock.json`,
`docs/site/package-lock.json` (in `getwraith/wraith-website`) and `services/orchestrator/go.sum`.
