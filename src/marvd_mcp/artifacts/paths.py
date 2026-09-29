"""Bounded host filesystem observations with exact-case and scope checks."""

from __future__ import annotations

import hashlib
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

from ..presets.export_profiles import ExportError


@dataclass(frozen=True)
class InspectionLimits:
    max_file_bytes: int = 1024 * 1024 * 1024
    max_text_bytes: int = 128 * 1024 * 1024
    max_total_bytes: int = 8 * 1024 * 1024 * 1024
    max_files: int = 4096
    max_records: int = 2_000_000
    max_line_bytes: int = 1024 * 1024


def within(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def checked_path(path: Path, roots: tuple[Path, ...], *, must_exist: bool = True) -> Path:
    """Reject aliases/reparse points and case mismatch even on case-insensitive hosts."""
    path = Path(os.path.abspath(path))
    if not any(within(path, root) for root in roots):
        raise ExportError("ARTIFACT_OUTSIDE_APPROVED_SCOPE")
    cursor = Path(path.anchor)
    for component in path.parts[1:]:
        if cursor.is_dir():
            names = os.listdir(cursor)
            if component not in names and any(
                name.casefold() == component.casefold() for name in names
            ):
                raise ExportError("ARTIFACT_CASE_MISMATCH", component)
        cursor = cursor / component
        if cursor.exists() or cursor.is_symlink():
            info = cursor.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                raise ExportError("ARTIFACT_REPARSE_REJECTED")
    resolved = path.resolve(strict=must_exist)
    if not any(within(resolved, root) for root in roots):
        raise ExportError("ARTIFACT_OUTSIDE_APPROVED_SCOPE")
    return path


def relative_name(value: str) -> str:
    if type(value) is not str or not value or "\x00" in value:
        raise ExportError("ARTIFACT_PATH_INVALID")
    value = value.replace("\\", "/")
    parts = value.split("/")
    if (
        value.startswith("/")
        or PureWindowsPath(value).drive
        or any(part in {"", ".", ".."} for part in parts)
        or any(
            re.search(r'[<>:"|?*\x00-\x1f]', part) or part.endswith((" ", ".")) for part in parts
        )
    ):
        raise ExportError("ARTIFACT_TRAVERSAL_OR_INVALID_NAME")
    reserved = {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
    if any(part.split(".")[0].upper() in reserved for part in parts):
        raise ExportError("ARTIFACT_RESERVED_NAME")
    return value


def resolve_reference(origin: Path, reference: str, roots: tuple[Path, ...]) -> Path:
    if type(reference) is not str or not reference or "\x00" in reference:
        raise ExportError("ASSET_REFERENCE_INVALID")
    text = reference.replace("\\", "/")
    if any(part == ".." for part in text.split("/")):
        raise ExportError("ASSET_REFERENCE_TRAVERSAL")
    if (
        re.search(r"[<>\[\]{}*?]", text)
        or "%" in text
        or re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", text)
        and not re.match(r"^[A-Za-z]:/", text)
    ):
        raise ExportError("ASSET_RESOLVER_OR_PATTERN_UNSUPPORTED")
    if text.startswith("//"):
        raise ExportError("ASSET_NETWORK_REFERENCE_UNSUPPORTED")
    candidate = Path(text)
    if PureWindowsPath(text).drive and os.name != "nt":
        raise ExportError("ASSET_HOST_PATH_UNAVAILABLE")
    if not candidate.is_absolute():
        # Allow a conventional './', but not parent traversal.
        while text.startswith("./"):
            text = text[2:]
        candidate = origin.parent / relative_name(text)
    try:
        return checked_path(candidate, roots)
    except FileNotFoundError as exc:
        raise ExportError("ARTIFACT_DEPENDENCY_MISSING", reference) from exc


def file_record(path: Path, limits: InspectionLimits) -> dict:
    before = path.stat()
    if not stat.S_ISREG(before.st_mode) or before.st_size <= 0:
        raise ExportError("ARTIFACT_MISSING_OR_EMPTY", path.name)
    if before.st_size > limits.max_file_bytes or before.st_nlink != 1:
        raise ExportError("ARTIFACT_SIZE_OR_HARDLINK_REJECTED", path.name)
    checksum = hashlib.sha256()
    total = 0
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            total += len(chunk)
            if total > limits.max_file_bytes:
                raise ExportError("ARTIFACT_SIZE_LIMIT")
            checksum.update(chunk)
    after = path.stat()

    def identity(s):
        return (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)

    if identity(before) != identity(after) or total != after.st_size:
        raise ExportError("ARTIFACT_CHANGED_DURING_INSPECTION")
    return {
        "path": str(path),
        "bytes": total,
        "sha256": checksum.hexdigest(),
        "mtime_ns": after.st_mtime_ns,
    }


def text_lines(path: Path, limits: InspectionLimits):
    if path.stat().st_size > limits.max_text_bytes:
        raise ExportError("ARTIFACT_TEXT_LIMIT")
    with path.open("r", encoding="utf-8-sig", errors="strict") as stream:
        for index in range(limits.max_records + 1):
            line = stream.readline(limits.max_line_bytes + 1)
            if not line:
                return
            if index == limits.max_records or len(line.encode("utf-8")) > limits.max_line_bytes:
                raise ExportError("ARTIFACT_RECORD_LIMIT")
            yield line
