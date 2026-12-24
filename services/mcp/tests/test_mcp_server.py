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
    with TestClient(app) as client:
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
    with TestClient(app) as client:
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
    with TestClient(app, base_url="http://testserver") as plain:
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
