import json


class FakeAPI:
    def get(self, path):
        if path.startswith("/api/v1/items"):
            return {"items": [{"id": 1, "title": "Verpleegkundige", "content": "Raw body text", "fields": {"salary_range": "€ 4.000 - € 5.000"}}]}
        if path.startswith("/api/v1/sources"):
            return {"source": {"id": 2, "name": "Example"}, "sample": {"items": [{"title": "Raw sample title", "content": "Raw sample body"}]}}
        return {"ok": True}

    def post(self, path, payload=None):
        if path == "/api/v1/pages/fetch":
            return {"url": "https://example.com", "status_code": 200, "title": "Raw page title", "text": "Raw page body", "html": "<h1>Raw HTML</h1>"}
        return {"ok": True}

    def patch(self, path, payload=None):
        return {"ok": True}

    def delete(self, path):
        return {"ok": True}


def test_mcp_tools_pass_through_raw_page_content(monkeypatch):
    import wraith_mcp.server as server

    monkeypatch.setattr(server, "_api", lambda: FakeAPI())
    page = json.loads(server.fetch_page("https://example.com", include_html=True))
    assert page["title"] == "Raw page title"
    assert page["text"] == "Raw page body"
    assert page["html"] == "<h1>Raw HTML</h1>"


def test_mcp_tools_pass_through_item_and_sample_values(monkeypatch):
    import wraith_mcp.server as server

    monkeypatch.setattr(server, "_api", lambda: FakeAPI())
    items = json.loads(server.list_items())
    assert items["items"][0]["title"] == "Verpleegkundige"
    assert items["items"][0]["content"] == "Raw body text"
    assert items["items"][0]["fields"]["salary_range"] == "€ 4.000 - € 5.000"
    source = json.loads(server.get_source(2))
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
    result = json.loads(server.create_source("Example", "https://example.com", "steps: []"))
    assert result["ok"] is False
    assert result["error_type"] == "validation_error"
    assert "Ask the operator which access mode" in result["error"]
    bad = json.loads(server.create_source("Example", "https://example.com", "steps: []", egress_mode="hybrid"))
    assert bad["ok"] is False and "tor, proxies or direct" in bad["error"]


def test_run_job_sends_explicit_reprocess_flag(monkeypatch):
    import wraith_mcp.server as server

    recorded = []

    class RecordingAPI(FakeAPI):
        def get(self, path):
            if path.startswith("/api/v1/runs"):
                return {"runs": []}
            return super().get(path)

        def post(self, path, payload=None):
            recorded.append((path, payload))
            return {"ok": True, "status": "queued"}

    monkeypatch.setattr(server, "_api", lambda: RecordingAPI())
    out = json.loads(server.run_job(42, wait=False, reprocess_existing=False))
    assert out["ok"] is True
    assert recorded == [("/api/v1/jobs/42/run", {"reprocess_existing": False})]
