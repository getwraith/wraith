"""Wraith MCP server (official Python SDK, stdio).

Run locally with the same environment as the API:

    docker compose exec -T api python -m wraith_mcp.server

or mount it in a local MCP client with:
    docker compose exec -T api python -m wraith_mcp.server
"""

from __future__ import annotations

from contextvars import ContextVar

import asyncio
import datetime
import functools
import json
import os
import re
import time
import uuid
from typing import Any, Dict, List, Literal, NoReturn, Optional
from urllib.parse import quote

import httpx
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations

from wraith_core.api_client import WraithAPI
from wraith_core.errors import public_error
from wraith_mcp.errors import clean_error, error_category
from wraith_mcp.guidance import (
    CAPABILITY_VERSION,
    EXAMPLES,
    GUIDE_RESOURCES,
    capabilities as capability_catalog,
    recipe_coaching,
    workflow_coaching,
)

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
        "Read the resources first: wraith://guide/canonical-flow, wraith://guide/recipes, "
        "wraith://guide/transforms, wraith://guide/workflows, wraith://guide/formats, "
        "wraith://guide/egress, wraith://guide/delivery and wraith://capabilities. "
        "Canonical flow: wraith_overview -> fetch_page or browser_render -> analyze_page -> "
        "inspect_dom/probe_recipe -> validate_recipe -> confirm egress_mode with the operator -> "
        "create_source -> refresh_sample -> validate_workflow -> preview_workflow -> create_job -> "
        "run_job(wait=true) -> list_job_results/list_items. "
        "Tool results pass through raw API data (page text/HTML, item fields, samples). "
        "Before creating each source, ask the operator which access mode to use (Tor, proxy pool or direct) "
        "unless already stated; pass egress_mode explicitly and never switch modes silently. "
        "Use browser_render for JavaScript-heavy pages, refresh samples after recipe edits, and preview "
        "workflows before creating jobs. Delete resources or rotate secrets only on explicit request. "
        "In user-facing replies use product terms only: sources, jobs, runs, items, channels, delivery, "
        "samples, workflows; never expose internal infrastructure, environment variables or tool names."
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


def _docs_for_error(message: str, error_type: str = "") -> str:
    text = f"{message} {error_type}".lower()
    if any(word in text for word in ("egress", "access mode", "proxy", "tor", "direct")):
        return "wraith://guide/egress"
    if any(word in text for word in ("transform", "extract_lines", "pattern", "recipe")):
        return "wraith://guide/recipes"
    if any(word in text for word in ("workflow", "step type", "jinja", "type: ai")):
        return "wraith://guide/workflows"
    if any(word in text for word in ("archive", "file", "format", "scan", "limit", "document")):
        return "wraith://guide/formats"
    if any(word in text for word in ("channel", "delivery", "webhook", "slack", "discord")):
        return "wraith://guide/delivery"
    return "wraith://guide/canonical-flow"


def _error_guidance(message: str, error_type: str) -> Dict[str, Any]:
    hints = {
        "validation_error": "Fix the highlighted inputs, then validate again. Read the linked guide resource for examples.",
        "permission_denied": "Your account role or workspace permissions do not allow this action; ask a workspace admin for access.",
        "authentication_required": "Use a valid personal token or sign in through OAuth.",
        "not_found": "The requested record does not exist in this workspace. List or inspect resources to get valid IDs.",
        "conflict": "A resource with that name already exists. List existing resources and choose a distinct name.",
        "timeout": "The run is still active. Poll list_runs/get_run or call wait_for_run rather than starting another run.",
        "unreachable": "The target could not be reached right now; retry after checking the URL and access mode.",
        "run_failed": "Inspect list_runs/get_run warnings and errors, fix the source/recipe or run inputs, then retry.",
        "server_error": "The request failed transiently; retry once, then inspect warnings if it repeats.",
        "empty_page": "Refresh the source sample or inspect the DOM to confirm selectors match content.",
        "selector_not_found": "Verify the selector with inspect_dom or analyze_page before updating the recipe.",
        "blocked": "The target blocked the request. Confirm the access mode with the operator before changing egress.",
    }
    retryable = error_type in ("timeout", "unreachable", "run_failed", "server_error")
    return {
        "hint": hints.get(error_type, "Check the inputs and read the linked guide resource; validate before retrying."),
        "docs_resource": _docs_for_error(message, error_type),
        "retryable": retryable,
    }


def _tool_error(message: str, error_type: str, **extra: Any) -> NoReturn:
    """Raise an MCP tool error with a product-safe, actionable JSON body."""
    payload: Dict[str, Any] = {"ok": False, "error": message, "error_type": error_type}
    payload.update(_error_guidance(message, error_type))
    payload.update({key: value for key, value in extra.items() if value is not None})
    raise ToolError(_error_payload(payload))


_READ_ONLY_TOOLS = frozenset({
    "wraith_overview", "wraith_capabilities", "list_sources", "get_source",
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
            message = clean_error(exc)
            category = error_category(exc)
            payload: Dict[str, Any] = {"ok": False, "error": message, "error_type": category}
            payload.update(_error_guidance(message, category))
            raise ToolError(_error_payload(payload)) from exc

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
        "capability_version": CAPABILITY_VERSION,
        "hint": "Read wraith://guide/canonical-flow (and wraith://capabilities). Inspect sources/jobs, fetch a page, analyze it, build and preview a workflow, then create and run a job. Pass workspace (id or slug) to any tool to target another workspace.",
    })


def _parse_time(value: Any) -> Optional[datetime.datetime]:
    if not value:
        return None
    try:
        parsed = datetime.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=datetime.timezone.utc)
        return parsed
    except Exception:
        return None


def _sample_state(source_payload: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(source_payload, dict):
        return None
    source = source_payload.get("source") if isinstance(source_payload.get("source"), dict) else source_payload
    sample = source_payload.get("sample") if isinstance(source_payload.get("sample"), dict) else None
    if sample is None:
        return {
            "has_sample": False,
            "stale": True,
            "sample_id": None,
            "sample_count": 0,
            "sample_created_at": None,
            "source_updated_at": source.get("updated_at"),
            "route": None,
            "warnings": [],
        }
    updated_at = _parse_time(source.get("updated_at"))
    created_at = _parse_time(sample.get("created_at"))
    stale = bool(updated_at and created_at and created_at < updated_at)
    return {
        "has_sample": True,
        "stale": stale,
        "sample_id": sample.get("id"),
        "sample_count": int(sample.get("count") or 0),
        "sample_created_at": sample.get("created_at"),
        "source_updated_at": source.get("updated_at"),
        "route": sample.get("route"),
        "warnings": sample.get("warnings") or [],
    }


def _source_sample_state(api, source_id: int) -> Optional[Dict[str, Any]]:
    try:
        return _sample_state(api.get(f"/api/v1/sources/{source_id}"))
    except Exception:
        return None


def _source_sample_fields(api, source_id: int) -> set:
    names: set = set()
    try:
        payload = api.get(f"/api/v1/sources/{source_id}")
    except Exception:
        return names
    source = payload.get("source") if isinstance(payload, dict) and isinstance(payload.get("source"), dict) else (payload if isinstance(payload, dict) else {})
    sample = source.get("sample") if isinstance(source.get("sample"), dict) else (payload.get("sample") if isinstance(payload, dict) and isinstance(payload.get("sample"), dict) else None)
    items = sample.get("items") if isinstance(sample, dict) and isinstance(sample.get("items"), list) else []
    for item in items:
        if not isinstance(item, dict):
            continue
        for key in item:
            if key != "fields":
                names.add(str(key))
        fields = item.get("fields")
        if isinstance(fields, dict):
            for key in fields:
                names.add(f"fields.{key}")
    return names


def _missing_workflow_fields(workflow: str, available: set) -> List[str]:
    if not workflow or not available:
        return []
    referenced = set(re.findall(r"item\.fields\.([A-Za-z_][A-Za-z0-9_]*)", workflow))
    referenced = {f"fields.{name}" for name in referenced}
    referenced.update(name for name in re.findall(r"item\.([A-Za-z_][A-Za-z0-9_]*)", workflow) if name != "fields")
    return sorted(name for name in referenced if name not in available)


def _next_step(tool: str, arguments: Optional[Dict[str, Any]] = None, reason: str = "") -> Dict[str, Any]:
    return {"tool": tool, "arguments": arguments or {}, "reason": reason}


@_safe_tool
def wraith_capabilities(workspace: Optional[str] = None) -> Dict[str, Any]:
    """Return supported extractors, transforms (including extract_lines options), file formats and limits, workflow step types, egress policy, examples and guide resource URIs. Call when unsure which transform/format/limit to use."""
    payload = capability_catalog()
    payload["server"] = {"name": "wraith", "capability_version": CAPABILITY_VERSION}
    if workspace is not None:
        payload["workspace"] = workspace
    return _payload(payload)


@_safe_tool
def list_sources(workspace: Optional[str] = None) -> Dict[str, Any]:
    """List configured scraping sources with recipes, engines, schedules, sample state and status. Read wraith://guide/canonical-flow before building."""
    api = _api(workspace) if workspace is not None else _api()
    payload = api.get("/api/v1/sources")
    if isinstance(payload, dict) and isinstance(payload.get("sources"), list):
        enriched = []
        for source in payload["sources"]:
            if isinstance(source, dict) and source.get("id") is not None:
                state = _source_sample_state(api, int(source["id"]))
                enriched.append({**source, "sample_state": state} if state is not None else source)
            else:
                enriched.append(source)
        payload = {**payload, "sources": enriched}
    return _payload(payload)


@_safe_tool
def get_source(source_id: int, workspace: Optional[str] = None) -> Dict[str, Any]:
    """Return one source with revisions, its latest cached sample and sample_state (fresh/stale/absent)."""
    api = _api(workspace) if workspace is not None else _api()
    payload = api.get(f"/api/v1/sources/{source_id}")
    state = _sample_state(payload)
    if isinstance(payload, dict) and state is not None:
        payload = {**payload, "sample_state": state}
    return _payload(payload)


@_safe_tool
def fetch_page(url: str, include_html: bool = False, max_chars: int = 8000, egress_mode: Literal["tor", "proxies", "direct"] = "tor", workspace: Optional[str] = None) -> Dict[str, Any]:
    """Fetch a static page anonymously. Returns text, DOM outline, links and optional HTML. Use browser_render instead for JS-heavy or blocked pages; use analyze_page/probe_recipe before building a recipe."""
    return _payload((_api(workspace) if workspace is not None else _api()).post("/api/v1/pages/fetch", {"url": url, "include_html": include_html, "max_chars": max_chars, "egress_mode": egress_mode}))


@_safe_tool
def browser_render(url: str, wait_ms: int = 1500, include_html: bool = False, max_chars: int = 8000, egress_mode: Literal["tor", "proxies", "direct"] = "tor", workspace: Optional[str] = None) -> Dict[str, Any]:
    """Render a JavaScript-heavy page anonymously in a stealth browser. Use when fetch_page is thin/empty or the site needs clicks/scroll. Set include_html=true only when raw HTML is needed."""
    return _payload((_api(workspace) if workspace is not None else _api()).post("/api/v1/pages/render", {"url": url, "wait_ms": wait_ms, "include_html": include_html, "max_chars": max_chars, "egress_mode": egress_mode}))


@_safe_tool
def analyze_page(url: str, egress_mode: Literal["tor", "proxies", "direct"] = "tor", workspace: Optional[str] = None) -> Dict[str, Any]:
    """Analyze a URL anonymously and return candidate selectors, field names, notes, a draft recipe and analysis details. Prefer this before writing a recipe from scratch."""
    return _payload((_api(workspace) if workspace is not None else _api()).post("/api/v1/pages/analyze", {"url": url, "egress_mode": egress_mode}))


@_safe_tool
def probe_recipe(url: str, recipe: str, engine: Literal["http", "browser"] = "http", egress_mode: Literal["tor", "proxies", "direct"] = "tor", workspace: Optional[str] = None) -> Dict[str, Any]:
    """Run a recipe against a URL without creating a source; returns count, warnings, route and sample items. Always validate/probe before create_source; use engine=browser for click/scroll/eval."""
    return _payload((_api(workspace) if workspace is not None else _api()).post("/api/v1/recipes/probe", {"url": url, "recipe": recipe, "engine": engine, "egress_mode": egress_mode}))


@_safe_tool
def inspect_dom(url: str, selector: str, render: bool = False, wait_ms: int = 1500, egress_mode: Literal["tor", "proxies", "direct"] = "tor", workspace: Optional[str] = None) -> Dict[str, Any]:
    """Inspect matching DOM elements for a selector (tag, classes, id, text, HTML) without mutating anything."""
    return _payload((_api(workspace) if workspace is not None else _api()).post("/api/v1/pages/inspect", {"url": url, "selector": selector, "render": render, "wait_ms": wait_ms, "egress_mode": egress_mode}))


@_safe_tool
def validate_recipe(recipe: str, workspace: Optional[str] = None) -> Dict[str, Any]:
    """Validate a source recipe and return normalized_recipe, errors, lint warnings/suggestions, available extractors/transforms and docs_resource. Run before probe_recipe/create_source; validation errors include remediation hints."""
    api = _api(workspace) if workspace is not None else _api()
    result = api.post("/api/v1/recipes/validate", {"recipe": recipe})
    errors = list(result.get("errors") or []) if isinstance(result, dict) else []
    data = result.get("recipe") if isinstance(result, dict) and isinstance(result.get("recipe"), dict) else None
    coaching = recipe_coaching(recipe, data, errors)
    payload = {
        **(result if isinstance(result, dict) else {"ok": not errors, "errors": errors}),
        "normalized_recipe": data if data is not None else coaching["normalized"],
        "warnings": coaching["warnings"],
        "suggestions": coaching["suggestions"],
        "available_extractors": coaching["available_extractors"],
        "available_transforms": coaching["available_transforms"],
        "examples": coaching.get("examples") or {},
        "docs_resource": coaching["docs_resource"],
    }
    return _payload(payload)


@_safe_tool
def create_source(name: str, base_url: str, recipe: str, engine: Literal["http", "browser"] = "http", egress_mode: Optional[Literal["tor", "proxies", "direct"]] = None, proxy_selector: str = "", interval_minutes: int = 0, enabled: bool = True, workspace: Optional[str] = None) -> Dict[str, Any]:
    """Create a source only after validate_recipe + probe_recipe. Before calling, ask the operator which access mode to use for this source (tor, proxies or direct) unless already stated; pass egress_mode explicitly. For proxies, proxy_selector filters by provider, tag, country, ASN or proxy name. Do not use to test recipes (use probe_recipe)."""
    if not egress_mode or not str(egress_mode).strip():
        _tool_error(
            "Ask the operator which access mode this source should use: Tor, proxy pool, or direct. Then pass egress_mode explicitly.",
            "validation_error",
            field="egress_mode",
            expected=["tor", "proxies", "direct"],
            hint="Ask the operator which access mode this source should use; never assume or switch silently.",
            docs_resource="wraith://guide/egress",
            retryable=False,
        )
    mode = str(egress_mode).strip().lower()
    if mode not in ("tor", "proxies", "direct"):
        _tool_error(
            "egress_mode must be tor, proxies or direct.",
            "validation_error",
            field="egress_mode",
            expected=["tor", "proxies", "direct"],
            docs_resource="wraith://guide/egress",
            retryable=False,
        )
    api = _api(workspace) if workspace is not None else _api()
    result = api.post("/api/v1/sources", {
        "name": name, "base_url": base_url, "recipe": recipe,
        "engine": engine, "egress_mode": mode, "proxy_selector": proxy_selector,
        "interval_minutes": interval_minutes, "enabled": enabled,
    })
    source_id = None
    if isinstance(result, dict) and isinstance(result.get("source"), dict):
        source_id = result["source"].get("id")
    if isinstance(result, dict):
        result = {
            **result,
            "next_steps": [
                _next_step("refresh_sample", {"source_id": source_id}, "Capture a fresh sample and verify fields/count before building a workflow."),
                _next_step("get_source", {"source_id": source_id}, "Inspect sample_state after refreshing; refresh again if the recipe changes."),
            ],
        }
    return _payload(result)


@_safe_tool
def update_source(source_id: int, name: Optional[str] = None, base_url: Optional[str] = None, recipe: Optional[str] = None, engine: Optional[Literal["http", "browser"]] = None, egress_mode: Optional[Literal["tor", "proxies", "direct"]] = None, proxy_selector: Optional[str] = None, interval_minutes: Optional[int] = None, enabled: Optional[bool] = None, workspace: Optional[str] = None) -> Dict[str, Any]:
    """Update a source; omitted fields keep their values. A changed recipe creates a revision and makes the sample stale; refresh the sample after recipe edits."""
    payload = {key: value for key, value in {
        "name": name, "base_url": base_url, "recipe": recipe, "engine": engine, "egress_mode": egress_mode,
        "proxy_selector": proxy_selector, "interval_minutes": interval_minutes, "enabled": enabled,
    }.items() if value is not None}
    api = _api(workspace) if workspace is not None else _api()
    result = api.patch(f"/api/v1/sources/{source_id}", payload)
    if isinstance(result, dict):
        extra: Dict[str, Any] = {}
        if recipe is not None:
            extra["warnings"] = ["Recipe changed; existing sample workflow previews may be stale."]
            extra["next_steps"] = [
                _next_step("validate_recipe", {"recipe": recipe}, "Validate the edited recipe."),
                _next_step("probe_recipe", {"url": base_url or "", "recipe": recipe, "engine": engine or "http"}, "Probe the edited recipe before refreshing the sample."),
                _next_step("refresh_sample", {"source_id": source_id}, "Re-sample the edited source; the previous sample is stale."),
            ]
        else:
            extra["next_steps"] = [_next_step("get_source", {"source_id": source_id}, "Inspect sample_state and revisions.")]
        result = {**result, **extra}
    return _payload(result)


@_safe_tool
def refresh_sample(source_id: int, workspace: Optional[str] = None) -> Dict[str, Any]:
    """Run a source once and cache a sample for workflow previews. Check ready/count/warnings/sample_state; if count is zero or warnings indicate selector/file issues, fix the recipe before previewing workflows."""
    api = _api(workspace) if workspace is not None else _api()
    result = api.post(f"/api/v1/sources/{source_id}/sample/refresh")
    state = _source_sample_state(api, source_id)
    count = 0
    if isinstance(result, dict):
        sample = result.get("sample") if isinstance(result.get("sample"), dict) else {}
        count = int(sample.get("count") or (state or {}).get("sample_count") or 0)
    ready = bool(count > 0 and state and not state.get("warnings"))
    if isinstance(result, dict):
        result = {
            **result,
            "ready": ready,
            "sample_state": state,
            "next_steps": [
                _next_step("validate_workflow", {}, "Validate a collection-only workflow before previewing."),
                _next_step("preview_workflow", {"source_ids": [source_id], "workflow": ""}, "Preview the workflow against this fresh sample."),
            ] if ready else [
                _next_step("get_source", {"source_id": source_id}, "Inspect sample_state and warnings; fix the recipe before previewing workflows."),
                _next_step("validate_recipe", {}, "Validate any recipe edit before refreshing the sample again."),
            ],
        }
    return _payload(result)


@_safe_tool
def validate_workflow(workflow: str, workspace: Optional[str] = None) -> Dict[str, Any]:
    """Validate a YAML workflow and return normalized_workflow, errors, lint warnings/suggestions, available step types and docs_resource. Run before preview_workflow/create_job; workflows are collection-only (no AI step)."""
    api = _api(workspace) if workspace is not None else _api()
    result = api.post("/api/v1/workflows/validate", {"workflow": workflow})
    errors = list(result.get("errors") or []) if isinstance(result, dict) else []
    coaching = workflow_coaching(workflow, errors)
    payload = {
        **(result if isinstance(result, dict) else {"ok": not errors, "errors": errors}),
        "normalized_workflow": coaching["normalized_workflow"],
        "warnings": coaching["warnings"],
        "suggestions": coaching["suggestions"],
        "available_step_types": coaching["available_step_types"],
        "examples": coaching.get("examples") or {},
        "docs_resource": coaching["docs_resource"],
    }
    return _payload(payload)


@_safe_tool
def preview_workflow(workflow: str, source_ids: List[int], inputs: Optional[Dict[str, Any]] = None, sample_limit: int = 100, workspace: Optional[str] = None) -> Dict[str, Any]:
    """Preview a workflow per step against cached source samples. Check per-step in/out, duplicates, final count, warnings and sample freshness; refresh stale samples before creating a job."""
    api = _api(workspace) if workspace is not None else _api()
    result = api.post("/api/v1/workflows/preview", {
        "workflow": workflow, "source_ids": source_ids,
        "inputs": inputs or {}, "sample_limit": sample_limit,
    })
    states = {str(source_id): _source_sample_state(api, int(source_id)) for source_id in source_ids}
    stale = [int(source_id) for source_id, state in states.items() if state and state.get("stale")]
    available_fields: set = set()
    for source_id in source_ids:
        available_fields |= _source_sample_fields(api, int(source_id))
    missing_fields = _missing_workflow_fields(workflow, available_fields)
    if isinstance(result, dict):
        warnings = list(result.get("warnings") or [])
        if stale:
            warnings.append("One or more source samples are stale relative to the source recipe; refresh before creating a job.")
        suggestions: List[Dict[str, Any]] = []
        if missing_fields:
            warnings.append("Workflow references fields not present in the sampled items: " + ", ".join(missing_fields))
            for field in missing_fields:
                suggestions.append({
                    "code": "workflow_missing_sample_field", "severity": "warning",
                    "message": f"Workflow references item.{field}, which is not present in the source sample; verify the recipe field name or use a fallback.",
                    "field": f"item.{field}", "docs_resource": "wraith://guide/workflows",
                })
        result = {
            **result,
            "warnings": warnings,
            "suggestions": suggestions,
            "sample_state": states,
            "sample_stale_sources": stale,
            "next_steps": [
                _next_step("refresh_sample", {"source_id": source_id}, "Refresh the stale sample before relying on preview results.")
                for source_id in stale
            ] + [
                _next_step("create_job", {"source_ids": source_ids, "workflow": workflow}, "Create the job after preview counts and warnings look correct."),
            ],
        }
    return _payload(result)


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
def create_job(name: str, source_ids: List[int], workflow: str, description: str = "", channel_ids: Optional[List[int]] = None, dispatch_mode: str = "inherit", proxy_session: Literal["rotate", "sticky"] = "rotate", interval_minutes: int = 0, enabled: bool = True, workspace: Optional[str] = None) -> Dict[str, Any]:
    """Create a job from sources and a validated/previewed workflow. Check returned warnings/sample_state: refresh stale or missing samples before running. proxy_session is rotate (per request) or sticky (one proxy per job run)."""
    if proxy_session not in ("rotate", "sticky"):
        _tool_error("proxy_session must be rotate or sticky.", "validation_error", field="proxy_session", expected=["rotate", "sticky"], retryable=False)
    api = _api(workspace) if workspace is not None else _api()
    result = api.post("/api/v1/jobs", {
        "name": name, "source_ids": source_ids, "workflow": workflow,
        "description": description, "channel_ids": channel_ids or [],
        "dispatch_mode": dispatch_mode, "proxy_session": proxy_session,
        "interval_minutes": interval_minutes, "enabled": enabled,
    })
    states = {str(source_id): _source_sample_state(api, int(source_id)) for source_id in source_ids}
    warnings: List[str] = []
    suggestions: List[Dict[str, Any]] = []
    for source_id in source_ids:
        state = states.get(str(source_id))
        if not state or not state.get("has_sample") or not state.get("sample_count"):
            warnings.append(f"Source {source_id} has no sample snapshot; preview/warnings may be incomplete.")
            suggestions.append({
                "code": "job_source_missing_sample", "severity": "warning",
                "message": f"Refresh a sample for source {source_id} before running the job.",
                "field": "source_ids", "docs_resource": "wraith://guide/workflows",
            })
        elif state.get("stale"):
            warnings.append(f"Source {source_id} sample is stale relative to its recipe.")
            suggestions.append({
                "code": "job_source_stale_sample", "severity": "warning",
                "message": f"Refresh the sample for source {source_id} before relying on previews.",
                "field": "source_ids", "docs_resource": "wraith://guide/workflows",
            })
    job_id = None
    if isinstance(result, dict) and isinstance(result.get("job"), dict):
        job_id = result["job"].get("id")
    if isinstance(result, dict):
        result = {
            **result,
            "sample_state": states,
            "warnings": warnings,
            "suggestions": suggestions,
            "next_steps": [
                _next_step("preview_job", {"job_id": job_id, "workflow": workflow}, "Preview the saved job workflow against fresh samples before running."),
                _next_step("run_job", {"job_id": job_id, "wait": True}, "Run the job once and wait for completion."),
            ],
        }
    return _payload(result)


@_safe_tool
def update_job(job_id: int, name: Optional[str] = None, description: Optional[str] = None, source_ids: Optional[List[int]] = None, workflow: Optional[str] = None, channel_ids: Optional[List[int]] = None, dispatch_mode: Optional[str] = None, proxy_session: Optional[Literal["rotate", "sticky"]] = None, interval_minutes: Optional[int] = None, enabled: Optional[bool] = None, workspace: Optional[str] = None) -> Dict[str, Any]:
    """Update a job; omitted fields keep their values. A changed workflow creates a revision and should be validated/previewed before running."""
    if proxy_session is not None and proxy_session not in ("rotate", "sticky"):
        _tool_error("proxy_session must be rotate or sticky.", "validation_error", field="proxy_session", expected=["rotate", "sticky"], retryable=False)
    payload = {key: value for key, value in {
        "name": name, "description": description, "source_ids": source_ids, "workflow": workflow,
        "channel_ids": channel_ids, "dispatch_mode": dispatch_mode, "proxy_session": proxy_session,
        "interval_minutes": interval_minutes, "enabled": enabled,
    }.items() if value is not None}
    result = (_api(workspace) if workspace is not None else _api()).patch(f"/api/v1/jobs/{job_id}", payload)
    if isinstance(result, dict):
        extra: Dict[str, Any] = {}
        if workflow is not None:
            extra["next_steps"] = [
                _next_step("validate_workflow", {"workflow": workflow}, "Validate the edited workflow."),
                _next_step("preview_job", {"job_id": job_id, "workflow": workflow}, "Preview the edited workflow before running."),
            ]
            extra["warnings"] = ["Workflow changed; preview before running to verify counts and effects."]
        else:
            extra["next_steps"] = [_next_step("get_job", {"job_id": job_id}, "Inspect job state and latest run.")]
        result = {**result, **extra}
    return _payload(result)


@_safe_tool
def preview_job(job_id: int, workflow: str = "", inputs: Optional[Dict[str, Any]] = None, workspace: Optional[str] = None) -> Dict[str, Any]:
    """Preview a job's workflow against its cached samples. Check warnings, sample freshness and step counts; refresh stale samples before running/updating the job."""
    api = _api(workspace) if workspace is not None else _api()
    result = api.post(f"/api/v1/jobs/{job_id}/preview", {"workflow": workflow, "inputs": inputs or {}})
    source_ids: List[int] = []
    job_workflow = workflow or ""
    try:
        job_payload = api.get(f"/api/v1/jobs/{job_id}")
        job = job_payload.get("job") if isinstance(job_payload, dict) else {}
        source_ids = [int(value) for value in (job or {}).get("source_ids") or [] if str(value).isdigit()]
        job_workflow = job_workflow or str((job or {}).get("workflow") or "")
    except Exception:
        source_ids = []
    states = {str(source_id): _source_sample_state(api, source_id) for source_id in source_ids}
    stale = [int(source_id) for source_id, state in states.items() if state and state.get("stale")]
    available_fields: set = set()
    for source_id in source_ids:
        available_fields |= _source_sample_fields(api, source_id)
    missing_fields = _missing_workflow_fields(job_workflow, available_fields)
    if isinstance(result, dict):
        warnings = list(result.get("warnings") or [])
        if stale:
            warnings.append("One or more job source samples are stale; refresh them before relying on the preview.")
        suggestions: List[Dict[str, Any]] = []
        if missing_fields:
            warnings.append("Workflow references fields not present in the sampled items: " + ", ".join(missing_fields))
            for field in missing_fields:
                suggestions.append({
                    "code": "workflow_missing_sample_field", "severity": "warning",
                    "message": f"Workflow references item.{field}, which is not present in the source sample; verify the recipe field name or use a fallback.",
                    "field": f"item.{field}", "docs_resource": "wraith://guide/workflows",
                })
        result = {
            **result,
            "warnings": warnings,
            "suggestions": suggestions,
            "sample_state": states,
            "sample_stale_sources": stale,
            "next_steps": [
                _next_step("refresh_sample", {"source_id": source_id}, "Refresh the stale sample before updating/running the job.")
                for source_id in stale
            ] + [_next_step("run_job", {"job_id": job_id, "wait": True}, "Run the job and poll to completion after preview looks correct.")],
        }
    return _payload(result)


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
def run_job(job_id: int, wait: bool = False, timeout: int = 120, reprocess_existing: bool = True, proxy_session: Optional[Literal["rotate", "sticky"]] = None, workspace: Optional[str] = None) -> Dict[str, Any]:
    """Start a manual job run. Prefer wait=true so you report the actual outcome; timeout up to 300s for paced/file sources. reprocess_existing=true evaluates all current job items including already-stored ones; false evaluates only newly stored items. proxy_session optionally overrides rotate/sticky for this run."""
    if proxy_session is not None and proxy_session not in ("rotate", "sticky"):
        _tool_error("proxy_session must be rotate or sticky.", "validation_error", field="proxy_session", expected=["rotate", "sticky"], retryable=False)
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
        if isinstance(queued, dict):
            queued = {
                **queued,
                "next_steps": [
                    _next_step("list_runs", {"job_id": job_id, "limit": 5}, "Poll run status until terminal."),
                    _next_step("get_run", {}, "Inspect per-source outcomes, warnings and step stats once a run exists."),
                ],
            }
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
            status = finished.get("status")
            if status in ("success", "partial"):
                next_steps = [
                    _next_step("list_job_results", {"job_id": job_id}, "Inspect the selected results."),
                    _next_step("export_job_results", {"job_id": job_id, "format": "csv"}, "Export selected results when needed."),
                ]
            elif status == "error":
                next_steps = [_next_step("get_run", {"run_id": finished.get("id")}, "Inspect warnings/errors and fix the source or workflow.")]
            else:
                next_steps = [_next_step("wait_for_run", {"run_id": finished.get("id"), "timeout": 120}, "Continue polling until the run is terminal.")]
            return {"queued": queued, "run": finished, "next_steps": next_steps}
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
def export_job_results(job_id: int, format: Literal["csv", "json"] = "csv", workspace: Optional[str] = None) -> Dict[str, Any]:
    """Export the latest run's selected results as csv or json text."""
    if format not in ("csv", "json"):
        _tool_error("format must be csv or json.", "validation_error", field="format", expected=["csv", "json"], retryable=False)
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


def _register_guidance_resources() -> None:
    def register(uri: str, title: str, description: str, text_fn):
        @mcp.resource(uri, name=uri.split("/")[-1], title=title, description=description, mime_type="text/markdown")
        def _resource() -> str:
            return text_fn()

        return _resource

    for uri, meta in GUIDE_RESOURCES.items():
        register(uri, meta["title"], meta["description"], lambda text=meta["text"]: text)

    register(
        "wraith://capabilities",
        "Capabilities and schemas",
        "Supported extractors, transforms, formats, limits, egress modes, workflow step types, examples and guide URIs.",
        lambda: json.dumps(capability_catalog(), ensure_ascii=False, indent=2),
    )

    for name, example in EXAMPLES.items():
        uri = f"wraith://examples/{name.replace('_', '-')}"
        register(uri, f"Example: {name}", f"Complete example configuration for {name}.", lambda value=example: value)


_register_guidance_resources()


@mcp.prompt(name="build_scraper", title="Build a scraper", description="Guide the agent through building, validating, probing, sampling and running a Wraith source and job.")
def build_scraper_prompt(url: str = "", goal: str = "", egress_mode: str = "") -> List[Dict[str, str]]:
    return [{
        "role": "user",
        "content": (
            "Build a Wraith source and job using the canonical flow in wraith://guide/canonical-flow.\n"
            f"Target URL: {url or '(not provided - ask the operator if needed)'}\n"
            f"Goal: {goal or '(collect the item listing and relevant fields)'}\n"
            f"Requested access mode: {egress_mode or '(not specified - ask the operator whether to use Tor, proxy pool, or direct before creating the source)'}\n\n"
            "Start with wraith_overview and wraith_capabilities, then inspect the page with fetch_page/browser_render and analyze_page. "
            "Call validate_recipe and probe_recipe before create_source, pass egress_mode explicitly, refresh a sample and verify it is non-zero and fresh, "
            "validate and preview the workflow, then create and run the job. Do not create or delete channels/resources unless requested."
        ),
    }]


@mcp.prompt(name="fix_recipe", title="Fix a recipe", description="Diagnose and repair a recipe using validation results, probe output and transform capabilities.")
def fix_recipe_prompt(recipe: str = "", url: str = "", errors: str = "") -> List[Dict[str, str]]:
    return [{
        "role": "user",
        "content": (
            "Fix this Wraith source recipe. Read wraith://guide/recipes, wraith://guide/transforms, wraith://guide/formats and wraith://capabilities first.\n"
            f"Target URL: {url or '(unknown)'}\n"
            f"Known errors: {errors or '(none supplied)'}\n"
            f"Recipe:\n{recipe or '(paste recipe)'}\n\n"
            "Call validate_recipe and fix errors first, then probe_recipe against the URL. Use only supported extractors, transforms and extract_lines options. "
            "If the site is JavaScript-heavy use engine=browser. Never hardcode format-specific parsing outside recipe configuration. Show the corrected recipe and validation/probe evidence."
        ),
    }]


@mcp.prompt(name="review_workflow", title="Review a workflow", description="Validate and preview a collection-only Wraith workflow and explain step counts, warnings and stale samples.")
def review_workflow_prompt(workflow: str = "", source_ids: str = "") -> List[Dict[str, str]]:
    return [{
        "role": "user",
        "content": (
            "Review this Wraith workflow. Read wraith://guide/workflows and wraith://capabilities first.\n"
            f"Source IDs: {source_ids or '(ask or list sources)'}\n"
            f"Workflow:\n{workflow or '(paste workflow)'}\n\n"
            "Call validate_workflow, check suggestions (filter, dedupe, bounded limit, avoid unnecessary Python; type: ai is not supported), "
            "then call preview_workflow against fresh source samples. Report per-step in/out counts, duplicates, final count, warnings, sample freshness and any recommended edits."
        ),
    }]


@mcp.prompt(name="troubleshoot_run", title="Troubleshoot a run", description="Investigate a failed, partial or timed-out run and recommend the next concrete fix.")
def troubleshoot_run_prompt(job_id: str = "", run_id: str = "") -> List[Dict[str, str]]:
    return [{
        "role": "user",
        "content": (
            "Troubleshoot this Wraith job run. Read wraith://guide/canonical-flow and the relevant guide resource.\n"
            f"Job ID: {job_id or '(not provided)'}\n"
            f"Run ID: {run_id or '(not provided)'}\n\n"
            "Call get_job/get_run/list_runs, inspect per-source outcomes, warnings, errors and workflow step stats. "
            "If a source sample is missing or stale, refresh it and re-preview. If a recipe selector or archive config failed, validate/probe a corrected recipe. "
            "Report the root cause, concrete fix and the next tool calls; retry only when the failure is transient."
        ),
    }]


def main() -> None:
    asyncio.run(mcp.run_stdio_async())


if __name__ == "__main__":
    main()
