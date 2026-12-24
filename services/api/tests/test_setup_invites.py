import json

import pytest
from fastapi.testclient import TestClient

from wraith_core.auth import AdminConfig
from wraith_core.models import AuditEvent, Source, User, utcnow
from wraith_api.main import create_app


def fresh_app(tmp_path, name="setup.db"):
    admin = AdminConfig(username="admin", password_hash="", secret="sekret", session_hours=1)
    app = create_app(f"sqlite:///{tmp_path / name}", admin=admin, create_tables=True)
    app.state.internal_token = "internal-secret"
    return app


def login(client, username, password):
    response = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return response.json()["csrf"]


def test_first_run_setup_creates_workspace_admin_and_invites(tmp_path, monkeypatch):
    monkeypatch.delenv("WRAITH_SETUP_TOKEN", raising=False)
    monkeypatch.delenv("WRAITH_ALLOW_PRIVATE_WEBHOOKS", raising=False)
    app = fresh_app(tmp_path, "setup-main.db")
    with TestClient(app) as client:
        status = client.get("/api/v1/setup/status").json()
        assert status["needs_setup"] is True
        assert status["workspace_name"] == "Wraith"
        assert status["setup_token_required"] is False
        assert client.get("/api/v1/users").status_code == 401

        created = client.post(
            "/api/v1/setup",
            json={
                "workspace_name": "Acme Research",
                "username": "owner",
                "display_name": "Workspace Owner",
                "email": "owner@acme.test",
                "password": "password123",
                "invites": [
                    {"email": "ops@acme.test", "role": "operator"},
                    {"email": None, "role": "viewer"},
                ],
            },
        )
        assert created.status_code == 201, created.text
        body = created.json()
        assert body["user"]["username"] == "owner" and body["user"]["role"] == "admin"
        assert body["workspace"]["name"] == "Acme Research"
        assert len(body["invites"]) == 2
        assert all(invite["token"].startswith("wraith_invite_") for invite in body["invites"])
        assert body["invites"][0]["email"] == "ops@acme.test"
        assert "/invite/wraith_invite_" in body["invites"][0]["url"]

        session = client.get("/api/v1/auth/session").json()
        assert session["user"] == "owner" and session["role"] == "admin"
        assert session["workspace_name"] == "Acme Research"
        assert client.get("/api/v1/setup/status").json()["needs_setup"] is False

        again = client.post(
            "/api/v1/setup",
            json={"workspace_name": "Other", "username": "hacker", "password": "password123"},
        )
        assert again.status_code == 409

        csrf = session["csrf"]
        headers = {"X-CSRF-Token": csrf}
        source = client.post(
            "/api/v1/sources",
            json={
                "name": "Owned source",
                "base_url": "https://example.com",
                "recipe": "steps:\n- goto: /\nextract:\n  item: article\n  fields:\n    title: h2",
                "egress_mode": "direct",
            },
            headers=headers,
        )
        assert source.status_code == 201, source.text
        assert source.json()["source"]["owner_id"] == body["user"]["id"]
        channel = client.post(
            "/api/v1/channels",
            json={"name": "Owned channel", "type": "webhook", "url": "https://hooks.example.com/owned"},
            headers=headers,
        )
        assert channel.status_code == 201
        assert channel.json()["channel"]["owner_id"] == body["user"]["id"]
        job = client.post(
            "/api/v1/jobs",
            json={
                "name": "Owned job",
                "source_ids": [source.json()["source"]["id"]],
                "workflow": "version: 1\nsteps: []",
            },
            headers=headers,
        )
        assert job.status_code == 201, job.text
        assert job.json()["job"]["owner_id"] == body["user"]["id"]

        users = client.get("/api/v1/users").json()["users"]
        owner = next(user for user in users if user["username"] == "owner")
        assert owner["owned"] == {"sources": 1, "jobs": 1, "channels": 1}


def test_setup_token_is_enforced_when_configured(tmp_path, monkeypatch):
    monkeypatch.setenv("WRAITH_SETUP_TOKEN", "setup-code-123")
    app = fresh_app(tmp_path, "setup-token.db")
    with TestClient(app) as client:
        assert client.get("/api/v1/setup/status").json()["setup_token_required"] is True
        denied = client.post(
            "/api/v1/setup",
            json={"workspace_name": "Locked", "username": "owner", "password": "password123"},
        )
        assert denied.status_code == 403
        allowed = client.post(
            "/api/v1/setup",
            json={
                "workspace_name": "Unlocked",
                "username": "owner",
                "password": "password123",
                "setup_token": "setup-code-123",
            },
        )
        assert allowed.status_code == 201, allowed.text


def test_invite_link_local_accept_management_and_revocation(tmp_path, monkeypatch):
    monkeypatch.delenv("WRAITH_SETUP_TOKEN", raising=False)
    app = fresh_app(tmp_path, "invites.db")
    with TestClient(app) as admin:
        setup = admin.post(
            "/api/v1/setup",
            json={"workspace_name": "Team Space", "username": "admin", "password": "password123"},
        )
        assert setup.status_code == 201
        csrf = setup.json()["csrf"]
        headers = {"X-CSRF-Token": csrf}
        created = admin.post(
            "/api/v1/invites",
            json={"email": "new@team.test", "role": "operator", "expires_days": 7},
            headers=headers,
        )
        assert created.status_code == 201, created.text
        token = created.json()["token"]
        invite_id = created.json()["invite"]["id"]
        assert admin.get("/api/v1/invites").json()["invites"][0]["role"] == "operator"

        with TestClient(app) as invitee:
            info = invitee.get(f"/api/v1/invites/{token}")
            assert info.status_code == 200
            assert info.json()["workspace_name"] == "Team Space"
            assert info.json()["invite"]["email"] == "new@team.test"
            accepted = invitee.post(
                f"/api/v1/invites/{token}/accept",
                json={"username": "teammate", "display_name": "Team Mate", "password": "password123"},
            )
            assert accepted.status_code == 201, accepted.text
            assert accepted.json()["role"] == "operator"
            assert invitee.get("/api/v1/auth/session").json()["workspace_name"] == "Team Space"
            # Single-use invite cannot be accepted again.
            replay = invitee.post(
                f"/api/v1/invites/{token}/accept",
                json={"username": "teammate2", "password": "password123"},
            )
            assert replay.status_code == 404

        listed = admin.get("/api/v1/invites").json()["invites"]
        assert listed[0]["active"] is False and listed[0]["accepted_by"] == "teammate"

        second = admin.post(
            "/api/v1/invites",
            json={"email": None, "role": "viewer"},
            headers=headers,
        ).json()
        revoked = admin.delete(f"/api/v1/invites/{second['invite']['id']}", headers=headers)
        assert revoked.status_code == 200
        with TestClient(app) as anon:
            assert anon.get(f"/api/v1/invites/{second['token']}").status_code == 404


def _patch_oidc(monkeypatch, claims):
    import wraith_api.routers.auth as auth_routes

    monkeypatch.setenv("OIDC_ENABLED", "1")
    monkeypatch.setenv("WRAITH_PUBLIC_URL", "https://wraith.test")
    monkeypatch.setenv("OIDC_ISSUER", "https://idp.example.com")
    monkeypatch.setenv("OIDC_CLIENT_ID", "wraith")
    monkeypatch.setattr(auth_routes, "discover", lambda _cfg: {
        "authorization_endpoint": "https://idp.example.com/authorize",
        "token_endpoint": "https://idp.example.com/token",
        "jwks_uri": "https://idp.example.com/jwks",
    })
    monkeypatch.setattr(auth_routes, "exchange_code", lambda *a, **k: {"id_token": "fake"})
    monkeypatch.setattr(auth_routes, "fetch_jwks", lambda _d: {"keys": []})
    monkeypatch.setattr(auth_routes, "validate_id_token", lambda *a, **k: dict(claims))


def _sso_callback(client):
    start = client.get("/api/v1/auth/oidc/login", follow_redirects=False)
    assert start.status_code == 302
    state = client.cookies.get("wraith_oidc_state")
    return client.get("/api/v1/auth/oidc/callback", params={"code": "abc", "state": state}, follow_redirects=False)


def test_sso_bootstraps_first_admin_and_invited_email_gets_invited_role(tmp_path, monkeypatch):
    monkeypatch.setenv("OIDC_AUTO_PROVISION", "0")
    monkeypatch.delenv("OIDC_ADMIN_GROUPS", raising=False)
    monkeypatch.setenv("OIDC_DEFAULT_ROLE", "viewer")
    app = fresh_app(tmp_path, "sso-setup.db")
    claims_one = {
        "sub": "sso-owner",
        "preferred_username": "founder",
        "email": "founder@team.test",
        "email_verified": True,
        "name": "Founder",
        "groups": [],
    }
    _patch_oidc(monkeypatch, claims_one)
    with TestClient(app) as owner:
        callback = _sso_callback(owner)
        assert callback.status_code == 302 and callback.headers["location"] == "/"
        session = owner.get("/api/v1/auth/session").json()
        assert session["user"] == "founder" and session["role"] == "admin"
        assert owner.get("/api/v1/setup/status").json()["needs_setup"] is False
        csrf = session["csrf"]
        invite = owner.post(
            "/api/v1/invites",
            json={"email": "ops@team.test", "role": "operator"},
            headers={"X-CSRF-Token": csrf},
        )
        assert invite.status_code == 201
        invite_id = invite.json()["invite"]["id"]

    claims_two = {
        "sub": "sso-ops",
        "preferred_username": "ops",
        "email": "ops@team.test",
        "email_verified": True,
        "name": "Ops Person",
        "groups": [],
    }
    _patch_oidc(monkeypatch, claims_two)
    with TestClient(app) as invited:
        callback = _sso_callback(invited)
        assert callback.status_code == 302 and callback.headers["location"] == "/"
        session = invited.get("/api/v1/auth/session").json()
        assert session["user"] == "ops" and session["role"] == "operator"

    with app.state.session_factory() as session:
        invite_row = session.get(__import__("wraith_core.models", fromlist=["UserInvite"]).UserInvite, invite_id)
        assert invite_row.used_at is not None
        assert session.query(User).filter(User.username == "ops").one().role == "operator"
        assert any(event.action == "auth.oidc.bootstrap" for event in session.query(AuditEvent).all())
        assert any(event.action == "invite.accept" for event in session.query(AuditEvent).all())


def test_sso_bootstrap_respects_configured_admin_groups(tmp_path, monkeypatch):
    monkeypatch.setenv("OIDC_ADMIN_GROUPS", "wraith-admins")
    app = fresh_app(tmp_path, "sso-groups.db")
    _patch_oidc(monkeypatch, {
        "sub": "u1",
        "preferred_username": "notadmin",
        "email": "user@team.test",
        "email_verified": True,
        "groups": ["staff"],
    })
    with TestClient(app) as client:
        callback = _sso_callback(client)
        assert callback.status_code == 302
        assert callback.headers["location"] == "/login?sso_error=1"
        assert client.get("/api/v1/setup/status").json()["needs_setup"] is True
    _patch_oidc(monkeypatch, {
        "sub": "u2",
        "preferred_username": "firstadmin",
        "email": "admin@team.test",
        "email_verified": True,
        "groups": ["wraith-admins"],
    })
    with TestClient(app) as admin:
        callback = _sso_callback(admin)
        assert callback.status_code == 302 and callback.headers["location"] == "/"
        assert admin.get("/api/v1/auth/session").json()["role"] == "admin"
        assert admin.get("/api/v1/setup/status").json()["needs_setup"] is False


def test_user_handover_and_delete_reassign_owned_resources(tmp_path, monkeypatch):
    monkeypatch.delenv("WRAITH_SETUP_TOKEN", raising=False)
    monkeypatch.delenv("WRAITH_ALLOW_PRIVATE_WEBHOOKS", raising=False)
    app = fresh_app(tmp_path, "ownership.db")
    with TestClient(app) as admin:
        setup = admin.post(
            "/api/v1/setup",
            json={"workspace_name": "Ownership", "username": "admin", "password": "password123"},
        )
        assert setup.status_code == 201
        admin_id = setup.json()["user"]["id"]
        admin_csrf = setup.json()["csrf"]
        headers = {"X-CSRF-Token": admin_csrf}
        for username in ("alice", "bob"):
            created = admin.post(
                "/api/v1/users",
                json={"username": username, "password": "password123", "role": "operator"},
                headers=headers,
            )
            assert created.status_code == 201

        def create_resources(session, label):
            csrf = login(session, label, "password123")
            h = {"X-CSRF-Token": csrf}
            s = session.post(
                "/api/v1/sources",
                json={
                    "name": f"{label} source",
                    "base_url": "https://example.com",
                    "recipe": "steps:\n- goto: /\nextract:\n  item: article\n  fields:\n    title: h2",
                    "egress_mode": "direct",
                },
                headers=h,
            )
            assert s.status_code == 201
            c = session.post(
                "/api/v1/channels",
                json={"name": f"{label} channel", "type": "webhook", "url": f"https://hooks.example.com/{label}"},
                headers=h,
            )
            assert c.status_code == 201
            j = session.post(
                "/api/v1/jobs",
                json={"name": f"{label} job", "source_ids": [s.json()["source"]["id"]], "workflow": "version: 1\nsteps: []"},
                headers=h,
            )
            assert j.status_code == 201
            return {"source_id": s.json()["source"]["id"], "job_id": j.json()["job"]["id"], "channel_id": c.json()["channel"]["id"]}

        with TestClient(app) as alice:
            alice_res = create_resources(alice, "alice")
        with TestClient(app) as bob:
            bob_res = create_resources(bob, "bob")

        users = admin.get("/api/v1/users").json()["users"]
        alice = next(u for u in users if u["username"] == "alice")
        bob = next(u for u in users if u["username"] == "bob")
        assert alice["owned"] == {"sources": 1, "jobs": 1, "channels": 1}

        # Explicit handover of alice's resources to admin.
        ho = admin.post(f"/api/v1/users/{alice['id']}/handover", json={}, headers=headers)
        assert ho.status_code == 200, ho.text
        assert ho.json()["transferred"] == {"sources": 1, "jobs": 1, "channels": 1}
        assert admin.get(f"/api/v1/sources/{alice_res['source_id']}").json()["source"]["owner_id"] == admin_id
        assert admin.get(f"/api/v1/jobs/{alice_res['job_id']}").json()["job"]["owner_id"] == admin_id

        # Deleting bob hands over bob's resources to the acting admin.
        deleted = admin.delete(f"/api/v1/users/{bob['id']}", headers=headers)
        assert deleted.status_code == 200, deleted.text
        assert deleted.json()["to_user"] == "admin"
        assert deleted.json()["transferred"] == {"sources": 1, "jobs": 1, "channels": 1}
        assert admin.get(f"/api/v1/sources/{bob_res['source_id']}").json()["source"]["owner_id"] == admin_id
        assert admin.get("/api/v1/jobs").json()["jobs"]
        assert all(u["username"] != "bob" for u in admin.get("/api/v1/users").json()["users"])

        # Cannot delete yourself or hand over to a disabled user.
        assert admin.delete(f"/api/v1/users/{admin_id}", headers=headers).status_code == 400
        disabled = admin.post(
            "/api/v1/users",
            json={"username": "disabled", "password": "password123", "role": "viewer"},
            headers=headers,
        ).json()["user"]
        admin.patch(f"/api/v1/users/{disabled['id']}", json={"enabled": False}, headers=headers)
        bad_target = admin.post(f"/api/v1/users/{disabled['id']}/handover", json={"to_user_id": disabled["id"]}, headers=headers)
        assert bad_target.status_code == 400


def test_forwarded_mcp_actor_user_id_sets_resource_owner(tmp_path, monkeypatch):
    monkeypatch.delenv("WRAITH_SETUP_TOKEN", raising=False)
    app = fresh_app(tmp_path, "mcp-owner.db")
    with TestClient(app) as client:
        setup = client.post(
            "/api/v1/setup",
            json={"workspace_name": "MCP Owner", "username": "agentuser", "password": "password123"},
        )
        assert setup.status_code == 201
        uid = setup.json()["user"]["id"]
        created = client.post(
            "/api/v1/sources",
            json={
                "name": "Agent source",
                "base_url": "https://example.com",
                "recipe": "steps:\n- goto: /\nextract:\n  item: article\n  fields:\n    title: h2",
                "egress_mode": "direct",
            },
            headers={
                "X-Internal-Token": "internal-secret",
                "X-Wraith-Actor-User": "agentuser",
                "X-Wraith-Actor-Role": "operator",
                "X-Wraith-Actor-User-Id": str(uid),
            },
        )
        assert created.status_code == 201, created.text
        assert created.json()["source"]["owner_id"] == uid
