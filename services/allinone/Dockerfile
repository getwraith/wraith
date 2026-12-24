FROM python:3.11-slim AS base

ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates tini curl \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt /app/requirements.txt
RUN pip install -r /app/requirements.txt

FROM base AS browser
ARG INSTALL_BROWSER=1
RUN apt-get update && apt-get install -y --no-install-recommends \
    fonts-liberation fonts-unifont \
    libnss3 libnspr4 libatk1.0-0 libatk-bridge2.0-0 libcups2 libdrm2 \
    libxkbcommon0 libxcomposite1 libxdamage1 libxfixes3 libxrandr2 \
    libgbm1 libpango-1.0-0 libcairo2 libasound2 libx11-6 libxext6 \
    libxcb1 libglib2.0-0 libdbus-1-3 libexpat1 libxrender1 libxi6 \
    && rm -rf /var/lib/apt/lists/*
RUN if [ "$INSTALL_BROWSER" = "1" ]; then patchright install chromium && chmod -R 755 /ms-playwright; fi

FROM base AS node-base
RUN apt-get update && apt-get install -y --no-install-recommends nodejs npm \
    && rm -rf /var/lib/apt/lists/*

FROM node-base AS web-build
WORKDIR /web
COPY services/web/package.json services/web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY services/web/ ./
ARG WRAITH_API_INTERNAL_URL=http://127.0.0.1:8000
ARG WRAITH_DOCS_PUBLIC_URL=
ENV WRAITH_API_INTERNAL_URL=$WRAITH_API_INTERNAL_URL WRAITH_DOCS_PUBLIC_URL=$WRAITH_DOCS_PUBLIC_URL
RUN npm run build

FROM node-base AS docs-build
WORKDIR /app/site
COPY services/docs/site/package*.json ./
RUN npm ci --no-audit --no-fund
COPY services/docs/content /app/content
COPY services/docs/site/ ./
RUN npm run build

FROM alpine:3.20 AS orchestrator-build
ARG GO_VERSION=1.26.6
ARG TARGETARCH=amd64
RUN apk add --no-cache ca-certificates curl tar
RUN curl -fsSL "https://go.dev/dl/go${GO_VERSION}.linux-${TARGETARCH}.tar.gz" -o /tmp/go.tgz \
    && tar -C /usr/local -xzf /tmp/go.tgz && rm /tmp/go.tgz
ENV PATH=/usr/local/go/bin:$PATH
WORKDIR /src
COPY services/orchestrator/go.mod services/orchestrator/go.sum ./
RUN GOPROXY=https://proxy.golang.org,direct go mod download
COPY services/orchestrator/ ./
RUN CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o /out/orchestrator .

# One-click / all-in-one Wraith: web, API, MCP, docs, scheduler, PostgreSQL, Tor
# and nginx in a single container. Data (database, Tor state, generated internal
# secrets) lives under /data; the first admin is created in /setup.
FROM browser AS runtime
RUN apt-get update && apt-get install -y --no-install-recommends \
    postgresql postgresql-client tor supervisor nginx nodejs openssl \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /app/web /app/docs /app/allinone /app/packages/core /app/services/api /app/services/worker /app/services/mcp /var/log/wraith /var/run/postgresql \
    && chown postgres:postgres /var/run/postgresql

COPY --from=orchestrator-build /out/orchestrator /usr/local/bin/orchestrator
COPY packages/core /app/packages/core
COPY services/api /app/services/api
COPY services/worker /app/services/worker
COPY services/mcp /app/services/mcp
COPY services/allinone /app/allinone
COPY --from=web-build /web/.next/standalone /app/web
COPY --from=web-build /web/.next/static /app/web/.next/static
COPY --from=web-build /web/public /app/web/public
COPY --from=docs-build /app/site/build /app/docs
COPY services/allinone/torrc /etc/wraith-torrc
RUN chmod +x /app/allinone/entrypoint.sh /app/allinone/bin/*.sh /app/services/api/entrypoint.sh \
    && ls /app/web/server.js /app/web/.next/static /app/docs/docs/index.html >/dev/null

ENV NODE_ENV=production \
    PYTHONPATH=/app/packages/core:/app/services/api:/app/services/worker:/app/services/mcp \
    WRAITH_DATA_DIR=/data \
    WRAITH_HTTP_PORT=8080 \
    WRAITH_API_INTERNAL_URL=http://127.0.0.1:8000 \
    WRAITH_MCP_INTERNAL_URL=http://127.0.0.1:8765

EXPOSE 8080
VOLUME ["/data"]
HEALTHCHECK --interval=15s --timeout=5s --start-period=60s --retries=20 \
    CMD curl -fsS http://127.0.0.1:${WRAITH_HTTP_PORT:-8080}/healthz || exit 1

ENTRYPOINT ["/usr/bin/tini", "--", "/app/allinone/entrypoint.sh"]
