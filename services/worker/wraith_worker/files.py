"""Generic per-item file/archive following stage for source recipes."""
from __future__ import annotations

import re
from dataclasses import replace
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, unquote, urljoin, urlparse

from wraith_core.errors import public_error
from wraith_worker.archive import ArchiveFile, ArchiveLimits, matches_glob, read_archive
from wraith_worker.extraction import _raise
from wraith_worker.safe_fetch import safe_get, validate_worker_url
from wraith_worker.transforms import apply_transforms, is_preformatted_transform


_PLACEHOLDER_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_.-]*)\}")


def _lookup(values: Dict[str, Any], key: str) -> Any:
    if key in values:
        return values[key]
    current: Any = values
    for part in key.split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        else:
            return None
    return current


def _document_values(document) -> Dict[str, Any]:
    values: Dict[str, Any] = {
        "title": document.title or "",
        "url": document.url or "",
        "content": document.text or "",
        "published": document.published or "",
        "source": document.source or "",
    }
    metadata = getattr(document, "metadata", None) or {}
    fields = metadata.get("fields") or {}
    if isinstance(fields, dict):
        values["fields"] = fields
        for key, value in fields.items():
            values.setdefault(str(key), "" if value is None else str(value))
    for key, value in metadata.items():
        if key in ("fields", "engine", "route"):
            continue
        if value is not None:
            values.setdefault(str(key), str(value))
    return values


def render_url_template(template: str, values: Dict[str, Any]) -> Tuple[Optional[str], Optional[str]]:
    """Render ``{field}`` placeholders; return (url, missing_field)."""
    missing: List[str] = []

    def replace(match: re.Match) -> str:
        name = match.group(1)
        value = _lookup(values, name)
        if value is None or str(value).strip() == "":
            missing.append(name)
            return ""
        return str(value).strip()

    rendered = _PLACEHOLDER_RE.sub(replace, template)
    if missing:
        return None, missing[0]
    return rendered, None


def _filename_hint(url: str) -> str:
    path = unquote(urlparse(url).path or "")
    name = path.rsplit("/", 1)[-1].strip() if path else ""
    return name or "file.txt"


def _filter_files(
    files: List[ArchiveFile],
    include: Optional[List[str]],
    exclude: Optional[List[str]],
) -> List[ArchiveFile]:
    if include is None and exclude is None:
        return list(files)
    selected = []
    for item in files:
        if include is not None and include and not any(matches_glob(item.name, pattern) for pattern in include):
            continue
        if exclude and any(matches_glob(item.name, pattern) for pattern in exclude):
            continue
        selected.append(item)
    return selected


def _render_files(
    files: List[ArchiveFile],
    spec: Dict[str, Any],
    base_url: str,
    max_chars: int,
    warnings: List[str],
    label: str,
) -> str:
    transforms = list(spec.get("transforms") or [])
    options = dict(spec.get("options") or {})
    outputs: List[Tuple[str, str]] = []
    for selected in files:
        text = selected.data.decode("utf-8-sig", errors="replace")
        context = dict(options)
        context["filename"] = selected.name
        rendered = apply_transforms(text, transforms, base_url, context=context) if transforms else text
        if rendered:
            outputs.append((selected.name, rendered))
    if not outputs:
        return ""
    if any(is_preformatted_transform(name) for name in transforms):
        # Line extractors already prefix each line with filename:line references.
        joined = "\n".join(rendered for _, rendered in outputs)
    else:
        multiple = len(outputs) > 1
        parts = []
        for name, rendered in outputs:
            if multiple:
                parts.append(f"==> {name} <==\n{rendered}")
            else:
                parts.append(rendered)
        joined = "\n".join(parts)
    if max_chars > 0 and len(joined) > max_chars:
        joined = joined[:max_chars]
        warnings.append(
            f"{label}: extracted file text was truncated to {max_chars} characters."
        )
    return joined


def _set_document_field(document, key: str, value: str) -> None:
    if key == "title":
        document.title = value
    elif key == "content":
        document.text = value
    elif key in ("published", "date"):
        document.published = (value[:100] or None) if value else None
    else:
        metadata = dict(getattr(document, "metadata", None) or {})
        fields = dict(metadata.get("fields") or {})
        fields[key] = value
        metadata["fields"] = fields
        document.metadata = metadata


def _fetch_item_files(document, config: Dict[str, Any], site: Dict[str, Any], egress, warnings: List[str]):
    values = _document_values(document)
    rendered_url, missing = render_url_template(config["url"], values)
    if missing:
        warnings.append(
            f"Skipped file fetch for {_display_url(document.url)}: missing field {missing!r}."
        )
        return None
    base = site.get("base_url") or document.url or ""
    try:
        target = validate_worker_url(urljoin(base, rendered_url or ""), egress)
    except Exception as exc:
        warnings.append(
            f"Skipped file fetch for {_display_url(document.url)}: {public_error(exc, default='target is not allowed.')}"
        )
        return None
    try:
        response = safe_get(egress, target)
        _raise(response)
        content = getattr(response, "content", None)
        if content is None:
            content = (getattr(response, "text", "") or "").encode("utf-8", "replace")
        if not isinstance(content, (bytes, bytearray)):
            content = bytes(content)
    except Exception as exc:
        warnings.append(
            f"files {_display_url(target)} failed: {public_error(exc, default='could not be fetched.')}"
        )
        return None

    limits = ArchiveLimits(
        max_archive_bytes=int(config.get("max_archive_bytes", 20_000_000)),
        max_file_bytes=int(config.get("max_file_bytes", 2_000_000)),
        max_total_bytes=int(config.get("max_total_bytes", 20_000_000)),
        max_members=int(config.get("max_members", 500)),
        max_files=int(config.get("max_files", 25)),
        max_output_chars=int(config.get("max_output_chars", 100_000)),
        scan=bool(config.get("scan", True)),
    )
    fields = config.get("fields") or {}
    effective_include = list(config.get("include") or ["**/*"])
    for field_spec in fields.values():
        for pattern in field_spec.get("include") or []:
            if pattern not in effective_include:
                effective_include.append(pattern)
    archive_result = read_archive(
        bytes(content),
        include=effective_include,
        exclude=list(config.get("exclude") or []),
        limits=limits,
        filename_hint=_filename_hint(target),
    )
    label = _display_url(target)
    for warning in archive_result.warnings:
        warnings.append(f"{label}: {warning}")
    if not archive_result.files:
        return None
    return archive_result, values, label, limits, target


def _display_url(url: Any, limit: int = 120) -> str:
    value = re.sub(r"[\x00-\x1f\x7f]+", "?", str(url or ""))
    return value if len(value) <= limit else value[: limit - 1] + "…"


def apply_files_stage(result, site: Dict[str, Any], config: Dict[str, Any], egress: Any) -> None:
    """Fetch each item's file/archive URL and add selected contents in place."""
    base_url = site.get("base_url") or ""
    original = list(getattr(result, "items", []) or [])
    if not original:
        return
    output = []
    warnings: List[str] = list(getattr(result, "warnings", []) or [])
    mode = config.get("mode", "merge")
    max_chars = int(config.get("max_output_chars", 100_000))
    top_include = list(config.get("include") or ["**/*"])
    top_exclude = list(config.get("exclude") or [])
    content_spec = config.get("content")
    field_specs: Dict[str, Dict[str, Any]] = config.get("fields") or {}

    for document in original:
        fetched = _fetch_item_files(document, config, site, egress, warnings)
        if fetched is None:
            output.append(document)
            continue
        archive_result, _values, label, _limits, target = fetched
        all_files = archive_result.files
        content_files = _filter_files(all_files, top_include, top_exclude)

        if mode == "per_file":
            base_files = content_files if content_spec is not None else all_files
            if not base_files:
                warnings.append(f"{label}: No archive files matched the selection.")
                output.append(document)
                continue
            for selected in base_files:
                cloned = replace(
                    document,
                    url=f"{document.url.split('#', 1)[0]}#file={quote(selected.name, safe='')}",
                    metadata=dict(document.metadata or {}),
                )
                metadata = dict(cloned.metadata or {})
                fields = dict(metadata.get("fields") or {})
                metadata["fields"] = fields
                metadata["file"] = selected.name
                cloned.metadata = metadata
                if content_spec is not None:
                    cloned.text = _render_files(
                        [selected], content_spec, base_url, max_chars, warnings, label
                    )
                for field_name, field_spec in field_specs.items():
                    field_files = _filter_files(
                        [selected],
                        field_spec.get("include") or top_include,
                        field_spec.get("exclude") or top_exclude,
                    )
                    if not field_files:
                        continue
                    value = _render_files(
                        field_files, field_spec, base_url, max_chars, warnings, label
                    )
                    _set_document_field(cloned, field_name, value)
                output.append(cloned)
            continue

        # merge mode
        if content_spec is not None:
            document.text = _render_files(
                content_files, content_spec, base_url, max_chars, warnings, label
            )
        for field_name, field_spec in field_specs.items():
            field_files = _filter_files(
                all_files,
                field_spec.get("include") or top_include,
                field_spec.get("exclude") or top_exclude,
            )
            if not field_files:
                continue
            value = _render_files(
                field_files, field_spec, base_url, max_chars, warnings, label
            )
            _set_document_field(document, field_name, value)
        output.append(document)

    result.items = output
    result.warnings = warnings
