"""User-facing error text helpers shared by the API, worker and MCP layers."""
from __future__ import annotations

import re
from typing import Any

DEFAULT_RUN_ERROR = "The operation could not be completed. Check the source and try again."

_PREFIX = re.compile(r"^(?:[A-Za-z_][A-Za-z0-9_.]*(?:Error|Exception|Warning|Exit)):\s*")

# Infrastructure and implementation details must never reach operators or agents.
_INTERNAL_MARKERS = (
    "tor",
    "socks",
    "proxy",
    "egress",
    "playwright",
    "chromium",
    "selenium",
    "sslerror",
    "ssl:",
    "certificate",
    " dns",
    "dns ",
    "connection refused",
    "connection reset",
    "connection closed",
    "timed out",
    "timeout",
    "traceback",
    "sqlalchemy",
    "psycopg",
    "sqlite",
    "postgres",
    "operationalerror",
    "programmingerror",
    "integrityerror",
    "river",
    "outbox",
    "worker",
    "internal",
    "secret",
    "password",
    "token",
    'file "/',
    "/app/",
    ".py",
    "stdout",
    "stderr",
    "err_",
    "net::",
    "page.goto",
    "api get",
    "api post",
    "api patch",
    "api delete",
    "api put",
)


def public_error(value: Any, *, default: str = DEFAULT_RUN_ERROR) -> str:
    """Return a concise, operator-safe error message.

    Raw exception text is kept only when it looks like a product-level
    validation or user-input message. Transport, browser, database and queue
    details fall back to *default*.
    """
    text = str(value or "").strip()
    if not text:
        return default
    low = text.lower()
    if "not allowed" in low or "unsafe" in low:
        return "That address is not allowed."
    if any(marker in low for marker in _INTERNAL_MARKERS):
        return default
    if "\n" in text or "\r" in text:
        return default
    cleaned = _PREFIX.sub("", text).strip()
    if not cleaned or any(marker in cleaned.lower() for marker in _INTERNAL_MARKERS):
        return default
    return cleaned[:500]
