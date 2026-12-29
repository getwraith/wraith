import pytest
from fastapi.testclient import TestClient

from wraith_core.auth import AdminConfig, hash_password
from wraith_core.models import Source, User, WorkspaceMember
from wraith_api.main import create_app


@pytest.fixture()
def app_and_client(monkeypatch, tmp_path):
    monkeypatch.delenv("WRAITH_SCIM_TOKEN", raising=False)
    admin = AdminConfig(username="admin", password_hash=hash_password("testpassword"), secret="sekret", session_hours=1)
    app = create_app(f"sqlite:///{tmp_path / 'scim.db'}", admin=admin, create_tables=True)
    app.state.internal_token = "internal-secret"
    with TestClient(app) as client:
        yield app, client


def auth(token="scim-secret"):
    return {"Authorization": f"Bearer {token}"}


def test_scim_requires_configuration_and_bearer_token(app_and_client, monkeypatch):
    app, client = app_and_client
    hidden = client.get("/scim/v2/Users")
    assert hidden.status_code == 404
    monkeypatch.setenv("WRAITH_SCIM_TOKEN", "scim-secret")
    assert client.get("/scim/v2/Users").status_code == 401
    assert client.get("/scim/v2/Users", headers=auth("wrong")).status_code == 401
    config = client.get("/scim/v2/ServiceProviderConfig", headers=auth())
    assert config.status_code == 200
    assert config.headers["content-type"].startswith("application/scim+json")
    assert config.json()["patch"]["supported"] is True


def test_scim_create_filter_patch_deprovision_and_delete(app_and_client, monkeypatch):
    app, client = app_and_client
    monkeypatch.setenv("WRAITH_SCIM_TOKEN", "scim-secret")
    created = client.post(
        "/scim/v2/Users",
        headers=auth(),
        json={
            "schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"],
            "userName": "ada.scim",
            "displayName": "Ada Lovelace",
            "emails": [{"value": "ada@example.com", "primary": True}],
            "active": True,
        },
    )
    assert created.status_code == 201, created.text
    resource = created.json()
    user_id = int(resource["id"])
    assert resource["userName"] == "ada.scim" and resource["active"] is True
    assert resource["emails"][0]["value"] == "ada@example.com"

    duplicate = client.post("/scim/v2/Users", headers=auth(), json={"userName": "ada.scim"})
    assert duplicate.status_code == 409

    filtered = client.get('/scim/v2/Users?filter=userName eq "ada.scim"', headers=auth())
    assert filtered.status_code == 200
    assert filtered.json()["totalResults"] == 1
    assert filtered.json()["Resources"][0]["id"] == str(user_id)
    bad_filter = client.get('/scim/v2/Users?filter=emails co "x"', headers=auth())
    assert bad_filter.status_code == 400

    # The provisioned user owns a source; deprovisioning through SCIM hands it to the workspace owner.
    with app.state.session_factory() as session:
        session.add(Source(workspace_id=1, name="SCIM user source", owner_id=user_id, base_url="https://example.com", recipe_yaml="steps: []"))
        session.commit()
    disabled = client.patch(
        f"/scim/v2/Users/{user_id}",
        headers=auth(),
        json={
            "schemas": ["urn:ietf:params:scim:api:messages:2.0:PatchOp"],
            "Operations": [{"op": "replace", "path": "active", "value": False}],
        },
    )
    assert disabled.status_code == 200, disabled.text
    assert disabled.json()["active"] is False
    with app.state.session_factory() as session:
        user = session.get(User, user_id)
        assert user.enabled is False
        assert session.query(WorkspaceMember).filter(WorkspaceMember.user_id == user_id).count() == 0
        source = session.query(Source).filter(Source.name == "SCIM user source").one()
        assert source.owner_id == 1

    # Re-enabling via SCIM restores the account and default membership.
    enabled = client.patch(
        f"/scim/v2/Users/{user_id}",
        headers=auth(),
        json={"Operations": [{"op": "replace", "value": {"active": True}}]},
    )
    assert enabled.status_code == 200 and enabled.json()["active"] is True
    with app.state.session_factory() as session:
        assert session.get(User, user_id).enabled is True
        assert session.get(WorkspaceMember, (1, user_id)) is not None

    # DELETE deprovisions too and returns 204.
    deleted = client.delete(f"/scim/v2/Users/{user_id}", headers=auth())
    assert deleted.status_code == 204
    fetched = client.get(f"/scim/v2/Users/{user_id}", headers=auth())
    assert fetched.status_code == 200 and fetched.json()["active"] is False
    missing = client.delete("/scim/v2/Users/99999", headers=auth())
    assert missing.status_code == 404
