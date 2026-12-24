"""Read-only page tools for the agent: HTTP fetch and Playwright render.

Both honour the anonymity egress boundary and never bypass it.
"""

from __future__ import annotations

import logging
import time
from typing import Any, Dict, List
from urllib.parse import urljoin

from anonymity.egress import get_egress
from anonymity.useragents import random_user_agent
from wraith_worker.extract import clean_text, find_title, parse_html
from wraith_core.security import UnsafeTargetError
from wraith_worker.safe_fetch import install_browser_guard, safe_get, validate_worker_url

logger = logging.getLogger(__name__)

_TRANSIENT_NAV_MARKERS = (
    "err_connection_closed",
    "err_connection_reset",
    "err_connection_aborted",
    "err_connection_refused",
    "err_connection_failed",
    "err_timed_out",
    "err_timeout",
    "err_empty_response",
    "err_tunnel_connection_failed",
    "err_socks_connection_failed",
    "err_proxy_connection_failed",
    "timeout",
    "target closed",
    "page crashed",
)


def transient_nav_error(exc: BaseException) -> bool:
    text = str(exc).lower()
    return any(marker in text for marker in _TRANSIENT_NAV_MARKERS)


def content_signals(html: str) -> tuple:
    soup = parse_html(html)
    body = soup.body or soup
    chars = len(clean_text(body.get_text(" ", strip=True)))
    links = len(soup.select("a[href]"))
    nodes = len(soup.select("article, section, main, h1, h2, h3, li, table, form, div"))
    return chars, links, nodes


def is_thin_html(html: str) -> bool:
    """True when a rendered page looks like an empty placeholder/bootstrap shell."""
    if not html or not html.strip():
        return True
    chars, links, nodes = content_signals(html)
    return (chars < 80 and nodes < 3 and links < 2) or (chars < 300 and links == 0)


def _page_meaningful(page) -> bool:
    try:
        return bool(
            page.evaluate(
                """() => {
                    const text = document.body ? document.body.innerText.trim().length : 0;
                    const links = document.links ? document.links.length : 0;
                    const nodes = document.querySelectorAll('article,section,main,h1,h2,h3,li,table,form,div').length;
                    return !((text < 80 && nodes < 3 && links < 2) || (text < 300 && links === 0));
                }"""
            )
        )
    except Exception:
        return True


def settle_page(page, wait_ms: int = 0, max_extra_ms: int = 5000) -> None:
    """Wait for JS content to fill in when a page initially renders as a shell."""
    if wait_ms:
        page.wait_for_timeout(wait_ms)
    try:
        from wraith_worker.consent import dismiss_consent

        dismiss_consent(page)
    except Exception:
        logger.debug("Consent check failed", exc_info=True)
    deadline = time.monotonic() + max(0, max_extra_ms) / 1000.0
    while time.monotonic() < deadline:
        if _page_meaningful(page):
            return
        page.wait_for_timeout(400)


def _dom_outline(html: str, max_nodes: int = 80) -> Dict[str, Any]:
    soup = parse_html(html)
    tags: Dict[str, int] = {}
    nodes = []
    for element in soup.find_all(True):
        name = str(element.name or "").lower()
        if name in ("script", "style", "svg", "noscript", "iframe"):
            continue
        tags[name] = tags.get(name, 0) + 1
        if len(nodes) < max_nodes and name in (
            "article", "li", "section", "main", "div", "table", "tr",
            "h1", "h2", "h3", "h4", "a", "form", "ul", "ol",
        ):
            classes = " ".join(str(c) for c in (element.get("class") or [])[:3])
            nodes.append({
                "tag": name,
                "class": classes[:120],
                "id": str(element.get("id") or "")[:80],
                "children": len(element.find_all(recursive=False)),
            })
    return {"tags": tags, "nodes": nodes}


def _summary(html: str, base_url: str, max_chars: int) -> Dict[str, Any]:
    soup = parse_html(html)
    title = find_title(soup) or ""
    body = soup.body or soup
    text = clean_text(body.get_text(" ", strip=True))
    links = []
    for anchor in soup.select("a[href]"):
        href = (anchor.get("href") or "").strip()
        if not href or href.startswith(("javascript:", "mailto:", "#")):
            continue
        label = clean_text(anchor.get_text(" ", strip=True))[:120]
        if not label:
            continue
        links.append({"text": label, "url": urljoin(base_url, href)})
        if len(links) >= 40:
            break
    description = ""
    meta = soup.select_one('meta[name="description"]')
    if meta:
        description = (meta.get("content") or "").strip()[:500]
    limit = max(500, min(int(max_chars or 8000), 50000))
    return {
        "title": title,
        "description": description,
        "text": text[:limit],
        "text_truncated": len(text) > limit,
        "links": links,
        "dom": _dom_outline(html),
    }


def fetch_page(url: str, *, include_html: bool = False, max_chars: int = 8000, egress=None) -> Dict[str, Any]:
    client = egress or get_egress()
    try:
        target = validate_worker_url((url or "").strip(), client)
    except UnsafeTargetError as exc:
        raise ValueError(str(exc))
    try:
        response = safe_get(client, target)
    except UnsafeTargetError as exc:
        raise ValueError(str(exc))
    except Exception as exc:
        logger.warning("Anonymous fetch failed for %s: %s", target, exc)
        raise ValueError("The page could not be reached anonymously right now. Try again in a moment.")
    if response.status_code == 403:
        raise ValueError(
            "The site refused the anonymous HTTP request (HTTP 403). Try browser rendering or analyze a page with pasted HTML."
        )
    try:
        response.raise_for_status()
    except Exception as exc:
        logger.warning("Anonymous fetch failed for %s: %s", target, exc)
        raise ValueError("The page could not be reached anonymously right now. Try again in a moment.")
    final_url = getattr(response, "url", target) or target
    html = response.text or ""
    headers = getattr(response, "headers", {}) or {}
    data = {
        "url": url,
        "final_url": final_url,
        "status_code": response.status_code,
        "content_type": headers.get("content-type", "") if hasattr(headers, "get") else "",
        "route": getattr(client, "last_route", None),
        **_summary(html, final_url, max_chars),
    }
    if include_html:
        data["html"] = html[:250000]
        data["html_truncated"] = len(html) > 250000
    return data


def browser_render(url: str, *, wait_ms: int = 1500, include_html: bool = True, max_chars: int = 8000, egress=None) -> Dict[str, Any]:
    egress = egress or get_egress()
    try:
        target = validate_worker_url((url or "").strip(), egress)
    except UnsafeTargetError as exc:
        raise ValueError(str(exc))
    from wraith_worker.browser_runtime import context_options, launch_args, load_sync_playwright

    try:
        sync_playwright, stealth = load_sync_playwright()
    except ImportError as exc:
        raise ValueError("The browser runtime is not installed in this container. Rebuild with INSTALL_BROWSER=1.") from exc
    from wraith_worker.browser_engine import _browser_proxy

    wait_ms = max(0, min(int(wait_ms or 0), 15000))
    data = None
    last_error: Exception | None = None

    for attempt in range(1, 4):
        try:
            route = egress.select_route()
            if route.kind == "tor":
                try:
                    min_interval = getattr(egress.config.tor, "min_renew_interval", 10.5)
                    if attempt == 1:
                        if egress.tor.seconds_since_renew >= min_interval:
                            egress.renew_circuit()
                    else:
                        egress.rotate_circuit(min_interval=min_interval)
                except Exception:
                    logger.debug("Tor circuit renewal failed", exc_info=True)
            proxy = _browser_proxy(route)
            html = ""
            final_url = target
            title = ""
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(
                    headless=True,
                    proxy=proxy,
                    args=launch_args(stealth),
                )
                try:
                    context = browser.new_context(
                        **context_options(stealth, egress.config.verify_tls)
                    )
                    install_browser_guard(context, egress)
                    page = context.new_page()
                    page.set_default_timeout(25000)
                    navigation_response = page.goto(target, wait_until="domcontentloaded", timeout=35000)
                    settle_page(page, wait_ms)
                    html = page.content()
                    try:
                        final_url = validate_worker_url(page.url, egress)
                    except UnsafeTargetError as exc:
                        raise ValueError(str(exc)) from exc
                    title = page.title()
                    if navigation_response is not None:
                        try:
                            egress.record_external_response(
                                route.kind,
                                navigation_response.status,
                                f"{title} {html[:12000]}",
                            )
                        except Exception:
                            logger.debug("Could not record browser metrics", exc_info=True)
                finally:
                    browser.close()
            data = {
                "url": url,
                "final_url": final_url,
                "route": route.label,
                "title": title,
                **_summary(html, final_url, max_chars),
                "_html": html,
            }
        except Exception as exc:
            last_error = exc
            logger.warning("Render attempt %s/3 failed for %s: %s", attempt, target, exc)
            if attempt < 3 and transient_nav_error(exc):
                time.sleep(1.5 * attempt)
                continue
            if attempt < 3 and "err_" in str(exc).lower():
                time.sleep(1.0 * attempt)
                continue
            break
        if not is_thin_html(data["_html"]) or attempt == 3:
            break
        logger.warning("Render attempt %s/3 returned a thin page for %s", attempt, target)
        last_error = ValueError("thin page")
        time.sleep(1.0 * attempt)

    if data is None:
        logger.warning("Render failed for %s: %s", target, last_error)
        raise ValueError("The page could not be rendered right now. Try again in a moment.")
    if is_thin_html(data.get("_html", "")):
        logger.warning("Render kept returning a thin page for %s", target)
        raise ValueError("The page rendered empty. It may be loading slowly or blocking automated access. Try again in a moment.")
    html = data.pop("_html", "")
    final_url = data.get("final_url", target)
    data = {
        "url": url,
        "final_url": final_url,
        "route": data.get("route", ""),
        "title": data.get("title", ""),
        **_summary(html, final_url, max_chars),
    }
    if include_html:
        data["html"] = html[:250000]
        data["html_truncated"] = len(html) > 250000
    return data
