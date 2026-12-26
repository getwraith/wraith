import pytest
from fastapi.testclient import TestClient

from wraith_core.auth import AdminConfig, hash_password
from wraith_core.models import Channel, Delivery, Job, Run, SampleSnapshot, Source, SourceRevision, utcnow
from wraith_api.main import create_app

RECIPE = "steps:\n- goto: /\nextract:\n  item: article\n  fields:\n    title: h2"
WORKFLOW = "version: 1\nsteps: []"


@pytest.fixture()
def app_and_client(tmp_path):
    admin = AdminConfig(username="admin", password_hash=hash_password("testpassword"), secret="sekret", session_hours=1)
    app = create_app(f"sqlite:///{tmp_path / 'actions.db'}", admin=admin, create_tables=True)
    app.state.internal_token = "internal-secret"
    with TestClient(app) as client:
        yield app, client


def login(client, username="admin", password="testpassword"):
    response = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return response.json()["csrf"]


def make_ws(client, csrf, name, slug):
    response = client.post("/api/v1/workspaces", json={"name": name, "slug": slug}, headers={"X-CSRF-Token": csrf, "X-Wraith-Workspace": ""})
    assert response.status_code == 201, response.text
    return response.json()["workspace"]


def make_source(client, csrf, name, workspace=None):
    headers = {"X-CSRF-Token": csrf}
    if workspace:
        headers["X-Wraith-Workspace"] = str(workspace)
    response = client.post("/api/v1/sources", json={"name": name, "base_url": "https://example.com", "recipe": RECIPE, "egress_mode": "direct"}, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()["source"]


def make_channel(client, csrf, name, workspace=None):
    headers = {"X-CSRF-Token": csrf}
    if workspace:
        headers["X-Wraith-Workspace"] = str(workspace)
    response = client.post("/api/v1/channels", json={"name": name, "type": "webhook", "url": f"https://hooks.example.com/{name.replace(' ', '-')}"}, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


def test_duplicate_source_job_channel_within_workspace(app_and_client):
    app, client = app_and_client
    csrf = login(client)
    headers = {"X-CSRF-Token": csrf}
    source = make_source(client, csrf, "Signals")
    with app.state.session_factory() as session:
        row = session.get(Source, source["id"])
        session.add(SampleSnapshot(workspace_id=1, source_id=row.id, url="https://example.com", items=[{"title": "One", "url": "https://e/1"}], route="direct", warnings=[]))
        session.commit()
    dup_source = client.post(f"/api/v1/sources/{source['id']}/duplicate", headers=headers)
    assert dup_source.status_code == 201, dup_source.text
    copy = dup_source.json()["source"]
    assert copy["id"] != source["id"] and copy["name"] == "Signals (copy)"
    with app.state.session_factory() as session:
        assert session.query(SourceRevision).filter(SourceRevision.source_id == copy["id"]).count() == 1
        assert session.query(SampleSnapshot).filter(SampleSnapshot.source_id == copy["id"]).count() == 1
    again = client.post(f"/api/v1/sources/{source['id']}/duplicate", headers=headers).json()["source"]
    assert again["name"] == "Signals (copy 2)"
    conflict = client.post(f"/api/v1/sources/{source['id']}/duplicate", json={"name": "Signals"}, headers=headers)
    assert conflict.status_code == 409

    channel = make_channel(client, csrf, "Alerts")
    dup_channel = client.post(f"/api/v1/channels/{channel['channel']['id']}/duplicate", headers=headers)
    assert dup_channel.status_code == 201, dup_channel.text
    assert dup_channel.json()["channel"]["name"] == "Alerts (copy)"
    assert dup_channel.json()["signing_secret"] != channel["signing_secret"]

    job = client.post(
        "/api/v1/jobs",
        json={"name": "Signals job", "source_ids": [source["id"]], "channel_ids": [channel["channel"]["id"]], "workflow": WORKFLOW},
        headers=headers,
    )
    assert job.status_code == 201, job.text
    job_id = job.json()["job"]["id"]
    dup_job = client.post(f"/api/v1/jobs/{job_id}/duplicate", headers=headers)
    assert dup_job.status_code == 201, dup_job.text
    copied_job = dup_job.json()["job"]
    assert copied_job["id"] != job_id and copied_job["name"] == "Signals job (copy)"
    assert copied_job["source_ids"] == [source["id"]]
    assert copied_job["channel_ids"] == [channel["channel"]["id"]]


def test_transfer_source_and_channel_and_target_permission_checks(app_and_client):
    app, client = app_and_client
    csrf = login(client)
    headers = {"X-CSRF-Token": csrf, "X-Wraith-Workspace": ""}
    target = make_ws(client, csrf, "Target", "target")
    tid = target["id"]
    source = make_source(client, csrf, "Movable source")
    channel_body = make_channel(client, csrf, "Movable channel")
    channel_id = channel_body["channel"]["id"]
    with app.state.session_factory() as session:
        session.add(SampleSnapshot(workspace_id=1, source_id=source["id"], url="https://example.com", items=[], route="direct", warnings=[]))
        session.add(Delivery(workspace_id=1, channel_id=channel_id, status="ok", items=1, created_at=utcnow(), updated_at=utcnow()))
        session.commit()

    # Non-instance user without membership in the target workspace cannot receive resources.
    bob = client.post("/api/v1/users", json={"username": "bobmove", "password": "password123", "role": "operator"}, headers={"X-CSRF-Token": csrf}).json()["user"]
    bob_ws = make_ws(client, csrf, "Bob WS", "bob-move")
    bc = TestClient(app)
    bcsrf = login(bc, "bobmove", "password123")
    bsource = make_source(bc, bcsrf, "Bob source")
    denied = bc.post(f"/api/v1/sources/{bsource['id']}/transfer", json={"workspace_id": tid}, headers={"X-CSRF-Token": bcsrf})
    assert denied.status_code == 403

    # Transfer source + revisions/samples; source scoped token/membership move cleanly.
    moved = client.post(f"/api/v1/sources/{source['id']}/transfer", json={"workspace_id": tid}, headers=headers)
    assert moved.status_code == 200, moved.text
    assert moved.json()["to_workspace_id"] == tid
    assert client.get("/api/v1/sources", headers={"X-Wraith-Workspace": str(tid)}).json()["sources"][0]["id"] == source["id"]
    assert all(row["id"] != source["id"] for row in client.get("/api/v1/sources").json()["sources"])
    with app.state.session_factory() as session:
        assert session.get(Source, source["id"]).workspace_id == tid
        assert session.query(SampleSnapshot).filter(SampleSnapshot.source_id == source["id"], SampleSnapshot.workspace_id == tid).count() == 1

    moved_channel = client.post(f"/api/v1/channels/{channel_id}/transfer", json={"workspace_id": tid}, headers=headers)
    assert moved_channel.status_code == 200, moved_channel.text
    with app.state.session_factory() as session:
        assert session.get(Channel, channel_id).workspace_id == tid
        assert session.query(Delivery).filter(Delivery.channel_id == channel_id, Delivery.workspace_id == tid).count() == 1
    assert client.get("/api/v1/channels", headers={"X-Wraith-Workspace": str(tid)}).json()["channels"][0]["id"] == channel_id
    # Re-transferring into the same workspace or with a bad id is rejected.
    assert client.post(f"/api/v1/channels/{channel_id}/transfer", json={"workspace_id": tid}, headers={"X-CSRF-Token": csrf, "X-Wraith-Workspace": str(tid)}).status_code == 400
    assert client.post(f"/api/v1/channels/{channel_id}/transfer", json={"workspace_id": 99999}, headers={"X-CSRF-Token": csrf, "X-Wraith-Workspace": str(tid)}).status_code == 404
    assert bob_ws["id"] != tid


def test_transfer_attached_resources_blocked_and_job_transfer_clones_dependencies(app_and_client):
    app, client = app_and_client
    csrf = login(client)
    headers = {"X-CSRF-Token": csrf}
    target = make_ws(client, csrf, "Target jobs", "target-jobs")
    tid = target["id"]
    source = make_source(client, csrf, "Attached source")
    channel_body = make_channel(client, csrf, "Attached channel")
    channel_id = channel_body["channel"]["id"]
    job = client.post(
        "/api/v1/jobs",
        json={"name": "Attached job", "source_ids": [source["id"]], "channel_ids": [channel_id], "workflow": WORKFLOW},
        headers=headers,
    ).json()["job"]
    with app.state.session_factory() as session:
        run = Run(workspace_id=1, kind="job", job_id=job["id"], status="success", selected_items=[{"title": "Old result"}])
        session.add(run)
        session.commit()
        run_id = run.id

    blocked_source = client.post(f"/api/v1/sources/{source['id']}/transfer", json={"workspace_id": tid}, headers=headers)
    assert blocked_source.status_code == 409
    blocked_channel = client.post(f"/api/v1/channels/{channel_id}/transfer", json={"workspace_id": tid}, headers=headers)
    assert blocked_channel.status_code == 409

    # Transferring the job copies its required source and channel into the target and removes the old job.
    transferred = client.post(f"/api/v1/jobs/{job['id']}/transfer", json={"workspace_id": tid}, headers=headers)
    assert transferred.status_code == 200, transferred.text
    body = transferred.json()
    assert body["job"]["id"] != job["id"] and body["job"]["workspace_id"] == tid
    assert body["job"]["name"] == "Attached job"
    target_sources = client.get("/api/v1/sources", headers={"X-Wraith-Workspace": str(tid)}).json()["sources"]
    target_channels = client.get("/api/v1/channels", headers={"X-Wraith-Workspace": str(tid)}).json()["channels"]
    assert [row["name"] for row in target_sources] == ["Attached source"]
    assert [row["name"] for row in target_channels] == ["Attached channel"]
    assert body["job"]["source_ids"] == [target_sources[0]["id"]]
    assert body["job"]["channel_ids"] == [target_channels[0]["id"]]
    assert client.get(f"/api/v1/jobs/{job['id']}").status_code == 404
    # Old job runs remain in the source workspace as history.
    with app.state.session_factory() as session:
        saved_run = session.get(Run, run_id)
        assert saved_run.workspace_id == 1 and saved_run.status == "success"
        assert session.get(Job, job["id"]) is None
        assert session.get(Source, source["id"]).workspace_id == 1  # shared original sources are not moved
    runs = client.get("/api/v1/runs").json()["runs"]
    assert any(row["id"] == run_id and row["selected_items_count"] == 1 for row in runs)
