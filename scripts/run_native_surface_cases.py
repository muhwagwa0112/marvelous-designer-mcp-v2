"""F06 inventory and opt-in owned-candidate orchestration. Default is offline.

The input JSON supplies deployment/fixture identities and installed profile inputs,
never success flags, shell commands or replacement observers. --execute is for the
lead's serial native run only. Existing native scripts retain their own guards.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import sys
import time
import traceback
from contextvars import ContextVar
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from marvd_mcp.qualification.surface_scope import (
    SCENARIOS,
    build_matrix,
    evaluate_observations,
    observations_from_runs,
    qualify_surface_proof,
    surface_exit_code,
    update_surface_evidence,
)

REPO = Path(__file__).resolve().parents[1]
_ATTEMPTS = ContextVar("surface_attempt_scope", default=None)
_KNOWN_NOT_RUN = frozenset(
    {
        "NOT_RUN_PROFILE_INPUT_MISSING",
        "NOT_RUN_INSTALLED_PROFILE_MISSING",
        "NOT_RUN_PROTECTED_STATE",
    }
)


def _safe_not_run(error, scope):
    leaves = []

    def collect(value):
        if isinstance(value, BaseExceptionGroup):
            for child in value.exceptions:
                collect(child)
        else:
            leaves.append(value)

    collect(error)
    return (
        not scope["mutation_calls_attempted"]
        and not scope["unsafe_native_outcome"]
        and bool(leaves)
        and all(
            isinstance(e, ValueError) and str(e).split(":", 1)[0] in _KNOWN_NOT_RUN for e in leaves
        )
    )


def _unsafe_effect(value):
    if isinstance(value, dict):
        return value.get("effect_state") in {"partial", "unknown"} or any(
            _unsafe_effect(v) for v in value.values()
        )
    return isinstance(value, list) and any(_unsafe_effect(v) for v in value)


def inputs_from_native_run(repo, sealed_root, driver_run_root, runtime_manifest_path):
    if __package__:
        from .native_surface_inputs import inputs_from_native_run as build
    else:
        from native_surface_inputs import inputs_from_native_run as build
    return build(repo, sealed_root, driver_run_root, runtime_manifest_path)


BROKER_SCENARIO_DOMAINS = {
    "outline": "recipe",
    "sewing": "recipe",
    "recording": "animation",
    "project": "export",
    "advanced_panel": "advanced",
    "garment": "recipe",
    "arrangement": "recipe",
}
DIRECT_SCRIPT_GAPS = {}


def inventory_surface(repo, scope_lock, output_root, surface_scope=None):
    """Synchronous F09 API; creates an exclusive output directory, no native calls.

    scope_lock/surface_scope accept JSON paths or decoded dictionaries. The returned
    source digest describes this inventory's inputs, not the final F03 candidate seal.
    """
    locked = scope_lock if isinstance(scope_lock, dict) else read(scope_lock)
    surface = (
        locked["surface"]
        if surface_scope is None
        else surface_scope
        if isinstance(surface_scope, dict)
        else read(surface_scope)
    )
    root = Path(output_root).resolve()
    root.mkdir(parents=True, exist_ok=False)
    write(root / "scope-lock-input.json", locked)
    write(root / "surface-scope-input.json", surface)
    matrix = asyncio.run(inventory(Path(repo).resolve(), root, locked, surface))
    return {
        "matrix": matrix,
        "matrix_path": str(root / "SURFACE_MATRIX.json"),
        "scope_delta_path": str(root / "scope-delta.json"),
        "output_root": str(root),
        "source_manifest_sha256": file_identity(root / "source-inputs.json")["sha256"],
    }


def read(path):
    from marvd_mcp.shared.codec import loads

    return loads(Path(path).read_bytes())


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, ensure_ascii=False, allow_nan=False)


def file_identity(path):
    data = Path(path).read_bytes()
    return {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}


async def inventory(repo, root, locked, surface):
    from mcp.shared.memory import create_connected_server_and_client_session

    from marvd_mcp.bootstrap import create_offline_runtime
    from marvd_mcp.evidence import PROFILE_CASES
    from marvd_mcp.server import create_server

    context = create_offline_runtime(root / "offline-state")
    server = create_server(context)
    try:
        async with create_connected_server_and_client_session(server) as client:
            listed = await client.list_tools()
            tools = [tool.name for tool in listed.tools]
            write(root / "tools-list.json", listed.model_dump(mode="json"))
    finally:
        server.close()
        context.close()
    # Authority inputs are recorded too, even though they live under docs/data.
    paths = [
        "src/marvd_mcp/server.py",
        "src/marvd_mcp/evidence.py",
        "src/marvd_mcp/native_profiles.py",
        "src/marvd_mcp/domain_runtime.py",
        "src/marvd_mcp/qualification/surface_scope.py",
        "scripts/run_native_surface_cases.py",
        "tests/test_final_surface_scope.py",
        "src/marvd_mcp/data/work_order_acceptance_cases.json",
        "src/marvd_mcp/data/official_api_manifest.json",
        "docs/remaining_work_20260923/ACCEPTANCE_CASES.json",
        "uv.lock",
    ]
    paths += ["scripts/" + s["script"] for s in SCENARIOS if "script" in s]
    paths.append("scripts/native_surface_evidence.py")
    paths.append("scripts/native_surface_inputs.py")
    paths.append("src/marvd_mcp/broker/worker.py")
    paths.append("tests/test_final_surface_inspections.py")
    paths.extend(["src/marvd_mcp/domain_services.py", "src/marvd_mcp/workflows/final_scenarios.py"])
    paths.extend(
        [
            "src/marvd_mcp/advanced_primitive_profiles.py",
            "src/marvd_mcp/shared/advanced_primitives.py",
            "src/marvd_mcp/workflows/advanced_scenarios.py",
            "plugin/marvd_mcp_v3.py",
            "tests/test_final_advanced_primitives.py",
        ]
    )
    identities = {path: file_identity(repo / path) for path in paths}
    for name, value in (("inherited-scope-lock", locked), ("surface-scope", surface)):
        encoded = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False).encode(
            "utf-8"
        )
        identities[name] = {"sha256": hashlib.sha256(encoded).hexdigest(), "size": len(encoded)}
    write(root / "source-inputs.json", identities)
    source_hash = file_identity(root / "source-inputs.json")["sha256"]
    matrix = build_matrix(
        locked=locked,
        tools=tools,
        profiles={name: sorted(cases) for name, cases in PROFILE_CASES.items()},
        acceptance=read(repo / paths[7]),
        remaining=read(repo / paths[9]),
        surface=surface,
        official=read(repo / paths[8]),
        source_manifest_sha256=source_hash,
        original_catalog_sha256=identities[paths[7]]["sha256"],
    )
    write(root / "SURFACE_MATRIX.json", matrix)
    write(root / "scope-delta.json", matrix["scope_delta"])
    return matrix


def checked_file(entry, *, owned_root=None):
    if type(entry) is not dict or set(entry) != {"path", "sha256"}:
        raise ValueError("HASH_BOUND_FILE_REQUIRED")
    path = Path(entry["path"]).resolve(strict=True)
    if owned_root is not None and not path.is_relative_to(owned_root.resolve(strict=True)):
        raise ValueError("FIXTURE_OUTSIDE_OWNED_ROOT")
    if file_identity(path)["sha256"] != entry["sha256"]:
        raise ValueError("INPUT_HASH_CHANGED:" + str(path))
    return path


def checked_artifact_file(entry, artifact_roots, *, sealed_manifest, sealed_root):
    """Require the pinned asset under actual deployment artifact roots, not private state."""
    path = checked_file(entry)
    roots = tuple(Path(root).resolve(strict=True) for root in artifact_roots)
    if not roots or not any(path.is_relative_to(root) for root in roots):
        raise ValueError("SURFACE_ASSET_OUTSIDE_DEPLOYMENT_ARTIFACT_ROOTS")
    from marvd_mcp.qualification.source_identity import content_digest

    files = sealed_manifest["files"]
    if content_digest(files) != sealed_manifest.get("content_sha256"):
        raise ValueError("SURFACE_EXECUTION_MANIFEST_INVALID")
    base = Path(sealed_root).resolve(strict=True)
    matches = [
        ref
        for ref in files
        if not Path(ref["path"]).is_absolute() and (base / ref["path"]).resolve() == path
    ]
    if (
        len(matches) != 1
        or matches[0]["sha256"] != entry["sha256"]
        or matches[0]["size"] != path.stat().st_size
    ):
        raise ValueError("SURFACE_ASSET_NOT_BOUND_TO_SEALED_INPUTS")
    return path


def qualify_recorded_surface(inputs, repo, *, expected_run_id=None):
    """Read-only original-host qualification; never launch MD or grant live ownership.

    Accept the producer replay-inputs.json path or decoded dictionary. Original-host
    signed surface_capture and all indexed file hashes are mandatory before trusting
    any stage_bindings. Native receipt authenticity and semantics are checked separately.
    The existing install secret is read locally and never copied into output artifacts.
    """
    import stat
    from pathlib import PurePosixPath

    from marvd_mcp.qualification.native_evidence import NativeValidationContext
    from marvd_mcp.qualification.source_identity import (
        content_digest,
        require_same_content,
        source_manifest,
    )
    from marvd_mcp.shared.command_v4 import parse_strict_json
    from marvd_mcp.shared.config_codec import compute_config_digest, load_bridge_config, read_secret
    from marvd_mcp.shared.protocol import InstanceIdentity

    if isinstance(inputs, (str, Path)):
        inputs = read(inputs)

    runtime = parse_strict_json(checked_file(inputs["runtime_manifest"]).read_bytes())
    unsigned_runtime = {k: v for k, v in runtime.items() if k != "candidate_id"}
    if (
        content_digest(unsigned_runtime) != runtime["candidate_id"]
        or runtime["candidate_id"] != inputs["candidate_id"]
    ):
        raise ValueError("SURFACE_CANDIDATE_SEAL_INVALID")
    expected_source = parse_strict_json(checked_file(inputs["source_manifest"]).read_bytes())
    actual_source = source_manifest(Path(repo))
    require_same_content(expected_source, actual_source)
    if __package__:
        from .native_surface_evidence import verify_execution_inputs
    else:
        from native_surface_evidence import verify_execution_inputs
    if (
        runtime["source_commit"] != actual_source["source_commit"]
        or runtime["source_content_manifest_sha256"] != actual_source["content_sha256"]
        or runtime["execution_inputs_sha256"] != verify_execution_inputs(inputs, actual_source)
    ):
        raise ValueError("SURFACE_SEALED_SOURCE_BINDING_MISMATCH")
    deployment_path = checked_file(inputs["deployment"])
    if file_identity(deployment_path)["sha256"] != runtime["deployment"]["sha256"]:
        raise ValueError("SURFACE_DEPLOYMENT_BINDING_MISMATCH")
    deployment = read(deployment_path)
    config = load_bridge_config(deployment["sidecar_path"])
    secret = read_secret(config)
    export_root = Path(inputs["surface_evidence_root"]).resolve(strict=True)

    def read_capture_file(name):
        if (
            type(name) is not str
            or not name
            or "\\" in name
            or ":" in name
            or PurePosixPath(name).is_absolute()
            or any(p in {"", ".", ".."} for p in name.split("/"))
        ):
            raise ValueError("SURFACE_EVIDENCE_PATH_ESCAPE")
        path = export_root
        for part in name.split("/"):
            path /= part
            info = path.lstat()
            if path.is_symlink() or getattr(info, "st_file_attributes", 0) & getattr(
                stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400
            ):
                raise ValueError("SURFACE_EVIDENCE_LINK_REFUSED")
        if not path.is_file() or not path.resolve().is_relative_to(export_root):
            raise ValueError("SURFACE_EVIDENCE_PATH_ESCAPE")
        return path.read_bytes()

    if "surface_capture" not in inputs:
        raise ValueError("SURFACE_SIGNED_CAPTURE_REQUIRED")
    if __package__:
        from .native_surface_evidence import verify_capture_publication
    else:
        from native_surface_evidence import verify_capture_publication
    expected = {
        k: runtime[k]
        for k in (
            "candidate_id",
            "source_commit",
            "source_content_manifest_sha256",
            "execution_inputs_sha256",
            "runtime_fingerprint",
        )
    }
    expected["authority_root"] = inputs["authority_root"]
    if expected_run_id is not None or inputs.get("surface_run_id"):
        expected["run_id"] = expected_run_id or inputs["surface_run_id"]
    publication, proof, pin, verified_bytes = verify_capture_publication(
        checked_file(inputs["surface_capture"]).read_bytes(),
        secret=secret,
        expected_identity=expected,
        read_evidence=read_capture_file,
    )
    for key, field in (
        ("surface_proof", "proof_file_ref"),
        ("surface_validation", "validation_file_ref"),
    ):
        if (
            key in inputs
            and checked_file(inputs[key]).read_bytes() != verified_bytes[publication[field]["path"]]
        ):
            raise ValueError("SURFACE_CAPTURE_INPUT_REF_MISMATCH:" + key)
    if expected_run_id is not None and pin["run_id"] != expected_run_id:
        raise ValueError("SURFACE_CURRENT_RUN_MISMATCH")
    for key in (
        "candidate_id",
        "source_commit",
        "source_content_manifest_sha256",
        "execution_inputs_sha256",
        "runtime_fingerprint",
    ):
        if pin.get(key) != runtime[key]:
            raise ValueError("SURFACE_TRUSTED_CONTEXT_MISMATCH:" + key)
    if pin["instance"] is None:
        from marvd_mcp.qualification.surface_scope import SURFACE_CASE_STAGES

        return {
            case: {
                "status": "UNQUALIFIED",
                "authenticity_verified": False,
                "observations_passed": False,
                "capture_authenticated": True,
                "native_executed_now": False,
                "reason": "NO_CURRENT_RUN_AUTHENTICATED_NATIVE_INSTANCE",
            }
            for case in SURFACE_CASE_STAGES
        }
    instance = InstanceIdentity.from_mapping(pin["instance"])
    launch = read(checked_file(inputs["launch_receipt"]))
    if any(
        launch.get(k) != v
        for k, v in {
            "pid": instance.pid,
            "creation_time": instance.process_created_at,
            "exe_sha256": instance.executable_identity,
            "candidate_id": runtime["candidate_id"],
        }.items()
    ):
        raise ValueError("SURFACE_ORIGINAL_LAUNCH_MISMATCH")
    if pin["authority_root"] != inputs["authority_root"]:
        raise ValueError("SURFACE_AUTHORITY_ROOT_MISMATCH")
    config_hash = compute_config_digest(config)
    for stages in pin["stage_bindings"].values():
        for commands in stages.values():
            if any(c["config_sha256"] != config_hash for c in commands):
                raise ValueError("SURFACE_INSTALLED_CONFIG_CHANGED")
    context = NativeValidationContext(
        run_id=pin["run_id"],
        candidate_id=runtime["candidate_id"],
        source_commit=runtime["source_commit"],
        runtime_fingerprint=runtime["runtime_fingerprint"],
        instance=instance,
        authority_root=pin["authority_root"],
        secret=secret,
        source_content_manifest_sha256=runtime["source_content_manifest_sha256"],
        execution_inputs_sha256=runtime["execution_inputs_sha256"],
        command_sha256_by_case=pin["command_sha256_by_case"],
    )
    cases = qualify_surface_proof(
        proof,
        context=context,
        stage_bindings=pin["stage_bindings"],
        read_evidence=verified_bytes.__getitem__,
    )
    for case in cases.values():
        case["evidence_export_root"] = str(export_root)
        case.update(
            capture_authenticated=True,
            execution_origin="recorded_replay",
            native_executed_now=False,
        )
    return cases


def preserve_qualified_evidence(cases, output_root):
    """Copy only verified public proof bytes; keep refs export-root relative."""
    for case in cases.values():
        if not case.get("evidence"):
            continue
        source_root = Path(case["evidence_export_root"]).resolve(strict=True)
        for ref in case["evidence"]:
            source = (source_root / ref["path"]).resolve(strict=True)
            if not source.is_relative_to(source_root):
                raise ValueError("SURFACE_EVIDENCE_COPY_ESCAPE")
            raw = source.read_bytes()
            if len(raw) != ref["size"] or hashlib.sha256(raw).hexdigest() != ref["sha256"]:
                raise ValueError("SURFACE_EVIDENCE_CHANGED_BEFORE_COPY")
            relative = "qualified-evidence/" + ref["path"]
            target = output_root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                if target.read_bytes() != raw:
                    raise ValueError("SURFACE_EVIDENCE_COPY_CONFLICT")
            else:
                with target.open("xb") as stream:
                    stream.write(raw)
            ref["path"] = relative
        case["evidence_export_root"] = "."


def require_live_candidate(inputs):
    """A saved owned=true flag cannot confer authority on a current process."""
    from marvd_mcp.qualification.host_runner import discover_host, select_owned_host

    launch_path = checked_file(inputs["launch_receipt"])
    launch = read(launch_path)
    if not inputs.get("candidate_id") or launch.get("candidate_id") != inputs["candidate_id"]:
        raise ValueError("CANDIDATE_LAUNCH_MISMATCH")
    observed = discover_host(receipt_root=launch_path.parent)
    selection = select_owned_host(observed["instances"], [launch])
    if selection["status"] != "owned" or selection["pid"] != inputs["pid"]:
        raise ValueError("NOT_RUN_PROTECTED_STATE:" + str(selection.get("reason_code")))
    checked_file(inputs["deployment"])
    return selection


def command_for(scenario, inputs, output_root, repo):
    common = [
        "--deployment",
        str(checked_file(inputs["deployment"])),
        "--pid",
        str(inputs["pid"]),
        "--output-root",
        str(output_root),
        "--execute",
    ]
    if "script" not in scenario:
        raise ValueError("SCENARIO_USES_MCP_ADAPTER")
    command = [sys.executable, str(repo / "scripts" / scenario["script"]), *common]
    if "fixture" in scenario:
        entry = inputs["fixtures"][scenario["fixture"]]
        fixture = checked_file(entry, owned_root=Path(inputs["owned_root"]))
        command += ["--fixture", str(fixture), "--fixture-sha256", entry["sha256"]]
    if scenario["id"] == "outline":
        recipe = checked_file(inputs["recipe"], owned_root=Path(inputs["owned_root"]))
        command += ["--recipe-json", str(recipe), "--profile-id", inputs["outline_profile"]]
    return command


async def settled_call(client, tool, arguments, journal):
    """One submission, bounded observation; never replay a timed-out mutation."""
    scope = _ATTEMPTS.get()
    kind = (
        "read"
        if tool
        in {
            "md_scene_inspect",
            "md_geometry_inspect",
            "md_simulation_inspect",
            "md_internal_records",
        }
        else "local"
        if tool == "md_pattern_from_image" and arguments.get("action") != "commit"
        else "mutation"
    )
    if scope is not None:
        scope[kind + "_calls_attempted"] += 1
    entry = {
        "tool": tool,
        "arguments": arguments,
        "attempt_scope": kind,
        "response_received": False,
    }
    journal.append(entry)  # Retain the attempted call even when await raises.
    response = await client.call_tool(tool, arguments)
    result = response.structuredContent or json.loads(response.content[0].text)
    entry.update(response=result, response_received=True)
    if scope is not None:
        scope["unsafe_native_outcome"] |= _unsafe_effect(result)
    if response.isError:
        raise ValueError("MCP_TOOL_ERROR:" + json.dumps(result, ensure_ascii=False))
    if not isinstance(result, dict):
        raise ValueError("MCP_RESULT_OBJECT_REQUIRED")
    job_id = result.get("job_id")
    if job_id is None:
        return result
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        if scope is not None:
            scope["control_calls_attempted"] += 1
        status = await client.call_tool("md_broker_status", {"job_id": job_id})
        row = status.structuredContent or json.loads(status.content[0].text)
        if scope is not None:
            scope["unsafe_native_outcome"] |= _unsafe_effect(row)
        state = row.get("state", (row.get("job") or {}).get("state"))
        if state in {"completed", "failed", "cancelled", "unknown"}:
            journal.append({"job_id": job_id, "terminal": row})
            if state != "completed":
                raise ValueError("BROKER_TERMINAL:" + json.dumps(row, ensure_ascii=False))
            return row.get("result", (row.get("job") or {}).get("result", row))
        await asyncio.sleep(0.1)
    raise TimeoutError("BROKER_JOB_UNSETTLED_NO_REPLAY:" + str(job_id))


async def run_mcp_scenario(scenario, inputs, root):
    from datetime import timedelta

    from mcp.shared.memory import create_connected_server_and_client_session

    from marvd_mcp.bootstrap import create_v3_runtime
    from marvd_mcp.server import create_server

    context = create_v3_runtime(checked_file(inputs["deployment"]))
    server = create_server(context)
    journal = []
    try:
        if context.bridge.profile_version != 4:
            raise ValueError("OWNED_CANDIDATE_V4_REQUIRED")
        context.bridge.verify_authority_root()
        configured = inputs.get("profiles", {}).get(scenario["id"])
        if configured is None:
            raise ValueError("NOT_RUN_PROFILE_INPUT_MISSING:" + scenario["id"])
        if not isinstance(configured, dict):
            raise ValueError("PROFILE_INPUT_INVALID:" + scenario["id"])
        payload = configured.get("payload")
        if not isinstance(payload, dict):
            raise ValueError("PROFILE_PAYLOAD_INVALID:" + scenario["id"])
        if scenario["id"] == "image_pattern" or "recipe_profile" in payload:
            recipe_profile = payload["recipe_profile"]
            if recipe_profile not in context.bridge.domain_profiles.get("recipe", {}):
                raise ValueError("NOT_RUN_INSTALLED_PROFILE_MISSING:recipe:" + str(recipe_profile))
        if scenario["id"] != "image_pattern":
            from marvd_mcp.workflows.final_scenarios import FINAL_SCENARIOS

            if configured["profile_id"] in FINAL_SCENARIOS:
                scenario = {**scenario, "domain": "recipe"}
            elif configured["profile_id"] not in context.bridge.domain_profiles.get(
                scenario["domain"], {}
            ):
                raise ValueError(
                    "NOT_RUN_INSTALLED_PROFILE_MISSING:"
                    + scenario["domain"]
                    + ":"
                    + configured["profile_id"]
                )
        async with create_connected_server_and_client_session(
            server, read_timeout_seconds=timedelta(seconds=120)
        ) as client:
            before = await settled_call(client, "md_scene_inspect", {"pid": inputs["pid"]}, journal)
            if scenario["id"] == "image_pattern":
                sealed_assets = read(checked_file(inputs["execution_input_manifest"]))
                asset_scope = {
                    "sealed_manifest": sealed_assets,
                    "sealed_root": inputs["sealed_root"],
                }
                image = checked_artifact_file(
                    inputs["image"], context.bridge.output_roots, **asset_scope
                )
                schema = read(
                    checked_artifact_file(
                        inputs["analysis_schema"], context.bridge.output_roots, **asset_scope
                    )
                )
                analyzed = await settled_call(
                    client,
                    "md_pattern_from_image",
                    {
                        "action": "analyze",
                        "pid": inputs["pid"],
                        "payload": {"provider": "client_schema", "image_path": str(image)},
                    },
                    journal,
                )
                draft_id = analyzed["result"]["draft_id"]
                for action, payload in (
                    ("accept_analysis", {"draft_id": draft_id, "draft": schema}),
                    (
                        "preview",
                        {
                            "draft_id": draft_id,
                            "avatar_measurements": inputs.get("avatar_measurements", {}),
                        },
                    ),
                    ("commit", {"draft_id": draft_id}),
                ):
                    extra = {}
                    if action == "commit":
                        if not isinstance(configured, dict):
                            raise ValueError("NOT_RUN_PROFILE_INPUT_MISSING:image_pattern")
                        payload.update(
                            recipe_profile=configured["payload"]["recipe_profile"],
                            length_policy=configured["payload"]["length_policy"],
                        )
                        extra = {
                            "execution_policy_id": inputs["execution_policy_id"],
                            "owned_fixture_ref": configured["owned_fixture_ref"],
                        }
                    result = await settled_call(
                        client,
                        "md_pattern_from_image",
                        {"action": action, "payload": payload, "pid": inputs["pid"], **extra},
                        journal,
                    )
                    if result.get("status") not in {"ok", "completed"}:
                        # Do not fabricate confirmation or promote input_required to success.
                        raise ValueError(
                            "IMAGE_PATTERN_" + action.upper() + ":" + json.dumps(result)
                        )
            else:
                domain = scenario["domain"]
                profile = configured["profile_id"]
                arguments = dict(
                    domain=domain,
                    profile_id=profile,
                    payload=configured["payload"],
                    pid=inputs["pid"],
                    execution_policy_id=inputs["execution_policy_id"],
                    owned_fixture_ref=configured["owned_fixture_ref"],
                )
                if domain == "qualification":
                    arguments["deployment"] = str(checked_file(inputs["deployment"]))
                    result = await settled_call(
                        client,
                        "md_broker_submit",
                        {"kind": "qualification.fixture", "request": arguments},
                        journal,
                    )
                else:
                    result = await settled_call(
                        client, "md_domain_run", {**arguments, "as_job": True}, journal
                    )
                if result.get("status") in {
                    "precondition_failed",
                    "rejected",
                    "failed",
                    "blocked",
                    "recovery_required",
                }:
                    raise ValueError("DOMAIN_REFUSED:" + json.dumps(result))
            after = await settled_call(client, "md_scene_inspect", {"pid": inputs["pid"]}, journal)
            geometry = []
            for pattern in after.get("snapshot", {}).get("patterns", []):
                if pattern.get("ref"):
                    geometry.append(
                        await settled_call(
                            client,
                            "md_geometry_inspect",
                            {"pattern_ref": pattern["ref"], "pid": inputs["pid"]},
                            journal,
                        )
                    )
            raw = {"before": before, "result": result, "after": after, "geometry": geometry}
            if scenario["id"].startswith("export_") or scenario["id"] == "animation":
                exported = result.get("export", result)
                raw["consumer"] = reopen_export(exported, inputs, root, context.bridge.output_roots)
            return raw
    finally:
        write(root / "mcp-calls.json", journal)
        server.close()
        context.close()


def reopen_export(exported, inputs, root, approved_roots):
    """Reopen only fresh paths reported by the actual export, with existing consumers."""
    from marvd_mcp.artifacts.mesh_import_consumer import MeshImportConsumer
    from marvd_mcp.artifacts.usd_mesh_consumer import UsdMeshConsumer

    staging = Path(exported["staging_path"]).resolve(strict=True)
    if not any(staging.is_relative_to(Path(path).resolve()) for path in approved_roots):
        raise ValueError("EXPORTED_ARTIFACT_OUTSIDE_CANDIDATE_ROOT")
    artifacts = [
        p
        for p in staging.iterdir()
        if p.suffix.lower() in {".obj", ".fbx", ".usd", ".usda", ".usdc"}
    ]
    if len(artifacts) != 1:
        raise ValueError("EXPORT_PRIMARY_ARTIFACT_AMBIGUOUS_OR_MISSING")
    source = artifacts[0].resolve(strict=True)
    if not source.is_relative_to(staging):
        raise ValueError("EXPORT_PRIMARY_ARTIFACT_ESCAPE")
    sha = file_identity(source)["sha256"]
    fmt = source.suffix.lower().lstrip(".")
    if fmt in {"usd", "usda", "usdc"}:
        result = UsdMeshConsumer(consumer_id="F06-openusd", evidence_root=root / "consumer")(
            source, {}
        )
        if result.get("state") == "passed":
            from pxr import Usd, UsdGeom

            stage = Usd.Stage.Open(str(source))
            result["up_axis"] = UsdGeom.GetStageUpAxis(stage)
            samples = {}
            mesh_rows = result["measurements"]["meshes"]
            for prim in stage.Traverse():
                if not prim.IsA(UsdGeom.Mesh):
                    continue
                mesh = UsdGeom.Mesh(prim)
                uv = UsdGeom.PrimvarsAPI(prim).GetPrimvar("st")
                for row in mesh_rows:
                    if row["path"] == str(prim.GetPath()):
                        row["uv_layers"] = 1 if uv and uv.Get() else 0
                for frame in mesh.GetPointsAttr().GetTimeSamples():
                    points = mesh.GetPointsAttr().Get(frame)
                    samples.setdefault(frame, []).extend(
                        [[float(v) for v in point] for point in points]
                    )
            result["time_samples"] = [
                {"frame": f, "vertices": pts} for f, pts in sorted(samples.items())
            ]
    else:
        blender = checked_file(inputs["blender"])
        axes = {"forward": "-Z" if fmt == "fbx" else "NEGATIVE_Z", "up": "Y"}
        result = MeshImportConsumer(
            format=fmt,
            executable=str(blender),
            executable_sha256=inputs["blender"]["sha256"],
            consumer_id="F06-blender-" + fmt,
            evidence_root=root / "consumer",
            import_axes=axes,
        )(source, {})
        # Actual importer settings are retained, not inferred from filename/extension.
        result["up_axis"] = (result.get("measurements", {}).get("import_axes") or {}).get("up")
    if file_identity(source)["sha256"] != sha:
        raise ValueError("EXPORT_CHANGED_DURING_CONSUMER_READBACK")
    result.update(artifact_sha256=sha, artifact=str(source))
    write(root / "consumer-reopen.json", result)
    return result


def execute_scenario(scenario, inputs, root, repo, *, evidence_producer=None):
    root.mkdir(parents=True, exist_ok=False)
    record = {"scenario": scenario, "status": "NOT_RUN", "native_executed_now": False}
    scope = {
        "read_calls_attempted": 0,
        "mutation_calls_attempted": 0,
        "local_calls_attempted": 0,
        "control_calls_attempted": 0,
        "unsafe_native_outcome": False,
    }
    token = _ATTEMPTS.set(scope)
    capture = None
    try:
        record["ownership"] = require_live_candidate(inputs)
        route = scenario
        if scenario["id"] in DIRECT_SCRIPT_GAPS:
            record["reason"] = "IMPLEMENTATION_GAP:" + DIRECT_SCRIPT_GAPS[scenario["id"]]
            return record
        if "script" in scenario:
            domain = BROKER_SCENARIO_DOMAINS.get(scenario["id"])
            if domain is None:
                record["reason"] = "IMPLEMENTATION_GAP:" + DIRECT_SCRIPT_GAPS.get(
                    scenario["id"], "broker scenario adapter missing"
                )
                return record
            route = {k: v for k, v in scenario.items() if k != "script"}
            route["domain"] = domain
        if evidence_producer is not None:
            capture = evidence_producer.begin(scenario)
        record["scenario_execution_attempted"] = True
        record["raw"] = asyncio.run(run_mcp_scenario(route, inputs, root))
        if scope["unsafe_native_outcome"]:
            raise ValueError("SURFACE_NATIVE_EFFECT_UNCERTAIN")
        record["status"] = "OBSERVED_UNQUALIFIED"
        # Attempt/exit zero is not proof that MD entered any native call.
        record["qualification"] = (
            "Raw journeys require typed postconditions and authenticated receipt binding"
        )
    except Exception as error:
        record["status"] = "NOT_RUN" if _safe_not_run(error, scope) else "FAILED"
        if record["status"] == "NOT_RUN":
            record.update(
                required_unresolved=True,
                implementation="PARTIAL",
                classification="known_precondition_before_mutation",
            )
        record["reason"] = f"{type(error).__name__}: {error}"
        (root / "exception.txt").write_text(traceback.format_exc(), encoding="utf-8")
    finally:
        _ATTEMPTS.reset(token)
        record["attempt_scope"] = scope
        record["native_execution_attempted"] = bool(
            scope["read_calls_attempted"] or scope["mutation_calls_attempted"]
        )
        record["mutation_attempted"] = bool(scope["mutation_calls_attempted"])
        record["native_executed_now"] = None if record["native_execution_attempted"] else False
        if capture is not None:
            try:
                record["native_evidence_capture"] = evidence_producer.finish(capture, record, root)
            except (ValueError, TypeError, KeyError, OSError) as error:
                record.update(
                    status="FAILED", reason="CURRENT_RUN_EVIDENCE_CAPTURE_FAILED:" + str(error)
                )
        write(root / "result.json", record)
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=REPO)
    parser.add_argument("--scope-lock", type=Path, required=True)
    parser.add_argument("--surface-scope", type=Path, required=True)
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--inputs", type=Path)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--run-id", default=None)
    parser.add_argument(
        "--qualify-proof",
        action="store_true",
        help="Read-only qualification of original-host v4 proof; never executes MD",
    )
    args = parser.parse_args()
    run_id = args.run_id or str(uuid4())
    if not run_id or any(
        c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_" for c in run_id
    ):
        parser.error("invalid --run-id")
    root = args.output_root.resolve() / run_id
    root.mkdir(parents=True, exist_ok=False)
    write(
        root / "invocation.json",
        {
            "argv": sys.argv,
            "started_at": datetime.now(UTC).isoformat(),
            "scope_lock": file_identity(args.scope_lock),
            "surface_scope": file_identity(args.surface_scope),
            "native_requested": args.execute,
        },
    )
    matrix = asyncio.run(
        inventory(args.repo, root, read(args.scope_lock), read(args.surface_scope))
    )
    inputs = read(args.inputs) if args.inputs else {}
    if args.inputs:
        write(root / "execution-input-identity.json", file_identity(args.inputs))
    if args.execute:
        # Process-local environment only; production config is never edited.
        os.environ["MARVD_BROKER_AUTOSTART"] = "0"
        if inputs.get("authority_root"):
            os.environ["MARVD_BROKER_ROOT"] = str(Path(inputs["authority_root"]).resolve())
    results = []
    stop_reason = None
    producer = None
    if args.execute and matrix["scope_delta"]["accepted"]:
        try:
            if __package__:
                from .native_surface_evidence import CurrentRunEvidence
            else:
                from native_surface_evidence import CurrentRunEvidence
            producer = CurrentRunEvidence(
                inputs, args.repo, root, run_id, observe_host=require_live_candidate
            )
        except (ValueError, TypeError, KeyError, OSError) as error:
            stop_reason = "SEALED_CANDIDATE_PREFLIGHT_FAILED:" + str(error)
    for scenario in SCENARIOS:
        if not args.execute or not matrix["scope_delta"]["accepted"] or stop_reason:
            results.append(
                {
                    "scenario": scenario,
                    "status": "NOT_RUN",
                    "native_executed_now": False,
                    "reason": stop_reason
                    or ("NATIVE_NOT_REQUESTED" if not args.execute else "SCOPE_DRIFT"),
                }
            )
            continue
        result = execute_scenario(
            scenario, inputs, root / scenario["id"], args.repo, evidence_producer=producer
        )
        results.append(result)
        if result["status"] == "FAILED":
            # Do not stack mutations over a failed/unknown native state.
            stop_reason = "PRIOR_NATIVE_SCENARIO_FAILED_REQUIRES_RECONCILIATION:" + scenario["id"]
    write(
        root / "native-domain-scenarios.json",
        {
            "scenarios": results,
            "delegated_domains": {"installation": "F08", "recovery": "F05"},
            "conditional_domains": read(args.surface_scope)["conditional_domains"],
            "product_ready": False,
        },
    )
    observations = observations_from_runs(results)
    write(root / "typed-observations.json", observations)
    # Semantic validation is separate from the evidence worker's signed receipt
    # binding. A complete legacy journey cannot replace missing measurements.
    native_cases = {
        case: {
            "status": "NOT_RUN" if not args.execute else "UNQUALIFIED",
            **evaluate_observations(case, observations[case]),
        }
        for case in observations
    }
    if args.execute or args.qualify_proof:
        try:
            if args.execute:
                if producer is None:
                    raise ValueError(stop_reason or "CURRENT_RUN_PRODUCER_UNAVAILABLE")
                authenticated = producer.finalize()
            else:
                authenticated = qualify_recorded_surface(inputs, args.repo)
            for case in authenticated.values():
                case.update(
                    execution_origin="live" if args.execute else "recorded_replay",
                    native_executed_now=args.execute and case.get("authenticity_verified") is True,
                )
            preserve_qualified_evidence(authenticated, root)
            if any(r["status"] == "FAILED" for r in results):
                # A new failed native attempt cannot be covered with an old pass.
                for case in authenticated.values():
                    case.update(status="UNQUALIFIED", reason="CURRENT_EXECUTION_FAILED")
            native_cases = authenticated
        except (ValueError, TypeError, KeyError, OSError) as error:
            for case in native_cases.values():
                case.update(status="UNQUALIFIED", authenticity_verified=False, reason=str(error))
    updated_matrix = update_surface_evidence(matrix, native_cases)
    # Preserve the inventory snapshot; this is the evidence-bearing projection.
    write(root / "SURFACE_MATRIX.evidence.json", updated_matrix)
    write(
        root / "case-results.json",
        {
            "FC-047": {"status": "PASS", "evidence": "SURFACE_MATRIX.json"},
            "FC-048": {
                "status": "PASS" if matrix["scope_delta"]["accepted"] else "FAIL",
                "evidence": "scope-delta.json",
            },
            **native_cases,
        },
    )
    write(
        root / "artifact-hashes.json",
        {
            p.relative_to(root).as_posix(): file_identity(p)
            for p in sorted(root.rglob("*"))
            if p.is_file()
        },
    )
    print(
        json.dumps(
            {
                "output": str(root),
                "scope_accepted": matrix["scope_delta"]["accepted"],
                "native_cases": native_cases,
                "product_ready": False,
            }
        )
    )
    return surface_exit_code(
        matrix, native_cases, native_requested=args.execute or args.qualify_proof
    )


if __name__ == "__main__":
    raise SystemExit(main())
