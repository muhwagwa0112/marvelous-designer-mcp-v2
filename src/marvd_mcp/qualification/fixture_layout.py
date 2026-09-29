"""Final task-owned layout: broker metadata is a sibling of writable outputs.

No external-root exception in broker policy and no client-selected authority path.
Only the installer admits this deterministic layout from its sealed inputs root.
"""

import hashlib
from pathlib import Path

from .fixtures import GENERATED_FILES, SEED, fixture_payloads


def final_fixture_layout(inputs_root):
    root = Path(inputs_root).absolute()
    authority = root / "fixture-authority"
    outputs = authority / "outputs"
    return {
        "version": 1,
        "authority_root": str(authority),
        "artifact_root": str(outputs),
        "fixture_ref": "cdwo-source",
        "staging_root": str(outputs / "fixtures" / "cdwo-source" / "staging"),
    }


def require_plain_path(path):
    """Refuse traversal/reparse indirection before trusting a layout or source file."""
    path = Path(path)
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("FINAL_FIXTURE_PATH_INVALID")
    for part in (path, *path.parents):
        if (part.exists() or part.is_symlink()) and (
            part.is_symlink() or getattr(part.lstat(), "st_file_attributes", 0) & 0x400
        ):
            raise ValueError("FINAL_FIXTURE_REPARSE_REFUSED")
    return path


def source_hashes():
    payloads = fixture_payloads(seed=SEED)
    return {name: hashlib.sha256(payloads[name]).hexdigest() for name in GENERATED_FILES}


def verify_source_files(root, expected):
    if expected != source_hashes():
        raise ValueError("SEALED_FIXTURE_GENERATOR_HASH_MISMATCH")
    root = require_plain_path(root)
    for name, checksum in expected.items():
        path = require_plain_path(root / name)
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != checksum:
            raise ValueError("SEALED_FIXTURE_SOURCE_CHANGED:" + name)


def admit_fixture_layout(inputs_root, declaration, private_root):
    layout = final_fixture_layout(inputs_root)
    authority = require_plain_path(layout["authority_root"])
    outputs = require_plain_path(layout["artifact_root"])
    private = require_plain_path(Path(private_root).absolute())
    if private.is_relative_to(authority) or authority.is_relative_to(private):
        raise ValueError("ARTIFACT_PRIVATE_ROOT_OVERLAP")
    if (
        declaration.get("fixture_layout") != layout
        or declaration.get("artifact_roots") != [str(outputs)]
        or declaration.get("fixture_root") != str(outputs / "fixtures")
    ):
        raise ValueError("FINAL_FIXTURE_LAYOUT_MISMATCH")
    expected = declaration["generated_fixture_manifest"]["files"]
    verify_source_files(outputs / "fixtures", expected)
    return layout, dict(expected)


def artifact_only_install_layout(destination):
    """Fresh F08/delivered install scope, never a relocation of sealed native grants."""
    authority = Path(destination).absolute() / "authority"
    return {
        "authority_root": str(authority),
        "artifact_root": str(authority / "outputs"),
        "native_job_compatible": False,
        "native_job_reason": "FRESH_NATIVE_POLICY_SEAL_AND_QUALIFICATION_REQUIRED",
    }


def provision_fixture_authority(layout):
    """Installer-only ACL/readback on the explicit root, before any broker state exists."""
    from ..install_v3 import _protect_state

    authority = require_plain_path(layout["authority_root"])
    outputs = require_plain_path(layout["artifact_root"])
    if outputs != authority / "outputs":
        raise ValueError("FINAL_FIXTURE_LAYOUT_MISMATCH")
    if authority.exists() and any(child.name != "outputs" for child in authority.iterdir()):
        raise ValueError("FIXTURE_AUTHORITY_ALREADY_ACTIVE")
    authority.mkdir(parents=True, exist_ok=True)
    if not _protect_state(authority):
        raise ValueError("FIXTURE_AUTHORITY_ACL_NOT_CONFIRMED")
    return authority
