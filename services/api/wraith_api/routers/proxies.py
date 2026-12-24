"""Operator-supplied vetted proxy endpoints."""
from __future__ import annotations

import time
from typing import Any, Dict

import requests
from fastapi import Depends, FastAPI, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from wraith_core.models import ProxyEndpoint, utcnow
from wraith_core.secrets import decrypt_secret, encrypt_secret
from wraith_api.deps import get_session, record_audit, require_permission
from wraith_api.schemas import ProxyIn, ProxyPatch

PROTOCOLS = ("http", "https", "socks5")


def _proxy_url(proxy: ProxyEndpoint, password: str = "") -> str:
    auth = ""
    if proxy.username:
        auth = requests.utils.quote(proxy.username, safe="")
        if password:
            auth += ":" + requests.utils.quote(password, safe="")
        auth += "@"
    return f"{proxy.protocol}://{auth}{proxy.host}:{proxy.port}"


def _proxy_public(proxy: ProxyEndpoint) -> Dict[str, Any]:
    return {
        "id": proxy.id,
        "name": proxy.name,
        "protocol": proxy.protocol,
        "host": proxy.host,
        "port": proxy.port,
        "username": proxy.username,
        "has_password": bool(proxy.password_enc),
        "enabled": bool(proxy.enabled),
        "last_status": proxy.last_status,
        "last_error": proxy.last_error,
        "last_latency_ms": proxy.last_latency_ms,
        "last_checked_at": proxy.last_checked_at.isoformat() if proxy.last_checked_at else None,
        "created_at": proxy.created_at.isoformat() if proxy.created_at else None,
    }


def _probe_proxy(url: str):
    session = requests.Session()
    session.trust_env = False
    try:
        return session.get(
            "https://api.ipify.org?format=json",
            proxies={"http": url, "https": url},
            timeout=10,
            headers={"User-Agent": "Mozilla/5.0"},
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


def register_proxy_routes(app: FastAPI) -> None:
    @app.get("/api/v1/proxies")
    def list_proxies(session: Session = Depends(get_session), _=Depends(require_permission("proxies:manage"))):
        proxies = session.scalars(select(ProxyEndpoint).order_by(ProxyEndpoint.name)).all()
        return {"proxies": [_proxy_public(proxy) for proxy in proxies]}

    @app.post("/api/v1/proxies", status_code=201)
    def create_proxy(
        payload: ProxyIn,
        session: Session = Depends(get_session),
        actor=Depends(require_permission("proxies:manage", csrf=True)),
    ):
        name = payload.name.strip()
        _validate_proxy_fields(name, payload.protocol, payload.host.strip(), payload.port)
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
            last_status="unknown",
            created_at=utcnow(),
            updated_at=utcnow(),
        )
        session.add(proxy)
        session.flush()
        record_audit(session, actor, "proxy.create", "proxy", proxy.id, {"name": proxy.name, "host": proxy.host})
        session.commit()
        session.refresh(proxy)
        return {"proxy": _proxy_public(proxy)}

    @app.patch("/api/v1/proxies/{proxy_id}")
    def update_proxy(
        proxy_id: int,
        payload: ProxyPatch,
        session: Session = Depends(get_session),
        actor=Depends(require_permission("proxies:manage", csrf=True)),
    ):
        proxy = session.get(ProxyEndpoint, proxy_id)
        if proxy is None:
            raise HTTPException(status_code=404, detail="Proxy not found.")
        name = payload.name.strip() if payload.name is not None else proxy.name
        protocol = payload.protocol if payload.protocol is not None else proxy.protocol
        host = payload.host.strip() if payload.host is not None else proxy.host
        port = int(payload.port) if payload.port is not None else proxy.port
        _validate_proxy_fields(name, protocol, host, port)
        clash = session.scalar(
            select(ProxyEndpoint).where(ProxyEndpoint.name == name, ProxyEndpoint.id != proxy_id)
        )
        if clash:
            raise HTTPException(status_code=409, detail="A proxy with that name already exists.")
        proxy.name = name
        proxy.protocol = protocol
        proxy.host = host
        proxy.port = port
        if payload.username is not None:
            proxy.username = payload.username.strip() or None
        if payload.password:
            proxy.password_enc = encrypt_secret(payload.password, app.state.admin.secret)
        if payload.enabled is not None:
            proxy.enabled = bool(payload.enabled)
        proxy.last_status = "unknown"
        proxy.last_error = None
        proxy.updated_at = utcnow()
        record_audit(session, actor, "proxy.update", "proxy", proxy.id, {"name": proxy.name, "enabled": proxy.enabled})
        session.commit()
        session.refresh(proxy)
        return {"proxy": _proxy_public(proxy)}

    @app.delete("/api/v1/proxies/{proxy_id}")
    def delete_proxy(
        proxy_id: int,
        session: Session = Depends(get_session),
        actor=Depends(require_permission("proxies:manage", csrf=True)),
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
        _=Depends(require_permission("proxies:manage")),
    ):
        proxy = session.get(ProxyEndpoint, proxy_id)
        if proxy is None:
            raise HTTPException(status_code=404, detail="Proxy not found.")
        password = ""
        url = ""
        try:
            password = decrypt_secret(proxy.password_enc, app.state.admin.secret) if proxy.password_enc else ""
            url = _proxy_url(proxy, password)
            started = time.monotonic()
            response = _probe_proxy(url)
            latency = int((time.monotonic() - started) * 1000)
            if response.status_code != 200:
                raise ValueError(f"Proxy returned HTTP {response.status_code}.")
            proxy.last_status = "ok"
            proxy.last_latency_ms = latency
            proxy.last_error = None
        except Exception as exc:
            message = f"{type(exc).__name__}: {exc}"
            if password:
                message = message.replace(password, "***")
            host_url = f"{proxy.protocol}://{proxy.host}:{proxy.port}"
            message = message.replace(url, host_url)
            proxy.last_status = "error"
            proxy.last_latency_ms = None
            proxy.last_error = message[:300]
        proxy.last_checked_at = utcnow()
        session.commit()
        session.refresh(proxy)
        return {"proxy": _proxy_public(proxy)}
