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
import uuid
from typing import Any, Dict, List, NoReturn, Optional
from urllib.parse import quote

import httpx
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations

from wraith_core.api_client import WraithAPI
from wraith_core.errors import public_error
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
                workspace = headers.get("x-wraith-workspace") or headers.get("x-wraith-workspace-id")
                if workspace:
                    actor["workspace"] = workspace.strip()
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


def _api(workspace: Optional[str] = None) -> WraithAPI:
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
        selected = str(workspace).strip() if workspace is not None and str(workspace).strip() else actor.get("workspace")
        if selected:
            headers["X-Wraith-Workspace"] = selected
    return WraithAPI(
        os.getenv("WRAITH_API_INTERNAL_URL", "http://api:8000"),
        os.getenv("WRAITH_INTERNAL_TOKEN", ""),
        headers=headers,
    )


def _payload(value: Any) -> Any:
    """Return an API payload unchanged for structured MCP output."""
    return value


def _error_payload(value: Dict[str, Any]) -> str:
    return json.dumps(value, ensure_ascii=False, default=str, indent=2)


def _tool_error(message: str, error_type: str) -> NoReturn:
    """Raise an MCP tool error with a product-safe JSON body."""
    raise ToolError(_error_payload({"ok": False, "error": message, "error_type": error_type}))


_READ_ONLY_TOOLS = frozenset({
    "wraith_overview", "list_sources", "get_source",
    "fetch_page", "browser_render", "analyze_page", "probe_recipe", "inspect_dom",
    "validate_recipe", "validate_workflow", "preview_workflow",
    "list_jobs", "get_job", "preview_job",
    "wait_for_run", "list_job_results", "export_job_results",
    "list_runs", "get_run", "list_items",
    "list_channels", "list_deliveries", "queue_status",
})
_DESTRUCTIVE_TOOLS = frozenset({
    "delete_source", "delete_job", "delete_channel", "rotate_channel_secret",
})
_OPEN_WORLD_TOOLS = frozenset({
    "fetch_page", "browser_render", "analyze_page", "probe_recipe", "inspect_dom",
    "refresh_sample", "run_job", "test_channel", "retry_delivery",
})


def _tool_annotations(name: str) -> ToolAnnotations:
    read_only = name in _READ_ONLY_TOOLS
    destructive = name in _DESTRUCTIVE_TOOLS
    return ToolAnnotations(
        read_only_hint=read_only,
        destructive_hint=destructive,
        idempotent_hint=read_only,
        open_world_hint=name in _OPEN_WORLD_TOOLS,
    )


def _safe_tool(fn):
    """Register a structured, annotated tool that turns failures into MCP isError results."""

    @functools.wraps(fn)
    def wrapped(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except ToolError:
            raise
        except Exception as exc:
            raise ToolError(
                _error_payload({"ok": False, "error": clean_error(exc), "error_type": error_category(exc)})
            ) from exc

    return mcp.tool(annotations=_tool_annotations(fn.__name__))(wrapped)


def _sanitize_run(run: Any) -> Any:
    """Keep raw content untouched while sanitizing error and warning fields."""
    if not isinstance(run, dict):
        return run
    cleaned = dict(run)
    if cleaned.get("error"):
        cleaned["error"] = public_error(
            cleaned["error"],
            default="The run could not be completed. Check the source and try again.",
        )
    warnings = cleaned.get("warnings")
    if isinstance(warnings, list):
        cleaned["warnings"] = [
            public_error(warning, default="A step could not be completed.")
            for warning in warnings
        ]
    sources = cleaned.get("sources")
    if isinstance(sources, list):
        cleaned_sources = []
        for source in sources:
            if isinstance(source, dict) and source.get("error"):
                source = {
                    **source,
                    "error": public_error(
                        source["error"],
                        default="The run could not be completed. Check the source and try again.",
                    ),
                }
            cleaned_sources.append(source)
        cleaned["sources"] = cleaned_sources
    return cleaned


def _sanitize_job(job: Any) -> Any:
    if not isinstance(job, dict):
        return job
    cleaned = dict(job)
    if isinstance(cleaned.get("latest_run"), dict):
        cleaned["latest_run"] = _sanitize_run(cleaned["latest_run"])
    return cleaned


def _call_timeout(deadline: float, cap: float = 10.0) -> float:
    return max(1.0, min(cap, deadline - time.monotonic()))


def _delivery_counts(api) -> Dict[str, int]:
    queue = api.get("/api/v1/queue/stats") or {}
    outbox = queue.get("outbox") or {}
    return {
        "pending": int(outbox.get("pending", 0) or 0),
        "sent": int(outbox.get("published", 0) or 0),
    }


@_safe_tool
def wraith_overview(workspace: Optional[str] = None) -> Dict[str, Any]:
    """Return the active workspace, counts of sources/jobs and pending/sent delivery. Pass workspace (id or slug) to target another accessible workspace. Call this first."""
    api = (_api(workspace) if workspace is not None else _api())
    workspaces_payload = api.get("/api/v1/workspaces") or {}
    active_id = workspaces_payload.get("active_workspace_id")
    workspaces = workspaces_payload.get("workspaces") or []
    active = next((item for item in workspaces if item.get("id") == active_id), None)
    return _payload({
        "workspace": active,
        "workspaces": [
            {"id": item.get("id"), "name": item.get("name"), "slug": item.get("slug"), "role": item.get("role")}
            for item in workspaces
        ],
        "sources": len(api.get("/api/v1/sources").get("sources", [])),
        "jobs": len(api.get("/api/v1/jobs").get("jobs", [])),
        "delivery": _delivery_counts(api),
        "hint": "Inspect sources/jobs, fetch a page, analyze it, build and preview a workflow, then create and run a job. Pass workspace (id or slug) to any tool to target another workspace.",
    })


@_safe_tool
def list_sources(workspace: Optional[str] = None) -> Dict[str, Any]:
    """List configured scraping sources with recipes, engines, schedules and status."""
    return _payload((_api(workspace) if workspace is not None else _api()).get("/api/v1/sources"))


@_safe_tool
def get_source(source_id: int, workspace: Optional[str] = None) -> Dict[str, Any]:
    """Return one source with revisions and its latest cached sample."""
    return _payload((_api(workspace) if workspace is not None else _api()).get(f"/api/v1/sources/{source_id}"))


@_safe_tool
def fetch_page(url: str, include_html: bool = False, max_chars: int = 8000, egress_mode: str = "tor", workspace: Optional[str] = None) -> Dict[str, Any]:
    """Fetch a page anonymously. Returns the API payload including text, DOM outline, links and optional HTML."""
    return _payload((_api(workspace) if workspace is not None else _api()).post("/api/v1/pages/fetch", {"url": url, "include_html": include_html, "max_chars": max_chars, "egress_mode": egress_mode}))


@_safe_tool
def browser_render(url: str, wait_ms: int = 1500, include_html: bool = False, max_chars: int = 8000, egress_mode: str = "tor", workspace: Optional[str] = None) -> Dict[str, Any]:
    """Render a JavaScript-heavy page anonymously in a stealth browser. Set include_html=true only when raw HTML is needed."""
    return _payload((_api(workspace) if workspace is not None else _api()).post("/api/v1/pages/render", {"url": url, "wait_ms": wait_ms, "include_html": include_html, "max_chars": max_chars, "egress_mode": egress_mode}))


@_safe_tool
def analyze_page(url: str, egress_mode: str = "tor", workspace: Optional[str] = None) -> Dict[str, Any]:
    """Analyze a URL anonymously and return candidate selectors, field names, notes, draft recipe and analysis details."""
    return _payload((_api(workspace) if workspace is not None else _api()).post("/api/v1/pages/analyze", {"url": url, "egress_mode": egress_mode}))


@_safe_tool
def probe_recipe(url: str, recipe: str, engine: str = "http", egress_mode: str = "tor", workspace: Optional[str] = None) -> Dict[str, Any]:
    """Run a recipe against a URL without creating a source; returns count, warnings, route and sample items."""
    return _payload((_api(workspace) if workspace is not None else _api()).post("/api/v1/recipes/probe", {"url": url, "recipe": recipe, "engine": engine, "egress_mode": egress_mode}))


@_safe_tool
def inspect_dom(url: str, selector: str, render: bool = False, wait_ms: int = 1500, egress_mode: str = "tor", workspace: Optional[str] = None) -> Dict[str, Any]:
    """Inspect matching DOM elements for a selector (tag, classes, id, text, HTML) without mutating anything."""
    return _payload((_api(workspace) if workspace is not None else _api()).post("/api/v1/pages/inspect", {"url": url, "selector": selector, "render": render, "wait_ms": wait_ms, "egress_mode": egress_mode}))


@_safe_tool
def validate_recipe(recipe: str, workspace: Optional[str] = None) -> Dict[str, Any]:
    """Validate a source recipe in YAML or JSON."""
    return _payload((_api(workspace) if workspace is not None else _api()).post("/api/v1/recipes/validate", {"recipe": recipe}))


@_safe_tool
def create_source(name: str, base_url: str, recipe: str, engine: str = "http", egress_mode: Optional[str] = None, proxy_selector: str = "", interval_minutes: int = 0, enabled: bool = True, workspace: Optional[str] = None) -> Dict[str, Any]:
    """Create a source after validating its recipe. Before calling, ask the operator which access mode to use for this source (tor, proxies or direct) unless their request already specified it; pass egress_mode explicitly. For proxies, proxy_selector optionally filters by provider, tag, country, ASN or proxy name."""
    if not egress_mode or not str(egress_mode).strip():
        _tool_error(
            "Ask the operator which access mode this source should use: Tor, proxy pool, or direct. Then pass egress_mode explicitly.",
            "validation_error",
        )
    mode = str(egress_mode).strip().lower()
    if mode not in ("tor", "proxies", "direct"):
        _tool_error("egress_mode must be tor, proxies or direct.", "validation_error")
    return _payload((_api(workspace) if workspace is not None else _api()).post("/api/v1/sources", {
        "name": name, "base_url": base_url, "recipe": recipe,
        "engine": engine, "egress_mode": mode, "proxy_selector": proxy_selector,
        "interval_minutes": interval_minutes, "enabled": enabled,
    }))


@_safe_tool
def update_source(source_id: int, name: Optional[str] = None, base_url: Optional[str] = None, recipe: Optional[str] = None, engine: Optional[str] = None, egress_mode: Optional[str] = None, proxy_selector: Optional[str] = None, interval_minutes: Optional[int] = None, enabled: Optional[bool] = None, workspace: Optional[str] = None) -> Dict[str, Any]:
    """Update a source; omitted fields keep their values. A changed recipe creates a revision."""
    payload = {key: value for key, value in {
        "name": name, "base_url": base_url, "recipe": recipe, "engine": engine, "egress_mode": egress_mode,
        "proxy_selector": proxy_selector, "interval_minutes": interval_minutes, "enabled": enabled,
    }.items() if value is not None}
    return _payload((_api(workspace) if workspace is not None else _api()).patch(f"/api/v1/sources/{source_id}", payload))


@_safe_tool
def refresh_sample(source_id: int, workspace: Optional[str] = None) -> Dict[str, Any]:
    """Run a source once and store a cached sample for fast workflow previews."""
    return _payload((_api(workspace) if workspace is not None else _api()).post(f"/api/v1/sources/{source_id}/sample/refresh"))


@_safe_tool
def validate_workflow(workflow: str, workspace: Optional[str] = None) -> Dict[str, Any]:
    """Validate a WFL YAML+Jinja workflow."""
    return _payload((_api(workspace) if workspace is not None else _api()).post("/api/v1/workflows/validate", {"workflow": workflow}))


@_safe_tool
def preview_workflow(workflow: str, source_ids: List[int], inputs: Optional[Dict[str, Any]] = None, sample_limit: int = 100, workspace: Optional[str] = None) -> Dict[str, Any]:
    """Preview a workflow per step against cached source samples; full content is evaluated and truncated sample limits are reported as warnings."""
    return _payload((_api(workspace) if workspace is not None else _api()).post("/api/v1/workflows/preview", {
        "workflow": workflow, "source_ids": source_ids,
        "inputs": inputs or {}, "sample_limit": sample_limit,
    }))


@_safe_tool
def list_jobs(workspace: Optional[str] = None) -> Dict[str, Any]:
    """List jobs with sources, channels, revisions and the latest run."""
    payload = (_api(workspace) if workspace is not None else _api()).get("/api/v1/jobs")
    if isinstance(payload, dict) and isinstance(payload.get("jobs"), list):
        payload = {**payload, "jobs": [_sanitize_job(job) for job in payload["jobs"]]}
    return payload


@_safe_tool
def get_job(job_id: int, workspace: Optional[str] = None) -> Dict[str, Any]:
    """Return one job, its revisions and runs."""
    payload = (_api(workspace) if workspace is not None else _api()).get(f"/api/v1/jobs/{job_id}")
    if isinstance(payload, dict):
        if isinstance(payload.get("job"), dict):
            payload = {**payload, "job": _sanitize_job(payload["job"])}
        if isinstance(payload.get("runs"), list):
            payload = {**payload, "runs": [_sanitize_run(run) for run in payload["runs"]]}
    return payload


@_safe_tool
def create_job(name: str, source_ids: List[int], workflow: str, description: str = "", channel_ids: Optional[List[int]] = None, dispatch_mode: str = "inherit", proxy_session: str = "rotate", interval_minutes: int = 0, enabled: bool = True, workspace: Optional[str] = None) -> Dict[str, Any]:
    """Create a job from sources and a validated workflow. proxy_session is rotate (per request) or sticky (one proxy per job run)."""
    if proxy_session not in ("rotate", "sticky"):
        _tool_error("proxy_session must be rotate or sticky.", "validation_error")
    return _payload((_api(workspace) if workspace is not None else _api()).post("/api/v1/jobs", {
        "name": name, "source_ids": source_ids, "workflow": workflow,
        "description": description, "channel_ids": channel_ids or [],
        "dispatch_mode": dispatch_mode, "proxy_session": proxy_session,
        "interval_minutes": interval_minutes, "enabled": enabled,
    }))


@_safe_tool
def update_job(job_id: int, name: Optional[str] = None, description: Optional[str] = None, source_ids: Optional[List[int]] = None, workflow: Optional[str] = None, channel_ids: Optional[List[int]] = None, dispatch_mode: Optional[str] = None, proxy_session: Optional[str] = None, interval_minutes: Optional[int] = None, enabled: Optional[bool] = None, workspace: Optional[str] = None) -> Dict[str, Any]:
    """Update a job; omitted fields keep their values. A changed workflow creates a revision."""
    if proxy_session is not None and proxy_session not in ("rotate", "sticky"):
        _tool_error("proxy_session must be rotate or sticky.", "validation_error")
    payload = {key: value for key, value in {
        "name": name, "description": description, "source_ids": source_ids, "workflow": workflow,
        "channel_ids": channel_ids, "dispatch_mode": dispatch_mode, "proxy_session": proxy_session,
        "interval_minutes": interval_minutes, "enabled": enabled,
    }.items() if value is not None}
    return _payload((_api(workspace) if workspace is not None else _api()).patch(f"/api/v1/jobs/{job_id}", payload))


@_safe_tool
def preview_job(job_id: int, workflow: str = "", inputs: Optional[Dict[str, Any]] = None, workspace: Optional[str] = None) -> Dict[str, Any]:
    """Preview a job's workflow against its cached samples."""
    return _payload((_api(workspace) if workspace is not None else _api()).post(f"/api/v1/jobs/{job_id}/preview", {"workflow": workflow, "inputs": inputs or {}}))


_TERMINAL_RUN_STATUSES = ("success", "partial", "error", "cancelled")


def _wait_for_run(api, run_id: int, timeout: int = 120, *, deadline: Optional[float] = None) -> Dict[str, Any]:
    timeout = max(1, min(int(timeout or 120), 300))
    deadline = deadline if deadline is not None else time.monotonic() + timeout
    last = None
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            last = _sanitize_run(
                api.get(f"/api/v1/runs/{run_id}", timeout=_call_timeout(deadline)).get("run") or {}
            )
        except httpx.TimeoutException:
            if time.monotonic() >= deadline - 0.05:
                break
            raise
        if last.get("status") in _TERMINAL_RUN_STATUSES:
            return last
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(1.0, remaining))
    if last:
        return {**last, "timed_out": True}
    return {"id": run_id, "status": "queued", "timed_out": True}


@_safe_tool
def run_job(job_id: int, wait: bool = False, timeout: int = 120, reprocess_existing: bool = True, proxy_session: Optional[str] = None, workspace: Optional[str] = None) -> Dict[str, Any]:
    """Start a manual job run. reprocess_existing=true evaluates all current job items including already-stored ones; false evaluates only newly stored items. proxy_session optionally overrides rotate/sticky for this run. With wait=true, correlates the run to this request and polls until success, partial, error, cancelled or timeout."""
    if proxy_session is not None and proxy_session not in ("rotate", "sticky"):
        _tool_error("proxy_session must be rotate or sticky.", "validation_error")
    api = (_api(workspace) if workspace is not None else _api())
    request_id = f"mcp:{uuid.uuid4().hex}"
    run_payload: Dict[str, Any] = {
        "reprocess_existing": bool(reprocess_existing),
        "idempotency_key": request_id,
    }
    if proxy_session:
        run_payload["proxy_session"] = proxy_session
    queued = api.post(f"/api/v1/jobs/{job_id}/run", run_payload)
    if not wait:
        return queued
    deadline = time.monotonic() + max(1, min(int(timeout or 120), 300))
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            runs = api.get(
                f"/api/v1/runs?job_id={job_id}&idempotency_key={quote(request_id)}&limit=5",
                timeout=_call_timeout(deadline),
            ).get("runs") or []
        except httpx.TimeoutException:
            if time.monotonic() >= deadline - 0.05:
                break
            raise
        matching = next(
            (
                run
                for run in runs
                if isinstance(run, dict) and run.get("idempotency_key") == request_id
            ),
            None,
        )
        if matching and matching.get("id") is not None:
            finished = _wait_for_run(api, int(matching["id"]), deadline=deadline)
            return {"queued": queued, "run": finished}
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(1.0, remaining))
    return {"queued": queued, "run": None, "timed_out": True}


@_safe_tool
def wait_for_run(run_id: int, timeout: int = 120, workspace: Optional[str] = None) -> Dict[str, Any]:
    """Poll a run until it is success, partial, error, cancelled or the timeout expires."""
    return _wait_for_run((_api(workspace) if workspace is not None else _api()), run_id, timeout)


@_safe_tool
def list_job_results(job_id: int, limit: int = 50, workspace: Optional[str] = None) -> Dict[str, Any]:
    """Return the latest run's selected results for a job."""
    job = (_api(workspace) if workspace is not None else _api()).get(f"/api/v1/jobs/{job_id}").get("job") or {}
    items = job.get("latest_results") or []
    return _payload({"job_id": job_id, "run_id": job.get("latest_run_id"), "count": len(items), "items": items[: max(1, min(int(limit), 500))]})


@_safe_tool
def export_job_results(job_id: int, format: str = "csv", workspace: Optional[str] = None) -> Dict[str, Any]:
    """Export the latest run's selected results as csv or json text."""
    if format not in ("csv", "json"):
        _tool_error("format must be csv or json.", "validation_error")
    api = (_api(workspace) if workspace is not None else _api())
    job = api.get(f"/api/v1/jobs/{job_id}").get("job") or {}
    run_id = job.get("latest_run_id")
    if not run_id:
        _tool_error("This job has no completed run results yet.", "not_found")
    return _payload({"job_id": job_id, "run_id": run_id, "format": format, "content": api.get_text(f"/api/v1/runs/{run_id}/results/export?format={format}")})


@_safe_tool
def list_runs(job_id: Optional[int] = None, source_id: Optional[int] = None, limit: int = 20, workspace: Optional[str] = None) -> Dict[str, Any]:
    """List recent runs with status, counts, route, warnings and errors."""
    params = [f"limit={max(1, min(limit, 200))}"]
    if job_id is not None:
        params.append(f"job_id={job_id}")
    if source_id is not None:
        params.append(f"source_id={source_id}")
    payload = (_api(workspace) if workspace is not None else _api()).get("/api/v1/runs?" + "&".join(params))
    if isinstance(payload, dict) and isinstance(payload.get("runs"), list):
        payload = {**payload, "runs": [_sanitize_run(run) for run in payload["runs"]]}
    return payload


@_safe_tool
def get_run(run_id: int, workspace: Optional[str] = None) -> Dict[str, Any]:
    """Return one run with per-source outcomes, workflow stats and selected results."""
    payload = (_api(workspace) if workspace is not None else _api()).get(f"/api/v1/runs/{run_id}")
    if isinstance(payload, dict) and isinstance(payload.get("run"), dict):
        payload = {**payload, "run": _sanitize_run(payload["run"])}
    return payload


@_safe_tool
def list_items(job_id: Optional[int] = None, source_id: Optional[int] = None, limit: int = 50, workspace: Optional[str] = None) -> Dict[str, Any]:
    """List generic stored items for a job or source."""
    params = [f"limit={max(1, min(limit, 500))}"]
    if job_id is not None:
        params.append(f"job_id={job_id}")
    if source_id is not None:
        params.append(f"source_id={source_id}")
    return _payload((_api(workspace) if workspace is not None else _api()).get("/api/v1/items?" + "&".join(params)))


@_safe_tool
def list_channels(workspace: Optional[str] = None) -> Dict[str, Any]:
    """List delivery channels with masked destination URLs, health and last test/delivery status."""
    return _payload((_api(workspace) if workspace is not None else _api()).get("/api/v1/channels"))


@_safe_tool
def create_channel(name: str, url: str, type: str = "webhook", mode: str = "digest", enabled: bool = True, headers: Optional[Dict[str, str]] = None, template: Optional[str] = None, digest_window_start: Optional[int] = None, digest_window_end: Optional[int] = None, batch_window_minutes: int = 0, rate_limit_per_minute: int = 0, secret_expires_days: Optional[int] = None, workspace: Optional[str] = None) -> Dict[str, Any]:
    """Create a delivery channel: generic webhook, Slack, Discord, sftp, local folder or apprise. URLs: HTTPS for webhook/Slack/Discord; sftp://user[:password]@host[:port]/dir[?key=...&known_hosts=...] for SFTP; local://subfolder or file:///abs/path inside the attached delivery volume for local; Apprise service URLs for apprise. Webhooks can add custom headers, a sandboxed Jinja body template, digest windows/batching and rate limits; headers are encrypted and never returned in clear text. Webhook URLs/credentials are encrypted and masked. Generic webhooks return a signing secret once."""
    payload = {"name": name, "url": url, "type": type, "mode": mode, "enabled": enabled, "batch_window_minutes": batch_window_minutes, "rate_limit_per_minute": rate_limit_per_minute}
    if headers is not None:
        payload["headers"] = headers
    if template is not None:
        payload["template"] = template
    if digest_window_start is not None:
        payload["digest_window_start"] = digest_window_start
    if digest_window_end is not None:
        payload["digest_window_end"] = digest_window_end
    if secret_expires_days is not None:
        payload["secret_expires_days"] = secret_expires_days
    return _payload((_api(workspace) if workspace is not None else _api()).post("/api/v1/channels", payload))


@_safe_tool
def update_channel(
    channel_id: int,
    name: Optional[str] = None,
    url: Optional[str] = None,
    type: Optional[str] = None,
    mode: Optional[str] = None,
    enabled: Optional[bool] = None,
    headers: Optional[Dict[str, str]] = None,
    template: Optional[str] = None,
    digest_window_start: Optional[int] = None,
    digest_window_end: Optional[int] = None,
    batch_window_minutes: Optional[int] = None,
    rate_limit_per_minute: Optional[int] = None,
    secret_expires_days: Optional[int] = None,
    workspace: Optional[str] = None,
) -> Dict[str, Any]:
    """Update a saved channel; omitted fields keep their values. A changed URL (or type) must validate for the channel type (HTTPS, SFTP, local folder inside the delivery volume, or Apprise URL). Custom headers are encrypted and never returned in clear text."""
    payload = {key: value for key, value in {
        "name": name, "url": url, "type": type, "mode": mode, "enabled": enabled,
        "headers": headers, "template": template,
        "digest_window_start": digest_window_start, "digest_window_end": digest_window_end,
        "batch_window_minutes": batch_window_minutes, "rate_limit_per_minute": rate_limit_per_minute,
        "secret_expires_days": secret_expires_days,
    }.items() if value is not None}
    return _payload((_api(workspace) if workspace is not None else _api()).patch(f"/api/v1/channels/{channel_id}", payload))


@_safe_tool
def test_channel(channel_id: int, workspace: Optional[str] = None) -> Dict[str, Any]:
    """Send a one-off test message/file to a channel and report status, HTTP code (when applicable), timing and error."""
    return _payload((_api(workspace) if workspace is not None else _api()).post(f"/api/v1/channels/{channel_id}/test", {}))


@_safe_tool
def rotate_channel_secret(channel_id: int, overlap_hours: int = 24, expires_days: Optional[int] = None, force: bool = False, workspace: Optional[str] = None) -> Dict[str, Any]:
    """Rotate the signing secret for a generic webhook channel and return the new secret once. The previous secret stays valid for receiver verification during overlap_hours, then expires."""
    payload = {"overlap_hours": overlap_hours, "force": force}
    if expires_days is not None:
        payload["expires_days"] = expires_days
    return _payload((_api(workspace) if workspace is not None else _api()).post(f"/api/v1/channels/{channel_id}/rotate-secret", payload))


@_safe_tool
def delete_channel(channel_id: int, workspace: Optional[str] = None) -> Dict[str, Any]:
    """Delete a delivery channel. Only call when the operator explicitly asks."""
    return _payload((_api(workspace) if workspace is not None else _api()).delete(f"/api/v1/channels/{channel_id}"))


@_safe_tool
def list_deliveries(limit: int = 50, channel_id: Optional[int] = None, job_id: Optional[int] = None, status: Optional[str] = None, date_from: Optional[str] = None, date_to: Optional[str] = None, q: Optional[str] = None, workspace: Optional[str] = None) -> Dict[str, Any]:
    """List recent delivery attempts with channel/job names, HTTP status, attempts, bytes, duration and errors. Filter by status, date range (YYYY-MM-DD or ISO 8601) or text query."""
    params = [f"limit={max(1, min(limit, 200))}"]
    for key, value in (("channel_id", channel_id), ("job_id", job_id), ("status", status), ("date_from", date_from), ("date_to", date_to), ("q", q)):
        if value is not None and str(value).strip():
            params.append(f"{key}={quote(str(value))}")
    return _payload((_api(workspace) if workspace is not None else _api()).get("/api/v1/deliveries?" + "&".join(params)))


@_safe_tool
def retry_delivery(delivery_id: int, workspace: Optional[str] = None) -> Dict[str, Any]:
    """Requeue a failed or skipped job delivery."""
    return _payload((_api(workspace) if workspace is not None else _api()).post(f"/api/v1/deliveries/{delivery_id}/retry", {}))


@_safe_tool
def queue_status(workspace: Optional[str] = None) -> Dict[str, Any]:
    """Return pending and sent delivery counts."""
    return _payload(_delivery_counts((_api(workspace) if workspace is not None else _api())))


@_safe_tool
def delete_source(source_id: int, workspace: Optional[str] = None) -> Dict[str, Any]:
    """Delete a source and its items. Only call when the operator explicitly asks."""
    return _payload((_api(workspace) if workspace is not None else _api()).delete(f"/api/v1/sources/{source_id}"))


@_safe_tool
def delete_job(job_id: int, workspace: Optional[str] = None) -> Dict[str, Any]:
    """Delete a job and its run history. Only call when the operator explicitly asks."""
    return _payload((_api(workspace) if workspace is not None else _api()).delete(f"/api/v1/jobs/{job_id}"))


def main() -> None:
    asyncio.run(mcp.run_stdio_async())


if __name__ == "__main__":
    main()
