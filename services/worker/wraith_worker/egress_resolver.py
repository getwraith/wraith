"""Resolve an egress client from a source's per-source policy."""
from __future__ import annotations

import dataclasses
import os
import threading
import time
from typing import Dict, List, Optional
from urllib.parse import quote

from sqlalchemy import select
from sqlalchemy.orm import Session

from anonymity.config import EgressConfig, ProxyPoolConfig, TorConfig
from anonymity.egress import EgressClient, EgressError
from anonymity.proxy_pool import Proxy
from wraith_core.models import ProxyEndpoint, Source
from wraith_core.secrets import decrypt_secret


class StaticProxyPool:
    """Round-robin pool over operator-supplied proxy endpoints."""

    def __init__(self, proxies: List[Proxy]):
        self.proxies = proxies
        self.config = ProxyPoolConfig(enabled=True, sources=[])
        self._lock = threading.RLock()
        self._cursor = 0
        self.successes = 0
        self.failures = 0

    def ensure_ready(self, background: bool = True) -> None:
        return None

    def get(self) -> Optional[Proxy]:
        with self._lock:
            if not self.proxies:
                return None
            available = [proxy for proxy in self.proxies if proxy.available]
            if not available:
                # All cooling down: still offer the least-recently failed one
                # so a run can try rather than permanently failing until reload.
                available = sorted(self.proxies, key=lambda proxy: proxy.cooldown_until)[:1]
            proxy = available[self._cursor % len(available)]
            self._cursor += 1
            return proxy

    def report_success(self, proxy: Proxy, latency: float = 0.0) -> None:
        with self._lock:
            proxy.failures = 0
            proxy.successes += 1
            proxy.latency = latency
            proxy.cooldown_until = 0.0
            self.successes += 1

    def report_failure(self, proxy: Proxy) -> None:
        with self._lock:
            proxy.failures += 1
            proxy.cooldown_until = time.time() + min(300.0, 30.0 * (2 ** min(proxy.failures - 1, 3)))
            self.failures += 1

    def stats(self) -> Dict[str, int]:
        return {"total": len(self.proxies), "available": sum(1 for proxy in self.proxies if proxy.available)}


def _proxy_url(row: ProxyEndpoint, secret: str) -> str:
    password = decrypt_secret(row.password_enc, secret) if row.password_enc else ""
    auth = ""
    if row.username:
        auth = quote(row.username, safe="")
        if password:
            auth += ":" + quote(password, safe="")
        auth += "@"
    scheme = "socks5h" if row.protocol == "socks5" else row.protocol
    return f"{scheme}://{auth}{row.host}:{row.port}"


def _secret() -> str:
    return os.getenv("SESSION_SECRET", "")


def resolve_source_egress(session: Session, source: Source) -> EgressClient:
    return resolve_egress_mode(session, getattr(source, "egress_mode", None) or "tor")


def resolve_egress_mode(session: Session, mode: Optional[str]) -> EgressClient:
    """Build an egress client for an explicit tor/proxies/direct policy."""
    mode = (mode or "tor").lower()
    cfg = EgressConfig.from_env()
    if mode == "tor":
        config = dataclasses.replace(
            cfg,
            mode="tor",
            tor=dataclasses.replace(cfg.tor, enabled=True),
            proxies=dataclasses.replace(cfg.proxies, enabled=False, sources=[]),
            allow_proxy_fallback=False,
            allow_direct_fallback=False,
        )
        return EgressClient(config)
    if mode == "direct":
        if os.getenv("ALLOW_DIRECT_EGRESS", "1").strip().lower() not in ("1", "true", "yes", "on"):
            raise EgressError("Direct egress is disabled on this server.")
        config = dataclasses.replace(
            cfg,
            mode="direct",
            tor=dataclasses.replace(cfg.tor, enabled=False),
            proxies=dataclasses.replace(cfg.proxies, enabled=False, sources=[]),
            allow_proxy_fallback=False,
            allow_direct_fallback=False,
        )
        return EgressClient(config)
    if mode == "proxies":
        rows = session.scalars(
            select(ProxyEndpoint).where(ProxyEndpoint.enabled.is_(True)).order_by(ProxyEndpoint.id)
        ).all()
        if not rows:
            raise EgressError("No enabled proxy endpoints are configured for this source.")
        secret = _secret()
        if not secret and any(row.password_enc for row in rows):
            raise EgressError("Proxy credentials cannot be decrypted because the session secret is unavailable.")
        proxies = [
            Proxy(url=_proxy_url(row, secret), protocol=row.protocol)
            for row in rows
        ]
        config = dataclasses.replace(
            cfg,
            mode="proxies",
            tor=dataclasses.replace(cfg.tor, enabled=False),
            proxies=dataclasses.replace(cfg.proxies, enabled=True, sources=[]),
            allow_proxy_fallback=False,
            allow_direct_fallback=False,
        )
        client = EgressClient(config)
        client.pool = StaticProxyPool(proxies)
        return client
    raise EgressError(f"Unknown egress mode {mode!r}.")
