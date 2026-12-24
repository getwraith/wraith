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
        raise AuthConfigError(
            "Set ADMIN_PASSWORD (or ADMIN_PASSWORD_HASH) before starting the "
            "Wraith. For a local throwaway instance set WRAITH_INSECURE_DEFAULT=1."
        )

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

    with factory() as session:
        count = session.scalar(select(func.count()).select_from(User))
        if count and count > 0:
            return
        session.add(
            User(
                username=admin.username,
                display_name=admin.username,
                password_hash=admin.password_hash,
                role="admin",
                enabled=True,
                auth_source="local",
                created_at=datetime.now(timezone.utc),
            )
        )
        session.commit()


def user_public(user) -> Dict[str, Any]:
    return {
        "id": user.id,
        "username": user.username,
        "display_name": user.display_name or user.username,
        "email": user.email,
        "role": user.role,
        "enabled": bool(user.enabled),
        "auth_source": user.auth_source,
        "created_at": user.created_at.isoformat() if user.created_at else None,
        "last_login_at": user.last_login_at.isoformat() if user.last_login_at else None,
    }
