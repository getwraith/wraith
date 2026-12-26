"""Local and OIDC authentication routes."""
from __future__ import annotations

import logging
import secrets
from typing import Optional

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from wraith_core.auth import SESSION_COOKIE, effective_permissions, new_csrf, serializer_for, verify_password
from wraith_core.models import User, UserInvite, Workspace, WorkspaceMember, utcnow
from wraith_core.setup import ensure_workspace, invite_is_active, workspace_name
from wraith_core.workspaces import (
    accessible_workspaces,
    deprovision_user,
    ensure_membership,
    membership_permissions,
    sync_default_membership,
    workspace_public,
)
from wraith_core.oidc import (
    OIDCConfig,
    OIDCError,
    authorize_url,
    check_email_domain,
    discover,
    exchange_code,
    fetch_jwks,
    pkce_pair,
    claims_mark_deprovisioned,
    role_from_claims,
    validate_id_token,
)
from wraith_api.deps import get_session, record_audit, require_user, session_data
from wraith_api.schemas import LoginRequest

logger = logging.getLogger(__name__)
STATE_COOKIE = "wraith_oidc_state"
NONCE_COOKIE = "wraith_oidc_nonce"
VERIFIER_COOKIE = "wraith_oidc_verifier"
NEXT_COOKIE = "wraith_auth_next"


def _safe_next(value: Optional[str]) -> str:
    candidate = str(value or "").strip()
    if (
        not candidate
        or not candidate.startswith("/")
        or candidate.startswith("//")
        or "\\" in candidate
        or len(candidate) > 2000
    ):
        return "/"
    return candidate


def _set_session(request: Request, response: Response, user: User) -> str:
    csrf = new_csrf()
    serializer = request.app.state.serializer
    token = serializer.dumps({"user": user.username, "uid": user.id, "csrf": csrf})
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=request.app.state.admin.max_age,
        httponly=True,
        samesite="lax",
        secure=request.app.state.admin.cookie_secure,
        path="/",
    )
    return csrf


def _oidc() -> OIDCConfig:
    return OIDCConfig.from_env()


def register_auth_routes(app: FastAPI) -> None:
    admin = app.state.admin

    @app.get("/api/v1/auth/providers")
    def auth_providers():
        cfg = _oidc()
        return {
            "sso_enabled": cfg.enabled,
            "button_label": cfg.button_label,
            "local_enabled": True,
        }

    @app.post("/api/v1/auth/login")
    def login(payload: LoginRequest, request: Request, response: Response):
        with request.app.state.session_factory() as session:
            user = session.scalar(select(User).where(User.username == payload.username.strip()))
            if (
                user is None
                or not user.enabled
                or user.auth_source != "local"
                or not user.password_hash
                or not verify_password(user.password_hash, payload.password)
            ):
                raise HTTPException(status_code=401, detail="Invalid username or password.")
            user.last_login_at = utcnow()
            record_audit(session, {"uid": user.id, "user": user.username}, "auth.login", "user", user.id, {"method": "local"})
            session.commit()
            csrf = _set_session(request, response, user)
            return {"ok": True, "user": user.username, "role": user.role, "csrf": csrf}

    @app.post("/api/v1/auth/logout")
    def logout(response: Response):
        response.delete_cookie(SESSION_COOKIE, path="/")
        return {"ok": True}

    @app.get("/api/v1/auth/session")
    def auth_session(
        session: Session = Depends(get_session),
        actor=Depends(require_user),
    ):
        user = session.get(User, int(actor["uid"])) if actor.get("uid") else None
        if user is None or not user.enabled:
            raise HTTPException(status_code=401, detail="Authentication required.")
        rows = accessible_workspaces(session, user, include_archived=True)
        session.commit()
        return {
            "user": user.username,
            "uid": user.id,
            "role": actor.get("role", user.role),
            "instance_role": user.role,
            "permissions": actor.get("permissions") or effective_permissions(user),
            "display_name": user.display_name or user.username,
            "workspace_id": actor.get("workspace_id"),
            "workspace_slug": actor.get("workspace_slug"),
            "workspace_name": actor.get("workspace_name") or workspace_name(session),
            "workspaces": [workspace_public(ws, member, include_archived=True) for ws, member in rows],
            "csrf": actor.get("csrf", ""),
        }

    @app.get("/api/v1/auth/oidc/login")
    def oidc_login(request: Request, next: Optional[str] = None):
        cfg = _oidc()
        if not cfg.enabled:
            raise HTTPException(status_code=404, detail="SSO is not configured.")
        if not cfg.redirect_uri:
            raise HTTPException(status_code=503, detail="WRAITH_PUBLIC_URL must be set for SSO.")
        try:
            discovery = discover(cfg)
        except Exception as exc:
            logger.warning("OIDC discovery failed: %s", exc)
            raise HTTPException(status_code=502, detail="SSO provider is unavailable.")
        state = secrets.token_urlsafe(24)
        nonce = secrets.token_urlsafe(24)
        verifier, challenge = pkce_pair()
        response = RedirectResponse(authorize_url(cfg, discovery, state, nonce, challenge), status_code=302)
        secure = admin.cookie_secure
        for name, value in ((STATE_COOKIE, state), (NONCE_COOKIE, nonce), (VERIFIER_COOKIE, verifier)):
            response.set_cookie(name, value, max_age=600, httponly=True, samesite="lax", secure=secure, path="/")
        response.set_cookie(NEXT_COOKIE, _safe_next(next), max_age=600, httponly=True, samesite="lax", secure=secure, path="/")
        return response

    @app.get("/api/v1/auth/oidc/callback")
    def oidc_callback(request: Request, code: Optional[str] = None, state: Optional[str] = None, error: Optional[str] = None):
        cfg = _oidc()
        if not cfg.enabled:
            raise HTTPException(status_code=404, detail="SSO is not configured.")
        if error:
            return RedirectResponse("/login?sso_error=1", status_code=302)
        state_cookie = request.cookies.get(STATE_COOKIE)
        nonce = request.cookies.get(NONCE_COOKIE)
        verifier = request.cookies.get(VERIFIER_COOKIE)
        if not code or not state or not state_cookie or not nonce or not verifier or not secrets.compare_digest(state, state_cookie):
            return RedirectResponse("/login?sso_error=1", status_code=302)
        try:
            discovery = discover(cfg)
            tokens = exchange_code(cfg, discovery, code, verifier)
            id_token = tokens.get("id_token")
            if not id_token:
                raise OIDCError("Provider did not return an ID token.")
            claims = validate_id_token(cfg, fetch_jwks(discovery), id_token, nonce)
            check_email_domain(cfg, claims)
            subject = str(claims.get("sub") or "")
            if not subject:
                raise OIDCError("ID token is missing sub.")
            email = str(claims.get("email") or "").strip()
            username = str(claims.get("preferred_username") or email.split("@")[0] or "sso-user").strip()[:80]
            display = str(claims.get("name") or username)[:120]
        except Exception as exc:
            logger.warning("OIDC callback failed: %s", exc)
            return RedirectResponse("/login?sso_error=1", status_code=302)

        with request.app.state.session_factory() as session:
            user = session.scalar(
                select(User).where(User.oidc_issuer == cfg.issuer, User.oidc_subject == subject)
            )
            user_count = int(session.scalar(select(func.count()).select_from(User)) or 0)
            invite = None
            if email:
                candidates = session.scalars(
                    select(UserInvite).where(
                        func.lower(UserInvite.email) == email.lower(),
                        UserInvite.used_at.is_(None),
                    ).order_by(UserInvite.id.desc())
                ).all()
                invite = next((row for row in candidates if invite_is_active(row)), None)
            if user is None:
                groups = claims.get(cfg.groups_claim) or []
                if isinstance(groups, str):
                    groups = [groups]
                if user_count == 0:
                    # First SSO login bootstraps the workspace owner. If admin
                    # groups are configured, only a matching admin may claim it.
                    if cfg.admin_groups and not (set(str(g) for g in groups) & set(cfg.admin_groups)):
                        return RedirectResponse("/login?sso_error=1", status_code=302)
                    role = "admin"
                    action = "auth.oidc.bootstrap"
                elif invite is not None:
                    role = role_from_claims(cfg, claims, existing_role=invite.role)
                    action = "auth.oidc.invite"
                elif cfg.auto_provision:
                    role = role_from_claims(cfg, claims)
                    action = "auth.oidc.provision"
                else:
                    return RedirectResponse("/login?sso_error=1", status_code=302)
                base = username
                candidate = base
                suffix = 1
                while session.scalar(select(User).where(User.username == candidate)):
                    suffix += 1
                    candidate = f"{base}-{suffix}"[:80]
                user = User(
                    username=candidate,
                    display_name=display,
                    email=email or None,
                    password_hash=None,
                    role=role,
                    enabled=True,
                    auth_source="oidc",
                    oidc_issuer=cfg.issuer,
                    oidc_subject=subject,
                    group_names=[str(group) for group in groups][:50],
                    created_at=utcnow(),
                )
                session.add(user)
                session.flush()
                if invite is not None:
                    invite.used_at = utcnow()
                    invite.accepted_by_id = user.id
                    invite_workspace = session.get(Workspace, invite.workspace_id) if invite.workspace_id else None
                    ensure_membership(session, invite_workspace.id if invite_workspace else 1, user.id, role=role)
                    record_audit(
                        session,
                        {"uid": user.id, "user": user.username, "workspace_id": invite_workspace.id if invite_workspace else 1},
                        "invite.accept",
                        "invite",
                        invite.id,
                        {"role": role, "method": "oidc"},
                    )
                workspace = ensure_workspace(session, complete=True)
                if user_count == 0:
                    workspace.owner_id = user.id
                    sync_default_membership(session, user)
                elif invite is None:
                    ensure_membership(session, workspace.id, user.id, role=role)
            else:
                if cfg.active_claim and claims_mark_deprovisioned(cfg, claims):
                    if user.enabled:
                        deprovision_user(
                            session,
                            user,
                            actor={"uid": user.id, "user": user.username},
                            reason="idp_deprovision",
                        )
                        session.commit()
                    return RedirectResponse("/login?sso_error=1", status_code=302)
                if not user.enabled:
                    return RedirectResponse("/login?sso_error=1", status_code=302)
                groups = claims.get(cfg.groups_claim) or []
                if isinstance(groups, str):
                    groups = [groups]
                user.display_name = display or user.display_name
                user.email = email or user.email
                user.group_names = [str(group) for group in groups][:50]
                if cfg.admin_groups or cfg.operator_groups:
                    user.role = role_from_claims(cfg, claims, existing_role=user.role)
                default_ws = ensure_workspace(session, complete=True)
                if session.get(WorkspaceMember, (default_ws.id, user.id)) is None:
                    ensure_membership(session, default_ws.id, user.id, role=user.role)
                elif user.auth_source == "oidc" and (cfg.admin_groups or cfg.operator_groups):
                    # Keep the default workspace membership aligned with IdP group roles.
                    sync_default_membership(session, user)
                action = "auth.oidc.login"
            user.last_login_at = utcnow()
            record_audit(
                session,
                {"uid": user.id, "user": user.username},
                action,
                "user",
                user.id,
                {"method": "oidc", "role": user.role, "workspace": workspace_name(session)},
            )
            session.commit()
            response = RedirectResponse(_safe_next(request.cookies.get(NEXT_COOKIE)), status_code=302)
            _set_session(request, response, user)
            for name in (STATE_COOKIE, NONCE_COOKIE, VERIFIER_COOKIE, NEXT_COOKIE):
                response.delete_cookie(name, path="/")
            return response
