"""Final closeout seal phase."""

from __future__ import annotations

import hashlib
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


def seal_qt_dependencies(deployment_path, destination):
    from marvd_mcp.shared.bootstrap import (
        bundled_profile,
        executable_version_resource,
        verify_bundle,
    )
    from marvd_mcp.shared.codec import canonical_bytes
    from marvd_mcp.shared.config_codec import compute_config_digest, load_bridge_config

    deployment = read(deployment_path)
    config = load_bridge_config(deployment["sidecar_path"])
    bundle = Path(deployment["bundle_root"])
    if (
        deployment["config_sha256"] != compute_config_digest(config)
        or deployment["bundle_id"] != config["plugin_bundle_sha256"]
    ):
        raise ValueError("QT_DEPLOYMENT_IDENTITY_MISMATCH")
    manifest = verify_bundle(bundle, deployment["bundle_id"])
    if bundled_profile(manifest)["version"] != 4:
        raise ValueError("QT_V4_DEPLOYMENT_REQUIRED")
    shim_name = "dependencies/qt/python3.dll"
    shim = bundle / shim_name
    if shim_name not in manifest["files"] or not (
        executable_version_resource(shim) or ""
    ).startswith("3.11."):
        raise ValueError("QT_PYTHON_STABLE_ABI_DLL_REQUIRED")
    data = shim.read_bytes()
    if hashlib.sha256(data).hexdigest() != manifest["files"][shim_name]:
        raise ValueError("QT_SHIM_CHANGED_DURING_SEAL")
    destination.mkdir(parents=True, exist_ok=False)
    result = {}
    for key, filename, payload in (
        ("qt_bundle_manifest", "manifest.json", canonical_bytes(manifest)),
        ("python_stable_abi_dll", "python3.dll", data),
    ):
        path = destination / filename
        with path.open("xb") as stream:
            stream.write(payload)
        result[key] = str(path)
        result[key + "_sha256"] = hashlib.sha256(payload).hexdigest()
    return result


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
    qt_inputs = {}
    if args.with_qt:
        qt_inputs = seal_qt_dependencies(args.qt_deployment, root / "qt-execution-inputs")
        if policy is not None:
            from scripts.verify_final_installation import sealed_qt_dependencies

            sealed_qt_dependencies(qt_inputs, read(root / "execution-inputs/runtime.json"))
        external_inputs.extend(
            file_reference(Path(qt_inputs[key]), root)
            for key in ("qt_bundle_manifest", "python_stable_abi_dll")
        )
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
    result.update(qt_inputs)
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
