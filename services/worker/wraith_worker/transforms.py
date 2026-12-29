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


def register_transform(name: str, fn: Transform, *, preformatted: bool = False) -> Transform:
    if not name:
        raise ValueError("A transform needs a name.")
    TRANSFORMS[name] = fn
    if preformatted:
        PREFORMATTED_TRANSFORMS.add(name)
    else:
        PREFORMATTED_TRANSFORMS.discard(name)
    return fn


def unregister_transform(name: str) -> None:
    TRANSFORMS.pop(name, None)
    PREFORMATTED_TRANSFORMS.discard(name)


def is_preformatted_transform(name: str) -> bool:
    return str(name or "") in PREFORMATTED_TRANSFORMS


def transform_names() -> List[str]:
    return sorted(TRANSFORMS)


def apply_transforms(
    value: str,
    names: Optional[List[str]],
    base_url: str = "",
    context: Optional[Dict[str, Any]] = None,
) -> str:
    """Apply named transforms in order; unknown names are ignored."""
    result = "" if value is None else str(value)
    transform_context = {"base_url": base_url}
    if context:
        transform_context.update(context)
    for name in names or []:
        fn = TRANSFORMS.get(name)
        if fn is None:
            continue
        try:
            result = fn(result, transform_context)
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
    try:
        from email.utils import parsedate_to_datetime

        parsed = parsedate_to_datetime(text)
        if parsed is not None:
            return parsed.date().isoformat()
    except Exception:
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


PREFORMATTED_TRANSFORMS: set[str] = set()


def _compile_optional(pattern: Any) -> Optional[re.Pattern]:
    if not isinstance(pattern, str) or not pattern:
        return None
    try:
        return re.compile(pattern)
    except re.error:
        return None


def _mask_inline(line: str, patterns: List[re.Pattern]) -> str:
    masked = line
    for pattern in patterns:
        masked = pattern.sub(lambda m: " " * len(m.group(0)), masked)
    return masked


def extract_lines(value: str, context: Optional[Dict[str, Any]] = None) -> str:
    """Generic per-line regex extractor with optional block/inline masking.

    Returns deterministic ``filename:line: value`` (or ``line: value`` without
    filename metadata) references. File-type specifics live entirely in the
    transform options supplied by the recipe.
    """
    options = context or {}
    pattern = _compile_optional(options.get("pattern"))
    if pattern is None:
        return ""
    filename = options.get("filename")
    group = options.get("group", 0)
    if isinstance(group, str) and group.isdigit():
        group = int(group)

    inline_patterns = [
        compiled
        for compiled in (
            _compile_optional(item) for item in (options.get("ignore_inline") or [])
        )
        if compiled is not None
    ]
    blocks: List[tuple[re.Pattern, re.Pattern]] = []
    for block in options.get("ignore_blocks") or []:
        if not isinstance(block, dict):
            continue
        start = _compile_optional(block.get("start"))
        end = _compile_optional(block.get("end"))
        if start is not None and end is not None:
            blocks.append((start, end))
    skip_patterns = [
        compiled
        for compiled in (_compile_optional(item) for item in (options.get("skip") or []))
        if compiled is not None
    ]
    strip_pattern = _compile_optional(options.get("strip"))
    trim = bool(options.get("trim", True))
    ignore_empty = bool(options.get("ignore_empty", True))
    try:
        max_matches = max(1, min(int(options.get("max_matches", 200)), 100_000))
    except (TypeError, ValueError):
        max_matches = 200
    try:
        max_chars = max(1, min(int(options.get("max_chars", 20_000)), 1_000_000))
    except (TypeError, ValueError):
        max_chars = 20_000
    if "prefix" in options:
        prefix_template = str(options.get("prefix") or "")
    elif filename:
        prefix_template = "{filename}:{line}: "
    else:
        prefix_template = "{line}: "

    text = "" if value is None else str(value)
    out: List[str] = []
    block_stack: List[re.Pattern] = []
    for line_no, line in enumerate(
        text.replace("\r\n", "\n").replace("\r", "\n").split("\n"), start=1
    ):
        if block_stack:
            if block_stack[-1].search(line):
                block_stack.pop()
            continue
        masked_line = _mask_inline(line, inline_patterns) if inline_patterns else line
        match = pattern.search(masked_line)
        block_hit = None
        for start, end in blocks:
            found = start.search(masked_line)
            if found is not None and (match is None or found.start() <= match.start()):
                block_hit = (found, end)
                break
        if block_hit is not None:
            found, end = block_hit
            if not end.search(masked_line, found.end()):
                block_stack.append(end)
            continue
        if match is None:
            continue
        try:
            if isinstance(group, str):
                start_pos, end_pos = match.span(group)
            else:
                start_pos, end_pos = match.span(int(group))
        except (IndexError, KeyError, TypeError, ValueError):
            continue
        raw = line[start_pos:end_pos]
        if strip_pattern is not None:
            raw = strip_pattern.sub("", raw)
        if trim:
            raw = raw.strip()
        if ignore_empty and not raw:
            continue
        if any(skip.search(raw) for skip in skip_patterns):
            continue
        prefix = (
            prefix_template.replace("{filename}", str(filename or ""))
            .replace("{line}", str(line_no))
        )
        out.append(prefix + raw)
        if len(out) >= max_matches:
            break
    joined = "\n".join(out)
    if max_chars > 0 and len(joined) > max_chars:
        joined = joined[:max_chars]
    return joined


def _extract_lines_transform(value: str, context: Dict[str, Any]) -> str:
    return extract_lines(value, context)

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
register_transform("extract_lines", _extract_lines_transform, preformatted=True)
