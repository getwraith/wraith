"""Team users, audit log and personal MCP/API tokens."""
from __future__ import annotations

import datetime
from typing import Any, Dict, Optional

from fastapi import Depends, FastAPI, HTTPException
from sqlalchemy import func, select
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
from wraith_core.models import ApiToken, AuditEvent, Channel, Job, Source, User, utcnow
from wraith_api.deps import (
    get_session,
    record_audit,
    require_csrf,
    require_permission,
    require_user,
)
from wraith_api.schemas import HandoverIn, TokenIn, UserIn, UserPatch


def _owned_counts(session: Session, user_id: int) -> Dict[str, int]:
    return {
        "sources": int(session.scalar(select(func.count()).select_from(Source).where(Source.owner_id == user_id)) or 0),
        "jobs": int(session.scalar(select(func.count()).select_from(Job).where(Job.owner_id == user_id)) or 0),
        "channels": int(session.scalar(select(func.count()).select_from(Channel).where(Channel.owner_id == user_id)) or 0),
    }


def _handover_resources(session: Session, from_user_id: int, to_user_id: int) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for model, key in ((Source, "sources"), (Job, "jobs"), (Channel, "channels")):
        rows = session.scalars(select(model).where(model.owner_id == from_user_id)).all()
        for row in rows:
            row.owner_id = to_user_id
        counts[key] = len(rows)
    return counts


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
        return {
            "users": [
                {**user_public(user), "owned": _owned_counts(session, user.id)}
                for user in users
            ]
        }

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

    @app.post("/api/v1/users/{user_id}/handover")
    def handover_user_resources(
        user_id: int,
        payload: HandoverIn,
        session: Session = Depends(get_session),
        actor=Depends(require_permission("users:manage", csrf=True)),
    ):
        user = session.get(User, user_id)
        if user is None:
            raise HTTPException(status_code=404, detail="User not found.")
        target_id = payload.to_user_id if payload.to_user_id is not None else actor.get("uid")
        if not isinstance(target_id, int):
            raise HTTPException(status_code=400, detail="Choose an active user to receive these resources.")
        if target_id == user.id:
            raise HTTPException(status_code=400, detail="Choose a different user.")
        target = session.get(User, target_id)
        if target is None or not target.enabled:
            raise HTTPException(status_code=400, detail="The receiving user must be active.")
        transferred = _handover_resources(session, user.id, target.id)
        record_audit(
            session,
            actor,
            "user.handover",
            "user",
            user.id,
            {"to_user_id": target.id, "to_user": target.username, "transferred": transferred},
        )
        session.commit()
        return {"ok": True, "from_user_id": user.id, "to_user_id": target.id, "to_user": target.username, "transferred": transferred}

    @app.delete("/api/v1/users/{user_id}")
    def delete_user(
        user_id: int,
        session: Session = Depends(get_session),
        actor=Depends(require_permission("users:manage", csrf=True)),
    ):
        user = session.get(User, user_id)
        if user is None:
            raise HTTPException(status_code=404, detail="User not found.")
        if actor.get("uid") == user.id:
            raise HTTPException(status_code=400, detail="You cannot delete your own account.")
        target = None
        actor_id = actor.get("uid")
        if isinstance(actor_id, int) and actor_id != user.id:
            candidate = session.get(User, actor_id)
            if candidate is not None and candidate.enabled:
                target = candidate
        if target is None:
            for candidate in session.scalars(select(User).where(User.enabled.is_(True), User.id != user.id)).all():
                if "users:manage" in effective_permissions(candidate):
                    target = candidate
                    break
        if target is None:
            if user.enabled and "users:manage" in effective_permissions(user):
                raise HTTPException(status_code=400, detail="Add another active admin before deleting this user.")
            target = None
        transferred = _handover_resources(session, user.id, target.id) if target is not None else {"sources": 0, "jobs": 0, "channels": 0}
        record_audit(
            session,
            actor,
            "user.delete",
            "user",
            user.id,
            {
                "username": user.username,
                "role": user.role,
                "to_user_id": target.id if target else None,
                "to_user": target.username if target else None,
                "transferred": transferred,
            },
        )
        session.delete(user)
        session.commit()
        return {
            "ok": True,
            "transferred": transferred,
            "to_user_id": target.id if target else None,
            "to_user": target.username if target else None,
        }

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
