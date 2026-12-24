import json

import pytest
from fastapi.testclient import TestClient

from anonymity.egress import EgressError
from wraith_core.auth import AdminConfig, hash_password
from wraith_core.models import ProxyEndpoint
from wraith_api.main import create_app
from wraith_worker.egress_resolver import resolve_egress_mode


@pytest.fixture()
def app_and_client(monkeypatch, tmp_path):
    admin = AdminConfig(
        username="admin",
        password_hash=hash_password("testpassword"),
        secret="sekret",
        session_hours=1,
    )
    app = create_app(f"sqlite:///{tmp_path / 'egress.db'}", admin=admin, create_tables=True)
    app.state.internal_token = "internal-secret"
    with TestClient(app) as client:
        yield app, client


def login(client):
    response = client.post(
        "/api/v1/auth/login", json={"username": "admin", "password": "testpassword"}
    )
    assert response.status_code == 200
    return response.json()["csrf"]


def make_proxies(session):
    session.add_all(
        [
            ProxyEndpoint(
                name="EU residential 1",
                protocol="http",
                host="10.0.0.1",
                port=8080,
                enabled=True,
                provider="Vetted Provider",
                tags="eu,residential",
                country="DE",
                asn="AS3320 Deutsche Telekom",
                last_status="unknown",
            ),
            ProxyEndpoint(
                name="US datacenter 1",
                protocol="socks5",
                host="10.0.0.2",
                port=1080,
                enabled=True,
                provider="Other Provider",
                tags="us,datacenter",
                country="US",
                asn="AS64500 Example Hosting",
                last_status="unknown",
            ),
        ]
    )
    session.commit()


def test_proxy_selector_sticky_routes_health_and_tor_isolation(app_and_client):
    app, _ = app_and_client
    with app.state.session_factory() as session:
        make_proxies(session)

    with app.state.session_factory() as session:
        selected = resolve_egress_mode(session, "proxies", proxy_selector="eu")
        assert [proxy.name for proxy in selected.pool.proxies] == ["EU residential 1"]
        route = selected.select_route()
        assert route.kind == "proxy"
        assert route.label == "proxy:EU residential 1"
        assert "10.0.0.1" in route.proxies["https"]

        with pytest.raises(EgressError, match="match proxy selector"):
            resolve_egress_mode(session, "proxies", proxy_selector="missing")

        sticky = resolve_egress_mode(session, "proxies", sticky=True)
        assert len(sticky.pool.proxies) == 2
        first = sticky.select_route()
        second = sticky.select_route()
        assert first.proxies == second.proxies
        proxy = sticky.pool.proxies[0]
        sticky.pool.report_failure(proxy)

    with app.state.session_factory() as session:
        row = session.query(ProxyEndpoint).filter_by(name=proxy.name).one()
        assert row.failure_count == 1
        assert row.consecutive_failures == 1
        assert row.cooldown_until is not None
        assert row.last_status == "error"

    with app.state.session_factory() as session:
        sticky = resolve_egress_mode(session, "proxies")
        proxy = next(p for p in sticky.pool.proxies if p.name == proxy.name)
        sticky.pool.report_success(proxy, 0.25)
    with app.state.session_factory() as session:
        row = session.query(ProxyEndpoint).filter_by(name=proxy.name).one()
        assert row.success_count == 1
        assert row.consecutive_failures == 0
        assert row.cooldown_until is None
        assert row.last_status == "ok"
        assert row.last_latency_ms == 250

        tor_a = resolve_egress_mode(session, "tor", isolation_scope="source:1")
        tor_b = resolve_egress_mode(session, "tor", isolation_scope="source:2")
        url_a = tor_a.config.tor.proxies["https"]
        url_b = tor_b.config.tor.proxies["https"]
        assert url_a != url_b
        assert url_a.startswith("socks5h://wraith-") and "@127.0.0.1:9050" in url_a


def test_sticky_job_reuses_one_proxy_and_records_egress_metrics(app_and_client, monkeypatch):
    app, client = app_and_client
    csrf = login(client)
    with app.state.session_factory() as session:
        make_proxies(session)

    recipe = json.dumps(
        {
            "steps": [{"action": "goto", "url": "/"}],
            "extract": {"item": "article", "fields": {"title": "h2"}},
        }
    )
    source_ids = []
    for name in ("Source A", "Source B"):
        response = client.post(
            "/api/v1/sources",
            json={
                "name": name,
                "base_url": "https://example.com",
                "recipe": recipe,
                "egress_mode": "proxies",
            },
            headers={"X-CSRF-Token": csrf},
        )
        assert response.status_code == 201, response.text
        source_ids.append(response.json()["source"]["id"])
    job_response = client.post(
        "/api/v1/jobs",
        json={
            "name": "Sticky proxy job",
            "source_ids": source_ids,
            "workflow": "version: 1\nsteps: []\n",
            "proxy_session": "sticky",
        },
        headers={"X-CSRF-Token": csrf},
    )
    assert job_response.status_code == 201, job_response.text
    job_id = job_response.json()["job"]["id"]

    import wraith_worker.executor as executor

    seen = []

    class FakeResult:
        items = []
        warnings = []
        route = "proxy"

    def fake_run_site(site, egress=None):
        route = egress.select_route()
        seen.append(route.proxies["https"])
        return FakeResult()

    monkeypatch.setattr(executor, "run_site", fake_run_site)
    with app.state.session_factory() as session:
        run = executor.execute_job(session, job_id)
        assert run.status == "success", run.error
        assert len(seen) == 2 and seen[0] == seen[1]
        metrics = run.egress_metrics or {}
        assert set(metrics.get("per_source", {})) == {str(source_ids[0]), str(source_ids[1])}
        assert "totals" in metrics
