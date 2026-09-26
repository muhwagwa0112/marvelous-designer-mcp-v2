"""Final task-owned layout: broker metadata is a sibling of writable outputs.

No external-root exception in broker policy and no client-selected authority path.
Only the installer admits this deterministic layout from its sealed inputs root.
"""
from pathlib import Path
import hashlib

from .fixtures import GENERATED_FILES, SEED, fixture_payloads


def final_fixture_layout(inputs_root):
    root = Path(inputs_root).absolute()
    authority = root / "fixture-authority"
    outputs = authority / "outputs"
    return {"version": 1, "authority_root": str(authority), "artifact_root": str(outputs),
            "fixture_ref": "cdwo-source",
            "staging_root": str(outputs / "fixtures" / "cdwo-source" / "staging")}


def require_plain_path(path):
    """Refuse traversal/reparse indirection before trusting a layout or source file."""
    path = Path(path)
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("FINAL_FIXTURE_PATH_INVALID")
    for part in (path, *path.parents):
        if part.exists() or part.is_symlink():
            if part.is_symlink() or getattr(part.lstat(), "st_file_attributes", 0) & 0x400:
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
    if (declaration.get("fixture_layout") != layout
            or declaration.get("artifact_roots") != [str(outputs)]
            or declaration.get("fixture_root") != str(outputs / "fixtures")):
        raise ValueError("FINAL_FIXTURE_LAYOUT_MISMATCH")
    expected = declaration["generated_fixture_manifest"]["files"]
    verify_source_files(outputs / "fixtures", expected)
    return layout, dict(expected)
