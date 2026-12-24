import base64
import hashlib
import json
import time

import pytest
from fastapi.testclient import TestClient

from wraith_core.auth import AdminConfig, hash_password
from wraith_core.models import Job, ProxyEndpoint, Source, User
from wraith_core.oidc import (
    OIDCConfig,
    OIDCError,
    check_email_domain,
    pkce_pair,
    role_from_claims,
    validate_id_token,
)
from wraith_api.main import create_app


@pytest.fixture()
def app_and_client(monkeypatch, tmp_path):
    admin = AdminConfig(username="admin", password_hash=hash_password("testpassword"), secret="sekret", session_hours=1)
    app = create_app(f"sqlite:///{tmp_path / 'team.db'}", admin=admin, create_tables=True)
    app.state.internal_token = "internal-secret"
    with TestClient(app) as client:
        yield app, client


def login(client, username="admin", password="testpassword"):
    response = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return response.json()["csrf"]


def test_admin_bootstrapped_and_login_creates_audit(app_and_client):
    app, client = app_and_client
    csrf = login(client)
    assert client.get("/api/v1/users").json()["users"][0]["role"] == "admin"
    events = client.get("/api/v1/audit").json()["events"]
    assert any(event["action"] == "auth.login" for event in events)
    assert client.get("/api/docs").status_code == 404
    assert csrf


def test_user_roles_enforce_rbac(app_and_client):
    _, client = app_and_client
    csrf = login(client)
    created = client.post(
        "/api/v1/users",
        json={"username": "viewer1", "password": "password123", "role": "viewer"},
        headers={"X-CSRF-Token": csrf},
    )
    assert created.status_code == 201
    created_op = client.post(
        "/api/v1/users",
        json={"username": "operator1", "password": "password123", "role": "operator"},
        headers={"X-CSRF-Token": csrf},
    )
    assert created_op.status_code == 201

    vc = TestClient(client.app)
    vcsrf = login(vc, "viewer1", "password123")
    assert vc.get("/api/v1/sources").status_code == 200
    denied = vc.post(
        "/api/v1/sources",
        json={"name": "Nope", "base_url": "https://example.com", "recipe": "steps: []\nextract: {}"},
        headers={"X-CSRF-Token": vcsrf},
    )
    assert denied.status_code == 403
    assert vc.get("/api/v1/users").status_code == 403
    viewer_token = vc.post("/api/v1/tokens", json={"label": "read-only"}, headers={"X-CSRF-Token": vcsrf})
    assert viewer_token.status_code == 201
    viewer_raw = viewer_token.json()["token"]
    # API-side RBAC for forwarded MCP identities: viewer cannot mutate.
    viewer_write = client.post(
        "/api/v1/sources",
        json={"name": "Viewer blocked", "base_url": "https://example.com", "recipe": "steps: []\nextract: {}"},
        headers={
            "X-Internal-Token": "internal-secret",
            "X-Wraith-Actor-User": "viewer1",
            "X-Wraith-Actor-Role": "viewer",
        },
    )
    assert viewer_write.status_code == 403
    viewer_read = client.get(
        "/api/v1/sources",
        headers={"X-Internal-Token": "internal-secret", "X-Wraith-Actor-User": "viewer1", "X-Wraith-Actor-Role": "viewer"},
    )
    assert viewer_read.status_code == 200
    verified_viewer = client.post(
        "/internal/auth/verify-token",
        json={"token": viewer_raw},
        headers={"X-Internal-Token": "internal-secret"},
    )
    assert verified_viewer.status_code == 200 and verified_viewer.json()["role"] == "viewer"

    oc = TestClient(client.app)
    ocsrf = login(oc, "operator1", "password123")
    # Operator can create sources but cannot manage users or proxies.
    source = oc.post(
        "/api/v1/sources",
        json={
            "name": "Direct source",
            "base_url": "https://example.com",
            "recipe": "steps:\n- goto: /\nextract:\n  item: article\n  fields:\n    title: h2",
            "egress_mode": "direct",
        },
        headers={"X-CSRF-Token": ocsrf},
    )
    assert source.status_code == 201, source.text
    assert source.json()["source"]["egress_mode"] == "direct"
    assert oc.get("/api/v1/users").status_code == 403
    assert oc.post("/api/v1/proxies", json={"name": "p", "host": "1.2.3.4", "port": 3128}, headers={"X-CSRF-Token": ocsrf}).status_code == 403


def test_admin_proxy_crud_encrypts_password(app_and_client):
    app, client = app_and_client
    csrf = login(client)
    created = client.post(
        "/api/v1/proxies",
        json={"name": "Vetted EU 1", "protocol": "socks5", "host": "proxy.example.com", "port": 1080, "username": "u", "password": "secret-pass"},
        headers={"X-CSRF-Token": csrf},
    )
    assert created.status_code == 201, created.text
    body = created.json()["proxy"]
    assert body["has_password"] is True and "secret-pass" not in json.dumps(body)
    with app.state.session_factory() as session:
        row = session.query(ProxyEndpoint).first()
        assert row.password_enc.startswith("v1:") and "secret-pass" not in row.password_enc
    deleted = client.delete(f"/api/v1/proxies/{body['id']}", headers={"X-CSRF-Token": csrf})
    assert deleted.status_code == 200


def test_personal_mcp_token_lifecycle_and_internal_verify(app_and_client):
    _, client = app_and_client
    csrf = login(client)
    created = client.post(
        "/api/v1/tokens",
        json={"label": "laptop", "role_override": "operator"},
        headers={"X-CSRF-Token": csrf},
    )
    assert created.status_code == 201
    raw = created.json()["token"]
    assert raw.startswith("wraith_pat_")
    token_id = created.json()["record"]["id"]
    listed = client.get("/api/v1/tokens").json()["tokens"]
    assert listed[0]["prefix"].startswith("wraith_pat_") and raw not in json.dumps(listed)
    verified = client.post(
        "/internal/auth/verify-token",
        json={"token": raw},
        headers={"X-Internal-Token": "internal-secret"},
    )
    assert verified.status_code == 200
    assert verified.json()["role"] == "operator"
    assert client.delete(f"/api/v1/tokens/{token_id}", headers={"X-CSRF-Token": csrf}).status_code == 200
    revoked = client.post(
        "/internal/auth/verify-token",
        json={"token": raw},
        headers={"X-Internal-Token": "internal-secret"},
    )
    assert revoked.status_code == 401


def test_oidc_helpers_role_mapping_and_jwt_validation():
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding, rsa

    cfg = OIDCConfig(
        enabled=True, issuer="https://idp.example.com", client_id="wraith",
        admin_groups=["admins"], operator_groups=["ops"], allowed_domains=["example.com"],
    )
    assert role_from_claims(cfg, {"groups": ["admins"]}) == "admin"
    assert role_from_claims(cfg, {"groups": ["ops"]}) == "operator"
    assert role_from_claims(cfg, {"groups": []}, existing_role="operator") == "operator"
    assert role_from_claims(cfg, {"groups": []}) == "viewer"
    check_email_domain(cfg, {"email": "a@example.com", "email_verified": True})
    with pytest.raises(OIDCError):
        check_email_domain(cfg, {"email": "a@other.com", "email_verified": True})

    verifier, challenge = pkce_pair()
    assert len(verifier) > 30 and "=" not in challenge

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = private_key.public_key().public_numbers()

    def b64(data: bytes) -> str:
        return base64.urlsafe_b64encode(data).rstrip(b"=").decode()

    header = b64(json.dumps({"alg": "RS256", "kid": "k1", "typ": "JWT"}).encode())
    claims = {"iss": cfg.issuer, "aud": cfg.client_id, "sub": "user-1", "nonce": "n1", "exp": int(time.time()) + 300, "iat": int(time.time())}
    payload = b64(json.dumps(claims).encode())
    signature = private_key.sign(f"{header}.{payload}".encode(), padding.PKCS1v15(), hashes.SHA256())
    jwks = {"keys": [{"kty": "RSA", "kid": "k1", "n": b64(public.n.to_bytes((public.n.bit_length() + 7) // 8, "big")), "e": b64(public.e.to_bytes((public.e.bit_length() + 7) // 8, "big"))}]}
    assert validate_id_token(cfg, jwks, f"{header}.{payload}.{b64(signature)}", "n1")["sub"] == "user-1"
    with pytest.raises(OIDCError):
        validate_id_token(cfg, jwks, f"{header}.{payload}.{b64(signature)}", "wrong")


def test_proxy_test_reports_sanitized_error(app_and_client, monkeypatch):
    _, client = app_and_client
    csrf = login(client)
    created = client.post(
        "/api/v1/proxies",
        json={
            "name": "Proxy check",
            "protocol": "http",
            "host": "proxy.example.com",
            "port": 3128,
            "username": "user",
            "password": "secret-pass",
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert created.status_code == 201, created.text
    proxy_id = created.json()["proxy"]["id"]
    import wraith_api.routers.proxies as proxy_routes

    def fail(url):
        raise RuntimeError(f"cannot reach {url} using secret-pass")

    monkeypatch.setattr(proxy_routes, "_probe_proxy", fail)
    tested = client.post(f"/api/v1/proxies/{proxy_id}/test")
    assert tested.status_code == 200, tested.text
    proxy = tested.json()["proxy"]
    assert proxy["last_status"] == "error"
    assert "secret-pass" not in proxy["last_error"]
    assert "***" in proxy["last_error"]
    assert "proxy.example.com:3128" in proxy["last_error"]


def test_proxy_metadata_health_and_test_enrichment(app_and_client, monkeypatch):
    app, client = app_and_client
    csrf = login(client)
    created = client.post(
        "/api/v1/proxies",
        json={
            "name": "EU residential",
            "protocol": "socks5",
            "host": "proxy.example.com",
            "port": 1080,
            "provider": "Vetted Provider",
            "tags": ["EU", "residential", "eu"],
            "country": "de",
            "asn": "AS3320 Deutsche Telekom",
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert created.status_code == 201, created.text
    proxy = created.json()["proxy"]
    assert proxy["provider"] == "Vetted Provider"
    assert proxy["tags"] == ["eu", "residential"]
    assert proxy["country"] == "DE"
    assert proxy["health_score"] > 0
    assert proxy["success_count"] == 0 and proxy["success_rate"] is None

    class ProbeResponse:
        status_code = 200

        def json(self):
            return {"country": "DE", "org": "AS3320 Deutsche Telekom"}

    import wraith_api.routers.proxies as proxy_routes

    monkeypatch.setattr(proxy_routes, "_probe_proxy", lambda url: ProbeResponse())
    tested = client.post(f"/api/v1/proxies/{proxy['id']}/test")
    assert tested.status_code == 200, tested.text
    tested_proxy = tested.json()["proxy"]
    assert tested_proxy["last_status"] == "ok"
    assert tested_proxy["success_count"] == 1
    assert tested_proxy["success_rate"] == 1.0
    assert tested_proxy["country"] == "DE"
    assert tested_proxy["asn"].startswith("AS3320")

    def fail(url):
        raise RuntimeError("connection failed")

    monkeypatch.setattr(proxy_routes, "_probe_proxy", fail)
    failed = client.post(f"/api/v1/proxies/{proxy['id']}/test").json()["proxy"]
    assert failed["last_status"] == "error"
    assert failed["failure_count"] == 1
    assert failed["consecutive_failures"] == 1
    assert failed["cooldown_active"] is True
    assert failed["cooldown_until"]
    assert failed["health_score"] <= 10
    assert failed["success_rate"] == 0.5

    listing = client.get("/api/v1/proxies").json()
    assert listing["summary"]["total"] == 1
    assert listing["summary"]["cooling_down"] == 1

    bad_country = client.post(
        "/api/v1/proxies",
        json={"name": "Bad country", "host": "proxy.example.com", "port": 8080, "country": "Germany"},
        headers={"X-CSRF-Token": csrf},
    )
    assert bad_country.status_code == 400


def test_source_proxy_selector_and_job_proxy_session(app_and_client):
    app, client = app_and_client
    csrf = login(client)
    recipe = json.dumps(
        {
            "steps": [{"action": "goto", "url": "/"}],
            "extract": {"item": "article", "fields": {"title": "h2"}},
        }
    )
    created = client.post(
        "/api/v1/sources",
        json={
            "name": "Residential source",
            "base_url": "https://example.com",
            "recipe": recipe,
            "egress_mode": "proxies",
            "proxy_selector": "eu, residential",
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert created.status_code == 201, created.text
    source = created.json()["source"]
    assert source["proxy_selector"] == "eu, residential"
    patched = client.patch(
        f"/api/v1/sources/{source['id']}",
        json={"proxy_selector": "us"},
        headers={"X-CSRF-Token": csrf},
    )
    assert patched.status_code == 200
    assert patched.json()["source"]["proxy_selector"] == "us"

    job = client.post(
        "/api/v1/jobs",
        json={
            "name": "Sticky job",
            "source_ids": [source["id"]],
            "workflow": "version: 1\nsteps: []\n",
            "proxy_session": "sticky",
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert job.status_code == 201, job.text
    job_body = job.json()["job"]
    assert job_body["proxy_session"] == "sticky"
    bad = client.post(
        "/api/v1/jobs",
        json={
            "name": "Bad session job",
            "source_ids": [source["id"]],
            "workflow": "version: 1\nsteps: []\n",
            "proxy_session": "sometimes",
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert bad.status_code == 400
    updated = client.patch(
        f"/api/v1/jobs/{job_body['id']}",
        json={"proxy_session": "rotate"},
        headers={"X-CSRF-Token": csrf},
    )
    assert updated.status_code == 200
    assert updated.json()["job"]["proxy_session"] == "rotate"

    invalid_run = client.post(
        f"/api/v1/jobs/{job_body['id']}/run",
        json={"proxy_session": "sometimes"},
        headers={"X-CSRF-Token": csrf},
    )
    assert invalid_run.status_code == 400
    queued = client.post(
        f"/api/v1/jobs/{job_body['id']}/run",
        json={"proxy_session": "sticky"},
        headers={"X-CSRF-Token": csrf},
    )
    assert queued.status_code == 202, queued.text
    assert queued.json()["proxy_session"] == "sticky"
