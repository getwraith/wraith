#!/usr/bin/env python3
"""Smoke-test the running new Docker stack through the Next.js proxy."""

import os
import sys
from pathlib import Path

import requests


def password() -> str:
    value = os.getenv("WRAITH_ADMIN_PASSWORD") or os.getenv("ADMIN_PASSWORD")
    if value:
        return value
    env_file = Path(__file__).resolve().parent.parent / ".env"
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            if line.startswith("ADMIN_PASSWORD="):
                return line.split("=", 1)[1]
    raise SystemExit("ADMIN_PASSWORD not set")


def check(name, condition, detail=""):
    status = "ok" if condition else "FAIL"
    print(f"[{status}] {name}{(' — ' + detail) if detail else ''}")
    if not condition:
        raise SystemExit(1)


def main() -> int:
    base = os.getenv("WRAITH_WEB_URL", "http://127.0.0.1:3000").rstrip("/")
    session = requests.Session()
    login = session.post(f"{base}/api/v1/auth/login", json={"username": os.getenv("ADMIN_USERNAME", "admin"), "password": password()}, timeout=20)
    check("login", login.status_code == 200, f"HTTP {login.status_code}")
    csrf = login.json()["csrf"]
    headers = {"X-CSRF-Token": csrf}

    health = session.get(f"{base}/api/v1/health", timeout=10)
    check("api health", health.status_code == 200 and health.json().get("ok") is True)
    sources = session.get(f"{base}/api/v1/sources", timeout=10)
    check("sources api", sources.status_code == 200, f"{len(sources.json().get('sources', []))} sources")
    jobs = session.get(f"{base}/api/v1/jobs", timeout=10)
    check("jobs api", jobs.status_code == 200, f"{len(jobs.json().get('jobs', []))} jobs")
    export = session.get(f"{base}/api/v1/items/export?format=csv&limit=5", timeout=20)
    check("items export", export.status_code == 200 and "text/csv" in export.headers.get("content-type", ""), f"{len(export.text.splitlines()) - 1} rows")
    queue = session.get(f"{base}/api/v1/queue/stats", timeout=10)
    check("queue stats", queue.status_code == 200 and "outbox" in queue.json(), str(queue.json().get("river")))
    mcp = session.get(f"{base}/api/mcp/status", timeout=10)
    mcp_body = mcp.json() if mcp.status_code == 200 else {}
    check(
        "remote mcp",
        mcp.status_code == 200 and bool(mcp_body.get("reachable")),
        f"auth={mcp_body.get('authMode', 'account-token')} transport={mcp_body.get('transport')}",
    )

    fetch = session.post(f"{base}/api/v1/pages/fetch", headers=headers, json={"url": "https://example.com", "max_chars": 500}, timeout=60)
    check("anonymous fetch", fetch.status_code == 200 and fetch.json().get("status_code") == 200, fetch.json().get("final_url", ""))
    render = session.post(f"{base}/api/v1/pages/render", headers=headers, json={"url": "https://example.com", "max_chars": 500, "include_html": False}, timeout=120)
    check("playwright render", render.status_code == 200 and render.json().get("title"), f"route={render.json().get('route')}")
    docs_url = os.getenv("WRAITH_DOCS_URL", "http://127.0.0.1:3001").rstrip("/")
    docs = requests.get(f"{docs_url}/docs/", timeout=10)
    check("docs site", docs.status_code == 200 and "Wraith" in docs.text)
    print("smoke complete")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
