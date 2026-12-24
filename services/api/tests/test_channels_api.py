import json

import pytest
from fastapi.testclient import TestClient

from wraith_core.auth import AdminConfig, hash_password
from wraith_core.models import Channel, Delivery, Job, OutboxEvent, Run
from wraith_api.main import create_app


@pytest.fixture()
def app_and_client(monkeypatch, tmp_path):
    monkeypatch.delenv("WRAITH_ALLOW_PRIVATE_WEBHOOKS", raising=False)
    admin = AdminConfig(username="admin", password_hash=hash_password("testpassword"), secret="sekret", session_hours=1)
    app = create_app(f"sqlite:///{tmp_path / 'channels.db'}", admin=admin, create_tables=True)
    app.state.internal_token = "internal-secret"
    with TestClient(app) as client:
        yield app, client


def login(client):
    response = client.post("/api/v1/auth/login", json={"username": "admin", "password": "testpassword"})
    assert response.status_code == 200
    return response.json()["csrf"]


def test_channel_crud_test_rotate_and_masked_listing(app_and_client, monkeypatch):
    import wraith_api.routers.delivery as delivery_routes

    app, client = app_and_client
    csrf = login(client)
    headers = {"X-CSRF-Token": csrf}

    created = client.post(
        "/api/v1/channels",
        json={"name": "Ops webhook", "type": "webhook", "url": "https://hooks.example.com/services/secret-token", "mode": "digest"},
        headers=headers,
    )
    assert created.status_code == 201, created.text
    body = created.json()
    channel = body["channel"]
    channel_id = channel["id"]
    secret = body["signing_secret"]
    assert secret.startswith("whsec_")
    assert channel["has_signing_secret"] is True
    assert channel["url_masked"] == "https://hooks.example.com/…oken"
    assert "secret-token" not in json.dumps(channel)
    assert secret not in json.dumps(client.get("/api/v1/channels").json())

    listed = client.get("/api/v1/channels").json()["channels"]
    assert listed[0]["id"] == channel_id and listed[0]["job_count"] == 0
    assert listed[0]["has_signing_secret"] is True

    duplicate = client.post(
        "/api/v1/channels",
        json={"name": "Ops webhook", "url": "https://hooks.example.com/other"},
        headers=headers,
    )
    assert duplicate.status_code == 409
    for bad_url in ["http://hooks.example.com/x", "https://127.0.0.1/x", "https://user:pw@hooks.example.com/x"]:
        denied = client.post(
            "/api/v1/channels",
            json={"name": f"Bad {bad_url}", "url": bad_url},
            headers=headers,
        )
        assert denied.status_code == 400

    patched = client.patch(
        f"/api/v1/channels/{channel_id}",
        json={"name": "Renamed webhook", "mode": "per_item", "enabled": False},
        headers=headers,
    )
    assert patched.status_code == 200
    assert patched.json()["channel"]["name"] == "Renamed webhook"
    assert patched.json()["channel"]["mode"] == "per_item"
    assert patched.json()["channel"]["enabled"] is False
    # Omitted URL is preserved; replacing it revalidates.
    bad_patch = client.patch(f"/api/v1/channels/{channel_id}", json={"url": "http://bad.example/x"}, headers=headers)
    assert bad_patch.status_code == 400

    test_calls = []

    def fake_test(session, channel_id_arg, *, secret):
        test_calls.append((channel_id_arg, secret))
        channel_row = session.get(Channel, channel_id_arg)
        from wraith_core.models import utcnow

        channel_row.last_test_ok = True
        channel_row.last_test_at = utcnow()
        session.commit()
        return {"ok": True, "status": "ok", "http_status": 200, "error": None, "duration_ms": 42, "bytes_sent": 120}

    monkeypatch.setattr(delivery_routes, "deliver_test", fake_test)
    tested = client.post(f"/api/v1/channels/{channel_id}/test", headers=headers)
    assert tested.status_code == 200
    assert tested.json()["ok"] is True and tested.json()["http_status"] == 200
    assert test_calls == [(channel_id, "sekret")]
    refreshed = client.get("/api/v1/channels").json()["channels"][0]
    assert refreshed["last_test_ok"] is True and refreshed["last_test_at"]

    rotated = client.post(f"/api/v1/channels/{channel_id}/rotate-secret", headers=headers)
    assert rotated.status_code == 200
    assert rotated.json()["signing_secret"].startswith("whsec_")
    assert rotated.json()["signing_secret"] != secret

    slack = client.post(
        "/api/v1/channels",
        json={"name": "Slack team", "type": "slack", "url": "https://hooks.slack.com/services/T/B/X"},
        headers=headers,
    )
    assert slack.status_code == 201
    assert "signing_secret" not in slack.json()
    slack_rotate = client.post(f"/api/v1/channels/{slack.json()['channel']['id']}/rotate-secret", headers=headers)
    assert slack_rotate.status_code == 400

    deleted = client.delete(f"/api/v1/channels/{channel_id}", headers=headers)
    assert deleted.status_code == 200
    assert [c["name"] for c in client.get("/api/v1/channels").json()["channels"]] == ["Slack team"]


def test_delivery_list_joins_names_and_retry_requeues_payload(app_and_client):
    app, client = app_and_client
    csrf = login(client)
    headers = {"X-CSRF-Token": csrf}
    with app.state.session_factory() as session:
        channel = Channel(name="Ops", type="webhook", url_enc="v1:unused", mode="digest", enabled=True)
        job = Job(name="Turtle job", description="", workflow_yaml="version: 1\nsteps: []", enabled=True, interval_minutes=0, dispatch_mode="inherit")
        session.add_all([channel, job])
        session.flush()
        run = Run(kind="job", job_id=job.id, status="success", selected_items=[
            {"title": "Carettochelyidae", "url": "https://example.com/t", "content": "Pig-nosed turtle", "source": "Turtles", "fields": {"common_name": "Pig-nosed turtle"}}
        ])
        session.add(run)
        session.flush()
        delivery = Delivery(
            channel_id=channel.id, job_id=job.id, run_id=run.id, delivery_key="job:1:run:1:channel:1",
            status="error", http_status=500, items=0, attempts=2, error="HTTP 500", bytes_sent=44, duration_ms=81,
        )
        session.add(delivery)
        session.commit()
        delivery_id = delivery.id
        channel_id = channel.id
        run_id = run.id

    listed = client.get("/api/v1/deliveries?limit=10").json()["deliveries"]
    assert listed[0]["channel_name"] == "Ops"
    assert listed[0]["job_name"] == "Turtle job"
    assert listed[0]["attempts"] == 2 and listed[0]["bytes_sent"] == 44 and listed[0]["duration_ms"] == 81

    retried = client.post(f"/api/v1/deliveries/{delivery_id}/retry", headers=headers)
    assert retried.status_code == 200, retried.text
    assert retried.json()["status"] == "pending"
    with app.state.session_factory() as session:
        delivery = session.get(Delivery, delivery_id)
        assert delivery.status == "pending" and delivery.delivery_key == "job:1:run:1:channel:1"
        event = session.query(OutboxEvent).filter(OutboxEvent.topic == "delivery").one()
        payload = event.payload
        assert payload["channel_id"] == channel_id and payload["run_id"] == run_id
        assert payload["delivery_key"] == "job:1:run:1:channel:1"
        assert payload["payload"]["items"][0]["fields"]["common_name"] == "Pig-nosed turtle"
        # Marking it complete rejects further retry attempts.
        delivery.status = "ok"
        session.commit()
    conflict = client.post(f"/api/v1/deliveries/{delivery_id}/retry", headers=headers)
    assert conflict.status_code == 409
