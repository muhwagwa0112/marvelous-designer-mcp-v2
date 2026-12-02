"""Prepare one isolated source worktree from the pinned completion packages.

Run explicitly from a local checkout containing this package. This script does
not install, activate, launch, test, commit, push, change dependencies, or fetch.
It applies only the manifest's exact patches and copies its exact new modules.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from pathlib import Path, PurePosixPath


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def git(repository, *arguments):
    result = subprocess.run(
        ["git", "-C", str(repository), *arguments],
        check=True,
        capture_output=True,
        shell=False,
    )
    return result.stdout


def relative(value):
    path = PurePosixPath(value)
    require(
        type(value) is str
        and value
        and not path.is_absolute()
        and ".." not in path.parts
        and "\\" not in value
        and ":" not in value,
        "ASSEMBLY_RELATIVE_PATH_REQUIRED",
    )
    return path.as_posix()


def checksum(value):
    return hashlib.sha256(value).hexdigest()


def assemble(repository, destination, *, source_ref, manifest_path):
    repository, destination = Path(repository).resolve(), Path(destination).resolve()
    require(not destination.exists(), "ASSEMBLY_FRESH_DESTINATION_REQUIRED")
    require(
        type(source_ref) is str
        and source_ref
        and not source_ref.startswith("-")
        and "\n" not in source_ref,
        "ASSEMBLY_COMMIT_REFERENCE_REQUIRED",
    )
    manifest = json.loads(Path(manifest_path).read_bytes())
    require(
        manifest["contract"] == "md_completion_source_assembly_v1",
        "ASSEMBLY_MANIFEST_CONTRACT_CHANGED",
    )
    commit = git(repository, "rev-parse", "--verify", source_ref + "^{commit}").decode().strip()
    # Inspect only files touched by the patches. Unrelated commits are retained.
    for entry in manifest["base_files"]:
        path = relative(entry["path"])
        actual = git(repository, "rev-parse", commit + ":" + path).decode().strip()
        require(actual == entry["blob_sha"], "ASSEMBLY_BASE_FILE_CHANGED:" + path)
    payloads = {}
    for entry in [*manifest["patches"], *manifest["modules"]]:
        path = relative(entry["source"])
        raw = git(repository, "show", commit + ":" + path)
        require(checksum(raw) == entry["sha256"], "ASSEMBLY_PACKAGE_FILE_CHANGED:" + path)
        payloads[path] = raw
    targets = [relative(entry["target"]) for entry in manifest["modules"]]
    require(len(targets) == len(set(targets)), "ASSEMBLY_DUPLICATE_MODULE_TARGET")
    for path in targets:
        result = subprocess.run(
            ["git", "-C", str(repository), "cat-file", "-e", commit + ":" + path],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            shell=False,
        )
        require(result.returncode != 0, "ASSEMBLY_EXISTING_TARGET_REQUIRES_EXPLICIT_PATCH:" + path)
    git(repository, "worktree", "add", "--detach", str(destination), commit)
    applied = []
    try:
        # Stage modules first, including files that a later patch intentionally
        # extends. Each target is fresh; no existing implementation is replaced.
        for entry in manifest["modules"]:
            target = destination / relative(entry["target"])
            require(
                not target.exists() and not target.is_symlink(), "ASSEMBLY_TARGET_ALREADY_EXISTS"
            )
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as stream:
                stream.write(payloads[entry["source"]])
        for entry in manifest["patches"]:
            source = destination / relative(entry["source"])
            # Source is the commit's tracked package, already hash checked.
            git(destination, "apply", str(source))
            applied.append(entry["source"])
    except BaseException as error:
        # Keep this isolated worktree for a concrete fix. Never remove or reset
        # the caller's checkout, or reapply a partially completed patch batch.
        raise RuntimeError(
            json.dumps(
                {
                    "reason_code": "ASSEMBLY_INCOMPLETE",
                    "worktree": str(destination),
                    "applied_patches": applied,
                    "next_action": "inspect the named failure in this isolated worktree",
                    "error_type": type(error).__name__,
                }
            )
        ) from error
    return {
        "state": "source_assembled",
        "source_commit": commit,
        "worktree": str(destination),
        "modules": targets,
        "applied_patches": applied,
        "installation_performed": False,
        "runtime_started": False,
        "quality_verdict": None,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", type=Path, required=True)
    parser.add_argument("--destination", type=Path, required=True)
    parser.add_argument("--source-ref", default="HEAD")
    parser.add_argument(
        "--manifest", type=Path, default=Path(__file__).with_name("integration_manifest.json")
    )
    args = parser.parse_args()
    print(
        json.dumps(
            assemble(
                args.repository,
                args.destination,
                source_ref=args.source_ref,
                manifest_path=args.manifest,
            ),
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
