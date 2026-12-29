"""Recipe parsing and validation (no network or browser access)."""
from __future__ import annotations

import json
import math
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


def _bounded_number(
    value: Any,
    label: str,
    errors: List[str],
    *,
    minimum: float,
    maximum: float,
    integer: bool = False,
) -> Optional[float]:
    if isinstance(value, bool):
        errors.append(f"`{label}` must be a number.")
        return None
    try:
        if isinstance(value, (int, float)):
            number = float(value)
        elif isinstance(value, str) and value.strip():
            number = float(value.strip())
        else:
            raise ValueError
    except (TypeError, ValueError):
        errors.append(f"`{label}` must be a number.")
        return None
    if not math.isfinite(number):
        errors.append(f"`{label}` must be a finite number.")
        return None
    if number < minimum:
        errors.append(f"`{label}` must be at least {minimum:g}.")
        return None
    if number > maximum:
        number = maximum
    if integer:
        return int(number)
    return number


def _validate_regex(raw: Any, label: str, errors: List[str]) -> Optional[str]:
    if not isinstance(raw, str) or not raw.strip():
        errors.append(f"`{label}` must be a non-empty regular expression.")
        return None
    try:
        re.compile(raw)
    except re.error:
        errors.append(f"`{label}` is not a valid regular expression.")
        return None
    return raw


def _transform_options(value: Any, label: str, errors: List[str]) -> Dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        errors.append(f"`{label}.options` must be an object.")
        return {}
    allowed = (
        "pattern", "group", "ignore_blocks", "ignore_inline", "strip",
        "trim", "ignore_empty", "skip", "max_matches", "max_chars", "prefix",
    )
    normalized: Dict[str, Any] = {}
    for key, raw in value.items():
        if key not in allowed:
            errors.append(
                f"`{label}.options`: unknown option {key!r}; use one of {', '.join(allowed)}."
            )
            continue
        if key == "pattern":
            pattern = _validate_regex(raw, f"{label}.options.pattern", errors)
            if pattern is not None:
                normalized[key] = pattern
        elif key == "group":
            if isinstance(raw, bool):
                errors.append(f"`{label}.options.group` must be a number or group name.")
            elif isinstance(raw, int):
                if raw < 0 or raw > 20:
                    errors.append(f"`{label}.options.group` must be between 0 and 20.")
                else:
                    normalized[key] = raw
            elif isinstance(raw, str) and raw.strip():
                normalized[key] = raw.strip()
            else:
                errors.append(f"`{label}.options.group` must be a number or group name.")
        elif key == "ignore_blocks":
            if not isinstance(raw, list):
                errors.append(f"`{label}.options.ignore_blocks` must be a list.")
                continue
            blocks = []
            for index, block in enumerate(raw):
                block_label = f"{label}.options.ignore_blocks[{index}]"
                if not isinstance(block, dict):
                    errors.append(f"`{block_label}` must be an object with start/end regexes.")
                    continue
                for block_key in block:
                    if block_key not in ("start", "end"):
                        errors.append(
                            f"`{block_label}`: unknown option {block_key!r}; use start and end."
                        )
                start_re = _validate_regex(block.get("start"), f"{block_label}.start", errors)
                end_re = _validate_regex(block.get("end"), f"{block_label}.end", errors)
                if start_re is not None and end_re is not None:
                    blocks.append({"start": start_re, "end": end_re})
            normalized[key] = blocks
        elif key in ("ignore_inline", "skip"):
            if isinstance(raw, str):
                raw = [raw]
            if not isinstance(raw, list):
                errors.append(f"`{label}.options.{key}` must be a string or list of regexes.")
                continue
            patterns = []
            for index, item in enumerate(raw):
                pattern = _validate_regex(item, f"{label}.options.{key}[{index}]", errors)
                if pattern is not None:
                    patterns.append(pattern)
            normalized[key] = patterns
        elif key == "strip":
            if raw is None:
                normalized[key] = None
            else:
                pattern = _validate_regex(raw, f"{label}.options.strip", errors)
                if pattern is not None:
                    normalized[key] = pattern
        elif key in ("trim", "ignore_empty"):
            if not isinstance(raw, bool):
                errors.append(f"`{label}.options.{key}` must be true or false.")
            else:
                normalized[key] = raw
        elif key in ("max_matches", "max_chars"):
            maximum = 100_000 if key == "max_matches" else 1_000_000
            number = _bounded_number(
                raw, f"{label}.options.{key}", errors,
                minimum=1, maximum=maximum, integer=True,
            )
            if number is not None:
                normalized[key] = number
        elif key == "prefix":
            if not isinstance(raw, str) or len(raw) > 500:
                errors.append(f"`{label}.options.prefix` must be a string of at most 500 characters.")
            else:
                normalized[key] = raw
    if "pattern" in normalized and "group" in normalized:
        try:
            compiled = re.compile(normalized["pattern"])
            group = normalized["group"]
            if isinstance(group, str):
                if group not in compiled.groupindex:
                    errors.append(
                        f"`{label}.options.group`: regex has no named group {group!r}."
                    )
            elif group > compiled.groups:
                errors.append(
                    f"`{label}.options.group`: regex has only {compiled.groups} capture group(s)."
                )
        except re.error:
            pass
    return normalized

def _normalise_transform_spec(
    value: Any,
    label: str,
    errors: List[str],
    *,
    allow_empty: bool = True,
) -> Dict[str, Any]:
    transforms: Any = []
    options: Any = None
    if value is None:
        transforms = []
    elif isinstance(value, str):
        transforms = [value]
    elif isinstance(value, list):
        transforms = value
    elif isinstance(value, dict):
        allowed = ("transform", "transforms", "options")
        for key in value:
            if key not in allowed:
                errors.append(
                    f"`{label}`: unknown option {key!r}; use one of {', '.join(allowed)}."
                )
        if "transform" in value:
            transforms = value.get("transform")
            if not isinstance(transforms, str):
                errors.append(f"`{label}.transform` must be a transform name.")
                transforms = []
            else:
                transforms = [transforms]
        elif "transforms" in value:
            transforms = value.get("transforms")
        options = value.get("options")
    else:
        errors.append(f"`{label}` must be a transform name, list or object.")
        transforms = []
    if isinstance(transforms, str):
        transforms = [transforms]
    if transforms is None:
        transforms = []
    if not isinstance(transforms, list):
        errors.append(f"`{label}.transforms` must be a list.")
        transforms = []
    names: List[str] = []
    for name in transforms:
        if not isinstance(name, str) or not name.strip():
            errors.append(f"`{label}.transforms` entries must be transform names.")
            continue
        name = name.strip()
        if name not in TRANSFORMS:
            errors.append(
                f"`{label}`: unknown transform {name!r}. "
                f"Use one of {', '.join(sorted(TRANSFORMS))}."
            )
            continue
        names.append(name)
    if not names and not allow_empty:
        errors.append(f"`{label}` needs at least one transform.")
    normalized_options = _transform_options(options, label, errors)
    if normalized_options and "extract_lines" not in names:
        errors.append(f"`{label}.options` is only supported by extract_lines.")
    if "extract_lines" in names and "pattern" not in normalized_options:
        errors.append(f"`{label}.options.pattern` is required for extract_lines.")
    return {
        "transforms": names,
        "options": normalized_options,
    }


def _pattern_list(value: Any, label: str, errors: List[str], default: List[str]) -> List[str]:
    if value is None:
        return list(default)
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        errors.append(f"`{label}` must be a string or list of strings.")
        return list(default)
    patterns: List[str] = []
    for entry in value:
        if not isinstance(entry, str) or not entry.strip():
            errors.append(f"`{label}` entries must be non-empty strings.")
            continue
        patterns.append(entry.strip())
    return patterns


def _validate_throttle(data: dict) -> Tuple[Optional[dict], List[str]]:
    errors: List[str] = []
    config = data.get("throttle")
    if config is None:
        return None, errors
    if not isinstance(config, dict):
        return None, ["`throttle` must be an object."]
    allowed = ("min_interval_seconds", "max_concurrency", "max_requests_per_run")
    for key in config:
        if key not in allowed:
            errors.append(
                f"`throttle`: unknown option {key!r}; use one of {', '.join(allowed)}."
            )
    interval = _bounded_number(
        config.get("min_interval_seconds", 0.0),
        "throttle.min_interval_seconds",
        errors,
        minimum=0.0,
        maximum=3600.0,
    )
    concurrency = _bounded_number(
        config.get("max_concurrency", 1),
        "throttle.max_concurrency",
        errors,
        minimum=1,
        maximum=16,
        integer=True,
    )
    max_requests = 0
    if config.get("max_requests_per_run") is not None:
        value = _bounded_number(
            config.get("max_requests_per_run"),
            "throttle.max_requests_per_run",
            errors,
            minimum=0,
            maximum=10000,
            integer=True,
        )
        if value is not None:
            max_requests = int(value)
    return {
        "min_interval_seconds": float(interval or 0.0),
        "max_concurrency": int(concurrency or 1),
        "max_requests_per_run": max_requests,
    }, errors


def _validate_files(data: dict) -> Tuple[Optional[dict], List[str]]:
    errors: List[str] = []
    config = data.get("files")
    if config is None:
        return None, errors
    if not isinstance(config, dict):
        return None, ["`files` must be an object."]
    allowed = (
        "url", "include", "exclude", "mode", "content", "fields",
        "max_archive_bytes", "max_file_bytes", "max_total_bytes",
        "max_uncompressed_bytes", "max_members", "max_files", "max_output_chars",
        "scan",
    )
    for key in config:
        if key not in allowed:
            errors.append(
                f"`files`: unknown option {key!r}; use one of {', '.join(allowed)}."
            )
    url = _string(config.get("url"))
    if not url:
        errors.append("`files.url` is required.")
    include = _pattern_list(config.get("include"), "files.include", errors, ["**/*"])
    exclude = _pattern_list(config.get("exclude"), "files.exclude", errors, [])
    mode = _string(config.get("mode") or "merge").lower()
    if mode not in ("merge", "per_file"):
        errors.append('`files.mode` must be "merge" or "per_file".')
        mode = "merge"

    def limit(name: str, default: int, maximum: int, minimum: int = 1) -> int:
        value = _bounded_number(
            config.get(name, default), f"files.{name}", errors,
            minimum=minimum, maximum=maximum, integer=True,
        )
        return int(value if value is not None else default)

    max_total = limit("max_total_bytes", 20_000_000, 500_000_000)
    if "max_uncompressed_bytes" in config:
        if "max_total_bytes" in config:
            errors.append("`files`: use either max_total_bytes or max_uncompressed_bytes, not both.")
        else:
            max_total = limit("max_uncompressed_bytes", 20_000_000, 500_000_000)
    limits = {
        "max_archive_bytes": limit("max_archive_bytes", 20_000_000, 200_000_000),
        "max_file_bytes": limit("max_file_bytes", 2_000_000, 100_000_000),
        "max_total_bytes": max_total,
        "max_members": limit("max_members", 500, 10_000),
        "max_files": limit("max_files", 25, 500),
        "max_output_chars": limit("max_output_chars", 100_000, 2_000_000),
    }

    fields_raw = config.get("fields")
    fields: Dict[str, Dict[str, Any]] = {}
    if fields_raw is not None:
        if not isinstance(fields_raw, dict):
            errors.append("`files.fields` must be an object.")
            fields_raw = {}
        for name, spec in fields_raw.items():
            field_name = str(name).strip()
            label = f"files.fields.{field_name}"
            if not field_name:
                errors.append("`files.fields` keys must be non-empty field names.")
                continue
            if isinstance(spec, str):
                spec = {"transform": spec}
            elif isinstance(spec, list):
                spec = {"transforms": spec}
            if not isinstance(spec, dict):
                errors.append(f"`{label}` must be an object or transform name.")
                continue
            field_allowed = ("include", "exclude", "transform", "transforms", "options")
            for key in spec:
                if key not in field_allowed:
                    errors.append(
                        f"`{label}`: unknown option {key!r}; use one of {', '.join(field_allowed)}."
                    )
            transform_spec = _normalise_transform_spec(
                {key: spec[key] for key in ("transform", "transforms", "options") if key in spec},
                label,
                errors,
            )
            fields[field_name] = {
                "include": _pattern_list(spec.get("include"), f"{label}.include", errors, []) or None,
                "exclude": _pattern_list(spec.get("exclude"), f"{label}.exclude", errors, []) or None,
                "transforms": transform_spec["transforms"],
                "options": transform_spec["options"],
            }

    content: Optional[Dict[str, Any]]
    if "content" in config:
        raw_content = config["content"]
        if raw_content is False:
            content = None
        elif raw_content is None:
            content = None if fields else {"transforms": [], "options": {}}
        elif raw_content is True:
            content = {"transforms": [], "options": {}}
        elif isinstance(raw_content, dict):
            content = _normalise_transform_spec(raw_content, "files.content", errors)
        else:
            errors.append("`files.content` must be false or an object with transform/options.")
            content = {"transforms": [], "options": {}}
    else:
        content = None if fields else {"transforms": [], "options": {}}
    if content is None and not fields:
        errors.append("Add `files.content` or at least one `files.fields` entry.")

    scan = config.get("scan", True)
    if not isinstance(scan, bool):
        errors.append("`files.scan` must be true or false.")
        scan = True
    normalized = {
        "url": url,
        "include": include,
        "exclude": exclude,
        "mode": mode,
        "content": content,
        "fields": fields,
        "scan": scan,
        **limits,
    }
    return normalized, errors


def _normalise_feed_field(value: Any, label: str) -> Tuple[dict, List[str]]:
    errors: List[str] = []
    field: Dict[str, Any] = {
        "from": [],
        "transforms": [],
        "options": {},
        "regex": None,
        "group": 0,
        "default": "",
    }
    specs: List[str] = []
    attribute: Optional[str] = None
    raw_transforms: Any = []
    options: Any = None
    if isinstance(value, str):
        specs = [value]
    elif isinstance(value, list):
        if not all(isinstance(item, str) for item in value):
            return field, [f"`{label}` must contain element paths."]
        specs = list(value)
    elif isinstance(value, dict):
        allowed = ("from", "selector", "attribute", "attr", "transform", "transforms", "options", "regex", "group", "default")
        for key in value:
            if key not in allowed:
                errors.append(
                    f"`{label}`: unknown option {key!r}; use one of {', '.join(allowed)}."
                )
        raw = value.get("from", value.get("selector"))
        if isinstance(raw, str):
            specs = [raw]
        elif isinstance(raw, list):
            specs = []
            for item in raw:
                if isinstance(item, dict) and item.get("path"):
                    specs.append(item)
                elif isinstance(item, str):
                    specs.append(item)
                else:
                    errors.append(f"`{label}.from` entries must be element paths.")
        else:
            errors.append(f"`{label}` needs `from` (an element path or list).")
            specs = []
        attribute = value.get("attribute", value.get("attr"))
        raw_transforms = value.get("transforms", value.get("transform") or [])
        options = value.get("options")
        field["regex"] = str(value["regex"]) if value.get("regex") else None
        if field["regex"]:
            try:
                re.compile(field["regex"])
            except re.error:
                errors.append(f"`{label}.regex` is not a valid regular expression.")
        try:
            field["group"] = max(0, min(int(value.get("group", 0)), 20))
        except (TypeError, ValueError):
            errors.append(f"`{label}.group` must be a number.")
        field["default"] = str(value.get("default") or "")
    else:
        return field, [f"`{label}` must be an element path or an object."]

    if isinstance(raw_transforms, str):
        raw_transforms = [raw_transforms]
    if raw_transforms is None:
        raw_transforms = []
    if not isinstance(raw_transforms, list):
        errors.append(f"`{label}.transforms` must be a list.")
        raw_transforms = []
    for name in raw_transforms:
        if name not in TRANSFORMS:
            errors.append(
                f"`{label}`: unknown transform {name!r}. "
                f"Use one of {', '.join(sorted(TRANSFORMS))}."
            )
        else:
            field["transforms"].append(str(name))
    if options is not None:
        normalized_options = _transform_options(options, label, errors)
        if normalized_options and "extract_lines" not in field["transforms"]:
            errors.append(f"`{label}.options` is only supported by extract_lines.")
        if "extract_lines" in field["transforms"] and "pattern" not in normalized_options:
            errors.append(f"`{label}.options.pattern` is required for extract_lines.")
        field["options"] = normalized_options

    parsed = []
    for spec in specs:
        if isinstance(spec, dict):
            path = str(spec.get("path") or "").strip()
            attr = spec.get("attribute", attribute)
        else:
            path = spec.strip()
            attr = attribute
            if "@" in path:
                path, _, attr_part = path.rpartition("@")
                path = path.strip()
                attr = attr_part.strip() or attr
        if not path:
            errors.append(f"`{label}` has an empty element path.")
            continue
        parsed.append({"path": path, "attribute": str(attr) if attr else None})
    field["from"] = parsed
    return field, errors


def _validate_feed_script(data: dict) -> Tuple[dict, List[str]]:
    errors: List[str] = []
    config = data.get("feed")
    if not isinstance(config, dict):
        return {}, ["`feed` must be an object."]
    allowed = ("url", "item", "fields", "max_items")
    for key in config:
        if key not in allowed:
            errors.append(
                f"`feed`: unknown option {key!r}; use one of {', '.join(allowed)}."
            )
    url = _string(config.get("url"))
    if not url:
        errors.append("`feed.url` is required.")
    item_path = _string(config.get("item") or "item")
    if not item_path:
        errors.append("`feed.item` cannot be empty.")
    fields_raw = config.get("fields") or {}
    if not isinstance(fields_raw, dict):
        errors.append("`feed.fields` must be an object.")
        fields_raw = {}
    if not fields_raw:
        errors.append("Add at least one `feed.fields` entry.")
    fields: Dict[str, dict] = {}
    for key, value in fields_raw.items():
        field, field_errors = _normalise_feed_field(value, f"feed.fields.{key}")
        errors.extend(field_errors)
        if field["from"]:
            fields[str(key)] = field
    try:
        max_items = int(config.get("max_items", 50))
    except (TypeError, ValueError):
        errors.append("`feed.max_items` must be a number.")
        max_items = 50
    normalized = {
        "feed": {
            "url": url,
            "item": item_path,
            "fields": fields,
            "max_items": max(1, min(max_items, 500)),
        }
    }
    return _attach_meta(data, normalized, errors)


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
    """Carry extractor, egress, files stage and throttle choices through validation."""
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
    if data.get("egress") is not None:
        value = _string(data.get("egress")).lower()
        if value not in ("proxy", "direct"):
            errors.append('`egress` must be "proxy" or "direct" when set.')
        else:
            normalized["egress"] = value
    throttle, throttle_errors = _validate_throttle(data)
    errors.extend(throttle_errors)
    if throttle is not None:
        normalized["throttle"] = throttle
        extract = normalized.get("extract")
        if isinstance(extract, dict) and "follow_concurrency" in extract:
            extract["follow_concurrency"] = min(
                int(extract.get("follow_concurrency", 4)),
                int(throttle.get("max_concurrency", 1)),
            )
    files, files_errors = _validate_files(data)
    errors.extend(files_errors)
    if files is not None:
        normalized["files"] = files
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

    if "feed" in data or _string(data.get("extractor")).lower() == "feed":
        return _validate_feed_script(data)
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
