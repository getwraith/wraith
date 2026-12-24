"""Central HTTP egress client.

Every scraper request goes through :class:`EgressClient`.  It selects a route
(Tor / rotating proxy / direct), rotates identity, strips leaky headers, drops
cookies and proxy environment variables, adds timing jitter and retries with a
new route on failure.

The client deliberately never reads proxy settings from the environment
(``trust_env = False``) so a stray ``HTTP_PROXY`` cannot silently bypass the
anonymity layer.
"""

import http.cookiejar
import logging
import os
import random
import tempfile
import threading
import time
from dataclasses import dataclass
from typing import Dict, Optional
from urllib.parse import urlparse

import requests

from .config import EgressConfig
from .proxy_pool import Proxy, ProxyPool
from .tor import TorController
from .useragents import random_headers, scrub_headers

logger = logging.getLogger(__name__)

RETRY_STATUSES = (403, 408, 425, 429, 500, 502, 503, 504)
BLOCK_STATUSES = (401, 403, 429, 503)
_CHALLENGE_MARKERS = (
    "just a moment...",
    "attention required! | cloudflare",
    "enable javascript and cookies to continue",
    "cf-chl-",
    "captcha-delivery.com",
    "px-captcha",
    "_incapsula_resource",
    "request unsuccessful. incapsula",
    "datadome",
    "perimeterx",
)


class EgressError(RuntimeError):
    """Raised when no route is available or every attempt failed."""


class _BlockAllCookies(http.cookiejar.DefaultCookiePolicy):
    """Reject every cookie so no cross-request identity can stick."""

    def set_ok(self, cookie, request):  # noqa: D401 - policy hook
        return False

    def return_ok(self, cookie, request):  # noqa: D401 - policy hook
        return False


@dataclass(frozen=True)
class Route:
    kind: str  # "tor" | "proxy" | "direct"
    proxies: Optional[Dict[str, str]]
    label: str


def _looks_like_challenge(status: int, text: str = "", headers=None) -> bool:
    headers = headers or {}
    mitigated = headers.get("cf-mitigated") if hasattr(headers, "get") else None
    if mitigated and "challenge" in str(mitigated).lower():
        return True
    try:
        header_values = " ".join(str(v) for v in headers.values()).lower()
    except Exception:
        header_values = ""
    if status in BLOCK_STATUSES and "cloudflare" in header_values:
        return True
    if status not in (200, 403, 429, 503):
        return False
    body = (text or "")[:30000].lower()
    return any(marker in body for marker in _CHALLENGE_MARKERS)


def _is_challenge_response(response: requests.Response) -> bool:
    return _looks_like_challenge(
        getattr(response, "status_code", 0),
        getattr(response, "text", "") or "",
        getattr(response, "headers", {}) or {},
    )


class EgressClient:
    def __init__(
        self,
        config: Optional[EgressConfig] = None,
        tor: Optional[TorController] = None,
        pool: Optional[ProxyPool] = None,
    ):
        self.config = config or EgressConfig.from_env()
        self.tor = tor or TorController(self.config.tor)
        self.pool = pool or ProxyPool(self.config.proxies)
        # Non-cryptographic choices (delay/UA) are intentional.
        self._rng = random.Random()  # nosec B311
        self._lock = threading.RLock()
        self._tor_requests = 0
        self._tor_failures = 0
        self._tor_blocked_until = 0.0
        # Hosts that failed through Tor recently. One blocked target must not
        # take Tor away from every other source in the same job.
        self._tor_failed_hosts: Dict[str, float] = {}
        self._current_proxy: Optional[Proxy] = None
        self._proxy_uses = 0
        self._last_route = "none"
        self._ca_bundle = self._build_ca_bundle()
        self._stats = {
            "requests": 0,
            "failures": 0,
            "by_route": {"tor": 0, "proxy": 0, "direct": 0},
            "tor_renews": 0,
            "blocked": 0,
            "challenges": 0,
            "blocked_by_route": {"tor": 0, "proxy": 0, "direct": 0},
            "challenges_by_route": {"tor": 0, "proxy": 0, "direct": 0},
            "status_counts": {},
        }

    # -- route selection ------------------------------------------------
    def _tor_ready(self) -> bool:
        if not self.config.tor.enabled:
            return False
        if time.monotonic() < self._tor_blocked_until:
            return False
        return self.tor.is_available()

    def _tor_route(self) -> Route:
        with self._lock:
            should_renew = (
                self._tor_requests >= self.config.tor.rotate_every
                or self.tor.seconds_since_renew >= self.config.tor.rotate_interval
            )
        if should_renew:
            # NEWNYM is rate limited by Tor; respect the configured minimum.
            if self.tor.seconds_since_renew >= self.config.tor.min_renew_interval:
                if self.tor.renew_circuit():
                    with self._lock:
                        self._stats["tor_renews"] += 1
            with self._lock:
                self._tor_requests = 0
        return Route("tor", self.config.tor.proxies, "tor")

    def _proxy_route(self) -> Optional[Route]:
        if not self.config.proxies.enabled:
            return None
        with self._lock:
            reuse = (
                self._current_proxy is not None
                and self._proxy_uses < max(1, self.config.proxies.rotate_every)
                and self._current_proxy.available
            )
            if reuse:
                self._proxy_uses += 1
                proxy = self._current_proxy
            else:
                self.pool.ensure_ready()
                proxy = self.pool.get()
                if proxy is None:
                    return None
                self._current_proxy = proxy
                self._proxy_uses = 1
        return Route("proxy", proxy.as_proxies(), f"proxy:{proxy.label}")

    def select_route(self) -> Route:
        """Pick a route according to the configured mode."""
        mode = self.config.mode
        if mode == "direct":
            return Route("direct", None, "direct")

        if mode == "proxies":
            route = self._proxy_route()
            if route:
                return route
            if self._tor_ready():
                return self._tor_route()
            if self.config.allow_direct_fallback:
                logger.warning("No proxy available; falling back to direct egress")
                return Route("direct", None, "direct")
            raise EgressError("Proxy pool is empty and direct fallback is disabled")

        if mode == "tor":
            if self._tor_ready():
                return self._tor_route()
            if self.config.allow_proxy_fallback:
                route = self._proxy_route()
                if route:
                    logger.warning("Tor unavailable; using rotating proxy fallback")
                    return route
            if self.config.allow_direct_fallback:
                logger.warning("Tor unavailable; falling back to direct egress")
                return Route("direct", None, "direct")
            raise EgressError("Tor is unavailable and fallbacks are disabled")

        # hybrid: alternate between Tor and proxies.
        candidates = []
        if self._tor_ready():
            candidates.append(self._tor_route)
        if self.config.proxies.enabled:
            candidates.append(self._proxy_route)
        self._rng.shuffle(candidates)
        for factory in candidates:
            route = factory()
            if route:
                return route
        if self.config.allow_direct_fallback:
            logger.warning("No anonymity route available; using direct egress")
            return Route("direct", None, "direct")
        raise EgressError("No anonymity route available and direct fallback is disabled")

    # -- request --------------------------------------------------------
    def _build_headers(self, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        headers = random_headers(
            accept_languages=self.config.accept_languages,
            user_agent=self.config.user_agent,
            rng=self._rng,
        )
        if extra:
            headers.update(extra)
        return scrub_headers(headers)

    def _sleep(self) -> None:
        low, high = self.config.min_delay, self.config.max_delay
        if high <= 0:
            return
        if low > high:
            low, high = high, low
        time.sleep(self._rng.uniform(low, high))

    def _send(
        self,
        method: str,
        url: str,
        route: Route,
        headers: Optional[Dict[str, str]],
        kwargs: Dict,
    ) -> requests.Response:
        session = requests.Session()
        session.trust_env = False
        session.cookies = http.cookiejar.CookieJar(policy=_BlockAllCookies())
        session.headers.clear()
        session.headers.update(self._build_headers(headers))

        request_kwargs = dict(kwargs)
        request_kwargs.setdefault("timeout", self.config.timeout)
        request_kwargs.setdefault("allow_redirects", True)
        request_kwargs.setdefault("stream", True)
        session.max_redirects = max(0, self.config.max_redirects)
        if route.proxies:
            request_kwargs["proxies"] = route.proxies
        if not self.config.verify_tls:
            request_kwargs["verify"] = False
        elif self._ca_bundle:
            request_kwargs["verify"] = self._ca_bundle

        response = session.request(method, url, **request_kwargs)
        if request_kwargs.get("stream") and response.status_code != 304:
            self._read_limited(response)
        return response

    def _build_ca_bundle(self) -> Optional[str]:
        """Combine the default CA store with an optional extra PEM file.

        Some sites send an incomplete chain (leaf only). Appending their
        intermediate certificate restores verification without disabling TLS
        checks for every other host.
        """
        extra = self.config.extra_ca
        if not extra:
            return None
        try:
            import certifi

            with open(certifi.where(), "r", encoding="utf-8") as handle:
                default = handle.read()
            with open(extra, "r", encoding="utf-8") as handle:
                addition = handle.read()
        except OSError as exc:
            logger.warning("Could not load extra CA bundle %s: %s", extra, exc)
            return None
        combined = default.rstrip() + "\n" + addition.strip() + "\n"
        path = os.path.join(tempfile.gettempdir(), "wraith-ca-bundle.pem")
        try:
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(combined)
        except OSError as exc:
            logger.warning("Could not write CA bundle: %s", exc)
            return None
        return path

    def _read_limited(self, response: requests.Response) -> None:
        """Read the body with a hard byte cap to resist memory-exhaustion."""
        limit = max(1, self.config.max_response_bytes)
        declared = response.headers.get("content-length")
        if declared:
            try:
                if int(declared) > limit:
                    raise EgressError(
                        f"Response body declared {declared} bytes "
                        f"(limit {limit})"
                    )
            except ValueError:
                pass
        chunks = []
        total = 0
        for chunk in response.iter_content(chunk_size=64 * 1024):
            if not chunk:
                continue
            total += len(chunk)
            if total > limit:
                response.close()
                raise EgressError(
                    f"Response body exceeded {limit} bytes; aborted"
                )
            chunks.append(chunk)
        response._content = b"".join(chunks)  # type: ignore[attr-defined]
        response._content_consumed = True  # type: ignore[attr-defined]
        response.close()

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: Optional[Dict[str, str]] = None,
        retries: Optional[int] = None,
        jitter: bool = True,
        **kwargs,
    ) -> requests.Response:
        """Perform an HTTP request through the anonymity layer."""
        if self.config.min_delay <= 0 and self.config.max_delay <= 0:
            jitter = False
        attempts = max(1, retries if retries is not None else self.config.retries)
        last_error: Optional[Exception] = None
        last_response: Optional[requests.Response] = None

        for attempt in range(1, attempts + 1):
            try:
                route = self.select_route()
            except EgressError as exc:
                last_error = exc
                break

            if jitter:
                self._sleep()

            started = time.monotonic()
            try:
                response = self._send(method, url, route, headers, kwargs)
                latency = time.monotonic() - started

                if route.kind == "proxy" and self._current_proxy is not None:
                    self.pool.report_success(self._current_proxy, latency)
                if route.kind == "tor":
                    with self._lock:
                        self._tor_requests += 1
                        self._tor_failures = 0
                        self._tor_failed_hosts.pop(
                            urlparse(url).hostname or "", None
                        )

                with self._lock:
                    self._stats["requests"] += 1
                    self._stats["by_route"][route.kind] += 1
                    status_key = str(response.status_code)
                    self._stats["status_counts"][status_key] = (
                        self._stats["status_counts"].get(status_key, 0) + 1
                    )
                    if response.status_code in BLOCK_STATUSES:
                        self._stats["blocked"] += 1
                        self._stats["blocked_by_route"][route.kind] += 1
                    if _is_challenge_response(response):
                        self._stats["challenges"] += 1
                        self._stats["challenges_by_route"][route.kind] += 1
                    self._last_route = route.label

                if response.status_code in RETRY_STATUSES and attempt < attempts:
                    logger.warning(
                        "Route %s returned %s for %s (attempt %s/%s)",
                        route.label,
                        response.status_code,
                        url,
                        attempt,
                        attempts,
                    )
                    last_response = response
                    self._invalidate_route(
                        route, reason=f"status {response.status_code}", url=url
                    )
                    continue

                return response

            except requests.RequestException as exc:
                last_error = exc
                with self._lock:
                    self._stats["failures"] += 1
                logger.warning(
                    "Route %s failed for %s (attempt %s/%s): %s",
                    route.label,
                    url,
                    attempt,
                    attempts,
                    exc,
                )
                self._invalidate_route(route, reason=str(exc), url=url)

            if attempt < attempts:
                backoff = self.config.retry_backoff ** attempt
                time.sleep(min(backoff + self._rng.random(), 10.0))

        if last_response is not None:
            return last_response
        raise EgressError(f"All egress attempts failed for {url}: {last_error}")

    def _invalidate_route(
        self, route: Route, reason: str = "", url: Optional[str] = None
    ) -> None:
        if route.kind == "tor":
            self._tor_failures += 1
            # A dead/blocked exit needs a new circuit; one site blocking a Tor
            # exit is not evidence that Tor itself is broken.
            if self.tor.seconds_since_renew >= self.config.tor.min_renew_interval:
                self.tor.renew_circuit()
                with self._lock:
                    self._stats["tor_renews"] += 1
            now = time.monotonic()
            host = urlparse(url or "").hostname or ""
            with self._lock:
                self._tor_failed_hosts[host] = now
                self._tor_failed_hosts = {
                    name: seen
                    for name, seen in self._tor_failed_hosts.items()
                    if now - seen < 120
                }
            # A blocked/failing target (or a bad exit) is not evidence that Tor
            # itself is down. Keep Tor available for other hosts and only
            # short-circuit when the SOCKS endpoint is genuinely unreachable.
            if not self.tor.is_available(force=True):
                self._tor_blocked_until = now + 15.0
                logger.warning("Tor endpoint unreachable; pausing Tor route for 15s (%s)", reason)
        elif route.kind == "proxy":
            with self._lock:
                proxy = self._current_proxy
                self._current_proxy = None
                self._proxy_uses = 0
            if proxy is not None:
                self.pool.report_failure(proxy)

    # -- convenience ----------------------------------------------------
    def get(self, url: str, **kwargs) -> requests.Response:
        return self.request("GET", url, **kwargs)

    def post(self, url: str, **kwargs) -> requests.Response:
        return self.request("POST", url, **kwargs)

    def head(self, url: str, **kwargs) -> requests.Response:
        return self.request("HEAD", url, **kwargs)

    def get_text(self, url: str, **kwargs) -> str:
        response = self.get(url, **kwargs)
        response.raise_for_status()
        return response.text

    def get_bytes(self, url: str, **kwargs) -> bytes:
        response = self.get(url, **kwargs)
        response.raise_for_status()
        return response.content

    # -- introspection --------------------------------------------------
    @property
    def last_route(self) -> str:
        return self._last_route

    def renew_circuit(self) -> bool:
        return self.tor.renew_circuit()

    def rotate_circuit(self, min_interval: float = 10.5) -> bool:
        """Get a fresh Tor exit, waiting out Tor's NEWNYM rate limit if needed."""
        if not self.config.tor.enabled or not self.tor.is_available():
            return False
        remaining = min_interval - self.tor.seconds_since_renew
        if remaining > 0:
            time.sleep(min(remaining, min_interval))
        ok = self.tor.renew_circuit()
        if ok:
            with self._lock:
                self._stats["tor_renews"] += 1
        return ok

    def exit_ip(self, timeout: Optional[float] = None) -> Optional[dict]:
        """Query an IP echo service through the current route."""
        try:
            response = self.request(
                "GET",
                "https://api.ipify.org?format=json",
                retries=2,
                timeout=timeout or self.config.timeout,
            )
            response.raise_for_status()
            payload = response.json()
            payload["route"] = self._last_route
            return payload
        except Exception as exc:
            logger.error("Exit IP check failed: %s", exc)
            return None

    def record_external_response(
        self,
        route_kind: str,
        status_code: int,
        text: str = "",
        headers=None,
    ) -> None:
        """Record a response fetched outside EgressClient.request (browser engine)."""
        kind = route_kind if route_kind in ("tor", "proxy", "direct") else "direct"
        with self._lock:
            self._stats["requests"] += 1
            self._stats["by_route"][kind] += 1
            status_key = str(status_code)
            self._stats["status_counts"][status_key] = (
                self._stats["status_counts"].get(status_key, 0) + 1
            )
            if status_code in BLOCK_STATUSES:
                self._stats["blocked"] += 1
                self._stats["blocked_by_route"][kind] += 1
            if _looks_like_challenge(status_code, text or "", headers or {}):
                self._stats["challenges"] += 1
                self._stats["challenges_by_route"][kind] += 1

    def metrics(self) -> dict:
        stats = self._stats
        requests = int(stats.get("requests") or 0)
        blocked = int(stats.get("blocked") or 0)
        challenges = int(stats.get("challenges") or 0)
        return {
            "requests": requests,
            "failures": int(stats.get("failures") or 0),
            "blocked": blocked,
            "challenges": challenges,
            "block_rate": round(blocked / requests, 3) if requests else 0.0,
            "challenge_rate": round(challenges / requests, 3) if requests else 0.0,
            "tor_renews": int(stats.get("tor_renews") or 0),
            "by_route": dict(stats.get("by_route") or {}),
            "blocked_by_route": dict(stats.get("blocked_by_route") or {}),
            "challenges_by_route": dict(stats.get("challenges_by_route") or {}),
            "status_counts": dict(stats.get("status_counts") or {}),
        }

    def status(self) -> dict:
        return {
            "mode": self.config.mode,
            "tor": self.tor.status(),
            "proxies": self.pool.stats(),
            "stats": dict(self._stats),
            "metrics": self.metrics(),
            "delays": [self.config.min_delay, self.config.max_delay],
            "verify_tls": self.config.verify_tls,
        }


_egress: Optional[EgressClient] = None
_egress_lock = threading.Lock()


def configure_egress(config: EgressConfig) -> EgressClient:
    """Replace the process-wide egress client (used by the CLI)."""
    global _egress
    with _egress_lock:
        _egress = EgressClient(config)
    return _egress


def get_egress() -> EgressClient:
    """Return the process-wide egress client, creating it from env if needed."""
    global _egress
    if _egress is None:
        with _egress_lock:
            if _egress is None:
                _egress = EgressClient(EgressConfig.from_env())
    return _egress
