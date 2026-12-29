"""Heuristic malware/malicious-content checks for untrusted file payloads.

This is a lightweight, dependency-free first line of defence, not an antivirus
replacement.  It detects common executable formats, active document content,
nested archives and the standard EICAR test signature, and reports product-safe
reasons so callers can skip the file with a clear warning.
"""
from __future__ import annotations

from typing import Optional


EICAR_SIGNATURE = (
    b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
)

_DANGEROUS_EXTENSIONS = {
    ".exe", ".dll", ".sys", ".com", ".scr", ".pif", ".cpl", ".msi", ".msp",
    ".hta", ".vbs", ".vbe", ".wsf", ".wsh", ".ps1", ".bat", ".cmd", ".lnk",
    ".jar", ".apk", ".deb", ".rpm", ".dmg", ".iso", ".img", ".elf", ".so",
    ".dylib", ".class", ".reg", ".scf", ".jnlp",
}
_NESTED_ARCHIVE_EXTENSIONS = {".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".rar"}
_EXECUTABLE_MAGICS = (
    (b"\x7fELF", "ELF executable"),
    (b"\xfe\xed\xfa\xce", "Mach-O executable"),
    (b"\xce\xfa\xed\xfe", "Mach-O executable"),
    (b"\xfe\xed\xfa\xcf", "Mach-O executable"),
    (b"\xcf\xfa\xed\xfe", "Mach-O executable"),
    (b"\xca\xfe\xba\xbe", "Java class or Mach-O fat binary"),
    (b"\x00asm", "WebAssembly module"),
)
_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_PDF_ACTIVE_MARKERS = (b"/javascript", b"/js", b"/launch", b"/embeddedfile")
_MAX_SNIFF_BYTES = 2_000_000


def _suffix(name: str) -> str:
    base = str(name or "").replace("\\", "/").rsplit("/", 1)[-1].lower()
    if "." not in base:
        return ""
    return "." + base.rsplit(".", 1)[-1]


def scan_filename(name: str) -> Optional[str]:
    """Return a threat reason when the filename is an executable type."""
    suffix = _suffix(name)
    if suffix in _DANGEROUS_EXTENSIONS:
        return f"executable file type ({suffix})"
    return None


def scan_bytes(data: bytes, filename: str = "") -> Optional[str]:
    """Return a product-safe threat reason, or None when nothing looks wrong."""
    name_reason = scan_filename(filename)
    if name_reason:
        return name_reason
    if not data:
        return None
    if EICAR_SIGNATURE in data:
        return "EICAR test signature"

    head = data[: min(len(data), _MAX_SNIFF_BYTES)]
    if head.startswith(b"MZ") and len(head) >= 64:
        try:
            pe_offset = int.from_bytes(head[60:64], "little")
        except Exception:
            pe_offset = -1
        if pe_offset >= 0 and head[pe_offset : pe_offset + 4] == b"PE\x00\x00":
            return "PE executable"
    for magic, label in _EXECUTABLE_MAGICS:
        if head.startswith(magic):
            return label
    if head.startswith(_OLE_MAGIC):
        return "OLE compound document"
    if head.startswith(b"PK\x03\x04") or head.startswith(b"PK\x05\x06") or head.startswith(b"PK\x07\x08"):
        return "nested archive"
    if (
        head.startswith(b"\x1f\x8b")
        or head.startswith(b"BZh")
        or head.startswith(b"\xfd7zXZ\x00")
        or head.startswith(b"\x28\xb5\x2f\xfd")
        or head.startswith(b"7z\xbc\xaf\x27\x1c")
    ):
        return "nested archive"
    if len(head) >= 265 and head[257:262] == b"ustar":
        return "nested archive"
    if _suffix(filename) in _NESTED_ARCHIVE_EXTENSIONS:
        return "nested archive"
    if head.startswith(b"%PDF-") and any(marker in head[: min(len(head), 500_000)].lower() for marker in _PDF_ACTIVE_MARKERS):
        return "PDF with active content"
    if head.startswith(b"#!") or head.startswith(b"<?php"):
        return "interpreter script"
    return None
