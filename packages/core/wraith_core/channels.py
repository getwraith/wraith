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
import posixpath
import re
import secrets
import time
from typing import Any, Dict, Optional
from urllib.parse import parse_qs, unquote, urlsplit

CHANNEL_TYPES = ("webhook", "slack", "discord", "sftp", "local", "apprise")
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
    "sftp": {
        "label": "SFTP",
        "description": "Upload JSON result files to a directory on an SFTP server.",
    },
    "local": {
        "label": "Local folder",
        "description": "Write JSON result files to a folder on an attached volume.",
    },
    "apprise": {
        "label": "Apprise",
        "description": "Send notifications through Apprise service URLs.",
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
    for name in ("WRAITH_ALLOW_PRIVATE_DESTINATIONS", "WRAITH_ALLOW_PRIVATE_WEBHOOKS"):
        if os.getenv(name, "0").lower() in ("1", "true", "yes", "on"):
            return True
    return False


def validate_channel_type(value: str) -> str:
    channel_type = str(value or "").strip().lower()
    if channel_type not in CHANNEL_TYPES:
        raise ValueError("Channel type must be webhook, slack, discord, sftp, local or apprise.")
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


def _validate_http_channel_url(cleaned: str, channel_type: str) -> str:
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


_SFTP_QUERY_KEYS = {"key", "passphrase", "known_hosts", "host_key", "insecure", "timeout"}


def _sftp_query_value(query: Dict[str, list], name: str) -> Optional[str]:
    values = query.get(name)
    if not values:
        return None
    if len(values) > 1:
        raise ValueError(f"SFTP option {name} must be provided once.")
    return values[0]


def parse_sftp_url(url: str) -> Dict[str, Any]:
    """Parse an SFTP destination URL, including optional encrypted query options."""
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
    if parts.scheme.lower() != "sftp":
        raise ValueError("SFTP destination must use sftp://.")
    if parts.fragment:
        raise ValueError("SFTP destination must not include a fragment.")
    username = unquote(parts.username or "")
    if not username:
        raise ValueError("SFTP URL must include a username (sftp://user@host:22/path).")
    password = unquote(parts.password) if parts.password is not None else None
    host = (parts.hostname or "").strip()
    if not host:
        raise ValueError("SFTP URL must include a hostname.")
    try:
        port = parts.port or 22
    except ValueError as exc:
        raise ValueError("SFTP port is invalid.") from exc
    if not 1 <= int(port) <= 65535:
        raise ValueError("SFTP port must be between 1 and 65535.")
    if not _allow_private_webhooks() and _is_private_host(host):
        raise ValueError("Channel URL must not target a private, loopback or link-local address.")
    raw_path = unquote(parts.path or "")
    if not raw_path:
        raise ValueError("SFTP URL must include a target directory path.")
    path = posixpath.normpath(raw_path)
    if not path.startswith("/"):
        path = "/" + path
    if path.startswith("//"):
        path = "/" + path.lstrip("/")
    query = parse_qs(parts.query, keep_blank_values=True)
    unknown = sorted(set(query) - _SFTP_QUERY_KEYS)
    if unknown:
        raise ValueError("Unsupported SFTP option(s): " + ", ".join(unknown) + ".")
    key_path = _sftp_query_value(query, "key")
    passphrase = _sftp_query_value(query, "passphrase")
    known_hosts = _sftp_query_value(query, "known_hosts")
    host_key = _sftp_query_value(query, "host_key")
    insecure_raw = _sftp_query_value(query, "insecure")
    insecure = False
    if insecure_raw is not None:
        lowered = insecure_raw.strip().lower()
        if lowered in ("1", "true", "yes", "on"):
            insecure = True
        elif lowered not in ("0", "false", "no", "off", ""):
            raise ValueError("SFTP option insecure must be true or false.")
    timeout_raw = _sftp_query_value(query, "timeout")
    timeout = 15.0
    if timeout_raw is not None and timeout_raw != "":
        try:
            timeout = float(timeout_raw)
        except ValueError as exc:
            raise ValueError("SFTP option timeout must be a number of seconds.") from exc
        if not 1 <= timeout <= 300:
            raise ValueError("SFTP option timeout must be between 1 and 300 seconds.")
    if key_path is not None and not key_path.strip():
        raise ValueError("SFTP option key must be a file path.")
    if known_hosts is not None and not known_hosts.strip():
        raise ValueError("SFTP option known_hosts must be a file path.")
    if host_key is not None and not host_key.strip():
        raise ValueError("SFTP option host_key must be a key or SHA256 fingerprint.")
    return {
        "url": cleaned,
        "username": username,
        "password": password,
        "host": host,
        "port": int(port),
        "path": path,
        "key": key_path or None,
        "passphrase": passphrase or None,
        "known_hosts": known_hosts or None,
        "host_key": host_key or None,
        "insecure": insecure,
        "timeout": timeout,
    }


def local_delivery_root() -> str:
    """Return the configured root directory for local delivery channels."""
    configured = os.getenv("WRAITH_LOCAL_DELIVERY_DIR", "").strip()
    if configured:
        return os.path.abspath(configured)
    data_dir = os.getenv("WRAITH_DATA_DIR", "").strip() or "/app/data"
    return os.path.join(os.path.abspath(data_dir), "deliveries")


def resolve_local_delivery_path(url: str) -> str:
    """Resolve a local channel destination and enforce the configured root."""
    cleaned = str(url or "").strip()
    if not cleaned:
        raise ValueError("Channel URL is required.")
    if len(cleaned) > 2048:
        raise ValueError("Channel URL must be 2048 characters or fewer.")
    if any(ord(ch) < 32 or ch.isspace() for ch in cleaned):
        raise ValueError("Channel URL must not contain whitespace or control characters.")
    if cleaned.startswith("local://"):
        raw = cleaned[len("local://"):]
        if not raw:
            raise ValueError("Local destination needs a subfolder or path (for example local://exports).")
        if "?" in raw or "#" in raw:
            raise ValueError("Local destination must not include a query or fragment.")
        candidate = raw if raw.startswith("/") else os.path.join(local_delivery_root(), raw)
    elif cleaned.startswith("file://"):
        try:
            parts = urlsplit(cleaned)
        except Exception as exc:
            raise ValueError("Channel URL is invalid.") from exc
        if parts.netloc or parts.query or parts.fragment:
            raise ValueError("file:// destinations must be a plain absolute path without host, query or fragment.")
        candidate = unquote(parts.path or "")
        if not candidate:
            raise ValueError("file:// destination must include an absolute path.")
    elif cleaned.startswith("/"):
        if "?" in cleaned or "#" in cleaned:
            raise ValueError("Local destination must not include a query or fragment.")
        candidate = cleaned
    else:
        raise ValueError("Local destination must use local://<subfolder> or an absolute path inside the configured delivery directory.")
    root = os.path.realpath(local_delivery_root())
    target = os.path.realpath(candidate)
    try:
        inside = os.path.commonpath([root, target]) == root
    except ValueError:
        inside = False
    if not inside:
        raise ValueError("Local destination must stay inside the configured delivery directory.")
    return target


def _validate_apprise_url(cleaned: str) -> str:
    if len(cleaned) > 8192:
        raise ValueError("Apprise destination must be 8192 characters or fewer.")
    if any(ord(ch) < 32 or ch.isspace() for ch in cleaned):
        raise ValueError("Channel URL must not contain whitespace or control characters.")
    try:
        import apprise
    except ImportError as exc:
        raise ValueError("Apprise delivery is not available on this server.") from exc
    try:
        client = apprise.Apprise()
        accepted = client.add(cleaned)
    except Exception as exc:
        raise ValueError("Invalid Apprise URL.") from exc
    if not accepted or len(client) == 0:
        raise ValueError("Invalid Apprise URL. Use one or more Apprise service URLs (for example json://, tgram://, mailto:// or discord://).")
    return cleaned


def validate_channel_url(url: str, channel_type: str = "webhook") -> str:
    """Validate and normalize a channel destination URL for its channel type."""
    cleaned = str(url or "").strip()
    if not cleaned:
        raise ValueError("Channel URL is required.")
    channel_type = validate_channel_type(channel_type)
    if channel_type in ("webhook", "slack", "discord"):
        return _validate_http_channel_url(cleaned, channel_type)
    if channel_type == "sftp":
        parse_sftp_url(cleaned)
        return cleaned
    if channel_type == "local":
        resolve_local_delivery_path(cleaned)
        return cleaned
    if channel_type == "apprise":
        return _validate_apprise_url(cleaned)
    raise ValueError("Unsupported channel type.")


def local_delivery_display(url: str) -> str:
    try:
        target = resolve_local_delivery_path(url)
        root = os.path.realpath(local_delivery_root())
        relative = os.path.relpath(target, root).replace(os.sep, "/")
        return "local://" + ("." if relative == "." else relative)
    except Exception:
        return "local://…"


def mask_channel_url(url: str, channel_type: str = "webhook") -> str:
    """Mask a destination URL without exposing credentials, query tokens or full paths."""
    if not url:
        return ""
    channel_type = str(channel_type or "webhook").strip().lower()
    if channel_type in ("webhook", "slack", "discord"):
        try:
            parsed = urlsplit(url)
            host = parsed.hostname or "webhook"
            path = parsed.path.rstrip("/")
            tail = path[-4:] if len(path) >= 4 else ""
            return f"{parsed.scheme}://{host}/…{tail}"
        except Exception:
            return "••••"
    if channel_type == "sftp":
        try:
            parts = urlsplit(url)
            host = parts.hostname or "sftp"
            port = f":{parts.port}" if parts.port else ""
            user = unquote(parts.username or "")
            auth = f"{user}@" if user else ""
            path = parts.path.rstrip("/")
            tail = path[-4:] if len(path) >= 4 else ""
            return f"sftp://{auth}{host}{port}/…{tail}"
        except Exception:
            return "sftp://••••"
    if channel_type == "local":
        return local_delivery_display(url)
    if channel_type == "apprise":
        try:
            scheme = urlsplit(str(url).split(",", 1)[0].strip()).scheme.lower()
        except Exception:
            scheme = ""
        return f"{scheme or 'apprise'}://…"
    return "••••"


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
