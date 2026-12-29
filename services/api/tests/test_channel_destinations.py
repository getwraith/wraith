import json

import pytest
from fastapi.testclient import TestClient

from wraith_core.auth import AdminConfig, hash_password
from wraith_core.models import Channel
from wraith_api.main import create_app


@pytest.fixture()
def app_and_client(monkeypatch, tmp_path):
    monkeypatch.delenv("WRAITH_ALLOW_PRIVATE_WEBHOOKS", raising=False)
    monkeypatch.delenv("WRAITH_ALLOW_PRIVATE_DESTINATIONS", raising=False)
    monkeypatch.setenv("WRAITH_LOCAL_DELIVERY_DIR", str(tmp_path / "deliveries"))
    admin = AdminConfig(username="admin", password_hash=hash_password("testpassword"), secret="sekret", session_hours=1)
    app = create_app(f"sqlite:///{tmp_path / 'destinations.db'}", admin=admin, create_tables=True)
    app.state.internal_token = "internal-secret"
    with TestClient(app) as client:
        yield app, client, tmp_path / "deliveries"


def login(client):
    response = client.post("/api/v1/auth/login", json={"username": "admin", "password": "testpassword"})
    assert response.status_code == 200
    return response.json()["csrf"]


def test_create_local_sftp_and_apprise_channels_with_masking(app_and_client, monkeypatch):
    app, client, root = app_and_client
    csrf = login(client)
    headers = {"X-CSRF-Token": csrf}

    local = client.post(
        "/api/v1/channels",
        json={"name": "Local exports", "type": "local", "url": "local://exports/weekly", "mode": "digest"},
        headers=headers,
    )
    assert local.status_code == 201, local.text
    local_channel = local.json()["channel"]
    assert local_channel["type"] == "local"
    assert local_channel["url_masked"] == "local://exports/weekly"
    assert "signing_secret" not in local.json()
    assert local_channel["has_signing_secret"] is False

    tested = client.post(f"/api/v1/channels/{local_channel['id']}/test", headers=headers)
    assert tested.status_code == 200, tested.text
    assert tested.json()["ok"] is True
    test_files = list((root / "exports" / "weekly").glob("wraith-test_*.json"))
    assert len(test_files) == 1
    assert json.loads(test_files[0].read_text("utf-8"))["event"] == "job.test"

    for bad_url in ["local://", "local://../escape", "local:///etc/passwd", "file:///etc/passwd", "https://hooks.example.com/x"]:
        denied = client.post(
            "/api/v1/channels",
            json={"name": f"Bad local {bad_url}", "type": "local", "url": bad_url},
            headers=headers,
        )
        assert denied.status_code == 400, bad_url

    absolute = str(root / "absolute")
    inside = client.post(
        "/api/v1/channels",
        json={"name": "Local absolute", "type": "local", "url": f"file://{absolute}"},
        headers=headers,
    )
    assert inside.status_code == 201, inside.text
    assert inside.json()["channel"]["url_masked"] == "local://absolute"

    monkeypatch.setenv("WRAITH_ALLOW_PRIVATE_WEBHOOKS", "1")
    sftp_url = "sftp://deploy:s3cret@files.example.com:2222/uploads/drop?key=/keys/id_ed25519&passphrase=pw"
    sftp = client.post(
        "/api/v1/channels",
        json={"name": "SFTP drop", "type": "sftp", "url": sftp_url, "mode": "digest"},
        headers=headers,
    )
    assert sftp.status_code == 201, sftp.text
    sftp_body = sftp.json()
    assert sftp_body["channel"]["type"] == "sftp"
    assert sftp_body["channel"]["url_masked"].startswith("sftp://deploy@files.example.com:2222/…")
    assert "s3cret" not in json.dumps(sftp_body) and "id_ed25519" not in json.dumps(sftp_body)
    with app.state.session_factory() as session:
        row = session.get(Channel, sftp_body["channel"]["id"])
        assert row.url_enc.startswith("v1:") and "s3cret" not in row.url_enc
    for bad in [
        "https://files.example.com/uploads",
        "sftp://files.example.com/uploads",
        "sftp://deploy@files.example.com",
        "sftp://deploy@files.example.com/drop?unsupported=1",
    ]:
        denied = client.post(
            "/api/v1/channels",
            json={"name": f"Bad sftp {bad}", "type": "sftp", "url": bad},
            headers=headers,
        )
        assert denied.status_code == 400, bad

    apprise_url = "json://hooks.example.com/secret-token,mailto://user:pass@example.com"
    apprise = client.post(
        "/api/v1/channels",
        json={"name": "Apprise alerts", "type": "apprise", "url": apprise_url, "mode": "digest"},
        headers=headers,
    )
    assert apprise.status_code == 201, apprise.text
    assert apprise.json()["channel"]["url_masked"] == "json://…"
    assert "secret-token" not in json.dumps(apprise.json())
    assert "signing_secret" not in apprise.json()
    for bad in ["not-a-url", "invalid://example", "file:///tmp/out", "json://example.com/a with space"]:
        denied = client.post(
            "/api/v1/channels",
            json={"name": f"Bad apprise {bad}", "type": "apprise", "url": bad},
            headers=headers,
        )
        assert denied.status_code == 400, bad


def test_channel_type_change_revalidates_existing_destination(app_and_client):
    app, client, root = app_and_client
    csrf = login(client)
    headers = {"X-CSRF-Token": csrf}
    created = client.post(
        "/api/v1/channels",
        json={"name": "Change me", "type": "webhook", "url": "https://hooks.example.com/x"},
        headers=headers,
    ).json()["channel"]
    rejected = client.patch(
        f"/api/v1/channels/{created['id']}",
        json={"type": "local"},
        headers=headers,
    )
    assert rejected.status_code == 400
    converted = client.patch(
        f"/api/v1/channels/{created['id']}",
        json={"type": "local", "url": "local://converted"},
        headers=headers,
    )
    assert converted.status_code == 200, converted.text
    assert converted.json()["channel"]["type"] == "local"
    assert converted.json()["channel"]["has_signing_secret"] is False
