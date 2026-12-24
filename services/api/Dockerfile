FROM python:3.11-slim AS base

ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates tini \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt /app/requirements.txt
RUN pip install -r /app/requirements.txt

# Browser/runtime dependencies are installed before source copies so code changes
# do not invalidate the large Chromium layer.
FROM base AS browser
ARG INSTALL_BROWSER=1
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl fonts-liberation fonts-unifont \
    libnss3 libnspr4 libatk1.0-0 libatk-bridge2.0-0 libcups2 libdrm2 \
    libxkbcommon0 libxcomposite1 libxdamage1 libxfixes3 libxrandr2 \
    libgbm1 libpango-1.0-0 libcairo2 libasound2 libx11-6 libxext6 \
    libxcb1 libglib2.0-0 libdbus-1-3 libexpat1 libxrender1 libxi6 \
    && rm -rf /var/lib/apt/lists/*
RUN if [ "$INSTALL_BROWSER" = "1" ]; then patchright install chromium && chmod -R 755 /ms-playwright; fi

FROM browser AS api
COPY packages/core /app/packages/core
COPY services/api /app/services/api
COPY services/worker /app/services/worker
COPY services/mcp /app/services/mcp
RUN chmod +x /app/services/api/entrypoint.sh
ENV PYTHONPATH=/app/packages/core:/app/services/api:/app/services/worker:/app/services/mcp
WORKDIR /app/services/api
EXPOSE 8000
ENTRYPOINT ["/usr/bin/tini", "--", "/app/services/api/entrypoint.sh"]
