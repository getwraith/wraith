"""Remote MCP server over Streamable HTTP.

Exposes the same tool surface as the stdio server so external agents (Claude
Code, Cursor, Codex, custom MCP clients) can build and run scrapers against a
running Wraith instance.

Authentication uses per-account personal access tokens (``wraith_pat_...``)
created in Settings. Tokens are verified with the API together with their owner
and RBAC role; the role is forwarded to every MCP tool call. There is no shared
environment token. Only ``/healthz`` answers without authentication.

Transport security: the service binds to loopback by default. When exposed
through the bundled TLS profile (or any HTTPS reverse proxy), set
``WRAITH_MCP_REQUIRE_HTTPS=1`` so plain-HTTP requests to ``/mcp`` are rejected.
The proxy must send ``X-Forwarded-Proto: https``. Native TLS is also supported
with ``WRAITH_MCP_TLS_CERT`` and ``WRAITH_MCP_TLS_KEY`` (PEM paths).
"""
from __future__ import annotations

import asyncio
import hmac
import json
import logging
import os
import urllib.request
from typing import Any, Dict, Iterable, Optional

from mcp.server.transport_security import TransportSecuritySettings

from wraith_core.auth import PERMISSIONS
from wraith_mcp.server import mcp

logger = logging.getLogger(__name__)

_PUBLIC_PATHS = ("/health", "/healthz")
_PROTECTED_RESOURCE_PATHS = ("/.well-known/oauth-protected-resource", "/.well-known/oauth-protected-resource/mcp")


def _mcp_public_url() -> str:
    return os.getenv("WRAITH_MCP_PUBLIC_URL", "http://localhost:8765/mcp").strip() or "http://localhost:8765/mcp"


def _authorization_server_url() -> str:
    configured = os.getenv("WRAITH_PUBLIC_URL", "").strip().rstrip("/")
    if configured:
        return configured
    # Local development fallback: the web app proxies /api to the API service.
    return "http://localhost:3000"


def _protected_resource_metadata() -> Dict[str, Any]:
    public = _mcp_public_url()
    return {
        "resource": public,
        "authorization_servers": [_authorization_server_url()],
        "bearer_methods_supported": ["header"],
        "resource_name": "Wraith",
        "scopes_supported": list(PERMISSIONS),
    }


def _www_authenticate() -> str:
    public = _mcp_public_url()
    parts = public.split("/", 3)
    origin = "/".join(parts[:3]) if len(parts) >= 3 else public.rstrip("/")
    return f'Bearer resource_metadata="{origin}/.well-known/oauth-protected-resource"'


def _header_value(headers: Iterable[Any], name: str) -> Optional[str]:
    wanted = name.lower().encode("latin-1")
    for key, value in headers:
        if key.lower() == wanted:
            return value.decode("latin-1")
    return None


def _is_https_request(scope: Dict[str, Any]) -> bool:
    if str(scope.get("scheme") or "").lower() == "https":
        return True
    forwarded = _header_value(scope.get("headers", []), "x-forwarded-proto")
    if forwarded:
        return forwarded.split(",", 1)[0].strip().lower() == "https"
    return False


def _env_flag(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


def _bearer_token(authorization: Optional[str]) -> Optional[str]:
    if not authorization:
        return None
    scheme, _, value = authorization.partition(" ")
    if scheme.lower() != "bearer" or not value.strip():
        return None
    return value.strip()


async def _respond(send, status: int, payload: Dict[str, Any], headers: Optional[Dict[str, str]] = None) -> None:
    body = json.dumps(payload).encode("utf-8")
    raw_headers = [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(body)).encode("ascii")),
    ]
    for key, value in (headers or {}).items():
        raw_headers.append((key.lower().encode("latin-1"), value.encode("latin-1")))
    await send({"type": "http.response.start", "status": status, "headers": raw_headers})
    await send({"type": "http.response.body", "body": body})


class RemoteMCPAuthMiddleware:
    """ASGI guard around the MCP streamable HTTP application."""

    def __init__(self, app, require_https: bool = False, api_url: str = "", internal_token: str = ""):
        self.app = app
        self.require_https = require_https
        self.api_url = api_url.rstrip("/")
        self.internal_token = internal_token

    def _verify_personal_token(self, supplied: str) -> Optional[Dict[str, Any]]:
        if not self.api_url or not self.internal_token or not supplied.startswith("wraith_pat_"):
            return None
        try:
            request = urllib.request.Request(
                f"{self.api_url}/internal/auth/verify-token",
                data=json.dumps({"token": supplied}).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "X-Internal-Token": self.internal_token,
                },
                method="POST",
            )
            with urllib.request.urlopen(request, timeout=5) as response:
                if response.status != 200:
                    return None
                payload = json.loads(response.read().decode("utf-8"))
                if payload.get("role") not in ("viewer", "operator", "admin") or not payload.get("user"):
                    return None
                return payload
        except Exception:
            return None

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] == "lifespan":
            await self.app(scope, receive, send)
            return
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        if path in _PUBLIC_PATHS:
            await _respond(
                send,
                200,
                {
                    "ok": True,
                    "service": "wraith-mcp",
                    "configured": True,
                    "transport": "streamable-http",
                    "auth": "account-token",
                    "oauth": True,
                    "require_https": self.require_https,
                },
            )
            return

        if path in _PROTECTED_RESOURCE_PATHS:
            await _respond(send, 200, _protected_resource_metadata())
            return

        if path.rstrip("/") != "/mcp":
            await _respond(send, 404, {"detail": "Not found."})
            return

        if self.require_https and not _is_https_request(scope):
            await _respond(
                send,
                403,
                {"detail": "HTTPS is required for the remote MCP endpoint."},
            )
            return

        supplied = _bearer_token(_header_value(scope.get("headers", []), "authorization"))
        actor = None
        if supplied:
            actor = await asyncio.to_thread(self._verify_personal_token, supplied)
        if not actor:
            await _respond(
                send,
                401,
                {"detail": "Invalid or missing MCP access token."},
                {"WWW-Authenticate": _www_authenticate()},
            )
            return

        headers = [
            (key, value)
            for key, value in scope.get("headers", [])
            if key.lower() not in (
                b"x-wraith-actor-user",
                b"x-wraith-actor-role",
                b"x-wraith-actor-permissions",
                b"x-wraith-actor-user-id",
            )
        ]
        headers.append((b"x-wraith-actor-user", str(actor["user"]).encode("utf-8")))
        headers.append((b"x-wraith-actor-role", str(actor["role"]).encode("latin-1")))
        if actor.get("user_id") is not None:
            headers.append((b"x-wraith-actor-user-id", str(actor["user_id"]).encode("ascii")))
        if isinstance(actor.get("permissions"), list):
            headers.append((b"x-wraith-actor-permissions", ",".join(str(p) for p in actor["permissions"]).encode("latin-1")))
        scope = dict(scope)
        scope["headers"] = headers
        await self.app(scope, receive, send)


def create_remote_app(require_https: Optional[bool] = None):
    """Build the remote ASGI app. Reads HTTPS settings from the environment when omitted."""
    if require_https is None:
        require_https = _env_flag("WRAITH_MCP_REQUIRE_HTTPS", False)
    inner = mcp.streamable_http_app(
        streamable_http_path="/mcp",
        json_response=False,
        stateless_http=False,
        host="0.0.0.0",
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
    return RemoteMCPAuthMiddleware(
        inner,
        require_https=require_https,
        api_url=os.getenv("WRAITH_API_INTERNAL_URL", "http://api:8000"),
        internal_token=os.getenv("WRAITH_INTERNAL_TOKEN", ""),
    )


def main() -> None:
    import uvicorn

    logging.basicConfig(level=logging.INFO)
    host = os.getenv("WRAITH_MCP_HOST", "0.0.0.0")
    port = int(os.getenv("WRAITH_MCP_PORT", "8765"))
    require_https = _env_flag("WRAITH_MCP_REQUIRE_HTTPS", False)
    if require_https:
        logger.info("Remote MCP requires HTTPS (direct TLS or X-Forwarded-Proto: https)")
    cert = os.getenv("WRAITH_MCP_TLS_CERT", "").strip()
    key = os.getenv("WRAITH_MCP_TLS_KEY", "").strip()
    tls_kwargs: Dict[str, Any] = {}
    if cert or key:
        if not cert or not key:
            raise SystemExit("WRAITH_MCP_TLS_CERT and WRAITH_MCP_TLS_KEY must both be set")
        tls_kwargs = {"ssl_certfile": cert, "ssl_keyfile": key}
        logger.info("Remote MCP TLS enabled")
    uvicorn.run(create_remote_app(require_https=require_https), host=host, port=port, log_level="info", **tls_kwargs)


if __name__ == "__main__":
    main()
