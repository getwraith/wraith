import asyncio
import json

import pytest
from mcp.server.mcpserver.exceptions import ToolError


class GuidanceAPI:
    def __init__(self, source=None, sample=None, recipe_result=None, workflow_result=None):
        self.source = source or {"source": {"id": 1, "name": "Example", "updated_at": "2026-01-02T00:00:00Z"}, "sample": sample}
        self.recipe_result = recipe_result or {"ok": True, "recipe": {}, "errors": []}
        self.workflow_result = workflow_result or {"ok": True, "workflow": {}, "errors": []}
        self.calls = []

    def get(self, path, timeout=None):
        self.calls.append(("GET", path))
        if path == "/api/v1/sources":
            return {"sources": [{"id": 1, "name": "Example", "updated_at": "2026-01-02T00:00:00Z"}]}
        if path.startswith("/api/v1/sources/"):
            return self.source
        if path == "/api/v1/jobs/5":
            return {"job": {"id": 5, "source_ids": [1]}}
        return {"ok": True}

    def post(self, path, payload=None, timeout=None):
        self.calls.append(("POST", path, payload))
        if path == "/api/v1/recipes/validate":
            return self.recipe_result
        if path == "/api/v1/workflows/validate":
            return self.workflow_result
        if path == "/api/v1/sources":
            return {"source": {"id": 1, "name": "Example"}}
        if path.endswith("/sample/refresh"):
            return {"sample": {"count": 3}}
        if path in ("/api/v1/workflows/preview", "/api/v1/jobs/5/preview"):
            return {"ok": True, "warnings": []}
        if path == "/api/v1/jobs":
            return {"job": {"id": 5}}
        return {"ok": True}

    def patch(self, path, payload=None, timeout=None):
        return {"source": {"id": 1}} if "/sources/" in path else {"job": {"id": 5}}


def test_guidance_resources_and_prompts_are_registered():
    import wraith_mcp.server as server

    resources = {str(item.uri) for item in asyncio.run(server.mcp.list_resources())}
    for expected in (
        "wraith://guide/canonical-flow", "wraith://guide/recipes", "wraith://guide/transforms",
        "wraith://guide/workflows", "wraith://guide/formats", "wraith://guide/egress",
        "wraith://guide/delivery", "wraith://capabilities", "wraith://examples/http-recipe",
        "wraith://examples/workflow",
    ):
        assert expected in resources
    prompts = {item.name for item in asyncio.run(server.mcp.list_prompts())}
    assert prompts == {"build_scraper", "fix_recipe", "review_workflow", "troubleshoot_run"}
    guide = asyncio.run(server.mcp.read_resource("wraith://guide/canonical-flow"))
    assert "create_source" in guide[0].content
    caps = json.loads(asyncio.run(server.mcp.read_resource("wraith://capabilities"))[0].content)
    assert "extract_lines" in caps["transforms"]
    prompt = asyncio.run(server.mcp.get_prompt("build_scraper", {"url": "https://example.com", "goal": "collect"}))
    assert "canonical" in prompt.messages[0].content.text


def test_capabilities_tool_exposes_schemas(monkeypatch):
    import wraith_mcp.server as server

    monkeypatch.setattr(server, "_api", lambda: GuidanceAPI())
    payload = server.wraith_capabilities()
    assert payload["capability_version"]
    assert "extract_lines" in payload["transforms"]
    assert "pattern" in payload["transforms"]["extract_lines"]["option_schema"]
    assert "files_limits" in payload
    assert "tor" in payload["egress"]["modes"]
    assert payload["examples"]


def test_validate_recipe_coaching_rules(monkeypatch):
    import wraith_mcp.server as server

    recipe = "extractor: feed\nfeed:\n  url: https://example.com/feed.xml\n  fields:\n    title: title\n"
    monkeypatch.setattr(server, "_api", lambda: GuidanceAPI(recipe_result={"ok": True, "recipe": {"extractor": "feed", "feed": {"url": "https://example.com/feed.xml", "fields": {"title": "title"}}}, "errors": []}))
    payload = server.validate_recipe(recipe)
    assert payload["normalized_recipe"]["extractor"] == "feed"
    codes = {item["code"] for item in payload["suggestions"]}
    assert "feed_max_items" in codes and "feed_missing_url" in codes
    assert "docs_resource" in payload and "available_transforms" in payload


def test_validate_recipe_flags_archive_and_removed_transform(monkeypatch):
    import wraith_mcp.server as server

    recipe = "steps:\n  - goto: /\nextract:\n  item: article\nfiles:\n  url: https://example.com/a.zip\n  content:\n    transform: tex_comments\n"
    monkeypatch.setattr(server, "_api", lambda: GuidanceAPI(recipe_result={"ok": False, "errors": ["Unknown transform tex_comments"]}))
    payload = server.validate_recipe(recipe)
    codes = {item["code"] for item in payload["suggestions"]}
    assert "replaced_transform" in codes
    assert "archive_follow_false" in codes and "archive_throttle" in codes


def test_validate_workflow_coaching_rules(monkeypatch):
    import wraith_mcp.server as server

    workflow = "version: 1\nsteps:\n  - id: x\n    type: python\n    code: return item\ninputs:\n  max_items: 999\n"
    monkeypatch.setattr(server, "_api", lambda: GuidanceAPI(workflow_result={"ok": True, "workflow": {}, "errors": []}))
    payload = server.validate_workflow(workflow)
    codes = {item["code"] for item in payload["suggestions"]}
    assert "workflow_filter" in codes and "workflow_dedupe" in codes and "workflow_limit" in codes
    assert "workflow_python_sandbox" in codes and "workflow_limit_high" in codes
    assert payload["available_step_types"]


def test_mutation_responses_include_next_steps_and_sample_freshness(monkeypatch):
    import wraith_mcp.server as server

    stale = {"source": {"id": 1, "updated_at": "2026-01-03T00:00:00Z"}, "sample": {"id": 4, "count": 2, "created_at": "2026-01-01T00:00:00Z", "route": [], "warnings": []}}
    api = GuidanceAPI(source=stale)
    monkeypatch.setattr(server, "_api", lambda: api)
    created = server.create_source("Example", "https://example.com", "steps: []", egress_mode="tor")
    assert created["next_steps"][0]["tool"] == "refresh_sample"
    source = server.get_source(1)
    assert source["sample_state"]["stale"] is True
    listing = server.list_sources()
    assert listing["sources"][0]["sample_state"]["stale"] is True
    refreshed = server.refresh_sample(1)
    assert refreshed["ready"] is True and refreshed["next_steps"]
    preview = server.preview_workflow("version: 1\nsteps: []", [1])
    assert preview["sample_stale_sources"] == [1]
    assert preview["next_steps"][0]["tool"] == "refresh_sample"
    job = server.create_job("Job", [1], "version: 1\nsteps: []")
    assert job["suggestions"][0]["code"] == "job_source_stale_sample"
    assert job["next_steps"][0]["tool"] == "preview_job"
    job_preview = server.preview_job(5)
    assert job_preview["sample_stale_sources"] == [1]
    updated = server.update_source(1, recipe="steps: []")
    assert any(step["tool"] == "refresh_sample" for step in updated["next_steps"])
    updated_job = server.update_job(5, workflow="version: 1\nsteps: []")
    assert updated_job["next_steps"][0]["tool"] == "validate_workflow"


def test_tool_errors_include_remediation_metadata(monkeypatch):
    import wraith_mcp.server as server

    monkeypatch.setattr(server, "_api", lambda: GuidanceAPI())
    with pytest.raises(ToolError) as missing:
        server.create_source("Example", "https://example.com", "steps: []")
    payload = json.loads(str(missing.value))
    assert payload["field"] == "egress_mode"
    assert payload["expected"] == ["tor", "proxies", "direct"]
    assert payload["docs_resource"] == "wraith://guide/egress"
    assert payload["retryable"] is False
    assert payload["hint"]

    class FailingAPI(GuidanceAPI):
        def get(self, path, timeout=None):
            raise RuntimeError('API GET /api/v1/sources/9 -> HTTP 400: {"detail":{"message":"Timed out","error_type":"timeout"}}')

    monkeypatch.setattr(server, "_api", lambda: FailingAPI())
    with pytest.raises(ToolError) as timed_out:
        server.get_source(9)
    error = json.loads(str(timed_out.value))
    assert error["error_type"] == "timeout"
    assert error["retryable"] is True
    assert error["docs_resource"].startswith("wraith://guide/")
    assert "/api/" not in error["error"]
