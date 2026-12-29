"""Single-admin authentication and CSRF helpers."""

import hashlib
import hmac
import logging
import os
import secrets
from datetime import datetime, timezone
from dataclasses import dataclass
from typing import Any, Dict, Optional

from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

logger = logging.getLogger(__name__)

SESSION_COOKIE = "scraper_session"
SESSION_SALT = "wraith-session-v1"


class AuthConfigError(RuntimeError):
    pass


@dataclass
class AdminConfig:
    username: str
    password_hash: str
    secret: str
    cookie_secure: bool = False
    session_hours: int = 12

    @property
    def max_age(self) -> int:
        return max(1, self.session_hours) * 3600


def hash_password(password: str, salt: Optional[bytes] = None) -> str:
    """Return a scrypt password hash in ``scrypt$salt$hash`` form."""
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32
    )
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password_hash: str, password: str) -> bool:
    try:
        scheme, salt_hex, digest_hex = password_hash.split("$", 2)
        if scheme != "scrypt":
            return False
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(digest_hex)
        actual = hashlib.scrypt(
            password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32
        )
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


def load_admin_config() -> AdminConfig:
    username = os.getenv("ADMIN_USERNAME", "admin").strip() or "admin"
    password = os.getenv("ADMIN_PASSWORD")
    password_hash = os.getenv("ADMIN_PASSWORD_HASH")

    if password_hash:
        pass
    elif password:
        if len(password) < 8 and os.getenv("ALLOW_WEAK_ADMIN") != "1":
            raise AuthConfigError(
                "ADMIN_PASSWORD must be at least 8 characters "
                "(or set ALLOW_WEAK_ADMIN=1 for local experiments)."
            )
        password_hash = hash_password(password)
    elif os.getenv("WRAITH_INSECURE_DEFAULT") == "1":
        logger.warning(
            "Using the insecure default admin/admin login. "
            "Set ADMIN_PASSWORD before exposing this app."
        )
        password_hash = hash_password("admin")
    else:
        # No legacy bootstrap admin configured: the first-run wizard creates
        # the first admin account instead.
        password_hash = ""

    secret = os.getenv("SESSION_SECRET")
    if not secret:
        logger.warning(
            "SESSION_SECRET is not set; using an ephemeral secret "
            "(sessions end when the process restarts)."
        )
        secret = secrets.token_urlsafe(32)

    return AdminConfig(
        username=username,
        password_hash=password_hash,
        secret=secret,
        cookie_secure=os.getenv("COOKIE_SECURE", "0") in ("1", "true", "yes"),
        session_hours=int(os.getenv("SESSION_HOURS", "12")),
    )


def serializer_for(config: AdminConfig) -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(config.secret, salt=SESSION_SALT)


def new_csrf() -> str:
    return secrets.token_urlsafe(32)


def read_session(serializer: URLSafeTimedSerializer, raw: Optional[str], max_age: int) -> Dict[str, Any]:
    if not raw:
        return {}
    try:
        value = serializer.loads(raw, max_age=max_age)
    except (BadSignature, SignatureExpired):
        return {}
    return value if isinstance(value, dict) else {}


def verify_csrf(session: Dict[str, Any], token: Optional[str]) -> bool:
    expected = str(session.get("csrf") or "")
    return bool(expected and token and hmac.compare_digest(expected, token))


ROLES = ("viewer", "operator", "admin")
ROLE_RANK = {"viewer": 1, "operator": 2, "admin": 3}

# Fine-grained permissions managed per user and enforced by the API and MCP.
PERMISSIONS = (
    "workspace:read",
    "pages:inspect",
    "sources:write",
    "jobs:write",
    "channels:write",
    "proxies:manage",
    "users:manage",
    "audit:view",
)
PERMISSION_LABELS = {
    "workspace:read": "View workspace and export data",
    "pages:inspect": "Inspect pages, validate and preview",
    "sources:write": "Create, edit, run and delete sources",
    "jobs:write": "Create, edit, run and delete jobs",
    "channels:write": "Manage delivery channels",
    "proxies:manage": "Manage the proxy pool",
    "users:manage": "Manage users, roles and permissions",
    "audit:view": "View the audit log",
}
ROLE_PERMISSIONS = {
    "viewer": ["workspace:read", "pages:inspect"],
    "operator": ["workspace:read", "pages:inspect", "sources:write", "jobs:write", "channels:write"],
    "admin": list(PERMISSIONS),
}


def permissions_for_role(role: str) -> list[str]:
    return list(ROLE_PERMISSIONS.get(role, ROLE_PERMISSIONS["viewer"]))


def normalize_permissions(values: Any) -> Optional[list[str]]:
    """Validate and de-duplicate a custom permission list; None resets to role defaults."""
    if values is None:
        return None
    if isinstance(values, str):
        values = [part.strip() for part in values.split(",") if part.strip()]
    if not isinstance(values, (list, tuple, set)):
        raise ValueError("Permissions must be a list.")
    cleaned: list[str] = []
    for value in values:
        name = str(value).strip()
        if name not in PERMISSIONS:
            raise ValueError(f"Unknown permission: {name}")
        if name not in cleaned:
            cleaned.append(name)
    return cleaned


def effective_permissions(user_or_role: Any, custom_permissions: Optional[Any] = None) -> list[str]:
    """Resolve effective permissions for a User model or role string."""
    if hasattr(user_or_role, "role"):
        role = str(getattr(user_or_role, "role") or "viewer")
        custom = getattr(user_or_role, "permissions", None) if custom_permissions is None else custom_permissions
    else:
        role = str(user_or_role or "viewer")
        custom = custom_permissions
    if custom is None:
        return permissions_for_role(role)
    try:
        cleaned = normalize_permissions(custom)
    except ValueError:
        return []
    return cleaned or []


def intersect_permissions(permissions: list[str], allowed: list[str]) -> list[str]:
    allowed_set = set(allowed)
    return [permission for permission in permissions if permission in allowed_set]


def new_api_token() -> tuple[str, str, str]:
    """Return (raw token, sha256 hash, display prefix)."""
    raw = "wraith_pat_" + secrets.token_urlsafe(32)
    return raw, hash_api_token(raw), raw[:16]


def hash_api_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def ensure_bootstrap_admin(factory, admin: AdminConfig) -> None:
    """Create the env-configured local admin if no users exist yet."""
    from sqlalchemy import func, select
    from wraith_core.models import User

    if not admin.password_hash:
        return
    from wraith_core.models import WorkspaceMember
    from wraith_core.setup import ensure_workspace

    with factory() as session:
        count = session.scalar(select(func.count()).select_from(User))
        if count and count > 0:
            return
        user = User(
            username=admin.username,
            display_name=admin.username,
            password_hash=admin.password_hash,
            role="admin",
            enabled=True,
            auth_source="local",
            created_at=datetime.now(timezone.utc),
        )
        session.add(user)
        session.flush()
        workspace = ensure_workspace(session, owner_id=user.id)
        if workspace.owner_id is None:
            workspace.owner_id = user.id
        session.add(WorkspaceMember(workspace_id=workspace.id, user_id=user.id, role="admin", permissions=None, created_at=datetime.now(timezone.utc)))
        session.commit()


def user_public(user) -> Dict[str, Any]:
    return {
        "id": user.id,
        "username": user.username,
        "display_name": user.display_name or user.username,
        "email": user.email,
        "role": user.role,
        "permissions": list(user.permissions) if user.permissions is not None else None,
        "effective_permissions": effective_permissions(user),
        "enabled": bool(user.enabled),
        "auth_source": user.auth_source,
        "group_names": list(user.group_names or []),
        "created_at": user.created_at.isoformat() if user.created_at else None,
        "last_login_at": user.last_login_at.isoformat() if user.last_login_at else None,
    }
