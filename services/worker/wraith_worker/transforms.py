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


_VERBATIM_ENVS = ("verbatim", "verbatim*", "Verbatim", "lstlisting", "minted", "alltt")
_VERB_BEGIN_RE = re.compile(r"\\begin\{(" + "|".join(re.escape(env) for env in _VERBATIM_ENVS) + r")\}")
_VERB_END_RE = re.compile(r"\\end\{(" + "|".join(re.escape(env) for env in _VERBATIM_ENVS) + r")\}")
_TEX_DIRECTIVE_RE = re.compile(r"^(?:!TEX\b|!BIB\b|-\*-)", re.IGNORECASE)
_TEX_SEPARATOR_RE = re.compile(r"^[-=_*~#.\s]{2,}$")


def _mask_tex_verb(line: str) -> str:
    """Replace inline ``\\verb|...|`` spans with spaces (preserving positions)."""
    chars = list(line)
    i = 0
    length = len(chars)
    while i < length:
        if line.startswith("\\verb", i):
            backslashes = 0
            k = i - 1
            while k >= 0 and line[k] == "\\":
                backslashes += 1
                k -= 1
            if backslashes % 2:
                i += 1
                continue
            j = i + 5
            if j < length and line[j] == "*":
                j += 1
            if j < length and not line[j].isalpha() and not line[j].isspace():
                delimiter = line[j]
                end = line.find(delimiter, j + 1)
                if end == -1:
                    end = length - 1
                for pos in range(i, end + 1):
                    chars[pos] = " "
                i = end + 1
                continue
        i += 1
    return "".join(chars)


def _tex_comment_index(line: str) -> Optional[int]:
    masked = _mask_tex_verb(line)
    for index, char in enumerate(masked):
        if char != "%":
            continue
        backslashes = 0
        pos = index - 1
        while pos >= 0 and masked[pos] == "\\":
            backslashes += 1
            pos -= 1
        if backslashes % 2 == 0:
            return index
    return None


def extract_tex_comments(
    value: str,
    *,
    filename: Optional[str] = None,
    ignore_separators: bool = True,
    max_comments: int = 200,
    max_chars: int = 20_000,
) -> str:
    """Extract TeX ``%`` comments with optional ``file.tex:line:`` references."""
    text = "" if value is None else str(value)
    out: List[str] = []
    verbatim_env: Optional[str] = None
    for line_no, line in enumerate(text.replace("\r\n", "\n").replace("\r", "\n").split("\n"), start=1):
        if verbatim_env is not None:
            if _VERB_END_RE.search(line):
                verbatim_env = None
            continue
        comment_index = _tex_comment_index(line)
        begin = _VERB_BEGIN_RE.search(line)
        if begin is not None and (comment_index is None or begin.start() < comment_index):
            env_name = begin.group(1)
            if not _VERB_END_RE.search(line, begin.end()):
                verbatim_env = env_name
            continue
        if comment_index is None:
            continue
        comment = re.sub(r"^[%\s]+", "", line[comment_index + 1 :]).strip()
        if not comment:
            continue
        if _TEX_DIRECTIVE_RE.match(comment):
            continue
        if ignore_separators and _TEX_SEPARATOR_RE.match(comment):
            continue
        prefix = f"{filename}:{line_no}: " if filename else f"{line_no}: "
        out.append(prefix + comment)
        if len(out) >= max_comments:
            break
    joined = "\n".join(out)
    if max_chars > 0 and len(joined) > max_chars:
        joined = joined[:max_chars]
    return joined


def _tex_comments(value: str, context: Dict[str, Any]) -> str:
    options = context or {}
    filename = options.get("filename")
    try:
        max_comments = max(1, min(int(options.get("max_comments", 200)), 10_000))
    except (TypeError, ValueError):
        max_comments = 200
    try:
        max_chars = max(1, min(int(options.get("max_chars", 20_000)), 1_000_000))
    except (TypeError, ValueError):
        max_chars = 20_000
    return extract_tex_comments(
        value,
        filename=str(filename) if filename else None,
        ignore_separators=bool(options.get("ignore_separators", True)),
        max_comments=max_comments,
        max_chars=max_chars,
    )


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
    ("tex_comments", _tex_comments),
):
    register_transform(_name, _fn)
