"""Content identities for executable source and qualification inputs (F03).

Reports are deliberately a small allowlist. In particular docs JSON and tests
belong to the execution identity even when they do not ship inside the wheel.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path
from typing import Any

GENERATED_REPORTS = frozenset(
    {
        "docs/final_closeout_20260926/FINAL_REPORT.md",
        "docs/final_closeout_20260926/FINAL_REPORT.json",
        "docs/REMAINING_20260923_IMPLEMENTATION_RECEIPT.md",
        "docs/REMAINING_20260923_DELIVERY_REPORT.md",
    }
)


def content_digest(value: Any) -> str:
    data = json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def file_reference(path: Path, root: Path) -> dict[str, Any]:
    data = path.read_bytes()
    return {
        "path": path.relative_to(root).as_posix(),
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def source_manifest(repo: Path) -> dict[str, Any]:
    """Hash tracked and new nonignored source; never enumerate private artifacts."""
    repo = repo.resolve(strict=True)
    result = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=repo,
        capture_output=True,
        check=True,
    )
    names = sorted(set(result.stdout.decode("utf-8").strip("\0").split("\0")))
    entries = []
    for name in names:
        if not name or name in GENERATED_REPORTS:
            continue
        path = repo / name
        if path.is_symlink() or not path.resolve().is_relative_to(repo):
            raise ValueError("SOURCE_LINK_REFUSED:" + name)
        if path.is_file():
            entries.append(file_reference(path, repo))
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
    dirty = bool(
        subprocess.check_output(["git", "status", "--porcelain"], cwd=repo, text=True).strip()
    )
    return {
        "schema_version": 1,
        "source_commit": commit,
        "working_tree_dirty": dirty,
        "files": entries,
        "content_sha256": content_digest(entries),
        "excludes": sorted(GENERATED_REPORTS),
    }


def execution_inputs(manifest: dict[str, Any], additional=()) -> dict[str, Any]:
    # Source plus tests and authority documents is intentionally conservative.
    entries = [*manifest["files"], *additional]
    if len({entry["path"] for entry in entries}) != len(entries):
        raise ValueError("EXECUTION_INPUT_PATH_COLLISION")
    return {"schema_version": 1, "files": entries, "content_sha256": content_digest(entries)}


def require_same_content(expected: dict[str, Any], actual: dict[str, Any]) -> None:
    for record in (expected, actual):
        if not record.get("files") or content_digest(record["files"]) != record.get(
            "content_sha256"
        ):
            raise ValueError("SOURCE_MANIFEST_INVALID")
    if expected["files"] != actual["files"]:
        raise ValueError("EXECUTION_INPUTS_CHANGED_RESEAL_REQUIRED")


PRODUCT_RUNTIME_PREFIXES = ("src/", "plugin/")
PRODUCT_RUNTIME_FILES = frozenset({"pyproject.toml", "uv.lock"})


def is_execution_input(path: str) -> bool:
    """The product runtime, not the tooling and documents that describe it.

    src/ and plugin/ are what the wheel and the installed plugin bundle are built from,
    and the lock/pyproject pin how they are built; a change there requires a new sealed
    candidate. Work-order tooling (scripts/), tests, examples and documents may change
    while the same candidate runs; every difference stays visible in the recorded
    manifests and in the returned delta.
    """
    return path.startswith(PRODUCT_RUNTIME_PREFIXES) or path in PRODUCT_RUNTIME_FILES


def execution_input_files(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        entry
        for entry in manifest.get("files", ())
        if is_execution_input(str(entry.get("path", "")))
    ]


def documentation_files(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        entry
        for entry in manifest.get("files", ())
        if not is_execution_input(str(entry.get("path", "")))
    ]


def require_same_execution_inputs(
    expected: dict[str, Any], actual: dict[str, Any]
) -> dict[str, Any]:
    """Admission for a running candidate: identical executable inputs, prose may differ."""
    for record in (expected, actual):
        if not record.get("files") or content_digest(record["files"]) != record.get(
            "content_sha256"
        ):
            raise ValueError("SOURCE_MANIFEST_INVALID")
    if execution_input_files(expected) != execution_input_files(actual):
        raise ValueError("EXECUTION_INPUTS_CHANGED_RESEAL_REQUIRED")
    before, after = documentation_files(expected), documentation_files(actual)
    return {
        "execution_inputs_unchanged": True,
        "documentation_changed": before != after,
        "changed_documentation": [entry["path"] for entry in after if entry not in before],
        "documentation_files": [entry["path"] for entry in after],
    }


def runtime_manifest(
    *,
    source: dict[str, Any],
    inputs: dict[str, Any],
    wheel: Path,
    bundle: Path,
    deployment: Path,
    runtime_fingerprint: str,
    import_observation: dict[str, Any],
    root: Path,
) -> dict[str, Any]:
    """Bind independently observed installed components; paths alone confer no trust."""
    if not runtime_fingerprint or import_observation.get("installed") is not True:
        raise ValueError("INSTALLED_RUNTIME_OBSERVATION_REQUIRED")
    module = Path(import_observation["module_path"]).resolve(strict=True)
    environment = Path(import_observation["environment"]).resolve(strict=True)
    if not module.is_relative_to(environment):
        raise ValueError("SOURCE_CHECKOUT_IMPORT_REFUSED")
    lock = next((r for r in inputs["files"] if r["path"] == "uv.lock"), None)
    if not lock:
        raise ValueError("LOCKFILE_IDENTITY_REQUIRED")
    record = {
        "schema_version": 1,
        "source_commit": source["source_commit"],
        "source_content_manifest_sha256": source["content_sha256"],
        "execution_inputs_sha256": inputs["content_sha256"],
        "lockfile_sha256": lock["sha256"],
        "runtime_fingerprint": runtime_fingerprint,
        "wheel": file_reference(wheel, root),
        "bundle": file_reference(bundle, root),
        "deployment": file_reference(deployment, root),
        "import_observation": import_observation,
    }
    record["candidate_id"] = content_digest(record)
    return record
