"""Resolve an egress client from a source's per-source policy."""
from __future__ import annotations

import dataclasses
import datetime
import os
import random
import threading
import time
from typing import Dict, Iterable, List, Optional
from urllib.parse import quote

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from anonymity.config import EgressConfig, ProxyPoolConfig, TorConfig
from anonymity.egress import EgressClient, EgressError
from anonymity.proxy_pool import Proxy, tags_from_storage
from anonymity.tor import isolated_socks_url
from wraith_core.models import ProxyEndpoint, Source, utcnow
from wraith_core.secrets import decrypt_secret


def _cooldown_timestamp(value: Optional[datetime.datetime]) -> float:
    if value is None:
        return 0.0
    if value.tzinfo is None:
        value = value.replace(tzinfo=datetime.timezone.utc)
    return value.timestamp()


def _optional_timestamp(value: Optional[datetime.datetime]) -> float:
    if value is None:
        return 0.0
    if value.tzinfo is None:
        value = value.replace(tzinfo=datetime.timezone.utc)
    return value.timestamp()


def _selector_terms(selector: Optional[str]) -> List[str]:
    raw = str(selector or "").replace(";", ",")
    return [term.strip().casefold() for term in raw.split(",") if term.strip()]


def proxy_matches_selector(proxy: Proxy, selector: Optional[str]) -> bool:
    """Match a source selector against proxy name, provider, tags, country or ASN."""
    terms = _selector_terms(selector)
    if not terms:
        return True
    tags = {tag.casefold() for tag in proxy.tags}
    for term in terms:
        if term in tags or term == (proxy.name or "").casefold() or term == (proxy.country or "").casefold():
            return True
        if term in (proxy.provider or "").casefold() or term in (proxy.asn or "").casefold():
            return True
    return False


def _proxy_from_row(row: ProxyEndpoint, secret: str) -> Proxy:
    password = decrypt_secret(row.password_enc, secret) if row.password_enc else ""
    auth = ""
    if row.username:
        auth = quote(row.username, safe="")
        if password:
            auth += ":" + quote(password, safe="")
        auth += "@"
    scheme = "socks5h" if row.protocol == "socks5" else row.protocol
    url = f"{scheme}://{auth}{row.host}:{row.port}"
    latency_ms = row.last_latency_ms or 0
    return Proxy(
        url=url,
        protocol=row.protocol,
        latency=latency_ms / 1000.0 if latency_ms else 0.0,
        failures=int(row.failure_count or 0),
        successes=int(row.success_count or 0),
        last_checked=_optional_timestamp(row.last_checked_at),
        cooldown_until=_cooldown_timestamp(row.cooldown_until),
        consecutive_failures=int(row.consecutive_failures or 0),
        provider=row.provider or "",
        tags=tags_from_storage(row.tags),
        country=row.country or "",
        asn=row.asn or "",
        name=row.name or "",
        row_id=row.id,
    )


class StaticProxyPool:
    """Health-weighted pool over operator-supplied proxy endpoints.

    Health counters and cooldowns are persisted on ``ProxyEndpoint`` rows when a
    session is available, so rotation survives across runs. A sticky job keeps
    a single proxy because its ``rotate_every`` is effectively unlimited.
    """

    def __init__(
        self,
        proxies: List[Proxy],
        *,
        rows: Optional[Iterable[ProxyEndpoint]] = None,
        session: Optional[Session] = None,
        selector: str = "",
    ):
        self.proxies = proxies
        self.rows = {row.id: row for row in (rows or [])}
        self._session = session
        self._engine = session.get_bind() if session is not None else None
        self.selector = selector
        self.config = ProxyPoolConfig(enabled=True, sources=[])
        self._lock = threading.RLock()
        self._rng = random.Random()
        self.successes = 0
        self.failures = 0

    def ensure_ready(self, background: bool = True) -> None:
        return None

    def get(self) -> Optional[Proxy]:
        with self._lock:
            if not self.proxies:
                return None
            now = time.time()
            available = [proxy for proxy in self.proxies if proxy.cooldown_until <= now]
            if not available:
                # All cooling down: offer the one closest to recovery so a run
                # can still try instead of failing forever until reload.
                available = sorted(self.proxies, key=lambda proxy: proxy.cooldown_until)[:1]
            weights = [max(0.02, (proxy.health_score / 100.0) ** 2) for proxy in available]
            total = sum(weights)
            pick = self._rng.uniform(0, total)
            upto = 0.0
            for proxy, weight in zip(available, weights):
                upto += weight
                if upto >= pick:
                    return proxy
            return available[-1]

    def _row(self, proxy: Proxy) -> Optional[ProxyEndpoint]:
        if proxy.row_id is None:
            return None
        return self.rows.get(proxy.row_id)

    def report_success(self, proxy: Proxy, latency: float = 0.0) -> None:
        with self._lock:
            proxy.failures = int(proxy.failures or 0)
            proxy.successes = int(proxy.successes or 0) + 1
            proxy.consecutive_failures = 0
            proxy.latency = float(latency or 0.0)
            proxy.cooldown_until = 0.0
            proxy.last_checked = time.time()
            self.successes += 1
            row = self._row(proxy)
            if row is not None:
                now = utcnow()
                row.success_count = int(row.success_count or 0) + 1
                row.consecutive_failures = 0
                row.cooldown_until = None
                row.last_status = "ok"
                row.last_error = None
                row.last_latency_ms = int(round(proxy.latency * 1000))
                row.last_checked_at = now
                row.last_success_at = now
                # Persist health even if the surrounding scrape transaction rolls back.
                if self._engine is not None:
                    with self._engine.begin() as conn:
                        conn.execute(
                            update(ProxyEndpoint)
                            .where(ProxyEndpoint.id == row.id)
                            .values(
                                success_count=ProxyEndpoint.success_count + 1,
                                consecutive_failures=0,
                                cooldown_until=None,
                                last_status="ok",
                                last_error=None,
                                last_latency_ms=int(round(proxy.latency * 1000)),
                                last_checked_at=now,
                                last_success_at=now,
                            )
                        )
                elif self._session is not None:
                    self._session.flush()

    def report_failure(self, proxy: Proxy) -> None:
        with self._lock:
            proxy.failures = int(proxy.failures or 0) + 1
            proxy.consecutive_failures = int(proxy.consecutive_failures or 0) + 1
            backoff = min(300.0 * (2 ** min(proxy.consecutive_failures - 1, 4)), 3600.0)
            proxy.cooldown_until = time.time() + backoff
            proxy.last_checked = time.time()
            self.failures += 1
            row = self._row(proxy)
            if row is not None:
                now = utcnow()
                cooldown = datetime.datetime.fromtimestamp(
                    proxy.cooldown_until, tz=datetime.timezone.utc
                )
                row.failure_count = int(row.failure_count or 0) + 1
                row.consecutive_failures = int(row.consecutive_failures or 0) + 1
                row.cooldown_until = cooldown
                row.last_status = "error"
                row.last_error = "Request failed; cooling down before retry."
                row.last_checked_at = now
                row.last_failure_at = now
                if self._engine is not None:
                    with self._engine.begin() as conn:
                        conn.execute(
                            update(ProxyEndpoint)
                            .where(ProxyEndpoint.id == row.id)
                            .values(
                                failure_count=ProxyEndpoint.failure_count + 1,
                                consecutive_failures=ProxyEndpoint.consecutive_failures + 1,
                                cooldown_until=cooldown,
                                last_status="error",
                                last_error="Request failed; cooling down before retry.",
                                last_checked_at=now,
                                last_failure_at=now,
                            )
                        )
                elif self._session is not None:
                    self._session.flush()

    def stats(self) -> Dict[str, int]:
        now = time.time()
        available = [proxy for proxy in self.proxies if proxy.cooldown_until <= now]
        return {
            "total": len(self.proxies),
            "available": len(available),
            "cooling_down": len(self.proxies) - len(available),
            "avg_health": (
                int(round(sum(proxy.health_score for proxy in self.proxies) / len(self.proxies)))
                if self.proxies
                else 0
            ),
        }


def _isolated_tor(config: EgressConfig, isolation_scope: Optional[str]) -> TorConfig:
    tor = config.tor
    if isolation_scope and tor.stream_isolation:
        tor = dataclasses.replace(
            tor, socks_url=isolated_socks_url(tor.socks_url, isolation_scope)
        )
    return tor


def resolve_source_egress(
    session: Session,
    source: Source,
    *,
    sticky: bool = False,
    isolation_scope: Optional[str] = None,
) -> EgressClient:
    mode = (getattr(source, "egress_mode", None) or "tor").lower()
    if mode == "tor" and isolation_scope is None:
        source_id = getattr(source, "id", None)
        isolation_scope = f"source:{source_id}" if source_id else None
    return resolve_egress_mode(
        session,
        mode,
        proxy_selector=getattr(source, "proxy_selector", "") or "",
        sticky=sticky,
        isolation_scope=isolation_scope,
    )


def resolve_egress_mode(
    session: Session,
    mode: Optional[str],
    *,
    proxy_selector: str = "",
    sticky: bool = False,
    isolation_scope: Optional[str] = None,
) -> EgressClient:
    """Build an egress client for an explicit tor/proxies/direct policy."""
    mode = (mode or "tor").lower()
    cfg = EgressConfig.from_env()
    if mode == "tor":
        config = dataclasses.replace(
            cfg,
            mode="tor",
            tor=dataclasses.replace(
                _isolated_tor(cfg, isolation_scope), enabled=True
            ),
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
        proxies = [_proxy_from_row(row, secret) for row in rows]
        if str(proxy_selector or "").strip():
            proxies = [proxy for proxy in proxies if proxy_matches_selector(proxy, proxy_selector)]
            if not proxies:
                raise EgressError(
                    f"No enabled proxy endpoints match proxy selector {proxy_selector!r}."
                )
        rotate_every = 1_000_000_000 if sticky else max(1, int(cfg.proxies.rotate_every))
        config = dataclasses.replace(
            cfg,
            mode="proxies",
            tor=dataclasses.replace(cfg.tor, enabled=False),
            proxies=dataclasses.replace(
                cfg.proxies, enabled=True, sources=[], rotate_every=rotate_every
            ),
            allow_proxy_fallback=False,
            allow_direct_fallback=False,
        )
        pool = StaticProxyPool(
            proxies,
            rows=rows,
            session=session,
            selector=proxy_selector,
        )
        return EgressClient(config, pool=pool)
    raise EgressError(f"Unknown egress mode {mode!r}.")


def _secret() -> str:
    return os.getenv("SESSION_SECRET", "")
