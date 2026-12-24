import hashlib
import base64
import secrets
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from wraith_core.auth import AdminConfig, hash_password
from wraith_core.models import ApiToken, OAuthCode, User, utcnow
from wraith_api.main import create_app


@pytest.fixture()
def app_and_client(monkeypatch, tmp_path):
    monkeypatch.setenv("WRAITH_PUBLIC_URL", "https://wraith.test")
    admin = AdminConfig(username="admin", password_hash=hash_password("testpassword"), secret="sekret", session_hours=1)
    app = create_app(f"sqlite:///{tmp_path / 'rbac.db'}", admin=admin, create_tables=True)
    app.state.internal_token = "internal-secret"
    with TestClient(app) as client:
        yield app, client


def login(client, username="admin", password="testpassword"):
    response = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return response.json()["csrf"]


def pkce():
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def verify_token(client, raw):
    return client.post(
        "/internal/auth/verify-token",
        json={"token": raw},
        headers={"X-Internal-Token": "internal-secret"},
    )


def test_per_user_permissions_are_enforced_and_token_inherits_them(app_and_client):
    app, client = app_and_client
    csrf = login(client)
    created = client.post(
        "/api/v1/users",
        json={
            "username": "custom1",
            "password": "password123",
            "role": "viewer",
            "permissions": ["workspace:read", "sources:write"],
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert created.status_code == 201, created.text
    user = created.json()["user"]
    assert user["permissions"] == ["workspace:read", "sources:write"]
    assert user["effective_permissions"] == ["workspace:read", "sources:write"]
    assert "jobs:write" not in user["effective_permissions"]
    user_id = user["id"]

    # Invalid permissions are rejected.
    bad = client.patch(
        f"/api/v1/users/{user_id}",
        json={"permissions": ["workspace:read", "root:everything"]},
        headers={"X-CSRF-Token": csrf},
    )
    assert bad.status_code == 400

    # Admin cannot lock themselves out of user management.
    self_id = client.get("/api/v1/auth/session").json()["uid"]
    lockout = client.patch(
        f"/api/v1/users/{self_id}",
        json={"permissions": ["workspace:read"]},
        headers={"X-CSRF-Token": csrf},
    )
    assert lockout.status_code == 400

    uc = TestClient(client.app)
    ucsrf = login(uc, "custom1", "password123")
    source = uc.post(
        "/api/v1/sources",
        json={
            "name": "Custom source",
            "base_url": "https://example.com",
            "recipe": "steps:\n- goto: /\nextract:\n  item: article\n  fields:\n    title: h2",
            "egress_mode": "direct",
        },
        headers={"X-CSRF-Token": ucsrf},
    )
    assert source.status_code == 201, source.text
    denied_job = uc.post(
        "/api/v1/jobs",
        json={"name": "Denied", "source_ids": [source.json()["source"]["id"]], "workflow": "version: 1\nsteps: []"},
        headers={"X-CSRF-Token": ucsrf},
    )
    assert denied_job.status_code == 403
    assert uc.get("/api/v1/users").status_code == 403

    # A personal token inherits the custom permissions and a role override can only narrow them.
    token = uc.post("/api/v1/tokens", json={"label": "agent"}, headers={"X-CSRF-Token": ucsrf})
    assert token.status_code == 201
    raw = token.json()["token"]
    verified = verify_token(client, raw)
    assert verified.status_code == 200
    assert verified.json()["role"] == "viewer"
    assert set(verified.json()["permissions"]) == {"workspace:read", "sources:write"}

    narrow = uc.post(
        "/api/v1/tokens",
        json={"label": "viewer only", "role_override": "viewer"},
        headers={"X-CSRF-Token": ucsrf},
    )
    assert narrow.status_code == 201
    narrowed = verify_token(client, narrow.json()["token"])
    assert narrowed.json()["permissions"] == ["workspace:read"]

    # Resetting custom permissions returns to the role baseline.
    reset = client.patch(f"/api/v1/users/{user_id}", json={"permissions": None}, headers={"X-CSRF-Token": csrf})
    assert reset.status_code == 200
    assert reset.json()["user"]["permissions"] is None
    assert reset.json()["user"]["effective_permissions"] == ["workspace:read", "pages:inspect"]
    # Token verification immediately reflects the changed effective permissions.
    verified_again = verify_token(client, raw)
    assert verified_again.json()["permissions"] == ["workspace:read", "pages:inspect"]


def test_oauth_discovery_registration_authorize_and_token(app_and_client):
    app, client = app_and_client
    csrf = login(client)

    meta = client.get("/.well-known/oauth-authorization-server")
    assert meta.status_code == 200
    body = meta.json()
    assert body["issuer"] == "https://wraith.test"
    assert body["authorization_endpoint"] == "https://wraith.test/api/v1/oauth/authorize"
    assert body["token_endpoint"] == "https://wraith.test/api/v1/oauth/token"
    assert body["registration_endpoint"] == "https://wraith.test/api/v1/oauth/register"
    assert body["service_documentation"] == "https://getwraith.github.io/wraith-website/docs/"
    assert "S256" in body["code_challenge_methods_supported"]
    assert client.get("/api/v1/oauth/metadata").json() == body

    # Dynamic client registration validates redirect URIs.
    rejected = client.post(
        "/api/v1/oauth/register",
        json={"client_name": "Bad client", "redirect_uris": ["http://evil.example/cb"]},
    )
    assert rejected.status_code == 400
    registered = client.post(
        "/api/v1/oauth/register",
        json={"client_name": "MCP test client", "redirect_uris": ["https://client.example/callback"]},
    )
    assert registered.status_code == 201, registered.text
    client_id = registered.json()["client_id"]
    assert registered.json()["token_endpoint_auth_method"] == "none"

    verifier, challenge = pkce()
    redirect_uri = "https://client.example/callback"
    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": "state-123",
        "scope": "workspace:read",
    }
    consent = client.get("/api/v1/oauth/authorize", params=params)
    assert consent.status_code == 200
    assert "MCP test client" in consent.text
    assert "Authorize" in consent.text

    decision = client.post(
        "/api/v1/oauth/authorize",
        data={**params, "csrf_token": csrf, "decision": "approve"},
        follow_redirects=False,
    )
    assert decision.status_code == 302
    location = urlparse(decision.headers["location"])
    assert f"{location.scheme}://{location.netloc}{location.path}" == redirect_uri
    query = parse_qs(location.query)
    assert query["state"] == ["state-123"]
    code = query["code"][0]
    assert code.startswith("wraith_code_")

    # Wrong PKCE verifier is rejected and does not consume the code.
    bad = client.post(
        "/api/v1/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "code_verifier": "x" * 48,
        },
    )
    assert bad.status_code == 400
    assert bad.json()["error"] == "invalid_grant"

    exchanged = client.post(
        "/api/v1/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "code_verifier": verifier,
        },
    )
    assert exchanged.status_code == 200, exchanged.text
    token_body = exchanged.json()
    assert token_body["token_type"] == "Bearer"
    assert token_body["access_token"].startswith("wraith_pat_")
    assert token_body["expires_in"] > 0
    verified = verify_token(client, token_body["access_token"])
    assert verified.status_code == 200
    assert verified.json()["user"] == "admin"
    assert "users:manage" in verified.json()["permissions"]

    # Authorization codes are single use.
    reused = client.post(
        "/api/v1/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "code_verifier": verifier,
        },
    )
    assert reused.status_code == 400

    # Expired tokens are rejected.
    with app.state.session_factory() as session:
        row = session.query(ApiToken).order_by(ApiToken.id.desc()).first()
        row.expires_at = utcnow().replace(year=2020)
        session.commit()
    assert verify_token(client, token_body["access_token"]).status_code == 401

    # Unauthenticated authorize requests are sent to the login page with a next URL.
    anon = TestClient(app)
    redirect = anon.get("/api/v1/oauth/authorize", params=params, follow_redirects=False)
    assert redirect.status_code == 302
    assert redirect.headers["location"].startswith("/login?next=")


def test_sso_session_can_authorize_mcp_oauth_and_keeps_custom_permissions(app_and_client, monkeypatch):
    import wraith_api.routers.auth as auth_routes
    from wraith_core.oidc import OIDCConfig

    app, client = app_and_client
    monkeypatch.setenv("OIDC_ENABLED", "1")
    monkeypatch.setenv("OIDC_ISSUER", "https://idp.example.com")
    monkeypatch.setenv("OIDC_CLIENT_ID", "wraith")
    monkeypatch.setenv("OIDC_OPERATOR_GROUPS", "operators")
    monkeypatch.setenv("OIDC_ADMIN_GROUPS", "admins")
    monkeypatch.setenv("OIDC_DEFAULT_ROLE", "viewer")
    cfg = OIDCConfig.from_env()
    assert cfg.enabled and cfg.operator_groups == ["operators"]

    monkeypatch.setattr(auth_routes, "discover", lambda _cfg: {
        "authorization_endpoint": "https://idp.example.com/authorize",
        "token_endpoint": "https://idp.example.com/token",
        "jwks_uri": "https://idp.example.com/jwks",
    })
    monkeypatch.setattr(auth_routes, "exchange_code", lambda *a, **k: {"id_token": "fake"})
    monkeypatch.setattr(auth_routes, "fetch_jwks", lambda _d: {"keys": []})
    claims = {
        "sub": "sso-user-1",
        "preferred_username": "sso.op",
        "email": "sso.op@example.com",
        "email_verified": True,
        "name": "SSO Operator",
        "groups": ["operators"],
    }
    monkeypatch.setattr(auth_routes, "validate_id_token", lambda *a, **k: dict(claims))

    # Register an MCP OAuth client first.
    registered = client.post(
        "/api/v1/oauth/register",
        json={"client_name": "SSO MCP client", "redirect_uris": ["https://client.example/sso-cb"]},
    )
    assert registered.status_code == 201
    client_id = registered.json()["client_id"]
    verifier, challenge = pkce()
    redirect_uri = "https://client.example/sso-cb"
    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": "sso-state",
    }
    next_path = "/api/v1/oauth/authorize?" + "&".join(f"{k}={v}" for k, v in params.items())

    # Start SSO login; provider redirect sets state/nonce/verifier cookies and preserves next.
    sso_client = TestClient(app)
    start = sso_client.get("/api/v1/auth/oidc/login", params={"next": next_path}, follow_redirects=False)
    assert start.status_code == 302
    assert start.headers["location"].startswith("https://idp.example.com/authorize")
    state = sso_client.cookies.get("wraith_oidc_state")
    assert state
    callback = sso_client.get("/api/v1/auth/oidc/callback", params={"code": "abc", "state": state}, follow_redirects=False)
    assert callback.status_code == 302
    assert callback.headers["location"].startswith("/api/v1/oauth/authorize?")
    session_cookie = sso_client.cookies.get("scraper_session")
    assert session_cookie

    # SSO session loads the consent page and can authorize the MCP client.
    consent = sso_client.get(callback.headers["location"])
    assert consent.status_code == 200
    assert "SSO MCP client" in consent.text
    csrf = app.state.serializer.loads(session_cookie, max_age=3600)["csrf"]
    decision = sso_client.post(
        "/api/v1/oauth/authorize",
        data={**params, "csrf_token": csrf, "decision": "approve"},
        follow_redirects=False,
    )
    assert decision.status_code == 302
    code = parse_qs(urlparse(decision.headers["location"]).query)["code"][0]
    exchanged = sso_client.post(
        "/api/v1/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "code_verifier": verifier,
        },
    )
    assert exchanged.status_code == 200, exchanged.text
    raw = exchanged.json()["access_token"]
    verified = verify_token(client, raw)
    assert verified.status_code == 200
    body = verified.json()
    assert body["user"] == "sso.op"
    assert body["role"] == "operator"
    assert "sources:write" in body["permissions"]
    assert "users:manage" not in body["permissions"]

    # Admin adds a custom permission to the SSO user; the next SSO login updates the
    # role from IdP groups while preserving the per-user custom permissions.
    admin_csrf = login(client)
    users = client.get("/api/v1/users").json()["users"]
    sso_user = next(u for u in users if u["username"] == "sso.op")
    patched = client.patch(
        f"/api/v1/users/{sso_user['id']}",
        json={"permissions": ["workspace:read", "sources:write", "audit:view"]},
        headers={"X-CSRF-Token": admin_csrf},
    )
    assert patched.status_code == 200
    claims["groups"] = []
    sso_client2 = TestClient(app)
    start2 = sso_client2.get("/api/v1/auth/oidc/login", follow_redirects=False)
    state2 = sso_client2.cookies.get("wraith_oidc_state")
    callback2 = sso_client2.get("/api/v1/auth/oidc/callback", params={"code": "abc", "state": state2}, follow_redirects=False)
    assert callback2.status_code == 302
    with app.state.session_factory() as session:
        row = session.query(User).filter(User.username == "sso.op").one()
        assert row.role == "operator"
        assert row.permissions == ["workspace:read", "sources:write", "audit:view"]
    # Existing token reflects the new effective permissions immediately.
    after = verify_token(client, raw)
    assert after.status_code == 200
    assert after.json()["permissions"] == ["workspace:read", "sources:write", "audit:view"]
