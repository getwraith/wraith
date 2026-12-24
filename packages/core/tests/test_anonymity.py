"""Tests for the anonymity/egress layer (no network required)."""

import time

import pytest

from anonymity.config import EgressConfig, ProxyPoolConfig, TorConfig
from anonymity.egress import EgressClient, EgressError, Route
from anonymity.proxy_pool import (
    Proxy,
    ProxyPool,
    compute_health_score,
    normalize_tags,
    parse_proxy_line,
    parse_proxy_list,
    redact_proxy_url,
)
from anonymity.tor import isolated_socks_url
from anonymity.useragents import (
    USER_AGENTS,
    random_headers,
    scrub_headers,
)


class FakeTor:
    def __init__(self, available=True):
        self.available = available
        self.renews = 0
        self.seconds_since_renew = 100.0

    @property
    def proxies(self):
        return {"http": "socks5h://tor:9050", "https": "socks5h://tor:9050"}

    def is_available(self, force=False, ttl=30.0):
        return self.available

    def renew_circuit(self):
        self.renews += 1
        return True

    def status(self):
        return {"available": self.available}


class FakePool:
    def __init__(self, proxies=None):
        self.config = ProxyPoolConfig(enabled=True)
        self.proxies = proxies if proxies is not None else [
            Proxy("http://1.1.1.1:8080", "http", latency=0.2)
        ]
        self.successes = 0
        self.failures = 0
        self.ensure_calls = 0

    def ensure_ready(self, background=True):
        self.ensure_calls += 1

    def get(self):
        return self.proxies[0] if self.proxies else None

    def report_success(self, proxy, latency):
        self.successes += 1

    def report_failure(self, proxy):
        self.failures += 1

    def stats(self):
        return {"total": len(self.proxies)}


class FakeResponse:
    def __init__(self, status_code=200, text="ok", payload=None):
        self.status_code = status_code
        self.text = text
        self.content = text.encode()
        self.headers = {"content-type": "text/html"}
        self._payload = payload or {"ip": "9.9.9.9"}

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests

            raise requests.HTTPError(f"status {self.status_code}")


def make_client(mode="tor", tor=None, pool=None, **overrides):
    config = EgressConfig(
        mode=mode,
        tor=TorConfig(enabled=tor is not None),
        proxies=ProxyPoolConfig(enabled=pool is not None),
        min_delay=0.0,
        max_delay=0.0,
        retries=2,
        **overrides,
    )
    return EgressClient(config, tor=tor, pool=pool)


class TestHeaders:
    def test_user_agent_pool_is_rotated(self):
        agents = {random_headers()["User-Agent"] for _ in range(40)}
        assert len(agents) > 1
        assert agents.issubset(set(USER_AGENTS))

    def test_scrub_removes_leaky_and_cookie_headers(self):
        headers = {
            "User-Agent": "ua",
            "Cookie": "session=abc",
            "Authorization": "Bearer secret",
            "Proxy-Authorization": "Basic secret",
            "X-Forwarded-For": "203.0.113.5",
            "X-Real-IP": "203.0.113.5",
            "Forwarded": "for=203.0.113.5",
            "Via": "1.1 proxy",
            "Accept": "text/html",
        }
        cleaned = scrub_headers(headers)
        assert cleaned == {"User-Agent": "ua", "Accept": "text/html"}

    def test_built_headers_are_clean(self):
        client = make_client(mode="direct")
        headers = client._build_headers(
            {"Cookie": "x", "X-Forwarded-For": "1.2.3.4", "Referer": "https://a"}
        )
        assert "Cookie" not in headers
        assert "X-Forwarded-For" not in headers
        assert headers["Referer"] == "https://a"
        assert headers["User-Agent"] in USER_AGENTS


class TestConfig:
    def test_invalid_mode_rejected(self):
        with pytest.raises(ValueError):
            EgressConfig(mode="sneaky")

    def test_from_dict(self):
        cfg = EgressConfig.from_dict(
            {
                "mode": "hybrid",
                "timeout": 10,
                "tor": {"socks_url": "socks5h://tor:9050", "rotate_every": 5},
                "proxies": {"enabled": False, "sources": ["https://x/list.txt"]},
            }
        )
        assert cfg.mode == "hybrid"
        assert cfg.tor.socks_url == "socks5h://tor:9050"
        assert cfg.tor.rotate_every == 5
        assert cfg.proxies.enabled is False
        assert cfg.proxies.sources == ["https://x/list.txt"]

    def test_from_env(self, monkeypatch):
        monkeypatch.setenv("EGRESS_MODE", "proxies")
        monkeypatch.setenv("TOR_SOCKS", "socks5h://127.0.0.1:19050")
        monkeypatch.setenv("TOR_CONTROL", "127.0.0.1:19051")
        monkeypatch.setenv("PROXY_POOL_ENABLED", "false")
        monkeypatch.setenv("EGRESS_ALLOW_DIRECT_FALLBACK", "true")
        cfg = EgressConfig.from_env()
        assert cfg.mode == "proxies"
        assert cfg.tor.socks_url == "socks5h://127.0.0.1:19050"
        assert cfg.tor.control_port == 19051
        assert cfg.proxies.enabled is False
        assert cfg.allow_direct_fallback is True

    def test_yaml_inherits_container_env(self, monkeypatch):
        monkeypatch.setenv("TOR_SOCKS", "socks5h://tor:9050")
        monkeypatch.setenv("TOR_CONTROL", "tor:9051")
        monkeypatch.setenv("PROXY_CACHE", "/app/data/state/proxies.db")
        cfg = EgressConfig.from_dict({"mode": "tor"})
        assert cfg.tor.socks_url == "socks5h://tor:9050"
        assert cfg.tor.control_host == "tor"
        assert cfg.tor.control_port == 9051
        assert cfg.proxies.cache_path == "/app/data/state/proxies.db"

    def test_safety_env_wins_over_yaml(self, monkeypatch):
        monkeypatch.setenv("PROXY_POOL_ENABLED", "false")
        monkeypatch.setenv("EGRESS_ALLOW_DIRECT_FALLBACK", "false")
        cfg = EgressConfig.from_dict(
            {
                "proxies": {"enabled": True},
                "allow_direct_fallback": True,
            }
        )
        assert cfg.proxies.enabled is False
        assert cfg.allow_direct_fallback is False

    def test_tor_control_host_parsing(self):
        cfg = TorConfig.from_dict({"control": "tor:9051"})
        assert cfg.control_host == "tor"
        assert cfg.control_port == 9051


class TestProxyParsing:
    def test_parse_lines(self):
        assert parse_proxy_line("1.2.3.4:8080") == "http://1.2.3.4:8080"
        assert parse_proxy_line("socks5://5.6.7.8:1080") == "socks5h://5.6.7.8:1080"
        assert parse_proxy_line("https://9.9.9.9:443") == "https://9.9.9.9:443"
        assert (
            parse_proxy_line("socks5://user:pass@9.9.9.9:1080")
            == "socks5h://user:pass@9.9.9.9:1080"
        )
        assert parse_proxy_line("not a proxy") is None
        assert parse_proxy_line("1.2.3.4:99999") is None
        assert parse_proxy_line("# comment") is None

    def test_parse_list_dedupes(self, ):
        text = "1.2.3.4:8080\n1.2.3.4:8080\nuser:pass@5.6.7.8:3128\n\n"
        assert parse_proxy_list(text) == [
            "http://1.2.3.4:8080",
            "http://user:pass@5.6.7.8:3128",
        ]


class TestProxyPool:
    def make_pool(self, tmp_path, proxy_urls=None):
        config = ProxyPoolConfig(
            enabled=True,
            cache_path=str(tmp_path / "proxies.db"),
            sources=["https://example.com/http.txt"],
            max_pool=2,
            validation_workers=2,
            validation_timeout=1,
            refresh_interval=9999,
        )
        if proxy_urls is None:
            proxy_urls = [
                "1.1.1.1:8080",
                "2.2.2.2:3128",
                "socks5://3.3.3.3:1080",
            ]

        def fetcher(url, timeout):
            return "\n".join(proxy_urls)

        def validator(url, cfg):
            return 0.1 + (hash(url) % 10) / 100

        return ProxyPool(config, fetcher=fetcher, validator=validator)

    def test_refresh_keeps_fastest_and_protocols(self, tmp_path):
        pool = self.make_pool(tmp_path)
        result = pool.refresh()
        assert result["candidates"] == 3
        assert result["valid"] == 3
        assert result["pool"] == 2  # max_pool
        urls = [p.url for p in pool._all()]
        assert all(p.startswith(("http://", "socks5h://")) for p in urls)

    def test_rotation_and_failure_cooldown(self, tmp_path):
        pool = self.make_pool(tmp_path)
        pool.refresh()
        first = pool.get()
        assert first is not None
        pool.report_failure(first)
        second = pool.get()
        assert second is not None
        assert second.url != first.url
        # Failed proxy is in cooldown and will not be picked again immediately.
        picks = {pool.get().url for _ in range(10)}
        assert first.url not in picks

    def test_empty_pool_returns_none(self, tmp_path):
        pool = self.make_pool(tmp_path, proxy_urls=[])
        assert pool.refresh()["pool"] == 0
        assert pool.get() is None


class TestRouteSelection:
    def test_tor_mode_uses_tor(self):
        client = make_client(mode="tor", tor=FakeTor(True), pool=FakePool())
        route = client.select_route()
        assert route.kind == "tor"
        assert route.proxies["https"].startswith("socks5h://")

    def test_tor_mode_falls_back_to_proxy(self):
        client = make_client(mode="tor", tor=FakeTor(False), pool=FakePool(), allow_proxy_fallback=True)
        route = client.select_route()
        assert route.kind == "proxy"

    def test_tor_mode_fails_closed_without_fallback(self):
        client = make_client(
            mode="tor",
            tor=FakeTor(False),
            pool=None,
            allow_proxy_fallback=False,
            allow_direct_fallback=False,
        )
        with pytest.raises(EgressError):
            client.select_route()

    def test_direct_requires_explicit_mode(self):
        client = make_client(mode="direct")
        assert client.select_route().kind == "direct"

    def test_hybrid_uses_an_available_route(self):
        client = make_client(mode="hybrid", tor=FakeTor(True), pool=FakePool())
        kinds = {client.select_route().kind for _ in range(20)}
        assert kinds.issubset({"tor", "proxy"})
        assert kinds

    def test_proxies_mode_falls_back_to_tor(self):
        client = make_client(mode="proxies", tor=FakeTor(True), pool=FakePool([]))
        assert client.select_route().kind == "tor"


class TestTorControl:
    def test_renew_circuit_speaks_control_protocol(self):
        import socket
        import threading

        from anonymity.tor import TorController

        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", 0))
        listener.listen(2)
        port = listener.getsockname()[1]
        received = []

        def serve():
            # First connection: health probe (SOCKS port reachability).
            conn, _ = listener.accept()
            conn.close()
            # Second connection: control protocol.
            conn, _ = listener.accept()
            reader = conn.makefile("rb")
            received.append(reader.readline())
            conn.sendall(b"250 OK\r\n")
            received.append(reader.readline())
            conn.sendall(b"250 OK\r\n")
            conn.close()
            listener.close()

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()

        config = TorConfig(
            enabled=True,
            socks_url=f"socks5h://127.0.0.1:{port}",
            control_host="127.0.0.1",
            control_port=port,
            password=None,
            cookie_path=None,
            control_timeout=2.0,
        )
        controller = TorController(config)
        assert controller.renew_circuit() is True
        thread.join(timeout=2)
        assert received[0].startswith(b"AUTHENTICATE")
        assert received[1] == b"SIGNAL NEWNYM\r\n"

    def test_circuit_rotates_after_request_threshold(self, monkeypatch):
        tor = FakeTor(True)
        client = make_client(mode="tor", tor=tor, pool=FakePool())
        client.config.tor.rotate_every = 1
        monkeypatch.setattr(
            client, "_send", lambda *args, **kwargs: FakeResponse(200)
        )
        client.get("https://example.com/")
        assert tor.renews == 0
        client.get("https://example.com/")
        assert tor.renews == 1


class TestResponseLimits:
    class Stream:
        def __init__(self, chunks, declared=None):
            self._chunks = chunks
            self.headers = {"content-length": str(declared)} if declared else {}
            self.closed = False

        def iter_content(self, chunk_size=65536):
            yield from self._chunks

        def close(self):
            self.closed = True

    def test_body_limit_is_enforced(self):
        client = make_client(mode="direct", max_response_bytes=10)
        response = self.Stream([b"12345", b"67890", b"X"])
        with pytest.raises(EgressError):
            client._read_limited(response)
        assert response.closed

    def test_declared_length_rejected_before_read(self):
        client = make_client(mode="direct", max_response_bytes=10)
        response = self.Stream([], declared=99)
        with pytest.raises(EgressError):
            client._read_limited(response)

    def test_body_under_limit_is_kept(self):
        client = make_client(mode="direct", max_response_bytes=10)
        response = self.Stream([b"12345", b"67890"])
        client._read_limited(response)
        assert response._content == b"1234567890"


class TestRequestPath:
    def test_uses_selected_route_and_counts(self, monkeypatch):
        client = make_client(mode="tor", tor=FakeTor(True), pool=FakePool())
        calls = []

        def fake_send(method, url, route, headers, kwargs):
            calls.append((method, url, route.kind))
            return FakeResponse(200)

        monkeypatch.setattr(client, "_send", fake_send)
        response = client.get("https://example.com/")
        assert response.status_code == 200
        assert calls == [("GET", "https://example.com/", "tor")]
        assert client.status()["stats"]["by_route"]["tor"] == 1

    def test_retries_on_server_error_then_succeeds(self, monkeypatch):
        client = make_client(mode="tor", tor=FakeTor(True), pool=FakePool())
        responses = [FakeResponse(503), FakeResponse(200)]

        def fake_send(method, url, route, headers, kwargs):
            return responses.pop(0)

        monkeypatch.setattr(client, "_send", fake_send)
        response = client.get("https://example.com/", retries=2)
        assert response.status_code == 200
        assert responses == []

    def test_one_blocked_site_does_not_degrade_tor(self, monkeypatch):
        import requests

        client = make_client(mode="tor", tor=FakeTor(True), pool=FakePool())

        def fail(method, url, route, headers, kwargs):
            raise requests.ConnectTimeout("blocked")

        monkeypatch.setattr(client, "_send", fail)
        with pytest.raises(EgressError):
            client.get("https://blocked.example/", retries=2)
        assert client._tor_blocked_until == 0.0

    def test_two_blocked_hosts_keep_tor_usable(self, monkeypatch):
        import requests

        tor = FakeTor(True)
        client = make_client(mode="tor", tor=tor, pool=FakePool())

        def fail(method, url, route, headers, kwargs):
            raise requests.ConnectTimeout("blocked")

        monkeypatch.setattr(client, "_send", fail)
        with pytest.raises(EgressError):
            client.get("https://one.example/", retries=2)
        with pytest.raises(EgressError):
            client.get("https://two.example/", retries=2)
        assert client._tor_blocked_until == 0.0
        assert client.select_route().kind == "tor"
        assert tor.renews > 0

    def test_all_attempts_fail_raises(self, monkeypatch):
        import requests

        client = make_client(mode="tor", tor=FakeTor(True), pool=FakePool())

        def fake_send(method, url, route, headers, kwargs):
            raise requests.ConnectionError("blocked")

        monkeypatch.setattr(client, "_send", fake_send)
        with pytest.raises(EgressError):
            client.get("https://example.com/", retries=2)


class TestProxyHealthAndMetrics:
    def test_health_score_rewards_reliability_and_penalises_cooldown(self):
        good = compute_health_score(9, 1, latency_ms=150)
        poor = compute_health_score(1, 9, latency_ms=4000)
        assert good > poor
        cooling = compute_health_score(
            10, 0, latency_ms=100, cooldown_until=time.time() + 60
        )
        assert cooling <= 10

    def test_tags_are_normalised_and_proxy_urls_redacted(self):
        assert normalize_tags([" EU ", "residential", "eu", ""]) == ["eu", "residential"]
        assert redact_proxy_url("socks5h://user:secret@proxy.example.com:1080") == "socks5h://proxy.example.com:1080"

    def test_socks_isolation_is_deterministic_and_hides_scope_name(self):
        first = isolated_socks_url("socks5h://127.0.0.1:9050", "source:7")
        second = isolated_socks_url("socks5h://127.0.0.1:9050", "source:7")
        other = isolated_socks_url("socks5h://127.0.0.1:9050", "job:2:source:7")
        assert first == second
        assert first != other
        assert first.startswith("socks5h://wraith-") and first.endswith("@127.0.0.1:9050")
        assert "source" not in first

    def test_egress_metrics_count_blocks_and_challenges(self, monkeypatch):
        client = make_client(mode="tor", tor=FakeTor(True), pool=FakePool())
        monkeypatch.setattr(
            client,
            "_send",
            lambda *args, **kwargs: FakeResponse(403, text="Just a moment..."),
        )
        response = client.get("https://protected.example/", retries=1)
        assert response.status_code == 403
        metrics = client.metrics()
        assert metrics["requests"] == 1
        assert metrics["blocked"] == 1
        assert metrics["challenges"] == 1
        assert metrics["block_rate"] == 1.0
        assert metrics["challenge_rate"] == 1.0
        assert metrics["blocked_by_route"]["tor"] == 1
        client.record_external_response("proxy", 429, "Too many requests")
        metrics = client.metrics()
        assert metrics["requests"] == 2 and metrics["blocked"] == 2
        assert metrics["block_rate"] == 1.0
