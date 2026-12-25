"""Workspace CRUD and membership management routes."""
from __future__ import annotations

import re
from typing import Any, Dict, Optional

from fastapi import Depends, FastAPI, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from wraith_core.auth import ROLES, normalize_permissions
from wraith_core.models import User, Workspace, WorkspaceMember, utcnow
from wraith_core.workspaces import (
    accessible_workspaces,
    membership_permissions,
    purge_workspace,
    unique_workspace_slug,
    workspace_member_public,
    workspace_public,
)
from wraith_api.deps import (
    get_session,
    record_audit,
    require_csrf,
    require_user,
)
from wraith_api.presenters import iso
from wraith_api.schemas import WorkspaceIn, WorkspaceMemberIn, WorkspaceMemberPatch, WorkspacePatch

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,59}$")


def _clean_name(value: str) -> str:
    name = str(value or "").strip()
    if not name or len(name) > 80:
        raise HTTPException(status_code=400, detail="Workspace name is required and must be 80 characters or fewer.")
    return name


def _clean_slug(value: str) -> str:
    slug = str(value or "").strip().lower()
    if not _SLUG_RE.fullmatch(slug):
        raise HTTPException(status_code=400, detail="Workspace slug must use lowercase letters, numbers and dashes (max 60 characters).")
    return slug


def _member_access(session: Session, actor: Dict[str, Any], workspace_id: int, permission: Optional[str] = None, *, admin: bool = False) -> tuple[Workspace, Optional[WorkspaceMember]]:
    workspace = session.get(Workspace, workspace_id)
    if workspace is None:
        raise HTTPException(status_code=404, detail="Workspace not found.")
    if actor.get("internal") and not actor.get("actor_authenticated") and not actor.get("uid"):
        return workspace, None
    uid = actor.get("uid")
    member = session.get(WorkspaceMember, (workspace.id, uid)) if isinstance(uid, int) else None
    if member is None and workspace.owner_id is not None and workspace.owner_id == uid:
        member = WorkspaceMember(workspace_id=workspace.id, user_id=uid, role="admin", permissions=None, created_at=utcnow())
        session.add(member)
        session.flush()
    if member is None:
        raise HTTPException(status_code=403, detail="You do not have access to this workspace.")
    if admin and member.role != "admin":
        raise HTTPException(status_code=403, detail="Requires workspace admin role.")
    if permission and permission not in membership_permissions(member):
        raise HTTPException(status_code=403, detail=f"Missing permission: {permission}.")
    return workspace, member


def _actor_for_workspace(actor: Dict[str, Any], workspace: Workspace, member: Optional[WorkspaceMember]) -> Dict[str, Any]:
    return {
        **actor,
        "workspace_id": workspace.id,
        "workspace_slug": workspace.slug,
        "workspace_name": workspace.name,
        "role": member.role if member is not None else actor.get("role", "admin"),
        "permissions": membership_permissions(member) if member is not None else actor.get("permissions", []),
    }


def register_workspace_routes(app: FastAPI) -> None:
    @app.get("/api/v1/workspaces")
    def list_workspaces(
        include_archived: bool = False,
        session: Session = Depends(get_session),
        actor: Dict[str, Any] = Depends(require_user),
    ):
        if actor.get("internal") and not actor.get("uid"):
            workspaces = session.scalars(select(Workspace).order_by(Workspace.id)).all()
            if not include_archived:
                workspaces = [ws for ws in workspaces if ws.archived_at is None]
            return {"workspaces": [workspace_public(ws) for ws in workspaces], "active_workspace_id": actor.get("workspace_id")}
        user = session.get(User, int(actor["uid"]))
        if user is None or not user.enabled:
            raise HTTPException(status_code=401, detail="Authentication required.")
        rows = accessible_workspaces(session, user, include_archived=include_archived)
        session.commit()
        return {
            "workspaces": [workspace_public(ws, member) for ws, member in rows],
            "active_workspace_id": actor.get("workspace_id"),
        }

    @app.post("/api/v1/workspaces", status_code=201)
    def create_workspace(
        payload: WorkspaceIn,
        session: Session = Depends(get_session),
        actor: Dict[str, Any] = Depends(require_csrf),
    ):
        if not isinstance(actor.get("uid"), int) or actor.get("internal"):
            raise HTTPException(status_code=400, detail="Workspaces can only be created from a signed-in user account.")
        name = _clean_name(payload.name)
        if payload.slug:
            slug = _clean_slug(payload.slug)
            if session.scalar(select(Workspace).where(Workspace.slug == slug)):
                raise HTTPException(status_code=409, detail="A workspace with that slug already exists.")
        else:
            slug = unique_workspace_slug(session, name)
        now = utcnow()
        workspace = Workspace(name=name, slug=slug, owner_id=actor["uid"], created_at=now, updated_at=now)
        session.add(workspace)
        session.flush()
        member = WorkspaceMember(workspace_id=workspace.id, user_id=actor["uid"], role="admin", permissions=None, created_at=now)
        session.add(member)
        record_audit(session, _actor_for_workspace(actor, workspace, member), "workspace.create", "workspace", workspace.id, {"name": workspace.name, "slug": workspace.slug})
        session.commit()
        session.refresh(workspace)
        return {"workspace": workspace_public(workspace, member)}

    @app.get("/api/v1/workspaces/{workspace_id}")
    def get_workspace(
        workspace_id: int,
        session: Session = Depends(get_session),
        actor: Dict[str, Any] = Depends(require_user),
    ):
        workspace, member = _member_access(session, actor, workspace_id, "workspace:read")
        return {"workspace": workspace_public(workspace, member)}

    @app.patch("/api/v1/workspaces/{workspace_id}")
    def update_workspace(
        workspace_id: int,
        payload: WorkspacePatch,
        session: Session = Depends(get_session),
        actor: Dict[str, Any] = Depends(require_csrf),
    ):
        workspace, member = _member_access(session, actor, workspace_id, admin=True)
        if workspace.archived_at is not None:
            raise HTTPException(status_code=409, detail="Restore this workspace before editing it.")
        if payload.name is not None:
            workspace.name = _clean_name(payload.name)
        if payload.slug is not None:
            slug = _clean_slug(payload.slug)
            clash = session.scalar(select(Workspace).where(Workspace.slug == slug, Workspace.id != workspace.id))
            if clash:
                raise HTTPException(status_code=409, detail="A workspace with that slug already exists.")
            workspace.slug = slug
        workspace.updated_at = utcnow()
        record_audit(session, _actor_for_workspace(actor, workspace, member), "workspace.update", "workspace", workspace.id, {"name": workspace.name, "slug": workspace.slug})
        session.commit()
        session.refresh(workspace)
        return {"workspace": workspace_public(workspace, member)}

    @app.delete("/api/v1/workspaces/{workspace_id}")
    def delete_workspace(
        workspace_id: int,
        permanent: bool = False,
        session: Session = Depends(get_session),
        actor: Dict[str, Any] = Depends(require_csrf),
    ):
        workspace = session.get(Workspace, workspace_id)
        if workspace is None:
            raise HTTPException(status_code=404, detail="Workspace not found.")
        if permanent:
            # Permanent deletion is an instance-level operation.
            if not (actor.get("internal") and not actor.get("actor_authenticated")) and (actor.get("instance_role") != "admin" and not actor.get("internal")):
                raise HTTPException(status_code=403, detail="Permanent workspace deletion requires an instance admin.")
            active_count = int(session.scalar(select(func.count()).select_from(Workspace).where(Workspace.archived_at.is_(None))) or 0)
            if workspace.archived_at is None and active_count <= 1:
                raise HTTPException(status_code=409, detail="Cannot permanently delete your only active workspace.")
            purge_workspace(session, workspace)
            session.commit()
            return {"ok": True, "deleted": True, "workspace_id": workspace_id}
        workspace, member = _member_access(session, actor, workspace_id, admin=True)
        if workspace.archived_at is not None:
            raise HTTPException(status_code=409, detail="This workspace is already archived.")
        if isinstance(actor.get("uid"), int):
            accessible = accessible_workspaces(session, session.get(User, actor["uid"]))
            if len(accessible) <= 1:
                raise HTTPException(status_code=409, detail="Create another workspace before archiving your only workspace.")
        workspace.archived_at = utcnow()
        workspace.updated_at = utcnow()
        record_audit(session, _actor_for_workspace(actor, workspace, member), "workspace.archive", "workspace", workspace.id, {"name": workspace.name})
        session.commit()
        return {"ok": True, "archived": True, "workspace": workspace_public(workspace, member)}

    @app.post("/api/v1/workspaces/{workspace_id}/restore")
    def restore_workspace(
        workspace_id: int,
        session: Session = Depends(get_session),
        actor: Dict[str, Any] = Depends(require_csrf),
    ):
        workspace, member = _member_access(session, actor, workspace_id, admin=True)
        if workspace.archived_at is None:
            return {"ok": True, "workspace": workspace_public(workspace, member)}
        workspace.archived_at = None
        workspace.updated_at = utcnow()
        record_audit(session, _actor_for_workspace(actor, workspace, member), "workspace.restore", "workspace", workspace.id, {"name": workspace.name})
        session.commit()
        session.refresh(workspace)
        return {"ok": True, "workspace": workspace_public(workspace, member)}

    # -- members -----------------------------------------------------
    @app.get("/api/v1/workspaces/{workspace_id}/members")
    def list_workspace_members(
        workspace_id: int,
        session: Session = Depends(get_session),
        actor: Dict[str, Any] = Depends(require_user),
    ):
        workspace, _ = _member_access(session, actor, workspace_id, "workspace:read")
        rows = session.execute(
            select(WorkspaceMember, User)
            .join(User, WorkspaceMember.user_id == User.id)
            .where(WorkspaceMember.workspace_id == workspace.id)
            .order_by(User.username)
        ).all()
        return {"members": [workspace_member_public(member, user) for member, user in rows]}

    @app.post("/api/v1/workspaces/{workspace_id}/members", status_code=201)
    def add_workspace_member(
        workspace_id: int,
        payload: WorkspaceMemberIn,
        session: Session = Depends(get_session),
        actor: Dict[str, Any] = Depends(require_csrf),
    ):
        workspace, member_actor = _member_access(session, actor, workspace_id, "users:manage", admin=True)
        if payload.role not in ROLES:
            raise HTTPException(status_code=400, detail="Role must be viewer, operator or admin.")
        try:
            permissions = normalize_permissions(payload.permissions)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        user = None
        if payload.user_id is not None:
            user = session.get(User, payload.user_id)
        elif payload.username:
            user = session.scalar(select(User).where(User.username == payload.username.strip()))
        if user is None:
            raise HTTPException(status_code=404, detail="User not found.")
        if not user.enabled:
            raise HTTPException(status_code=400, detail="Disabled users cannot be added to a workspace.")
        if session.get(WorkspaceMember, (workspace.id, user.id)) is not None:
            raise HTTPException(status_code=409, detail="That user is already a workspace member.")
        row = WorkspaceMember(workspace_id=workspace.id, user_id=user.id, role=payload.role, permissions=permissions, created_at=utcnow())
        session.add(row)
        record_audit(session, _actor_for_workspace(actor, workspace, member_actor), "workspace.member.add", "user", user.id, {"username": user.username, "role": row.role})
        session.commit()
        session.refresh(row)
        return {"member": workspace_member_public(row, user)}

    @app.patch("/api/v1/workspaces/{workspace_id}/members/{user_id}")
    def update_workspace_member(
        workspace_id: int,
        user_id: int,
        payload: WorkspaceMemberPatch,
        session: Session = Depends(get_session),
        actor: Dict[str, Any] = Depends(require_csrf),
    ):
        workspace, member_actor = _member_access(session, actor, workspace_id, "users:manage", admin=True)
        row = session.get(WorkspaceMember, (workspace.id, user_id))
        if row is None:
            raise HTTPException(status_code=404, detail="Workspace member not found.")
        new_role = payload.role if payload.role is not None else row.role
        if new_role not in ROLES:
            raise HTTPException(status_code=400, detail="Role must be viewer, operator or admin.")
        new_permissions = row.permissions
        if "permissions" in payload.model_fields_set:
            try:
                new_permissions = normalize_permissions(payload.permissions)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc))
        if row.role == "admin" and new_role != "admin":
            admins = int(session.scalar(select(func.count()).select_from(WorkspaceMember).where(WorkspaceMember.workspace_id == workspace.id, WorkspaceMember.role == "admin")) or 0)
            if admins <= 1:
                raise HTTPException(status_code=400, detail="At least one workspace admin must remain.")
        if workspace.owner_id == user_id and new_role != "admin":
            raise HTTPException(status_code=400, detail="The workspace owner must keep the admin role.")
        proposed = type("Proposed", (), {"role": new_role, "permissions": new_permissions})()
        if row.user_id == actor.get("uid") and "users:manage" not in membership_permissions(proposed):
            raise HTTPException(status_code=400, detail="You cannot remove your own user-management permission.")
        if row.role == "admin" and new_role != "admin" or "users:manage" not in membership_permissions(proposed):
            # Ensure another enabled member can still manage users.
            managers = []
            for other in session.scalars(select(WorkspaceMember).where(WorkspaceMember.workspace_id == workspace.id, WorkspaceMember.user_id != row.user_id)).all():
                user = session.get(User, other.user_id)
                if user is not None and user.enabled and "users:manage" in membership_permissions(other):
                    managers.append(other.user_id)
            if not managers:
                raise HTTPException(status_code=400, detail="At least one workspace member must be able to manage users.")
        row.role = new_role
        row.permissions = new_permissions
        user = session.get(User, row.user_id)
        record_audit(session, _actor_for_workspace(actor, workspace, member_actor), "workspace.member.update", "user", row.user_id, {"role": row.role})
        session.commit()
        session.refresh(row)
        return {"member": workspace_member_public(row, user)}

    @app.delete("/api/v1/workspaces/{workspace_id}/members/{user_id}")
    def remove_workspace_member(
        workspace_id: int,
        user_id: int,
        session: Session = Depends(get_session),
        actor: Dict[str, Any] = Depends(require_csrf),
    ):
        workspace, member_actor = _member_access(session, actor, workspace_id, "users:manage", admin=True)
        row = session.get(WorkspaceMember, (workspace.id, user_id))
        if row is None:
            raise HTTPException(status_code=404, detail="Workspace member not found.")
        if workspace.owner_id == user_id:
            raise HTTPException(status_code=400, detail="The workspace owner cannot be removed.")
        if row.role == "admin":
            admins = int(session.scalar(select(func.count()).select_from(WorkspaceMember).where(WorkspaceMember.workspace_id == workspace.id, WorkspaceMember.role == "admin")) or 0)
            if admins <= 1:
                raise HTTPException(status_code=400, detail="At least one workspace admin must remain.")
        record_audit(session, _actor_for_workspace(actor, workspace, member_actor), "workspace.member.remove", "user", user_id, {})
        session.delete(row)
        session.commit()
        return {"ok": True}


