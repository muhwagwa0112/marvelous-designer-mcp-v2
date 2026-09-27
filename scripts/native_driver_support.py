"""Run-local driver configuration, immutable evidence and owned child cleanup."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import uuid
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class DriverConfig:
    repo: Path
    output_root: Path
    run_id: str
    deployment: Path | None = None
    md_exe: Path | None = None
    runtime_manifest: Path | None = None
    environment_root: Path | None = None
    build_result: Path | None = None
    sealed_runtime: Path | None = None

    def __post_init__(self):
        if not self.run_id or any(c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_" for c in self.run_id):
            raise ValueError("INVALID_RUN_ID")

    @property
    def run_root(self):
        return self.output_root / "runs" / self.run_id

    def child_args(self):
        result = ["--repo", str(self.repo), "--output-root", str(self.output_root),
                  "--run-id", self.run_id]
        for key in ("deployment", "md_exe", "runtime_manifest", "environment_root", "build_result", "sealed_runtime"):
            if getattr(self, key) is not None:
                result += ["--" + key.replace("_", "-"), str(getattr(self, key))]
        return result


def write_attempt(root: Path, run_id: str, stage: str, payload: dict) -> Path:
    if not stage or Path(stage).name != stage or any(c in stage for c in "/\\:"):
        raise ValueError("INVALID_STAGE")
    directory = root / "stages" / stage
    attempt = directory / str(uuid.uuid4())
    attempt.mkdir(parents=True, exist_ok=False)
    target = attempt / "receipt.json"
    data = json.dumps({**payload, "run_id": run_id, "stage": stage,
                       "attempt_id": attempt.name}, ensure_ascii=False, sort_keys=True,
                      indent=2, allow_nan=False).encode("utf-8")
    with target.open("xb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    pointer = {"path": target.relative_to(root).as_posix(), "sha256": hashlib.sha256(data).hexdigest(),
               "run_id": run_id, "stage": stage}
    temporary = directory / (str(uuid.uuid4()) + ".tmp")
    with temporary.open("x", encoding="utf-8") as stream:
        json.dump(pointer, stream)
    os.replace(temporary, directory / "latest.json")
    return target


def latest_attempt(root: Path, run_id: str, stage: str) -> Path:
    pointer = json.loads((root / "stages" / stage / "latest.json").read_text(encoding="utf-8"))
    target = root / pointer["path"]
    if not target.resolve().is_relative_to(root.resolve()):
        raise ValueError("ATTEMPT_PATH_ESCAPE")
    if pointer["run_id"] != run_id or pointer["stage"] != stage:
        raise ValueError("ATTEMPT_IDENTITY_MISMATCH")
    if hashlib.sha256(target.read_bytes()).hexdigest() != pointer["sha256"]:
        raise ValueError("ATTEMPT_HASH_MISMATCH")
    return target


def reap_child(child, *, timeout=15):
    """Use only the Popen-owned handle; preserve both streams and cleanup failures."""
    errors = []
    stdout = stderr = ""
    try:
        if child.poll() is None:
            child.terminate()
        stdout, stderr = child.communicate(timeout=timeout)
    except Exception as error:
        errors.append(repr(error))
        try:
            child.kill()
            stdout, stderr = child.communicate(timeout=timeout)
        except Exception as final:
            errors.append(repr(final))
            if isinstance(final, subprocess.TimeoutExpired):
                stdout, stderr = final.output or "", final.stderr or ""
    return {"pid": child.pid, "returncode": child.returncode,
            "stdout": stdout, "stderr": stderr, "cleanup_errors": errors,
            "reaped": child.returncode is not None}


def snapshot_matches(snapshot: Path, repo: Path) -> bool:
    """Match the builder's product-runtime inventory, including additions and deletions.

    The snapshot pins what the wheel and the installed bundle are built from. Work-order
    tooling, tests and documents may move on while that candidate is still being prepared,
    and the recorded full inventory keeps those names visible for readback.
    """
    try:
        inventory = json.loads((snapshot / "input-inventory.json").read_text(encoding="utf-8"))
        from marvd_mcp.qualification.source_identity import is_execution_input, source_manifest
        manifest = source_manifest(repo)
        expected_inventory = {name: sha256 for name, sha256 in inventory.items()
                              if is_execution_input(name)}
        current = {row["path"]: row["sha256"] for row in manifest["files"]
                   if is_execution_input(row["path"])}
        if not expected_inventory or current != expected_inventory:
            return False
        # Every copied byte stays accounted for; only the repo-side comparison is limited
        # to the product runtime, because tooling and documents may move on.
        for name, expected in inventory.items():
            for root in ((repo, snapshot) if is_execution_input(name) else (snapshot,)):
                path = root / name
                if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
                    return False
                if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
                    return False
        return True
    except (OSError, ValueError, TypeError, subprocess.CalledProcessError):
        return False


def sealed_runtime_identity(path: Path, *, repo: Path, deployment: Path) -> dict:
    """Validate the exact installation tuple and its source/authority inputs before launch."""
    from marvd_mcp.qualification.source_identity import (content_digest, source_manifest,
                                                        require_same_execution_inputs)
    record = json.loads(path.read_text(encoding="utf-8"))
    keys = ("schema_version", "source_commit", "source_content_manifest_sha256",
            "execution_inputs_sha256", "lockfile_sha256", "runtime_fingerprint",
            "wheel", "bundle", "deployment", "import_observation")
    if content_digest({key: record[key] for key in keys}) != record["candidate_id"]:
        raise ValueError("SEALED_RUNTIME_DIGEST_MISMATCH")
    root = path.parent.resolve()
    for key in ("wheel", "bundle", "deployment"):
        ref = record[key]
        target = root / ref["path"]
        if not target.resolve().is_relative_to(root) or target.is_symlink():
            raise ValueError("SEALED_RUNTIME_PATH_ESCAPE")
        raw = target.read_bytes()
        if len(raw) != ref["size"] or hashlib.sha256(raw).hexdigest() != ref["sha256"]:
            raise ValueError("SEALED_RUNTIME_COMPONENT_CHANGED:" + key)
    if (root / record["deployment"]["path"]).resolve() != deployment.resolve():
        raise ValueError("SEALED_RUNTIME_DIFFERENT_INSTALLATION")
    source = json.loads((root / "SOURCE_MANIFEST.json").read_text(encoding="utf-8"))
    inputs = json.loads((root / "EXECUTION_INPUT_MANIFEST.json").read_text(encoding="utf-8"))
    # Documentation prose may change while this candidate runs; executable inputs may not.
    record["documentation_delta"] = require_same_execution_inputs(source, source_manifest(repo))
    if (source["content_sha256"] != record["source_content_manifest_sha256"]
            or content_digest(inputs["files"]) != inputs["content_sha256"]
            or inputs["content_sha256"] != record["execution_inputs_sha256"]):
        raise ValueError("SEALED_EXECUTION_INPUT_MISMATCH")
    from marvd_mcp.qualification.source_identity import is_execution_input
    source_paths = {entry["path"] for entry in source["files"]}
    # The repo keeps only the product runtime authoritative; every other sealed source input
    # is read from the build snapshot the candidate was actually made from.
    snapshot = Path(json.loads((root / "CANDIDATE_BUILD.json").read_text(encoding="utf-8"))["snapshot"])
    for ref in inputs["files"]:
        if ref["path"] in source_paths:
            base = repo if is_execution_input(ref["path"]) else snapshot
        else:
            base = root
        target = base / ref["path"]
        if not target.resolve().is_relative_to(base.resolve()) or target.is_symlink():
            raise ValueError("SEALED_INPUT_PATH_ESCAPE")
        raw = target.read_bytes()
        if len(raw) != ref["size"] or hashlib.sha256(raw).hexdigest() != ref["sha256"]:
            raise ValueError("SEALED_INPUT_CHANGED:" + ref["path"])
    return record
