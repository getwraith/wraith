"""CSS/JSON extraction primitives shared by the scraping engines."""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin

from wraith_worker.errors import ScrapeError
from wraith_worker.extract import ScrapedDocument, clean_text
from wraith_worker.recipe import _normalise_field, _split_spec
from wraith_worker.transforms import apply_transforms


def _node_text(node) -> str:
    if node is None:
        return ""
    value = node.get_text(" ", strip=True) if hasattr(node, "get_text") else str(node)
    return clean_text(value)


def _extract_css(node, selector: str, attribute: Optional[str], base_url: str) -> str:
    if not selector or selector in (":scope", "self"):
        element = node
    else:
        try:
            element = node.select_one(selector)
        except Exception:
            return ""
    if element is None:
        return ""
    if attribute:
        value = element.get(attribute)
        if not value:
            return ""
        if attribute in ("href", "src", "action"):
            return urljoin(base_url, value)
        return str(value).strip()
    return _node_text(element)


def _finalise_field(
    value: str,
    field: Dict[str, Any],
    base_url: str,
    context: Optional[Dict[str, Any]] = None,
) -> str:
    text = "" if value is None else str(value)
    if not text and field.get("default"):
        text = field["default"]
    pattern = field.get("regex")
    if pattern and text:
        try:
            match = re.search(pattern, text)
        except re.error:
            match = None
        if match:
            try:
                text = match.group(field.get("group") or 0)
            except (IndexError, ValueError):
                text = ""
        else:
            text = ""
    return apply_transforms(text, field.get("transforms") or [], base_url, context=context)


def _extract_field(
    node,
    field: Dict[str, Any],
    base_url: str,
    diagnostics: Optional[Dict[str, Dict[str, Any]]] = None,
    stage: str = "item",
    name: str = "",
) -> str:
    """Try each selector in order, then apply the field's transforms."""
    value = ""
    used = ""
    for selector in field.get("from") or []:
        candidate = _extract_css(node, selector, field.get("attribute"), base_url)
        if candidate:
            value = candidate
            used = selector
            break
    value = _finalise_field(value, field, base_url)
    if diagnostics is not None:
        entry = diagnostics.setdefault(
            f"{stage}.{name}",
            {"stage": stage, "field": name, "selector": "", "matched": 0, "empty": 0},
        )
        if used:
            entry["selector"] = used
        entry["matched" if value else "empty"] += 1
    return value


def _fields_from_root(
    root,
    fields: Dict[str, Dict[str, Any]],
    base_url: str,
    diagnostics: Optional[Dict[str, Dict[str, Any]]] = None,
    stage: str = "item",
) -> Dict[str, str]:
    values = {}
    for key, field in fields.items():
        if isinstance(field, str):
            field, _ = _normalise_field(field, key)
        values[key] = _extract_field(root, field, base_url, diagnostics, stage, key)
    return values


def _build_document(
    site_name: str,
    url: str,
    values: Dict[str, str],
    engine: str,
) -> Optional[ScrapedDocument]:
    title = values.get("title", "")
    content = values.get("content", "")
    extra = {
        key: value
        for key, value in values.items()
        if key not in ("title", "url", "content", "published", "date")
        and value not in ("", None)
    }
    # A recipe may extract only custom fields and deliberately omit title/content.
    if not content and not title and not extra:
        return None
    metadata: Dict[str, Any] = {"engine": engine}
    if extra:
        metadata["fields"] = extra
    return ScrapedDocument(
        source=site_name,
        url=url,
        title=title or url,
        text=content or title or "",
        published=((values.get("date") or values.get("published") or "")[:100] or None),
        metadata=metadata,
    )


def _raise(response) -> None:
    status = getattr(response, "status_code", 200)
    if status >= 400:
        raise ScrapeError(f"HTTP {status}")
    if hasattr(response, "raise_for_status"):
        response.raise_for_status()


def _resolve(base: str, target: str) -> str:
    if not target:
        return base
    return urljoin(base, target)


def _json_get(data, path: str):
    """Resolve a dotted path against nested dicts and lists."""
    if not path:
        return data
    current = data
    for part in str(path).split("."):
        if isinstance(current, list):
            try:
                current = current[int(part)]
            except (ValueError, IndexError):
                return None
        elif isinstance(current, dict):
            current = current.get(part)
        else:
            return None
        if current is None:
            return None
    return current


def _json_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def _json_values(value) -> List[str]:
    if isinstance(value, list):
        return [_json_text(item) for item in value if item is not None]
    text = _json_text(value)
    return [text] if text else []


def _build_lookups(root, spec, item) -> Dict[str, List[str]]:
    """Resolve cross-references (a vendor's purposes, a category's name)."""
    lookups: Dict[str, List[str]] = {}
    for name, config in (spec or {}).items():
        if not isinstance(config, dict):
            continue
        if config.get("collection"):
            collection = _json_get(root, config["collection"]) or []
            items_key = config.get("items", "")
            match_key = config.get("match", "value")
            label_key = config.get("label", "name")
            index: Dict[str, List[str]] = {}
            for entry in collection:
                label = _json_text(_json_get(entry, label_key))
                for reference in _json_get(entry, items_key) or []:
                    key = _json_text(_json_get(reference, match_key))
                    index.setdefault(key, []).append(label)
            item_key = config.get("item")
            value = _json_text(_json_get(item, item_key)) if item_key else ""
            lookups[name] = index.get(value, [])
        elif config.get("map"):
            mapping = _json_get(root, config["map"]) or {}
            if config.get("from_lookup"):
                values = lookups.get(config["from_lookup"], [])
            else:
                values = _json_get(item, config.get("item", "")) or []
            if not isinstance(values, list):
                values = [values]
            templates = config.get("keys") or [config.get("key", "{}")]
            resolved = []
            for value in values:
                label = None
                for template in templates:
                    key = template.replace("{}", _json_text(value))
                    label = mapping.get(key) if isinstance(mapping, dict) else None
                    if label:
                        break
                if label:
                    resolved.append(_json_text(label))
            lookups[name] = resolved
    return lookups


def _json_field(spec, item, lookups, root) -> str:
    if not isinstance(spec, str):
        return _json_text(spec)
    if "{" not in spec:
        return _json_text(_json_get(item, spec))
    import re as _re

    def replace(match):
        expr = match.group(1).strip()
        if expr.startswith("lookup."):
            return ", ".join(lookups.get(expr.split(".", 1)[1], []))
        value = _json_get(item, expr)
        if value is None:
            value = _json_get(root, expr)
        return ", ".join(_json_values(value))

    return _re.sub(r"\{([^{}]+)\}", replace, spec)
