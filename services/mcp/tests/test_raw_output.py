import json

import pytest
from mcp.server.mcpserver.exceptions import ToolError


class FakeAPI:
    def get(self, path, timeout=None):
        if path.startswith("/api/v1/items"):
            return {"items": [{"id": 1, "title": "Verpleegkundige", "content": "Raw body text", "fields": {"salary_range": "€ 4.000 - € 5.000"}}]}
        if path.startswith("/api/v1/sources"):
            return {"source": {"id": 2, "name": "Example"}, "sample": {"items": [{"title": "Raw sample title", "content": "Raw sample body"}]}}
        return {"ok": True}

    def post(self, path, payload=None, timeout=None):
        if path == "/api/v1/pages/fetch":
            return {"url": "https://example.com", "status_code": 200, "title": "Raw page title", "text": "Raw page body", "html": "<h1>Raw HTML</h1>"}
        return {"ok": True}

    def patch(self, path, payload=None, timeout=None):
        return {"ok": True}

    def delete(self, path, timeout=None):
        return {"ok": True}


def test_mcp_tools_pass_through_raw_page_content(monkeypatch):
    import wraith_mcp.server as server

    monkeypatch.setattr(server, "_api", lambda: FakeAPI())
    page = server.fetch_page("https://example.com", include_html=True)
    assert page["title"] == "Raw page title"
    assert page["text"] == "Raw page body"
    assert page["html"] == "<h1>Raw HTML</h1>"


def test_mcp_tools_pass_through_item_and_sample_values(monkeypatch):
    import wraith_mcp.server as server

    monkeypatch.setattr(server, "_api", lambda: FakeAPI())
    items = server.list_items()
    assert items["items"][0]["title"] == "Verpleegkundige"
    assert items["items"][0]["content"] == "Raw body text"
    assert items["items"][0]["fields"]["salary_range"] == "€ 4.000 - € 5.000"
    source = server.get_source(2)
    assert source["sample"]["items"][0]["title"] == "Raw sample title"
    assert source["sample"]["items"][0]["content"] == "Raw sample body"


def test_mcp_uses_plain_api_client(monkeypatch):
    import wraith_mcp.server as server
    from wraith_core.api_client import WraithAPI

    monkeypatch.setenv("WRAITH_API_INTERNAL_URL", "http://api:8000")
    monkeypatch.setenv("WRAITH_INTERNAL_TOKEN", "internal")
    api = server._api()
    assert isinstance(api, WraithAPI)
    assert not hasattr(api, "_inner")


def test_clean_error_hides_infrastructure_details():
    from wraith_mcp.errors import clean_error

    for raw in [
        "RuntimeError: API POST /api/v1/pages/fetch -> HTTP 400: {\"detail\":\"Could not fetch the page: EgressError: All egress attempts failed for https://x/: Tor is unavailable and fallbacks are disabled\"}",
        "EgressError: SOCKSHTTPSConnectionPool(host='x', port=443): SSLError(SSLEOFError)",
        "RuntimeError: No anonymity route available",
        "Error: Page.goto: net::ERR_CONNECTION_CLOSED at https://example.com/",
    ]:
        cleaned = clean_error(raw)
        lowered = cleaned.lower()
        assert "tor" not in lowered and "socks" not in lowered and "egress" not in lowered
        assert "reached anonymously" in lowered
    assert "not allowed" in clean_error("UnsafeTargetError: private address")
    assert "account role" in clean_error("HTTP 403: Requires operator role.")


def test_error_category_maps_api_details_without_exposing_internals():
    from wraith_mcp.errors import clean_error, error_category

    timeout = 'RuntimeError: API POST /api/v1/pages/fetch -> HTTP 400: {"detail":{"message":"Timed out","error_type":"timeout"}}'
    assert error_category(timeout) == "timeout"
    assert "anonymously" in clean_error(timeout)
    assert "/api/" not in clean_error(timeout)

    validation = 'RuntimeError: API POST /api/v1/sources -> HTTP 400: {"detail":"Name is required."}'
    assert error_category(validation) == "validation_error"
    assert "Name is required." in clean_error(validation)
    assert "/api/" not in clean_error(validation)

    conflict = 'RuntimeError: API POST /api/v1/sources -> HTTP 409: {"detail":"A source with that name already exists."}'
    assert error_category(conflict) == "conflict"
    assert clean_error(conflict) == "Something with that name already exists."


def test_create_source_prompts_for_explicit_access_mode(monkeypatch):
    import wraith_mcp.server as server

    class ExplodingAPI(FakeAPI):
        def post(self, path, payload=None):
            raise AssertionError("create_source must not call the API without explicit egress_mode")

    monkeypatch.setattr(server, "_api", lambda: ExplodingAPI())
    with pytest.raises(ToolError) as missing:
        server.create_source("Example", "https://example.com", "steps: []")
    result = json.loads(str(missing.value))
    assert result["ok"] is False
    assert result["error_type"] == "validation_error"
    assert "Ask the operator which access mode" in result["error"]
    with pytest.raises(ToolError) as invalid:
        server.create_source("Example", "https://example.com", "steps: []", egress_mode="hybrid")
    bad = json.loads(str(invalid.value))
    assert bad["ok"] is False and "tor, proxies or direct" in bad["error"]


def test_run_job_sends_explicit_reprocess_flag(monkeypatch):
    import wraith_mcp.server as server

    recorded = []

    class RecordingAPI(FakeAPI):
        def get(self, path, timeout=None):
            if path.startswith("/api/v1/runs"):
                return {"runs": []}
            return super().get(path, timeout=timeout)

        def post(self, path, payload=None, timeout=None):
            recorded.append((path, payload))
            return {"ok": True, "status": "queued"}

    monkeypatch.setattr(server, "_api", lambda: RecordingAPI())
    out = server.run_job(42, wait=False, reprocess_existing=False)
    assert out["ok"] is True
    assert recorded[0][0] == "/api/v1/jobs/42/run"
    assert recorded[0][1]["reprocess_existing"] is False
    assert recorded[0][1]["idempotency_key"].startswith("mcp:")


def test_mcp_tools_expose_structured_output_schemas():
    from wraith_mcp.server import mcp

    tools = mcp._tool_manager.list_tools()
    assert len(tools) == 37
    for tool in tools:
        assert tool.output_schema and tool.output_schema.get("type") == "object"
        assert tool.fn.__annotations__.get("return") == "Dict[str, Any]"


def test_run_job_wait_correlates_idempotency_key_and_treats_cancelled_as_terminal(monkeypatch):
    import wraith_mcp.server as server

    posted = []

    class RunAPI(FakeAPI):
        def __init__(self):
            self.run = None
            self.polls = 0

        def post(self, path, payload=None, timeout=None):
            posted.append((path, payload))
            self.run = {
                "id": 77,
                "job_id": 42,
                "status": "running",
                "idempotency_key": payload["idempotency_key"],
            }
            return {"ok": True, "status": "queued", "idempotency_key": payload["idempotency_key"]}

        def get(self, path, timeout=None):
            if path.startswith("/api/v1/runs?"):
                assert "idempotency_key=" in path
                # An unrelated newer run must never be selected as this request's run.
                return {"runs": [
                    {"id": 999, "status": "success", "idempotency_key": "other"},
                    self.run,
                ]}
            if path == "/api/v1/runs/77":
                self.polls += 1
                if self.polls == 1:
                    return {"run": {**self.run, "status": "running"}}
                return {"run": {**self.run, "status": "cancelled", "warnings": ["Cancelled by operator."]}}
            return super().get(path, timeout=timeout)

    api = RunAPI()
    monkeypatch.setattr(server, "_api", lambda: api)
    result = server.run_job(42, wait=True, timeout=5)
    assert result["run"]["id"] == 77
    assert result["run"]["status"] == "cancelled"
    assert "timed_out" not in result["run"]
    key = result["queued"]["idempotency_key"]
    assert posted == [("/api/v1/jobs/42/run", {"reprocess_existing": True, "idempotency_key": key})]


def test_run_job_wait_timeout_returns_clear_marker(monkeypatch):
    import wraith_mcp.server as server

    class RunningAPI(FakeAPI):
        def get(self, path, timeout=None):
            if path.startswith("/api/v1/runs/9"):
                return {"run": {"id": 9, "status": "running", "idempotency_key": "k"}}
            return super().get(path, timeout=timeout)

    result = server._wait_for_run(RunningAPI(), 9, timeout=1)
    assert result["status"] == "running"
    assert result["timed_out"] is True


def test_mcp_sanitizes_run_errors_and_warnings_in_payloads(monkeypatch):
    import wraith_mcp.server as server

    raw_run = {
        "id": 9,
        "status": "error",
        "error": "ProxyError: SOCKS5 proxy.internal:9050 failed for http://user:secret@proxy",
        "warnings": ["EgressError: All egress attempts failed", "Upstream step returned HTTP 503 while fetching the page."],
        "sources": [{"source_id": 1, "status": "error", "error": "Tor is unavailable and fallbacks are disabled"}],
    }

    class LeakingAPI(FakeAPI):
        def get(self, path, timeout=None):
            if path == "/api/v1/runs/9":
                return {"run": raw_run}
            if path.startswith("/api/v1/runs"):
                return {"runs": [raw_run]}
            if path == "/api/v1/jobs/5":
                return {"job": {"id": 5, "latest_run": raw_run}, "runs": [raw_run]}
            return super().get(path, timeout=timeout)

    monkeypatch.setattr(server, "_api", lambda: LeakingAPI())
    for payload in (server.get_run(9), server.list_runs(), server.get_job(5)):
        text = json.dumps(payload).lower()
        assert "proxy" not in text and "socks" not in text and "tor " not in text and "egress" not in text
        assert "HTTP 503" in json.dumps(payload)
    assert server.get_run(9)["run"]["error"].startswith("The run could not be completed")


def test_mcp_tool_failure_is_mcp_tool_error(monkeypatch):
    import wraith_mcp.server as server

    class FailingAPI(FakeAPI):
        def post(self, path, payload=None, timeout=None):
            raise RuntimeError('API POST /api/v1/pages/fetch -> HTTP 400: {"detail":"EgressError: SOCKS5 proxy failed"}')

    monkeypatch.setattr(server, "_api", lambda: FailingAPI())
    with pytest.raises(ToolError) as error:
        server.fetch_page("https://example.com")
    text = str(error.value)
    assert "socks" not in text.lower() and "egress" not in text.lower()
    assert "anonymously" in text


def test_mcp_call_tool_returns_structured_content(monkeypatch):
    import asyncio
    import wraith_mcp.server as server

    monkeypatch.setattr(server, "_api", lambda: FakeAPI())
    result = asyncio.run(server.mcp.call_tool("fetch_page", {"url": "https://example.com", "include_html": True}))
    assert result.is_error is False
    structured = result.structured_content
    payload = structured.get("result", structured) if isinstance(structured, dict) else structured
    assert payload["text"] == "Raw page body"
    assert "Raw page body" in result.content[0].text
