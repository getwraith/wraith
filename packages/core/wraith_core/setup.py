"""First-run workspace setup and team invitation helpers."""
from __future__ import annotations

import datetime
import hmac
import os
import secrets
from typing import Any, Dict, Optional

from wraith_core.auth import ROLES, hash_api_token
from wraith_core.models import UserInvite, Workspace, utcnow
from wraith_core.workspaces import ensure_workspace as _ensure_workspace, workspace_name as _workspace_name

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


def ensure_workspace(session, name: Optional[str] = None, *, complete: bool = False, owner_id: Optional[int] = None) -> Workspace:
    return _ensure_workspace(session, name, complete=complete, owner_id=owner_id, workspace_id=1)


def workspace_name(session) -> str:
    return _workspace_name(session)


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
        "workspace_id": getattr(invite, "workspace_id", 1),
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
