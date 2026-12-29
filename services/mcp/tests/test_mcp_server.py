from wraith_mcp.server import mcp


def test_mcp_server_exposes_tools():
    names = {tool.name for tool in mcp._tool_manager.list_tools()}
    for expected in (
        "list_sources", "fetch_page", "browser_render", "analyze_page", "probe_recipe", "inspect_dom",
        "validate_workflow", "preview_workflow", "run_job", "wait_for_run", "list_runs", "get_run",
        "list_job_results", "export_job_results", "queue_status",
    ):
        assert expected in names


def test_remote_mcp_requires_account_token():
    from fastapi.testclient import TestClient
    from wraith_mcp.remote import create_remote_app

    app = create_remote_app()
    with TestClient(app, base_url="http://localhost") as client:
        health = client.get("/healthz")
        assert health.status_code == 200
        assert health.json()["configured"] is True
        assert health.json()["transport"] == "streamable-http"
        assert health.json()["auth"] == "account-token"

        missing = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        assert missing.status_code == 401
        assert missing.headers.get("www-authenticate", "").startswith("Bearer")
        assert "resource_metadata=" in missing.headers["www-authenticate"]

        metadata = client.get("/.well-known/oauth-protected-resource")
        assert metadata.status_code == 200
        body = metadata.json()
        assert body["resource"].endswith("/mcp")
        assert body["authorization_servers"]
        assert body["bearer_methods_supported"] == ["header"]
        assert "workspace:read" in body["scopes_supported"]

        # Legacy shared/server tokens are not accepted; only account tokens.
        legacy = client.post(
            "/mcp",
            headers={"Authorization": "Bearer wrong"},
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
        )
        assert legacy.status_code == 401

        not_mcp = client.get("/api/other")
        assert not_mcp.status_code == 404


def test_remote_mcp_forwards_verified_actor(monkeypatch):
    import wraith_mcp.remote as remote
    from fastapi.testclient import TestClient

    seen = {}

    def fake_verify(self, supplied):
        if supplied == "wraith_pat_viewer":
            return {"user": "viewer1", "role": "viewer", "permissions": ["workspace:read"]}
        if supplied == "wraith_pat_operator":
            return {"user": "op1", "role": "operator", "permissions": ["workspace:read", "sources:write"]}
        return None

    monkeypatch.setattr(remote.RemoteMCPAuthMiddleware, "_verify_personal_token", fake_verify)
    app = remote.create_remote_app()
    with TestClient(app, base_url="http://localhost") as client:
        # A viewer token is accepted at the gateway; API-side RBAC enforces tools.
        viewer = client.post(
            "/mcp",
            headers={"Authorization": "Bearer wraith_pat_viewer"},
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
        )
        assert viewer.status_code not in (401, 403)
        rejected = client.post(
            "/mcp",
            headers={"Authorization": "Bearer wraith_pat_unknown"},
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
        )
        assert rejected.status_code == 401


def test_mcp_tools_include_full_build_and_cleanup_surface():
    names = {tool.name for tool in mcp._tool_manager.list_tools()}
    for expected in ("create_source", "refresh_sample", "create_job", "run_job", "delete_source", "delete_job"):
        assert expected in names


def test_remote_mcp_requires_https_when_enabled():
    from fastapi.testclient import TestClient
    from wraith_mcp.remote import create_remote_app

    app = create_remote_app(require_https=True)
    with TestClient(app, base_url="http://localhost") as plain:
        health = plain.get("/healthz")
        assert health.status_code == 200
        assert health.json()["require_https"] is True

        blocked = plain.post(
            "/mcp",
            headers={"Authorization": "Bearer wraith_pat_someone"},
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
        )
        assert blocked.status_code == 403
        assert "HTTPS" in blocked.json()["detail"]

        proxied = plain.post(
            "/mcp",
            headers={"Authorization": "Bearer wraith_pat_someone", "X-Forwarded-Proto": "https"},
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
        )
        assert proxied.status_code == 401

        bad_token = plain.post(
            "/mcp",
            headers={"Authorization": "Bearer wrong", "X-Forwarded-Proto": "https"},
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
        )
        assert bad_token.status_code == 401


def _modern_headers(token="wraith_pat_viewer", method="tools/list", tool_name=None):
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": "2026-07-28",
        "Mcp-Method": method,
    }
    if tool_name:
        headers["Mcp-Name"] = tool_name
    return headers


def _modern_meta():
    return {
        "io.modelcontextprotocol/protocolVersion": "2026-07-28",
        "io.modelcontextprotocol/clientInfo": {"name": "pytest", "version": "1.0"},
        "io.modelcontextprotocol/clientCapabilities": {},
    }


def _modern_body(method="tools/list", params=None, req_id=1):
    payload = params if params is not None else {"_meta": _modern_meta()}
    return {"jsonrpc": "2.0", "id": req_id, "method": method, "params": payload}


def test_remote_mcp_supports_modern_stateless_protocol(monkeypatch):
    import wraith_mcp.remote as remote
    from fastapi.testclient import TestClient

    monkeypatch.setattr(remote.RemoteMCPAuthMiddleware, "_verify_personal_token", lambda self, supplied: {"user": "u", "role": "viewer", "permissions": ["workspace:read"], "user_id": 1} if supplied == "wraith_pat_modern" else None)
    app = remote.create_remote_app()
    with TestClient(app, base_url="http://localhost") as client:
        discover = client.post(
            "/mcp",
            headers=_modern_headers("wraith_pat_modern", "server/discover"),
            json=_modern_body("server/discover"),
        )
        assert discover.status_code == 200, discover.text
        result = discover.json()["result"]
        assert "2026-07-28" in result["supportedVersions"]
        assert "mcp-session-id" not in discover.headers
        listed = client.post(
            "/mcp",
            headers=_modern_headers("wraith_pat_modern", "tools/list"),
            json=_modern_body("tools/list"),
        )
        assert listed.status_code == 200, listed.text
        assert len(listed.json()["result"]["tools"]) == 38


def test_remote_mcp_validates_origin_and_host(monkeypatch):
    import wraith_mcp.remote as remote
    from fastapi.testclient import TestClient

    monkeypatch.setattr(remote.RemoteMCPAuthMiddleware, "_verify_personal_token", lambda self, supplied: {"user": "u", "role": "viewer", "permissions": ["workspace:read"], "user_id": 1} if supplied == "wraith_pat_viewer" else None)
    app = remote.create_remote_app()
    with TestClient(app, base_url="http://localhost") as client:
        body = _modern_body("tools/list")
        good = client.post("/mcp", headers=_modern_headers(), json=body)
        assert good.status_code == 200
        bad_origin = client.post("/mcp", headers={**_modern_headers(), "Origin": "https://evil.example"}, json=body)
        assert bad_origin.status_code == 403
        bad_host = client.post("/mcp", headers={**_modern_headers(), "Host": "evil.example"}, json=body)
        assert bad_host.status_code == 421


def test_remote_mcp_rate_limits_authenticated_requests(monkeypatch):
    import wraith_mcp.remote as remote
    from fastapi.testclient import TestClient

    monkeypatch.setenv("WRAITH_MCP_RATE_LIMIT", "2")
    monkeypatch.setattr(remote.RemoteMCPAuthMiddleware, "_verify_personal_token", lambda self, supplied: {"user": "u", "role": "viewer", "permissions": ["workspace:read"], "user_id": 1} if supplied == "wraith_pat_viewer" else None)
    app = remote.create_remote_app()
    with TestClient(app, base_url="http://localhost") as client:
        body = _modern_body("tools/list")
        first = client.post("/mcp", headers=_modern_headers(), json=body)
        second = client.post("/mcp", headers=_modern_headers(), json=body)
        third = client.post("/mcp", headers=_modern_headers(), json=body)
        assert first.status_code == 200 and second.status_code == 200
        assert third.status_code == 429
        assert int(third.headers.get("retry-after", "0")) >= 1
        # Public health checks are not part of the authenticated rate limit.
        assert client.get("/healthz").status_code == 200


def test_mcp_tools_expose_safety_annotations():
    tools = {tool.name: tool for tool in mcp._tool_manager.list_tools()}
    assert all(tool.annotations is not None for tool in tools.values())
    fetch = tools["fetch_page"].annotations
    assert fetch.read_only_hint is True
    assert fetch.destructive_hint is False
    assert fetch.open_world_hint is True
    listing = tools["list_sources"].annotations
    assert listing.read_only_hint is True and listing.open_world_hint is False
    create = tools["create_source"].annotations
    assert create.read_only_hint is False and create.destructive_hint is False
    for name in ("delete_source", "delete_job", "delete_channel", "rotate_channel_secret"):
        annotation = tools[name].annotations
        assert annotation.read_only_hint is False
        assert annotation.destructive_hint is True
    assert tools["run_job"].annotations.open_world_hint is True


def test_remote_mcp_allows_configured_public_origin_and_host(monkeypatch):
    import wraith_mcp.remote as remote
    from fastapi.testclient import TestClient

    monkeypatch.setenv("WRAITH_MCP_PUBLIC_URL", "https://wraith.example.com/mcp")
    monkeypatch.setenv("WRAITH_PUBLIC_URL", "https://wraith.example.com")
    monkeypatch.setattr(remote.RemoteMCPAuthMiddleware, "_verify_personal_token", lambda self, supplied: {"user": "u", "role": "viewer", "permissions": ["workspace:read"], "user_id": 1} if supplied == "wraith_pat_viewer" else None)
    app = remote.create_remote_app()
    body = _modern_body("tools/list")
    with TestClient(app, base_url="https://wraith.example.com") as client:
        allowed = client.post("/mcp", headers={**_modern_headers(), "Origin": "https://wraith.example.com"}, json=body)
        assert allowed.status_code == 200, allowed.text
        bad_origin = client.post("/mcp", headers={**_modern_headers(), "Origin": "https://evil.example"}, json=body)
        assert bad_origin.status_code == 403
        bad_host = client.post("/mcp", headers={**_modern_headers(), "Host": "evil.example"}, json=body)
        assert bad_host.status_code == 421


def test_remote_mcp_enforces_workspace_scoped_tokens(monkeypatch):
    import wraith_mcp.remote as remote
    from starlette.testclient import TestClient

    async def inner(scope, receive, send):
        if scope["type"] == "lifespan":
            while True:
                message = await receive()
                if message["type"] == "lifespan.startup":
                    await send({"type": "lifespan.startup.complete"})
                elif message["type"] == "lifespan.shutdown":
                    await send({"type": "lifespan.shutdown.complete"})
                    return
        forwarded = dict(scope.get("headers", [])).get(b"x-wraith-workspace", b"").decode()
        body = b"ok"
        await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"text/plain"), (b"x-forwarded-workspace", forwarded.encode())]})
        await send({"type": "http.response.body", "body": body})

    def fake_verify(self, supplied):
        if supplied == "wraith_pat_scoped":
            return {"user": "u", "user_id": 1, "role": "operator", "permissions": ["workspace:read", "sources:write"], "workspace_id": 2, "active_workspace_id": 2, "workspace_ids": [1, 2]}
        if supplied == "wraith_pat_all":
            return {"user": "u", "user_id": 1, "role": "operator", "permissions": ["workspace:read", "sources:write"], "workspace_id": None, "active_workspace_id": 1, "workspace_ids": [1, 2]}
        return None

    monkeypatch.setattr(remote.RemoteMCPAuthMiddleware, "_verify_personal_token", fake_verify)
    app = remote.RemoteMCPAuthMiddleware(inner, api_url="http://api.invalid", internal_token="internal")

    with TestClient(app, base_url="http://localhost") as client:
        # A workspace-scoped token always forwards its workspace and rejects a conflicting client header.
        ok = client.post("/mcp", headers={"Authorization": "Bearer wraith_pat_scoped", "X-Wraith-Workspace": "2"})
        assert ok.status_code == 200 and ok.headers["x-forwarded-workspace"] == "2"
        implicit = client.post("/mcp", headers={"Authorization": "Bearer wraith_pat_scoped"})
        assert implicit.status_code == 200 and implicit.headers["x-forwarded-workspace"] == "2"
        conflict = client.post("/mcp", headers={"Authorization": "Bearer wraith_pat_scoped", "X-Wraith-Workspace": "1"})
        assert conflict.status_code == 403

        # An all-workspaces token can choose an accessible workspace and cannot escape its workspace list.
        selected = client.post("/mcp", headers={"Authorization": "Bearer wraith_pat_all", "X-Wraith-Workspace": "2"})
        assert selected.status_code == 200 and selected.headers["x-forwarded-workspace"] == "2"
        default = client.post("/mcp", headers={"Authorization": "Bearer wraith_pat_all"})
        assert default.status_code == 200 and default.headers["x-forwarded-workspace"] == "1"
        denied = client.post("/mcp", headers={"Authorization": "Bearer wraith_pat_all", "X-Wraith-Workspace": "99"})
        assert denied.status_code == 403


def test_remote_mcp_serves_guidance_resources_and_prompts_modern_protocol(monkeypatch):
    import wraith_mcp.remote as remote
    from fastapi.testclient import TestClient

    monkeypatch.setattr(remote.RemoteMCPAuthMiddleware, "_verify_personal_token", lambda self, supplied: {"user": "u", "role": "viewer", "permissions": ["workspace:read"], "user_id": 1} if supplied == "wraith_pat_modern" else None)
    app = remote.create_remote_app()
    with TestClient(app, base_url="http://localhost") as client:
        for method, params in (("resources/list", {}), ("prompts/list", {})):
            response = client.post(
                "/mcp",
                headers=_modern_headers("wraith_pat_modern", method),
                json=_modern_body(method, {**params, "_meta": _modern_meta()}),
            )
            assert response.status_code == 200, response.text
            result = response.json()["result"]
            assert "resources" in result if method == "resources/list" else "prompts" in result
        read = client.post(
            "/mcp",
            headers={**_modern_headers("wraith_pat_modern", "resources/read"), "Mcp-Name": "wraith://guide/canonical-flow"},
            json=_modern_body("resources/read", {"uri": "wraith://guide/canonical-flow", "_meta": _modern_meta()}),
        )
        assert read.status_code == 200, read.text
        assert "create_source" in read.json()["result"]["contents"][0]["text"]
        prompt = client.post(
            "/mcp",
            headers={**_modern_headers("wraith_pat_modern", "prompts/get"), "Mcp-Name": "build_scraper"},
            json=_modern_body("prompts/get", {"name": "build_scraper", "arguments": {"url": "https://example.com"}, "_meta": _modern_meta()}),
        )
        assert prompt.status_code == 200, prompt.text
        assert "canonical" in prompt.json()["result"]["messages"][0]["content"]["text"]
