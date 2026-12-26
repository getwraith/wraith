from __future__ import annotations

import hmac
from typing import Any, Dict, Iterator, Optional

from fastapi import Depends, Header, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from wraith_core.auth import (
    ROLES,
    ROLE_RANK,
    SESSION_COOKIE,
    intersect_permissions,
    normalize_permissions,
    permissions_for_role,
    read_session,
    verify_csrf,
)
from wraith_core.models import AuditEvent, User, Workspace, WorkspaceMember
from wraith_core.setup import ensure_workspace
from wraith_core.workspaces import (
    DEFAULT_WORKSPACE_ID,
    accessible_workspaces,
    membership_permissions,
    sync_default_membership,
)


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
            "instance_role": "admin",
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
        "instance_role": None,
        "permissions": permissions,
        "csrf": "internal",
        "internal": True,
        "actor_authenticated": True,
    }


def requested_workspace_key(request: Request) -> Optional[str]:
    """Resolve the workspace selector from path rewrite, header, or query."""
    state_key = getattr(request.state, "workspace_key", None)
    if state_key:
        return str(state_key)
    header = request.headers.get("X-Wraith-Workspace") or request.headers.get("X-Wraith-Workspace-Id")
    if header and header.strip():
        return header.strip()
    query = request.query_params.get("workspace_id") or request.query_params.get("workspace")
    if query and str(query).strip():
        return str(query).strip()
    return None


def _lookup_workspace(session: Session, key: Optional[str]) -> Optional[Workspace]:
    if not key:
        return ensure_workspace(session)
    raw = str(key).strip()
    if raw.isdigit():
        workspace = session.get(Workspace, int(raw))
        if workspace is not None:
            return workspace
        return None
    return session.scalar(select(Workspace).where(Workspace.slug == raw))


def _internal_workspace_actor(request: Request, session: Session, actor: Dict[str, Any]) -> Dict[str, Any]:
    ensure_workspace(session)
    key = requested_workspace_key(request)
    workspace = _lookup_workspace(session, key) if key else session.get(Workspace, DEFAULT_WORKSPACE_ID)
    if workspace is None:
        raise HTTPException(status_code=404, detail="Workspace not found.")
    if workspace.archived_at is not None:
        raise HTTPException(status_code=403, detail="This workspace is archived.")
    actor = dict(actor)
    actor.update({
        "workspace_id": workspace.id,
        "workspace_slug": workspace.slug,
        "workspace_name": workspace.name,
    })
    uid = actor.get("uid")
    user = session.get(User, uid) if uid else None
    if user is not None:
        actor["instance_role"] = user.role
        if not user.enabled:
            raise HTTPException(status_code=401, detail="Authentication required.")
        member = session.get(WorkspaceMember, (workspace.id, user.id))
        if member is None:
            raise HTTPException(status_code=403, detail="You do not have access to this workspace.")
        member_role = member.role
        member_permissions = membership_permissions(member)
        if actor.get("actor_authenticated"):
            # The forwarded MCP token may narrow the member's role/permissions,
            # but can never widen them.
            forwarded_role = str(actor.get("role") or "viewer")
            if ROLE_RANK.get(forwarded_role, 0) < ROLE_RANK.get(member_role, 0):
                actor["role"] = forwarded_role
            else:
                actor["role"] = member_role
            forwarded_permissions = actor.get("permissions")
            if forwarded_permissions is None:
                forwarded_permissions = permissions_for_role(forwarded_role)
            actor["permissions"] = intersect_permissions(member_permissions, forwarded_permissions)
        else:
            actor["role"] = member_role
            actor["permissions"] = member_permissions
    return actor


def require_user(
    request: Request,
    session: Session = Depends(get_session),
) -> Dict[str, Any]:
    if _is_internal(request):
        return _internal_workspace_actor(request, session, _internal_actor(request))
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
    ensure_workspace(session)
    key = requested_workspace_key(request)
    workspace: Optional[Workspace]
    member: Optional[WorkspaceMember] = None
    if key:
        workspace = _lookup_workspace(session, key)
        if workspace is None:
            raise HTTPException(status_code=404, detail="Workspace not found.")
        if workspace.archived_at is not None:
            raise HTTPException(status_code=403, detail="This workspace is archived.")
    else:
        # Default to the singleton workspace when the user belongs to it;
        # otherwise use their first accessible workspace.
        default = session.get(Workspace, DEFAULT_WORKSPACE_ID)
        default_member = session.get(WorkspaceMember, (DEFAULT_WORKSPACE_ID, user.id)) if default else None
        if default is not None and default.archived_at is None and (default_member is not None or default.owner_id == user.id):
            workspace = default
        else:
            options = accessible_workspaces(session, user)
            if not options:
                raise HTTPException(status_code=403, detail="You do not have access to any workspace.")
            workspace, member = options[0]
    if member is None:
        member = session.get(WorkspaceMember, (workspace.id, user.id))
    if member is None:
        raise HTTPException(status_code=403, detail="You do not have access to this workspace.")
    return {
        "user": user.username,
        "uid": user.id,
        "role": member.role,
        "instance_role": user.role,
        "permissions": membership_permissions(member),
        "display_name": user.display_name or user.username,
        "csrf": data.get("csrf", ""),
        "internal": False,
        "workspace_id": workspace.id,
        "workspace_slug": workspace.slug,
        "workspace_name": workspace.name,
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


def ensure_instance_admin(actor: Dict[str, Any]) -> None:
    """Instance-wide operations stay with instance admins, not delegated workspace admins."""
    if actor.get("internal") and not actor.get("actor_authenticated"):
        return
    if actor.get("instance_role") != "admin":
        raise HTTPException(status_code=403, detail="Requires an instance admin.")


def require_instance_admin(actor: Dict[str, Any] = Depends(require_user)) -> Dict[str, Any]:
    ensure_instance_admin(actor)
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
    workspace_id = actor.get("workspace_id") if isinstance(actor.get("workspace_id"), int) else DEFAULT_WORKSPACE_ID
    session.add(
        AuditEvent(
            workspace_id=workspace_id,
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
        return data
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
