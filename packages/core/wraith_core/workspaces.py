"""Multi-workspace helpers: slugs, membership, RBAC and workspace-scoped lookups."""
from __future__ import annotations

import datetime
import re
from typing import Any, Dict, Iterable, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from wraith_core.auth import (
    ROLES,
    effective_permissions,
    normalize_permissions,
    permissions_for_role,
)
from wraith_core.models import (
    AuditEvent,
    Channel,
    Delivery,
    DeliveryBatch,
    ItemModel,
    Job,
    JobChannel,
    JobRevision,
    JobSource,
    OAuthClient,
    OAuthCode,
    OutboxEvent,
    Run,
    RunSource,
    SampleSnapshot,
    Source,
    SourceRevision,
    User,
    UserInvite,
    Workspace,
    WorkspaceMember,
    utcnow,
)

DEFAULT_WORKSPACE_ID = 1
DEFAULT_WORKSPACE_SLUG = "default"


def slugify(value: Optional[str], fallback: str = "workspace") -> str:
    raw = re.sub(r"[^a-z0-9]+", "-", str(value or "").strip().lower()).strip("-")
    return (raw or fallback)[:60]


def unique_workspace_slug(session: Session, name: Optional[str], *, exclude_id: Optional[int] = None) -> str:
    base = slugify(name, "workspace")
    candidate = base
    suffix = 1
    while True:
        query = select(Workspace).where(Workspace.slug == candidate)
        if exclude_id is not None:
            query = query.where(Workspace.id != exclude_id)
        if session.scalar(query) is None:
            return candidate
        suffix += 1
        candidate = f"{base[:52]}-{suffix}"


def ensure_workspace(
    session: Session,
    name: Optional[str] = None,
    *,
    complete: bool = False,
    owner_id: Optional[int] = None,
    workspace_id: int = DEFAULT_WORKSPACE_ID,
) -> Workspace:
    """Return the singleton/default workspace, creating it on first use."""
    workspace = session.get(Workspace, workspace_id)
    if workspace is None:
        clean_name = (str(name or "").strip() or "Wraith")[:80]
        workspace = Workspace(
            id=workspace_id,
            name=clean_name,
            slug=DEFAULT_WORKSPACE_SLUG if workspace_id == DEFAULT_WORKSPACE_ID else unique_workspace_slug(session, clean_name),
            owner_id=owner_id,
            setup_completed_at=utcnow() if complete else None,
            created_at=utcnow(),
            updated_at=utcnow(),
        )
        session.add(workspace)
        session.flush()
    else:
        if name:
            workspace.name = str(name).strip()[:80] or workspace.name
        if owner_id is not None and workspace.owner_id is None:
            workspace.owner_id = owner_id
        if complete and workspace.setup_completed_at is None:
            workspace.setup_completed_at = utcnow()
        if not workspace.slug:
            workspace.slug = DEFAULT_WORKSPACE_SLUG if workspace.id == DEFAULT_WORKSPACE_ID else unique_workspace_slug(session, workspace.name, exclude_id=workspace.id)
    return workspace


def workspace_name(session: Session) -> str:
    workspace = session.get(Workspace, DEFAULT_WORKSPACE_ID)
    return workspace.name if workspace else "Wraith"


def membership_permissions(member: Optional[WorkspaceMember]) -> list[str]:
    if member is None:
        return permissions_for_role("viewer")
    if member.permissions is None:
        return permissions_for_role(member.role)
    try:
        return normalize_permissions(member.permissions) or []
    except ValueError:
        return []


def ensure_membership(
    session: Session,
    workspace_id: int,
    user_id: int,
    *,
    role: Optional[str] = None,
    permissions: Any = None,
    overwrite: bool = False,
) -> WorkspaceMember:
    member = session.get(WorkspaceMember, (workspace_id, user_id))
    if member is None:
        member = WorkspaceMember(
            workspace_id=workspace_id,
            user_id=user_id,
            role=role if role in ROLES else "viewer",
            permissions=normalize_permissions(permissions),
            created_at=utcnow(),
        )
        session.add(member)
        session.flush()
        return member
    if overwrite:
        if role in ROLES:
            member.role = role
        if permissions is not None or role is not None:
            try:
                member.permissions = normalize_permissions(permissions)
            except ValueError:
                member.permissions = None
    return member


def sync_default_membership(session: Session, user: User) -> WorkspaceMember:
    """Keep the default workspace membership aligned with the legacy user RBAC fields."""
    ensure_workspace(session)
    member = session.get(WorkspaceMember, (DEFAULT_WORKSPACE_ID, user.id))
    if member is None:
        member = WorkspaceMember(
            workspace_id=DEFAULT_WORKSPACE_ID,
            user_id=user.id,
            role=user.role,
            permissions=list(user.permissions) if user.permissions is not None else None,
            created_at=utcnow(),
        )
        session.add(member)
        session.flush()
    else:
        member.role = user.role
        member.permissions = list(user.permissions) if user.permissions is not None else None
    return member


def accessible_workspaces(
    session: Session,
    user: User,
    *,
    include_archived: bool = False,
) -> list[tuple[Workspace, WorkspaceMember]]:
    """Workspaces the user can enter, including workspaces they own."""
    rows = session.execute(
        select(Workspace, WorkspaceMember)
        .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
        .where(WorkspaceMember.user_id == user.id)
        .order_by(Workspace.id)
    ).all()
    found: Dict[int, tuple[Workspace, WorkspaceMember]] = {ws.id: (ws, member) for ws, member in rows}
    # A workspace owner always has an admin membership, even if the join row
    # was removed by an old migration or manual edit.
    for ws in session.scalars(select(Workspace).where(Workspace.owner_id == user.id)).all():
        if ws.id not in found:
            member = ensure_membership(session, ws.id, user.id, role="admin")
            found[ws.id] = (ws, member)
    if not include_archived:
        found = {key: pair for key, pair in found.items() if pair[0].archived_at is None}
    return [found[key] for key in sorted(found)]


def workspace_public(workspace: Workspace, member: Optional[WorkspaceMember] = None, *, include_archived: bool = False) -> Dict[str, Any]:
    data: Dict[str, Any] = {
        "id": workspace.id,
        "name": workspace.name,
        "slug": workspace.slug or ("default" if workspace.id == DEFAULT_WORKSPACE_ID else f"workspace-{workspace.id}"),
        "owner_id": workspace.owner_id,
        "archived": workspace.archived_at is not None,
        "created_at": workspace.created_at.isoformat() if workspace.created_at else None,
        "updated_at": workspace.updated_at.isoformat() if workspace.updated_at else None,
    }
    if workspace.archived_at is not None:
        data["archived_at"] = workspace.archived_at.isoformat()
    if member is not None:
        data["role"] = member.role
        data["permissions"] = membership_permissions(member)
    return data


def workspace_member_public(member: WorkspaceMember, user: Optional[User] = None) -> Dict[str, Any]:
    data: Dict[str, Any] = {
        "workspace_id": member.workspace_id,
        "user_id": member.user_id,
        "role": member.role,
        "permissions": list(member.permissions) if member.permissions is not None else None,
        "effective_permissions": membership_permissions(member),
        "created_at": member.created_at.isoformat() if member.created_at else None,
    }
    if user is not None:
        data.update({
            "username": user.username,
            "display_name": user.display_name or user.username,
            "email": user.email,
            "enabled": bool(user.enabled),
            "auth_source": user.auth_source,
        })
    return data


def workspace_owner_id(session: Session, workspace: Workspace) -> Optional[int]:
    if workspace.owner_id is not None:
        owner = session.get(User, workspace.owner_id)
        if owner is not None and owner.enabled:
            return owner.id
    for member in session.scalars(
        select(WorkspaceMember)
        .where(WorkspaceMember.workspace_id == workspace.id, WorkspaceMember.role == "admin")
        .order_by(WorkspaceMember.created_at)
    ).all():
        user = session.get(User, member.user_id)
        if user is not None and user.enabled:
            return user.id
    return None


def owned_counts(session: Session, user_id: int, workspace_id: Optional[int] = None) -> Dict[str, int]:
    def count(model):
        query = select(model).where(model.owner_id == user_id)
        if workspace_id is not None:
            query = query.where(model.workspace_id == workspace_id)
        return len(session.scalars(query).all())

    return {"sources": count(Source), "jobs": count(Job), "channels": count(Channel)}


def handover_resources(session: Session, from_user_id: int, to_user_id: int, *, workspace_id: Optional[int] = None) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for model, key in ((Source, "sources"), (Job, "jobs"), (Channel, "channels")):
        query = select(model).where(model.owner_id == from_user_id)
        if workspace_id is not None:
            query = query.where(model.workspace_id == workspace_id)
        rows = session.scalars(query).all()
        for row in rows:
            row.owner_id = to_user_id
        counts[key] = len(rows)
    return counts


def orphaned_resources(session: Session, workspace_id: Optional[int] = None) -> Dict[str, Any]:
    """Resources whose owner is disabled or no longer exists, grouped by resource."""
    disabled_ids = set(session.scalars(select(User.id).where(User.enabled.is_(False))).all())
    missing_ids = set(session.scalars(select(Source.owner_id).where(Source.owner_id.is_not(None))).all())
    missing_ids |= set(session.scalars(select(Job.owner_id).where(Job.owner_id.is_not(None))).all())
    missing_ids |= set(session.scalars(select(Channel.owner_id).where(Channel.owner_id.is_not(None))).all())
    existing_ids = set(session.scalars(select(User.id)).all())
    orphan_owner_ids = disabled_ids | (missing_ids - existing_ids)
    result: Dict[str, list[Dict[str, Any]]] = {"sources": [], "jobs": [], "channels": []}
    for model, key in ((Source, "sources"), (Job, "jobs"), (Channel, "channels")):
        query = select(model).where(model.owner_id.in_(orphan_owner_ids)) if orphan_owner_ids else None
        if query is None:
            continue
        if workspace_id is not None:
            query = query.where(model.workspace_id == workspace_id)
        for row in session.scalars(query.order_by(model.id)).all():
            result[key].append({
                "id": row.id,
                "name": row.name,
                "owner_id": row.owner_id,
                "workspace_id": row.workspace_id,
                "owner_exists": row.owner_id in existing_ids,
            })
    return {
        "orphaned": result,
        "counts": {key: len(rows) for key, rows in result.items()},
        "total": sum(len(rows) for rows in result.values()),
    }


def deprovision_user(session: Session, user: User, *, actor: Optional[Dict[str, Any]] = None, reason: str = "idp_deprovision") -> Dict[str, Any]:
    """Disable an offboarded user and hand owned resources to each workspace owner."""
    user.enabled = False
    transferred: Dict[str, Dict[str, int]] = {}
    memberships = session.scalars(select(WorkspaceMember).where(WorkspaceMember.user_id == user.id)).all()
    for member in memberships:
        workspace = session.get(Workspace, member.workspace_id)
        if workspace is None:
            continue
        target_id = workspace_owner_id(session, workspace)
        if workspace.owner_id == user.id or target_id == user.id:
            # The leaving owner hands the workspace to another admin; if none
            # exists, the acting instance admin (or any active member) takes it.
            other = session.scalar(
                select(WorkspaceMember).where(
                    WorkspaceMember.workspace_id == workspace.id,
                    WorkspaceMember.user_id != user.id,
                    WorkspaceMember.role == "admin",
                ).order_by(WorkspaceMember.created_at)
            )
            target_id = other.user_id if other is not None else None
            if target_id is None and actor and isinstance(actor.get("uid"), int) and actor["uid"] != user.id:
                target_user = session.get(User, actor["uid"])
                if target_user is not None and target_user.enabled:
                    ensure_membership(session, workspace.id, target_user.id, role="admin")
                    target_id = target_user.id
            if target_id is None:
                fallback = session.scalar(
                    select(WorkspaceMember).where(
                        WorkspaceMember.workspace_id == workspace.id,
                        WorkspaceMember.user_id != user.id,
                    ).order_by(WorkspaceMember.created_at)
                )
                target_id = fallback.user_id if fallback is not None else None
            if target_id is not None:
                workspace.owner_id = target_id
        if target_id is not None:
            counts = handover_resources(session, user.id, target_id, workspace_id=workspace.id)
            if any(counts.values()):
                transferred[str(workspace.id)] = counts
        session.delete(member)
    session.add(
        AuditEvent(
            workspace_id=None,
            actor_id=actor.get("uid") if actor else None,
            actor_name=str((actor or {}).get("user") or "system")[:100],
            action="user.deprovision",
            entity_type="user",
            entity_id=str(user.id),
            details={"username": user.username, "reason": reason, "transferred": transferred},
        )
    )
    session.flush()
    return {"user_id": user.id, "username": user.username, "enabled": False, "transferred": transferred}


def scoped_get(session: Session, model, object_id: int, workspace_id: int):
    """Fetch a workspace-owned row or return None so callers can answer 404."""
    row = session.get(model, object_id)
    if row is None:
        return None
    if hasattr(row, "workspace_id") and int(getattr(row, "workspace_id") or 0) != int(workspace_id):
        return None
    return row


def purge_workspace(session: Session, workspace: Workspace) -> None:
    """Permanently delete a workspace and all of its rows (instance-admin only)."""
    wid = workspace.id
    for model in (
        DeliveryBatch,
        Delivery,
        OutboxEvent,
        AuditEvent,
        OAuthCode,
        OAuthClient,
        UserInvite,
            WorkspaceMember,
        ItemModel,
        RunSource,
        Run,
        JobChannel,
        JobSource,
        JobRevision,
        Job,
        Channel,
        SampleSnapshot,
        SourceRevision,
        Source,
    ):
        session.query(model).filter(model.workspace_id == wid).delete(synchronize_session=False)
    from wraith_core.models import ApiToken

    session.query(ApiToken).filter(ApiToken.workspace_id == wid).delete(synchronize_session=False)
    session.delete(workspace)
    session.flush()


def default_workspace_for(workspaces: Iterable[Workspace]) -> Optional[Workspace]:
    """Prefer the singleton/default workspace when it is accessible."""
    items = list(workspaces)
    for workspace in items:
        if workspace.id == DEFAULT_WORKSPACE_ID:
            return workspace
    return items[0] if items else None
