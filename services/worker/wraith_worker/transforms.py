"""Value transforms for extracted fields.

Transforms are small, named functions applied to a selector's value after
extraction. They are registered so scripts and plugins can share them:

    {"type": "trim"}                     -> built-in
    register_transform("vat", normalise) -> extension
"""

import datetime
import html
import re
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from wraith_core.normalize import normalize_date, normalize_location

Transform = Callable[[str, Dict[str, Any]], str]

TRANSFORMS: Dict[str, Transform] = {}


def register_transform(name: str, fn: Transform) -> Transform:
    if not name:
        raise ValueError("A transform needs a name.")
    TRANSFORMS[name] = fn
    return fn


def unregister_transform(name: str) -> None:
    TRANSFORMS.pop(name, None)


def transform_names() -> List[str]:
    return sorted(TRANSFORMS)


def apply_transforms(
    value: str, names: Optional[List[str]], base_url: str = ""
) -> str:
    """Apply named transforms in order; unknown names are ignored."""
    result = "" if value is None else str(value)
    for name in names or []:
        fn = TRANSFORMS.get(name)
        if fn is None:
            continue
        try:
            result = fn(result, {"base_url": base_url})
        except Exception:  # a bad transform must not break extraction
            continue
    return result


def _trim(value: str, context: Dict[str, Any]) -> str:
    return value.strip()


def _collapse(value: str, context: Dict[str, Any]) -> str:
    return re.sub(r"\s+", " ", value).strip()


def _lower(value: str, context: Dict[str, Any]) -> str:
    return value.lower()


def _upper(value: str, context: Dict[str, Any]) -> str:
    return value.upper()


def _strip_html(value: str, context: Dict[str, Any]) -> str:
    if "<" not in value:
        return value
    text = BeautifulSoup(value, "html.parser").get_text(" ", strip=True)
    return re.sub(r"\s+", " ", text).strip()


def _absolute_url(value: str, context: Dict[str, Any]) -> str:
    base = context.get("base_url") or ""
    if not value:
        return value
    try:
        return urljoin(base, value)
    except ValueError:
        return value


def _unescape(value: str, context: Dict[str, Any]) -> str:
    return html.unescape(value)


_DATE_FORMATS = (
    "%d-%m-%Y",
    "%d/%m/%Y",
    "%Y-%m-%d",
    "%d %B %Y",
    "%d %b %Y",
    "%Y-%m-%dT%H:%M:%S%z",
    "%Y-%m-%dT%H:%M:%S",
)


def _date(value: str, context: Dict[str, Any]) -> str:
    text = value.strip()
    if not text:
        return ""
    normalized = normalize_date(text)
    if normalized and normalized != text:
        return normalized
    candidate = text.replace("Z", "+00:00")
    try:
        return datetime.datetime.fromisoformat(candidate).date().isoformat()
    except ValueError:
        pass
    # Strip a trailing time from "10 december 2026 14:00".
    for fmt in _DATE_FORMATS:
        try:
            return datetime.datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    match = re.search(r"\d{1,2}[-/]\d{1,2}[-/]\d{4}", text)
    if match:
        for fmt in ("%d-%m-%Y", "%d/%m/%Y"):
            try:
                return datetime.datetime.strptime(match.group(0), fmt).date().isoformat()
            except ValueError:
                continue
    return text


_NUMBER_RE = re.compile(r"[-+]?\d[\d\s.,']*(?:[eE][-+]?\d+)?")


def _numbers(value: str, context: Dict[str, Any]) -> str:
    """Extract a number while preserving decimal places and normalising grouping."""
    text = "" if value is None else str(value)
    match = _NUMBER_RE.search(text)
    if not match:
        return ""
    raw = match.group(0).strip().rstrip(".,")
    raw = raw.replace(" ", "").replace("'", "")
    if not raw:
        return ""
    sign = ""
    if raw[0] in "+-":
        sign, raw = raw[0], raw[1:]
    if not raw:
        return ""
    exponent = ""
    exp_match = re.search(r"[eE][-+]?\d+$", raw)
    if exp_match:
        exponent = exp_match.group(0)
        raw = raw[: exp_match.start()]
    if "." in raw and "," in raw:
        if raw.rfind(",") > raw.rfind("."):
            raw = raw.replace(".", "").replace(",", ".")
        else:
            raw = raw.replace(",", "")
    elif "," in raw:
        parts = raw.split(",")
        if len(parts) == 2 and len(parts[1]) != 3:
            raw = raw.replace(",", ".")
        else:
            raw = raw.replace(",", "")
    elif raw.count(".") > 1:
        raw = raw.replace(".", "")
    normalized = ("" if sign == "+" else sign) + raw + exponent
    try:
        number = Decimal(normalized)
        if number.is_finite():
            return format(number, "f")
    except InvalidOperation:
        pass
    return normalized


for _name, _fn in (
    ("trim", _trim),
    ("collapse_whitespace", _collapse),
    ("lower", _lower),
    ("upper", _upper),
    ("strip_html", _strip_html),
    ("absolute_url", _absolute_url),
    ("unescape", _unescape),
    ("date", _date),
    ("date_iso", _date),
    ("location", lambda value, context: normalize_location(value)),
    ("number", _numbers),
):
    register_transform(_name, _fn)
