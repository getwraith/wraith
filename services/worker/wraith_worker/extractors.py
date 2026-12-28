"""Extractor registry: how a site's bytes become documents.

Built-ins are ``http``, ``browser``, ``sitemap`` and ``json``. A site script can
name one explicitly with ``"extractor": "sitemap"``; otherwise the script shape
(``sitemap``/``json`` keys) or the site's engine picks it.

Extensions register their own callable:

    from wraith_worker.extractors import register_extractor
    register_extractor("rss", run_rss, label="RSS feed")
"""

from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional


@dataclass
class Extractor:
    name: str
    run: Callable[..., Any]
    label: str = ""


_REGISTRY: Dict[str, Extractor] = {}


def register_extractor(
    name: str, run: Callable[..., Any], label: str = ""
) -> Extractor:
    if not name:
        raise ValueError("An extractor needs a name.")
    extractor = Extractor(name=name, run=run, label=label or name)
    _REGISTRY[name] = extractor
    return extractor


def unregister_extractor(name: str) -> None:
    _REGISTRY.pop(name, None)


def get_extractor(name: str) -> Optional[Extractor]:
    return _REGISTRY.get(str(name or "").lower())


def extractor_names() -> List[str]:
    return sorted(_REGISTRY)


def extractor_choices() -> List[Dict[str, str]]:
    return [
        {"name": name, "label": extractor.label}
        for name, extractor in sorted(_REGISTRY.items())
    ]


def detect_extractor(site: Dict, script: Dict) -> str:
    """Resolve which extractor a site uses."""
    explicit = str(script.get("extractor") or "").strip().lower()
    if explicit:
        return explicit
    if "feed" in script:
        return "feed"
    if "sitemap" in script:
        return "sitemap"
    if "json" in script:
        return "json"
    return str(site.get("engine") or "http").lower()
