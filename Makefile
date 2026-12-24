.PHONY: test test-backend test-orchestrator test-web test-cli test-docs smoke matrix up down reset mcp

test: test-backend test-orchestrator test-web test-cli test-docs

test-backend:
	.venv/bin/python -m pytest -q

test-orchestrator:
	docker compose --env-file .env -f compose.yaml build orchestrator

test-web:
	cd services/web && npm run build

test-cli:
	node --test services/cli/test/*.test.mjs

test-docs:
	cd services/docs/site && npm run build

smoke:
	.venv/bin/python scripts/smoke_new_stack.py

matrix:
	.venv/bin/python scripts/scrape_matrix.py

up:
	docker compose --env-file .env -f compose.yaml up -d --build

down:
	docker compose --env-file .env -f compose.yaml down

reset:
	scripts/reset-new-stack.sh

mcp:
	scripts/wraith-mcp.sh
