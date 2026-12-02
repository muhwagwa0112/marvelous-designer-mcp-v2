"""Final closeout seal phase."""

from __future__ import annotations

import sys
import uuid
from pathlib import Path

from marvd_mcp.qualification.source_identity import (
    execution_inputs,
    file_reference,
    require_same_content,
    source_manifest,
)
from scripts.closeout_common import (
    REPO,
    command,
    read,
    write,
)


def seal(args):
    root = args.output_root
    source = source_manifest(REPO)
    if source["working_tree_dirty"]:
        raise ValueError("COMMIT_OWNED_SOURCE_BEFORE_FINAL_SEAL")
    write(root / "SOURCE_MANIFEST.json", source)
    external_inputs = []
    scope_reference = root / "surface-inventory/SURFACE_MATRIX.json"
    if not scope_reference.is_file():
        raise ValueError("INVENTORY_REQUIRED_BEFORE_SEAL")
    external_inputs.append(file_reference(scope_reference, root))
    policy = None
    if args.runtime_manifest:
        from scripts.prepare_final_policy import prepare_policy

        policy = prepare_policy(
            args.runtime_manifest, root / "execution-inputs", with_qt=args.with_qt
        )
        external_inputs += [
            {**ref, "path": "execution-inputs/" + ref["path"]} for ref in policy["external_inputs"]
        ]
    write(root / "EXECUTION_INPUT_MANIFEST.json", execution_inputs(source, external_inputs))
    label = "final-" + uuid.uuid4().hex[:8]
    built = command(
        root,
        "build",
        [
            sys.executable,
            str(REPO / "scripts/build_candidate.py"),
            label,
            "--environment-root",
            str(args.environment_root),
            "--extra",
            "usd",
            *(["--extra", "qt"] if args.with_qt else []),
        ],
    )
    if built["returncode"] != 0:
        return 1
    snapshot = Path((REPO / "artifacts/next-candidate-path.txt").read_text(encoding="utf-8"))
    result = read(snapshot / "build-result.json")
    require_same_content(source, source_manifest(REPO))
    result["source_commit"] = source["source_commit"]
    if policy is not None:
        result["artifact_roots"] = policy["artifact_roots"]
        result["policy_unresolved"] = policy["unresolved"]
    for key, name in (
        ("bindings_sha256", "bindings.json"),
        ("domain_profiles_sha256", "domain-profiles.json"),
    ):
        if (root / "execution-inputs" / name).is_file():
            result[key] = file_reference(root / "execution-inputs" / name, root)["sha256"]
    write(root / "CANDIDATE_BUILD.json", result)
    return 0
