"""Security helpers: target URL policy, script limits, headers."""

import ipaddress
import os
import re
import socket
from typing import Optional
from urllib.parse import urljoin, urlparse

MAX_SCRIPT_BYTES = int(os.getenv("MAX_SCRIPT_BYTES", "100000"))
BLOCKED_HOSTNAMES = {
    "localhost",
    "localhost.localdomain",
    "ip6-localhost",
    "ip6-loopback",
    "metadata",
    "metadata.google.internal",
    "metadata.azure.internal",
}
BLOCKED_SUFFIXES = (
    ".local",
    ".localhost",
    ".internal",
    ".home.arpa",
    ".lan",
    ".nip.io",
    ".sslip.io",
    ".xip.io",
    ".localtest.me",
)
# Decimal/hex/octal IP encodings that bypass ipaddress() but resolve locally.
NUMERIC_HOST = re.compile(r"^(?:0x[0-9a-f]+|[0-9]+)(?:\.[0-9a-f]+)*$", re.I)


class UnsafeTargetError(ValueError):
    """A target URL is not allowed by the security policy."""


def _allow_private() -> bool:
    return os.getenv("ALLOW_PRIVATE_TARGETS", "0") in ("1", "true", "yes")


def _blocked_ip(value: str) -> bool:
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return False
    return any(
        (
            address.is_private,
            address.is_loopback,
            address.is_link_local,
            address.is_reserved,
            address.is_multicast,
            address.is_unspecified,
        )
    )


def validate_target_url(
    url: str,
    base: Optional[str] = None,
    allow_private: Optional[bool] = None,
    check_dns: bool = False,
) -> str:
    """Normalize and validate a user-supplied scrape target.

    Blocks credentials in URLs, non-HTTP schemes, localhost/private IPs and
    cloud metadata hostnames.  This is a server-side request forgery guard for
    the admin-controlled site form and scripts.
    """
    if not isinstance(url, str) or not url.strip():
        raise UnsafeTargetError("URL is empty.")
    candidate = url.strip()
    if base:
        candidate = urljoin(base, candidate)

    parsed = urlparse(candidate)
    if parsed.scheme not in ("http", "https"):
        raise UnsafeTargetError("Only http and https targets are allowed.")
    if parsed.username or parsed.password:
        raise UnsafeTargetError("Credentials in target URLs are not allowed.")
    hostname = (parsed.hostname or "").rstrip(".").lower()
    if not hostname:
        raise UnsafeTargetError("Target URL has no hostname.")
    try:
        port = parsed.port
    except ValueError as exc:
        raise UnsafeTargetError("Target URL has an invalid port.") from exc
    if port is not None and port == 0:
        raise UnsafeTargetError("Target port 0 is not allowed.")

    if allow_private is None:
        allow_private = _allow_private()
    if not allow_private:
        if hostname in BLOCKED_HOSTNAMES or hostname.endswith(BLOCKED_SUFFIXES):
            raise UnsafeTargetError(f"Target host {hostname!r} is not allowed.")
        try:
            ipaddress.ip_address(hostname)
            valid_ip_literal = True
        except ValueError:
            valid_ip_literal = False
        if not valid_ip_literal and NUMERIC_HOST.match(hostname):
            # A numeric host that is not a valid IP literal is an alternate
            # encoding (decimal/hex) and must not be resolved.
            raise UnsafeTargetError(
                f"Numeric host encoding {hostname!r} is not allowed."
            )
        if _blocked_ip(hostname):
            raise UnsafeTargetError(
                f"Private, loopback or reserved address {hostname!r} is not allowed."
            )
        if check_dns and not valid_ip_literal:
            scheme_port = port or (443 if parsed.scheme == "https" else 80)
            try:
                addresses = socket.getaddrinfo(
                    hostname, scheme_port, type=socket.SOCK_STREAM
                )
            except socket.gaierror as exc:
                raise UnsafeTargetError(
                    f"Target host {hostname!r} could not be resolved."
                ) from exc
            for info in addresses:
                resolved = str(info[4][0])
                if _blocked_ip(resolved):
                    raise UnsafeTargetError(
                        f"Target host {hostname!r} resolves to a private or reserved address and is not allowed."
                    )
    return candidate


def check_script_size(script: str) -> None:
    if script is None:
        return
    size = len(script.encode("utf-8", "replace"))
    if size > MAX_SCRIPT_BYTES:
        raise UnsafeTargetError(
            f"Script is too large ({size} bytes; limit {MAX_SCRIPT_BYTES})."
        )
