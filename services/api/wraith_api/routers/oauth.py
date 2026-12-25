"""OAuth 2.1 authorization server endpoints for remote MCP clients.

MCP clients discover Wraith from the MCP resource metadata, register a public
PKCE client, open the browser authorization page, and sign in with the regular
web session (local password or SSO). The resulting bearer token is a personal
API token linked to that user and inherits their role and per-user permissions.
"""
from __future__ import annotations

import base64
import datetime
import hashlib
import hmac
import html
import json
import os
import secrets
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, parse_qsl, urlencode, urlsplit, urlunsplit

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from wraith_core.auth import (
    PERMISSIONS,
    hash_api_token,
    new_api_token,
    verify_csrf,
)
from wraith_core.models import ApiToken, OAuthClient, OAuthCode, User, Workspace, WorkspaceMember, utcnow
from wraith_core.workspaces import accessible_workspaces, membership_permissions
from wraith_api.deps import get_session, record_audit, session_data


def _expired(value: Optional[datetime.datetime]) -> bool:
    if value is None:
        return False
    if value.tzinfo is None:
        value = value.replace(tzinfo=datetime.timezone.utc)
    return value <= utcnow()


def _public_base(request: Request) -> str:
    configured = os.getenv("WRAITH_PUBLIC_URL", "").strip().rstrip("/")
    if configured:
        return configured
    return str(request.base_url).rstrip("/")


def _oauth_error(status: int, error: str, description: str) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={"error": error, "error_description": description},
        headers={"Cache-Control": "no-store"},
    )


def _valid_redirect_uri(value: str) -> bool:
    try:
        parts = urlsplit(value)
    except Exception:
        return False
    if parts.scheme not in ("https", "http") or not parts.netloc or parts.fragment:
        return False
    host = (parts.hostname or "").lower()
    if parts.scheme == "http" and host not in ("localhost", "127.0.0.1", "::1"):
        return False
    return True


def _redirect_with(uri: str, params: Dict[str, str]) -> str:
    parts = urlsplit(uri)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k not in params]
    query.extend((k, v) for k, v in params.items() if v is not None)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def _pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


async def _read_payload(request: Request) -> Dict[str, Any]:
    raw = await request.body()
    content_type = request.headers.get("content-type", "").lower()
    if "application/json" in content_type:
        try:
            data = json.loads(raw or b"{}")
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}
    parsed = parse_qs(raw.decode("utf-8", "replace"), keep_blank_values=True)
    return {key: values[-1] if values else "" for key, values in parsed.items()}


def _consent_page(
    *,
    client_name: str,
    username: str,
    fields: Dict[str, str],
    csrf_token: str,
    workspaces: List[Dict[str, Any]],
    selected_workspace_id: Optional[int] = None,
) -> str:
    hidden = "".join(
        f'<input type="hidden" name="{html.escape(name)}" value="{html.escape(value)}">'
        for name, value in fields.items()
    )
    safe_client = html.escape(client_name or "MCP client")
    safe_user = html.escape(username)
    options = "".join(
        f'<option value="{int(ws["id"])}"{" selected" if ws["id"] == selected_workspace_id else ""}>'
        f'{html.escape(str(ws["name"]))} ({html.escape(str(ws.get("role") or "member"))})</option>'
        for ws in workspaces
    )
    workspace_picker = (
        f'<label class="field" for="workspace_id">Workspace</label>'
        f'<select id="workspace_id" name="workspace_id">{options}</select>'
        '<p class="hint">The token can access sources, jobs, channels and data in this workspace only. Use a personal token in Settings to allow all workspaces.</p>'
        if len(workspaces) > 1
        else f'<input type="hidden" name="workspace_id" value="{int(workspaces[0]["id"])}">'
        + f'<p class="hint">Workspace: <span class="who">{html.escape(str(workspaces[0]["name"]))}</span></p>'
    )
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Authorize {safe_client} — Wraith</title>
<style>
  :root {{ color-scheme: dark; }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; min-height: 100vh; display: grid; place-items: center; background: #0A1114; color: #e6f0ef;
         font: 15px/1.55 ui-sans-serif, system-ui, -apple-system, "Segoe UI", sans-serif; padding: 24px; }}
  .card {{ width: min(100%, 460px); background: #101a1e; border: 1px solid #1f3238; border-radius: 18px; padding: 28px; }}
  .brand {{ font: 600 12px/1 ui-monospace, SFMono-Regular, Menlo, monospace; letter-spacing: .18em; color: #63e6d5; margin-bottom: 18px; }}
  h1 {{ margin: 0 0 8px; font-size: 22px; }}
  p {{ margin: 0 0 12px; color: #9db1b3; }}
  .who {{ color: #e6f0ef; font-weight: 600; }}
  .field {{ display: block; margin-top: 16px; margin-bottom: 6px; font-size: 13px; color: #c7d6d5; }}
  select {{ width: 100%; border-radius: 10px; padding: 10px 12px; font: inherit; background: #0b1417; color: #e6f0ef; border: 1px solid #2a4047; }}
  .hint {{ margin-top: 6px; font-size: 13px; }}
  .actions {{ display: flex; gap: 10px; margin-top: 22px; }}
  button {{ flex: 1; border-radius: 10px; padding: 11px 14px; font: inherit; cursor: pointer; border: 1px solid #2a4047; background: transparent; color: #e6f0ef; }}
  button.primary {{ background: #63e6d5; border-color: #63e6d5; color: #061214; font-weight: 700; }}
</style>
</head>
<body>
  <main class="card">
    <div class="brand">WRAITH</div>
    <h1>Authorize {safe_client}</h1>
    <p><span class="who">{safe_client}</span> wants to connect to Wraith as <span class="who">{safe_user}</span>.</p>
    <p>It will inherit your role and permissions in the selected workspace, including the ability to inspect pages, manage sources and jobs, and read collected data. You can revoke the token later in Settings.</p>
    <form method="post" action="/api/v1/oauth/authorize">
      {hidden}
      <input type="hidden" name="csrf_token" value="{html.escape(csrf_token)}">
      {workspace_picker}
      <div class="actions">
        <button name="decision" value="deny" type="submit">Cancel</button>
        <button name="decision" value="approve" type="submit" class="primary">Authorize</button>
      </div>
    </form>
  </main>
</body>
</html>"""


def register_oauth_routes(app: FastAPI) -> None:
    def metadata(request: Request) -> Dict[str, Any]:
        public = _public_base(request)
        return {
            "issuer": public,
            "authorization_endpoint": f"{public}/api/v1/oauth/authorize",
            "token_endpoint": f"{public}/api/v1/oauth/token",
            "registration_endpoint": f"{public}/api/v1/oauth/register",
            "grant_types_supported": ["authorization_code"],
            "response_types_supported": ["code"],
            "token_endpoint_auth_methods_supported": ["none"],
            "code_challenge_methods_supported": ["S256"],
            "scopes_supported": list(PERMISSIONS),
            "service_documentation": "https://getwraith.github.io/wraith-website/docs/",
        }

    @app.get("/.well-known/oauth-authorization-server")
    def oauth_metadata_well_known(request: Request):
        return metadata(request)

    @app.get("/api/v1/oauth/metadata")
    def oauth_metadata(request: Request):
        return metadata(request)

    @app.post("/api/v1/oauth/register", status_code=201)
    async def oauth_register(request: Request, session: Session = Depends(get_session)):
        payload = await _read_payload(request)
        raw_uris = payload.get("redirect_uris")
        if isinstance(raw_uris, str):
            raw_uris = [raw_uris]
        if not isinstance(raw_uris, list) or not raw_uris:
            return _oauth_error(400, "invalid_redirect_uri", "redirect_uris must contain at least one URI.")
        redirect_uris: List[str] = []
        for value in raw_uris:
            uri = str(value or "").strip()
            if len(uri) > 500 or not _valid_redirect_uri(uri):
                return _oauth_error(400, "invalid_redirect_uri", "Redirect URIs must be HTTPS (or localhost HTTP) without fragments.")
            if uri not in redirect_uris:
                redirect_uris.append(uri)
        client_name = str(payload.get("client_name") or "MCP client").strip()[:120] or "MCP client"
        client_id = "wraith_client_" + secrets.token_urlsafe(18)
        session.add(OAuthClient(workspace_id=1, client_id=client_id, client_name=client_name, redirect_uris=redirect_uris, created_at=utcnow()))
        session.commit()
        return {
            "client_id": client_id,
            "client_name": client_name,
            "redirect_uris": redirect_uris,
            "grant_types": ["authorization_code"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
        }

    @app.get("/api/v1/oauth/authorize")
    def oauth_authorize(
        request: Request,
        response_type: str = "",
        client_id: str = "",
        redirect_uri: str = "",
        code_challenge: str = "",
        code_challenge_method: str = "S256",
        state: str = "",
        scope: str = "",
        resource: str = "",
        session: Session = Depends(get_session),
    ):
        client = session.scalar(select(OAuthClient).where(OAuthClient.client_id == client_id)) if client_id else None
        if client is None:
            return HTMLResponse("<h1>Invalid OAuth client</h1>", status_code=400)
        if redirect_uri not in (client.redirect_uris or []):
            return HTMLResponse("<h1>Invalid redirect URI</h1>", status_code=400)
        if response_type != "code":
            return RedirectResponse(_redirect_with(redirect_uri, {"error": "unsupported_response_type", "state": state}), status_code=302)
        if not code_challenge or code_challenge_method != "S256":
            return RedirectResponse(_redirect_with(redirect_uri, {"error": "invalid_request", "state": state}), status_code=302)
        data = session_data(request)
        user = session.get(User, int(data["uid"])) if data.get("uid") else None
        if user is None and data.get("user"):
            user = session.scalar(select(User).where(User.username == data["user"]))
        if user is None or not user.enabled:
            next_path = request.url.path + "?" + (request.url.query or "")
            return RedirectResponse("/login?" + urlencode({"next": next_path}), status_code=302)
        fields = {
            "response_type": response_type,
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "code_challenge": code_challenge,
            "code_challenge_method": code_challenge_method,
            "state": state,
            "scope": scope,
        }
        workspace_rows = accessible_workspaces(session, user)
        if not workspace_rows:
            return HTMLResponse("<h1>No workspace is available for this account.</h1>", status_code=403)
        rendered_workspaces = [
            {"id": ws.id, "name": ws.name, "role": member.role}
            for ws, member in workspace_rows
        ]
        return HTMLResponse(
            _consent_page(
                client_name=client.client_name or "MCP client",
                username=user.username,
                fields=fields,
                csrf_token=data.get("csrf", ""),
                workspaces=rendered_workspaces,
                selected_workspace_id=rendered_workspaces[0]["id"],
            )
        )

    @app.post("/api/v1/oauth/authorize")
    async def oauth_authorize_decision(request: Request, session: Session = Depends(get_session)):
        payload = await _read_payload(request)
        client_id = str(payload.get("client_id") or "")
        redirect_uri = str(payload.get("redirect_uri") or "")
        state = str(payload.get("state") or "")
        client = session.scalar(select(OAuthClient).where(OAuthClient.client_id == client_id)) if client_id else None
        if client is None:
            return HTMLResponse("<h1>Invalid OAuth client</h1>", status_code=400)
        if redirect_uri not in (client.redirect_uris or []):
            return HTMLResponse("<h1>Invalid redirect URI</h1>", status_code=400)
        data = session_data(request)
        if not data.get("user"):
            return HTMLResponse("<h1>Please sign in again.</h1>", status_code=401)
        if not verify_csrf(data, str(payload.get("csrf_token") or "")):
            return HTMLResponse("<h1>Invalid CSRF token</h1>", status_code=403)
        user = session.get(User, int(data["uid"])) if data.get("uid") else None
        if user is None and data.get("user"):
            user = session.scalar(select(User).where(User.username == data["user"]))
        if user is None or not user.enabled:
            return HTMLResponse("<h1>Please sign in again.</h1>", status_code=401)
        if str(payload.get("decision") or "") != "approve":
            return RedirectResponse(_redirect_with(redirect_uri, {"error": "access_denied", "state": state}), status_code=302)
        code_challenge = str(payload.get("code_challenge") or "")
        if not code_challenge or str(payload.get("code_challenge_method") or "") != "S256":
            return RedirectResponse(_redirect_with(redirect_uri, {"error": "invalid_request", "state": state}), status_code=302)
        try:
            selected_workspace_id = int(payload.get("workspace_id") or client.workspace_id or 1)
        except (TypeError, ValueError):
            return HTMLResponse("<h1>Invalid workspace</h1>", status_code=400)
        workspace = session.get(Workspace, selected_workspace_id)
        member = session.get(WorkspaceMember, (selected_workspace_id, user.id)) if workspace else None
        if workspace is None or workspace.archived_at is not None or member is None:
            return HTMLResponse("<h1>You do not have access to that workspace.</h1>", status_code=403)
        raw_code = "wraith_code_" + secrets.token_urlsafe(32)
        session.add(
            OAuthCode(
                workspace_id=workspace.id,
                code_hash=hash_api_token(raw_code),
                client_id=client.client_id,
                user_id=user.id,
                redirect_uri=redirect_uri,
                code_challenge=code_challenge,
                scope=str(payload.get("scope") or "")[:300],
                expires_at=utcnow() + datetime.timedelta(minutes=5),
                created_at=utcnow(),
            )
        )
        record_audit(
            session,
            {"uid": user.id, "user": user.username, "workspace_id": workspace.id},
            "oauth.authorize",
            "oauth_client",
            client.client_id,
            {"client_name": client.client_name, "workspace_id": workspace.id},
        )
        session.commit()
        return RedirectResponse(_redirect_with(redirect_uri, {"code": raw_code, "state": state}), status_code=302)

    @app.post("/api/v1/oauth/token")
    async def oauth_token(request: Request, session: Session = Depends(get_session)):
        payload = await _read_payload(request)
        if str(payload.get("grant_type") or "") != "authorization_code":
            return _oauth_error(400, "unsupported_grant_type", "Only authorization_code is supported.")
        raw_code = str(payload.get("code") or "")
        client_id = str(payload.get("client_id") or "")
        redirect_uri = str(payload.get("redirect_uri") or "")
        verifier = str(payload.get("code_verifier") or "")
        if not raw_code or not client_id or not redirect_uri or not (43 <= len(verifier) <= 128):
            return _oauth_error(400, "invalid_request", "Missing or invalid token request fields.")
        record = session.scalar(select(OAuthCode).where(OAuthCode.code_hash == hash_api_token(raw_code)))
        if record is None or record.used_at is not None:
            return _oauth_error(400, "invalid_grant", "Authorization code is invalid or already used.")
        if _expired(record.expires_at):
            return _oauth_error(400, "invalid_grant", "Authorization code has expired.")
        if record.client_id != client_id or record.redirect_uri != redirect_uri:
            return _oauth_error(400, "invalid_grant", "Authorization code does not match this client.")
        try:
            expected = _pkce_challenge(verifier)
        except Exception:
            return _oauth_error(400, "invalid_grant", "Invalid code verifier.")
        if not hmac.compare_digest(expected, record.code_challenge):
            return _oauth_error(400, "invalid_grant", "Invalid code verifier.")
        user = session.get(User, record.user_id)
        if user is None or not user.enabled:
            return _oauth_error(400, "invalid_grant", "User is not available.")
        client = session.scalar(select(OAuthClient).where(OAuthClient.client_id == client_id))
        days = max(1, min(int(os.getenv("WRAITH_OAUTH_TOKEN_DAYS", "30") or 30), 365))
        raw_token, token_hash, prefix = new_api_token()
        now = utcnow()
        record.used_at = now
        session.add(
            ApiToken(
                user_id=user.id,
                workspace_id=record.workspace_id or 1,
                label=f"OAuth: {(client.client_name if client else 'MCP client')}"[:100],
                token_hash=token_hash,
                prefix=prefix,
                role_override=None,
                created_at=now,
                expires_at=now + datetime.timedelta(days=days),
            )
        )
        record_audit(
            session,
            {"uid": user.id, "user": user.username, "workspace_id": record.workspace_id or 1},
            "oauth.token",
            "oauth_client",
            client_id,
            {"client_name": client.client_name if client else "", "workspace_id": record.workspace_id or 1},
        )
        session.commit()
        return JSONResponse(
            status_code=200,
            content={
                "access_token": raw_token,
                "token_type": "Bearer",
                "expires_in": days * 86400,
                "scope": record.scope,
            },
            headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
        )
