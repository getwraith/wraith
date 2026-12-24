"""Encryption-at-rest for channel webhook URLs."""

import base64
import hashlib
import threading
from typing import Dict
from urllib.parse import urlparse

from cryptography.fernet import Fernet, InvalidToken

_PREFIX = "v1:"
_lock = threading.Lock()
_cache: Dict[str, Fernet] = {}


def _fernet(secret: str) -> Fernet:
    if not secret:
        raise ValueError("A session secret is required to encrypt channels")
    with _lock:
        cached = _cache.get(secret)
        if cached is not None:
            return cached
        key = hashlib.scrypt(
            secret.encode("utf-8"),
            salt=b"wraith-channel-webhooks-v1",
            n=2**14,
            r=8,
            p=1,
            dklen=32,
        )
        fernet = Fernet(base64.urlsafe_b64encode(key))
        _cache[secret] = fernet
        return fernet


def encrypt_secret(value: str, secret: str) -> str:
    token = _fernet(secret).encrypt(value.encode("utf-8")).decode("ascii")
    return _PREFIX + token


def decrypt_secret(stored: str, secret: str) -> str:
    if not stored or not stored.startswith(_PREFIX):
        raise ValueError("Unknown channel secret format")
    try:
        return _fernet(secret).decrypt(
            stored[len(_PREFIX):].encode("ascii")
        ).decode("utf-8")
    except InvalidToken as exc:
        raise ValueError("Could not decrypt channel secret") from exc


def mask_webhook(url: str) -> str:
    """Never render a full webhook URL in HTML or logs."""
    if not url:
        return ""
    parsed = urlparse(url)
    host = parsed.hostname or "webhook"
    path = parsed.path.rstrip("/")
    tail = path[-4:] if len(path) >= 4 else ""
    return f"{parsed.scheme}://{host}/…{tail}"
