"""First-run workspace setup and team invitation helpers."""
from __future__ import annotations

import datetime
import hmac
import os
import secrets
from typing import Any, Dict, Optional

from wraith_core.auth import ROLES, hash_api_token
from wraith_core.models import UserInvite, Workspace, utcnow

INVITE_PREFIX = "wraith_invite_"
DEFAULT_WORKSPACE_NAME = "Wraith"


def _aware(value: Optional[datetime.datetime]) -> Optional[datetime.datetime]:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=datetime.timezone.utc)
    return value


def clean_workspace_name(value: Optional[str]) -> str:
    name = str(value or "").strip() or DEFAULT_WORKSPACE_NAME
    return name[:80]


def ensure_workspace(session, name: Optional[str] = None, *, complete: bool = False) -> Workspace:
    workspace = session.get(Workspace, 1)
    if workspace is None:
        workspace = Workspace(
            id=1,
            name=clean_workspace_name(name),
            setup_completed_at=utcnow() if complete else None,
            created_at=utcnow(),
        )
        session.add(workspace)
        session.flush()
    else:
        if name:
            workspace.name = clean_workspace_name(name)
        if complete and workspace.setup_completed_at is None:
            workspace.setup_completed_at = utcnow()
    return workspace


def workspace_name(session) -> str:
    workspace = session.get(Workspace, 1)
    return workspace.name if workspace else DEFAULT_WORKSPACE_NAME


def new_invite_token() -> tuple[str, str]:
    raw = INVITE_PREFIX + secrets.token_urlsafe(24)
    return raw, hash_api_token(raw)


def normalize_invite_role(value: Optional[str]) -> str:
    role = str(value or "viewer").strip().lower()
    if role not in ROLES:
        raise ValueError("Invite role must be viewer, operator or admin.")
    return role


def invite_expiry(days: int = 7) -> datetime.datetime:
    try:
        days = int(days)
    except (TypeError, ValueError):
        days = 7
    days = max(1, min(days, 30))
    return utcnow() + datetime.timedelta(days=days)


def invite_is_active(invite: UserInvite) -> bool:
    expires = _aware(invite.expires_at)
    return invite.used_at is None and expires is not None and expires > utcnow()


def invite_public(invite: UserInvite, *, accepted_by: Optional[str] = None) -> Dict[str, Any]:
    return {
        "id": invite.id,
        "email": invite.email,
        "role": invite.role,
        "created_by_id": invite.created_by_id,
        "accepted_by": accepted_by,
        "used_at": invite.used_at.isoformat() if invite.used_at else None,
        "expires_at": invite.expires_at.isoformat() if invite.expires_at else None,
        "created_at": invite.created_at.isoformat() if invite.created_at else None,
        "active": invite_is_active(invite),
    }


def invite_url(token: str) -> str:
    base = os.getenv("WRAITH_PUBLIC_URL", "").strip().rstrip("/")
    path = f"/invite/{token}"
    return f"{base}{path}" if base else path


def setup_token_required() -> bool:
    return bool(os.getenv("WRAITH_SETUP_TOKEN", "").strip())


def verify_setup_token(supplied: Optional[str]) -> bool:
    expected = os.getenv("WRAITH_SETUP_TOKEN", "").strip()
    if not expected:
        return True
    return bool(supplied and hmac.compare_digest(expected, str(supplied)))
