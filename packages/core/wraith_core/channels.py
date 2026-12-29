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
import json
import os
import re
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
SIGNATURE_PREVIOUS_HEADER = "X-Wraith-Signature-Previous"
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
    previous_secret: Optional[str] = None,
    extra_headers: Optional[Dict[str, str]] = None,
) -> Dict[str, str]:
    headers: Dict[str, str] = {
        "Content-Type": "application/json",
        "User-Agent": USER_AGENT,
    }
    if extra_headers:
        headers.update(extra_headers)
    if delivery_key:
        headers[DELIVERY_HEADER] = str(delivery_key)
    if event:
        headers[EVENT_HEADER] = str(event)
    if secret or previous_secret:
        ts = int(time.time() if timestamp is None else timestamp)
        if secret:
            headers[TIMESTAMP_HEADER] = str(ts)
            headers[SIGNATURE_HEADER] = sign_webhook(secret, ts, body)
        if previous_secret:
            # During rotation overlap the receiver can verify either the new or
            # the previous key without a flag day.
            headers[SIGNATURE_PREVIOUS_HEADER] = sign_webhook(previous_secret, ts, body)
    return headers


def verify_webhook_signature(
    secret: "str | list[str] | tuple[str, ...] | set[str]",
    headers: Dict[str, Any],
    body: bytes,
    *,
    tolerance_seconds: int = SIGNATURE_TOLERANCE_SECONDS,
    now: Optional[int] = None,
    previous_secret: Optional[str] = None,
) -> bool:
    """Verify a Wraith webhook signature against the current and optional previous key."""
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
    keys: list[str] = []
    if isinstance(secret, str):
        keys.append(secret)
    else:
        keys.extend(str(item) for item in secret if item)
    if previous_secret:
        keys.append(previous_secret)
    previous_signature = lowered.get(SIGNATURE_PREVIOUS_HEADER.lower(), "")
    for key in keys:
        expected = sign_webhook(key, timestamp, body)
        if hmac.compare_digest(expected, signature):
            return True
        if previous_signature and hmac.compare_digest(expected, previous_signature):
            return True
    return False


_HEADER_NAME_RE = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")

_FORBIDDEN_HEADERS = {
    "host",
    "content-length",
    "transfer-encoding",
    "connection",
    "upgrade",
    "x-wraith-signature",
    "x-wraith-signature-previous",
    "x-wraith-timestamp",
    "x-wraith-delivery",
    "x-wraith-event",
}


def normalize_custom_headers(headers: Optional[Dict[str, Any]]) -> Dict[str, str]:
    """Validate custom webhook headers; these values are encrypted at rest."""
    if not headers:
        return {}
    if not isinstance(headers, dict):
        raise ValueError("Custom headers must be an object of header names to values.")
    cleaned: Dict[str, str] = {}
    for raw_name, raw_value in headers.items():
        name = str(raw_name or "").strip()
        value = str(raw_value if raw_value is not None else "").strip()
        if not name or len(name) > 100 or _HEADER_NAME_RE.fullmatch(name) is None:
            raise ValueError(f"Invalid custom header name: {name or '(empty)'}.")
        if name.lower() in _FORBIDDEN_HEADERS:
            raise ValueError(f"Custom header {name} is reserved by Wraith delivery.")
        if len(value) > 2048 or any(ord(ch) < 32 for ch in value):
            raise ValueError(f"Invalid value for custom header {name}.")
        cleaned[name] = value
    if len(cleaned) > 20:
        raise ValueError("At most 20 custom headers are supported.")
    return cleaned


def validate_webhook_template(template: Optional[str]) -> Optional[str]:
    """Compile-check a custom webhook Jinja template (rendered in a sandbox)."""
    if template is None or not str(template).strip():
        return None
    text = str(template)
    if len(text) > 20000:
        raise ValueError("Webhook template must be 20,000 characters or fewer.")
    env = _template_env()
    try:
        env.parse(text)
    except Exception as exc:
        raise ValueError(f"Invalid webhook template: {exc}") from exc
    return text


def _template_env():
    from jinja2.sandbox import SandboxedEnvironment

    return SandboxedEnvironment(autoescape=False)


def render_webhook_template(template: Optional[str], payload: Dict[str, Any]) -> bytes:
    """Render a custom webhook body template with the event payload in a sandbox."""
    if template is None or not str(template).strip():
        return json.dumps(payload, ensure_ascii=False).encode("utf-8")
    try:
        rendered = _template_env().from_string(str(template)).render(**payload, payload=payload)
    except Exception as exc:
        raise ValueError(f"Webhook template rendering failed: {exc}") from exc
    return rendered.encode("utf-8")


def channel_type_info() -> Dict[str, Dict[str, str]]:
    return {key: dict(value) for key, value in CHANNEL_TYPE_INFO.items()}
