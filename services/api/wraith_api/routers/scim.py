"""Minimal SCIM 2.0 Users endpoint for IdP-driven provisioning and offboarding.

Configure WRAITH_SCIM_TOKEN and point the IdP SCIM connector at `/scim/v2`
with `Authorization: Bearer <token>`. Disabling (`active: false`) or deleting
a SCIM user disables the Wraith account, removes workspace memberships and
hands owned sources/jobs/channels to each workspace owner or admin.
"""
from __future__ import annotations

import hmac
import json
import os
import re
import secrets
from typing import Any, Dict, Optional

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from wraith_core.models import User, WorkspaceMember, utcnow
from wraith_core.workspaces import deprovision_user, ensure_membership, sync_default_membership
from wraith_api.deps import get_session

SCIM_MEDIA = "application/scim+json"
SCIM_USER_SCHEMA = "urn:ietf:params:scim:schemas:core:2.0:User"
SCIM_LIST_SCHEMA = "urn:ietf:params:scim:api:messages:2.0:ListResponse"
SCIM_PATCH_SCHEMA = "urn:ietf:params:scim:api:messages:2.0:PatchOp"


def _scim_response(payload: Dict[str, Any], status_code: int = 200) -> JSONResponse:
    return JSONResponse(payload, status_code=status_code, media_type=SCIM_MEDIA)


def _scim_error(status_code: int, detail: str, scim_type: Optional[str] = None) -> JSONResponse:
    body: Dict[str, Any] = {
        "schemas": ["urn:ietf:params:scim:api:messages:2.0:Error"],
        "status": str(status_code),
        "detail": detail,
    }
    if scim_type:
        body["scimType"] = scim_type
    return _scim_response(body, status_code)


def _scim_configured_token() -> str:
    return os.getenv("WRAITH_SCIM_TOKEN", "").strip()


def _authorize_scim(request: Request) -> Optional[JSONResponse]:
    expected = _scim_configured_token()
    if not expected:
        return _scim_error(404, "SCIM provisioning is not configured.")
    supplied = request.headers.get("Authorization", "")
    scheme, _, value = supplied.partition(" ")
    if scheme.lower() != "bearer" or not value.strip() or not hmac.compare_digest(expected, value.strip()):
        return _scim_error(401, "Invalid SCIM bearer token.")
    return None


def _user_resource(user: User) -> Dict[str, Any]:
    base = str(os.getenv("WRAITH_PUBLIC_URL", "").strip().rstrip("/"))
    data: Dict[str, Any] = {
        "schemas": [SCIM_USER_SCHEMA],
        "id": str(user.id),
        "externalId": str(user.id),
        "userName": user.username,
        "displayName": user.display_name or user.username,
        "active": bool(user.enabled),
        "meta": {
            "resourceType": "User",
            "created": user.created_at.isoformat() if user.created_at else None,
            "lastModified": (user.last_login_at or user.created_at).isoformat() if (user.last_login_at or user.created_at) else None,
            "location": f"{base}/scim/v2/Users/{user.id}" if base else f"/scim/v2/Users/{user.id}",
        },
    }
    if user.email:
        data["emails"] = [{"value": user.email, "primary": True}]
    return data


def _extract_username(resource: Dict[str, Any]) -> str:
    username = str(resource.get("userName") or "").strip()[:80]
    if not username:
        emails = resource.get("emails") or []
        if isinstance(emails, list) and emails and isinstance(emails[0], dict):
            username = str(emails[0].get("value") or "").split("@")[0].strip()[:80]
    if not username:
        raise ValueError("userName is required.")
    return username


def _extract_email(resource: Dict[str, Any]) -> Optional[str]:
    emails = resource.get("emails") or []
    if isinstance(emails, list):
        for entry in emails:
            if isinstance(entry, dict) and entry.get("value"):
                return str(entry["value"]).strip()[:200] or None
    return None


def _apply_active(session: Session, user: User, active: bool, actor: Dict[str, Any]) -> None:
    if active:
        user.enabled = True
        if session.get(WorkspaceMember, (1, user.id)) is None:
            sync_default_membership(session, user)
        return
    if user.enabled or session.scalar(select(WorkspaceMember).where(WorkspaceMember.user_id == user.id).limit(1)) is not None:
        deprovision_user(session, user, actor=actor, reason="scim_deprovision")


def _patch_operations(payload: Dict[str, Any]) -> list[Dict[str, Any]]:
    operations = payload.get("Operations")
    if not isinstance(operations, list) or not operations:
        raise ValueError("Operations must be a non-empty list.")
    return [op for op in operations if isinstance(op, dict)]


def _active_from_patch(operations: list[Dict[str, Any]]) -> Optional[bool]:
    active: Optional[bool] = None
    for operation in operations:
        path = str(operation.get("path") or "").strip().lower()
        value = operation.get("value")
        if path in ("active", "urn:ietf:params:scim:schemas:core:2.0:user:active"):
            active = bool(value) if not isinstance(value, str) else value.strip().lower() in ("true", "1", "yes")
        elif not path and isinstance(value, dict):
            for key, item in value.items():
                if str(key).lower() == "active":
                    active = bool(item) if not isinstance(item, str) else item.strip().lower() in ("true", "1", "yes")
    return active


def register_scim_routes(app: FastAPI) -> None:
    @app.get("/scim/v2/ServiceProviderConfig")
    def scim_config(request: Request):
        denied = _authorize_scim(request)
        if denied is not None:
            return denied
        base = str(os.getenv("WRAITH_PUBLIC_URL", "").strip().rstrip("/"))
        return _scim_response({
            "schemas": ["urn:ietf:params:scim:schemas:core:2.0:ServiceProviderConfig"],
            "patch": {"supported": True},
            "filter": {"supported": True, "maxResults": 200},
            "bulk": {"supported": False, "maxOperations": 0, "maxPayloadSize": 0},
            "changePassword": {"supported": False},
            "sort": {"supported": False},
            "etag": {"supported": False},
            "authenticationSchemes": [{
                "type": "oauthbearertoken",
                "name": "Bearer token",
                "description": "WRAITH_SCIM_TOKEN",
                "primary": True,
            }],
            "meta": {"resourceType": "ServiceProviderConfig", "location": f"{base}/scim/v2/ServiceProviderConfig" if base else "/scim/v2/ServiceProviderConfig"},
        })

    @app.get("/scim/v2/Users")
    def scim_list_users(request: Request, filter: Optional[str] = None, startIndex: int = 1, count: int = 100, session: Session = Depends(get_session)):
        denied = _authorize_scim(request)
        if denied is not None:
            return denied
        start_index = max(1, int(startIndex))
        limit = max(0, min(int(count), 200))
        query = select(User).order_by(User.id)
        filter_text = str(filter or "").strip()
        if filter_text:
            match = re.fullmatch(r'userName\s+eq\s+"([^"]+)"', filter_text, flags=re.IGNORECASE)
            if not match:
                return _scim_error(400, "Only userName eq \"value\" filters are supported.", "invalidFilter")
            query = query.where(func.lower(User.username) == match.group(1).strip().lower())
        total = int(session.scalar(select(func.count()).select_from(query.subquery())) or 0)
        users = session.scalars(query.offset(start_index - 1).limit(limit)).all()
        return _scim_response({
            "schemas": [SCIM_LIST_SCHEMA],
            "totalResults": total,
            "startIndex": start_index,
            "itemsPerPage": len(users),
            "Resources": [_user_resource(user) for user in users],
        })

    @app.get("/scim/v2/Users/{user_id}")
    def scim_get_user(user_id: int, request: Request, session: Session = Depends(get_session)):
        denied = _authorize_scim(request)
        if denied is not None:
            return denied
        user = session.get(User, user_id)
        if user is None:
            return _scim_error(404, "User not found.")
        return _scim_response(_user_resource(user))

    @app.post("/scim/v2/Users", status_code=201)
    async def scim_create_user(request: Request, session: Session = Depends(get_session)):
        denied = _authorize_scim(request)
        if denied is not None:
            return denied
        try:
            payload = json.loads((await request.body()) or b"{}")
            if not isinstance(payload, dict):
                raise ValueError("Request body must be a JSON object.")
            username = _extract_username(payload)
        except (ValueError, json.JSONDecodeError) as exc:
            return _scim_error(400, f"Invalid SCIM user payload: {exc}", "invalidValue")
        existing = session.scalar(select(User).where(func.lower(User.username) == username.lower()))
        if existing is not None:
            return _scim_error(409, "A user with that userName already exists.", "uniqueness")
        active = payload.get("active", True)
        active_value = bool(active) if not isinstance(active, str) else active.strip().lower() in ("true", "1", "yes")
        user = User(
            username=username,
            display_name=str(payload.get("displayName") or username)[:120],
            email=_extract_email(payload),
            password_hash=None,
            role="viewer",
            permissions=None,
            enabled=active_value,
            auth_source="scim",
            group_names=[],
            created_at=utcnow(),
        )
        session.add(user)
        session.flush()
        if active_value:
            ensure_membership(session, 1, user.id, role="viewer")
        session.commit()
        session.refresh(user)
        return _scim_response(_user_resource(user), 201)

    @app.api_route("/scim/v2/Users/{user_id}", methods=["PATCH", "PUT"])
    async def scim_update_user(user_id: int, request: Request, session: Session = Depends(get_session)):
        denied = _authorize_scim(request)
        if denied is not None:
            return denied
        user = session.get(User, user_id)
        if user is None:
            return _scim_error(404, "User not found.")
        try:
            payload = json.loads((await request.body()) or b"{}")
            if not isinstance(payload, dict):
                raise ValueError("Request body must be a JSON object.")
            if request.method == "PUT":
                active = payload.get("active")
                active_value = True if active is None else (bool(active) if not isinstance(active, str) else active.strip().lower() in ("true", "1", "yes"))
                display = payload.get("displayName")
                email = _extract_email(payload)
                if display is not None:
                    user.display_name = str(display)[:120] or user.username
                if email is not None:
                    user.email = email
                _apply_active(session, user, active_value, {"user": "scim", "uid": None})
            else:
                operations = _patch_operations(payload)
                active = _active_from_patch(operations)
                if active is not None:
                    _apply_active(session, user, active, {"user": "scim", "uid": None})
                for operation in operations:
                    path = str(operation.get("path") or "").strip().lower()
                    value = operation.get("value")
                    if path == "displayname" and value is not None:
                        user.display_name = str(value)[:120] or user.username
                    elif path == "name" and isinstance(value, dict):
                        formatted = value.get("formatted") or value.get("givenName")
                        if formatted:
                            user.display_name = str(formatted)[:120]
                    elif path == "username" and value is not None:
                        candidate = str(value).strip()[:80]
                        if candidate and candidate.lower() != user.username.lower():
                            clash = session.scalar(select(User).where(func.lower(User.username) == candidate.lower(), User.id != user.id))
                            if clash is not None:
                                raise ValueError("A user with that userName already exists.")
                            user.username = candidate
        except (ValueError, json.JSONDecodeError) as exc:
            return _scim_error(400, f"Invalid SCIM patch payload: {exc}", "invalidValue")
        session.commit()
        session.refresh(user)
        return _scim_response(_user_resource(user))

    @app.delete("/scim/v2/Users/{user_id}", status_code=204)
    def scim_delete_user(user_id: int, request: Request, session: Session = Depends(get_session)):
        denied = _authorize_scim(request)
        if denied is not None:
            return denied
        user = session.get(User, user_id)
        if user is None:
            return _scim_error(404, "User not found.")
        _apply_active(session, user, False, {"user": "scim", "uid": None})
        session.commit()
        return JSONResponse({}, status_code=204, media_type=SCIM_MEDIA)
