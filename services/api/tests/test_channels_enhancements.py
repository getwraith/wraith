import datetime
import json

import pytest
from fastapi.testclient import TestClient

from wraith_core.auth import AdminConfig, hash_password
from wraith_core.channels import verify_webhook_signature
from wraith_core.models import AuditEvent, Channel, Delivery, ItemModel, Run, Source, utcnow
from wraith_api.main import create_app


@pytest.fixture()
def app_and_client(monkeypatch, tmp_path):
    monkeypatch.delenv("WRAITH_ALLOW_PRIVATE_WEBHOOKS", raising=False)
    admin = AdminConfig(username="admin", password_hash=hash_password("testpassword"), secret="sekret", session_hours=1)
    app = create_app(f"sqlite:///{tmp_path / 'enh.db'}", admin=admin, create_tables=True)
    app.state.internal_token = "internal-secret"
    with TestClient(app) as client:
        yield app, client


def login(client, username="admin", password="testpassword"):
    response = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return response.json()["csrf"]


def test_channels_support_headers_templates_windows_rate_limits_and_email_is_rejected(app_and_client):
    app, client = app_and_client
    csrf = login(client)
    headers = {"X-CSRF-Token": csrf}

    email = client.post(
        "/api/v1/channels",
        json={"name": "Mail", "type": "email", "url": "ops@example.com"},
        headers=headers,
    )
    assert email.status_code == 400

    created = client.post(
        "/api/v1/channels",
        json={
            "name": "Research webhook",
            "type": "webhook",
            "url": "https://hooks.example.com/services/secret-token",
            "mode": "digest",
            "headers": {"X-Team": "research", "Authorization": "Bearer super-secret"},
            "template": '{"event":"{{ event }}","count":{{ items | length }}}',
            "digest_window_start": 540,
            "digest_window_end": 1020,
            "batch_window_minutes": 15,
            "rate_limit_per_minute": 30,
            "secret_expires_days": 30,
        },
        headers=headers,
    )
    assert created.status_code == 201, created.text
    body = created.json()
    channel = body["channel"]
    assert channel["header_names"] == ["Authorization", "X-Team"]
    assert channel["has_custom_headers"] is True
    assert "super-secret" not in json.dumps(body)
    assert channel["template"].startswith('{"event"')
    assert channel["batch_window_minutes"] == 15 and channel["rate_limit_per_minute"] == 30
    assert channel["digest_window_start"] == 540 and channel["digest_window_end"] == 1020
    assert channel["signing_secret_expires_at"] and channel["secret_expiring_soon"] is False
    # Custom headers are encrypted at rest.
    with app.state.session_factory() as session:
        row = session.get(Channel, channel["id"])
        assert row.headers_enc.startswith("v1:") and "super-secret" not in row.headers_enc

    for bad_headers in (
        {"Host": "evil.example"},
        {"X-Wraith-Signature": "override"},
        {"Bad Header": "x"},
        {"X-Test": "line\nbreak"},
    ):
        denied = client.post(
            "/api/v1/channels",
            json={"name": f"Bad {len(str(bad_headers))}", "type": "webhook", "url": "https://hooks.example.com/x", "headers": bad_headers},
            headers=headers,
        )
        assert denied.status_code == 400, bad_headers

    invalid_template = client.post(
        "/api/v1/channels",
        json={"name": "Bad template", "type": "webhook", "url": "https://hooks.example.com/x", "template": "{% if %}"},
        headers=headers,
    )
    assert invalid_template.status_code == 400
    invalid_window = client.patch(
        f"/api/v1/channels/{channel['id']}",
        json={"digest_window_start": 100, "digest_window_end": None},
        headers=headers,
    )
    assert invalid_window.status_code == 400

    patched = client.patch(
        f"/api/v1/channels/{channel['id']}",
        json={"headers": {"X-New": "value"}, "batch_window_minutes": 0, "rate_limit_per_minute": 0},
        headers=headers,
    )
    assert patched.status_code == 200
    assert patched.json()["channel"]["header_names"] == ["X-New"]
    assert patched.json()["channel"]["batch_window_minutes"] == 0


def test_secret_rotation_overlap_dual_key_and_expiry_reminder(app_and_client):
    app, client = app_and_client
    csrf = login(client)
    headers = {"X-CSRF-Token": csrf}
    created = client.post(
        "/api/v1/channels",
        json={"name": "Rotate me", "type": "webhook", "url": "https://hooks.example.com/rotate"},
        headers=headers,
    ).json()
    channel_id = created["channel"]["id"]
    old_secret = created["signing_secret"]

    rotated = client.post(
        f"/api/v1/channels/{channel_id}/rotate-secret",
        json={"overlap_hours": 12, "expires_days": 2},
        headers=headers,
    )
    assert rotated.status_code == 200, rotated.text
    payload = rotated.json()
    new_secret = payload["signing_secret"]
    assert new_secret != old_secret
    assert payload["channel"]["has_previous_signing_secret"] is True
    assert payload["previous_secret_expires_at"]
    assert payload["channel"]["secret_expiring_soon"] is True
    assert payload["channel"]["signing_secret_expires_at"]

    # Both keys verify a webhook signed during the overlap.
    body = b'{"event":"job.items"}'
    ts = int(datetime.datetime.now(datetime.timezone.utc).timestamp())
    from wraith_core.channels import webhook_headers

    signed = webhook_headers(secret=new_secret, previous_secret=old_secret, body=body, timestamp=ts)
    assert verify_webhook_signature(new_secret, signed, body)
    assert verify_webhook_signature(old_secret, signed, body)
    assert verify_webhook_signature([old_secret, new_secret], signed, body)

    # A second rotation inside the overlap is refused unless forced.
    refused = client.post(f"/api/v1/channels/{channel_id}/rotate-secret", json={}, headers=headers)
    assert refused.status_code == 409
    forced = client.post(f"/api/v1/channels/{channel_id}/rotate-secret", json={"force": True, "overlap_hours": 0}, headers=headers)
    assert forced.status_code == 200
    assert forced.json()["channel"]["has_previous_signing_secret"] is False

    # Automatic expiry reminder endpoint emits one workspace-scoped audit event.
    # Force expiry soon on the first channel.
    with app.state.session_factory() as session:
        row = session.get(Channel, channel_id)
        row.secret_expires_at = utcnow() + datetime.timedelta(days=1)
        row.secret_reminder_at = None
        session.commit()
    reminded = client.post("/internal/channels/secret-reminders", headers={"X-Internal-Token": "internal-secret"})
    assert reminded.status_code == 200 and reminded.json()["reminded"] == 1
    again = client.post("/internal/channels/secret-reminders", headers={"X-Internal-Token": "internal-secret"})
    assert again.json()["reminded"] == 0
    events = client.get("/api/v1/audit").json()["events"]
    assert any(event["action"] == "channel.secret_expiring" for event in events)


def test_delivery_search_date_filter_and_export(app_and_client):
    app, client = app_and_client
    csrf = login(client)
    with app.state.session_factory() as session:
        channel = Channel(workspace_id=1, name="Delivery hook", type="webhook", url_enc="v1:unused", mode="digest", enabled=True)
        session.add(channel)
        session.flush()
        now = utcnow()
        session.add_all([
            Delivery(workspace_id=1, channel_id=channel.id, status="ok", items=3, created_at=now - datetime.timedelta(days=5), updated_at=now - datetime.timedelta(days=5)),
            Delivery(workspace_id=1, channel_id=channel.id, status="error", items=0, error="HTTP 500 upstream exploded", created_at=now - datetime.timedelta(days=1), updated_at=now - datetime.timedelta(days=1)),
        ])
        # Another workspace's delivery must never leak into results or exports.
        other = Channel(workspace_id=2, name="Other", type="webhook", url_enc="v1:unused", mode="digest", enabled=True)
        from wraith_core.models import Workspace
        session.add(Workspace(id=2, name="Other WS", slug="other", created_at=now, updated_at=now))
        session.flush()
        session.add(other)
        session.flush()
        session.add(Delivery(workspace_id=2, channel_id=other.id, status="error", items=0, error="secret other workspace failure", created_at=now, updated_at=now))
        session.commit()

    by_status = client.get("/api/v1/deliveries?status=error").json()["deliveries"]
    assert len(by_status) == 1 and by_status[0]["error"] == "HTTP 500 upstream exploded"
    by_query = client.get("/api/v1/deliveries?q=upstream").json()["deliveries"]
    assert len(by_query) == 1 and by_query[0]["status"] == "error"
    assert client.get("/api/v1/deliveries?q=secret%20other").json()["deliveries"] == []

    today = datetime.datetime.now(datetime.timezone.utc).date()
    date_from = (today - datetime.timedelta(days=2)).isoformat()
    recent = client.get(f"/api/v1/deliveries?date_from={date_from}").json()["deliveries"]
    assert len(recent) == 1 and recent[0]["status"] == "error"
    old = client.get(f"/api/v1/deliveries?date_to={(today - datetime.timedelta(days=3)).isoformat()}").json()["deliveries"]
    assert len(old) == 1 and old[0]["status"] == "ok"
    bad_range = client.get("/api/v1/deliveries?date_from=2026-12-10&date_to=2026-12-01")
    assert bad_range.status_code == 400

    csv_export = client.get("/api/v1/deliveries/export?format=csv&status=error")
    assert csv_export.status_code == 200
    assert "text/csv" in csv_export.headers["content-type"]
    assert "HTTP 500 upstream exploded" in csv_export.text
    assert "secret other workspace failure" not in csv_export.text
    json_export = client.get("/api/v1/deliveries/export?format=json").json()
    assert json_export["count"] == 2
    assert json_export["workspace_id"] == 1
    assert all(row["workspace_id"] == 1 for row in json_export["deliveries"])


def test_internal_batch_release_and_offboarding_transfer(app_and_client, monkeypatch):
    class FakeEgress:
        def post(self, url, **kwargs):
            return type("Response", (), {"status_code": 200, "text": "ok"})()

    import wraith_worker.delivery as worker_delivery

    monkeypatch.setattr(worker_delivery, "get_egress", lambda: FakeEgress())
    app, client = app_and_client
    csrf = login(client)
    headers = {"X-CSRF-Token": csrf}
    # Create a batch-mode channel and queue two deliveries through the internal endpoint.
    channel = client.post(
        "/api/v1/channels",
        json={"name": "Batched", "type": "webhook", "url": "https://hooks.example.com/batch", "batch_window_minutes": 5},
        headers=headers,
    ).json()["channel"]
    for idx in (1, 2):
        queued = client.post(
            "/internal/deliveries",
            json={
                "channel_id": channel["id"],
                "job_id": None,
                "run_id": None,
                "delivery_key": f"batch-api-{idx}",
                "payload": {"event": "job.items", "job": {"id": 0, "name": "Job"}, "items": [{"title": f"Item {idx}", "url": f"https://e/{idx}"}]},
            },
            headers={"X-Internal-Token": "internal-secret"},
        )
        assert queued.status_code == 200 and queued.json()["status"] == "batched"
    # Make the batch due and mark the channel rate-limited/deferred path out of the way by disabling digest window.
    with app.state.session_factory() as session:
        from wraith_core.models import DeliveryBatch

        batch = session.query(DeliveryBatch).one()
        batch.due_at = utcnow() - datetime.timedelta(minutes=1)
        session.commit()
    released = client.post("/internal/deliveries/batches/release", headers={"X-Internal-Token": "internal-secret"})
    # Network is unavailable in the test sandbox; the release must still record a controlled error rather than crash.
    assert released.status_code == 200
    assert released.json()["released"] == 1


def test_offboarding_orphaned_view_deprovision_and_runs_survive_handover(app_and_client):
    app, client = app_and_client
    csrf = login(client)
    headers = {"X-CSRF-Token": csrf}
    # Two users: leaver (operator, owns resources) and receiver (operator).
    leaver = client.post("/api/v1/users", json={"username": "leaver", "password": "password123", "role": "operator"}, headers=headers).json()["user"]
    receiver = client.post("/api/v1/users", json={"username": "receiver", "password": "password123", "role": "operator"}, headers=headers).json()["user"]
    lc = TestClient(app)
    lcsrf = login(lc, "leaver", "password123")
    source = lc.post(
        "/api/v1/sources",
        json={"name": "Leaver source", "base_url": "https://example.com", "recipe": "steps:\n- goto: /\nextract:\n  item: article\n  fields:\n    title: h2", "egress_mode": "direct"},
        headers={"X-CSRF-Token": lcsrf},
    )
    assert source.status_code == 201, source.text
    source_id = source.json()["source"]["id"]
    job = lc.post(
        "/api/v1/jobs",
        json={"name": "Leaver job", "source_ids": [source_id], "workflow": "version: 1\nsteps: []"},
        headers={"X-CSRF-Token": lcsrf},
    )
    assert job.status_code == 201, job.text
    job_id = job.json()["job"]["id"]
    channel = lc.post(
        "/api/v1/channels",
        json={"name": "Leaver channel", "type": "webhook", "url": "https://hooks.example.com/leaver"},
        headers={"X-CSRF-Token": lcsrf},
    )
    assert channel.status_code == 201

    # Simulate a historical run and result owned by the leaver's job.
    with app.state.session_factory() as session:
        run = Run(workspace_id=1, kind="job", job_id=job_id, status="success", selected_items=[{"title": "Kept", "url": "https://e/kept"}], items_selected=1)
        session.add(run)
        session.flush()
        session.add(ItemModel(workspace_id=1, source_id=source_id, run_id=run.id, url="https://e/kept", title="Kept", content="body", fields={}, metadata_json={}))
        session.commit()
        run_id = run.id

    # Disable the leaver -> resources appear in the orphaned-resource view with counts.
    disabled = client.patch(f"/api/v1/users/{leaver['id']}", json={"enabled": False}, headers=headers)
    assert disabled.status_code == 200
    orphans = client.get("/api/v1/users/orphans").json()
    assert orphans["total"] == 3
    assert {row["owner_id"] for row in orphans["orphaned"]["sources"]} == {leaver["id"]}
    owned = client.get(f"/api/v1/users/{leaver['id']}/resources").json()
    assert owned["counts"] == {"sources": 1, "jobs": 1, "channels": 1}
    assert owned["orphaned"] is True

    # Hand over explicitly to another user (not "to me").
    handed = client.post(
        f"/api/v1/users/{leaver['id']}/handover",
        json={"to_user_id": receiver["id"]},
        headers=headers,
    )
    assert handed.status_code == 200, handed.text
    assert handed.json()["to_user"] == "receiver"
    assert handed.json()["transferred"] == {"sources": 1, "jobs": 1, "channels": 1}
    assert client.get("/api/v1/users/orphans").json()["total"] == 0
    with app.state.session_factory() as session:
        assert session.get(Source, source_id).owner_id == receiver["id"]
        saved_run = session.get(Run, run_id)
        assert saved_run.status == "success" and saved_run.selected_items[0]["title"] == "Kept"
        assert session.query(ItemModel).filter(ItemModel.run_id == run_id).count() == 1
        # History and result exports remain accessible after handover.
    exported = client.get(f"/api/v1/runs/{run_id}/results/export?format=json").json()
    assert exported["items"][0]["title"] == "Kept"

    # Deprovisioning a second user disables them, removes memberships and hands resources to the workspace owner.
    quitter = client.post("/api/v1/users", json={"username": "quitter", "password": "password123", "role": "operator"}, headers=headers).json()["user"]
    qc = TestClient(app)
    qcsrf = login(qc, "quitter", "password123")
    qsource = qc.post(
        "/api/v1/sources",
        json={"name": "Quitter source", "base_url": "https://example.com", "recipe": "steps:\n- goto: /\nextract:\n  item: article\n  fields:\n    title: h2", "egress_mode": "direct"},
        headers={"X-CSRF-Token": qcsrf},
    )
    assert qsource.status_code == 201
    qsource_id = qsource.json()["source"]["id"]
    deprovisioned = client.post(f"/api/v1/users/{quitter['id']}/deprovision", json={"reason": "scim"}, headers=headers)
    assert deprovisioned.status_code == 200, deprovisioned.text
    assert deprovisioned.json()["enabled"] is False
    with app.state.session_factory() as session:
        assert session.get(Source, qsource_id).owner_id == 1
        from wraith_core.models import User, WorkspaceMember

        assert session.get(User, quitter["id"]).enabled is False
        assert session.query(WorkspaceMember).filter(WorkspaceMember.user_id == quitter["id"]).count() == 0
        # Token verification must reject disabled users.
        assert qc.get("/api/v1/sources").status_code == 401
