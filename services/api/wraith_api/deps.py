from __future__ import annotations

import hmac
from typing import Any, Dict, Iterator, Optional

from fastapi import Depends, Header, HTTPException, Request
from sqlalchemy.orm import Session

from wraith_core.auth import (
    ROLES,
    ROLE_RANK,
    SESSION_COOKIE,
    effective_permissions,
    normalize_permissions,
    permissions_for_role,
    read_session,
    verify_csrf,
)
from wraith_core.models import AuditEvent, User


def get_session(request: Request) -> Iterator[Session]:
    factory = request.app.state.session_factory
    session = factory()
    try:
        yield session
    finally:
        session.close()


def session_data(request: Request) -> Dict[str, Any]:
    return read_session(
        request.app.state.serializer,
        request.cookies.get(SESSION_COOKIE),
        request.app.state.admin.max_age,
    )


def _is_internal(request: Request) -> bool:
    expected = getattr(request.app.state, "internal_token", "")
    supplied = request.headers.get("X-Internal-Token", "")
    return bool(expected and supplied and hmac.compare_digest(expected, supplied))


def _internal_actor(request: Request) -> Dict[str, Any]:
    """Service calls default to admin; MCP requests carry the token owner's role and permissions."""
    raw_user = request.headers.get("X-Wraith-Actor-User", "").strip()
    raw_role = request.headers.get("X-Wraith-Actor-Role", "").strip()
    if not raw_user or raw_role not in ROLES:
        return {
            "user": "internal",
            "uid": None,
            "role": "admin",
            "permissions": permissions_for_role("admin"),
            "csrf": "internal",
            "internal": True,
        }
    user = raw_user.encode("latin-1").decode("utf-8", "replace")
    raw_permissions = request.headers.get("X-Wraith-Actor-Permissions")
    if raw_permissions is not None:
        try:
            permissions = normalize_permissions(raw_permissions) or []
        except ValueError:
            permissions = []
    else:
        permissions = permissions_for_role(raw_role)
    raw_uid = request.headers.get("X-Wraith-Actor-User-Id", "").strip()
    uid = int(raw_uid) if raw_uid.isdigit() else None
    return {
        "user": user,
        "uid": uid,
        "role": raw_role,
        "permissions": permissions,
        "csrf": "internal",
        "internal": True,
        "actor_authenticated": True,
    }


def require_user(
    request: Request,
    session: Session = Depends(get_session),
) -> Dict[str, Any]:
    if _is_internal(request):
        return _internal_actor(request)
    data = session_data(request)
    if not data.get("user"):
        raise HTTPException(status_code=401, detail="Authentication required.")
    user = None
    if data.get("uid"):
        user = session.get(User, int(data["uid"]))
    if user is None:
        user = session.query(User).filter(User.username == data["user"]).first()
    if user is None or not user.enabled:
        raise HTTPException(status_code=401, detail="Authentication required.")
    return {
        "user": user.username,
        "uid": user.id,
        "role": user.role,
        "permissions": effective_permissions(user),
        "display_name": user.display_name or user.username,
        "csrf": data.get("csrf", ""),
        "internal": False,
    }


def ensure_min_role(actor: Dict[str, Any], role: str) -> None:
    if actor.get("internal") and not actor.get("actor_authenticated"):
        return
    if ROLE_RANK.get(str(actor.get("role") or "viewer"), 0) < ROLE_RANK[role]:
        raise HTTPException(status_code=403, detail=f"Requires {role} role.")


def ensure_permission(actor: Dict[str, Any], permission: str) -> None:
    if actor.get("internal") and not actor.get("actor_authenticated"):
        return
    granted = actor.get("permissions")
    if granted is None:
        granted = permissions_for_role(str(actor.get("role") or "viewer"))
    if permission not in granted:
        raise HTTPException(status_code=403, detail=f"Missing permission: {permission}.")


def require_permission(permission: str, *, csrf: bool = False):
    base = require_csrf if csrf else require_user

    def dependency(actor: Dict[str, Any] = Depends(base)) -> Dict[str, Any]:
        ensure_permission(actor, permission)
        return actor

    return dependency


def require_operator(actor: Dict[str, Any] = Depends(require_user)) -> Dict[str, Any]:
    ensure_min_role(actor, "operator")
    return actor


def require_admin(actor: Dict[str, Any] = Depends(require_user)) -> Dict[str, Any]:
    ensure_min_role(actor, "admin")
    return actor


def record_audit(
    session: Session,
    actor: Optional[Dict[str, Any]],
    action: str,
    entity_type: str = "",
    entity_id: Any = None,
    details: Optional[Dict[str, Any]] = None,
) -> None:
    actor = actor or {}
    session.add(
        AuditEvent(
            actor_id=actor.get("uid") if not actor.get("internal") else None,
            actor_name=str(actor.get("user") or "system")[:100],
            action=action[:80],
            entity_type=entity_type[:40],
            entity_id=(str(entity_id)[:80] if entity_id is not None else None),
            details=details or {},
        )
    )


def require_csrf(
    request: Request,
    data: Dict[str, Any] = Depends(require_user),
    x_csrf_token: Optional[str] = Header(default=None),
) -> Dict[str, Any]:
    if _is_internal(request):
        return _internal_actor(request)
    if not verify_csrf(data, x_csrf_token):
        raise HTTPException(status_code=403, detail="Invalid CSRF token.")
    return data


def require_operator_csrf(
    actor: Dict[str, Any] = Depends(require_csrf),
) -> Dict[str, Any]:
    ensure_min_role(actor, "operator")
    return actor


def require_admin_csrf(
    actor: Dict[str, Any] = Depends(require_csrf),
) -> Dict[str, Any]:
    ensure_min_role(actor, "admin")
    return actor


def require_internal(request: Request, x_internal_token: Optional[str] = Header(default=None)) -> None:
    if not _is_internal(request):
        raise HTTPException(status_code=401, detail="Invalid internal token.")
