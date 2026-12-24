"""Wraith MCP server (official Python SDK, stdio).

Run locally with the same environment as the API:

    docker compose exec -T api python -m wraith_mcp.server

or mount it in a local MCP client with:
    docker compose exec -T api python -m wraith_mcp.server
"""

from __future__ import annotations

from contextvars import ContextVar

import asyncio
import functools
import json
import os
import time
from typing import Any, Dict, List, Optional

from mcp.server.mcpserver import MCPServer

from wraith_core.api_client import WraithAPI
from wraith_mcp.errors import clean_error, error_category

CURRENT_ACTOR: ContextVar[Dict[str, str] | None] = ContextVar("wraith_mcp_actor", default=None)


async def _actor_middleware(ctx, call_next):
    """Bind the verified remote MCP account identity to the tool call."""
    actor = None
    try:
        request = getattr(ctx, "request", None)
        headers = getattr(request, "headers", None) if request is not None else None
        if headers is not None:
            raw_user = headers.get("x-wraith-actor-user") or ""
            role = headers.get("x-wraith-actor-role") or ""
            if raw_user and role in ("viewer", "operator", "admin"):
                actor = {"user": raw_user.encode("latin-1").decode("utf-8", "replace"), "role": role}
                permissions = headers.get("x-wraith-actor-permissions")
                if permissions is not None:
                    actor["permissions"] = permissions
                user_id = headers.get("x-wraith-actor-user-id")
                if user_id and str(user_id).isdigit():
                    actor["user_id"] = str(user_id)
    except Exception:
        actor = None
    token = CURRENT_ACTOR.set(actor)
    try:
        return await call_next(ctx)
    finally:
        CURRENT_ACTOR.reset(token)


mcp = MCPServer(
    middleware=[_actor_middleware],
    name="wraith",
    version="0.0.1",
    instructions=(
        "Wraith collects public web data anonymously and is driven by external agents over MCP. "
        "Tool results pass through raw API data, including page text, HTML, item titles, content, field values and samples. "
        "Canonical flow: wraith_overview -> fetch_page or browser_render -> analyze_page -> inspect_dom / probe_recipe -> "
        "validate_recipe -> choose egress -> create_source -> refresh_sample -> validate_workflow -> preview_workflow -> create_job -> "
        "run_job (optionally wait) -> wait_for_run/get_run/list_job_results -> list_items. Before creating each source, confirm the "
        "operator's access mode for that source (Tor, proxy pool, or direct) unless they already stated it in their request; never "
        "assume Tor or switch modes silently, and pass egress_mode explicitly. Use browser_render for JavaScript-heavy pages and invalidate samples after "
        "recipe edits. Delete sources/jobs only when the operator explicitly asks. In replies use product terms only "
        "(sources, jobs, runs, items, channels, delivery, samples, workflows); never mention internal infrastructure, "
        "environment variables, queue engines, transport routes or tool names."
    ),
)


def _api() -> WraithAPI:
    actor = CURRENT_ACTOR.get()
    headers: Dict[str, str] = {}
    if actor:
        headers = {
            "X-Wraith-Actor-User": actor["user"].encode("utf-8").decode("latin-1"),
            "X-Wraith-Actor-Role": actor["role"],
        }
        if "permissions" in actor:
            headers["X-Wraith-Actor-Permissions"] = actor["permissions"]
        if "user_id" in actor:
            headers["X-Wraith-Actor-User-Id"] = actor["user_id"]
    return WraithAPI(
        os.getenv("WRAITH_API_INTERNAL_URL", "http://api:8000"),
        os.getenv("WRAITH_INTERNAL_TOKEN", ""),
        headers=headers,
    )


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str, indent=2)


def _safe_tool(fn):
    """Register a tool that turns failures into sanitized JSON errors."""

    @functools.wraps(fn)
    def wrapped(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Exception as exc:
            return _json({"ok": False, "error": clean_error(exc), "error_type": error_category(exc)})

    return mcp.tool()(wrapped)


def _delivery_counts(api) -> Dict[str, int]:
    queue = api.get("/api/v1/queue/stats") or {}
    outbox = queue.get("outbox") or {}
    return {
        "pending": int(outbox.get("pending", 0) or 0),
        "sent": int(outbox.get("published", 0) or 0),
    }


@_safe_tool
def wraith_overview() -> str:
    """Return counts of sources, jobs and pending/sent delivery. Call this first."""
    api = _api()
    return _json({
        "sources": len(api.get("/api/v1/sources").get("sources", [])),
        "jobs": len(api.get("/api/v1/jobs").get("jobs", [])),
        "delivery": _delivery_counts(api),
        "hint": "Inspect sources/jobs, fetch a page, analyze it, build and preview a workflow, then create and run a job.",
    })


@_safe_tool
def list_sources() -> str:
    """List configured scraping sources with recipes, engines, schedules and status."""
    return _json(_api().get("/api/v1/sources"))


@_safe_tool
def get_source(source_id: int) -> str:
    """Return one source with revisions and its latest cached sample."""
    return _json(_api().get(f"/api/v1/sources/{source_id}"))


@_safe_tool
def fetch_page(url: str, include_html: bool = False, max_chars: int = 8000, egress_mode: str = "tor") -> str:
    """Fetch a page anonymously. Returns the API payload including text, DOM outline, links and optional HTML."""
    return _json(_api().post("/api/v1/pages/fetch", {"url": url, "include_html": include_html, "max_chars": max_chars, "egress_mode": egress_mode}))


@_safe_tool
def browser_render(url: str, wait_ms: int = 1500, include_html: bool = True, max_chars: int = 8000, egress_mode: str = "tor") -> str:
    """Render a JavaScript-heavy page anonymously in a stealth browser."""
    return _json(_api().post("/api/v1/pages/render", {"url": url, "wait_ms": wait_ms, "include_html": include_html, "max_chars": max_chars, "egress_mode": egress_mode}))


@_safe_tool
def analyze_page(url: str, egress_mode: str = "tor") -> str:
    """Analyze a URL anonymously and return candidate selectors, field names, notes, draft recipe and analysis details."""
    return _json(_api().post("/api/v1/pages/analyze", {"url": url, "egress_mode": egress_mode}))


@_safe_tool
def probe_recipe(url: str, recipe: str, engine: str = "http", egress_mode: str = "tor") -> str:
    """Run a recipe against a URL without creating a source; returns count, warnings, route and sample items."""
    return _json(_api().post("/api/v1/recipes/probe", {"url": url, "recipe": recipe, "engine": engine, "egress_mode": egress_mode}))


@_safe_tool
def inspect_dom(url: str, selector: str, render: bool = False, wait_ms: int = 1500, egress_mode: str = "tor") -> str:
    """Inspect matching DOM elements for a selector (tag, classes, id, text, HTML) without mutating anything."""
    return _json(_api().post("/api/v1/pages/inspect", {"url": url, "selector": selector, "render": render, "wait_ms": wait_ms, "egress_mode": egress_mode}))


@_safe_tool
def validate_recipe(recipe: str) -> str:
    """Validate a source recipe in YAML or JSON."""
    return _json(_api().post("/api/v1/recipes/validate", {"recipe": recipe}))


@_safe_tool
def create_source(name: str, base_url: str, recipe: str, engine: str = "http", egress_mode: Optional[str] = None, proxy_selector: str = "", interval_minutes: int = 0, enabled: bool = True) -> str:
    """Create a source after validating its recipe. Before calling, ask the operator which access mode to use for this source (tor, proxies or direct) unless their request already specified it; pass egress_mode explicitly. For proxies, proxy_selector optionally filters by provider, tag, country, ASN or proxy name."""
    if not egress_mode or not str(egress_mode).strip():
        return _json({
            "ok": False,
            "error": "Ask the operator which access mode this source should use: Tor, proxy pool, or direct. Then pass egress_mode explicitly.",
            "error_type": "validation_error",
        })
    mode = str(egress_mode).strip().lower()
    if mode not in ("tor", "proxies", "direct"):
        return _json({"ok": False, "error": "egress_mode must be tor, proxies or direct.", "error_type": "validation_error"})
    return _json(_api().post("/api/v1/sources", {
        "name": name, "base_url": base_url, "recipe": recipe,
        "engine": engine, "egress_mode": mode, "proxy_selector": proxy_selector,
        "interval_minutes": interval_minutes, "enabled": enabled,
    }))


@_safe_tool
def update_source(source_id: int, name: Optional[str] = None, base_url: Optional[str] = None, recipe: Optional[str] = None, engine: Optional[str] = None, egress_mode: Optional[str] = None, proxy_selector: Optional[str] = None, interval_minutes: Optional[int] = None, enabled: Optional[bool] = None) -> str:
    """Update a source; omitted fields keep their values. A changed recipe creates a revision."""
    payload = {key: value for key, value in {
        "name": name, "base_url": base_url, "recipe": recipe, "engine": engine, "egress_mode": egress_mode,
        "proxy_selector": proxy_selector, "interval_minutes": interval_minutes, "enabled": enabled,
    }.items() if value is not None}
    return _json(_api().patch(f"/api/v1/sources/{source_id}", payload))


@_safe_tool
def refresh_sample(source_id: int) -> str:
    """Run a source once and store a cached sample for fast workflow previews."""
    return _json(_api().post(f"/api/v1/sources/{source_id}/sample/refresh"))


@_safe_tool
def validate_workflow(workflow: str) -> str:
    """Validate a WFL YAML+Jinja workflow."""
    return _json(_api().post("/api/v1/workflows/validate", {"workflow": workflow}))


@_safe_tool
def preview_workflow(workflow: str, source_ids: List[int], inputs: Optional[Dict[str, Any]] = None, sample_limit: int = 100) -> str:
    """Preview a workflow per step against cached source samples; full content is evaluated and truncated sample limits are reported as warnings."""
    return _json(_api().post("/api/v1/workflows/preview", {
        "workflow": workflow, "source_ids": source_ids,
        "inputs": inputs or {}, "sample_limit": sample_limit,
    }))


@_safe_tool
def list_jobs() -> str:
    """List jobs with sources, channels, revisions and the latest run."""
    return _json(_api().get("/api/v1/jobs"))


@_safe_tool
def get_job(job_id: int) -> str:
    """Return one job, its revisions and runs."""
    return _json(_api().get(f"/api/v1/jobs/{job_id}"))


@_safe_tool
def create_job(name: str, source_ids: List[int], workflow: str, description: str = "", channel_ids: Optional[List[int]] = None, dispatch_mode: str = "inherit", proxy_session: str = "rotate", interval_minutes: int = 0, enabled: bool = True) -> str:
    """Create a job from sources and a validated workflow. proxy_session is rotate (per request) or sticky (one proxy per job run)."""
    if proxy_session not in ("rotate", "sticky"):
        return _json({"ok": False, "error": "proxy_session must be rotate or sticky.", "error_type": "validation_error"})
    return _json(_api().post("/api/v1/jobs", {
        "name": name, "source_ids": source_ids, "workflow": workflow,
        "description": description, "channel_ids": channel_ids or [],
        "dispatch_mode": dispatch_mode, "proxy_session": proxy_session,
        "interval_minutes": interval_minutes, "enabled": enabled,
    }))


@_safe_tool
def update_job(job_id: int, name: Optional[str] = None, description: Optional[str] = None, source_ids: Optional[List[int]] = None, workflow: Optional[str] = None, channel_ids: Optional[List[int]] = None, dispatch_mode: Optional[str] = None, proxy_session: Optional[str] = None, interval_minutes: Optional[int] = None, enabled: Optional[bool] = None) -> str:
    """Update a job; omitted fields keep their values. A changed workflow creates a revision."""
    if proxy_session is not None and proxy_session not in ("rotate", "sticky"):
        return _json({"ok": False, "error": "proxy_session must be rotate or sticky.", "error_type": "validation_error"})
    payload = {key: value for key, value in {
        "name": name, "description": description, "source_ids": source_ids, "workflow": workflow,
        "channel_ids": channel_ids, "dispatch_mode": dispatch_mode, "proxy_session": proxy_session,
        "interval_minutes": interval_minutes, "enabled": enabled,
    }.items() if value is not None}
    return _json(_api().patch(f"/api/v1/jobs/{job_id}", payload))


@_safe_tool
def preview_job(job_id: int, workflow: str = "", inputs: Optional[Dict[str, Any]] = None) -> str:
    """Preview a job's workflow against its cached samples."""
    return _json(_api().post(f"/api/v1/jobs/{job_id}/preview", {"workflow": workflow, "inputs": inputs or {}}))


def _wait_for_run(api, run_id: int, timeout: int = 120) -> Dict[str, Any]:
    deadline = time.monotonic() + max(1, min(int(timeout or 120), 300))
    last = None
    while time.monotonic() < deadline:
        last = api.get(f"/api/v1/runs/{run_id}").get("run") or {}
        if last.get("status") in ("success", "partial", "error"):
            return last
        time.sleep(1.0)
    return last or {"id": run_id, "status": "timeout"}


@_safe_tool
def run_job(job_id: int, wait: bool = False, timeout: int = 120, reprocess_existing: bool = True, proxy_session: Optional[str] = None) -> str:
    """Start a manual job run. reprocess_existing=true evaluates all current job items including already-stored ones; false evaluates only newly stored items. proxy_session optionally overrides rotate/sticky for this run. With wait=true polls until it finishes (or timeout seconds)."""
    if proxy_session is not None and proxy_session not in ("rotate", "sticky"):
        return _json({"ok": False, "error": "proxy_session must be rotate or sticky.", "error_type": "validation_error"})
    api = _api()
    before = api.get("/api/v1/runs?job_id=%d&limit=1" % job_id).get("runs") or []
    previous_id = before[0].get("id") if before else None
    run_payload = {"reprocess_existing": bool(reprocess_existing)}
    if proxy_session:
        run_payload["proxy_session"] = proxy_session
    queued = api.post(f"/api/v1/jobs/{job_id}/run", run_payload)
    if not wait:
        return _json(queued)
    deadline = time.monotonic() + max(1, min(int(timeout or 120), 300))
    while time.monotonic() < deadline:
        runs = api.get(f"/api/v1/runs?job_id={job_id}&limit=1").get("runs") or []
        if runs and runs[0].get("id") != previous_id:
            run_id = runs[0].get("id")
            finished = _wait_for_run(api, run_id, max(1, int(deadline - time.monotonic())))
            return _json({"queued": queued, "run": finished})
        time.sleep(1.0)
    return _json({"queued": queued, "run": None, "status": "timeout"})


@_safe_tool
def wait_for_run(run_id: int, timeout: int = 120) -> str:
    """Poll a run until it is success, partial, error or the timeout expires."""
    return _json(_wait_for_run(_api(), run_id, timeout))


@_safe_tool
def list_job_results(job_id: int, limit: int = 50) -> str:
    """Return the latest run's selected results for a job."""
    job = _api().get(f"/api/v1/jobs/{job_id}").get("job") or {}
    items = job.get("latest_results") or []
    return _json({"job_id": job_id, "run_id": job.get("latest_run_id"), "count": len(items), "items": items[: max(1, min(int(limit), 500))]})


@_safe_tool
def export_job_results(job_id: int, format: str = "csv") -> str:
    """Export the latest run's selected results as csv or json text."""
    if format not in ("csv", "json"):
        return _json({"ok": False, "error": "format must be csv or json.", "error_type": "validation_error"})
    api = _api()
    job = api.get(f"/api/v1/jobs/{job_id}").get("job") or {}
    run_id = job.get("latest_run_id")
    if not run_id:
        return _json({"ok": False, "error": "This job has no completed run results yet.", "error_type": "not_found"})
    return _json({"job_id": job_id, "run_id": run_id, "format": format, "content": api.get_text(f"/api/v1/runs/{run_id}/results/export?format={format}")})


@_safe_tool
def list_runs(job_id: Optional[int] = None, source_id: Optional[int] = None, limit: int = 20) -> str:
    """List recent runs with status, counts, route, warnings and errors."""
    params = [f"limit={max(1, min(limit, 200))}"]
    if job_id is not None:
        params.append(f"job_id={job_id}")
    if source_id is not None:
        params.append(f"source_id={source_id}")
    return _json(_api().get("/api/v1/runs?" + "&".join(params)))


@_safe_tool
def get_run(run_id: int) -> str:
    """Return one run with per-source outcomes, workflow stats and selected results."""
    return _json(_api().get(f"/api/v1/runs/{run_id}"))


@_safe_tool
def list_items(job_id: Optional[int] = None, source_id: Optional[int] = None, limit: int = 50) -> str:
    """List generic stored items for a job or source."""
    params = [f"limit={max(1, min(limit, 500))}"]
    if job_id is not None:
        params.append(f"job_id={job_id}")
    if source_id is not None:
        params.append(f"source_id={source_id}")
    return _json(_api().get("/api/v1/items?" + "&".join(params)))


@_safe_tool
def list_channels() -> str:
    """List delivery channels with masked destination URLs, health and last test/delivery status."""
    return _json(_api().get("/api/v1/channels"))


@_safe_tool
def create_channel(name: str, url: str, type: str = "webhook", mode: str = "digest", enabled: bool = True) -> str:
    """Create a delivery channel (Slack, Discord or generic webhook). Generic webhooks return a signing secret once."""
    return _json(_api().post("/api/v1/channels", {"name": name, "url": url, "type": type, "mode": mode, "enabled": enabled}))


@_safe_tool
def update_channel(
    channel_id: int,
    name: Optional[str] = None,
    url: Optional[str] = None,
    type: Optional[str] = None,
    mode: Optional[str] = None,
    enabled: Optional[bool] = None,
) -> str:
    """Update a saved channel; omitted fields keep their values. A changed URL must be a valid HTTPS destination."""
    payload = {key: value for key, value in {
        "name": name, "url": url, "type": type, "mode": mode, "enabled": enabled,
    }.items() if value is not None}
    return _json(_api().patch(f"/api/v1/channels/{channel_id}", payload))


@_safe_tool
def test_channel(channel_id: int) -> str:
    """Send a one-off test message to a channel and report status, HTTP code, timing and error."""
    return _json(_api().post(f"/api/v1/channels/{channel_id}/test", {}))


@_safe_tool
def rotate_channel_secret(channel_id: int) -> str:
    """Rotate the signing secret for a generic webhook channel and return the new secret once."""
    return _json(_api().post(f"/api/v1/channels/{channel_id}/rotate-secret", {}))


@_safe_tool
def delete_channel(channel_id: int) -> str:
    """Delete a delivery channel. Only call when the operator explicitly asks."""
    return _json(_api().delete(f"/api/v1/channels/{channel_id}"))


@_safe_tool
def list_deliveries(limit: int = 50, channel_id: Optional[int] = None, job_id: Optional[int] = None) -> str:
    """List recent delivery attempts with channel/job names, HTTP status, attempts, bytes, duration and errors."""
    params = [f"limit={max(1, min(limit, 200))}"]
    if channel_id is not None:
        params.append(f"channel_id={channel_id}")
    if job_id is not None:
        params.append(f"job_id={job_id}")
    return _json(_api().get("/api/v1/deliveries?" + "&".join(params)))


@_safe_tool
def retry_delivery(delivery_id: int) -> str:
    """Requeue a failed or skipped job delivery."""
    return _json(_api().post(f"/api/v1/deliveries/{delivery_id}/retry", {}))


@_safe_tool
def queue_status() -> str:
    """Return pending and sent delivery counts."""
    return _json(_delivery_counts(_api()))


@_safe_tool
def delete_source(source_id: int) -> str:
    """Delete a source and its items. Only call when the operator explicitly asks."""
    return _json(_api().delete(f"/api/v1/sources/{source_id}"))


@_safe_tool
def delete_job(job_id: int) -> str:
    """Delete a job and its run history. Only call when the operator explicitly asks."""
    return _json(_api().delete(f"/api/v1/jobs/{job_id}"))


def main() -> None:
    asyncio.run(mcp.run_stdio_async())


if __name__ == "__main__":
    main()
