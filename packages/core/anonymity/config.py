"""Egress configuration.

Every value can be supplied programmatically (instance YAML), from a mapping,
or from environment variables.  Environment variables are useful for the
container image because a new scraper instance only needs a config file plus a
few secrets.
"""

import os
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

# No bundled proxy lists: operators supply vetted proxies in Settings.
DEFAULT_PROXY_SOURCES: List[str] = []

VALID_MODES = ("direct", "tor", "proxies", "hybrid")


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return float(raw)
    except ValueError:
        return default


@dataclass
class TorConfig:
    """Tor SOCKS proxy and control-port settings."""

    enabled: bool = True
    socks_url: str = "socks5h://127.0.0.1:9050"
    control_host: str = "127.0.0.1"
    control_port: int = 9051
    password: Optional[str] = None
    cookie_path: Optional[str] = "/var/run/tor/control.authcookie"
    # Rotate the Tor circuit after N requests and/or N seconds.
    rotate_every: int = 20
    rotate_interval: float = 120.0
    # Give up waiting for NEWNYM after this many seconds.
    control_timeout: float = 5.0
    # Use per-source/per-job SOCKS auth tokens so Tor isolates their circuits.
    stream_isolation: bool = True
    # Tor rate-limits NEWNYM; never ask for a new circuit faster than this.
    min_renew_interval: float = 10.5

    @classmethod
    def from_dict(
        cls,
        data: Optional[Dict[str, Any]] = None,
        base: Optional["TorConfig"] = None,
    ) -> "TorConfig":
        data = data or {}
        cfg = base or cls()
        cfg.enabled = bool(data.get("enabled", cfg.enabled))
        cfg.socks_url = str(data.get("socks_url", data.get("socks", cfg.socks_url)))
        control = data.get("control", data.get("control_host", cfg.control_host))
        if isinstance(control, str) and ":" in control:
            host, _, port = control.rpartition(":")
            cfg.control_host = host
            cfg.control_port = int(port)
        else:
            cfg.control_host = str(control)
            cfg.control_port = int(data.get("control_port", cfg.control_port))
        cfg.password = data.get("password", cfg.password)
        cfg.cookie_path = data.get("cookie_path", cfg.cookie_path)
        cfg.rotate_every = int(data.get("rotate_every", cfg.rotate_every))
        cfg.rotate_interval = float(
            data.get("rotate_interval", cfg.rotate_interval)
        )
        cfg.control_timeout = float(
            data.get("control_timeout", cfg.control_timeout)
        )
        cfg.stream_isolation = bool(
            data.get("stream_isolation", cfg.stream_isolation)
        )
        cfg.min_renew_interval = float(
            data.get("min_renew_interval", cfg.min_renew_interval)
        )
        return cfg

    @classmethod
    def from_env(cls) -> "TorConfig":
        cfg = cls()
        cfg.enabled = _env_bool("TOR_ENABLED", cfg.enabled)
        cfg.socks_url = os.getenv("TOR_SOCKS", cfg.socks_url)
        control = os.getenv("TOR_CONTROL", f"{cfg.control_host}:{cfg.control_port}")
        host, _, port = control.rpartition(":")
        cfg.control_host = host or cfg.control_host
        cfg.control_port = int(port) if port else cfg.control_port
        cfg.password = os.getenv("TOR_CONTROL_PASSWORD") or None
        cfg.cookie_path = os.getenv("TOR_COOKIE", cfg.cookie_path) or None
        cfg.rotate_every = _env_int("TOR_ROTATE_EVERY", cfg.rotate_every)
        cfg.rotate_interval = _env_float(
            "TOR_ROTATE_INTERVAL", cfg.rotate_interval
        )
        cfg.stream_isolation = _env_bool(
            "TOR_STREAM_ISOLATION", cfg.stream_isolation
        )
        cfg.min_renew_interval = _env_float(
            "TOR_MIN_RENEW_INTERVAL", cfg.min_renew_interval
        )
        return cfg

    @property
    def proxy_url(self) -> str:
        return self.socks_url

    @property
    def proxies(self) -> Dict[str, str]:
        return {"http": self.socks_url, "https": self.socks_url}


@dataclass
class ProxyPoolConfig:
    """Rotating operator-supplied proxy pool settings."""

    enabled: bool = False
    sources: List[str] = field(default_factory=lambda: list(DEFAULT_PROXY_SOURCES))
    refresh_interval: float = 900.0
    max_pool: int = 80
    max_failures: int = 3
    cooldown: float = 300.0
    rotate_every: int = 1
    validation_url: str = "https://api.ipify.org?format=json"
    validation_timeout: float = 8.0
    validation_workers: int = 16
    cache_path: str = "data/state/proxies.db"
    # Fetch proxy lists through Tor when it is available; avoids announcing
    # our address to the list providers.
    fetch_via_tor: bool = True

    @classmethod
    def from_dict(
        cls,
        data: Optional[Dict[str, Any]] = None,
        base: Optional["ProxyPoolConfig"] = None,
    ) -> "ProxyPoolConfig":
        data = data or {}
        cfg = base or cls()
        cfg.enabled = bool(data.get("enabled", cfg.enabled))
        if "sources" in data and data["sources"]:
            cfg.sources = [str(s) for s in data["sources"]]
        cfg.refresh_interval = float(
            data.get("refresh_interval", cfg.refresh_interval)
        )
        cfg.max_pool = int(data.get("max_pool", cfg.max_pool))
        cfg.max_failures = int(data.get("max_failures", cfg.max_failures))
        cfg.cooldown = float(data.get("cooldown", cfg.cooldown))
        cfg.rotate_every = int(data.get("rotate_every", cfg.rotate_every))
        cfg.validation_url = str(
            data.get("validation_url", cfg.validation_url)
        )
        cfg.validation_timeout = float(
            data.get("validation_timeout", cfg.validation_timeout)
        )
        cfg.validation_workers = int(
            data.get("validation_workers", cfg.validation_workers)
        )
        cfg.cache_path = str(data.get("cache_path", cfg.cache_path))
        cfg.fetch_via_tor = bool(data.get("fetch_via_tor", cfg.fetch_via_tor))
        return cfg

    @classmethod
    def from_env(cls) -> "ProxyPoolConfig":
        cfg = cls()
        cfg.enabled = _env_bool("PROXY_POOL_ENABLED", cfg.enabled)
        cfg.refresh_interval = _env_float(
            "PROXY_POOL_REFRESH", cfg.refresh_interval
        )
        cfg.max_pool = _env_int("PROXY_POOL_MAX", cfg.max_pool)
        cfg.rotate_every = _env_int("PROXY_ROTATE_EVERY", cfg.rotate_every)
        cfg.cooldown = _env_float("PROXY_COOLDOWN", cfg.cooldown)
        cfg.validation_url = os.getenv("PROXY_VALIDATION_URL", cfg.validation_url)
        cfg.validation_timeout = _env_float(
            "PROXY_VALIDATION_TIMEOUT", cfg.validation_timeout
        )
        cfg.cache_path = os.getenv("PROXY_CACHE", cfg.cache_path)
        cfg.fetch_via_tor = _env_bool("PROXY_FETCH_VIA_TOR", cfg.fetch_via_tor)
        sources = os.getenv("PROXY_SOURCES")
        if sources:
            cfg.sources = [s.strip() for s in sources.split(",") if s.strip()]
        return cfg


@dataclass
class EgressConfig:
    """Top-level egress policy.

    ``mode``:
        * ``direct``  - no proxy (debug only, leaks the origin IP)
        * ``tor``     - all traffic through Tor, circuits rotated
        * ``proxies`` - operator-supplied rotating proxy pool
        * ``hybrid``  - Tor and rotating proxies alternate per request
    """

    mode: str = "tor"
    tor: TorConfig = field(default_factory=TorConfig)
    proxies: ProxyPoolConfig = field(default_factory=ProxyPoolConfig)
    timeout: float = 25.0
    retries: int = 3
    retry_backoff: float = 1.5
    max_response_bytes: int = 25_000_000
    max_redirects: int = 5
    # Random pause before each request to avoid a machine-like cadence.
    min_delay: float = 0.5
    max_delay: float = 2.5
    rotate_user_agent: bool = True
    accept_languages: List[str] = field(
        default_factory=lambda: ["nl-NL,nl;q=0.9,en;q=0.8", "en-US,en;q=0.9", "en-GB,en;q=0.9"]
    )
    verify_tls: bool = True
    # Extra PEM certificates appended to the default CA bundle. Useful for
    # sites that omit an intermediate certificate from their TLS chain.
    extra_ca: Optional[str] = None
    # If Tor is down, fall back to the proxy pool.  Direct fallback is opt-in
    # because it leaks the origin address.
    allow_proxy_fallback: bool = False
    allow_direct_fallback: bool = False
    user_agent: Optional[str] = None

    def __post_init__(self) -> None:
        if self.mode not in VALID_MODES:
            raise ValueError(
                f"Unknown egress mode {self.mode!r}; expected one of {VALID_MODES}"
            )

    @classmethod
    def from_dict(cls, data: Optional[Dict[str, Any]] = None) -> "EgressConfig":
        data = data or {}
        # Start from the environment so container-provided connectivity
        # (TOR_SOCKS, TOR_CONTROL, PROXY_CACHE, ...) is inherited, then let the
        # instance YAML override individual fields.
        cfg = cls.from_env()
        cfg.mode = str(data.get("mode", cfg.mode)).lower()
        cfg.tor = TorConfig.from_dict(data.get("tor"), base=cfg.tor)
        cfg.proxies = ProxyPoolConfig.from_dict(data.get("proxies"), base=cfg.proxies)
        cfg.timeout = float(data.get("timeout", cfg.timeout))
        cfg.retries = int(data.get("retries", cfg.retries))
        cfg.retry_backoff = float(data.get("retry_backoff", cfg.retry_backoff))
        cfg.max_response_bytes = int(
            data.get("max_response_bytes", cfg.max_response_bytes)
        )
        cfg.max_redirects = int(data.get("max_redirects", cfg.max_redirects))
        cfg.min_delay = float(data.get("min_delay", cfg.min_delay))
        cfg.max_delay = float(data.get("max_delay", cfg.max_delay))
        cfg.rotate_user_agent = bool(
            data.get("rotate_user_agent", cfg.rotate_user_agent)
        )
        if data.get("accept_languages"):
            cfg.accept_languages = [str(x) for x in data["accept_languages"]]
        cfg.verify_tls = bool(data.get("verify_tls", cfg.verify_tls))
        if data.get("extra_ca"):
            cfg.extra_ca = str(data["extra_ca"])
        cfg.allow_proxy_fallback = bool(
            data.get("allow_proxy_fallback", cfg.allow_proxy_fallback)
        )
        cfg.allow_direct_fallback = bool(
            data.get("allow_direct_fallback", cfg.allow_direct_fallback)
        )
        cfg.user_agent = data.get("user_agent", cfg.user_agent)

        # Deployment-critical switches from the environment win over YAML, so
        # `docker compose -f ...strict.yml` can force Tor-only behaviour even
        # if the mounted config enables proxy fallback.
        if os.getenv("EGRESS_MODE"):
            cfg.mode = os.environ["EGRESS_MODE"].strip().lower()
        if os.getenv("TOR_SOCKS"):
            cfg.tor.socks_url = os.environ["TOR_SOCKS"]
        if os.getenv("TOR_CONTROL"):
            host, _, port = os.environ["TOR_CONTROL"].rpartition(":")
            cfg.tor.control_host = host or cfg.tor.control_host
            cfg.tor.control_port = int(port) if port else cfg.tor.control_port
        if os.getenv("TOR_CONTROL_PASSWORD"):
            cfg.tor.password = os.environ["TOR_CONTROL_PASSWORD"]
        if "PROXY_POOL_ENABLED" in os.environ:
            cfg.proxies.enabled = _env_bool("PROXY_POOL_ENABLED", cfg.proxies.enabled)
        if os.getenv("PROXY_CACHE"):
            cfg.proxies.cache_path = os.environ["PROXY_CACHE"]
        if os.getenv("EGRESS_MAX_BYTES"):
            cfg.max_response_bytes = _env_int(
                "EGRESS_MAX_BYTES", cfg.max_response_bytes
            )
        if os.getenv("EGRESS_MAX_REDIRECTS"):
            cfg.max_redirects = _env_int("EGRESS_MAX_REDIRECTS", cfg.max_redirects)
        if "EGRESS_ALLOW_PROXY_FALLBACK" in os.environ:
            cfg.allow_proxy_fallback = _env_bool(
                "EGRESS_ALLOW_PROXY_FALLBACK", cfg.allow_proxy_fallback
            )
        if "EGRESS_ALLOW_DIRECT_FALLBACK" in os.environ:
            cfg.allow_direct_fallback = _env_bool(
                "EGRESS_ALLOW_DIRECT_FALLBACK", cfg.allow_direct_fallback
            )

        cfg.__post_init__()
        return cfg

    @classmethod
    def from_env(cls) -> "EgressConfig":
        cfg = cls(
            mode=os.getenv("EGRESS_MODE", "tor").lower(),
            tor=TorConfig.from_env(),
            proxies=ProxyPoolConfig.from_env(),
            timeout=_env_float("EGRESS_TIMEOUT", 25.0),
            retries=_env_int("EGRESS_RETRIES", 3),
            max_response_bytes=_env_int("EGRESS_MAX_BYTES", 25_000_000),
            max_redirects=_env_int("EGRESS_MAX_REDIRECTS", 5),
            min_delay=_env_float("EGRESS_MIN_DELAY", 0.5),
            max_delay=_env_float("EGRESS_MAX_DELAY", 2.5),
            verify_tls=_env_bool("EGRESS_VERIFY_TLS", True),
            extra_ca=os.getenv("EGRESS_EXTRA_CA") or None,
            allow_proxy_fallback=_env_bool("EGRESS_ALLOW_PROXY_FALLBACK", False),
            allow_direct_fallback=_env_bool("EGRESS_ALLOW_DIRECT_FALLBACK", False),
        )
        cfg.user_agent = os.getenv("EGRESS_USER_AGENT") or None
        cfg.__post_init__()
        return cfg

    @property
    def state_dir(self) -> str:
        return os.getenv("EGRESS_STATE_DIR", "data/state")
