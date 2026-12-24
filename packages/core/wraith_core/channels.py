"""Channel validation, signing and safe-delivery helpers.

Channel URLs are credentials in their own right, so they are encrypted at rest
and never rendered in full. Generic webhook deliveries are signed with a
per-channel secret using an HMAC-SHA256, timestamped signature so receivers can
verify authenticity and reject replayed requests.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import os
import secrets
import time
from typing import Any, Dict, Optional
from urllib.parse import urlsplit

CHANNEL_TYPES = ("webhook", "slack", "discord")
CHANNEL_MODES = ("digest", "per_item")
CHANNEL_TYPE_INFO = {
    "webhook": {
        "label": "Webhook",
        "description": "Signed JSON POST to any HTTPS endpoint you control.",
    },
    "slack": {
        "label": "Slack",
        "description": "Incoming webhook for a Slack channel.",
    },
    "discord": {
        "label": "Discord",
        "description": "Incoming webhook for a Discord channel.",
    },
}
SIGNATURE_HEADER = "X-Wraith-Signature"
TIMESTAMP_HEADER = "X-Wraith-Timestamp"
DELIVERY_HEADER = "X-Wraith-Delivery"
EVENT_HEADER = "X-Wraith-Event"
USER_AGENT = "Wraith-Delivery/1.0"
SIGNATURE_TOLERANCE_SECONDS = 300


def _allow_private_webhooks() -> bool:
    return os.getenv("WRAITH_ALLOW_PRIVATE_WEBHOOKS", "0").lower() in ("1", "true", "yes", "on")


def validate_channel_type(value: str) -> str:
    channel_type = str(value or "").strip().lower()
    if channel_type not in CHANNEL_TYPES:
        raise ValueError("Channel type must be webhook, slack or discord.")
    return channel_type


def validate_channel_mode(value: str) -> str:
    mode = str(value or "").strip().lower()
    if mode not in CHANNEL_MODES:
        raise ValueError("Delivery mode must be digest or per_item.")
    return mode


def _is_private_host(host: str) -> bool:
    lowered = host.lower().rstrip(".")
    if lowered == "localhost" or lowered.endswith(".localhost"):
        return True
    try:
        address = ipaddress.ip_address(lowered)
    except ValueError:
        return False
    return bool(
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_multicast
        or address.is_reserved
        or address.is_unspecified
    )


def validate_channel_url(url: str, channel_type: str = "webhook") -> str:
    """Validate and normalize a channel destination URL.

    Requires HTTPS, rejects embedded credentials and control characters, and
    blocks loopback/private/link-local literals unless explicitly allowed for a
    local deployment with WRAITH_ALLOW_PRIVATE_WEBHOOKS=1.
    """
    cleaned = str(url or "").strip()
    if not cleaned:
        raise ValueError("Channel URL is required.")
    if len(cleaned) > 2048:
        raise ValueError("Channel URL must be 2048 characters or fewer.")
    if any(ord(ch) < 32 or ch.isspace() for ch in cleaned):
        raise ValueError("Channel URL must not contain whitespace or control characters.")
    try:
        parts = urlsplit(cleaned)
    except Exception as exc:
        raise ValueError("Channel URL is invalid.") from exc
    allow_private = _allow_private_webhooks()
    if parts.scheme not in ("https", "http"):
        raise ValueError("Channel URL must use HTTPS.")
    if parts.scheme == "http" and not (allow_private and _is_private_host(parts.hostname or "")):
        raise ValueError("Channel URL must use HTTPS.")
    if parts.username or parts.password:
        raise ValueError("Channel URL must not contain embedded credentials.")
    host = (parts.hostname or "").strip()
    if not host:
        raise ValueError("Channel URL must include a hostname.")
    if not allow_private and _is_private_host(host):
        raise ValueError("Channel URL must not target a private, loopback or link-local address.")
    if channel_type in ("slack", "discord") and not parts.path.strip("/"):
        raise ValueError("Slack and Discord webhook URLs must include a path.")
    return cleaned


def generate_signing_secret() -> str:
    return "whsec_" + secrets.token_urlsafe(32)


def sign_webhook(secret: str, timestamp: int | str, body: bytes) -> str:
    ts = str(timestamp)
    message = ts.encode("ascii") + b"." + body
    digest = hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()
    return f"t={ts},v1={digest}"


def webhook_headers(
    *,
    secret: Optional[str],
    body: bytes,
    delivery_key: Optional[str] = None,
    event: Optional[str] = None,
    timestamp: Optional[int] = None,
) -> Dict[str, str]:
    headers: Dict[str, str] = {
        "Content-Type": "application/json",
        "User-Agent": USER_AGENT,
    }
    if delivery_key:
        headers[DELIVERY_HEADER] = str(delivery_key)
    if event:
        headers[EVENT_HEADER] = str(event)
    if secret:
        ts = int(time.time() if timestamp is None else timestamp)
        headers[TIMESTAMP_HEADER] = str(ts)
        headers[SIGNATURE_HEADER] = sign_webhook(secret, ts, body)
    return headers


def verify_webhook_signature(
    secret: str,
    headers: Dict[str, Any],
    body: bytes,
    *,
    tolerance_seconds: int = SIGNATURE_TOLERANCE_SECONDS,
    now: Optional[int] = None,
) -> bool:
    """Verify a Wraith webhook signature; handy for receivers and tests."""
    lowered = {str(key).lower(): str(value) for key, value in headers.items()}
    signature = lowered.get(SIGNATURE_HEADER.lower(), "")
    timestamp = lowered.get(TIMESTAMP_HEADER.lower(), "")
    if not signature or not timestamp:
        return False
    try:
        ts = int(timestamp)
    except ValueError:
        return False
    current = int(time.time() if now is None else now)
    if tolerance_seconds > 0 and abs(current - ts) > tolerance_seconds:
        return False
    expected = sign_webhook(secret, timestamp, body)
    return hmac.compare_digest(expected, signature)


def channel_type_info() -> Dict[str, Dict[str, str]]:
    return {key: dict(value) for key, value in CHANNEL_TYPE_INFO.items()}
