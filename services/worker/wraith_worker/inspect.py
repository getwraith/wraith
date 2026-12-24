"""Heuristic recipe suggestions for a fetched page.

The goal is low-code: point at a listing page and get a working first draft with
an item selector, field selectors, fallbacks and transforms, instead of writing
CSS from memory.
"""

from collections import Counter, defaultdict
from typing import Any, Dict, List, Optional

from wraith_worker.extract import parse_html

BLOCK_TAGS = ("article", "li", "section", "div")
SKIP_TAGS = {"nav", "header", "footer", "aside", "script", "style", "form"}


def _text(element) -> str:
    return " ".join(element.get_text(" ", strip=True).split())


def _classes(element) -> List[str]:
    return [value for value in (element.get("class") or []) if value]


def _selector(element) -> str:
    classes = _classes(element)[:2]
    if classes:
        return element.name + "".join(f".{value}" for value in classes)
    return element.name


def _inside_skipped(element) -> bool:
    parent = element
    while parent is not None and getattr(parent, "name", None):
        if parent.name in SKIP_TAGS:
            return True
        parent = parent.parent
    return False


def _candidates(soup) -> List[Dict[str, Any]]:
    groups: Dict[str, List[Any]] = defaultdict(list)
    for tag in BLOCK_TAGS:
        for element in soup.find_all(tag):
            if _inside_skipped(element):
                continue
            if element.find(["h1", "h2", "h3", "h4", "a"]) is None:
                continue
            groups[_selector(element)].append(element)

    candidates = []
    for selector, elements in groups.items():
        if len(elements) < 2:
            continue
        sample = elements[0]
        heading = sample.find(["h1", "h2", "h3", "h4"])
        has_link = sample.find("a", href=True) is not None
        has_time = sample.find("time") is not None
        score = len(elements) * 2 + int(has_link) + int(has_time) + int(heading is not None)
        candidates.append(
            {
                "selector": selector,
                "count": len(elements),
                "score": score,
                "sample": _text(heading or sample)[:90],
                "element": sample,
            }
        )
    candidates.sort(key=lambda item: (-item["score"], -item["count"], item["selector"]))
    return candidates


def _block_fields(block) -> Dict[str, Any]:
    fields: Dict[str, Any] = {}
    heading = block.find(["h1", "h2", "h3", "h4"])
    link = heading.find("a", href=True) if heading else None
    if link is None:
        link = block.find("a", href=True)
    if heading is not None:
        fields["title"] = {
            "from": [heading.name, "a"],
            "transforms": ["collapse_whitespace"],
        }
    if link is not None:
        prefix = f"{heading.name} a" if heading and heading.find("a", href=True) else "a"
        fields["url"] = {
            "from": list(dict.fromkeys([prefix, "a"])),
            "attribute": "href",
            "transforms": ["absolute_url"],
        }
    time_element = block.find("time")
    if time_element is not None:
        uses_datetime = bool(time_element.get("datetime"))
        fields["date"] = {
            "from": ["time"],
            **({"attribute": "datetime"} if uses_datetime else {}),
            "transforms": ["date", "trim"],
        }
    else:
        date_element = block.select_one("[class*=date], [class*=Date]")
        if date_element is not None:
            fields["date"] = {
                "from": [_selector(date_element)],
                "transforms": ["date", "trim"],
            }
    paragraphs = block.find_all("p")
    if paragraphs:
        longest = max(paragraphs[:4], key=lambda node: len(_text(node)))
        fields["content"] = {
            "from": ["p", _selector(longest)],
            "transforms": ["strip_html", "collapse_whitespace"],
        }
    else:
        fields["content"] = {
            "from": [":scope"],
            "transforms": ["strip_html", "collapse_whitespace"],
        }
    return fields


def _page_fields(soup) -> Dict[str, Any]:
    fields: Dict[str, Any] = {}
    heading = soup.find(["h1", "h2"])
    if heading is not None:
        fields["title"] = {"from": [heading.name], "transforms": ["collapse_whitespace"]}
    else:
        title = soup.find("title")
        if title is not None:
            fields["title"] = {"from": ["title"], "transforms": ["collapse_whitespace"]}
    fields["content"] = {
        "from": ["article", "main", ":"],
        "transforms": ["strip_html", "collapse_whitespace"],
    }
    return fields


def suggest_recipe(html: str, base_url: str) -> Dict[str, Any]:
    """Return a draft recipe and the candidates that informed it."""
    soup = parse_html(html)
    candidates = _candidates(soup)
    notes: List[str] = ["The recipe opens the analysed URL with `goto: .`."]
    if candidates:
        best = candidates[0]
        item = best["selector"]
        fields = _block_fields(best["element"])
        notes.append(
            f"Found {best['count']} blocks matching {item!r}."
        )
        if best["count"] > 12:
            notes.append(
                "That is a lot of blocks; narrow the item selector if the "
                "listing repeats nested elements."
            )
    else:
        item = ""
        fields = _page_fields(soup)
        notes.append(
            "No repeating list was detected; drafted a single-page recipe. "
            "Add an item selector if the page lists multiple results."
        )

    for key in ("url", "title", "content", "date"):
        if key not in fields:
            notes.append(f"No {key} field was detected; add one if needed.")

    recipe = {
        # "." stays on the analysed URL; "/" would jump to the site root.
        "steps": [{"goto": "."}, {"wait_for": "body"}],
        "extract": {
            "item": item,
            "fields": fields,
            "follow": bool("url" in fields),
            "max_items": 20,
        },
    }
    return {
        "recipe": recipe,
        "item": item,
        "fields": sorted(fields),
        "candidates": [
            {
                "selector": entry["selector"],
                "count": entry["count"],
                "sample": entry["sample"],
            }
            for entry in candidates[:5]
        ],
        "notes": notes,
        "base_url": base_url,
    }
