"""Kernel ABI identity, kept apart from server bundle integrity (R3 / LR16).

The MD-side kernel and the Python-side broker change at different speeds. What has to match is an
ABI, not a byte-for-byte copy of the server tree: a broker-only update must not force the plugin to
be re-registered, while a real kernel byte/ABI change must be detected. The registration entry
stays fixed; the active kernel pointer only moves at an idle approval boundary.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

KERNEL_ABI_VERSION = 1

# The wire contract between server and kernel: these must match byte for byte, because both sides
# encode the same documents with them.
WIRE_ABI_FILES = (
    "shared/__init__.py",
    "shared/codec.py",
    "shared/protocol.py",
    "shared/config_codec.py",
    "ipc_v3.py",
    "results.py",
)
# Kernel logic that the plugin runs locally. A server-side change here is reported as drift and
# recorded, but it does not force a re-registration: the wire contract is unchanged.
KERNEL_LOGIC_FILES = (
    "external_native.py",
    "external_plugin.py",
    "secret_store.py",
    "adapters/project.py",
    "presets/export_profiles.py",
)
KERNEL_LOGIC_PREFIXES = ("state/", "contracts/", "docs_api/")


def compare_kernel_sources(
    *,
    bundle_root: str | os.PathLike,
    package_root: str | os.PathLike,
    bundle_files: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Compare the installed kernel's bytes with the running server package.

    ``wire`` drift is fatal (the server and the plugin would disagree about the encoding).
    ``logic`` drift is reported so it can be recorded as an observation; unrelated server files
    (broker, server.py, qualification, ...) are not part of the kernel contract at all.
    """
    bundle = Path(bundle_root)
    package = Path(package_root)
    listed = set(bundle_files or ())

    def in_scope(name: str) -> bool:
        return not listed or name in listed

    wire_drift, logic_drift = [], []
    for name in WIRE_ABI_FILES:
        if not in_scope(name):
            continue
        installed, running = bundle / name, package / name
        if (
            not installed.is_file()
            or not running.is_file()
            or installed.read_bytes() != running.read_bytes()
        ):
            wire_drift.append(name)
    for name in [
        entry
        for entry in listed
        if entry in KERNEL_LOGIC_FILES or entry.startswith(KERNEL_LOGIC_PREFIXES)
    ]:
        installed, running = bundle / name, package / name
        if (
            not installed.is_file()
            or not running.is_file()
            or installed.read_bytes() != running.read_bytes()
        ):
            logic_drift.append(name)
    return {
        "compatible": not wire_drift,
        "reason_codes": [f"WIRE_ABI_DRIFT:{name}" for name in sorted(wire_drift)],
        "wire_drift": sorted(wire_drift),
        "logic_drift": sorted(logic_drift),
        "checked_files": len(listed) if listed else None,
    }


def _digest_tree(files: Mapping[str, bytes]) -> dict[str, str]:
    return {name: hashlib.sha256(payload).hexdigest() for name, payload in sorted(files.items())}


def tree_digest(files: Mapping[str, bytes]) -> str:
    digest = hashlib.sha256()
    for name, value in sorted(_digest_tree(files).items()):
        digest.update(name.encode("utf-8"))
        digest.update(value.encode("utf-8"))
    return digest.hexdigest()


def kernel_manifest(
    files: Mapping[str, bytes],
    *,
    entry: str,
    abi_version: int = KERNEL_ABI_VERSION,
    min_broker_abi: int = KERNEL_ABI_VERSION,
) -> dict[str, Any]:
    """Identity of the MD-side kernel: ABI version, fixed entry and per-file digests."""
    if not isinstance(entry, str) or not entry:
        raise ValueError("KERNEL_ENTRY_REQUIRED")
    if entry not in files:
        raise ValueError("KERNEL_ENTRY_MISSING")
    return {
        "abi_version": int(abi_version),
        "min_broker_abi": int(min_broker_abi),
        "entry": entry,
        "files": _digest_tree(files),
        "tree_digest": tree_digest(files),
    }


def broker_manifest(files: Mapping[str, bytes], *, kernel_abi: int = KERNEL_ABI_VERSION) -> dict:
    """Identity of the Python side. Its content digests never gate the kernel registration."""
    return {
        "kernel_abi": int(kernel_abi),
        "files": _digest_tree(files),
        "tree_digest": tree_digest(files),
    }


def check_compatibility(
    *,
    kernel: Mapping[str, Any],
    broker: Mapping[str, Any],
    installed_kernel_files: Mapping[str, bytes] | None = None,
) -> dict[str, Any]:
    """Compare ABI and (when bytes are available) the kernel files that must not drift."""
    reasons: list[str] = []
    kernel_abi = int(kernel.get("abi_version", -1))
    broker_abi = int(broker.get("kernel_abi", -1))
    if kernel_abi != KERNEL_ABI_VERSION or broker_abi != KERNEL_ABI_VERSION:
        reasons.append("KERNEL_ABI_VERSION_MISMATCH")
    if broker_abi < int(kernel.get("min_broker_abi", KERNEL_ABI_VERSION)):
        reasons.append("KERNEL_REQUIRES_NEWER_BROKER")
    if installed_kernel_files is not None:
        observed = _digest_tree(installed_kernel_files)
        expected = dict(kernel.get("files") or {})
        if set(observed) != set(expected):
            reasons.append("KERNEL_FILE_SET_CHANGED")
        else:
            drifted = sorted(name for name, digest in expected.items() if observed[name] != digest)
            if drifted:
                reasons.append("KERNEL_FILE_BYTES_CHANGED")
    return {
        "compatible": not reasons,
        "reason_codes": reasons,
        "kernel_abi": kernel_abi,
        "broker_abi": broker_abi,
        "server_change_requires_registration": False,
    }


def plan_kernel_switch(
    *, current: Mapping[str, Any], candidate: Mapping[str, Any], idle: bool, registration_entry: str
) -> dict[str, Any]:
    """Move the active kernel pointer only at an idle approval boundary.

    The registration entry itself is fixed, so the MD plugin keeps pointing at one stable file and
    only its target changes - and only when no native call is inside the kernel.
    """
    if not isinstance(registration_entry, str) or not registration_entry:
        raise ValueError("REGISTRATION_ENTRY_REQUIRED")
    if not idle:
        return {
            "status": "refused",
            "reason_code": "NATIVE_IN_PROGRESS",
            "registration_entry": registration_entry,
        }
    current_entry = current.get("entry")
    candidate_entry = candidate.get("entry")
    if candidate_entry is None:
        return {
            "status": "refused",
            "reason_code": "KERNEL_ENTRY_MISSING",
            "registration_entry": registration_entry,
        }
    if current_entry is not None and candidate.get("entry") != current_entry:
        return {
            "status": "refused",
            "reason_code": "KERNEL_ENTRY_CHANGED",
            "registration_entry": registration_entry,
        }
    if int(candidate.get("abi_version", -1)) != int(current.get("abi_version", -1)):
        return {
            "status": "refused",
            "reason_code": "KERNEL_ABI_CHANGED",
            "registration_entry": registration_entry,
        }
    return {
        "status": "switch",
        "reason_code": None,
        "registration_entry": registration_entry,
        "active_tree_digest": candidate.get("tree_digest"),
        "previous_tree_digest": current.get("tree_digest"),
    }
