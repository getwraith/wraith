"""Extract mapped values from schema.org JSON-LD script blocks."""
from __future__ import annotations

import json
from typing import Any, Dict, Iterable, List, Optional

from wraith_worker.extract import parse_html


def _objects(value: Any) -> Iterable[Dict[str, Any]]:
    if isinstance(value, dict):
        yield value
        for child in value.values():
            if isinstance(child, (dict, list)):
                yield from _objects(child)
    elif isinstance(value, list):
        for child in value:
            if isinstance(child, (dict, list)):
                yield from _objects(child)


def _lookup(obj: Dict[str, Any], path: str) -> Optional[Any]:
    current: Any = obj
    for part in path.split("."):
        if not part:
            continue
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list):
            for entry in current:
                if isinstance(entry, dict) and part in entry:
                    current = entry[part]
                    break
            else:
                return None
        else:
            return None
    return current


def extract_jsonld(html: str, mapping: Dict[str, str]) -> Dict[str, str]:
    if not html or not mapping:
        return {}
    soup = parse_html(html)
    objects: List[Dict[str, Any]] = []
    for script in soup.select('script[type="application/ld+json"]'):
        raw = script.string if script.string is not None else script.get_text()
        if not raw or not raw.strip():
            continue
        try:
            objects.extend(_objects(json.loads(raw)))
        except Exception:
            continue
    values: Dict[str, str] = {}
    for field, path in mapping.items():
        for obj in objects:
            found = _lookup(obj, path)
            if found is None or found == "" or found == []:
                continue
            values[field] = found if isinstance(found, str) else json.dumps(found, ensure_ascii=False)
            break
    return values
