"""Read-only MD2026 ZPRJ container inspection, not project/content validation."""

from __future__ import annotations

import io
import json
import lzma
import os
import stat
import zipfile
import zlib
from pathlib import Path

from ..presets.export_profiles import ExportError
from .formats import FormatInspection
from .paths import InspectionLimits, relative_name

ZPAC_MAGIC = b" ZPAC   "
ZIP_LOCAL_HEADER = b"PK\x03\x04"
MANIFEST_NAME = "clofiles.json"
MAX_CONTAINER_SCAN = 1 << 20
MAX_MANIFEST_BYTES = 1024 * 1024


def _read_manifest(archive: zipfile.ZipFile, files: set[str]) -> dict[str, str] | None:
    """Bounded parse of the observed `clofiles.json` member-name -> source-path manifest.

    Returns None when the manifest is absent or not a plain JSON object of strings; a
    manifest that cannot be understood is never treated as an empty reference set.
    """
    match = next((name for name in files if name.casefold() == MANIFEST_NAME), None)
    if match is None:
        return None
    with archive.open(match, "r") as stream:
        raw = stream.read(MAX_MANIFEST_BYTES + 1)
    if len(raw) > MAX_MANIFEST_BYTES:
        return None
    try:
        value = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeError):
        return None
    if (
        not isinstance(value, dict)
        or not value
        or any(
            not isinstance(key, str) or not key or not isinstance(item, str) or not item
            for key, item in value.items()
        )
    ):
        return None
    return value


def _enumerate_container(
    archive: zipfile.ZipFile, name: str, limits: InspectionLimits, spent: int
) -> tuple[list[str] | None, int, str | None]:
    """Enumerate a ZPAC container payload without extracting or interpreting it.

    Observed layout: the `` ZPAC   `` magic, a container header, then a nested ZIP holding
    the embedded assets. Only names/sizes are collected and every member is streamed to EOF
    so the nested archive CRCs are validated; the payload is never written to disk.
    """
    member = archive.getinfo(name)
    if (
        member.file_size > limits.max_file_bytes
        or spent + member.file_size > limits.max_total_bytes
    ):
        return None, 0, "container_size_limit"
    with archive.open(member, "r") as stream:
        data = stream.read(member.file_size + 1)
    if len(data) != member.file_size or not data.startswith(ZPAC_MAGIC):
        return None, 0, "container_magic_unobserved"
    offset = data.find(ZIP_LOCAL_HEADER, len(ZPAC_MAGIC), MAX_CONTAINER_SCAN)
    if offset < 0:
        return None, 0, "container_payload_unobserved"
    try:
        with zipfile.ZipFile(io.BytesIO(data[offset:]), "r") as inner:
            inner_members = inner.infolist()
            if len(inner_members) > limits.max_files:
                return None, 0, "container_entry_limit"
            names, seen, declared, consumed = [], set(), 0, 0
            for item in inner_members:
                if item.flag_bits & (1 | 0x40) or item.is_dir():
                    return None, 0, "container_member_unsupported"
                relative = relative_name(item.orig_filename)
                if relative.casefold() in seen:
                    return None, 0, "container_member_duplicate"
                seen.add(relative.casefold())
                declared += item.file_size
                if (
                    item.file_size > limits.max_file_bytes
                    or spent + declared > limits.max_total_bytes
                ):
                    return None, 0, "container_size_limit"
                with inner.open(item, "r") as stream:
                    while chunk := stream.read(64 * 1024):
                        consumed += len(chunk)
                names.append(relative)
    except (
        zipfile.BadZipFile,
        zipfile.LargeZipFile,
        OSError,
        EOFError,
        RuntimeError,
        NotImplementedError,
        ValueError,
        zlib.error,
        lzma.LZMAError,
    ):
        return None, 0, "container_payload_invalid"
    return sorted(names), consumed, None


def inspect_zprj(path: Path, limits: InspectionLimits) -> FormatInspection:
    """Check bounded ZIP members/CRCs and an observed root XML/ZPAC pair.

    max_file_bytes bounds both the compressed input and each expanded member;
    max_total_bytes bounds their aggregate expanded size. Embedded archives are
    opaque bytes: nothing is extracted, executed, parsed as XML, or reopened in MD.
    """
    try:
        path = Path(path)
        before = path.lstat()
        if not stat.S_ISREG(before.st_mode) or getattr(before, "st_file_attributes", 0) & 0x400:
            raise ExportError("ZPRJ_INPUT_NOT_REGULAR")
        if before.st_size > min(limits.max_file_bytes, limits.max_total_bytes):
            raise ExportError("ZPRJ_COMPRESSED_INPUT_LIMIT")
        with path.open("rb") as source:
            opened = os.fstat(source.fileno())

            # Windows path stat and fd stat can expose different ctime semantics.
            # Cross-check shared file identity fields; compare each ctime only
            # against a subsequent observation from the same API.
            def identity(s):
                return (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns)

            if identity(before) != identity(opened):
                raise ExportError("ARTIFACT_CHANGED_DURING_INSPECTION")
            with zipfile.ZipFile(source, "r") as archive:
                members = archive.infolist()
                if len(members) > limits.max_files:
                    raise ExportError("ZPRJ_ENTRY_LIMIT")
                names, files = set(), set()
                declared_total = 0
                for member in members:
                    if member.flag_bits & (1 | 0x40):
                        raise ExportError("ZPRJ_ENCRYPTED_MEMBER")
                    # orig_filename retains NULs which ZipInfo.filename truncates.
                    original = member.orig_filename
                    name = relative_name(original[:-1] if member.is_dir() else original)
                    if name.casefold() in names:
                        raise ExportError("ZPRJ_DUPLICATE_MEMBER")
                    names.add(name.casefold())
                    kind = stat.S_IFMT(member.external_attr >> 16)
                    if kind not in (0, stat.S_IFREG, stat.S_IFDIR):
                        raise ExportError("ZPRJ_SPECIAL_MEMBER")
                    if (
                        (kind == stat.S_IFDIR or member.external_attr & 0x10)
                        and not member.is_dir()
                    ) or (kind == stat.S_IFREG and member.is_dir()):
                        raise ExportError("ZPRJ_MEMBER_TYPE_MISMATCH")
                    if member.is_dir() and member.file_size:
                        raise ExportError("ZPRJ_DIRECTORY_PAYLOAD")
                    if member.file_size > limits.max_file_bytes:
                        raise ExportError("ZPRJ_MEMBER_SIZE_LIMIT")
                    if member.compress_size > opened.st_size:
                        raise ExportError("ZPRJ_COMPRESSED_INPUT_LIMIT")
                    declared_total += member.file_size
                    if declared_total > limits.max_total_bytes:
                        raise ExportError("ZPRJ_TOTAL_SIZE_LIMIT")
                    if not member.is_dir():
                        files.add(name)

                # Root documents observed in MD2026: `<stem>.xml` always, `<stem>.zpac`
                # only when the project embeds assets (measured on the empty checkpoint
                # and on three asset-bearing exports). A zpac never appears without its xml.
                documents = sorted(
                    name
                    for name in files
                    if "/" not in name and name.endswith(".xml") and len(name) > 4
                )
                if not documents:
                    raise ExportError("ZPRJ_ROOT_DOCUMENT_PAIR_MISSING")
                containers = sorted(
                    name for name in files if "/" not in name and name.endswith(".zpac")
                )
                if any(name[: -len(".zpac")] + ".xml" not in files for name in containers):
                    raise ExportError("ZPRJ_ROOT_DOCUMENT_PAIR_MISSING")
                total = 0
                for member in members:
                    size = 0
                    with archive.open(member, "r") as stream:
                        while True:
                            budget = min(
                                limits.max_file_bytes - size, limits.max_total_bytes - total
                            )
                            chunk = stream.read(min(64 * 1024, budget + 1))
                            if not chunk:
                                break
                            size += len(chunk)
                            total += len(chunk)
                            if size > limits.max_file_bytes:
                                raise ExportError("ZPRJ_MEMBER_SIZE_LIMIT")
                            if total > limits.max_total_bytes:
                                raise ExportError("ZPRJ_TOTAL_SIZE_LIMIT")
                    if size != member.file_size:
                        raise ExportError("ZPRJ_MEMBER_SIZE_MISMATCH")
                # Reading every member to EOF makes zipfile validate every CRC.
            final_handle, final_path = os.fstat(source.fileno()), path.lstat()
            if (
                identity(opened) != identity(final_handle)
                or identity(before) != identity(final_path)
                or opened.st_ctime_ns != final_handle.st_ctime_ns
                or before.st_ctime_ns != final_path.st_ctime_ns
            ):
                raise ExportError("ARTIFACT_CHANGED_DURING_INSPECTION")
        # Embedded reference enumeration, observed on MD2026 archives: an optional
        # `clofiles.json` manifest maps member names to the paths they came from, and a
        # `<stem>.zpac` container carries the ZPAC magic followed by a nested ZIP whose
        # members are the embedded assets. Only names, sizes and CRCs are read; nothing is
        # extracted to disk or interpreted, and the semantics stay unqualified.
        details = {
            "scope": "archive_crc_and_member_layout_only",
            "entry_count": len(members),
            "uncompressed_bytes": total,
            "compressed_input_bytes": opened.st_size,
            "root_documents": documents,
            "containers": containers,
            "semantics": "unqualified",
        }
        references: list[str] = []
        # The layout reader above closes its handle, so enumeration opens its own; reads
        # only, and the file-identity check below still guards against concurrent writes.
        with zipfile.ZipFile(path, "r") as archive:
            manifest = _read_manifest(archive, files)
            if manifest is None:
                details["manifest_state"] = "absent_or_unreadable"
            else:
                missing = sorted(name for name in manifest if name.casefold() not in names)
                if missing:
                    details.update(manifest_entries=len(manifest), missing_references=missing)
                    return FormatInspection(
                        "passed",
                        reference_state="failed",
                        reason_code="ZPRJ_EMBEDDED_REFERENCE_MISSING",
                        details=details,
                    )
                references.extend(sorted(manifest))
                details["manifest_entries"] = len(manifest)
            embedded = {}
            for name in containers:
                members_in, consumed, reason = _enumerate_container(archive, name, limits, total)
                if members_in is None:
                    details["container_state"] = reason
                    continue
                total += consumed
                references.extend(f"{name}:{item}" for item in members_in)
                embedded[name] = len(members_in)
        if embedded:
            details["embedded_members"] = embedded
        if references:
            details["scope"] = "archive_crc_member_layout_and_container_reference_enumeration"
            return FormatInspection(
                "passed",
                references=tuple(sorted(references)),
                reference_state="passed",
                details=details,
                reference_scope="embedded_archive",
            )
        return FormatInspection(
            "passed",
            reference_state="unavailable",
            reason_code="ZPRJ_EMBEDDED_REFERENCE_SEMANTICS_UNQUALIFIED",
            details=details,
        )
    except ExportError:
        raise
    except (
        zipfile.BadZipFile,
        zipfile.LargeZipFile,
        OSError,
        EOFError,
        RuntimeError,
        NotImplementedError,
        ValueError,
        zlib.error,
        lzma.LZMAError,
    ) as exc:
        raise ExportError("ZPRJ_ARCHIVE_INVALID") from exc
