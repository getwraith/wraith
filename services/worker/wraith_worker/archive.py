"""Safe in-memory archive and text-file handling for the source ``files`` stage.

Archives are untrusted input.  This module sniffs the format from magic bytes,
never extracts to disk, rejects traversal/absolute paths and special entries,
and enforces hard limits on compressed size, uncompressed size, member count,
selected file count and extracted output.
"""
from __future__ import annotations

import gzip
import io
import re
import stat
import tarfile
import zipfile
from dataclasses import dataclass, field
from typing import List, Optional, Sequence

from wraith_worker.scanning import EICAR_SIGNATURE, scan_bytes, scan_filename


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


@dataclass
class ArchiveResult:
    kind: str = "unknown"
    files: List[ArchiveFile] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)


_GZIP_MAGIC = b"\x1f\x8b"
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
    if data[:4] in _ZIP_MAGICS:
        return "zip"
    if len(data) >= 265 and data[257:262] == b"ustar":
        return "tar"
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:"):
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


def _gunzip_bounded(data: bytes, limit: int) -> bytes:
    out = bytearray()
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(data)) as handle:
            while True:
                chunk = handle.read(64 * 1024)
                if not chunk:
                    break
                out.extend(chunk)
                if len(out) > limit:
                    raise ArchiveError("Archive exceeds the maximum uncompressed size.")
    except ArchiveError:
        raise
    except Exception as exc:
        raise ArchiveError("Malformed gzip data.") from exc
    return bytes(out)


def _read_selected_zip(
    data: bytes,
    include: Sequence[str],
    exclude: Sequence[str],
    limits: ArchiveLimits,
    result: ArchiveResult,
) -> None:
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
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
                # Symlinks, devices and other non-regular entries are ignored.
                continue
            normalized = _normalize_member_path(info.filename)
            if normalized is None:
                result.warnings.append(
                    f"Skipped unsafe archive path: {_display(info.filename)}"
                )
                continue
            total += max(0, int(info.file_size or 0))
            if total > limits.max_total_bytes:
                result.warnings.append(
                    "Archive exceeds the maximum uncompressed size."
                )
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
                    result.warnings.append(
                        f"Skipped encrypted file: {_display(normalized)}"
                    )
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
                    result.warnings.append(
                        f"Skipped encrypted file: {_display(name)}"
                    )
                else:
                    result.warnings.append(
                        f"Could not read archive member: {_display(name)}"
                    )
                continue
            if len(content) > limits.max_file_bytes:
                result.warnings.append(f"Skipped oversized file: {_display(name)}")
                continue
            if limits.scan:
                threat = scan_bytes(content, name)
                if threat:
                    result.warnings.append(
                        f"Skipped suspicious file: {_display(name)} ({threat})"
                    )
                    continue
            read_total += len(content)
            if read_total > limits.max_total_bytes:
                result.warnings.append(
                    "Archive exceeds the maximum uncompressed size."
                )
                return
            result.files.append(ArchiveFile(name=name, data=content))


def _read_selected_tar(
    data: bytes,
    include: Sequence[str],
    exclude: Sequence[str],
    limits: ArchiveLimits,
    result: ArchiveResult,
    mode: str = "r:",
) -> None:
    try:
        archive = tarfile.open(fileobj=io.BytesIO(data), mode=mode)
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
                # Directories, symlinks, hardlinks and device nodes are ignored.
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
                result.warnings.append(
                    "Archive exceeds the maximum uncompressed size."
                )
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
                result.warnings.append(
                    f"Could not read archive member: {_display(name)}"
                )
                continue
            if len(content) > limits.max_file_bytes:
                result.warnings.append(f"Skipped oversized file: {_display(name)}")
                continue
            if limits.scan:
                threat = scan_bytes(content, name)
                if threat:
                    result.warnings.append(
                        f"Skipped suspicious file: {_display(name)} ({threat})"
                    )
                    continue
            read_total += len(content)
            if read_total > limits.max_total_bytes:
                result.warnings.append(
                    "Archive exceeds the maximum uncompressed size."
                )
                return
            result.files.append(ArchiveFile(name=name, data=content))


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
    if b"\x00" in data:
        raise ArchiveError("File is not a supported archive or text file.")
    try:
        data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ArchiveError("File is not a supported archive or UTF-8 text file.") from exc
    if limits.scan:
        threat = scan_bytes(data, filename)
        if threat:
            warnings.append(f"Skipped suspicious file: {_display(filename)} ({threat})")
            return
    result.files.append(ArchiveFile(name=filename, data=data))


def read_archive(
    data: bytes,
    *,
    include: Sequence[str] = ("**/*",),
    exclude: Sequence[str] = (),
    limits: Optional[ArchiveLimits] = None,
    filename_hint: str = "file.txt",
) -> ArchiveResult:
    """Read an archive or plain text response in memory with strict limits."""
    limits = limits or ArchiveLimits()
    include = list(include) if include else ["**/*"]
    exclude = list(exclude or ())
    result = ArchiveResult()
    warnings: List[str] = []
    result.warnings = warnings

    if len(data) > limits.max_archive_bytes:
        warnings.append("Archive exceeds the maximum compressed size.")
        return result
    if limits.scan and EICAR_SIGNATURE in data:
        warnings.append("Archive contains an EICAR test signature.")
        return result

    kind = _sniff(data)
    if kind == "gzip":
        hint = _gzip_original_name(data) or str(filename_hint or "file.txt")
        if hint.lower().endswith(".gz"):
            hint = hint[:-3] or "file.txt"
        normalized = _normalize_member_path(hint) or "file.txt"
        try:
            with gzip.GzipFile(fileobj=io.BytesIO(data)) as probe:
                head = probe.read(512)
        except Exception:
            warnings.append("Malformed gzip data.")
            return result
        is_tar_gz = len(head) >= 265 and head[257:262] == b"ustar"
        if not is_tar_gz:
            try:
                with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as probe_tar:
                    probe_tar.next()
                is_tar_gz = True
            except Exception:
                is_tar_gz = False
        if is_tar_gz:
            result.kind = "tar.gz"
            _read_selected_tar(data, include, exclude, limits, result, mode="r:gz")
            return result
        result.kind = "gzip"
        if not _selected_path(normalized, include, exclude):
            warnings.append("No archive files matched the selection.")
            return result
        limit = min(limits.max_file_bytes, limits.max_total_bytes)
        try:
            unpacked = _gunzip_bounded(data, limit)
        except ArchiveError:
            if limits.max_file_bytes <= limits.max_total_bytes:
                warnings.append(f"Skipped oversized file: {_display(normalized)}")
            else:
                warnings.append("Archive exceeds the maximum uncompressed size.")
            return result
        if _sniff(unpacked) == "tar":
            result.kind = "tar.gz"
            _read_selected_tar(unpacked, include, exclude, limits, result)
            return result
        try:
            _plain_text_result(unpacked, normalized, limits, result, warnings)
        except ArchiveError as exc:
            warnings.append(str(exc))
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
    if not _selected_path(hint, include, exclude):
        result.kind = "text"
        warnings.append("No archive files matched the selection.")
        return result
    result.kind = "text"
    try:
        _plain_text_result(data, hint, limits, result, warnings)
    except ArchiveError as exc:
        warnings.append(str(exc))
    return result
