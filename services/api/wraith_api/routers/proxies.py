"""Operator-supplied vetted proxy endpoints."""
from __future__ import annotations

import datetime
import re
import time
from typing import Any, Dict, List, Optional

import requests
from fastapi import Depends, FastAPI, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from anonymity.proxy_pool import (
    compute_health_score,
    normalize_tags,
    tags_from_storage,
    tags_to_storage,
)
from wraith_core.models import ProxyEndpoint, utcnow
from wraith_core.secrets import decrypt_secret, encrypt_secret
from wraith_api.deps import (
    ensure_instance_admin,
    ensure_permission,
    get_session,
    record_audit,
    require_csrf,
    require_instance_admin,
    require_permission,
)
from wraith_api.schemas import ProxyIn, ProxyPatch

PROTOCOLS = ("http", "https", "socks5")
COUNTRY_RE = re.compile(r"^[A-Z]{2,3}$")


def _iso(value: Optional[datetime.datetime]) -> Optional[str]:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=datetime.timezone.utc)
    return value.isoformat()


def _timestamp(value: Optional[datetime.datetime]) -> float:
    if value is None:
        return 0.0
    if value.tzinfo is None:
        value = value.replace(tzinfo=datetime.timezone.utc)
    return value.timestamp()


def _proxy_url(proxy: ProxyEndpoint, password: str = "") -> str:
    auth = ""
    if proxy.username:
        auth = requests.utils.quote(proxy.username, safe="")
        if password:
            auth += ":" + requests.utils.quote(password, safe="")
        auth += "@"
    return f"{proxy.protocol}://{auth}{proxy.host}:{proxy.port}"


def _clean_meta(
    provider: Optional[str],
    tags: Any,
    country: Optional[str],
    asn: Optional[str],
) -> Dict[str, str]:
    provider_value = " ".join(str(provider or "").strip().split())[:80]
    country_value = str(country or "").strip().upper()
    if country_value and not COUNTRY_RE.fullmatch(country_value):
        raise HTTPException(status_code=400, detail="Country must be a 2-3 letter code (for example US, DE or EU).")
    asn_value = " ".join(str(asn or "").strip().split())[:80]
    return {
        "provider": provider_value,
        "tags": tags_to_storage(normalize_tags(tags)),
        "country": country_value,
        "asn": asn_value,
    }


def _proxy_public(proxy: ProxyEndpoint) -> Dict[str, Any]:
    successes = int(proxy.success_count or 0)
    failures = int(proxy.failure_count or 0)
    total = successes + failures
    cooldown_ts = _timestamp(proxy.cooldown_until)
    latency_ms = proxy.last_latency_ms
    return {
        "id": proxy.id,
        "name": proxy.name,
        "protocol": proxy.protocol,
        "host": proxy.host,
        "port": proxy.port,
        "username": proxy.username,
        "has_password": bool(proxy.password_enc),
        "enabled": bool(proxy.enabled),
        "provider": getattr(proxy, "provider", "") or "",
        "tags": tags_from_storage(getattr(proxy, "tags", "") or ""),
        "country": getattr(proxy, "country", "") or "",
        "asn": getattr(proxy, "asn", "") or "",
        "last_status": proxy.last_status,
        "last_error": proxy.last_error,
        "last_latency_ms": latency_ms,
        "last_checked_at": _iso(proxy.last_checked_at),
        "last_success_at": _iso(getattr(proxy, "last_success_at", None)),
        "last_failure_at": _iso(getattr(proxy, "last_failure_at", None)),
        "success_count": successes,
        "failure_count": failures,
        "success_rate": round(successes / total, 3) if total else None,
        "consecutive_failures": int(getattr(proxy, "consecutive_failures", 0) or 0),
        "cooldown_until": _iso(getattr(proxy, "cooldown_until", None)),
        "cooldown_active": bool(cooldown_ts and cooldown_ts > time.time()),
        "health_score": compute_health_score(successes, failures, latency_ms, cooldown_ts),
        "created_at": _iso(proxy.created_at),
    }


def _probe_proxy(url: str):
    session = requests.Session()
    session.trust_env = False
    try:
        return session.get(
            "https://ipinfo.io/json",
            proxies={"http": url, "https": url},
            timeout=10,
            headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"},
        )
    finally:
        session.close()


def _validate_proxy_fields(name: str, protocol: str, host: str, port: int) -> None:
    if not name or len(name) > 80:
        raise HTTPException(status_code=400, detail="Proxy name is required and must be 80 characters or fewer.")
    if protocol not in PROTOCOLS:
        raise HTTPException(status_code=400, detail="Protocol must be http, https or socks5.")
    if not host or len(host) > 255 or any(ch in host for ch in " \t\r\n/"):
        raise HTTPException(status_code=400, detail="Proxy host is invalid.")
    try:
        port = int(port)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Proxy port must be a number.")
    if not (0 < port < 65536):
        raise HTTPException(status_code=400, detail="Proxy port must be between 1 and 65535.")


def _summary(proxies: List[ProxyEndpoint]) -> Dict[str, Any]:
    now = time.time()
    enabled = [proxy for proxy in proxies if proxy.enabled]
    cooling = [proxy for proxy in enabled if _timestamp(proxy.cooldown_until) > now]
    scores = [
        compute_health_score(
            int(proxy.success_count or 0),
            int(proxy.failure_count or 0),
            proxy.last_latency_ms,
            _timestamp(proxy.cooldown_until),
            now=now,
        )
        for proxy in enabled
    ]
    return {
        "total": len(proxies),
        "enabled": len(enabled),
        "healthy": sum(1 for proxy in enabled if proxy.last_status == "ok" and _timestamp(proxy.cooldown_until) <= now),
        "cooling_down": len(cooling),
        "unhealthy": sum(1 for proxy in enabled if proxy.last_status == "error"),
        "avg_health": int(round(sum(scores) / len(scores))) if scores else 0,
        "providers": sorted({(proxy.provider or "").strip() for proxy in proxies if (proxy.provider or "").strip()}),
        "countries": sorted({(proxy.country or "").strip() for proxy in proxies if (proxy.country or "").strip()}),
    }


def _instance_proxy_reader(actor: Dict[str, Any] = Depends(require_instance_admin)) -> Dict[str, Any]:
    ensure_permission(actor, "proxies:manage")
    return actor


def _instance_proxy_writer(actor: Dict[str, Any] = Depends(require_csrf)) -> Dict[str, Any]:
    ensure_instance_admin(actor)
    ensure_permission(actor, "proxies:manage")
    return actor


def register_proxy_routes(app: FastAPI) -> None:
    @app.get("/api/v1/proxies")
    def list_proxies(session: Session = Depends(get_session), _=Depends(_instance_proxy_reader)):
        proxies = session.scalars(select(ProxyEndpoint).order_by(ProxyEndpoint.name)).all()
        return {
            "proxies": [_proxy_public(proxy) for proxy in proxies],
            "summary": _summary(proxies),
        }

    @app.post("/api/v1/proxies", status_code=201)
    def create_proxy(
        payload: ProxyIn,
        session: Session = Depends(get_session),
        actor=Depends(_instance_proxy_writer),
    ):
        name = payload.name.strip()
        _validate_proxy_fields(name, payload.protocol, payload.host.strip(), payload.port)
        meta = _clean_meta(payload.provider, payload.tags, payload.country, payload.asn)
        if session.scalar(select(ProxyEndpoint).where(ProxyEndpoint.name == name)):
            raise HTTPException(status_code=409, detail="A proxy with that name already exists.")
        proxy = ProxyEndpoint(
            name=name,
            protocol=payload.protocol,
            host=payload.host.strip(),
            port=int(payload.port),
            username=(payload.username or "").strip() or None,
            password_enc=encrypt_secret(payload.password, app.state.admin.secret) if payload.password else None,
            enabled=bool(payload.enabled),
            provider=meta["provider"],
            tags=meta["tags"],
            country=meta["country"],
            asn=meta["asn"],
            last_status="unknown",
            created_at=utcnow(),
            updated_at=utcnow(),
        )
        session.add(proxy)
        session.flush()
        record_audit(session, actor, "proxy.create", "proxy", proxy.id, {"name": proxy.name, "host": proxy.host, "provider": proxy.provider})
        session.commit()
        session.refresh(proxy)
        return {"proxy": _proxy_public(proxy)}

    @app.patch("/api/v1/proxies/{proxy_id}")
    def update_proxy(
        proxy_id: int,
        payload: ProxyPatch,
        session: Session = Depends(get_session),
        actor=Depends(_instance_proxy_writer),
    ):
        proxy = session.get(ProxyEndpoint, proxy_id)
        if proxy is None:
            raise HTTPException(status_code=404, detail="Proxy not found.")
        name = payload.name.strip() if payload.name is not None else proxy.name
        protocol = payload.protocol if payload.protocol is not None else proxy.protocol
        host = payload.host.strip() if payload.host is not None else proxy.host
        port = int(payload.port) if payload.port is not None else proxy.port
        _validate_proxy_fields(name, protocol, host, port)
        meta = _clean_meta(
            payload.provider if payload.provider is not None else proxy.provider,
            payload.tags if payload.tags is not None else proxy.tags,
            payload.country if payload.country is not None else proxy.country,
            payload.asn if payload.asn is not None else proxy.asn,
        )
        clash = session.scalar(
            select(ProxyEndpoint).where(ProxyEndpoint.name == name, ProxyEndpoint.id != proxy_id)
        )
        if clash:
            raise HTTPException(status_code=409, detail="A proxy with that name exists.")
        endpoint_changed = (protocol, host, port, payload.username if payload.username is not None else proxy.username, bool(payload.password)) != (
            proxy.protocol, proxy.host, proxy.port, proxy.username, False
        )
        proxy.name = name
        proxy.protocol = protocol
        proxy.host = host
        proxy.port = port
        proxy.provider = meta["provider"]
        proxy.tags = meta["tags"]
        proxy.country = meta["country"]
        proxy.asn = meta["asn"]
        if payload.username is not None:
            proxy.username = payload.username.strip() or None
        if payload.password:
            proxy.password_enc = encrypt_secret(payload.password, app.state.admin.secret)
        if payload.enabled is not None:
            proxy.enabled = bool(payload.enabled)
        if endpoint_changed:
            proxy.last_status = "unknown"
            proxy.last_error = None
            proxy.last_latency_ms = None
            proxy.cooldown_until = None
            proxy.consecutive_failures = 0
        proxy.updated_at = utcnow()
        record_audit(session, actor, "proxy.update", "proxy", proxy.id, {"name": proxy.name, "enabled": proxy.enabled})
        session.commit()
        session.refresh(proxy)
        return {"proxy": _proxy_public(proxy)}

    @app.delete("/api/v1/proxies/{proxy_id}")
    def delete_proxy(
        proxy_id: int,
        session: Session = Depends(get_session),
        actor=Depends(_instance_proxy_writer),
    ):
        proxy = session.get(ProxyEndpoint, proxy_id)
        if proxy is None:
            raise HTTPException(status_code=404, detail="Proxy not found.")
        record_audit(session, actor, "proxy.delete", "proxy", proxy.id, {"name": proxy.name})
        session.delete(proxy)
        session.commit()
        return {"ok": True}

    @app.post("/api/v1/proxies/{proxy_id}/test")
    def test_proxy(
        proxy_id: int,
        session: Session = Depends(get_session),
        _=Depends(_instance_proxy_reader),
    ):
        proxy = session.get(ProxyEndpoint, proxy_id)
        if proxy is None:
            raise HTTPException(status_code=404, detail="Proxy not found.")
        password = ""
        url = ""
        now = utcnow()
        try:
            password = decrypt_secret(proxy.password_enc, app.state.admin.secret) if proxy.password_enc else ""
            url = _proxy_url(proxy, password)
            started = time.monotonic()
            response = _probe_proxy(url)
            latency = int((time.monotonic() - started) * 1000)
            if response.status_code != 200:
                raise ValueError(f"Proxy returned HTTP {response.status_code}.")
            info: Dict[str, Any] = {}
            try:
                data = response.json()
                if isinstance(data, dict):
                    info = data
            except Exception:
                info = {}
            proxy.last_status = "ok"
            proxy.last_latency_ms = latency
            proxy.last_error = None
            proxy.last_checked_at = now
            proxy.last_success_at = now
            proxy.success_count = int(proxy.success_count or 0) + 1
            proxy.consecutive_failures = 0
            proxy.cooldown_until = None
            if not (proxy.country or "").strip():
                country = str(info.get("country") or "").strip().upper()
                if COUNTRY_RE.fullmatch(country):
                    proxy.country = country
            if not (proxy.asn or "").strip():
                org = " ".join(str(info.get("org") or "").split())[:80]
                if org:
                    proxy.asn = org
        except Exception as exc:
            message = f"{type(exc).__name__}: {exc}"
            if password:
                message = message.replace(password, "***")
            host_url = f"{proxy.protocol}://{proxy.host}:{proxy.port}"
            message = message.replace(url, host_url)
            proxy.last_status = "error"
            proxy.last_latency_ms = None
            proxy.last_error = message[:300]
            proxy.last_checked_at = now
            proxy.last_failure_at = now
            proxy.failure_count = int(proxy.failure_count or 0) + 1
            proxy.consecutive_failures = int(proxy.consecutive_failures or 0) + 1
            backoff = min(300.0 * (2 ** min(proxy.consecutive_failures - 1, 4)), 3600.0)
            proxy.cooldown_until = now + datetime.timedelta(seconds=backoff)
        session.commit()
        session.refresh(proxy)
        return {"proxy": _proxy_public(proxy)}
