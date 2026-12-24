"""Rotating proxy pool for operator-supplied proxy lists.

Lists are fetched, validated concurrently, persisted in SQLite and rotated with
health scoring and cooldowns. Wraith ships no proxy lists and never bundles free
proxies: a proxy hides the origin from the target, but the proxy operator can
still see the origin address and traffic metadata.
"""

import logging
import os
import random
import re
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, List, Optional, Set, Tuple
from urllib.parse import urlsplit

from .config import ProxyPoolConfig

logger = logging.getLogger(__name__)

_PROXY_LINE = re.compile(
    r"^(?:(?P<scheme>https?|socks5h?|socks4a?)://)?"
    r"(?P<host>[A-Za-z0-9._-]+):(?P<port>\d{1,5})$"
)

_DEFAULT_SCHEME_BY_URL = (
    ("socks5", "socks5h"),
    ("socks4", "socks4a"),
    ("http", "http"),
)


def normalize_tags(tags: Iterable[str] | str | None) -> List[str]:
    """Normalize comma-separated or iterable tags into lowercase unique labels."""
    if tags is None:
        return []
    raw = tags.split(",") if isinstance(tags, str) else list(tags)
    result: List[str] = []
    for item in raw:
        value = " ".join(str(item).strip().lower().split())
        if value and value not in result:
            result.append(value[:24])
    return result[:8]


def tags_from_storage(value: Optional[str]) -> List[str]:
    return normalize_tags(value or "")


def tags_to_storage(tags: Iterable[str] | str | None) -> str:
    return ",".join(normalize_tags(tags))


def redact_proxy_url(url: str) -> str:
    """Return scheme://host:port without credentials or path/query details."""
    try:
        parsed = urlsplit(url)
        host = parsed.hostname or ""
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        port = f":{parsed.port}" if parsed.port else ""
        return f"{parsed.scheme or 'http'}://{host}{port}"
    except Exception:
        return "proxy"


def compute_health_score(
    successes: int = 0,
    failures: int = 0,
    latency_ms: Optional[float] = None,
    cooldown_until: float = 0.0,
    now: Optional[float] = None,
) -> int:
    """Return a 0..100 health score from reliability, latency and cooldown."""
    successes = max(0, int(successes or 0))
    failures = max(0, int(failures or 0))
    reliability = (successes + 1.0) / (successes + failures + 2.0)
    if latency_ms and latency_ms > 0:
        speed = 1.0 / (1.0 + float(latency_ms) / 1500.0)
    else:
        speed = 0.5
    score = int(round(100.0 * (0.8 * reliability + 0.2 * speed)))
    current = time.time() if now is None else now
    if cooldown_until and cooldown_until > current:
        score = min(score, 10)
    return max(0, min(100, score))


@dataclass
class Proxy:
    url: str
    protocol: str
    latency: float = 0.0
    failures: int = 0
    successes: int = 0
    last_checked: float = 0.0
    cooldown_until: float = 0.0
    consecutive_failures: int = 0
    provider: str = ""
    tags: List[str] = field(default_factory=list)
    country: str = ""
    asn: str = ""
    name: str = ""
    row_id: Optional[int] = None

    @property
    def available(self) -> bool:
        return self.cooldown_until <= time.time()

    @property
    def label(self) -> str:
        if self.name:
            return self.name
        return redact_proxy_url(self.url)

    @property
    def health_score(self) -> int:
        return compute_health_score(
            self.successes,
            self.failures,
            latency_ms=(self.latency * 1000.0) if self.latency else None,
            cooldown_until=self.cooldown_until,
        )

    def as_proxies(self) -> Dict[str, str]:
        return {"http": self.url, "https": self.url}

    def __str__(self) -> str:
        return self.label


def _scheme_for_source(url: str) -> str:
    lower = url.lower()
    for needle, scheme in _DEFAULT_SCHEME_BY_URL:
        if needle in lower:
            return scheme
    return "http"


def parse_proxy_line(line: str, default_scheme: str = "http") -> Optional[str]:
    """Parse one line from a public proxy list into a proxy URL."""
    value = line.strip()
    if not value or value.startswith("#"):
        return None

    explicit_scheme = None
    if "://" in value:
        explicit_scheme, value = value.split("://", 1)

    # Authenticated form: user:pass@host:port (scheme already stripped).
    credentials = None
    if "@" in value:
        credentials, value = value.rsplit("@", 1)

    # Some lists use "host:port:user:pass" - keep the host/port only.
    match = _PROXY_LINE.match(value)
    if not match:
        parts = value.split(":")
        if len(parts) >= 2 and parts[1].isdigit():
            value = f"{parts[0]}:{parts[1]}"
            match = _PROXY_LINE.match(value)
        if not match:
            return None

    scheme = match.group("scheme") or explicit_scheme or default_scheme
    if scheme == "socks5":
        scheme = "socks5h"  # resolve DNS at the proxy
    if scheme == "socks4":
        scheme = "socks4a"
    host = match.group("host")
    port = int(match.group("port"))
    if not (0 < port < 65536):
        return None
    auth = f"{credentials}@" if credentials else ""
    return f"{scheme}://{auth}{host}:{port}"


def parse_proxy_list(text: str, default_scheme: str = "http") -> List[str]:
    """Parse a multi-line proxy list, de-duplicated and order-stable."""
    seen: Set[str] = set()
    result: List[str] = []
    for line in text.splitlines():
        parsed = parse_proxy_line(line, default_scheme)
        if parsed and parsed not in seen:
            seen.add(parsed)
            result.append(parsed)
    return result


class ProxyPool:
    """SQLite-backed rotating proxy pool with health tracking."""

    def __init__(
        self,
        config: ProxyPoolConfig,
        fetcher: Optional[Callable[[str, float], Optional[str]]] = None,
        validator: Optional[Callable[[str, ProxyPoolConfig], Optional[float]]] = None,
    ):
        self.config = config
        self._fetcher = fetcher
        self._validator = validator or validate_proxy
        self._lock = threading.RLock()
        self._refresh_lock = threading.Lock()
        self._refresh_thread: Optional[threading.Thread] = None
        self._last_refresh = 0.0
        self._cursor = 0

    # -- storage --------------------------------------------------------
    def _connect(self) -> sqlite3.Connection:
        path = self.config.cache_path
        directory = os.path.dirname(path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        conn = sqlite3.connect(path, timeout=15)
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS proxies (
                url TEXT PRIMARY KEY,
                protocol TEXT NOT NULL,
                latency REAL DEFAULT 0,
                failures INTEGER DEFAULT 0,
                successes INTEGER DEFAULT 0,
                last_checked REAL DEFAULT 0,
                cooldown_until REAL DEFAULT 0
            )
            """
        )
        return conn

    def _upsert(self, proxy: Proxy) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO proxies
                    (url, protocol, latency, failures, successes,
                     last_checked, cooldown_until)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(url) DO UPDATE SET
                    protocol=excluded.protocol,
                    latency=excluded.latency,
                    failures=0,
                    last_checked=excluded.last_checked,
                    cooldown_until=0
                """,
                (
                    proxy.url,
                    proxy.protocol,
                    proxy.latency,
                    proxy.failures,
                    proxy.successes,
                    proxy.last_checked,
                    proxy.cooldown_until,
                ),
            )
            conn.commit()

    def _all(self) -> List[Proxy]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT url, protocol, latency, failures, successes,
                       last_checked, cooldown_until
                FROM proxies
                """
            ).fetchall()
        return [Proxy(*row) for row in rows]

    def count(self) -> int:
        with self._connect() as conn:
            return conn.execute("SELECT COUNT(*) FROM proxies").fetchone()[0]

    def clear(self) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM proxies")
            conn.commit()

    # -- discovery ------------------------------------------------------
    def _default_fetch(self, url: str, timeout: float) -> Optional[str]:
        """Fetch a proxy list.  Uses Tor when available to hide the origin."""
        try:
            import requests
            from .tor import TorConfig, TorController

            proxies = None
            tor_cfg = TorConfig.from_env()
            if self.config.fetch_via_tor and tor_cfg.enabled:
                controller = TorController(tor_cfg)
                if controller.is_available():
                    proxies = tor_cfg.proxies
            response = requests.get(
                url,
                timeout=timeout,
                proxies=proxies,
                headers={"User-Agent": "Mozilla/5.0"},
            )
            if response.status_code == 200:
                return response.text
            logger.warning("Proxy list %s returned %s", url, response.status_code)
        except Exception as exc:  # pragma: no cover - network dependent
            logger.warning("Could not fetch proxy list %s: %s", url, exc)
        return None

    def fetch_candidates(self, max_candidates: int = 500) -> List[str]:
        fetcher = self._fetcher or self._default_fetch
        candidates: List[str] = []
        seen: Set[str] = set()
        for source in self.config.sources:
            text = fetcher(source, self.config.validation_timeout)
            if not text:
                continue
            for proxy_url in parse_proxy_list(
                text, default_scheme=_scheme_for_source(source)
            ):
                if proxy_url not in seen:
                    seen.add(proxy_url)
                    candidates.append(proxy_url)
                    if len(candidates) >= max_candidates:
                        return candidates
        return candidates

    def refresh(self, max_candidates: int = 500) -> dict:
        """Fetch, validate and persist a fresh batch of proxies."""
        with self._refresh_lock:
            started = time.time()
            candidates = self.fetch_candidates(max_candidates=max_candidates)
            if not candidates:
                self._last_refresh = time.time()
                return {
                    "candidates": 0,
                    "valid": 0,
                    "pool": self.count(),
                    "elapsed": round(time.time() - started, 1),
                }

            valid: List[Tuple[str, float]] = []
            workers = max(1, min(self.config.validation_workers, 64))
            with ThreadPoolExecutor(max_workers=workers) as executor:
                futures = {
                    executor.submit(self._validator, url, self.config): url
                    for url in candidates
                }
                for future in as_completed(futures):
                    url = futures[future]
                    try:
                        latency = future.result()
                    except Exception:
                        latency = None
                    if latency is not None:
                        valid.append((url, latency))

            valid.sort(key=lambda item: item[1])
            keep = valid[: self.config.max_pool]
            now = time.time()
            for url, latency in keep:
                self._upsert(
                    Proxy(
                        url=url,
                        protocol=url.split("://", 1)[0],
                        latency=latency,
                        last_checked=now,
                    )
                )

            # Drop entries that are no longer in the validated top-N so the
            # pool does not accumulate dead proxies forever.
            if keep:
                with self._connect() as conn:
                    # Keep the fastest validated N; no string-built SQL.
                    conn.execute(
                        "DELETE FROM proxies WHERE rowid NOT IN "
                        "(SELECT rowid FROM proxies ORDER BY latency ASC LIMIT ?)",
                        (len(keep),),
                    )
                    conn.commit()

            self._last_refresh = time.time()
            logger.info(
                "Proxy refresh: %s candidates, %s valid, pool=%s",
                len(candidates),
                len(valid),
                self.count(),
            )
            return {
                "candidates": len(candidates),
                "valid": len(valid),
                "pool": self.count(),
                "elapsed": round(time.time() - started, 1),
            }

    def ensure_ready(self, background: bool = True) -> None:
        """Refresh when empty/stale.  Non-blocking by default."""
        if not self.config.enabled:
            return
        age = time.time() - self._last_refresh
        if self.count() > 0 and age < self.config.refresh_interval:
            return
        if background:
            with self._lock:
                if self._refresh_thread and self._refresh_thread.is_alive():
                    return
                self._refresh_thread = threading.Thread(
                    target=self._safe_refresh, daemon=True
                )
                self._refresh_thread.start()
        else:
            self._safe_refresh()

    def _safe_refresh(self) -> None:
        try:
            self.refresh()
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("Background proxy refresh failed: %s", exc)

    # -- rotation -------------------------------------------------------
    def get(self) -> Optional[Proxy]:
        """Return the next available proxy, preferring fast/reliable ones."""
        if not self.config.enabled:
            return None
        now = time.time()
        candidates = [
            proxy
            for proxy in self._all()
            if proxy.cooldown_until <= now and proxy.failures < self.config.max_failures
        ]
        if not candidates:
            # Everything is cooling down; retry the least-recently-failed.
            candidates = sorted(self._all(), key=lambda p: p.cooldown_until)[:5]
            if not candidates:
                self.ensure_ready()
                return None

        # Weighted random: healthier and faster proxies are likelier.
        def weight(proxy: Proxy) -> float:
            score = proxy.health_score / 100.0
            return max(0.02, score * score)

        total = sum(weight(p) for p in candidates)
        # Rotation randomness only; proxies are not security tokens.
        pick = random.uniform(0, total)  # nosec B311
        upto = 0.0
        for proxy in candidates:
            upto += weight(proxy)
            if upto >= pick:
                return proxy

        with self._lock:
            self._cursor = (self._cursor + 1) % len(candidates)
            return candidates[self._cursor]

    def report_success(self, proxy: Proxy, latency: float) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE proxies
                SET successes = successes + 1,
                    failures = 0,
                    latency = ?,
                    last_checked = ?,
                    cooldown_until = 0
                WHERE url = ?
                """,
                (latency, time.time(), proxy.url),
            )
            conn.commit()

    def report_failure(self, proxy: Proxy) -> None:
        failures = proxy.failures + 1
        backoff = min(self.config.cooldown * (2 ** max(failures - 1, 0)), 3600)
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE proxies
                SET failures = ?,
                    last_checked = ?,
                    cooldown_until = ?
                WHERE url = ?
                """,
                (failures, time.time(), time.time() + backoff, proxy.url),
            )
            conn.commit()

    def stats(self) -> dict:
        proxies = self._all()
        now = time.time()
        return {
            "enabled": self.config.enabled,
            "total": len(proxies),
            "available": sum(1 for p in proxies if p.cooldown_until <= now),
            "protocols": {
                protocol: sum(1 for p in proxies if p.protocol == protocol)
                for protocol in sorted({p.protocol for p in proxies})
            },
            "last_refresh": (
                round(now - self._last_refresh, 1) if self._last_refresh else None
            ),
        }


def validate_proxy(proxy_url: str, config: ProxyPoolConfig) -> Optional[float]:
    """Request the validation URL through a proxy; return latency in seconds."""
    import requests

    started = time.monotonic()
    try:
        response = requests.get(
            config.validation_url,
            proxies={"http": proxy_url, "https": proxy_url},
            timeout=config.validation_timeout,
            headers={"User-Agent": "Mozilla/5.0"},
        )
        if response.status_code != 200:
            return None
        latency = time.monotonic() - started
        # Reject absurdly slow proxies; they stall scraping.
        if latency > config.validation_timeout:
            return None
        return round(latency, 3)
    except Exception:
        return None
