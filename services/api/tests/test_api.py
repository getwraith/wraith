import json
from dataclasses import dataclass

import pytest
from fastapi.testclient import TestClient

from wraith_core.auth import AdminConfig, hash_password
from wraith_api.main import create_app

RECIPE = json.dumps(
    {
        "steps": [{"action": "goto", "url": "/"}],
        "extract": {"item": "article", "fields": {"title": "h2", "url": "a@href", "content": "p"}},
    }
)

WORKFLOW = """
version: 1
inputs:
  max_items: 10
steps:
  - id: keep
    type: filter
    when: "{{ 'x' in (item.title | lower) }}"
  - id: dedupe
    type: dedupe
    by: [url, title]
  - id: cap
    type: limit
    max: "{{ inputs.max_items }}"
"""


@dataclass
class Doc:
    title: str
    url: str
    text: str = "body"
    published: str = "2026-01-01"
    source: str = "Test"
    metadata: dict = None


class Result:
    route = "tor"
    warnings = []

    def __init__(self, items):
        self.items = items


@pytest.fixture()
def app_and_client(monkeypatch, tmp_path):
    admin = AdminConfig(username="admin", password_hash=hash_password("testpassword"), secret="sekret", session_hours=1)
    app = create_app(f"sqlite:///{tmp_path / 'test.db'}", admin=admin, create_tables=True)
    with TestClient(app) as client:
        yield app, client


def login(client):
    response = client.post("/api/v1/auth/login", json={"username": "admin", "password": "testpassword"})
    assert response.status_code == 200
    return response.json()["csrf"]


def create_source(client, csrf, name="Test"):
    response = client.post(
        "/api/v1/sources",
        json={"name": name, "base_url": "https://example.com", "recipe": RECIPE},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 201, response.text
    return response.json()["source"]["id"]


def create_job(client, csrf, source_id):
    response = client.post(
        "/api/v1/jobs",
        json={"name": "Job", "source_ids": [source_id], "workflow": WORKFLOW},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 201, response.text
    return response.json()["job"]["id"]


def test_requires_login_and_csrf(app_and_client):
    _, client = app_and_client
    assert client.get("/api/v1/sources").status_code == 401
    csrf = login(client)
    assert client.post("/api/v1/sources", json={}).status_code == 403
    assert client.post("/api/v1/sources", json={}, headers={"X-CSRF-Token": csrf}).status_code == 422


def test_source_crud_validation_and_revisions(app_and_client):
    _, client = app_and_client
    csrf = login(client)
    source_id = create_source(client, csrf)
    bad = client.post(
        "/api/v1/sources",
        json={"name": "Bad", "base_url": "ftp://x", "recipe": RECIPE},
        headers={"X-CSRF-Token": csrf},
    )
    assert bad.status_code == 400
    duplicate = client.post(
        "/api/v1/sources",
        json={"name": "Test", "base_url": "https://example.com", "recipe": RECIPE},
        headers={"X-CSRF-Token": csrf},
    )
    assert duplicate.status_code == 409
    updated = client.patch(
        f"/api/v1/sources/{source_id}",
        json={"name": "Renamed", "recipe": RECIPE.replace("article", "section")},
        headers={"X-CSRF-Token": csrf},
    )
    assert updated.status_code == 200
    detail = client.get(f"/api/v1/sources/{source_id}").json()
    assert detail["source"]["name"] == "Renamed"
    assert [rev["revision"] for rev in detail["revisions"]] == [2, 1]


def test_sample_refresh_workflow_preview_and_job_trigger(app_and_client, monkeypatch):
    app, client = app_and_client
    csrf = login(client)
    source_id = create_source(client, csrf)

    import wraith_worker.executor as executor

    monkeypatch.setattr(
        executor,
        "run_site",
        lambda site, egress=None: Result(
            [
                Doc("X one", "https://e/1"),
                Doc("X one", "https://e/1"),
                Doc("Y two", "https://e/2"),
            ]
        ),
    )
    refreshed = client.post(f"/api/v1/sources/{source_id}/sample/refresh", headers={"X-CSRF-Token": csrf})
    assert refreshed.status_code == 200, refreshed.text
    assert refreshed.json()["count"] == 3

    preview = client.post(
        "/api/v1/workflows/preview",
        json={"workflow": WORKFLOW, "source_ids": [source_id]},
    )
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["count"] == 1
    assert body["sample_freshness"][str(source_id)]["item_count"] == 3
    assert body["sample_freshness"][str(source_id)]["created_at"]
    assert body["steps"][0]["out"] == 2
    assert body["steps"][1]["duplicates"] == 1
    assert not any("AI step" in warning for warning in body["warnings"])

    job_id = create_job(client, csrf, source_id)
    job_preview = client.post(f"/api/v1/jobs/{job_id}/preview", json={})
    assert job_preview.status_code == 200
    assert job_preview.json()["count"] == 1

    triggered = client.post(f"/api/v1/jobs/{job_id}/run", headers={"X-CSRF-Token": csrf})
    assert triggered.status_code == 202
    assert triggered.json()["status"] == "queued"
    assert triggered.json()["reprocess_existing"] is True
    from wraith_core.models import OutboxEvent

    with app.state.session_factory() as session:
        event = session.query(OutboxEvent).order_by(OutboxEvent.id.desc()).first()
        assert event.payload["reprocess_existing"] is True
    stats = client.get("/api/v1/queue/stats").json()
    assert stats["outbox"]["pending"] == 1

    runs = client.get(f"/api/v1/runs?job_id={job_id}").json()["runs"]
    assert runs == []


def test_job_revision_and_item_feed(app_and_client, monkeypatch):
    app, client = app_and_client
    csrf = login(client)
    source_id = create_source(client, csrf)
    job_id = create_job(client, csrf, source_id)

    import wraith_worker.executor as executor

    monkeypatch.setattr(
        executor,
        "run_site",
        lambda site, egress=None: Result([Doc("X item", "https://e/1")]),
    )
    # Execute synchronously via the internal worker function (used by Go later).
    with app.state.session_factory() as session:
        run = executor.execute_job(session, job_id, idempotency_key="job-test-1")
        assert run.status in ("success", "partial")
        assert run.items_selected == 1
    runs = client.get(f"/api/v1/runs?job_id={job_id}").json()["runs"]
    assert len(runs) == 1 and runs[0]["items_found"] == 1
    assert runs[0]["selected_items_count"] == 1
    run_detail = client.get(f"/api/v1/runs/{runs[0]['id']}").json()["run"]
    assert run_detail["selected_items"][0]["title"] == "X item"
    job_detail = client.get(f"/api/v1/jobs/{job_id}").json()["job"]
    assert job_detail["latest_results"][0]["title"] == "X item"
    export = client.get(f"/api/v1/runs/{runs[0]['id']}/results/export?format=json")
    assert export.status_code == 200 and export.json()["items"][0]["title"] == "X item"
    items = client.get(f"/api/v1/items?job_id={job_id}").json()["items"]
    assert items[0]["title"] == "X item"
    # Same idempotency key returns the existing run rather than creating another.
    with app.state.session_factory() as session:
        again = executor.execute_job(session, job_id, idempotency_key=run.idempotency_key)
        assert again.id == run.id
        runs_after = client.get(f"/api/v1/runs?job_id={job_id}").json()["runs"]
        assert len(runs_after) == 1
    # Manual/reprocessing reruns evaluate already-stored items even when nothing new is saved.
    with app.state.session_factory() as session:
        rerun = executor.execute_job(session, job_id, idempotency_key="job-test-reprocess", reprocess_existing=True)
        assert rerun.items_found == 1 and rerun.items_new == 0 and rerun.items_selected == 1
        assert rerun.selected_items[0]["title"] == "X item"
    # Scheduled/incremental semantics remain unchanged.
    with app.state.session_factory() as session:
        incremental = executor.execute_job(session, job_id, idempotency_key="job-test-incremental")
        assert incremental.items_found == 1 and incremental.items_new == 0 and incremental.items_selected == 0
    timeline = client.get(f"/api/v1/jobs/{job_id}/timeline?days=7").json()
    assert timeline["totals"]["results"] == 2
    assert timeline["totals"]["results_new"] == 1
    assert timeline["totals"]["results_existing"] == 1
    today = next(point for point in timeline["points"] if point["results"] > 0)
    assert today["results"] == 2 and today["results_new"] == 1 and today["results_existing"] == 1

    updated = client.patch(
        f"/api/v1/jobs/{job_id}",
        json={"workflow": WORKFLOW.replace("max_items: 10", "max_items: 5")},
        headers={"X-CSRF-Token": csrf},
    )
    assert updated.status_code == 200
    detail = client.get(f"/api/v1/jobs/{job_id}").json()["job"]
    assert [rev["revision"] for rev in detail["revisions"]] == [2, 1]


def test_delivery_log_endpoint(app_and_client):
    _, client = app_and_client
    login(client)
    response = client.get("/api/v1/deliveries?limit=10")
    assert response.status_code == 200
    assert response.json()["deliveries"] == []


def test_grouped_items_by_source_and_job(app_and_client, monkeypatch):
    app, client = app_and_client
    csrf = login(client)
    source_id = create_source(client, csrf)
    job_id = create_job(client, csrf, source_id)

    import wraith_worker.executor as executor

    monkeypatch.setattr(
        executor,
        "run_site",
        lambda site, egress=None: Result([Doc("Grouped item", "https://e/grouped")]),
    )
    with app.state.session_factory() as session:
        run = executor.execute_job(session, job_id)
        assert run.status in ("success", "partial")

    response = client.get(f"/api/v1/items/grouped?job_id={job_id}")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] >= 1
    job_group = next(group for group in body["groups"] if group["job"] and group["job"]["id"] == job_id)
    assert job_group["count"] == len(job_group["items"])
    assert job_group["items"][0]["title"] == "Grouped item"
    assert job_group["items"][0]["source_name"] == "Test"
    assert job_group["sources"] == [{"id": source_id, "name": "Test", "count": 1}]
    assert job_group["latest_fetched_at"]

    detail = client.get(f"/api/v1/jobs/{job_id}/results")
    assert detail.status_code == 200, detail.text
    detail_body = detail.json()
    assert detail_body["total"] == 1
    assert detail_body["items"][0]["title"] == "Grouped item"
    assert detail_body["sources"][0]["id"] == source_id
    assert detail_body["job"]["id"] == job_id
    filtered = client.get(f"/api/v1/jobs/{job_id}/results?q=nomatch")
    assert filtered.json()["total"] == 0 and filtered.json()["items"] == []

    timeline = client.get(f"/api/v1/jobs/{job_id}/timeline?days=7")
    assert timeline.status_code == 200, timeline.text
    timeline_body = timeline.json()
    assert len(timeline_body["points"]) == 7
    assert timeline_body["totals"]["runs"] == 1
    assert timeline_body["totals"]["found"] == 1
    assert sum(point["runs"] for point in timeline_body["points"]) == 1

    assert client.get("/api/v1/items/grouped?job_id=99999").json()["groups"] == []


def test_items_and_runs_export_csv_and_json(app_and_client, monkeypatch):
    app, client = app_and_client
    csrf = login(client)
    source_id = create_source(client, csrf)
    job_id = create_job(client, csrf, source_id)

    import wraith_worker.executor as executor

    monkeypatch.setattr(
        executor,
        "run_site",
        lambda site, egress=None: Result([Doc("Export item", "https://e/export")]),
    )
    with app.state.session_factory() as session:
        executor.execute_job(session, job_id)

    csv_items = client.get(f"/api/v1/items/export?format=csv&job_id={job_id}")
    assert csv_items.status_code == 200
    assert "text/csv" in csv_items.headers["content-type"]
    assert "attachment" in csv_items.headers["content-disposition"]
    assert "Export item" in csv_items.text

    json_items = client.get(f"/api/v1/items/export?format=json&source_id={source_id}")
    assert json_items.status_code == 200
    body = json_items.json()
    assert body["count"] == len(body["items"]) >= 1
    assert body["items"][0]["title"] == "Export item"
    assert body["items"][0]["source_name"] == "Test"

    csv_runs = client.get(f"/api/v1/runs/export?format=csv&job_id={job_id}")
    assert csv_runs.status_code == 200
    assert "text/csv" in csv_runs.headers["content-type"]
    assert "partial" in csv_runs.text or "success" in csv_runs.text

    json_runs = client.get(f"/api/v1/runs/export?format=json&job_id={job_id}")
    assert json_runs.status_code == 200
    assert json_runs.json()["count"] >= 1

    bad = client.get("/api/v1/items/export?format=xml")
    assert bad.status_code == 400


def test_probe_inspect_pages_and_recipe_jsonld_validation(app_and_client, monkeypatch):
    _, client = app_and_client
    csrf = login(client)
    # Recipe validation exposes normalized JSON-LD and pagination settings.
    recipe = {
        "steps": [{"action": "goto", "url": "/"}],
        "extract": {
            "item": "article",
            "fields": {"title": "h2"},
            "jsonld": {"posted_date": "datePosted"},
            "paginate": {"next": "a.next", "max_pages": 999, "wait_ms": 100},
        },
    }
    validated = client.post("/api/v1/recipes/validate", json={"recipe": recipe})
    assert validated.status_code == 200, validated.text
    body = validated.json()
    assert body["ok"] is True
    assert body["recipe"]["extract"]["jsonld"] == {"posted_date": "datePosted"}
    assert body["recipe"]["extract"]["paginate"]["max_pages"] == 20

    import wraith_worker.engine as engine
    from wraith_worker.errors import RunResult
    from wraith_worker.extract import ScrapedDocument

    seen = {}

    def fake_run_site(site, egress=None):
        seen["site"] = site
        return RunResult(
            items=[ScrapedDocument(source="Probe", url="https://example.com/1", title="Raw title", text="Raw body", metadata={"fields": {"salary": "€ 4000"}})],
            route="tor",
            warnings=["sample warning"],
        )

    monkeypatch.setattr(engine, "run_site", fake_run_site)
    probe = client.post("/api/v1/recipes/probe", json={"url": "https://example.com/list", "recipe": json.dumps(recipe), "engine": "http"})
    assert probe.status_code == 200, probe.text
    probed = probe.json()
    assert probed["count"] == 1 and probed["route"] == "tor"
    assert probed["items"][0]["title"] == "Raw title"
    assert probed["items"][0]["fields"]["salary"] == "€ 4000"
    assert probed["warnings"] == ["sample warning"]
    assert seen["site"]["base_url"] == "https://example.com/list"

    import wraith_worker.pages as pages

    monkeypatch.setattr(
        pages,
        "fetch_page",
        lambda url, include_html=False, max_chars=8000, egress=None: {
            "final_url": url,
            "html": '<div class="job"><h2>Title</h2><p>Body</p></div>',
            "route": "tor",
        },
    )
    inspected = client.post("/api/v1/pages/inspect", json={"url": "https://example.com/list", "selector": "div.job"})
    assert inspected.status_code == 200, inspected.text
    detail = inspected.json()
    assert detail["count"] == 1
    assert detail["elements"][0]["tag"] == "div"
    assert "Title" in detail["elements"][0]["text"]
    assert detail["route"] == "tor"

    def broken_fetch(*args, **kwargs):
        raise ValueError("The page could not be reached anonymously right now. Try again in a moment.")

    monkeypatch.setattr(pages, "fetch_page", broken_fetch)
    failed = client.post("/api/v1/pages/fetch", json={"url": "https://example.com/list"})
    assert failed.status_code == 400
    assert failed.json()["detail"]["error_type"] == "unreachable"


def test_source_egress_check_run_retry_and_cancel(app_and_client, monkeypatch):
    app, client = app_and_client
    csrf = login(client)
    source = client.post(
        "/api/v1/sources",
        json={"name": "Direct", "base_url": "https://example.com", "recipe": RECIPE, "egress_mode": "direct"},
        headers={"X-CSRF-Token": csrf},
    )
    assert source.status_code == 201
    source_id = source.json()["source"]["id"]
    checked = client.post(f"/api/v1/sources/{source_id}/egress/check")
    assert checked.status_code == 200
    assert checked.json()["ok"] is True
    assert checked.json()["route_kind"] == "direct"

    from wraith_core.models import Run
    from wraith_core.models import utcnow

    job_id = create_job(client, csrf, source_id)
    with app.state.session_factory() as session:
        running = Run(kind="job", job_id=job_id, status="running", started_at=utcnow())
        session.add(running)
        session.commit()
        run_id = running.id
    retried = client.post(f"/api/v1/runs/{run_id}/retry", headers={"X-CSRF-Token": csrf})
    assert retried.status_code == 202
    assert retried.json()["status"] == "queued"
    cancelled = client.post(f"/api/v1/runs/{run_id}/cancel", headers={"X-CSRF-Token": csrf})
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["run"]["status"] == "cancelled"
    again = client.post(f"/api/v1/runs/{run_id}/cancel", headers={"X-CSRF-Token": csrf})
    assert again.status_code == 409


def test_sample_preview_uses_full_content_and_warns_on_sample_limit(app_and_client, monkeypatch):
    app, client = app_and_client
    csrf = login(client)
    source_id = create_source(client, csrf)
    import wraith_worker.executor as executor

    long_content = ("x" * 2500) + "needle-in-content"
    monkeypatch.setattr(
        executor,
        "run_site",
        lambda site, egress=None: Result([Doc("Long item", "https://e/long", text=long_content)]),
    )
    refreshed = client.post(f"/api/v1/sources/{source_id}/sample/refresh", headers={"X-CSRF-Token": csrf})
    assert refreshed.status_code == 200
    with app.state.session_factory() as session:
        from wraith_core.models import SampleSnapshot

        snapshot = session.query(SampleSnapshot).order_by(SampleSnapshot.id.desc()).first()
        assert len(snapshot.items[0]["content"]) == len(long_content)

    workflow = """
version: 1
steps:
  - id: keep
    type: filter
    when: "{{ 'needle-in-content' in (item.content | default('')) }}"
"""
    preview = client.post("/api/v1/workflows/preview", json={"workflow": workflow, "source_ids": [source_id]})
    assert preview.status_code == 200, preview.text
    assert preview.json()["count"] == 1

    # A sample_limit smaller than the snapshot count is surfaced as a warning.
    limited = client.post(
        "/api/v1/workflows/preview",
        json={"workflow": workflow, "source_ids": [source_id], "sample_limit": 1},
    )
    assert limited.status_code == 200
    assert limited.json()["sample_freshness"][str(source_id)]["truncated"] is False
    # Add a second item to the snapshot directly, then verify truncation metadata and warning.
    with app.state.session_factory() as session:
        from wraith_core.models import SampleSnapshot

        snapshot = session.query(SampleSnapshot).order_by(SampleSnapshot.id.desc()).first()
        snapshot.items = [*snapshot.items, {**snapshot.items[0], "url": "https://e/long-2"}]
        session.commit()
    limited2 = client.post(
        "/api/v1/workflows/preview",
        json={"workflow": workflow, "source_ids": [source_id], "sample_limit": 1},
    )
    body = limited2.json()
    assert body["sample_freshness"][str(source_id)]["truncated"] is True
    assert any("Preview used the first 1 of 2 sampled items" in warning for warning in body["warnings"])


def test_legacy_truncated_sample_is_hydrated_from_stored_item(app_and_client):
    app, client = app_and_client
    csrf = login(client)
    source_id = create_source(client, csrf)
    workflow = """
version: 1
steps:
  - id: keep
    type: filter
    when: "{{ 'late-keyword' in (item.content | default('')) }}"
"""
    with app.state.session_factory() as session:
        from wraith_core.models import ItemModel, SampleSnapshot

        full = ("a" * 2500) + " late-keyword"
        session.add(ItemModel(source_id=source_id, url="https://e/legacy", title="Legacy", content=full, fields={}, metadata_json={}))
        session.add(
            SampleSnapshot(
                source_id=source_id,
                url="https://example.com",
                items=[{"title": "Legacy", "url": "https://e/legacy", "content": full[:2000], "fields": {}}],
            )
        )
        session.commit()
    preview = client.post("/api/v1/workflows/preview", json={"workflow": workflow, "source_ids": [source_id]})
    assert preview.status_code == 200, preview.text
    assert preview.json()["count"] == 1


def test_list_items_job_filter_matches_job_run_not_source_runs(app_and_client, monkeypatch):
    app, client = app_and_client
    csrf = login(client)
    source_id = create_source(client, csrf)
    job_id = create_job(client, csrf, source_id)
    import wraith_worker.executor as executor

    calls = []

    def fake_run_site(site, egress=None):
        calls.append(site)
        if len(calls) == 1:
            return Result([Doc("Source-only item", "https://e/source-only")])
        return Result([Doc("Job-run item", "https://e/job-run")])

    monkeypatch.setattr(executor, "run_site", fake_run_site)
    with app.state.session_factory() as session:
        source_run = executor.execute_source(session, source_id)
        assert source_run.status == "success"
        job_run = executor.execute_job(session, job_id)
        assert job_run.status in ("success", "partial")
    job_items = client.get(f"/api/v1/items?job_id={job_id}").json()["items"]
    assert [item["title"] for item in job_items] == ["Job-run item"]
    source_items = client.get(f"/api/v1/items?source_id={source_id}").json()["items"]
    assert {item["title"] for item in source_items} == {"Source-only item", "Job-run item"}
    grouped = client.get(f"/api/v1/items/grouped?job_id={job_id}").json()
    assert grouped["total"] == 1
    assert grouped["groups"][0]["job"]["id"] == job_id
    assert grouped["groups"][0]["items"][0]["title"] == "Job-run item"


def test_sample_refresh_returns_up_to_50_items(app_and_client, monkeypatch):
    app, client = app_and_client
    csrf = login(client)
    source_id = create_source(client, csrf)
    import wraith_worker.executor as executor

    docs = [Doc(f"Country {index}", f"https://e/{index}") for index in range(55)]
    monkeypatch.setattr(executor, "run_site", lambda site, egress=None: Result(docs))
    refreshed = client.post(f"/api/v1/sources/{source_id}/sample/refresh", headers={"X-CSRF-Token": csrf})
    assert refreshed.status_code == 200, refreshed.text
    body = refreshed.json()
    assert body["count"] == 50
    assert len(body["items"]) == 50
    detail = client.get(f"/api/v1/sources/{source_id}").json()
    assert detail["sample"]["count"] == 50
    assert len(detail["sample"]["items"]) == 50


def test_source_run_and_client_idempotency_key_for_job_runs(app_and_client):
    from wraith_core.models import OutboxEvent, Run

    app, client = app_and_client
    csrf = login(client)
    source_id = create_source(client, csrf)
    source_run = client.post(f"/api/v1/sources/{source_id}/run", headers={"X-CSRF-Token": csrf})
    assert source_run.status_code == 202, source_run.text
    assert source_run.json()["status"] == "queued"

    job_id = create_job(client, csrf, source_id)
    queued = client.post(
        f"/api/v1/jobs/{job_id}/run",
        json={"idempotency_key": "mcp:test-request-1", "reprocess_existing": False},
        headers={"X-CSRF-Token": csrf},
    )
    assert queued.status_code == 202, queued.text
    assert queued.json()["idempotency_key"] == "mcp:test-request-1"
    with app.state.session_factory() as session:
        event = session.query(OutboxEvent).order_by(OutboxEvent.id.desc()).first()
        assert event.topic == "run.job"
        assert event.payload["idempotency_key"] == "mcp:test-request-1"
        assert event.payload["reprocess_existing"] is False
        run = Run(kind="job", job_id=job_id, status="running", idempotency_key="mcp:test-request-1")
        session.add(run)
        session.commit()
        run_id = run.id
    filtered = client.get(f"/api/v1/runs?job_id={job_id}&idempotency_key=mcp:test-request-1")
    assert filtered.status_code == 200
    assert [item["id"] for item in filtered.json()["runs"]] == [run_id]
    assert filtered.json()["runs"][0]["idempotency_key"] == "mcp:test-request-1"
    invalid = client.post(
        f"/api/v1/jobs/{job_id}/run",
        json={"idempotency_key": "bad key with spaces"},
        headers={"X-CSRF-Token": csrf},
    )
    assert invalid.status_code == 400


def test_run_errors_and_warnings_are_sanitized_in_api_responses(app_and_client):
    from wraith_core.models import Run

    app, client = app_and_client
    csrf = login(client)
    source_id = create_source(client, csrf)
    with app.state.session_factory() as session:
        run = Run(
            kind="source",
            source_id=source_id,
            status="error",
            error="ProxyError: SOCKS5 user:secret@proxy.internal:9050 failed",
            warnings=[
                "EgressError: All egress attempts failed for https://example.com/",
                "Upstream step returned HTTP 503 while fetching the page.",
            ],
        )
        session.add(run)
        session.commit()
        run_id = run.id
    detail = client.get(f"/api/v1/runs/{run_id}")
    assert detail.status_code == 200
    body = detail.json()["run"]
    text = json.dumps({"error": body["error"], "warnings": body["warnings"]}).lower()
    assert "proxy" not in text and "socks" not in text and "egress" not in text and "secret" not in text
    assert body["error"].startswith("The operation could not be completed")
    assert len(body["warnings"]) == 2 and "503" in body["warnings"][1]
    listed = client.get(f"/api/v1/runs?source_id={source_id}").json()["runs"]
    assert listed[0]["error"] == body["error"]
    exported = client.get("/api/v1/runs/export?format=json").json()
    assert "ProxyError" not in json.dumps(exported)


def test_worker_persists_sanitized_run_error(app_and_client, monkeypatch):
    import wraith_worker.executor as executor

    app, client = app_and_client
    csrf = login(client)
    source_id = create_source(client, csrf)

    def fail_run(site, egress=None):
        raise RuntimeError("ProxyError: SOCKS5 user:secret@proxy.internal:9050 failed")

    monkeypatch.setattr(executor, "run_site", fail_run)
    with app.state.session_factory() as session:
        run = executor.execute_source(session, source_id)
        assert run.status == "error"
        assert run.error == "The source could not be completed. Check the source and try again."
        assert "proxy" not in run.error.lower() and "secret" not in run.error.lower()
