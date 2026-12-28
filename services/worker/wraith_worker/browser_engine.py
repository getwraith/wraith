"""Stealth browser scraping engine (Patchright/Playwright + Tor)."""
from __future__ import annotations

import logging
import time
from contextlib import nullcontext
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

from anonymity.egress import EgressClient, EgressError, Route, get_egress

from wraith_worker.browser_runtime import context_options, launch_args, load_sync_playwright
from wraith_worker.errors import RunResult, ScrapeError, ScriptError
from wraith_worker.extraction import _build_document, _finalise_field, _resolve
from wraith_worker.jsonld import extract_jsonld
from wraith_worker.pacing import paced_egress
from wraith_worker.safe_fetch import install_browser_guard, validate_worker_url
from wraith_core.security import UnsafeTargetError


logger = logging.getLogger(__name__)


def _browser_proxy(route: Route) -> Optional[dict]:
    if not route.proxies:
        return None
    proxy_url = route.proxies.get("https") or route.proxies.get("http")
    if not proxy_url:
        return None
    parsed = urlparse(proxy_url)
    scheme = {
        "socks5h": "socks5",
        "socks5": "socks5",
        "socks4a": "socks4",
        "socks4": "socks4",
        "http": "http",
        "https": "http",
    }.get(parsed.scheme, "http")
    proxy = {"server": f"{scheme}://{parsed.hostname}:{parsed.port}"}
    if parsed.username:
        proxy["username"] = parsed.username
    if parsed.password:
        proxy["password"] = parsed.password
    return proxy


BROWSER_EXTRACT_JS = r"""
(params) => {
  const split = (spec) => {
    const i = spec.indexOf('@');
    return i === -1 ? [spec, null] : [spec.slice(0, i), spec.slice(i + 1)];
  };
  const pick = (root, spec) => {
    if (!spec) return '';
    const [selector, attr] = split(spec);
    const el = (!selector || selector === ':scope' || selector === 'self')
      ? root : root.querySelector(selector);
    if (!el) return '';
    if (attr) {
      const value = el.getAttribute(attr);
      if (!value) return '';
      if (attr === 'href' || attr === 'src' || attr === 'action') {
        try { return new URL(value, location.href).href; } catch (e) { return value; }
      }
      return value.trim();
    }
    return (el.innerText || el.textContent || '').replace(/\s+/g, ' ').trim();
  };
  const fields = params.fields || {};
  const roots = params.item
    ? Array.from(document.querySelectorAll(params.item))
    : [document.documentElement];
  return roots.slice(0, params.maxItems).map((root) => {
    const out = {};
    for (const [key, field] of Object.entries(fields)) {
      const specs = field.from || [];
      let value = '';
      for (const spec of specs) {
        value = pick(root, field.attribute ? spec + '@' + field.attribute : spec);
        if (value) break;
      }
      out[key] = value;
    }
    return out;
  });
}
"""


def _request_slot(egress: Any):
    slot = getattr(egress, "request_slot", None)
    return slot() if callable(slot) else nullcontext()


def run_browser(site: dict, script: dict, egress: EgressClient) -> RunResult:
    egress = paced_egress(egress, script)
    try:
        sync_playwright, stealth = load_sync_playwright()
    except ImportError as exc:  # pragma: no cover - deployment dependent
        raise ScriptError(
            "The browser engine needs Patchright/Playwright. "
            "Install it and run `patchright install chromium`."
        ) from exc

    try:
        route = egress.select_route()
    except EgressError as exc:
        raise ScrapeError(f"No anonymity route available: {exc}") from exc
    if route.kind == "tor":
        # Give the browser a fresh exit when Tor's NEWNYM rate limit allows it.
        try:
            min_interval = getattr(egress.config.tor, "min_renew_interval", 10.5)
            if egress.tor.seconds_since_renew >= min_interval:
                egress.renew_circuit()
        except Exception as exc:
            logger.debug("Tor circuit renewal failed: %s", exc)
    proxy = _browser_proxy(route)
    base_url = site["base_url"].rstrip("/") + "/"
    result = RunResult(route=route.label)

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            headless=True,
            proxy=proxy,
            args=launch_args(stealth),
        )
        context = browser.new_context(
            **context_options(stealth, egress.config.verify_tls)
        )
        install_browser_guard(context, egress)
        page = context.new_page()
        page.set_default_timeout(20000)
        try:
            current_url = base_url
            for step in script["steps"]:
                action = step["action"]
                if action == "goto":
                    from wraith_worker.pages import settle_page, transient_nav_error

                    current_url = _resolve(current_url, step.get("url", "/"))
                    try:
                        current_url = validate_worker_url(current_url, egress)
                    except UnsafeTargetError as exc:
                        raise ScriptError(
                            f"goto blocked by security policy: {exc}"
                        ) from exc
                    goto_error = None
                    for attempt in range(1, 4):
                        try:
                            with _request_slot(egress):
                                navigation_response = page.goto(
                                    current_url,
                                    wait_until=step.get("wait_until", "domcontentloaded"),
                                    timeout=step.get("timeout_ms", 30000),
                                )
                            goto_error = None
                            if navigation_response is not None:
                                try:
                                    egress.record_external_response(
                                        route.kind,
                                        navigation_response.status,
                                        page.title() or "",
                                    )
                                except Exception:
                                    logger.debug("Could not record browser metrics", exc_info=True)
                            break
                        except Exception as exc:
                            goto_error = exc
                            logger.warning(
                                "Browser goto failed for %s (attempt %s/3): %s",
                                current_url,
                                attempt,
                                exc,
                            )
                            if attempt >= 3 or not transient_nav_error(exc):
                                break
                            try:
                                if route.kind == "tor":
                                    egress.rotate_circuit()
                            except Exception:
                                logger.debug("Tor rotation failed", exc_info=True)
                            time.sleep(1.2 * attempt)
                            try:
                                page.close()
                            except Exception:
                                pass
                            page = context.new_page()
                            page.set_default_timeout(20000)
                    if goto_error is not None:
                        raise ScriptError(
                            f"Could not load the page: {type(goto_error).__name__}"
                        )
                    try:
                        settle_page(page, 0)
                    except Exception:
                        logger.debug("Page settle check failed", exc_info=True)
                    try:
                        current_url = validate_worker_url(page.url, egress)
                    except UnsafeTargetError as exc:
                        raise ScriptError(
                            f"goto blocked by security policy: {exc}"
                        ) from exc
                elif action == "click":
                    try:
                        with _request_slot(egress):
                            page.click(
                                step["selector"], timeout=step.get("timeout_ms", 15000)
                            )
                        page.wait_for_load_state("domcontentloaded", timeout=15000)
                    except Exception as exc:
                        if not step.get("optional"):
                            raise ScriptError(
                                f"click {step['selector']!r} failed: {exc}"
                            ) from exc
                        result.warnings.append(
                            f"optional click {step['selector']!r} skipped"
                        )
                elif action == "wait_for":
                    if step.get("selector"):
                        try:
                            page.wait_for_selector(
                                step["selector"],
                                timeout=step.get("timeout_ms", 15000),
                            )
                        except Exception as exc:
                            result.warnings.append(
                                f"wait_for {step['selector']!r} timed out"
                            )
                    else:
                        page.wait_for_timeout(step.get("ms", 1000))
                elif action == "wait":
                    page.wait_for_timeout(step.get("ms", 1000))
                elif action == "scroll":
                    for _ in range(step.get("times", 3)):
                        page.evaluate(
                            "window.scrollTo(0, document.body.scrollHeight)"
                        )
                        page.wait_for_timeout(600)
                elif action == "eval":
                    try:
                        page.evaluate(step["js"])
                    except Exception as exc:
                        if not step.get("optional"):
                            raise ScriptError(
                                f"eval step failed: {exc}"
                            ) from exc
                        result.warnings.append("optional eval step failed")

            extract = script["extract"]
            params = {
                "item": extract.get("item") or "",
                "fields": extract["fields"],
                "maxItems": extract["max_items"],
            }

            def pull_rows():
                if extract.get("js"):
                    return page.evaluate(extract["js"]) or []
                return page.evaluate(BROWSER_EXTRACT_JS, params) or []

            rows = list(pull_rows())
            paginate = extract.get("paginate") or {}
            max_pages = paginate.get("max_pages", 1) if paginate.get("next") else 1
            for _page in range(1, max_pages):
                try:
                    control = page.locator(paginate["next"]).first
                    if not control.is_visible(timeout=500) or control.is_disabled(timeout=500):
                        break
                    with _request_slot(egress):
                        control.click(timeout=3000)
                    page.wait_for_timeout(paginate.get("wait_ms", 600))
                    try:
                        page.wait_for_load_state("domcontentloaded", timeout=5000)
                    except Exception:
                        pass
                    extra = pull_rows()
                    if not extra:
                        break
                    rows.extend(extra)
                except Exception:
                    break
            rows = rows[: extract["max_items"]]
            shared_jsonld = extract_jsonld(page.content(), extract.get("jsonld") or {})
            for index, values in enumerate(rows):
                if not isinstance(values, dict):
                    continue
                values = {
                    key: _finalise_field(
                        "" if value is None else str(value),
                        extract["fields"].get(key, {}),
                        current_url,
                    )
                    for key, value in values.items()
                }
                for key, field in extract["fields"].items():
                    values.setdefault(key, _finalise_field("", field, current_url))
                for key, value in shared_jsonld.items():
                    if value and not values.get(key):
                        values[key] = value
                for key in extract["fields"]:
                    entry = result.diagnostics.setdefault(
                        f"item.{key}",
                        {
                            "stage": "item",
                            "field": key,
                            "selector": "",
                            "matched": 0,
                            "empty": 0,
                        },
                    )
                    entry["matched" if values.get(key) else "empty"] += 1
                url = values.get("url") or (
                    page.url if not extract.get("item") else f"{page.url}#item-{index + 1}"
                )
                if extract.get("follow") and values.get("url"):
                    try:
                        values["url"] = validate_worker_url(values["url"], egress, base=page.url)
                        with _request_slot(egress):
                            page.goto(
                                values["url"],
                                wait_until="domcontentloaded",
                                timeout=30000,
                            )
                        article_values = page.evaluate(
                            BROWSER_EXTRACT_JS,
                            {
                                "item": "",
                                "fields": extract["article_fields"],
                                "maxItems": 1,
                            },
                        )
                        if article_values:
                            for key, value in article_values[0].items():
                                field = extract["article_fields"].get(key, {})
                                value = _finalise_field(
                                    "" if value is None else str(value),
                                    field,
                                    values["url"],
                                )
                                if value:
                                    values[key] = value
                                entry = result.diagnostics.setdefault(
                                    f"article.{key}",
                                    {
                                        "stage": "article",
                                        "field": key,
                                        "selector": "",
                                        "matched": 0,
                                        "empty": 0,
                                    },
                                )
                                entry["matched" if value else "empty"] += 1
                        for key, value in extract_jsonld(page.content(), extract.get("jsonld") or {}).items():
                            if value and not values.get(key):
                                values[key] = value
                    except Exception as exc:
                        result.warnings.append(
                            f"follow {values['url']} failed: {exc}"
                        )
                document = _build_document(site["name"], url, values, "browser")
                if document is not None:
                    document.metadata["route"] = route.label
                    result.items.append(document)
        finally:
            context.close()
            browser.close()

    return result
