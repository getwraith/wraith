FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates tini \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt /app/requirements.txt
RUN pip install -r /app/requirements.txt
COPY packages/core /app/packages/core
COPY services/mcp /app/services/mcp
ENV PYTHONPATH=/app/packages/core:/app/services/mcp
WORKDIR /app/services/mcp

EXPOSE 8765
ENTRYPOINT ["/usr/bin/tini", "--", "python", "-m", "wraith_mcp.remote"]
