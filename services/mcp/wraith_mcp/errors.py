"""Sanitize internal infrastructure errors returned to MCP clients.

Tool data is passed through unchanged (including page text, HTML and item
values). This module only keeps internal transport/egress details out of error
messages and exposes a stable non-sensitive error category.
"""
from __future__ import annotations

import json
import re
from typing import Any, Optional, Tuple

_UNREACHABLE_HINTS = (
    "tor is unavailable", "no anonymity route", "egress attempts failed",
    "socks", "sslerror", "ssl:", "proxy", "timed out", "timeout",
    "connection refused", "connection reset", "name resolution", "dns",
    "could not fetch the page", "could not render", "playwright", "chromium",
    "connection closed", "connection aborted", "err_", "page.goto", "net::",
    "browser render failed",
)

_API_RE = re.compile(r"API (?:GET|POST|PATCH|PUT|DELETE) \S+ -> HTTP (\d{3}): (.*)", re.S)


def _parse_api_error(text: str) -> Optional[Tuple[int, Any]]:
    match = _API_RE.search(text)
    if not match:
        return None
    status = int(match.group(1))
    body = match.group(2).strip()
    try:
        parsed = json.loads(body)
    except Exception:
        return status, body
    if isinstance(parsed, dict) and "detail" in parsed:
        return status, parsed["detail"]
    return status, parsed


def _detail_message(detail: Any) -> str:
    if isinstance(detail, dict):
        return str(detail.get("message") or detail.get("error") or "")
    if isinstance(detail, list):
        return "; ".join(str(entry.get("msg") if isinstance(entry, dict) else entry) for entry in detail)
    return str(detail or "")


def _detail_category(detail: Any) -> str:
    if isinstance(detail, dict):
        value = str(detail.get("error_type") or "").strip()
        if value:
            return value
    text = _detail_message(detail).lower()
    if "no elements matched" in text or ("selector" in text and "not found" in text):
        return "selector_not_found"
    if "no sample data" in text or ("empty" in text and "no items" in text):
        return "empty_page"
    if "timed out" in text or "timeout" in text:
        return "timeout"
    if "could not be rendered" in text or "browser runtime" in text or "playwright" in text:
        return "browser_render_failed"
    if "refused the anonymous" in text or "403" in text or "not allowed" in text:
        return "blocked"
    if "could not be reached anonymously" in text or "egress" in text or "tor is unavailable" in text:
        return "unreachable"
    if "refresh" in text or "run failed" in text:
        return "run_failed"
    if "invalid" in text or "is required" in text or "must be" in text:
        return "validation_error"
    return "error"


def _category_for_status(status: int, detail: Any) -> str:
    if status == 401:
        return "authentication_required"
    if status == 403:
        return "permission_denied"
    if status == 404:
        return "not_found"
    if status == 409:
        return "conflict"
    category = _detail_category(detail)
    if category not in ("error",):
        return category
    if status in (400, 422):
        return "validation_error"
    if status >= 500:
        return "run_failed" if "refresh" in _detail_message(detail).lower() else "server_error"
    return "error"


def clean_error(value: Any) -> str:
    """Turn internal infrastructure errors into operator-safe messages."""
    text = str(value or "").strip()
    low = text.lower()
    api = _parse_api_error(text)
    if api is not None:
        status, detail = api
        message = _detail_message(detail)
        low = (message or text).lower()
        category = _category_for_status(status, detail)
        if category in ("timeout", "unreachable", "browser_render_failed"):
            return "The page could not be reached anonymously right now. Try again in a moment."
        if category == "blocked" or "not allowed" in low or "unsafe" in low:
            return "That address is not allowed." if ("not allowed" in low or "unsafe" in low) else "The target site blocked the anonymous request."
        if category == "permission_denied":
            return "Your account role is not allowed to perform this action."
        if category == "authentication_required":
            return "Sign in or use a valid personal token."
        if category == "not_found":
            return "The requested record was not found."
        if category == "conflict":
            return "Something with that name already exists."
        if category == "selector_not_found":
            return "No elements matched that selector."
        if category == "empty_page":
            return "The page returned no usable content or sample items."
        if category == "run_failed":
            return "The run could not be completed. Check the source and try again."
        if category == "server_error":
            return "The request could not be completed right now. Try again in a moment."
        prefix = re.sub(
            r"^(RuntimeError|ValueError|HTTPException|Exception):\s*",
            "",
            message or "The request could not be completed. Check the inputs and try again.",
        )
        return prefix[:500]
    if any(hint in low for hint in _UNREACHABLE_HINTS):
        return "The page could not be reached anonymously right now. Try again in a moment."
    if "requires operator role" in low or "requires admin role" in low or "account role" in low:
        return "Your account role is not allowed to perform this action."
    if "unsafe" in low or "not allowed" in low:
        return "That address is not allowed."
    if "not found" in low or "404" in low:
        return "The requested record was not found."
    if "already exists" in low or "409" in low:
        return "Something with that name already exists."
    if len(text) > 500:
        return "The request could not be completed. Check the inputs and try again."
    prefix = re.sub(r"^(RuntimeError|ValueError|HTTPException|Exception):\s*", "", text)
    return prefix[:500]


def error_category(value: Any) -> str:
    """Return a stable, non-sensitive error category for MCP consumers."""
    text = str(value or "")
    low = text.lower()
    api = _parse_api_error(text)
    if api is not None:
        status, detail = api
        return _category_for_status(status, detail)
    if "http 403" in low or "requires operator role" in low or "requires admin role" in low or "account role" in low:
        return "permission_denied"
    if "http 401" in low or "authentication required" in low:
        return "authentication_required"
    if "http 404" in low or "not found" in low:
        return "not_found"
    if "http 409" in low or "already exists" in low:
        return "conflict"
    return _detail_category(text)
