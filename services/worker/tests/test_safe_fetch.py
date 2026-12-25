import socket
from types import SimpleNamespace

import pytest

from wraith_core.security import UnsafeTargetError, validate_target_url
from wraith_worker.safe_fetch import browser_url_allowed, safe_get


def _fake_addrinfo(ip):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 80))]


def test_validate_target_url_check_dns_blocks_private_resolution(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **kwargs: _fake_addrinfo("127.0.0.1"))
    with pytest.raises(UnsafeTargetError, match="private or reserved"):
        validate_target_url("https://public.example/", check_dns=True)
    # Default behavior (no local DNS lookup) remains off for remote-DNS egress modes.
    assert validate_target_url("https://public.example/") == "https://public.example/"


def test_validate_target_url_check_dns_allows_public_resolution(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **kwargs: _fake_addrinfo("93.184.216.34"))
    assert validate_target_url("https://public.example/", check_dns=True) == "https://public.example/"


class _Response:
    def __init__(self, status_code=200, location=None, url=""):
        self.status_code = status_code
        self.headers = {"location": location} if location else {}
        self.url = url
        self.text = "ok"
        self.content = b"ok"
        self.closed = False

    def close(self):
        self.closed = True


class _Egress:
    def __init__(self, responses, mode="tor"):
        self.responses = list(responses)
        self.config = SimpleNamespace(mode=mode, max_redirects=5)
        self.calls = []

    def request(self, method, url, allow_redirects=True, **kwargs):
        self.calls.append((method, url, allow_redirects))
        response = self.responses.pop(0)
        response.url = response.url or url
        return response


def test_safe_get_rejects_redirect_to_private_address_before_following():
    egress = _Egress([_Response(302, location="http://127.0.0.1:8000/admin")])
    with pytest.raises(UnsafeTargetError, match="not allowed"):
        safe_get(egress, "https://public.example/start")
    assert egress.calls == [("GET", "https://public.example/start", False)]


def test_safe_get_follows_valid_redirects_one_hop_at_a_time():
    egress = _Egress([
        _Response(301, location="/next"),
        _Response(200),
    ])
    response = safe_get(egress, "https://public.example/start")
    assert response.status_code == 200
    assert response.url == "https://public.example/next"
    assert [call[1] for call in egress.calls] == [
        "https://public.example/start",
        "https://public.example/next",
    ]


def test_browser_url_guard_blocks_private_direct_resolution(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **kwargs: _fake_addrinfo("10.0.0.5"))
    egress = SimpleNamespace(config=SimpleNamespace(mode="direct"))
    with pytest.raises(UnsafeTargetError):
        browser_url_allowed("https://internal.example/", egress)
    browser_url_allowed("data:image/png;base64,abc", egress)
