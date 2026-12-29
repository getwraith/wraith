"""Safe in-memory archive, document and text-file handling for the files stage.

Archives are untrusted input.  This module sniffs formats from magic bytes or
container structure, never extracts to disk, rejects traversal/absolute paths
and special entries, and enforces hard limits on compressed size, uncompressed
size, member count, selected file count and extracted output.
"""
from __future__ import annotations

import bz2
import gzip
import io
import lzma
import re
import stat
import tarfile
import zipfile
from dataclasses import dataclass, field
from typing import List, Optional, Sequence

from wraith_worker.documents import (
    classify_text,
    detect_document_kind,
    document_filename,
    extract_document,
)
from wraith_worker.scanning import EICAR_SIGNATURE, scan_bytes, scan_filename
from wraith_worker.stream import reader


class ArchiveError(ValueError):
    """An archive/file could not be handled safely."""


@dataclass
class ArchiveLimits:
    max_archive_bytes: int = 20_000_000
    max_file_bytes: int = 2_000_000
    max_total_bytes: int = 20_000_000
    max_members: int = 500
    max_files: int = 25
    max_output_chars: int = 100_000
    scan: bool = True


@dataclass
class ArchiveFile:
    name: str
    data: bytes
    kind: str = "text"


@dataclass
class ArchiveResult:
    kind: str = "unknown"
    files: List[ArchiveFile] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)


_GZIP_MAGIC = b"\x1f\x8b"
_BZIP2_MAGIC = b"BZh"
_XZ_MAGIC = b"\xfd7zXZ\x00"
_ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"
_7Z_MAGIC = b"7z\xbc\xaf\x27\x1c"
_ZIP_MAGICS = (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")


def _display(value: str, limit: int = 120) -> str:
    cleaned = re.sub(r"[\x00-\x1f\x7f]+", "?", str(value or ""))
    return cleaned if len(cleaned) <= limit else cleaned[: limit - 1] + "…"


def _normalize_member_path(raw: str) -> Optional[str]:
    """Return a stable relative POSIX path, or None when unsafe/empty."""
    name = str(raw or "").replace("\\", "/")
    if not name or "\x00" in name:
        return None
    if name.startswith("/") or re.match(r"^[A-Za-z]:", name):
        return None
    parts = []
    for part in name.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            return None
        parts.append(part)
    if not parts:
        return None
    return "/".join(parts)


def _glob_regex(pattern: str) -> re.Pattern:
    out = []
    i = 0
    length = len(pattern)
    while i < length:
        char = pattern[i]
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
            continue
        if pattern.startswith("**", i):
            out.append(".*")
            i += 2
            continue
        if char == "*":
            out.append("[^/]*")
        elif char == "?":
            out.append("[^/]")
        elif char == "[":
            end = pattern.find("]", i + 1)
            if end == -1:
                out.append(r"\[")
            else:
                body = pattern[i + 1 : end]
                if body.startswith("!"):
                    body = "^" + body[1:]
                out.append("[" + body + "]")
                i = end
        else:
            out.append(re.escape(char))
        i += 1
    return re.compile("^" + "".join(out) + "$")


def matches_glob(path: str, pattern: str) -> bool:
    pat = str(pattern or "")
    if not pat:
        return False
    regex = _glob_regex(pat)
    if "/" not in pat:
        return bool(regex.match(path) or regex.match(path.rsplit("/", 1)[-1]))
    return bool(regex.match(path))


def _selected_path(path: str, include: Sequence[str], exclude: Sequence[str]) -> bool:
    if include and not any(matches_glob(path, pattern) for pattern in include):
        return False
    if any(matches_glob(path, pattern) for pattern in exclude):
        return False
    return True


def _sniff(data: bytes) -> str:
    if data.startswith(_GZIP_MAGIC):
        return "gzip"
    if data.startswith(_BZIP2_MAGIC):
        return "bzip2"
    if data.startswith(_XZ_MAGIC):
        return "xz"
    if data.startswith(_ZSTD_MAGIC):
        return "zstd"
    if data.startswith(_7Z_MAGIC):
        return "7z"
    if len(data) >= 13 and data[:1] == b"\x5d" and b"\x00" in data[:13]:
        return "lzma"
    if data[:4] in _ZIP_MAGICS:
        return "zip"
    if len(data) >= 265 and data[257:262] == b"ustar":
        return "tar"
    try:
        with tarfile.open(fileobj=reader(data), mode="r:"):
            return "tar"
    except Exception:
        pass
    return "unknown"


def _gzip_original_name(data: bytes) -> Optional[str]:
    """Read the optional gzip FNAME header field without decompressing."""
    if len(data) < 10 or data[:2] != _GZIP_MAGIC or data[2] != 8:
        return None
    flags = data[3]
    pos = 10
    if flags & 0x04:  # FEXTRA
        if len(data) < pos + 2:
            return None
        extra_len = int.from_bytes(data[pos : pos + 2], "little")
        pos += 2 + extra_len
    if flags & 0x08:  # FNAME
        end = data.find(b"\x00", pos)
        if end == -1:
            return None
        try:
            return data[pos:end].decode("latin-1")
        except UnicodeDecodeError:
            return None
    return None


def _read_bounded(handle, limit: int, message: str) -> bytes:
    out = bytearray()
    while True:
        chunk = handle.read(64 * 1024)
        if not chunk:
            break
        out.extend(chunk)
        if len(out) > limit:
            raise ArchiveError(message)
    return bytes(out)


def _gunzip_bounded(data: bytes, limit: int) -> bytes:
    try:
        with gzip.GzipFile(fileobj=reader(data)) as handle:
            return _read_bounded(handle, limit, "Archive exceeds the maximum uncompressed size.")
    except ArchiveError:
        raise
    except Exception as exc:
        raise ArchiveError("Malformed gzip data.") from exc


def _bunzip2_bounded(data: bytes, limit: int) -> bytes:
    try:
        with bz2.BZ2File(reader(data), "rb") as handle:
            return _read_bounded(handle, limit, "Archive exceeds the maximum uncompressed size.")
    except ArchiveError:
        raise
    except Exception as exc:
        raise ArchiveError("Malformed bzip2 data.") from exc


def _unxz_bounded(data: bytes, limit: int, alone: bool = False) -> bytes:
    try:
        if alone:
            with lzma.LZMAFile(reader(data), "rb", format=lzma.FORMAT_ALONE) as handle:
                return _read_bounded(handle, limit, "Archive exceeds the maximum uncompressed size.")
        with lzma.LZMAFile(reader(data), "rb") as handle:
            return _read_bounded(handle, limit, "Archive exceeds the maximum uncompressed size.")
    except ArchiveError:
        raise
    except Exception as exc:
        raise ArchiveError("Malformed lzma data.") from exc


def _unzstd_bounded(data: bytes, limit: int) -> bytes:
    try:
        import zstandard
    except ImportError as exc:
        raise ArchiveError("zstd support is not installed.") from exc
    try:
        decompressor = zstandard.ZstdDecompressor()
        with decompressor.stream_reader(reader(data)) as handle:
            return _read_bounded(handle, limit, "Archive exceeds the maximum uncompressed size.")
    except ArchiveError:
        raise
    except Exception as exc:
        raise ArchiveError("Malformed zstd data.") from exc


def _prepare_content(
    name: str,
    content: bytes,
    limits: ArchiveLimits,
    warnings: List[str],
    *,
    allow_binary: bool = True,
    check_size: bool = True,
) -> Optional[ArchiveFile]:
    display = _display(name)
    if check_size and len(content) > limits.max_file_bytes:
        warnings.append(f"Skipped oversized file: {display}")
        return None
    doc_kind = detect_document_kind(content, name)
    if doc_kind:
        text, doc_warnings = extract_document(content, doc_kind, display, limits)
        for warning in doc_warnings:
            if warning.startswith("Skipped suspicious file:"):
                warnings.append(warning)
            else:
                warnings.append(f"{display}: {warning}")
        if text is None:
            return None
        content = text.encode("utf-8")
        kind = doc_kind
        if limits.scan:
            threat = scan_bytes(content, "")
            if threat:
                warnings.append(f"Skipped suspicious file: {display} ({threat})")
                return None
        return ArchiveFile(name=name, data=content, kind=kind)

    if limits.scan:
        threat = scan_bytes(content, name)
        if threat:
            warnings.append(f"Skipped suspicious file: {display} ({threat})")
            return None
    if b"\x00" in content:
        if allow_binary:
            return ArchiveFile(name=name, data=content, kind="binary")
        raise ArchiveError("File is not a supported archive or UTF-8 text file.")
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        if allow_binary:
            return ArchiveFile(name=name, data=content, kind="binary")
        raise ArchiveError("File is not a supported archive or UTF-8 text file.") from exc
    kind, warning = classify_text(name, text)
    if warning:
        warnings.append(f"Skipped invalid {kind.upper()} file: {display} ({warning})")
        return None
    return ArchiveFile(name=name, data=content, kind=kind)


def _plain_text_result(
    data: bytes,
    filename: str,
    limits: ArchiveLimits,
    result: ArchiveResult,
    warnings: List[str],
) -> None:
    if len(data) > limits.max_file_bytes:
        warnings.append(f"Skipped oversized file: {_display(filename)}")
        return
    prepared = _prepare_content(
        filename, data, limits, warnings, allow_binary=False, check_size=False
    )
    if prepared is not None:
        result.files.append(prepared)


def _read_selected_zip(
    data: bytes,
    include: Sequence[str],
    exclude: Sequence[str],
    limits: ArchiveLimits,
    result: ArchiveResult,
) -> None:
    try:
        archive = zipfile.ZipFile(reader(data))
        infos = archive.infolist()
    except Exception:
        result.warnings.append("Malformed zip archive.")
        return
    with archive:
        if len(infos) > limits.max_members:
            result.warnings.append("Archive has too many members.")
            return
        total = 0
        candidates = []
        for info in infos:
            if info.is_dir():
                continue
            mode = (info.external_attr >> 16) & 0o170000
            if mode and mode != stat.S_IFREG:
                continue
            normalized = _normalize_member_path(info.filename)
            if normalized is None:
                result.warnings.append(
                    f"Skipped unsafe archive path: {_display(info.filename)}"
                )
                continue
            total += max(0, int(info.file_size or 0))
            if total > limits.max_total_bytes:
                result.warnings.append("Archive exceeds the maximum uncompressed size.")
                return
            if limits.scan:
                name_threat = scan_filename(normalized)
                if name_threat:
                    result.warnings.append(
                        f"Skipped suspicious archive member: {_display(normalized)} ({name_threat})"
                    )
                    continue
            if info.flag_bits & 0x1:
                if _selected_path(normalized, include, exclude):
                    result.warnings.append(f"Skipped encrypted file: {_display(normalized)}")
                continue
            if _selected_path(normalized, include, exclude):
                candidates.append((normalized, info))
        candidates.sort(key=lambda pair: pair[0])
        if not candidates:
            result.warnings.append("No archive files matched the selection.")
            return
        if len(candidates) > limits.max_files:
            result.warnings.append(
                f"Selected file limit reached; kept the first {limits.max_files} file(s)."
            )
            candidates = candidates[: limits.max_files]
        read_total = 0
        for name, info in candidates:
            if int(info.file_size or 0) > limits.max_file_bytes:
                result.warnings.append(f"Skipped oversized file: {_display(name)}")
                continue
            try:
                with archive.open(info) as member:
                    content = member.read(limits.max_file_bytes + 1)
            except Exception as exc:
                if "encrypt" in str(exc).lower() or "password" in str(exc).lower():
                    result.warnings.append(f"Skipped encrypted file: {_display(name)}")
                else:
                    result.warnings.append(f"Could not read archive member: {_display(name)}")
                continue
            if len(content) > limits.max_file_bytes:
                result.warnings.append(f"Skipped oversized file: {_display(name)}")
                continue
            read_total += len(content)
            if read_total > limits.max_total_bytes:
                result.warnings.append("Archive exceeds the maximum uncompressed size.")
                return
            prepared = _prepare_content(name, content, limits, result.warnings)
            if prepared is not None:
                result.files.append(prepared)


def _read_selected_tar(
    data: bytes,
    include: Sequence[str],
    exclude: Sequence[str],
    limits: ArchiveLimits,
    result: ArchiveResult,
    mode: str = "r:",
) -> None:
    try:
        archive = tarfile.open(fileobj=reader(data), mode=mode)
    except Exception:
        result.warnings.append("Malformed tar archive.")
        return
    with archive:
        count = 0
        total = 0
        candidates = []
        for member in archive:
            count += 1
            if count > limits.max_members:
                result.warnings.append("Archive has too many members.")
                return
            if not member.isfile():
                continue
            normalized = _normalize_member_path(member.name)
            if normalized is None:
                result.warnings.append(f"Skipped unsafe archive path: {_display(member.name)}")
                continue
            projected = max(0, int(member.size or 0))
            total += projected
            if total > limits.max_total_bytes:
                result.warnings.append("Archive exceeds the maximum uncompressed size.")
                return
            if limits.scan:
                name_threat = scan_filename(normalized)
                if name_threat:
                    result.warnings.append(
                        f"Skipped suspicious archive member: {_display(normalized)} ({name_threat})"
                    )
                    continue
            if _selected_path(normalized, include, exclude):
                candidates.append((normalized, member))
        candidates.sort(key=lambda pair: pair[0])
        if not candidates:
            result.warnings.append("No archive files matched the selection.")
            return
        if len(candidates) > limits.max_files:
            result.warnings.append(
                f"Selected file limit reached; kept the first {limits.max_files} file(s)."
            )
            candidates = candidates[: limits.max_files]
        read_total = 0
        for name, member in candidates:
            if int(member.size or 0) > limits.max_file_bytes:
                result.warnings.append(f"Skipped oversized file: {_display(name)}")
                continue
            try:
                extracted = archive.extractfile(member)
                if extracted is None:
                    continue
                content = extracted.read(limits.max_file_bytes + 1)
            except Exception:
                result.warnings.append(f"Could not read archive member: {_display(name)}")
                continue
            if len(content) > limits.max_file_bytes:
                result.warnings.append(f"Skipped oversized file: {_display(name)}")
                continue
            read_total += len(content)
            if read_total > limits.max_total_bytes:
                result.warnings.append("Archive exceeds the maximum uncompressed size.")
                return
            prepared = _prepare_content(name, content, limits, result.warnings)
            if prepared is not None:
                result.files.append(prepared)


def _read_selected_tar_stream(
    stream,
    include: Sequence[str],
    exclude: Sequence[str],
    limits: ArchiveLimits,
    result: ArchiveResult,
) -> None:
    """Single-pass tar reader for non-seekable streams such as zstd."""
    try:
        archive = tarfile.open(fileobj=stream, mode="r|")
    except Exception:
        result.warnings.append("Malformed tar archive.")
        return
    selected = []
    count = 0
    total = 0
    with archive:
        try:
            for member in archive:
                count += 1
                if count > limits.max_members:
                    result.warnings.append("Archive has too many members.")
                    return
                if not member.isfile():
                    continue
                normalized = _normalize_member_path(member.name)
                if normalized is None:
                    result.warnings.append(
                        f"Skipped unsafe archive path: {_display(member.name)}"
                    )
                    continue
                projected = max(0, int(member.size or 0))
                total += projected
                if total > limits.max_total_bytes:
                    result.warnings.append("Archive exceeds the maximum uncompressed size.")
                    return
                if limits.scan:
                    name_threat = scan_filename(normalized)
                    if name_threat:
                        result.warnings.append(
                            f"Skipped suspicious archive member: {_display(normalized)} ({name_threat})"
                        )
                        continue
                if not _selected_path(normalized, include, exclude):
                    continue
                if projected > limits.max_file_bytes:
                    result.warnings.append(f"Skipped oversized file: {_display(normalized)}")
                    continue
                try:
                    extracted = archive.extractfile(member)
                    if extracted is None:
                        continue
                    content = extracted.read(limits.max_file_bytes + 1)
                except Exception:
                    result.warnings.append(
                        f"Could not read archive member: {_display(normalized)}"
                    )
                    continue
                if len(content) > limits.max_file_bytes:
                    result.warnings.append(f"Skipped oversized file: {_display(normalized)}")
                    continue
                selected.append((normalized, content))
        except Exception:
            result.warnings.append("Malformed tar archive.")
            return
    selected.sort(key=lambda pair: pair[0])
    if not selected:
        result.warnings.append("No archive files matched the selection.")
        return
    if len(selected) > limits.max_files:
        result.warnings.append(
            f"Selected file limit reached; kept the first {limits.max_files} file(s)."
        )
        selected = selected[: limits.max_files]
    read_total = 0
    for name, content in selected:
        read_total += len(content)
        if read_total > limits.max_total_bytes:
            result.warnings.append("Archive exceeds the maximum uncompressed size.")
            return
        prepared = _prepare_content(name, content, limits, result.warnings)
        if prepared is not None:
            result.files.append(prepared)


def _read_selected_7z(
    data: bytes,
    include: Sequence[str],
    exclude: Sequence[str],
    limits: ArchiveLimits,
    result: ArchiveResult,
) -> None:
    try:
        import py7zr
        from py7zr.io import BytesIOFactory
    except ImportError:
        result.warnings.append("7z support is not installed.")
        return
    try:
        archive = py7zr.SevenZipFile(reader(data), mode="r")
    except Exception:
        result.warnings.append("Malformed 7z archive.")
        return
    with archive:
        try:
            if archive.needs_password():
                result.warnings.append("Skipped encrypted 7z archive.")
                return
            infos = archive.list()
        except Exception:
            result.warnings.append("Malformed 7z archive.")
            return
        if len(infos) > limits.max_members:
            result.warnings.append("Archive has too many members.")
            return
        total = 0
        candidates = []
        for info in infos:
            if getattr(info, "is_directory", False) or not getattr(info, "is_file", True):
                continue
            if getattr(info, "is_symlink", False):
                continue
            normalized = _normalize_member_path(info.filename)
            if normalized is None:
                result.warnings.append(
                    f"Skipped unsafe archive path: {_display(info.filename)}"
                )
                continue
            total += max(0, int(info.uncompressed or 0))
            if total > limits.max_total_bytes:
                result.warnings.append("Archive exceeds the maximum uncompressed size.")
                return
            if limits.scan:
                name_threat = scan_filename(normalized)
                if name_threat:
                    result.warnings.append(
                        f"Skipped suspicious archive member: {_display(normalized)} ({name_threat})"
                    )
                    continue
            if _selected_path(normalized, include, exclude):
                candidates.append((normalized, info.filename, info))
        candidates.sort(key=lambda item: item[0])
        if not candidates:
            result.warnings.append("No archive files matched the selection.")
            return
        if len(candidates) > limits.max_files:
            result.warnings.append(
                f"Selected file limit reached; kept the first {limits.max_files} file(s)."
            )
            candidates = candidates[: limits.max_files]
        selected_infos = []
        for normalized, raw_name, info in candidates:
            if int(info.uncompressed or 0) > limits.max_file_bytes:
                result.warnings.append(f"Skipped oversized file: {_display(normalized)}")
                continue
            selected_infos.append((normalized, raw_name, info))
        if not selected_infos:
            return
        factory = BytesIOFactory(max(1, limits.max_file_bytes))
        try:
            archive.extract(
                targets=[raw_name for _, raw_name, _ in selected_infos],
                factory=factory,
            )
        except Exception as exc:
            if "password" in str(exc).lower() or "encrypt" in str(exc).lower():
                result.warnings.append("Skipped encrypted 7z archive.")
            else:
                result.warnings.append("Could not read 7z archive.")
            return
        read_total = 0
        for normalized, raw_name, info in selected_infos:
            try:
                product = factory.get(raw_name)
                product.seek(0)
                content = product.read()
            except Exception:
                result.warnings.append(f"Could not read archive member: {_display(normalized)}")
                continue
            if len(content) > limits.max_file_bytes:
                result.warnings.append(f"Skipped oversized file: {_display(normalized)}")
                continue
            read_total += len(content)
            if read_total > limits.max_total_bytes:
                result.warnings.append("Archive exceeds the maximum uncompressed size.")
                return
            prepared = _prepare_content(normalized, content, limits, result.warnings)
            if prepared is not None:
                result.files.append(prepared)


def _compressed_filename(filename_hint: str, suffix: str) -> str:
    hint = str(filename_hint or "file.txt")
    if hint.lower().endswith(suffix):
        return hint[: -len(suffix)] or "file.txt"
    return hint


def _read_single_compressed(
    data: bytes,
    filename_hint: str,
    include: Sequence[str],
    exclude: Sequence[str],
    limits: ArchiveLimits,
    result: ArchiveResult,
    warnings: List[str],
    *,
    suffix: str,
    unpack,
) -> None:
    hint = _compressed_filename(filename_hint, suffix)
    normalized = _normalize_member_path(hint) or "file.txt"
    if not _selected_path(normalized, include, exclude):
        warnings.append("No archive files matched the selection.")
        return
    limit = min(limits.max_file_bytes, limits.max_total_bytes)
    try:
        unpacked = unpack(data, limit)
    except ArchiveError as exc:
        if limits.max_file_bytes <= limits.max_total_bytes:
            warnings.append(f"Skipped oversized file: {_display(normalized)}")
        else:
            warnings.append(str(exc))
        return
    if _sniff(unpacked) == "tar":
        _read_selected_tar(unpacked, ("**/*",), (), limits, result)
        return
    try:
        _plain_text_result(unpacked, normalized, limits, result, warnings)
    except ArchiveError as exc:
        warnings.append(str(exc))


def read_archive(
    data: bytes,
    *,
    include: Sequence[str] = ("**/*",),
    exclude: Sequence[str] = (),
    limits: Optional[ArchiveLimits] = None,
    filename_hint: str = "file.txt",
) -> ArchiveResult:
    """Read an archive, document or text response in memory with strict limits."""
    limits = limits or ArchiveLimits()
    include = list(include) if include else ["**/*"]
    exclude = list(exclude or ())
    result = ArchiveResult()
    warnings: List[str] = []
    result.warnings = warnings

    if len(data) > limits.max_archive_bytes:
        warnings.append("Archive exceeds the maximum compressed size.")
        return result
    if limits.scan and EICAR_SIGNATURE in data and detect_document_kind(data, filename_hint) is None:
        warnings.append("Archive contains an EICAR test signature.")
        return result
    doc_kind = detect_document_kind(data, filename_hint)
    if doc_kind:
        result.kind = doc_kind
        filename = document_filename(doc_kind, filename_hint)
        prepared = _prepare_content(
            filename, data, limits, warnings, allow_binary=False, check_size=False
        )
        if prepared is not None:
            result.files.append(prepared)
        return result

    kind = _sniff(data)
    if kind == "gzip":
        hint = _gzip_original_name(data) or str(filename_hint or "file.txt")
        if hint.lower().endswith(".gz"):
            hint = hint[:-3] or "file.txt"
        normalized = _normalize_member_path(hint) or "file.txt"
        try:
            with gzip.GzipFile(fileobj=reader(data)) as probe:
                head = probe.read(512)
        except Exception:
            warnings.append("Malformed gzip data.")
            return result
        is_tar = len(head) >= 265 and head[257:262] == b"ustar"
        if not is_tar:
            try:
                with tarfile.open(fileobj=reader(data), mode="r:gz") as probe_tar:
                    probe_tar.next()
                is_tar = True
            except Exception:
                is_tar = False
        if is_tar:
            result.kind = "tar.gz"
            _read_selected_tar(data, include, exclude, limits, result, mode="r:gz")
            return result
        result.kind = "gzip"
        if not _selected_path(normalized, include, exclude):
            warnings.append("No archive files matched the selection.")
            return result
        _read_single_compressed(
            data, filename_hint, include, exclude, limits, result, warnings,
            suffix=".gz", unpack=_gunzip_bounded,
        )
        return result
    if kind == "bzip2":
        try:
            with bz2.BZ2File(reader(data), "rb") as probe:
                head = probe.read(512)
        except Exception:
            warnings.append("Malformed bzip2 data.")
            return result
        hint = _compressed_filename(str(filename_hint or "file.txt"), ".bz2")
        normalized = _normalize_member_path(hint) or "file.txt"
        is_tar = len(head) >= 265 and head[257:262] == b"ustar"
        if not is_tar:
            try:
                with tarfile.open(fileobj=reader(data), mode="r:bz2") as probe_tar:
                    probe_tar.next()
                is_tar = True
            except Exception:
                is_tar = False
        if is_tar:
            result.kind = "tar.bz2"
            _read_selected_tar(data, include, exclude, limits, result, mode="r:bz2")
            return result
        result.kind = "bzip2"
        if not _selected_path(normalized, include, exclude):
            warnings.append("No archive files matched the selection.")
            return result
        _read_single_compressed(
            data, filename_hint, include, exclude, limits, result, warnings,
            suffix=".bz2", unpack=_bunzip2_bounded,
        )
        return result
    if kind in ("xz", "lzma"):
        alone = kind == "lzma"
        try:
            if alone:
                with lzma.LZMAFile(reader(data), "rb", format=lzma.FORMAT_ALONE) as probe:
                    head = probe.read(512)
            else:
                with lzma.LZMAFile(reader(data), "rb") as probe:
                    head = probe.read(512)
        except Exception:
            warnings.append("Malformed lzma data.")
            return result
        suffix = ".lzma" if alone else ".xz"
        hint = _compressed_filename(str(filename_hint or "file.txt"), suffix)
        normalized = _normalize_member_path(hint) or "file.txt"
        is_tar = len(head) >= 265 and head[257:262] == b"ustar"
        if not is_tar and not alone:
            try:
                with tarfile.open(fileobj=reader(data), mode="r:xz") as probe_tar:
                    probe_tar.next()
                is_tar = True
            except Exception:
                is_tar = False
        if is_tar:
            if alone:
                limit = min(limits.max_file_bytes, limits.max_total_bytes)
                try:
                    unpacked = _unxz_bounded(data, limit, alone=True)
                except ArchiveError as exc:
                    warnings.append(str(exc))
                    return result
                result.kind = "tar.lzma"
                _read_selected_tar(unpacked, include, exclude, limits, result)
            else:
                result.kind = "tar.xz"
                _read_selected_tar(data, include, exclude, limits, result, mode="r:xz")
            return result
        result.kind = "xz" if not alone else "lzma"
        if not _selected_path(normalized, include, exclude):
            warnings.append("No archive files matched the selection.")
            return result
        _read_single_compressed(
            data, filename_hint, include, exclude, limits, result, warnings,
            suffix=suffix,
            unpack=lambda payload, limit, alone=alone: _unxz_bounded(payload, limit, alone=alone),
        )
        return result
    if kind == "zstd":
        try:
            import zstandard
        except ImportError:
            warnings.append("zstd support is not installed.")
            return result
        try:
            with zstandard.ZstdDecompressor().stream_reader(reader(data)) as probe:
                head = probe.read(512)
        except Exception:
            warnings.append("Malformed zstd data.")
            return result
        is_tar = len(head) >= 265 and head[257:262] == b"ustar"
        if is_tar:
            result.kind = "tar.zst"
            try:
                with zstandard.ZstdDecompressor().stream_reader(reader(data)) as stream:
                    _read_selected_tar_stream(stream, include, exclude, limits, result)
            except ArchiveError as exc:
                warnings.append(str(exc))
            except Exception:
                warnings.append("Malformed zstd data.")
            return result
        result.kind = "zstd"
        hint = _compressed_filename(str(filename_hint or "file.txt"), ".zst")
        normalized = _normalize_member_path(hint) or "file.txt"
        if not _selected_path(normalized, include, exclude):
            warnings.append("No archive files matched the selection.")
            return result
        _read_single_compressed(
            data, filename_hint, include, exclude, limits, result, warnings,
            suffix=".zst", unpack=_unzstd_bounded,
        )
        return result
    if kind == "7z":
        result.kind = "7z"
        _read_selected_7z(data, include, exclude, limits, result)
        return result
    if kind == "zip":
        result.kind = "zip"
        _read_selected_zip(data, include, exclude, limits, result)
        return result
    if kind == "tar":
        result.kind = "tar"
        _read_selected_tar(data, include, exclude, limits, result)
        return result

    hint = _normalize_member_path(str(filename_hint or "file.txt")) or "file.txt"
    result.kind = "text"
    if not _selected_path(hint, include, exclude):
        warnings.append("No archive files matched the selection.")
        return result
    try:
        _plain_text_result(data, hint, limits, result, warnings)
    except ArchiveError as exc:
        warnings.append(str(exc))
    return result
