"""Read back a candidate ZIP and apply its patch to the named baseline."""

from __future__ import annotations

import io
import subprocess
import zipfile
from pathlib import Path

from .evidence_export import verify_index
from .source_identity import file_reference


def verify_payload(
    *,
    repo: Path,
    archive_path: Path,
    destination: Path,
    baseline: str,
    source: dict,
    evidence_index: dict,
):
    destination.mkdir(parents=True, exist_ok=False)
    with zipfile.ZipFile(archive_path) as archive:
        if archive.testzip() is not None:
            raise ValueError("ZIP_CRC_MISMATCH")
        for name in archive.namelist():
            target = destination / name
            if not target.resolve().is_relative_to(destination.resolve()):
                raise ValueError("ZIP_PATH_ESCAPE")
        archive.extractall(destination)
    for ref in source["files"]:
        if file_reference(destination / "source" / ref["path"], destination / "source") != ref:
            raise ValueError("DELIVERED_SOURCE_MISMATCH:" + ref["path"])
    portable = verify_index(destination / "evidence", evidence_index)
    base_root = destination / "patch-application"
    base_root.mkdir()
    raw = subprocess.check_output(["git", "archive", "--format=zip", baseline], cwd=repo)
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        archive.extractall(base_root)
    subprocess.run(["git", "init", "-q", str(base_root)], check=True, capture_output=True)
    patch = destination / "evidence/changes.patch"
    results = []
    for argv in (["git", "apply", "--check", str(patch)], ["git", "apply", str(patch)]):
        result = subprocess.run(argv, cwd=base_root, capture_output=True, text=True)
        results.append(
            {
                "argv": argv,
                "returncode": result.returncode,
                "stdout": result.stdout,
                "stderr": result.stderr,
            }
        )
        if result.returncode:
            raise ValueError("PATCH_APPLICATION_FAILED:" + result.stderr)
    tree = subprocess.check_output(
        ["git", "ls-tree", "-r", "--full-tree", "HEAD"], cwd=repo, text=True
    )
    expected = {line.split("\t", 1)[1]: line.split()[2] for line in tree.splitlines()}
    names = [ref["path"] for ref in source["files"]]
    checked = subprocess.run(
        ["git", "hash-object", "--stdin-paths"],
        cwd=base_root,
        input="\n".join(names) + "\n",
        text=True,
        capture_output=True,
        check=True,
    ).stdout.splitlines()
    if len(checked) != len(names) or any(
        expected.get(n) != sha for n, sha in zip(names, checked, strict=False)
    ):
        raise ValueError("PATCH_RESULT_DOES_NOT_MATCH_SOURCE_COMMIT")
    return {
        "payload_readback_verified": True,
        "source_files_checked": len(names),
        "patch_applied_to": baseline,
        "patch_commands": results,
        "portable_evidence": portable,
        "scope": "source/install/evidence payload; generated report added after readback",
    }
