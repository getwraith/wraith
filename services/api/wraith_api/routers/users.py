"""Team users, audit log and personal MCP/API tokens."""
from __future__ import annotations

import datetime
from typing import Any, Dict, Optional

from fastapi import Depends, FastAPI, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from wraith_core.auth import (
    ROLES,
    effective_permissions,
    hash_api_token,
    hash_password,
    new_api_token,
    normalize_permissions,
    user_public,
)
from wraith_core.models import ApiToken, AuditEvent, User, utcnow
from wraith_api.deps import (
    get_session,
    record_audit,
    require_csrf,
    require_permission,
    require_user,
)
from wraith_api.schemas import TokenIn, UserIn, UserPatch


def _token_public(token: ApiToken) -> Dict[str, Any]:
    return {
        "id": token.id,
        "label": token.label,
        "prefix": token.prefix,
        "role_override": token.role_override,
        "created_at": token.created_at.isoformat() if token.created_at else None,
        "expires_at": token.expires_at.isoformat() if token.expires_at else None,
        "last_used_at": token.last_used_at.isoformat() if token.last_used_at else None,
        "revoked_at": token.revoked_at.isoformat() if token.revoked_at else None,
    }


def _audit_public(event: AuditEvent) -> Dict[str, Any]:
    return {
        "id": event.id,
        "actor": event.actor_name,
        "action": event.action,
        "entity_type": event.entity_type,
        "entity_id": event.entity_id,
        "details": event.details or {},
        "created_at": event.created_at.isoformat() if event.created_at else None,
    }


def register_user_routes(app: FastAPI) -> None:
    @app.get("/api/v1/users")
    def list_users(session: Session = Depends(get_session), _=Depends(require_permission("users:manage"))):
        users = session.scalars(select(User).order_by(User.username)).all()
        return {"users": [user_public(user) for user in users]}

    @app.post("/api/v1/users", status_code=201)
    def create_user(
        payload: UserIn,
        session: Session = Depends(get_session),
        actor=Depends(require_permission("users:manage", csrf=True)),
    ):
        username = payload.username.strip()
        if not username or len(username) > 80:
            raise HTTPException(status_code=400, detail="Username is required and must be 80 characters or fewer.")
        if payload.role not in ROLES:
            raise HTTPException(status_code=400, detail="Role must be viewer, operator or admin.")
        if len(payload.password or "") < 8:
            raise HTTPException(status_code=400, detail="Password must be at least 8 characters.")
        if session.scalar(select(User).where(User.username == username)):
            raise HTTPException(status_code=409, detail="A user with that username already exists.")
        try:
            permissions = normalize_permissions(payload.permissions)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        user = User(
            username=username,
            display_name=(payload.display_name or username).strip()[:120],
            email=(payload.email or "").strip()[:200] or None,
            password_hash=hash_password(payload.password),
            role=payload.role,
            permissions=permissions,
            enabled=True,
            auth_source="local",
            created_at=utcnow(),
        )
        session.add(user)
        session.flush()
        record_audit(
            session, actor, "user.create", "user", user.id,
            {"username": username, "role": payload.role, "permissions": effective_permissions(user)},
        )
        session.commit()
        session.refresh(user)
        return {"user": user_public(user)}

    @app.patch("/api/v1/users/{user_id}")
    def update_user(
        user_id: int,
        payload: UserPatch,
        session: Session = Depends(get_session),
        actor=Depends(require_permission("users:manage", csrf=True)),
    ):
        user = session.get(User, user_id)
        if user is None:
            raise HTTPException(status_code=404, detail="User not found.")
        new_role = payload.role if payload.role is not None else user.role
        new_enabled = payload.enabled if payload.enabled is not None else user.enabled
        if new_role not in ROLES:
            raise HTTPException(status_code=400, detail="Role must be viewer, operator or admin.")
        new_permissions = user.permissions
        if "permissions" in payload.model_fields_set:
            try:
                new_permissions = normalize_permissions(payload.permissions)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc))
        if actor.get("uid") == user.id and (new_enabled is False or new_role != "admin"):
            raise HTTPException(status_code=400, detail="You cannot disable or demote your own admin account.")
        proposed = type("ProposedUser", (), {"role": new_role, "permissions": new_permissions})()
        if actor.get("uid") == user.id and "users:manage" not in effective_permissions(proposed):
            raise HTTPException(status_code=400, detail="You cannot remove your own user-management permission.")
        if actor.get("uid") != user.id and (not new_enabled or "users:manage" not in effective_permissions(proposed)):
            managers = []
            for other in session.scalars(select(User).where(User.enabled.is_(True))).all():
                if other.id == user.id:
                    continue
                if "users:manage" in effective_permissions(other):
                    managers.append(other.id)
            if not managers:
                raise HTTPException(status_code=400, detail="At least one enabled user must be able to manage users.")
        if payload.display_name is not None:
            user.display_name = payload.display_name.strip()[:120]
        if payload.email is not None:
            user.email = payload.email.strip()[:200] or None
        user.role = new_role
        user.permissions = new_permissions
        user.enabled = new_enabled
        if payload.password:
            if len(payload.password) < 8:
                raise HTTPException(status_code=400, detail="Password must be at least 8 characters.")
            user.password_hash = hash_password(payload.password)
            user.auth_source = "local"
        record_audit(
            session, actor, "user.update", "user", user.id,
            {"role": user.role, "enabled": user.enabled, "permissions": effective_permissions(user)},
        )
        session.commit()
        session.refresh(user)
        return {"user": user_public(user)}

    @app.get("/api/v1/audit")
    def list_audit(limit: int = 50, session: Session = Depends(get_session), _=Depends(require_permission("audit:view"))):
        limit = max(1, min(int(limit), 200))
        events = session.scalars(select(AuditEvent).order_by(AuditEvent.id.desc()).limit(limit)).all()
        return {"events": [_audit_public(event) for event in events]}

    @app.get("/api/v1/tokens")
    def list_tokens(session: Session = Depends(get_session), actor=Depends(require_user)):
        if actor.get("internal") or not actor.get("uid"):
            return {"tokens": []}
        tokens = session.scalars(
            select(ApiToken).where(ApiToken.user_id == actor["uid"]).order_by(ApiToken.id.desc())
        ).all()
        return {"tokens": [_token_public(token) for token in tokens]}

    @app.post("/api/v1/tokens", status_code=201)
    def create_token(
        payload: TokenIn,
        session: Session = Depends(get_session),
        actor=Depends(require_csrf),
    ):
        if actor.get("internal") or not actor.get("uid"):
            raise HTTPException(status_code=400, detail="Tokens can only be created from a signed-in user account.")
        if payload.role_override and payload.role_override not in ROLES:
            raise HTTPException(status_code=400, detail="MCP token role override must be viewer, operator or admin.")
        if payload.role_override and payload.role_override != actor.get("role"):
            # Do not let a user mint a token above their own role.
            rank = {"viewer": 1, "operator": 2, "admin": 3}
            if rank.get(payload.role_override, 0) > rank.get(actor.get("role"), 0):
                raise HTTPException(status_code=403, detail="Token role cannot exceed your role.")
        raw, token_hash, prefix = new_api_token()
        token = ApiToken(
            user_id=actor["uid"],
            label=(payload.label or "Agent token").strip()[:100],
            token_hash=token_hash,
            prefix=prefix,
            role_override=payload.role_override,
            created_at=utcnow(),
        )
        session.add(token)
        session.flush()
        record_audit(session, actor, "token.create", "api_token", token.id, {"label": token.label})
        session.commit()
        session.refresh(token)
        return {"token": raw, "record": _token_public(token)}

    @app.delete("/api/v1/tokens/{token_id}")
    def revoke_token(
        token_id: int,
        session: Session = Depends(get_session),
        actor=Depends(require_csrf),
    ):
        token = session.get(ApiToken, token_id)
        if token is None:
            raise HTTPException(status_code=404, detail="Token not found.")
        if not actor.get("internal") and actor.get("uid") != token.user_id and actor.get("role") != "admin":
            raise HTTPException(status_code=403, detail="You can only revoke your own tokens.")
        token.revoked_at = token.revoked_at or utcnow()
        record_audit(session, actor, "token.revoke", "api_token", token.id, {"label": token.label})
        session.commit()
        return {"ok": True}
