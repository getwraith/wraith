"""Safe extraction for common document and structured-text payloads.

Documents are processed in memory with bounded ZIP/XML reads.  Office/OpenDocument
files and EPUB are ZIP containers; PDF text extraction uses pypdf when available.
No macros, embedded objects or scripts are executed.
"""
from __future__ import annotations

import csv
import io
import json
import posixpath
import re
import zipfile
from typing import Any, Dict, List, Optional, Tuple

from defusedxml import ElementTree as SafeET

from wraith_worker.stream import reader as bytes_reader


TEXT_EXTENSIONS = {
    ".csv": "csv",
    ".tsv": "tsv",
    ".jsonl": "jsonl",
    ".ndjson": "jsonl",
    ".json": "json",
    ".xml": "xml",
}
DOCUMENT_EXTENSIONS = {
    "docx": ".docx",
    "xlsx": ".xlsx",
    "pptx": ".pptx",
    "odt": ".odt",
    "ods": ".ods",
    "epub": ".epub",
    "pdf": ".pdf",
}
_PDF_MAX_PAGES = 200
_XML_LIMIT_FLOOR = 5_000_000
_SCRIPT_NAMES = {"script", "style", "noscript"}
_BLOCK_NAMES = {"p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "blockquote", "pre", "tr", "dt", "dd"}
_DANGEROUS_DOC_MARKERS = (
    "vbaproject.bin", "activex", "embeddings/oleobject", "embeddings/oleobj",
)
_DANGEROUS_DOC_EXTENSIONS = {
    ".exe", ".dll", ".sys", ".com", ".scr", ".pif", ".cpl", ".msi", ".hta",
    ".vbs", ".vbe", ".wsf", ".wsh", ".ps1", ".bat", ".cmd", ".jar", ".apk",
    ".js", ".mjs", ".php", ".sh",
}


class DocumentError(ValueError):
    pass


class _TextCap:
    """Accumulate text up to max_chars without building unbounded strings."""

    def __init__(self, max_chars: int) -> None:
        self.max_chars = max(1, int(max_chars))
        self.used = 0
        self.truncated = False

    def take(self, value: str) -> str:
        if not value:
            return ""
        if self.used >= self.max_chars:
            self.truncated = True
            return ""
        room = self.max_chars - self.used
        if len(value) > room:
            value = value[:room]
            self.truncated = True
        self.used += len(value)
        return value

    @property
    def full(self) -> bool:
        return self.used >= self.max_chars


def _truncation_warning(cap: _TextCap) -> List[str]:
    if cap.truncated:
        return [f"Text was truncated to {cap.max_chars} characters."]
    return []


def _local(tag: Any) -> str:
    value = str(tag or "")
    if "}" in value:
        value = value.rsplit("}", 1)[-1]
    if ":" in value:
        value = value.split(":", 1)[-1]
    return value


def _attr(element: Any, name: str) -> Optional[str]:
    for key, value in (element.attrib or {}).items():
        if key == name or _local(key) == name:
            return value
    return None


def _normalize_zip_path(path: str) -> Optional[str]:
    value = str(path or "").replace("\\", "/")
    if not value or value.startswith("/") or "\x00" in value:
        return None
    parts = []
    for part in value.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            return None
        parts.append(part)
    return "/".join(parts) if parts else None


def _document_suffix(kind: str) -> str:
    return DOCUMENT_EXTENSIONS.get(kind, ".txt")


def document_filename(kind: str, filename_hint: str = "") -> str:
    hint = str(filename_hint or "").strip().replace("\\", "/").rsplit("/", 1)[-1]
    suffix = _document_suffix(kind)
    if hint in ("", "file.txt"):
        return "document" + suffix
    if hint.lower().endswith(suffix):
        return hint
    return hint + suffix


def _zip_info(data: bytes):
    try:
        archive = zipfile.ZipFile(bytes_reader(data))
        names = archive.namelist()
        return archive, names
    except Exception:
        return None, []


def detect_document_kind(data: bytes, filename_hint: str = "") -> Optional[str]:
    """Sniff supported document containers by magic/content structure."""
    if not data:
        return None
    if data.startswith(b"%PDF-"):
        return "pdf"
    if not (data.startswith(b"PK\x03\x04") or data.startswith(b"PK\x05\x06") or data.startswith(b"PK\x07\x08")):
        return None
    archive, names = _zip_info(data)
    if archive is None:
        return None
    with archive:
        lower = {name.lower() for name in names}
        if "word/document.xml" in lower or any(name.startswith("word/document") and name.endswith(".xml") for name in lower):
            return "docx"
        if "xl/workbook.xml" in lower or any(name.startswith("xl/worksheets/") and name.endswith(".xml") for name in lower):
            return "xlsx"
        if "ppt/presentation.xml" in lower or any(name.startswith("ppt/slides/slide") and name.endswith(".xml") for name in lower):
            return "pptx"
        mime = ""
        if "mimetype" in lower:
            try:
                info = archive.getinfo(next(name for name in names if name.lower() == "mimetype"))
                mime = archive.read(info).decode("ascii", "ignore").strip()
            except Exception:
                mime = ""
        if mime == "application/vnd.oasis.opendocument.text" or (
            mime.startswith("application/vnd.oasis.opendocument.") and "text" in mime
        ):
            return "odt"
        if mime == "application/vnd.oasis.opendocument.spreadsheet" or (
            mime.startswith("application/vnd.oasis.opendocument.") and "spreadsheet" in mime
        ):
            return "ods"
        if "content.xml" in lower and mime:
            if "spreadsheet" in mime:
                return "ods"
            if "text" in mime:
                return "odt"
        if "meta-inf/container.xml" in lower and any(name.endswith(".opf") for name in lower):
            return "epub"
    return None


def _read_zip_member(archive: zipfile.ZipFile, name: str, limit: int) -> bytes:
    try:
        info = archive.getinfo(name)
    except KeyError as exc:
        raise DocumentError(f"missing member {name}") from exc
    if info.file_size and info.file_size > limit:
        raise DocumentError("document member is too large")
    with archive.open(info) as handle:
        content = handle.read(limit + 1)
    if len(content) > limit:
        raise DocumentError("document member is too large")
    return content


def _suspicious_container(names: List[str]) -> Optional[str]:
    for raw in names:
        name = str(raw or "").replace("\\", "/")
        lower = name.lower()
        for marker in _DANGEROUS_DOC_MARKERS:
            if marker in lower:
                return "macro or embedded object"
        base = lower.rsplit("/", 1)[-1]
        if "." in base:
            suffix = "." + base.rsplit(".", 1)[-1]
            if suffix in _DANGEROUS_DOC_EXTENSIONS:
                return f"executable/script entry ({suffix})"
    return None


def _xml_root(content: bytes):
    try:
        return SafeET.fromstring(content)
    except Exception as exc:
        raise DocumentError("invalid or unsafe XML in document") from exc


def _collect_text(element, skip_scripts: bool = True) -> str:
    parts: List[str] = [element.text or ""]
    for child in element:
        name = _local(child.tag)
        if skip_scripts and name in _SCRIPT_NAMES:
            parts.append(child.tail or "")
            continue
        if name == "tab":
            parts.append("\t")
        elif name in ("br", "cr", "line-break"):
            parts.append("\n")
        elif name == "s":
            count = _attr(child, "c")
            try:
                parts.append(" " * max(1, min(int(count or 1), 200)))
            except ValueError:
                parts.append(" ")
        else:
            parts.append(_collect_text(child, skip_scripts=skip_scripts))
        parts.append(child.tail or "")
    return "".join(parts)


def _clean_line(value: str) -> str:
    return re.sub(r"[ \t]+", " ", re.sub(r"\s*\n\s*", "\n", value)).strip()


def _docx_text(data: bytes, limit: int, max_chars: int = 100_000) -> Tuple[str, List[str]]:
    warnings: List[str] = []
    cap = _TextCap(max_chars)
    archive, names = _zip_info(data)
    if archive is None:
        raise DocumentError("invalid DOCX container")
    with archive:
        targets = sorted(
            name for name in names
            if name == "word/document.xml"
            or re.fullmatch(r"word/(header\d*|footer\d*|footnotes|endnotes|comments)\.xml", name)
        )
        paragraphs: List[str] = []
        for name in targets:
            root = _xml_root(_read_zip_member(archive, name, limit))
            for element in root.iter():
                if _local(element.tag) != "p":
                    continue
                pieces: List[str] = []
                for child in element.iter():
                    local = _local(child.tag)
                    if local == "t":
                        pieces.append(child.text or "")
                    elif local == "tab":
                        pieces.append("\t")
                    elif local in ("br", "cr"):
                        pieces.append("\n")
                line = _clean_line("".join(pieces))
                if line:
                    piece = cap.take(line)
                    if piece:
                        paragraphs.append(piece)
                    if cap.full:
                        break
            if cap.full:
                break
        warnings.extend(_truncation_warning(cap))
        if not paragraphs and not cap.truncated:
            warnings.append("No text found in DOCX document.")
        return "\n".join(paragraphs)[:max_chars], warnings


def _xlsx_text(data: bytes, limit: int, max_chars: int = 100_000) -> Tuple[str, List[str]]:
    warnings: List[str] = []
    cap = _TextCap(max_chars)
    archive, names = _zip_info(data)
    if archive is None:
        raise DocumentError("invalid XLSX container")
    lower_map = {name.lower(): name for name in names}
    with archive:
        shared: List[str] = []
        if "xl/sharedstrings.xml" in lower_map:
            root = _xml_root(_read_zip_member(archive, lower_map["xl/sharedstrings.xml"], limit))
            for si in root.iter():
                if _local(si.tag) != "si":
                    continue
                texts = [node.text or "" for node in si.iter() if _local(node.tag) == "t"]
                shared.append("".join(texts))
        sheets: List[Tuple[str, str]] = []
        rels: Dict[str, str] = {}
        if "xl/_rels/workbook.xml.rels" in lower_map:
            try:
                rel_root = _xml_root(_read_zip_member(archive, lower_map["xl/_rels/workbook.xml.rels"], limit))
                for rel in rel_root.iter():
                    if _local(rel.tag) == "Relationship":
                        rid = _attr(rel, "Id")
                        target = _attr(rel, "Target")
                        if rid and target:
                            path = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join("xl", target))
                            rels[rid] = path
            except DocumentError:
                pass
        if "xl/workbook.xml" in lower_map:
            try:
                root = _xml_root(_read_zip_member(archive, lower_map["xl/workbook.xml"], limit))
                for sheet in root.iter():
                    if _local(sheet.tag) != "sheet":
                        continue
                    name = _attr(sheet, "name") or f"Sheet{len(sheets) + 1}"
                    rid = _attr(sheet, "id")
                    path = rels.get(rid or "")
                    if path and path.lower() in lower_map:
                        sheets.append((name, lower_map[path.lower()]))
            except DocumentError:
                pass
        if not sheets:
            worksheet_names = sorted(
                (name for name in names if re.match(r"xl/worksheets/sheet\d+\.xml$", name, re.I)),
                key=lambda value: int(re.search(r"(\d+)\.xml$", value).group(1)),
            )
            sheets = [(f"Sheet{i}", name) for i, name in enumerate(worksheet_names, start=1)]
        blocks: List[str] = []
        for sheet_name, path in sheets:
            root = _xml_root(_read_zip_member(archive, path, limit))
            rows_out: List[str] = []
            for row in root.iter():
                if _local(row.tag) != "row":
                    continue
                cells: List[str] = []
                for cell in row:
                    if _local(cell.tag) != "c":
                        continue
                    cell_type = _attr(cell, "t") or ""
                    value = ""
                    if cell_type == "inlineStr":
                        value = "".join(
                            node.text or "" for node in cell.iter() if _local(node.tag) == "t"
                        )
                    else:
                        raw_value = ""
                        for child in cell:
                            if _local(child.tag) == "v":
                                raw_value = child.text or ""
                                break
                        if cell_type == "s":
                            try:
                                value = shared[int(raw_value)]
                            except (ValueError, IndexError):
                                value = ""
                        elif cell_type == "b":
                            value = "TRUE" if raw_value.strip() == "1" else "FALSE"
                        else:
                            value = raw_value
                    cells.append(value.replace("\t", " ").replace("\n", " "))
                if any(cell != "" for cell in cells):
                    piece = cap.take("\t".join(cells))
                    if piece:
                        rows_out.append(piece)
                    if cap.full:
                        break
            if rows_out:
                block = f"==> {sheet_name} <==\n" + "\n".join(rows_out)
                piece = cap.take(block)
                if piece:
                    blocks.append(piece)
            if cap.full:
                break
        warnings.extend(_truncation_warning(cap))
        if not blocks and not cap.truncated:
            warnings.append("No text found in XLSX workbook.")
        return "\n\n".join(blocks)[:max_chars], warnings


def _pptx_text(data: bytes, limit: int, max_chars: int = 100_000) -> Tuple[str, List[str]]:
    warnings: List[str] = []
    cap = _TextCap(max_chars)
    archive, names = _zip_info(data)
    if archive is None:
        raise DocumentError("invalid PPTX container")
    with archive:
        slides = sorted(
            (name for name in names if re.match(r"ppt/slides/slide\d+\.xml$", name, re.I)),
            key=lambda value: int(re.search(r"(\d+)\.xml$", value).group(1)),
        )
        blocks: List[str] = []
        for index, path in enumerate(slides, start=1):
            root = _xml_root(_read_zip_member(archive, path, limit))
            lines: List[str] = []
            for paragraph in root.iter():
                if _local(paragraph.tag) != "p":
                    continue
                text = "".join(node.text or "" for node in paragraph.iter() if _local(node.tag) == "t")
                text = _clean_line(text)
                if text:
                    lines.append(text)
            if not lines:
                for node in root.iter():
                    if _local(node.tag) == "t" and node.text:
                        lines.append(_clean_line(node.text))
            block = f"==> Slide {index} <==\n" + "\n".join(lines)
            piece = cap.take(block)
            if piece:
                blocks.append(piece)
            if cap.full:
                break
        warnings.extend(_truncation_warning(cap))
        if not blocks and not cap.truncated:
            warnings.append("No slides found in PPTX presentation.")
        return "\n\n".join(blocks)[:max_chars], warnings


def _odf_text(data: bytes, kind: str, limit: int, max_chars: int = 100_000) -> Tuple[str, List[str]]:
    warnings: List[str] = []
    cap = _TextCap(max_chars)
    archive, names = _zip_info(data)
    if archive is None:
        raise DocumentError("invalid OpenDocument container")
    lower_map = {name.lower(): name for name in names}
    if "content.xml" not in lower_map:
        raise DocumentError("OpenDocument content.xml is missing")
    with archive:
        root = _xml_root(_read_zip_member(archive, lower_map["content.xml"], limit))
        if kind == "ods":
            blocks = []
            for table in root.iter():
                if _local(table.tag) != "table":
                    continue
                table_name = _attr(table, "name") or f"Table{len(blocks) + 1}"
                rows_out = []
                for row in table.iter():
                    if _local(row.tag) not in ("table-row", "row"):
                        continue
                    cells: List[str] = []
                    for cell in row:
                        if _local(cell.tag) not in ("table-cell", "covered-table-cell", "cell"):
                            continue
                        repeat = _attr(cell, "number-columns-repeated")
                        try:
                            repeats = max(1, min(int(repeat or 1), 100))
                        except ValueError:
                            repeats = 1
                        value = ""
                        for attr_name in ("string-value", "value", "date-value", "boolean-value"):
                            candidate = _attr(cell, attr_name)
                            if candidate:
                                value = candidate
                                break
                        if not value:
                            value = _collect_text(cell, skip_scripts=False)
                        value = _clean_line(value).replace("\t", " ").replace("\n", " ")
                        cells.extend([value] * repeats)
                    while cells and cells[-1] == "":
                        cells.pop()
                    if cells:
                        piece = cap.take("\t".join(cells))
                        if piece:
                            rows_out.append(piece)
                        if cap.full:
                            break
                if rows_out:
                    block = f"==> {table_name} <==\n" + "\n".join(rows_out)
                    piece = cap.take(block)
                    if piece:
                        blocks.append(piece)
                if cap.full:
                    break
            warnings.extend(_truncation_warning(cap))
            if not blocks and not cap.truncated:
                warnings.append("No text found in ODS spreadsheet.")
            return "\n\n".join(blocks)[:max_chars], warnings
        lines: List[str] = []
        for element in root.iter():
            if _local(element.tag) in ("p", "h"):
                text = _clean_line(_collect_text(element, skip_scripts=False))
                if text:
                    piece = cap.take(text)
                    if piece:
                        lines.append(piece)
                    if cap.full:
                        break
        warnings.extend(_truncation_warning(cap))
        if not lines and not cap.truncated:
            warnings.append("No text found in ODT document.")
        return "\n".join(lines)[:max_chars], warnings


def _epub_text(data: bytes, limit: int, max_chars: int = 100_000) -> Tuple[str, List[str]]:
    warnings: List[str] = []
    cap = _TextCap(max_chars)
    archive, names = _zip_info(data)
    if archive is None:
        raise DocumentError("invalid EPUB container")
    lower_map = {name.lower(): name for name in names}
    with archive:
        if "meta-inf/container.xml" not in lower_map:
            raise DocumentError("EPUB container.xml is missing")
        container = _xml_root(_read_zip_member(archive, lower_map["meta-inf/container.xml"], limit))
        opf_path = ""
        for node in container.iter():
            if _local(node.tag) == "rootfile":
                opf_path = _attr(node, "full-path") or ""
                if opf_path:
                    break
        if not opf_path:
            opf_path = next((name for name in names if name.lower().endswith(".opf")), "")
        opf_path = _normalize_zip_path(opf_path) or ""
        if not opf_path or opf_path.lower() not in lower_map:
            raise DocumentError("EPUB package document is missing")
        opf_root = _xml_root(_read_zip_member(archive, lower_map[opf_path.lower()], limit))
        base_dir = posixpath.dirname(opf_path)
        manifest: Dict[str, str] = {}
        for item in opf_root.iter():
            if _local(item.tag) != "item":
                continue
            item_id = _attr(item, "id")
            href = _attr(item, "href")
            if item_id and href:
                manifest[item_id] = href
        ordered: List[str] = []
        for itemref in opf_root.iter():
            if _local(itemref.tag) != "itemref":
                continue
            idref = _attr(itemref, "idref")
            if idref and idref in manifest:
                ordered.append(manifest[idref])
        if not ordered:
            ordered = [
                href for item in opf_root.iter()
                if _local(item.tag) == "item"
                for href in [_attr(item, "href") or ""]
                if href and (_attr(item, "media-type") or "").lower() in ("application/xhtml+xml", "text/html")
            ]
        blocks: List[str] = []
        for href in ordered:
            candidate = posixpath.normpath(posixpath.join(base_dir, href)) if base_dir else posixpath.normpath(href)
            normalized = _normalize_zip_path(candidate)
            if not normalized or normalized.lower() not in lower_map:
                continue
            try:
                root = _xml_root(_read_zip_member(archive, lower_map[normalized.lower()], limit))
            except DocumentError:
                warnings.append(f"Skipped unreadable EPUB content: {normalized}")
                continue
            body = next((el for el in root.iter() if _local(el.tag) == "body"), root)
            lines = _epub_lines(body)
            if lines:
                piece = cap.take("\n".join(lines))
                if piece:
                    blocks.append(piece)
            if cap.full:
                break
        warnings.extend(_truncation_warning(cap))
        if not blocks and not cap.truncated:
            warnings.append("No text found in EPUB.")
        return "\n\n".join(blocks)[:max_chars], warnings


def _epub_lines(element) -> List[str]:
    lines: List[str] = []
    for child in element:
        name = _local(child.tag)
        if name in _SCRIPT_NAMES:
            continue
        if name in _BLOCK_NAMES:
            text = _clean_line(_collect_text(child, skip_scripts=True))
            if text:
                lines.append(text)
        else:
            lines.extend(_epub_lines(child))
    return lines


def _pdf_text(data: bytes, filename: str, scan: bool, limit: int) -> Tuple[Optional[str], List[str]]:
    from wraith_worker.scanning import scan_bytes

    warnings: List[str] = []
    if scan:
        threat = scan_bytes(data, filename)
        if threat:
            warnings.append(f"Skipped suspicious file: {filename} ({threat})")
            return None, warnings
    try:
        from pypdf import PdfReader

        reader = PdfReader(bytes_reader(data), strict=False)
        if getattr(reader, "is_encrypted", False):
            warnings.append("Skipped encrypted PDF.")
            return None, warnings
        pages = []
        total_pages = len(reader.pages)
        if total_pages > _PDF_MAX_PAGES:
            warnings.append(f"PDF page limit reached; read the first {_PDF_MAX_PAGES} pages.")
        for page in list(reader.pages)[:_PDF_MAX_PAGES]:
            try:
                pages.append(page.extract_text() or "")
            except Exception:
                continue
        text = "\n".join(part.strip() for part in pages if part and part.strip())
    except ImportError:
        warnings.append("PDF extraction support is not installed.")
        return None, warnings
    except Exception:
        warnings.append("Could not extract text from PDF.")
        return None, warnings
    text = _clean_line(text)
    if not text:
        warnings.append("No text found in PDF.")
        return None, warnings
    limit = max(limit, _XML_LIMIT_FLOOR)
    # Output truncation is enforced by the files stage/archive caller too, but
    # cap here as well so a crafted PDF cannot produce unbounded memory.
    max_chars = max(1, min(limit, 2_000_000))
    if len(text) > max_chars:
        text = text[:max_chars]
        warnings.append(f"PDF text was truncated to {max_chars} characters.")
    return text, warnings


def extract_document(
    data: bytes,
    kind: str,
    filename: str,
    limits: Any,
) -> Tuple[Optional[str], List[str]]:
    """Extract readable text from a supported document format."""
    xml_limit = max(int(getattr(limits, "max_file_bytes", 2_000_000)), min(int(getattr(limits, "max_total_bytes", 20_000_000)), _XML_LIMIT_FLOOR))
    if kind == "pdf":
        return _pdf_text(data, filename, bool(getattr(limits, "scan", True)), int(getattr(limits, "max_output_chars", 100_000)))
    archive, names = _zip_info(data)
    if archive is None:
        return None, ["Malformed document container."]
    with archive:
        if bool(getattr(limits, "scan", True)):
            suspicious = _suspicious_container(names)
            if suspicious:
                return None, [f"Skipped suspicious document: {suspicious}."]
    max_chars = max(1, int(getattr(limits, "max_output_chars", 100_000)))
    try:
        if kind == "docx":
            return _docx_text(data, xml_limit, max_chars)
        if kind == "xlsx":
            return _xlsx_text(data, xml_limit, max_chars)
        if kind == "pptx":
            return _pptx_text(data, xml_limit, max_chars)
        if kind in ("odt", "ods"):
            return _odf_text(data, kind, xml_limit, max_chars)
        if kind == "epub":
            return _epub_text(data, xml_limit, max_chars)
    except DocumentError as exc:
        return None, [f"Could not read {kind.upper()} document: {exc}."]
    except Exception:
        return None, [f"Could not read {kind.upper()} document."]
    return None, [f"Unsupported document format: {kind}."]


def classify_text(
    name: str, text: str, validate_limit: int = 1_000_000
) -> Tuple[str, Optional[str]]:
    """Classify structured text formats and validate JSON/XML safely.

    Deep validation is skipped for huge payloads to avoid building large parse
    trees; format selection still uses the filename/content shape.
    """
    lower = str(name or "").lower()
    suffix = "." + lower.rsplit(".", 1)[-1] if "." in lower.rsplit("/", 1)[-1] else ""
    expected = TEXT_EXTENSIONS.get(suffix)
    deep_ok = len(text) <= validate_limit
    if expected == "xml":
        if deep_ok:
            try:
                SafeET.fromstring(text)
            except Exception:
                return "xml", "Invalid or unsafe XML."
        return "xml", None
    if expected == "json":
        if deep_ok:
            try:
                json.loads(text)
            except Exception:
                return "json", "Invalid JSON."
        return "json", None
    if expected == "jsonl":
        if deep_ok:
            for line in io.StringIO(text):
                if not line.strip():
                    continue
                try:
                    json.loads(line)
                except Exception:
                    return "jsonl", "Invalid JSON Lines."
        return "jsonl", None
    if expected in ("csv", "tsv"):
        try:
            sample = io.StringIO(text[: validate_limit])
            for index, _row in enumerate(csv.reader(sample, delimiter="," if expected == "csv" else "\t")):
                if index >= 100:
                    break
        except csv.Error:
            return expected, f"Invalid {expected.upper()} file."
        return expected, None
    if expected:
        return expected, None
    stripped = text.lstrip("\ufeff \t\r\n")
    if stripped.startswith("<"):
        try:
            SafeET.fromstring(text)
            return "xml", None
        except Exception:
            return "text", None
    if stripped.startswith(("{", "[", "\"")):
        try:
            json.loads(text)
            return "json", None
        except Exception:
            pass
    lines = [line for line in text.splitlines() if line.strip()]
    if len(lines) > 1:
        try:
            if all(isinstance(json.loads(line), dict) for line in lines):
                return "jsonl", None
        except Exception:
            pass
    return "text", None


def is_supported_zip_document(data: bytes) -> bool:
    return detect_document_kind(data) is not None
