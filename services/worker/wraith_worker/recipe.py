"""Recipe parsing and validation (no network or browser access)."""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple

import yaml

from wraith_worker.errors import ScriptError
from wraith_worker.extractors import extractor_names as extractor_choices_names, get_extractor
from wraith_worker.transforms import TRANSFORMS


ALLOWED_ACTIONS = ("goto", "click", "wait_for", "wait", "scroll", "eval")


def _split_spec(spec: str) -> Tuple[str, Optional[str]]:
    if "@" in spec:
        selector, _, attr = spec.partition("@")
        return selector.strip(), attr.strip() or None
    return spec.strip(), None


MAX_STEPS = 50
MAX_ITEMS = 200


def default_script(base_url: str = "") -> str:
    """An annotated starter recipe shown for new sites."""
    return """# Wraith recipe (YAML). Comments are allowed; JSON works too.
# 1. Navigate to the listing page.
steps:
  - goto: /
  - wait_for: body

extract:
  # The repeating block that holds one result each.
  item: article

  # Each field uses a CSS selector. Add @attribute to read an attribute,
  # and a list of selectors as fallbacks.
  fields:
    url:
      from: "h2 a"
      attribute: href
      transforms: [absolute_url]
    title:
      from: [h2, h1]
      transforms: [collapse_whitespace]
    date:
      from: "time"
      attribute: datetime
      transforms: [date]
    content:
      from: [".summary", "p"]
      transforms: [strip_html]

  # Open each item URL and merge these fields in.
  follow: true
  article_fields:
    title:
      from: [h1, "meta[property='og:title']"]
    content:
      from: [article, main]
      transforms: [strip_html]

  max_items: 20
"""


def _string(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def parse_script(raw: Any) -> dict:
    """Parse a JSON or YAML recipe into a dict."""
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("Script is empty.")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        try:
            data = yaml.safe_load(raw)
        except yaml.YAMLError as exc:
            raise ValueError(f"Script is not valid JSON or YAML: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("Script must be a JSON or YAML object.")
    return data


def _expand_step(step: dict) -> dict:
    """Allow ``{goto: "/"}`` and ``{wait_for: "article"}`` shorthand."""
    if "action" in step:
        return step
    for action in ALLOWED_ACTIONS:
        if action not in step:
            continue
        value = step[action]
        extra = {key: val for key, val in step.items() if key != action}
        if action == "goto":
            extra.setdefault("url", value)
        elif action in ("click", "wait_for"):
            if isinstance(value, dict):
                extra.update(value)
            else:
                extra.setdefault("selector", value)
        elif action in ("wait", "scroll"):
            extra.setdefault("ms" if action == "wait" else "times", value)
        elif action == "eval":
            extra.setdefault("js", value)
        return {"action": action, **extra}
    return step


def _normalise_field(value: Any, label: str) -> Tuple[dict, List[str]]:
    """Accept a CSS string or a detailed field mapping."""
    errors: List[str] = []
    field = {
        "from": [],
        "attribute": None,
        "transforms": [],
        "regex": None,
        "group": 0,
        "default": "",
    }
    if isinstance(value, str):
        specs = [value]
        attribute = None
    elif isinstance(value, list):
        specs = [str(item) for item in value]
        attribute = None
    elif isinstance(value, dict):
        raw = value.get("from", value.get("selector"))
        if isinstance(raw, str):
            specs = [raw]
        elif isinstance(raw, list):
            specs = [str(item) for item in raw]
        else:
            errors.append(f"`{label}` needs `from` (a selector or list).")
            specs = []
        attribute = value.get("attribute", value.get("attr"))
        transforms = value.get("transforms") or []
        if isinstance(transforms, str):
            transforms = [transforms]
        if not isinstance(transforms, list):
            errors.append(f"`{label}.transforms` must be a list.")
            transforms = []
        for name in transforms:
            if name not in TRANSFORMS:
                errors.append(
                    f"`{label}`: unknown transform {name!r}. "
                    f"Use one of {', '.join(sorted(TRANSFORMS))}."
                )
        field["transforms"] = [str(name) for name in transforms if name in TRANSFORMS]
        field["regex"] = str(value["regex"]) if value.get("regex") else None
        try:
            field["group"] = max(0, min(int(value.get("group", 0)), 20))
        except (TypeError, ValueError):
            errors.append(f"`{label}.group` must be a number.")
        field["default"] = str(value.get("default") or "")
    else:
        return field, [f"`{label}` must be a selector string or an object."]

    selectors: List[str] = []
    attr_from_spec = None
    for spec in specs:
        selector, attr = _split_spec(spec)
        if selector:
            selectors.append(selector)
        if attr and not attr_from_spec:
            attr_from_spec = attr
    if not selectors:
        errors.append(f"`{label}` has no selector.")
    field["from"] = selectors
    if attribute is None:
        attribute = attr_from_spec
    if attribute:
        field["attribute"] = str(attribute)
    return field, errors


def _validate_sitemap_script(data: dict) -> Tuple[dict, List[str]]:
    errors: List[str] = []
    config = data.get("sitemap")
    if not isinstance(config, dict):
        return {}, ["`sitemap` must be an object."]
    if not _string(config.get("url")):
        errors.append("`sitemap.url` is required.")
    for key in ("url_prefix", "url_contains"):
        if config.get(key) is not None and not isinstance(config.get(key), str):
            errors.append(f"`sitemap.{key}` must be a string.")
    try:
        max_items = int(config.get("max_items", 25))
    except (TypeError, ValueError):
        errors.append("`sitemap.max_items` must be a number.")
        max_items = 25
    try:
        max_age = int(config.get("max_age_days", 0))
    except (TypeError, ValueError):
        errors.append("`sitemap.max_age_days` must be a number.")
        max_age = 0
    normalized = {
        "sitemap": {
            "url": _string(config.get("url")),
            "url_prefix": _string(config.get("url_prefix")),
            "url_contains": _string(config.get("url_contains")),
            "sort_lastmod": bool(config.get("sort_lastmod", True)),
            "max_items": max(1, min(max_items, 200)),
            "max_age_days": max(0, min(max_age, 3650)),
        }
    }
    return _attach_meta(data, normalized, errors)


def _validate_json_script(data: dict) -> Tuple[dict, List[str]]:
    errors: List[str] = []
    config = data.get("json")
    if not isinstance(config, dict):
        return {}, ["`json` must be an object."]
    if not _string(config.get("url")):
        errors.append("`json.url` is required.")
    fields = config.get("fields") or {}
    if not isinstance(fields, dict):
        errors.append("`json.fields` must be an object.")
        fields = {}
    for key, value in fields.items():
        if not isinstance(value, str):
            errors.append(f"`json.fields.{key}` must be a string.")
    lookups = config.get("lookups") or {}
    if lookups and not isinstance(lookups, dict):
        errors.append("`json.lookups` must be an object.")
        lookups = {}
    try:
        max_items = int(config.get("max_items", 100))
    except (TypeError, ValueError):
        errors.append("`json.max_items` must be a number.")
        max_items = 100
    if not config.get("items") and not fields:
        errors.append("Add `json.items` or at least one `json.fields` entry.")
    normalized = {
        "json": {
            "url": _string(config.get("url")),
            "items": _string(config.get("items")),
            "fields": {k: str(v) for k, v in fields.items()},
            "lookups": lookups,
            "max_items": max(1, min(max_items, 500)),
        }
    }
    return _attach_meta(data, normalized, errors)


def _attach_meta(data: dict, normalized: dict, errors: List[str]):
    """Carry extractor and egress choices through validation."""
    if data.get("extractor") is not None:
        name = _string(data.get("extractor")).lower()
        if not name:
            errors.append("`extractor` cannot be empty.")
        elif get_extractor(name) is None:
            errors.append(
                f"Unknown extractor {name!r}; use one of "
                f"{', '.join(sorted(extractor_choices_names()))}."
            )
        else:
            normalized["extractor"] = name
    if data.get("egress") is None:
        return normalized, errors
    value = _string(data.get("egress")).lower()
    if value not in ("proxy", "direct"):
        errors.append('`egress` must be "proxy" or "direct" when set.')
        return normalized, errors
    normalized["egress"] = value
    return normalized, errors


def validate_script(raw: Any) -> Tuple[dict, List[str]]:
    """Parse and validate a recipe. Returns ``(normalized, errors)``."""
    errors: List[str] = []
    if not isinstance(raw, (str, dict)):
        return {}, ["Script must be a JSON or YAML object."]
    try:
        data = parse_script(raw)
    except ValueError as exc:
        return {}, [str(exc)]

    if "sitemap" in data:
        return _validate_sitemap_script(data)
    if "json" in data:
        return _validate_json_script(data)

    steps = data.get("steps", [])
    if not isinstance(steps, list):
        errors.append("`steps` must be a list.")
        steps = []
    if len(steps) > MAX_STEPS:
        errors.append(f"Too many steps (max {MAX_STEPS}).")
    normalized_steps = []
    for index, step in enumerate(steps, start=1):
        if not isinstance(step, dict):
            errors.append(f"Step {index} must be an object.")
            continue
        step = _expand_step(step)
        action = _string(step.get("action")).lower()
        if action not in ALLOWED_ACTIONS:
            errors.append(
                f"Step {index}: unknown action {action!r}; "
                f"use one of {', '.join(ALLOWED_ACTIONS)}."
            )
            continue
        item = {"action": action}
        if action == "goto":
            if not _string(step.get("url")):
                errors.append(f"Step {index}: goto needs a `url`.")
            item["url"] = _string(step.get("url"))
            if step.get("wait_until"):
                item["wait_until"] = _string(step["wait_until"])
        elif action in ("click", "wait_for"):
            if not _string(step.get("selector")):
                errors.append(f"Step {index}: {action} needs a `selector`.")
            item["selector"] = _string(step.get("selector"))
        if action == "click":
            item["optional"] = bool(step.get("optional", False))
        if action in ("wait", "wait_for"):
            try:
                item["ms"] = max(0, min(int(step.get("ms", 1000)), 60000))
            except (TypeError, ValueError):
                errors.append(f"Step {index}: `ms` must be a number.")
                item["ms"] = 1000
        if action in ("wait_for", "click"):
            try:
                item["timeout_ms"] = max(
                    500, min(int(step.get("timeout_ms", 15000)), 120000)
                )
            except (TypeError, ValueError):
                item["timeout_ms"] = 15000
        if action == "scroll":
            try:
                item["times"] = max(1, min(int(step.get("times", 3)), 20))
            except (TypeError, ValueError):
                item["times"] = 3
        if action == "eval":
            if not _string(step.get("js")):
                errors.append(f"Step {index}: eval needs a `js` expression.")
            item["js"] = _string(step.get("js"))
            item["optional"] = bool(step.get("optional", False))
        normalized_steps.append(item)

    extract = data.get("extract", {})
    if not isinstance(extract, dict):
        errors.append("`extract` must be an object.")
        extract = {}

    item_selector = _string(extract.get("item"))
    normalised: Dict[str, Dict[str, dict]] = {"fields": {}, "article_fields": {}}
    for label in ("fields", "article_fields"):
        mapping = extract.get(label) or {}
        if not isinstance(mapping, dict):
            errors.append(f"`extract.{label}` must be an object.")
            continue
        for key, value in mapping.items():
            field, field_errors = _normalise_field(value, f"extract.{label}.{key}")
            errors.extend(field_errors)
            if field["from"]:
                normalised[label][str(key)] = field
    fields = normalised["fields"]
    article_fields = normalised["article_fields"]

    extract_js = _string(extract.get("js"))
    jsonld_map = extract.get("jsonld") or {}
    if not isinstance(jsonld_map, dict):
        errors.append("`extract.jsonld` must be a mapping of field names to JSON paths.")
        jsonld_map = {}
    normalised_jsonld = {str(k): str(v) for k, v in jsonld_map.items() if str(k).strip() and str(v).strip()}
    if not item_selector and not fields and not article_fields and not extract_js and not normalised_jsonld:
        errors.append(
            "Add extraction fields (at least `content` or `title`), "
            "and/or an `item` selector, a custom `js` extractor or `extract.jsonld`."
        )
    paginate = extract.get("paginate") or {}
    if not isinstance(paginate, dict):
        errors.append("`extract.paginate` must be an object.")
        paginate = {}
    next_selector = _string(paginate.get("next"))
    try:
        max_pages = int(paginate.get("max_pages", 1))
    except (TypeError, ValueError):
        errors.append("`extract.paginate.max_pages` must be a number.")
        max_pages = 1
    try:
        page_wait_ms = int(paginate.get("wait_ms", 600))
    except (TypeError, ValueError):
        errors.append("`extract.paginate.wait_ms` must be a number.")
        page_wait_ms = 600
    normalized_paginate = {"next": next_selector, "max_pages": max(1, min(max_pages, 20)), "wait_ms": max(0, min(page_wait_ms, 10000))}

    try:
        max_items = int(extract.get("max_items", 20))
    except (TypeError, ValueError):
        errors.append("`extract.max_items` must be a number.")
        max_items = 20
    max_items = max(1, min(max_items, MAX_ITEMS))
    try:
        follow_concurrency = int(extract.get("follow_concurrency", 4))
    except (TypeError, ValueError):
        errors.append("`extract.follow_concurrency` must be a number.")
        follow_concurrency = 4
    follow_concurrency = max(1, min(follow_concurrency, 16))

    normalized = {
        "steps": normalized_steps,
        "extract": {
            "item": item_selector,
            "fields": fields,
            "article_fields": article_fields,
            "follow": bool(extract.get("follow", True)),
            "follow_concurrency": follow_concurrency,
            "max_items": max_items,
            "js": extract_js,
            "jsonld": normalised_jsonld,
            "paginate": normalized_paginate,
        },
    }
    return _attach_meta(data, normalized, errors)
