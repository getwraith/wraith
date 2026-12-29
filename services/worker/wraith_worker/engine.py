"""Scraping engine entry point and non-browser extractors.

Recipes are validated in :mod:`wraith_worker.recipe`; CSS/JSON extraction
helpers live in :mod:`wraith_worker.extraction`; the stealth browser engine is
:mod:`wraith_worker.browser_engine`.
"""
from __future__ import annotations

import datetime
import json
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin

from anonymity.egress import EgressClient, EgressError, Route, get_egress
from wraith_core.errors import public_error
from wraith_core.security import UnsafeTargetError, check_script_size
from wraith_worker.browser_engine import _browser_proxy, run_browser
from wraith_worker.errors import RunResult, ScrapeError, ScriptError
from wraith_worker.extraction import (
    _build_document,
    _build_lookups,
    _extract_field,
    _fields_from_root,
    _finalise_field,
    _json_field,
    _json_get,
    _json_text,
    _json_values,
    _raise,
    _resolve,
    _split_spec,
)
from wraith_worker.extract import ScrapedDocument, extract_article, parse_html
from wraith_worker.extractors import (
    detect_extractor,
    extractor_names as extractor_choices_names,
    get_extractor,
    register_extractor,
)
from wraith_worker.files import apply_files_stage
from wraith_worker.jsonld import extract_jsonld
from wraith_worker.pacing import paced_egress
from wraith_worker.safe_fetch import safe_get, validate_worker_url
from wraith_worker.recipe import (
    ALLOWED_ACTIONS,
    MAX_ITEMS,
    MAX_STEPS,
    _expand_step,
    _normalise_field,
    _string,
    _validate_feed_script,
    _validate_json_script,
    _validate_sitemap_script,
    default_script,
    parse_script,
    validate_script,
)


logger = logging.getLogger(__name__)

SITEMAP_NS = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}


def run_json(site: dict, script: dict, egress: EgressClient) -> RunResult:
    """Extract items from a JSON document (API response)."""
    egress = paced_egress(egress, script)
    config = script.get("json") or {}
    base = site["base_url"].rstrip("/") + "/"
    url = validate_worker_url(_resolve(base, config.get("url") or base), egress)
    response = safe_get(egress, url)
    _raise(response)
    try:
        data = json.loads(response.text)
    except ValueError as exc:
        raise ScrapeError(f"Response is not valid JSON: {exc}") from exc

    items = _json_get(data, config.get("items", ""))
    if items is None:
        items = [data]
    elif isinstance(items, dict):
        items = [items]
    try:
        limit = int(config.get("max_items", 100))
    except (TypeError, ValueError):
        limit = 100
    limit = max(1, min(limit, 500))

    documents: List[ScrapedDocument] = []
    fields = config.get("fields") or {}
    for index, item in enumerate(items[:limit]):
        if not isinstance(item, dict):
            continue
        lookups = _build_lookups(data, config.get("lookups"), item)
        raw_url = _json_field(fields.get("url", ""), item, lookups, data)
        title = _json_field(fields.get("title", ""), item, lookups, data)
        content = _json_field(fields.get("content", ""), item, lookups, data)
        item_url = urljoin(url, raw_url) if raw_url else f"{url}#item-{index + 1}"
        extra = {
            key: _json_field(spec, item, lookups, data)
            for key, spec in fields.items()
            if key not in ("title", "url", "content", "published", "date")
        }
        extra = {key: value for key, value in extra.items() if value not in ("", None)}
        metadata: Dict[str, Any] = {"engine": "json"}
        if extra:
            metadata["fields"] = extra
        raw_published = fields.get("published") or fields.get("date") or ""
        published = _json_field(raw_published, item, lookups, data)[:100] if raw_published else None
        documents.append(
            ScrapedDocument(
                source=site["name"],
                url=item_url,
                title=title or item_url,
                text=content or title,
                published=published or None,
                metadata=metadata,
            )
        )
    return RunResult(items=documents, route=getattr(egress, "last_route", None))


def _feed_local(tag: Any) -> str:
    value = str(tag or "")
    if "}" in value:
        value = value.rsplit("}", 1)[-1]
    if ":" in value:
        value = value.split(":", 1)[-1]
    return value


def _feed_children(element, name: str):
    return [child for child in list(element) if _feed_local(child.tag) == name]


def _feed_find_path(element, path: str):
    parts = [part for part in re.split(r"[./]", str(path)) if part]
    if not parts:
        return None
    current = element
    for part in parts:
        if part == "*":
            children = list(current)
        else:
            children = _feed_children(current, part)
        if not children:
            return None
        current = children[0]
    return current


def _feed_select_items(root, selector: str):
    parts = [part for part in re.split(r"[./]", str(selector)) if part]
    current = [root]
    for part in parts:
        next_level = []
        for element in current:
            if part == "*":
                next_level.extend(list(element))
            else:
                next_level.extend(_feed_children(element, part))
        current = next_level
        if not current:
            break
    if not current and parts:
        target = parts[-1]
        current = [
            element
            for element in root.iter()
            if _feed_local(element.tag) == target
        ]
    return current


def run_feed(site: dict, script: dict, egress: EgressClient) -> RunResult:
    """Extract items from an Atom, RSS or generic XML feed."""
    from defusedxml import ElementTree as SafeET

    from wraith_worker.extract import clean_text

    egress = paced_egress(egress, script)
    config = script.get("feed") or {}
    base = site["base_url"].rstrip("/") + "/"
    url = validate_worker_url(_resolve(base, config.get("url") or base), egress)
    response = safe_get(egress, url)
    _raise(response)
    raw = getattr(response, "content", None)
    if raw is None:
        raw = (getattr(response, "text", "") or "").encode("utf-8", "replace")
    try:
        root = SafeET.fromstring(raw)
    except Exception:
        raise ScrapeError("Response is not valid or safe XML.") from None
    item_path = config.get("item") or "item"
    entries = _feed_select_items(root, item_path)
    try:
        limit = int(config.get("max_items", 50))
    except (TypeError, ValueError):
        limit = 50
    limit = max(1, min(limit, 500))
    fields = config.get("fields") or {}
    final_url = getattr(response, "url", None) or url
    documents: List[ScrapedDocument] = []
    for index, entry in enumerate(entries[:limit]):
        values: Dict[str, Any] = {}
        for key, field in fields.items():
            value = ""
            for spec in field.get("from") or []:
                element = _feed_find_path(entry, spec.get("path", ""))
                if element is None:
                    continue
                attr = spec.get("attribute")
                if attr:
                    candidate = element.get(attr)
                    if candidate is None and spec.get("path"):
                        # Some feeds expose attributes on the item itself.
                        candidate = entry.get(attr)
                    value = str(candidate or "")
                else:
                    value = clean_text("".join(element.itertext()))
                    if not value:
                        value = str(element.get("href") or element.get("src") or "")
                if value:
                    break
            field_def = {
                "regex": field.get("regex"),
                "group": field.get("group", 0),
                "default": field.get("default", ""),
                "transforms": field.get("transforms") or [],
            }
            value = _finalise_field(
                value, field_def, final_url, context=field.get("options") or {}
            )
            if key == "url" and value:
                value = urljoin(final_url, value)
            values[key] = value
        raw_url = values.get("url", "")
        title = values.get("title", "")
        content = values.get("content", "")
        published = values.get("published") or values.get("date") or ""
        extra = {
            key: value
            for key, value in values.items()
            if key not in ("title", "url", "content", "published", "date")
            and value not in ("", None)
        }
        if not content and not title and not extra:
            continue
        item_url = raw_url or f"{url}#item-{index + 1}"
        metadata: Dict[str, Any] = {"engine": "feed"}
        if extra:
            metadata["fields"] = extra
        documents.append(
            ScrapedDocument(
                source=site["name"],
                url=item_url,
                title=title or item_url,
                text=content or title,
                published=(published[:100] or None) if published else None,
                metadata=metadata,
            )
        )
    warnings = [] if entries else [f"No feed entries matched {item_path!r}."]
    return RunResult(
        items=documents,
        route=getattr(egress, "last_route", None),
        warnings=warnings,
    )


def run_sitemap(site: dict, script: dict, egress: EgressClient) -> RunResult:
    """Read a sitemap (or sitemap index) and fetch matching article pages."""
    egress = paced_egress(egress, script)
    from defusedxml import ElementTree as SafeET

    from wraith_worker.date_extract import _parse_date_string
    from wraith_worker.extract import extract_article

    config = script.get("sitemap") or {}
    base = site["base_url"].rstrip("/") + "/"
    url = validate_worker_url(_resolve(base, config.get("url") or base), egress)
    prefix = config.get("url_prefix") or ""
    if prefix:
        prefix = validate_worker_url(prefix, egress)
    try:
        max_items = int(config.get("max_items", 25))
    except (TypeError, ValueError):
        max_items = 25
    max_items = max(1, min(max_items, 200))
    try:
        max_age = int(config.get("max_age_days", 0))
    except (TypeError, ValueError):
        max_age = 0
    contains = str(config.get("url_contains") or "")
    sort_lastmod = bool(config.get("sort_lastmod", True))

    def fetch_entries(sitemap_url: str, depth: int = 0):
        if depth > 2:
            return []
        response = safe_get(egress, sitemap_url)
        response.raise_for_status()
        try:
            root = SafeET.fromstring(response.content)
        except SyntaxError:
            root = SafeET.fromstring(response.content.decode("utf-16"))
        tag = root.tag.rsplit("}", 1)[-1]
        if tag == "sitemapindex":
            found = []
            for child in root.findall(".//sm:sitemap", SITEMAP_NS):
                loc = child.find("sm:loc", SITEMAP_NS)
                if loc is not None and loc.text:
                    try:
                        child_url = validate_worker_url(loc.text.strip(), egress)
                        found.extend(fetch_entries(child_url, depth + 1))
                    except Exception as exc:
                        logger.warning("Child sitemap failed %s: %s", loc.text, exc)
            return found
        found = []
        for entry in root.findall(".//sm:url", SITEMAP_NS):
            loc = entry.find("sm:loc", SITEMAP_NS)
            if loc is None or not loc.text:
                continue
            lastmod = entry.find("sm:lastmod", SITEMAP_NS)
            found.append((loc.text.strip(), lastmod.text.strip() if lastmod is not None else None))
        return found

    candidates = []
    seen = set()
    try:
        entries = fetch_entries(url)
    except Exception as exc:
        return RunResult(
            items=[],
            route=getattr(egress, "last_route", None),
            warnings=[f"Sitemap failed: {public_error(exc, default='could not be read.')}"],
        )
    for loc, lastmod in entries:
        if loc in seen:
            continue
        if prefix and not loc.startswith(prefix):
            continue
        if contains and contains not in loc:
            continue
        if max_age:
            parsed = _parse_date_string(lastmod or "")
            if parsed is not None:
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=datetime.timezone.utc)
                if datetime.datetime.now(datetime.timezone.utc) - parsed > datetime.timedelta(days=max_age):
                    continue
        seen.add(loc)
        candidates.append((loc, lastmod))
    if sort_lastmod:
        candidates.sort(key=lambda pair: pair[1] or "", reverse=True)

    documents = []
    warnings = []
    for loc, _lastmod in candidates:
        if len(documents) >= max_items:
            break
        try:
            target = validate_worker_url(loc, egress)
            response = safe_get(egress, target)
            response.raise_for_status()
            document = extract_article(
                response.text,
                getattr(response, "url", loc) or loc,
                source=site["name"],
                metadata={"engine": "sitemap"},
            )
            documents.append(document)
        except Exception as exc:
            warnings.append(f"{loc}: {public_error(exc, default='could not be fetched.')}")
    return RunResult(
        items=documents,
        route=getattr(egress, "last_route", None),
        warnings=warnings if documents else warnings + ["No sitemap entries matched the filters."],
    )


def run_http(site: dict, script: dict, egress: EgressClient) -> RunResult:
    egress = paced_egress(egress, script)
    base_url = site["base_url"].rstrip("/") + "/"
    current_url = base_url
    html: Optional[str] = None
    result = RunResult()

    for step in script["steps"]:
        action = step["action"]
        if action == "goto":
            current_url = _resolve(current_url, step.get("url", "/"))
            try:
                current_url = validate_worker_url(current_url, egress)
                response = safe_get(egress, current_url)
                _raise(response)
                current_url = validate_worker_url(
                    getattr(response, "url", current_url) or current_url, egress
                )
            except UnsafeTargetError as exc:
                raise ScrapeError(f"goto blocked by security policy: {exc}") from exc
            except (EgressError, ScrapeError) as exc:
                raise ScrapeError(f"goto {current_url} failed: {exc}") from exc
            except Exception as exc:
                raise ScrapeError(f"goto {current_url} failed: {exc}") from exc
            html = response.text
            current_url = getattr(response, "url", current_url) or current_url
        elif action == "wait":
            time.sleep(step.get("ms", 1000) / 1000.0)
        elif action == "wait_for":
            # For static HTTP, verify the selector exists rather than waiting.
            if html and step.get("selector"):
                try:
                    if parse_html(html).select_one(step["selector"]):
                        continue
                except Exception as exc:
                    logger.debug("selector check failed: %s", exc)
                result.warnings.append(
                    f"Selector {step['selector']!r} not found in static HTML"
                )
        elif action == "click":
            if step.get("optional"):
                result.warnings.append(
                    f"click {step.get('selector')!r} skipped (HTTP engine)"
                )
                continue
            raise ScriptError(
                "The `click` action needs the browser engine. "
                "Switch this site to engine=browser."
            )
        elif action == "scroll":
            continue
        elif action == "eval":
            if step.get("optional"):
                result.warnings.append("eval step skipped (HTTP engine)")
                continue
            raise ScriptError(
                "The `eval` action needs the browser engine. "
                "Switch this site to engine=browser."
            )

    extract = script["extract"]
    if extract.get("js"):
        raise ScriptError(
            "Custom JavaScript extraction needs the browser engine. "
            "Switch this site to engine=browser."
        )

    if html is None:
        response = safe_get(egress, current_url)
        _raise(response)
        html = response.text

    soup = parse_html(html)
    item_selector = extract.get("item")
    if item_selector:
        try:
            roots = soup.select(item_selector)
        except Exception as exc:
            raise ScriptError(f"Invalid item selector: {exc}") from exc
    else:
        roots = [soup]
    if not roots:
        result.warnings.append(
            f"No elements matched item selector {item_selector!r}"
        )

    shared_jsonld = extract_jsonld(html, extract.get("jsonld") or {})
    work = []
    for index, root in enumerate(roots[: extract["max_items"]]):
        values = _fields_from_root(
            root, extract["fields"], current_url, result.diagnostics, "item"
        )
        for key, value in shared_jsonld.items():
            values.setdefault(key, value)
        url = values.get("url") or (
            current_url if not item_selector else f"{current_url}#item-{index + 1}"
        )
        work.append((index, values, url))

    def follow(item):
        index, values, url = item
        warning = None
        if extract.get("follow") and values.get("url"):
            try:
                values["url"] = validate_worker_url(values["url"], egress, base=current_url)
                response = safe_get(egress, values["url"])
                _raise(response)
                values["url"] = validate_worker_url(
                    getattr(response, "url", values["url"]) or values["url"], egress
                )
                article_soup = parse_html(response.text)
                article_values = _fields_from_root(
                    article_soup,
                    extract["article_fields"],
                    values["url"],
                    result.diagnostics,
                    "article",
                )
                for key, value in article_values.items():
                    if value:
                        values[key] = value
                for key, value in extract_jsonld(response.text, extract.get("jsonld") or {}).items():
                    if value and not values.get(key):
                        values[key] = value
            except Exception as exc:
                warning = f"follow {values.get('url')} failed: {exc}"
        return index, values, url, warning

    workers = extract.get("follow_concurrency", 4)
    if extract.get("follow") and len(work) > 1 and workers > 1:
        with ThreadPoolExecutor(max_workers=workers) as executor:
            results = list(executor.map(follow, work))
    else:
        results = [follow(item) for item in work]

    route = egress.last_route
    for index, values, url, warning in results:
        if warning:
            result.warnings.append(warning)
        document = _build_document(site["name"], url, values, "http")
        if document is not None:
            document.metadata["route"] = route or ""
            result.items.append(document)

    result.route = route
    return result


def run_site(site: dict, egress: Optional[EgressClient] = None) -> RunResult:
    """Execute one site's script and return extracted documents."""
    egress = egress or get_egress()
    try:
        base_url = validate_worker_url(site.get("base_url", ""), egress)
    except UnsafeTargetError as exc:
        raise ScriptError(f"blocked by security policy: {exc}") from exc
    site = dict(site)
    site["base_url"] = base_url

    raw = site.get("script_data")
    if raw is None:
        raw = site.get("script", "")
    try:
        check_script_size(
            raw if isinstance(raw, str) else json.dumps(raw)
        )
    except UnsafeTargetError as exc:
        raise ScriptError(str(exc)) from exc
    script, errors = validate_script(raw)
    if errors:
        raise ScriptError("; ".join(errors))

    name = detect_extractor(site, script)
    extractor = get_extractor(name)
    if extractor is None:
        raise ScriptError(
            f"Unknown extractor {name!r}; use one of {', '.join(sorted(_EXTRACTOR_HINT))}."
        )
    effective_egress = paced_egress(egress, script)
    result = extractor.run(site, script, effective_egress)
    files_config = script.get("files")
    if files_config:
        apply_files_stage(result, site, files_config, effective_egress)
    return result


# Built-in extractors are registered last so their functions exist.
_EXTRACTOR_HINT = {"http", "browser", "sitemap", "json", "feed"}
register_extractor("http", run_http, "HTTP + CSS")
register_extractor("browser", run_browser, "Browser")
register_extractor("sitemap", run_sitemap, "Sitemap")
register_extractor("json", run_json, "JSON API")
register_extractor("feed", run_feed, "Atom/RSS/XML feed")
