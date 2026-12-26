"""First-run setup wizard and team invitation routes."""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from wraith_core.auth import (
    hash_api_token,
    hash_password,
    normalize_permissions,
    user_public,
)
from wraith_core.oidc import OIDCConfig
from wraith_core.setup import (
    clean_workspace_name,
    ensure_workspace,
    invite_expiry,
    invite_is_active,
    invite_public,
    invite_url,
    new_invite_token,
    normalize_invite_role,
    setup_token_required,
    verify_setup_token,
    workspace_name,
)
from wraith_core.models import User, UserInvite, Workspace, WorkspaceMember, utcnow
from wraith_core.workspaces import ensure_membership, membership_permissions, scoped_get, sync_default_membership
from wraith_api.deps import get_session, record_audit, require_permission, require_user
from wraith_api.routers.auth import _set_session
from wraith_api.schemas import InviteAcceptIn, InviteCreateIn, SetupIn


def _clean_email(value: Optional[str]) -> Optional[str]:
    email = str(value or "").strip().lower()
    if not email:
        return None
    if len(email) > 200 or "@" not in email or " " in email:
        raise HTTPException(status_code=400, detail="Enter a valid email address or leave it blank.")
    return email


def _create_invite(
    session: Session,
    *,
    actor: Optional[Dict[str, Any]] = None,
    email: Optional[str],
    role: str,
    expires_days: int = 7,
    created_by_id: Optional[int] = None,
    workspace_id: int = 1,
) -> tuple[UserInvite, str]:
    try:
        clean_role = normalize_invite_role(role)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    clean_email_value = _clean_email(email)
    raw, token_hash = new_invite_token()
    invite = UserInvite(
        workspace_id=workspace_id,
        token_hash=token_hash,
        email=clean_email_value,
        role=clean_role,
        created_by_id=created_by_id,
        expires_at=invite_expiry(expires_days),
        created_at=utcnow(),
    )
    session.add(invite)
    session.flush()
    audit_actor = dict(actor or {"user": "system", "uid": created_by_id})
    audit_actor["workspace_id"] = workspace_id
    record_audit(
        session,
        audit_actor,
        "invite.create",
        "invite",
        invite.id,
        {"email": invite.email, "role": invite.role, "expires_at": invite.expires_at.isoformat()},
    )
    return invite, raw


def _find_invite(session: Session, token: str) -> Optional[UserInvite]:
    if not token or not token.startswith("wraith_invite_"):
        return None
    invite = session.scalar(select(UserInvite).where(UserInvite.token_hash == hash_api_token(token)))
    if invite is None or not invite_is_active(invite):
        return None
    return invite


def register_setup_routes(app: FastAPI) -> None:
    @app.get("/api/v1/setup/status")
    def setup_status(session: Session = Depends(get_session)):
        user_count = int(session.scalar(select(func.count()).select_from(User)) or 0)
        cfg = OIDCConfig.from_env()
        return {
            "needs_setup": user_count == 0,
            "user_count": user_count,
            "workspace_name": workspace_name(session),
            "setup_token_required": setup_token_required(),
            "sso_enabled": cfg.enabled,
            "sso_button_label": cfg.button_label,
            "sso_bootstrap_requires_admin_group": bool(cfg.admin_groups),
            "sso_admin_group_count": len(cfg.admin_groups or []),
            "sso_operator_group_count": len(cfg.operator_groups or []),
            "sso_allowed_domain_count": len(cfg.allowed_domains or []),
            "sso_auto_provision": cfg.auto_provision,
        }

    @app.post("/api/v1/setup", status_code=201)
    def complete_setup(payload: SetupIn, request: Request, response: Response, session: Session = Depends(get_session)):
        user_count = int(session.scalar(select(func.count()).select_from(User)) or 0)
        if user_count > 0:
            raise HTTPException(status_code=409, detail="Wraith is already set up. Sign in instead.")
        if not verify_setup_token(payload.setup_token):
            raise HTTPException(status_code=403, detail="A valid setup token is required to finish setup.")
        username = payload.username.strip()
        if not username or len(username) > 80:
            raise HTTPException(status_code=400, detail="Username is required and must be 80 characters or fewer.")
        if len(payload.password or "") < 8:
            raise HTTPException(status_code=400, detail="Password must be at least 8 characters.")
        email = _clean_email(payload.email)
        workspace = ensure_workspace(session, clean_workspace_name(payload.workspace_name), complete=True)
        user = User(
            username=username,
            display_name=(payload.display_name or username).strip()[:120],
            email=email,
            password_hash=hash_password(payload.password),
            role="admin",
            permissions=normalize_permissions(None),
            enabled=True,
            auth_source="local",
            created_at=utcnow(),
        )
        session.add(user)
        session.flush()
        workspace.owner_id = user.id
        sync_default_membership(session, user)
        created_invites = []
        if len(payload.invites) > 20:
            raise HTTPException(status_code=400, detail="Create at most 20 invitations during setup.")
        for item in payload.invites:
            invite, raw_token = _create_invite(
                session,
                actor={"user": username, "uid": user.id},
                email=item.email,
                role=item.role,
                created_by_id=user.id,
                workspace_id=workspace.id,
            )
            created_invites.append({**invite_public(invite), "token": raw_token, "url": invite_url(raw_token)})
        record_audit(
            session,
            {"uid": user.id, "user": username},
            "setup.complete",
            "workspace",
            workspace.id,
            {"workspace_name": workspace.name, "invite_count": len(created_invites)},
        )
        session.commit()
        session.refresh(user)
        csrf = _set_session(request, response, user)
        return {
            "ok": True,
            "user": user_public(user),
            "role": user.role,
            "csrf": csrf,
            "workspace": {"name": workspace.name},
            "invites": created_invites,
        }

    @app.get("/api/v1/invites/{token}")
    def invite_info(token: str, session: Session = Depends(get_session)):
        invite = _find_invite(session, token)
        if invite is None:
            raise HTTPException(status_code=404, detail="This invitation is invalid or has expired.")
        cfg = OIDCConfig.from_env()
        invite_workspace = session.get(Workspace, invite.workspace_id) if invite.workspace_id else None
        return {
            "invite": {
                "email": invite.email,
                "role": invite.role,
                "workspace_id": invite.workspace_id,
                "workspace_name": invite_workspace.name if invite_workspace else None,
                "expires_at": invite.expires_at.isoformat() if invite.expires_at else None,
            },
            "workspace_name": invite_workspace.name if invite_workspace else workspace_name(session),
            "sso_enabled": cfg.enabled,
            "sso_button_label": cfg.button_label,
        }

    @app.post("/api/v1/invites/{token}/accept", status_code=201)
    def accept_invite(token: str, payload: InviteAcceptIn, request: Request, response: Response, session: Session = Depends(get_session)):
        invite = _find_invite(session, token)
        if invite is None:
            raise HTTPException(status_code=404, detail="This invitation is invalid or has expired.")
        username = payload.username.strip()
        if not username or len(username) > 80:
            raise HTTPException(status_code=400, detail="Username is required and must be 80 characters or fewer.")
        if session.scalar(select(User).where(User.username == username)):
            raise HTTPException(status_code=409, detail="A user with that username already exists.")
        if len(payload.password or "") < 8:
            raise HTTPException(status_code=400, detail="Password must be at least 8 characters.")
        user = User(
            username=username,
            display_name=(payload.display_name or username).strip()[:120],
            email=invite.email,
            password_hash=hash_password(payload.password),
            role=invite.role,
            enabled=True,
            auth_source="local",
            created_at=utcnow(),
        )
        session.add(user)
        session.flush()
        invite.used_at = utcnow()
        invite.accepted_by_id = user.id
        ensure_workspace(session, complete=True)
        invite_workspace = session.get(Workspace, invite.workspace_id) if invite.workspace_id else None
        if invite_workspace is None:
            invite_workspace = ensure_workspace(session, complete=True)
        ensure_membership(session, invite_workspace.id, user.id, role=invite.role)
        record_audit(
            session,
            {"uid": user.id, "user": username, "workspace_id": invite_workspace.id},
            "invite.accept",
            "invite",
            invite.id,
            {"role": invite.role, "method": "local"},
        )
        session.commit()
        session.refresh(user)
        csrf = _set_session(request, response, user)
        return {
            "ok": True,
            "user": user_public(user),
            "role": invite.role,
            "csrf": csrf,
            "workspace": {"id": invite_workspace.id, "name": invite_workspace.name, "slug": invite_workspace.slug},
        }

    @app.get("/api/v1/invites")
    def list_invites(session: Session = Depends(get_session), actor=Depends(require_permission("users:manage"))):
        invites = session.scalars(
            select(UserInvite)
            .where(UserInvite.workspace_id == actor["workspace_id"])
            .order_by(UserInvite.id.desc())
            .limit(100)
        ).all()
        user_ids = {invite.accepted_by_id for invite in invites if invite.accepted_by_id}
        users = {user.id: user.username for user in session.scalars(select(User).where(User.id.in_(user_ids))).all()} if user_ids else {}
        return {"invites": [invite_public(invite, accepted_by=users.get(invite.accepted_by_id)) for invite in invites]}

    @app.post("/api/v1/invites", status_code=201)
    def create_invite(
        payload: InviteCreateIn,
        session: Session = Depends(get_session),
        actor=Depends(require_permission("users:manage", csrf=True)),
    ):
        target_workspace_id = actor["workspace_id"]
        if payload.workspace_id is not None and payload.workspace_id != target_workspace_id:
            workspace = session.get(Workspace, payload.workspace_id)
            if workspace is None or workspace.archived_at is not None:
                raise HTTPException(status_code=404, detail="Workspace not found.")
            if not (actor.get("internal") and not actor.get("actor_authenticated")) and actor.get("instance_role") != "admin":
                member = session.get(WorkspaceMember, (workspace.id, actor.get("uid"))) if isinstance(actor.get("uid"), int) else None
                if member is None or "users:manage" not in membership_permissions(member):
                    raise HTTPException(status_code=403, detail="Missing permission: users:manage.")
            target_workspace_id = workspace.id
        invite, raw_token = _create_invite(
            session,
            actor=actor,
            email=payload.email,
            role=payload.role,
            expires_days=payload.expires_days,
            created_by_id=actor.get("uid"),
            workspace_id=target_workspace_id,
        )
        session.commit()
        session.refresh(invite)
        return {
            "invite": invite_public(invite),
            "token": raw_token,
            "url": invite_url(raw_token),
        }

    @app.delete("/api/v1/invites/{invite_id}")
    def delete_invite(
        invite_id: int,
        session: Session = Depends(get_session),
        actor=Depends(require_permission("users:manage", csrf=True)),
    ):
        invite = scoped_get(session, UserInvite, invite_id, actor["workspace_id"])
        if invite is None:
            raise HTTPException(status_code=404, detail="Invitation not found.")
        record_audit(session, actor, "invite.delete", "invite", invite.id, {"email": invite.email})
        session.delete(invite)
        session.commit()
        return {"ok": True}
