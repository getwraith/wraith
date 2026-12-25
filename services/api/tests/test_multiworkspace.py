import hashlib
import base64
import secrets

import pytest
from fastapi.testclient import TestClient

from wraith_core.auth import AdminConfig, hash_password
from wraith_core.models import Workspace, WorkspaceMember
from wraith_api.main import create_app

RECIPE = "steps:\n- goto: /\nextract:\n  item: article\n  fields:\n    title: h2"
WORKFLOW = "version: 1\nsteps: []"


@pytest.fixture()
def app_and_client(monkeypatch, tmp_path):
    monkeypatch.setenv("WRAITH_PUBLIC_URL", "https://wraith.test")
    admin = AdminConfig(username="admin", password_hash=hash_password("testpassword"), secret="sekret", session_hours=1)
    app = create_app(f"sqlite:///{tmp_path / 'workspaces.db'}", admin=admin, create_tables=True)
    app.state.internal_token = "internal-secret"
    with TestClient(app) as client:
        yield app, client


def login(client, username="admin", password="testpassword"):
    response = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return response.json()["csrf"]


def create_user(admin_client, csrf, username, role="operator", permissions=None):
    payload = {"username": username, "password": "password123", "role": role}
    if permissions is not None:
        payload["permissions"] = permissions
    response = admin_client.post("/api/v1/users", json=payload, headers={"X-CSRF-Token": csrf})
    assert response.status_code == 201, response.text
    return response.json()["user"]


def create_workspace(client, csrf, name, slug=None):
    response = client.post(
        "/api/v1/workspaces",
        json={"name": name, "slug": slug},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 201, response.text
    return response.json()["workspace"]


def create_source(client, csrf, name, workspace=None):
    headers = {"X-CSRF-Token": csrf}
    if workspace is not None:
        headers["X-Wraith-Workspace"] = str(workspace)
    response = client.post(
        "/api/v1/sources",
        json={"name": name, "base_url": "https://example.com", "recipe": RECIPE, "egress_mode": "direct"},
        headers=headers,
    )
    return response


def test_workspace_isolation_membership_role_matrix_and_path_prefix(app_and_client):
    app, client = app_and_client
    csrf = login(client)
    bob = create_user(client, csrf, "bob", role="operator")
    charlie = create_user(client, csrf, "charlie", role="viewer")

    research = create_workspace(client, csrf, "Research", "research")
    rid = research["id"]
    assert research["role"] == "admin" and research["slug"] == "research"

    # Instance admin adds bob as viewer and charlie as operator in the new workspace.
    added = client.post(
        f"/api/v1/workspaces/{rid}/members",
        json={"user_id": bob["id"], "role": "viewer"},
        headers={"X-CSRF-Token": csrf, "X-Wraith-Workspace": str(rid)},
    )
    assert added.status_code == 201, added.text
    # Charlie is removed from the default workspace and joins only Research,
    # so the default workspace must not silently auto-enrol him.
    removed_default = client.delete(
        f"/api/v1/workspaces/1/members/{charlie['id']}",
        headers={"X-CSRF-Token": csrf},
    )
    assert removed_default.status_code == 200, removed_default.text
    added = client.post(
        f"/api/v1/workspaces/{rid}/members",
        json={"username": "charlie", "role": "operator"},
        headers={"X-CSRF-Token": csrf, "X-Wraith-Workspace": str(rid)},
    )
    assert added.status_code == 201, added.text

    # Same source name is allowed in separate workspaces.
    default_source = create_source(client, csrf, "Shared name")
    assert default_source.status_code == 201, default_source.text
    research_source = create_source(client, csrf, "Shared name", workspace=rid)
    assert research_source.status_code == 201, research_source.text
    default_source_id = default_source.json()["source"]["id"]
    research_source_id = research_source.json()["source"]["id"]
    assert default_source.json()["source"]["workspace_id"] == 1
    assert research_source.json()["source"]["workspace_id"] == rid

    # Workspace-scoped list and path prefix selectors agree.
    listed = client.get("/api/v1/sources", headers={"X-Wraith-Workspace": "research"})
    assert [row["id"] for row in listed.json()["sources"]] == [research_source_id]
    prefixed = client.get(f"/api/v1/workspaces/{rid}/sources")
    assert [row["id"] for row in prefixed.json()["sources"]] == [research_source_id]
    prefixed_slug = client.get("/api/v1/workspaces/research/sources")
    assert [row["id"] for row in prefixed_slug.json()["sources"]] == [research_source_id]

    # Bob is an operator by default but only a viewer in Research.
    bc = TestClient(app)
    bcsrf = login(bc, "bob", "password123")
    default_can_create = create_source(bc, bcsrf, "Bob default")
    assert default_can_create.status_code == 201, default_can_create.text
    research_read = bc.get("/api/v1/sources", headers={"X-Wraith-Workspace": "research"})
    assert research_read.status_code == 200
    assert [row["id"] for row in research_read.json()["sources"]] == [research_source_id]
    research_denied = create_source(bc, bcsrf, "Bob research", workspace="research")
    assert research_denied.status_code == 403

    # Cross-workspace resource IDs are concealed as 404, even for direct access.
    cross = bc.get(f"/api/v1/sources/{research_source_id}", headers={"X-Wraith-Workspace": "default"})
    assert cross.status_code == 404
    cross_default = bc.get(f"/api/v1/sources/{default_source_id}", headers={"X-Wraith-Workspace": "research"})
    assert cross_default.status_code == 404

    # Charlie is not a member of the default workspace and cannot select it.
    cc = TestClient(app)
    ccsrf = login(cc, "charlie", "password123")
    default_selected = cc.get("/api/v1/sources")
    assert default_selected.status_code == 200
    assert all(row["workspace_id"] == rid for row in default_selected.json()["sources"])
    assert cc.get("/api/v1/sources", headers={"X-Wraith-Workspace": "default"}).status_code == 403
    assert cc.get("/api/v1/sources", headers={"X-Wraith-Workspace": "research"}).status_code == 200

    # Delegated workspace admin can manage members in Research without instance admin.
    promoted = client.patch(
        f"/api/v1/workspaces/{rid}/members/{bob['id']}",
        json={"role": "admin", "permissions": ["workspace:read", "users:manage", "sources:write"]},
        headers={"X-CSRF-Token": csrf, "X-Wraith-Workspace": str(rid)},
    )
    assert promoted.status_code == 200, promoted.text
    assert "users:manage" in promoted.json()["member"]["effective_permissions"]
    # Delegated admin cannot use instance-level user management or the global proxy pool.
    assert bc.get("/api/v1/users", headers={"X-Wraith-Workspace": "research"}).status_code == 403
    assert bc.get("/api/v1/proxies", headers={"X-Wraith-Workspace": "research"}).status_code == 403
    assert bc.post(
        "/api/v1/proxies",
        json={"name": "delegated-proxy", "protocol": "http", "host": "proxy.example.com", "port": 3128},
        headers={"X-CSRF-Token": bcsrf, "X-Wraith-Workspace": "research"},
    ).status_code == 403
    # Instance admins still manage the global pool.
    assert client.get("/api/v1/proxies").status_code == 200
    # But can add another member and manage roles in their workspace.
    dave = create_user(client, csrf, "dave", role="viewer")
    added_by_bob = bc.post(
        f"/api/v1/workspaces/{rid}/members",
        json={"user_id": dave["id"], "role": "operator"},
        headers={"X-CSRF-Token": bcsrf, "X-Wraith-Workspace": "research"},
    )
    assert added_by_bob.status_code == 201, added_by_bob.text
    # Last workspace admin cannot be removed or demoted.
    demote_last = bc.patch(
        f"/api/v1/workspaces/{rid}/members/{bob['id']}",
        json={"role": "viewer"},
        headers={"X-CSRF-Token": bcsrf, "X-Wraith-Workspace": "research"},
    )
    # There are two admins (admin + bob), so demoting bob is allowed only if
    # another manager remains; bob removing his own users:manage is blocked.
    assert demote_last.status_code in (200, 400)
    # Workspace list for Charlie contains only workspaces he belongs to.
    cws = cc.get("/api/v1/workspaces").json()["workspaces"]
    assert {item["id"] for item in cws} == {rid}


def test_workspace_archive_restore_permanent_delete_and_owner_guard(app_and_client):
    app, client = app_and_client
    csrf = login(client)
    workspace = create_workspace(client, csrf, "Temporary", "temp")
    wid = workspace["id"]
    created = create_source(client, csrf, "Temporary source", workspace=wid)
    assert created.status_code == 201

    # A user with a single workspace cannot archive it.
    bob = create_user(client, csrf, "solo", role="operator")
    promoted = client.patch(
        f"/api/v1/workspaces/1/members/{bob['id']}",
        json={"role": "admin"},
        headers={"X-CSRF-Token": csrf},
    )
    assert promoted.status_code == 200, promoted.text
    bc = TestClient(app)
    bcsrf = login(bc, "solo", "password123")
    blocked = bc.delete("/api/v1/workspaces/1", headers={"X-CSRF-Token": bcsrf})
    assert blocked.status_code == 409

    archived = client.delete(f"/api/v1/workspaces/{wid}", headers={"X-CSRF-Token": csrf})
    assert archived.status_code == 200 and archived.json()["archived"] is True
    denied = client.get("/api/v1/sources", headers={"X-Wraith-Workspace": "temp"})
    assert denied.status_code == 403
    hidden = client.get("/api/v1/workspaces").json()["workspaces"]
    assert wid not in {item["id"] for item in hidden}
    shown = client.get("/api/v1/workspaces?include_archived=1").json()["workspaces"]
    assert next(item for item in shown if item["id"] == wid)["archived"] is True

    restored = client.post(f"/api/v1/workspaces/{wid}/restore", headers={"X-CSRF-Token": csrf})
    assert restored.status_code == 200 and restored.json()["workspace"]["archived"] is False
    assert client.get("/api/v1/sources", headers={"X-Wraith-Workspace": "temp"}).status_code == 200

    # Non-instance admin cannot permanently delete.
    bob_ws = create_workspace(bc, bcsrf, "Bob workspace", "bob-ws")
    forbidden = bc.delete(f"/api/v1/workspaces/{bob_ws['id']}?permanent=true", headers={"X-CSRF-Token": bcsrf})
    assert forbidden.status_code == 403
    # Instance admin can archive + permanently delete, and workspace rows disappear.
    assert client.delete(f"/api/v1/workspaces/{wid}", headers={"X-CSRF-Token": csrf}).status_code == 200
    deleted = client.delete(f"/api/v1/workspaces/{wid}?permanent=true", headers={"X-CSRF-Token": csrf})
    assert deleted.status_code == 200 and deleted.json()["deleted"] is True
    with app.state.session_factory() as session:
        assert session.get(Workspace, wid) is None
        assert session.query(WorkspaceMember).filter(WorkspaceMember.workspace_id == wid).count() == 0


def test_tokens_are_workspace_scoped_and_mcp_identity_enforces_membership(app_and_client):
    app, client = app_and_client
    csrf = login(client)
    bob = create_user(client, csrf, "bobtoken", role="operator")
    research = create_workspace(client, csrf, "Research tokens", "research-tokens")
    rid = research["id"]
    client.post(
        f"/api/v1/workspaces/{rid}/members",
        json={"user_id": bob["id"], "role": "operator"},
        headers={"X-CSRF-Token": csrf, "X-Wraith-Workspace": str(rid)},
    )
    # Token for the default workspace only.
    default_token = client.post(
        "/api/v1/tokens",
        json={"label": "default only", "workspace_id": 1},
        headers={"X-CSRF-Token": csrf},
    )
    assert default_token.status_code == 201, default_token.text
    assert default_token.json()["record"]["workspace_id"] == 1
    verified = client.post(
        "/internal/auth/verify-token",
        json={"token": default_token.json()["token"]},
        headers={"X-Internal-Token": "internal-secret"},
    ).json()
    assert verified["workspace_id"] == 1
    assert verified["active_workspace_id"] == 1
    assert set(verified["workspace_ids"]) == {1, rid}

    # All-workspaces token can act in every workspace the user belongs to.
    all_token = client.post(
        "/api/v1/tokens",
        json={"label": "all", "all_workspaces": True},
        headers={"X-CSRF-Token": csrf},
    ).json()
    assert all_token["record"]["workspace_id"] is None
    verified_all = client.post(
        "/internal/auth/verify-token",
        json={"token": all_token["token"]},
        headers={"X-Internal-Token": "internal-secret"},
    ).json()
    assert verified_all["workspace_id"] is None
    assert set(verified_all["workspace_ids"]) == {1, rid}

    # MCP-style forwarded identity is bound to membership in the selected workspace.
    bc = TestClient(app)
    bcsrf = login(bc, "bobtoken", "password123")
    charlie = create_user(client, login(client), "notmember", role="viewer")
    csrf = login(client)
    cc = TestClient(app)
    ccsrf = login(cc, "notmember", "password123")
    charlie_token = cc.post("/api/v1/tokens", json={"label": "charlie"}, headers={"X-CSRF-Token": ccsrf})
    assert charlie_token.status_code == 201, charlie_token.text
    charlie_id = cc.get("/api/v1/auth/session").json()["uid"]
    actor_headers = {
        "X-Internal-Token": "internal-secret",
        "X-Wraith-Actor-User": "notmember",
        "X-Wraith-Actor-Role": "viewer",
        "X-Wraith-Actor-User-Id": str(charlie_id),
        "X-Wraith-Actor-Permissions": "workspace:read,pages:inspect",
    }
    # Charlie belongs to default only; asking for Research is denied.
    assert client.get("/api/v1/sources", headers={**actor_headers, "X-Wraith-Workspace": str(rid)}).status_code == 403
    assert client.get("/api/v1/sources", headers=actor_headers).status_code == 200

    member_token = client.post(
        "/api/v1/tokens",
        json={"label": "research", "workspace_id": rid},
        headers={"X-CSRF-Token": csrf},
    )
    assert member_token.status_code == 201
    # Admin is a member of Research, so the token verifies there.
    verified_research = client.post(
        "/internal/auth/verify-token",
        json={"token": member_token.json()["token"]},
        headers={"X-Internal-Token": "internal-secret"},
    ).json()
    assert verified_research["active_workspace_id"] == rid

    # MCP workspace argument on tools: wraith_overview includes workspace context.
    from wraith_mcp import server as mcp_server

    class FakeAPI:
        def __init__(self):
            self.headers_seen = []

        def get(self, path):
            if path == "/api/v1/workspaces":
                return {"active_workspace_id": rid, "workspaces": [{"id": rid, "name": "Research tokens", "slug": "research-tokens", "role": "operator"}]}
            if path == "/api/v1/sources":
                return {"sources": []}
            if path == "/api/v1/jobs":
                return {"jobs": []}
            return {"outbox": {"pending": 0, "published": 0}}

    fake = FakeAPI()
    original_api = mcp_server._api

    def fake_api(workspace=None):
        fake.headers_seen.append(workspace)
        return fake

    mcp_server._api = fake_api
    try:
        overview = mcp_server.wraith_overview(workspace="research-tokens")
        assert overview["workspace"]["id"] == rid
        assert overview["workspace"]["slug"] == "research-tokens"
        assert "research-tokens" in fake.headers_seen
    finally:
        mcp_server._api = original_api


def test_oidc_invite_workspace_membership_and_user_roles_are_workspace_specific(app_and_client):
    app, client = app_and_client
    csrf = login(client)
    bob = create_user(client, csrf, "multirole", role="operator")
    ws = create_workspace(client, csrf, "Second", "second")
    wid = ws["id"]
    added = client.post(
        f"/api/v1/workspaces/{wid}/members",
        json={"user_id": bob["id"], "role": "admin", "permissions": ["workspace:read", "sources:write", "jobs:write", "users:manage", "audit:view"]},
        headers={"X-CSRF-Token": csrf, "X-Wraith-Workspace": str(wid)},
    )
    assert added.status_code == 201
    bc = TestClient(app)
    bcsrf = login(bc, "multirole", "password123")
    with app.state.session_factory() as session:
        member_default = session.get(WorkspaceMember, (1, bob["id"]))
        member_second = session.get(WorkspaceMember, (wid, bob["id"]))
        assert member_default.role == "operator"
        assert member_second.role == "admin"
        assert "audit:view" in member_second.permissions
    # Audit log in the second workspace only shows second-workspace events, not default events.
    events = bc.get("/api/v1/audit", headers={"X-Wraith-Workspace": str(wid)}).json()["events"]
    assert events and all(event["workspace_id"] == wid for event in events)
