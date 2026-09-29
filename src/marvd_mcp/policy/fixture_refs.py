r"""D13 fixture references and fixture-source verification (M04 / 04.4).

An owned_fixture_ref is one bounded identifier, never a path: the shape is checked before any
manifest is read, so "../x", "C:\x", "\\server\share\x", "ref:stream" and separator-bearing refs
never reach the filesystem. A resolved fixture is then checked by path *components* plus the actual
bytes of every expected file. Facts this host cannot observe (a Windows path inspected from a
non-Windows host, a permission failure) are reported as not_observed and never as resolved.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Mapping
from pathlib import Path, PureWindowsPath
from typing import Any

from .paths import containment_state, host_facts_observable, path_text

RESOLVED = "resolved"
REJECTED = "rejected"
NOT_OBSERVED = "not_observed"

FIXTURE_REF_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
FIXTURE_REF_MAX_LENGTH = 64
SHA256_PATTERN = re.compile(r"[0-9a-f]{64}\Z")
DIGEST_BLOCK_BYTES = 65536


def validate_fixture_ref(ref: Any) -> str:
    """Return the ref when it is one bounded identifier component (D13), else raise ValueError.

    FIXTURE_REF_REQUIRED      not a non-empty string
    FIXTURE_REF_TOO_LONG      longer than 64 characters
    FIXTURE_REF_TRAVERSAL     "." or ".."
    FIXTURE_REF_DRIVE_OR_ADS  ':' (drive-relative path or NTFS alternate data stream)
    FIXTURE_REF_SEPARATOR     '/' or backslash anywhere in the ref
    FIXTURE_REF_ABSOLUTE      an anchor, drive or multi-component syntax survives
    FIXTURE_REF_INVALID       control characters, a leading dot or a trailing dot/space
    """
    if not isinstance(ref, str) or not ref:
        raise ValueError("FIXTURE_REF_REQUIRED")
    if len(ref) > FIXTURE_REF_MAX_LENGTH:
        raise ValueError("FIXTURE_REF_TOO_LONG")
    if any(character in "\x00\r\n\t" or ord(character) < 32 for character in ref):
        raise ValueError("FIXTURE_REF_INVALID")
    if ref in (".", ".."):
        raise ValueError("FIXTURE_REF_TRAVERSAL")
    if ":" in ref:
        raise ValueError("FIXTURE_REF_DRIVE_OR_ADS")
    if "/" in ref or "\\" in ref:
        raise ValueError("FIXTURE_REF_SEPARATOR")
    # Syntax only: a Windows ref is read with PureWindowsPath, never resolved as a host file.
    syntax = PureWindowsPath(ref)
    if syntax.drive or syntax.is_absolute() or len(syntax.parts) != 1 or syntax.parts[0] != ref:
        raise ValueError("FIXTURE_REF_ABSOLUTE")
    if ref.endswith((" ", ".")):
        # Windows strips these, so two spellings would name one directory.
        raise ValueError("FIXTURE_REF_INVALID")
    if not FIXTURE_REF_PATTERN.fullmatch(ref):
        raise ValueError("FIXTURE_REF_INVALID")
    return ref


def fixture_directory(root: Any, ref: Any) -> Path:
    """The fixture directory for one validated ref; an escaping ref raises instead."""
    validated = validate_fixture_ref(ref)
    base = Path(os.fspath(root))
    directory = base / validated
    if containment_state(directory, base) != "inside":
        raise ValueError("FIXTURE_REF_ESCAPES_ROOT")
    return directory


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        while block := stream.read(DIGEST_BLOCK_BYTES):
            digest.update(block)
    return digest.hexdigest()


def manifest_digest(manifest: Mapping[str, Any]) -> str:
    """The grant-bound digest of a fixture manifest mapping (sorted keys, UTF-8, no escaping)."""
    payload = json.dumps(dict(manifest), sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class _FixtureReport:
    """One verification report: measured per-file values plus explicit not-observed facts."""

    def __init__(self, fixture_root: Any) -> None:
        self.root_text = path_text(fixture_root)
        self.reason_codes: list[str] = []
        self.rejected: list[str] = []
        self.unobserved_codes: list[str] = []
        self.expected: dict[str, str] = {}
        self.verified: dict[str, str] = {}
        self.mismatched: dict[str, dict[str, str]] = {}
        self.missing: list[str] = []
        self.outside_root: list[str] = []
        self.not_observed: list[str] = []
        self.unusable: list[str] = []

    def reject(self, name: str, reason: str) -> None:
        self.reason_codes.append(reason)
        self.rejected.append(name)

    def unobserved(self, name: str, reason: str) -> None:
        self.reason_codes.append(reason)
        self.unobserved_codes.append(reason)
        self.not_observed.append(name)

    def merge(self, other: Mapping[str, Any]) -> None:
        self.reason_codes.extend(other["reason_codes"])
        self.rejected.extend(other["rejected"])
        self.unobserved_codes.extend(other["unobserved_codes"])
        self.expected.update(other["expected"])
        self.verified.update(other["verified"])
        self.mismatched.update(other["mismatched"])
        self.missing.extend(other["missing"])
        self.outside_root.extend(other["outside_root"])
        self.not_observed.extend(other["not_observed"])
        self.unusable.extend(other["unusable"])

    def as_dict(self) -> dict[str, Any]:
        if self.rejected:
            status = REJECTED
        elif self.unobserved_codes or not self.verified:
            status = NOT_OBSERVED
        else:
            status = RESOLVED
        observed = bool(self.verified or self.mismatched)
        return {
            "status": status,
            "reason_codes": list(dict.fromkeys(self.reason_codes)),
            "fixture_root": self.root_text,
            "host_state": "observed" if observed else NOT_OBSERVED,
            "checked": len(self.expected),
            "expected": dict(self.expected),
            "verified": dict(self.verified),
            "mismatched": {name: dict(values) for name, values in self.mismatched.items()},
            "missing": list(self.missing),
            "outside_root": list(self.outside_root),
            "not_observed": list(self.not_observed),
            "unusable": list(self.unusable),
            "rejected": list(self.rejected),
            "unobserved_codes": list(self.unobserved_codes),
        }


def _observe_file(
    report: _FixtureReport,
    name: str,
    candidate: str | None,
    expected_sha: Any,
    *,
    host_check: bool,
    outside_reason: str,
) -> None:
    """Containment, then the actual bytes, of one expected file (04.4 / D13)."""
    if candidate is None:
        report.unobserved(name, "FIXTURE_PATH_UNUSABLE")
        return
    state = containment_state(candidate, report.root_text)
    if state == "outside":
        report.outside_root.append(name)
        report.reject(name, outside_reason)
        return
    if state == "unresolved":
        report.unobserved(name, "FIXTURE_CONTAINMENT_UNRESOLVED")
        return
    if not isinstance(expected_sha, str) or not SHA256_PATTERN.fullmatch(expected_sha):
        report.reject(name, "FIXTURE_FILE_HASH_INVALID")
        return
    report.expected[name] = expected_sha
    if not (host_check and host_facts_observable(candidate)):
        report.unobserved(name, "FIXTURE_HOST_FACTS_NOT_OBSERVED")
        return
    path = Path(candidate)
    try:
        if not path.exists():
            report.missing.append(name)
            report.reject(name, "FIXTURE_FILE_MISSING")
            return
        if not path.is_file():
            report.unusable.append(name)
            report.reject(name, "FIXTURE_FILE_NOT_A_FILE")
            return
        observed = sha256_file(path)
    except OSError as error:
        # A file this process may not read is an unobserved fact, never a passing one.
        report.unobserved(name, "FIXTURE_FILE_UNREADABLE:" + type(error).__name__)
        return
    if observed != expected_sha:
        report.mismatched[name] = {"expected": expected_sha, "observed": observed}
        report.reject(name, "FIXTURE_FILE_HASH_MISMATCH")
        return
    report.verified[name] = observed


def verify_fixture_files(
    fixture_root: Any, files: Any, *, host_check: bool = True
) -> dict[str, Any]:
    """Check a manifest file mapping: inside the fixture root, with its recorded digest.

    An empty mapping and a missing required file are refusals, not empty successes.
    """
    report = _FixtureReport(fixture_root)
    if report.root_text is None:
        report.unobserved("<root>", "FIXTURE_ROOT_INVALID")
        return report.as_dict()
    if not isinstance(files, Mapping):
        report.reject("<files>", "FIXTURE_FILES_INVALID")
        return report.as_dict()
    if not files:
        report.reject("<files>", "FIXTURE_FILES_REQUIRED")
        return report.as_dict()
    for name in sorted(files, key=str):
        text = name if isinstance(name, str) else str(name)
        try:
            validate_fixture_ref(text)
        except ValueError as error:
            report.unusable.append(text)
            report.reject(text, "FIXTURE_FILE_NAME_INVALID:" + str(error))
            continue
        candidate = os.path.join(report.root_text, text)
        _observe_file(
            report,
            text,
            candidate,
            files[name],
            host_check=host_check,
            outside_reason="FIXTURE_FILE_OUTSIDE_ROOT",
        )
    return report.as_dict()


def verify_fixture_source(
    fixture_root: Any,
    *,
    canonical_path: Any = None,
    sha256: Any = None,
    files: Any = None,
    host_check: bool = True,
) -> dict[str, Any]:
    """Verify the resolved fixture source: containment plus the actual expected file bytes.

    canonical_path is the recorded single source file and files the manifest file set (a manifest
    without one passes None). The result is resolved only when every expected file was observed
    inside the root with its recorded sha256; otherwise it is rejected or not_observed.
    """
    report = _FixtureReport(fixture_root)
    if report.root_text is None:
        report.unobserved("<root>", "FIXTURE_ROOT_INVALID")
        return report.as_dict()
    if canonical_path is not None:
        name = path_text(canonical_path) or "<canonical>"
        _observe_file(
            report,
            name,
            path_text(canonical_path),
            sha256,
            host_check=host_check,
            outside_reason="FIXTURE_SOURCE_OUTSIDE_ROOT",
        )
    if files is not None:
        report.merge(verify_fixture_files(fixture_root, files, host_check=host_check))
    return report.as_dict()
