"""Redirect- and DNS-aware target fetching for worker engines."""
from __future__ import annotations

from typing import Any, Optional
from urllib.parse import urljoin

from anonymity.egress import EgressError
from wraith_core.security import UnsafeTargetError, validate_target_url

_REDIRECT_STATUSES = (301, 302, 303, 307, 308)
_BROWSER_SAFE_SCHEMES = ("data:", "blob:", "about:")


def _is_direct(egress: Any) -> bool:
    config = getattr(egress, "config", None)
    return str(getattr(config, "mode", "") or "").lower() == "direct"


def validate_worker_url(url: str, egress: Any, *, base: Optional[str] = None) -> str:
    """Validate a target URL; resolve DNS only for explicit direct egress."""
    return validate_target_url(url, base=base, check_dns=_is_direct(egress))


def _send_once(egress: Any, method: str, url: str, kwargs: dict) -> Any:
    request = getattr(egress, "request", None)
    if callable(request):
        return request(method, url, allow_redirects=False, **kwargs)
    # Test doubles and simple clients only expose .get().
    try:
        return egress.get(url, allow_redirects=False, **kwargs)
    except TypeError:
        return egress.get(url, **kwargs)


def safe_request(
    egress: Any,
    method: str,
    url: str,
    *,
    max_redirects: Optional[int] = None,
    **kwargs: Any,
) -> Any:
    """Follow redirects manually, validating every hop before it is requested."""
    current = validate_worker_url(url, egress)
    if max_redirects is None:
        config = getattr(egress, "config", None)
        max_redirects = int(getattr(config, "max_redirects", 5) or 5)
    limit = max(0, int(max_redirects))
    request_method = method.upper()
    request_kwargs = dict(kwargs)
    for _ in range(limit + 1):
        response = _send_once(egress, request_method, current, request_kwargs)
        status = int(getattr(response, "status_code", 200) or 200)
        headers = getattr(response, "headers", None) or {}
        location = headers.get("location") if hasattr(headers, "get") else None
        if status in _REDIRECT_STATUSES and location:
            nxt = urljoin(current, str(location).strip())
            try:
                current = validate_worker_url(nxt, egress)
            except UnsafeTargetError:
                close = getattr(response, "close", None)
                if callable(close):
                    close()
                raise
            if status == 303 or (request_method == "POST" and status in (301, 302)):
                request_method = "GET"
                request_kwargs.pop("data", None)
            continue
        if not getattr(response, "url", None):
            try:
                response.url = current
            except Exception:
                pass
        return response
    raise EgressError("Too many redirects.")


def safe_get(egress: Any, url: str, **kwargs: Any) -> Any:
    return safe_request(egress, "GET", url, **kwargs)


def browser_url_allowed(url: str, egress: Any) -> None:
    """Raise UnsafeTargetError when a browser request target is not allowed."""
    value = str(url or "").strip()
    if not value or value.lower().startswith(_BROWSER_SAFE_SCHEMES):
        return
    if not value.lower().startswith(("http://", "https://")):
        raise UnsafeTargetError("Only HTTP and HTTPS requests are allowed.")
    validate_worker_url(value, egress)


def install_browser_guard(context: Any, egress: Any) -> None:
    """Install a Playwright route guard that validates navigations and subrequests."""
    def handler(route: Any, request: Any) -> None:
        try:
            browser_url_allowed(str(getattr(request, "url", "") or ""), egress)
        except UnsafeTargetError:
            route.abort("blockedbyclient")
            return
        route.continue_()

    context.route("**/*", handler)
