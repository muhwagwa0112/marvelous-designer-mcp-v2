"""Concrete output acquisition, derived processing and pure readers.

The installed Blender is already an existing optional consumer dependency.
This module neither downloads it nor changes a native garment. Each external
entry is persisted in the existing signed finalizer parent before process start.
"""

from __future__ import annotations

import hashlib
import json
import math
import subprocess
from copy import deepcopy
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from marvd_mcp.artifacts.paths import InspectionLimits, checked_path, file_record
from marvd_mcp.generated_candidates import EvidenceRejected
from marvd_mcp.shared.codec import canonical_bytes, digest, loads


def require(value, reason):
    if not value:
        raise EvidenceRejected(reason)


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _original_parent(session):
    from marvd_mcp.security import verify_mapping

    job_id = session.bridge.job_context["job_id"]
    with session.bridge.database.connection() as db:
        row = db.execute(
            "SELECT payload_json,signature FROM generated_finalizer_parents WHERE job_id=?",
            (job_id,),
        ).fetchone()
    require(row is not None, "GENERATED_EXTERNAL_PARENT_MISSING")
    value = loads(bytes(row["payload_json"]))
    require(
        verify_mapping({**value, "signature": row["signature"]}, session.bridge.secret),
        "GENERATED_EXTERNAL_PARENT_SIGNATURE_CHANGED",
    )
    return value


def run_blender_once(session, selection, *, key, request, installed):
    """Actual fixed subprocess; an entering/unknown record is observation-only."""
    from marvd_mcp.generated_delivery_completion import (
        GeneratedDeliveryUnknown,
        _delivery,
        _entry_path,
        _require_selected_reopen,
        update_parent,
    )
    from marvd_mcp.workorder.generated_finalizer_policy import validated_grant

    grant = validated_grant(session)
    require(grant is not None, "GENERATED_EXTERNAL_CURRENT_GRANT_REQUIRED")
    _require_selected_reopen(session, grant)
    from marvd_mcp.generated_derived_delivery import _derive_request, _settings

    config = _settings(session, selection)
    plan = grant["generated_output_plan"]
    require(
        plan.get("source_configuration_sha256") == digest(config),
        "GENERATED_EXTERNAL_FROZEN_CONFIGURATION_CHANGED",
    )
    purpose, format = key.split(":", 1)
    require(
        format in plan["exports"] and purpose in {"derive", "inspect", "consumer"},
        "GENERATED_EXTERNAL_UNAPPROVED_OPERATION",
    )
    entry = plan["exports"][format]
    settings = config["observation"]
    if purpose == "derive":
        require(
            entry.get("delivery_kind") == "derived_mesh_v1", "GENERATED_DERIVATION_NOT_REQUESTED"
        )
        retained = _original_parent(session)["delivery"]["derived_sources"][format]
        require(
            request == _derive_request(entry, retained, settings),
            "GENERATED_DERIVATION_REQUEST_CHANGED",
        )
    else:
        require(
            request["mode"] == "inspect"
            and request["source"]["path"] == _entry_path(entry)
            and request["source"]["format"] == format,
            "GENERATED_EXTERNAL_INPUT_SCOPE_CHANGED",
        )
    expected_installed = (
        config["consumers"][format]["blender"] if purpose == "consumer" else settings["blender"]
    )
    require(
        digest(installed) == digest(expected_installed),
        "GENERATED_EXTERNAL_EXECUTABLE_PROFILE_CHANGED",
    )
    owner = session.bridge._owner.get()
    require(
        owner is not None and owner[0] == session.instance,
        "GENERATED_EXTERNAL_EXISTING_WRITER_REQUIRED",
    )
    executable = Path(installed["executable"])
    script = Path(__file__).with_name("generated_mesh_worker.py")
    require(
        _sha(executable) == installed["executable_sha256"]
        and _sha(script) == installed["worker_sha256"],
        "GENERATED_EXTERNAL_INSTALLED_CODE_CHANGED",
    )
    root = checked_path(Path(installed["evidence_root"]), tuple(session.bridge.output_roots))
    identifier = str(
        uuid5(
            NAMESPACE_URL, "marvd:generated-external:" + selection["finalize_action_id"] + ":" + key
        )
    )
    directory = root / identifier
    request = {**deepcopy(request), "contract": "generated_blender_mesh_v1", "nonce": identifier}
    request_path, response_path = directory / "request.json", directory / "response.json"
    command = [
        str(executable),
        "--background",
        "--factory-startup",
        "--disable-autoexec",
        "--python",
        str(script),
        "--",
        str(request_path),
        str(response_path),
    ]

    def enter(payload):
        rows = _delivery(payload).setdefault("external", {})
        require(key not in rows, "GENERATED_EXTERNAL_ENTERED_OBSERVE_ONLY")
        rows[key] = {
            "state": "entering",
            "request": request,
            "request_sha256": digest(request),
            "installed_sha256": digest(installed),
            "command": command,
            "directory": str(directory),
        }

    update_parent(session, grant, enter)
    try:
        directory.mkdir(parents=True, exist_ok=False)
        with request_path.open("xb") as stream:
            stream.write(canonical_bytes(request))
        timeout = session.current_native_budget.clamp_timeout(installed["timeout_seconds"])
        with (directory / "process.log").open("xb") as log:
            completed = subprocess.run(
                command,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                timeout=timeout,
                check=False,
                shell=False,
            )
        require(completed.returncode == 0, "GENERATED_EXTERNAL_PROCESS_FAILED")
        response = _read_external_response(request_path, response_path, request, installed)
        require(session.bridge._owner.get() == owner, "GENERATED_EXTERNAL_WRITER_CHANGED")

        def settle(payload):
            row = payload["delivery"]["external"][key]
            require(
                row["state"] == "entering" and row["request_sha256"] == digest(request),
                "GENERATED_EXTERNAL_INTENT_CHANGED",
            )
            row.update(
                state="settled",
                returncode=completed.returncode,
                request_file=file_record(request_path, InspectionLimits()),
                response_file=file_record(response_path, InspectionLimits()),
                response=deepcopy(response),
            )

        update_parent(session, grant, settle)
        return response, {
            "key": key,
            "request_id": identifier,
            "command_sha256": digest(request),
            "receipt_hash": digest(response),
            "response_path": str(response_path),
        }
    except BaseException as error:
        error_type = type(error).__name__

        def unknown(payload):
            payload["delivery"]["external"][key].update(state="unknown", error_type=error_type)
            payload["delivery"]["external_outcome"] = "unknown"

        update_parent(session, grant, unknown)
        raise GeneratedDeliveryUnknown("GENERATED_EXTERNAL_UNKNOWN_OBSERVE_ONLY") from error


def _read_external_response(request_path, response_path, request, installed):
    require(
        0 < response_path.stat().st_size <= installed["max_response_bytes"],
        "GENERATED_EXTERNAL_RESPONSE_LIMIT",
    )
    require(
        request_path.read_bytes() == canonical_bytes(request),
        "GENERATED_EXTERNAL_ORIGINAL_REQUEST_CHANGED",
    )
    response = json.loads(response_path.read_bytes())
    require(
        response["contract"] == request["contract"]
        and response["nonce"] == request["nonce"]
        and response["request_sha256"] == _sha(request_path)
        and response["source_sha256"]
        == request["source"]["sha256"]
        == _sha(request["source"]["path"])
        and response["blender_version"] == installed["blender_version"],
        "GENERATED_EXTERNAL_RESPONSE_BINDING_CHANGED",
    )
    artifact = response["artifact"]
    require(_sha(artifact["path"]) == artifact["sha256"], "GENERATED_EXTERNAL_OUTPUT_CHANGED")
    return response


def read_blender_original(session, *, key, installed):
    """SDK/subprocess-free reader of the original signed process journal/files."""
    row = _original_parent(session)["delivery"]["external"][key]
    require(
        row["state"] == "settled"
        and row["returncode"] == 0
        and row["installed_sha256"] == digest(installed),
        "GENERATED_EXTERNAL_UNKNOWN_OBSERVE_ONLY",
    )
    directory = checked_path(Path(row["directory"]), tuple(session.bridge.output_roots))
    response = _read_external_response(
        directory / "request.json", directory / "response.json", row["request"], installed
    )
    require(
        response == row["response"]
        and file_record(directory / "request.json", InspectionLimits()) == row["request_file"]
        and file_record(directory / "response.json", InspectionLimits()) == row["response_file"],
        "GENERATED_EXTERNAL_ORIGINAL_FILES_CHANGED",
    )
    return response, {
        "key": key,
        "request_id": row["request"]["nonce"],
        "command_sha256": row["request_sha256"],
        "receipt_hash": digest(response),
        "response_path": str(directory / "response.json"),
    }


def _joined_reference(observed):
    vertices, faces = [], []
    for _name, part in sorted(observed["quality_input"]["garments"].items()):
        offset = len(vertices)
        vertices.extend(deepcopy(part["vertices"]))
        faces.extend([[offset + i for i in face] for face in part["faces"]])
    return {"vertices": vertices, "faces": faces, "coordinate_space": "canonical_mm"}


def _canonical_mesh(response, artifact, coordinates):
    from marvd_mcp.garment_quality import canonical_vertices, topology_digest

    mesh = deepcopy(response["geometry"])
    mesh["vertices"] = canonical_vertices(mesh["vertices"], coordinates)
    mesh["normals"] = canonical_vertices(
        mesh["normals"], {"units": "mm", "axis_transform": coordinates["axis_transform"]}
    )
    mesh.update(artifact=deepcopy(artifact), coordinate_space="canonical_mm")
    mesh["topology_sha256"] = topology_digest(mesh)
    return mesh


def _skin_metrics(mesh, response, installed, profile, receipt):
    if not profile.skinned:
        return {}
    rig = installed["skeletons"][profile.target_skeleton]
    expected = rig["bones"]
    actual = {b["name"]: b for b in response["skeleton"]}
    skeleton_errors = len(set(expected) ^ set(actual))
    for name in set(expected) & set(actual):
        skeleton_errors += int(
            actual[name]["parent"] != expected[name]["parent"]
            or any(
                abs(a - b) > rig["matrix_tolerance"]
                for ra, rb in zip(
                    actual[name]["matrix_local"], expected[name]["matrix_local"], strict=True
                )
                for a, b in zip(ra, rb, strict=True)
            )
        )
    weights = mesh["vertex_weights"]
    weight_errors = sum(
        int(
            bool(
                not row
                or set(row) - set(expected)
                or len(row) > rig["max_influences"]
                or any(not math.isfinite(w) or w < 0 or w > 1 for w in row.values())
                or abs(sum(row.values()) - 1) > rig["weight_tolerance"]
            )
        )
        for row in weights
    )
    require(
        set(response["poses"]) == set(profile.deformation_poses),
        "GENERATED_DEFORMATION_POSE_COVERAGE_CHANGED",
    )
    deformation = 0
    edges = {
        tuple(sorted((a, b)))
        for face in mesh["faces"]
        for a, b in zip(face, face[1:] + face[:1], strict=False)
    }
    for pose, raw in response["poses"].items():
        from marvd_mcp.garment_quality import canonical_vertices

        points = canonical_vertices(raw, installed["decoded_coordinates"])
        require(len(points) == len(mesh["vertices"]), "GENERATED_POSE_VERTEX_SET_CHANGED")
        for a, b in edges:
            rest = math.dist(mesh["vertices"][a], mesh["vertices"][b])
            current = math.dist(points[a], points[b])
            deformation += int(
                rest <= 0
                or not rig["pose_rules"][pose]["edge_length_ratio_min"]
                <= current / rest
                <= rig["pose_rules"][pose]["edge_length_ratio_max"]
            )
    # Joint flow is measured against approved rig-local joint regions and axes.
    # No guessed humanoid joints or implicit good-flow value is inserted.
    flow = 0
    covered = 0
    for region in rig["joint_regions"]:
        centre, axis, radius = region["centre_mm"], region["axis"], region["radius_mm"]
        for a, b in edges:
            first, second = mesh["vertices"][a], mesh["vertices"][b]
            middle = [(x + y) / 2 for x, y in zip(first, second, strict=True)]
            if math.dist(middle, centre) > radius:
                continue
            covered += 1
            vector = [x - y for x, y in zip(second, first, strict=True)]
            length = math.hypot(*vector)
            cosine = (
                abs(sum(x * y for x, y in zip(vector, axis, strict=True)) / length)
                if length
                else 1.0
            )
            flow += int(cosine > region["max_absolute_axis_cosine"])
    require(covered > 0, "GENERATED_JOINT_EDGE_FLOW_REGION_UNOBSERVED")
    values = {
        "skin_weight_errors": weight_errors,
        "skeleton_errors": skeleton_errors,
        "deformation_errors": deformation,
        "joint_edge_flow_errors": flow,
    }
    return {
        name: {
            "value": value,
            "unit": "count",
            "coverage": 1,
            "method": "decoded_weight_skeleton_pose_and_approved_joint_region_comparison",
            "source_receipts": [receipt],
        }
        for name, value in values.items()
    }


def _output_observation(mesh, response, observed, settings, profile, receipt, *, sample=None):
    from marvd_mcp.generated_surface_bounds import silhouette_bounds

    reference = _joined_reference(observed)
    bounds = silhouette_bounds(
        mesh, reference, settings["silhouette_views"], max_work=settings["max_geometry_work"]
    )
    metrics = {
        "silhouette_deviation_mm": {
            "value": bounds["upper"],
            "bounds": bounds,
            "unit": "mm",
            "coverage": 1,
            "method": "approved_orthographic_occupied_surface_upper_bound",
            "source_receipts": [receipt, observed["joint_sample"]["export_request"]],
        }
    }
    metrics.update(_skin_metrics(mesh, response, settings, profile, receipt))
    # Textures are reconstructed from actual shader/file evidence, not copied
    # from the requested material list. The fixed worker emits the raw graph.
    from marvd_mcp.generated_texture_readback import decode_material_evidence

    material = decode_material_evidence(
        response["materials"],
        settings["material_decoding"],
        approved_roots=settings["approved_source_roots"],
    )
    from marvd_mcp.garment_sample_identity import new_artifact_sample, validate_artifact_sample

    source_sample = observed["joint_sample"]["sample_identity"]
    target = {
        "scope": "authenticated_final_file_import",
        "target_kind": "garment",
        "source_joint_sample_id": source_sample["sample_id"],
        "inspector_request_id": receipt["request_id"],
    }
    if sample is None:
        sample = new_artifact_sample(
            document_instance=source_sample["document_instance"],
            correspondence_generation=source_sample["correspondence_generation"],
            export_request=receipt,
            operation_sha256=receipt["command_sha256"],
            artifact=mesh["artifact"],
            profile_sha256=digest(settings),
            target_binding=target,
        )
    sample = validate_artifact_sample(sample)
    require(
        sample["artifact"] == mesh["artifact"]
        and sample["target_binding"] == target
        and sample["export_request"]["receipt_sha256"] == receipt["receipt_hash"]
        and sample["approved_operation_sha256"] == receipt["command_sha256"]
        and sample["export_profile_sha256"] == digest(settings),
        "GENERATED_FINAL_FILE_SAMPLE_CHANGED",
    )
    return {
        "geometry": mesh,
        "artifact_sha256": mesh["artifact"]["sha256"],
        "sample_identity": sample,
        "coordinate_space": "canonical_mm",
        "reference_geometry": reference,
        "reference_receipts": [observed["joint_sample"]["export_request"]],
        "metrics": metrics,
        "material_slots": material["slots"],
        "textures": material["textures"],
        "material_receipts": [receipt, *material["receipts"]],
        "target_skeleton": profile.target_skeleton,
        "deformation_poses": list(profile.deformation_poses),
        "external_source": receipt,
        "claim_scope": "decoded_final_file_geometry",
    }


def _profile(context):
    from marvd_mcp.output_quality import profile_from_mapping

    value = deepcopy(context["profile"]["quality"])
    return profile_from_mapping(value)


def _final_file_quality(
    session, selection, observed, output, context, bundle, settings, *, read_only=False
):
    """Evaluate final cloth once, and expose requested artifact-rest strain."""
    from marvd_mcp.generated_output_quality import evaluate_final_garment

    report = evaluate_final_garment(
        session, selection, observed, output, context, bundle, settings, read_only=read_only
    )
    output["final_garment_report"] = report
    profile = _profile(context)
    if "final_mesh_strain" in profile.metrics:
        proof = report["final_rest_transfer"]
        rows = [
            row
            for group in report.get("details", {}).get("strain_faces", {}).values()
            for row in group
        ]
        require(
            len(rows) == proof["face_count"] > 0
            and not report.get("details", {}).get("invalid_strain_faces"),
            "GENERATED_FINAL_STRAIN_FACE_COVERAGE_REQUIRED",
        )
        output["metrics"]["final_mesh_strain"] = {
            "value": max(abs(row[key]) for row in rows for key in ("warp_strain", "weft_strain")),
            "unit": "ratio",
            "coverage": 1,
            "method": "maximum_absolute_final_material_warp_weft_strain",
            "source_receipts": report["source_receipts"],
            "verified_rest_transfer_receipts": proof["validation_receipts"],
            "rest_transfer_contract": proof["contract"],
            "final_sample_id": proof["sample_id"],
            "final_artifact_sha256": proof["final_artifact_sha256"],
            "final_topology_sha256": proof["final_topology_sha256"],
            "source_topology_sha256": proof["source_topology_sha256"],
            "rest_correspondence_sha256": proof["rest_correspondence_sha256"],
            "live_revision_verified": False,
        }
    return output


def build_delivery_adapters(session, selection, observed, bundle, config):
    """Concrete adapters consumed by the existing execute_delivery pipeline."""
    from marvd_mcp.generated_consumer_sources import ConsumerRouter

    value = observed.value
    settings = config["observation"]
    from marvd_mcp.generated_delivery_completion import _delivery, update_parent
    from marvd_mcp.workorder.generated_finalizer_policy import validated_grant

    grant = validated_grant(session)
    require(
        grant is not None
        and grant["generated_output_plan"]["source_configuration_sha256"] == digest(config),
        "GENERATED_INSTALLED_OUTPUT_CONFIG_CHANGED",
    )

    def retain_settings(payload):
        delivery = _delivery(payload)
        previous = delivery.get("installed_output_settings")
        require(
            previous is None or previous == settings, "GENERATED_INSTALLED_OUTPUT_SETTINGS_CHANGED"
        )
        delivery["installed_output_settings"] = deepcopy(settings)

    update_parent(session, grant, retain_settings)

    def output(mesh, context):
        format = context["profile"]["format"]
        files = context["verification"]["files"]
        from marvd_mcp.generated_delivery_completion import _entry_path

        expected = _entry_path(grant["generated_output_plan"]["exports"][format])
        primary = [f for f in files if f["path"] == expected]
        require(len(primary) == 1, "GENERATED_OUTPUT_PRIMARY_FILE_AMBIGUOUS")
        source = file_record(Path(primary[0]["path"]), InspectionLimits())
        worker = settings["formats"][format]
        request = {
            "mode": "inspect",
            "source": {**source, "format": format},
            "import_options": worker["import_options"],
            "max_vertices": settings["max_vertices"],
            "poses": worker.get("poses", {}),
        }
        response, receipt = run_blender_once(
            session,
            selection,
            key="inspect:" + format,
            request=request,
            installed=settings["blender"],
        )
        actual = _canonical_mesh(response, source, worker["decoded_coordinates"])
        observation = _output_observation(
            actual, response, value, {**settings, **worker}, _profile(context), receipt
        )
        return _final_file_quality(
            session, selection, value, observation, context, bundle, settings
        )

    def garment(mesh, output_observation, context):
        require(
            mesh["artifact"]["sha256"] == output_observation["artifact_sha256"],
            "GENERATED_FINAL_GARMENT_ARTIFACT_CHANGED",
        )
        return deepcopy(output_observation["final_garment_report"])

    inspectors = dict(session.bridge.format_inspectors)
    if config.get("fbx_inspector") is not None:
        from marvd_mcp.artifacts.blender_fbx import BlenderFbxInspector

        installed = deepcopy(config["fbx_inspector"])
        require(
            installed.pop("kind", None) == "blender_binary_fbx",
            "GENERATED_FBX_INSPECTOR_KIND_CHANGED",
        )
        inspectors["fbx"] = BlenderFbxInspector(
            evidence_root=session.bridge.root / "fbx-evidence", **installed
        )
    from marvd_mcp.generated_derived_delivery import inspect_gltf

    inspectors["gltf"] = inspect_gltf
    adapters = {
        "quality_observer": output,
        "garment_quality_observer": garment,
        "inspectors": inspectors,
        "approved_source_roots": tuple(Path(p) for p in settings["approved_source_roots"]),
        "protected_paths": tuple(
            Path(p) for p in selection["worker_scope"]["original"]["protected_roots"]
        ),
    }
    if selection["require_consumer"]:
        adapters["consumer"] = ConsumerRouter(
            session.bridge,
            config["consumers"],
            consumer_id=selection["consumer_id"],
            formats=selection["requested_formats"],
            session=session,
            selection=selection,
        )
    return adapters


def authenticate_delivery_observers(session, selection, observed, progress, bundle, config):
    """Rebuild observer values from original process response + actual bytes."""
    from marvd_mcp.generated_consumer_sources import authenticate_consumer_journal

    settings = config["observation"]
    require(
        progress["installed_output_settings"] == settings,
        "GENERATED_OUTPUT_SETTINGS_REAUTH_CHANGED",
    )
    for format, observers in progress.get("observers", {}).items():
        original = observers["output"]["result"]
        response, receipt = read_blender_original(
            session, key="inspect:" + format, installed=settings["blender"]
        )
        artifact = file_record(Path(response["artifact"]["path"]), InspectionLimits())
        worker = settings["formats"][format]
        mesh = _canonical_mesh(response, artifact, worker["decoded_coordinates"])
        context = observers["output"]["inputs"]["context"]
        rebuilt = _output_observation(
            mesh,
            response,
            observed,
            {**settings, **worker},
            _profile(context),
            receipt,
            sample=original["sample_identity"],
        )
        rebuilt = _final_file_quality(
            session, selection, observed, rebuilt, context, bundle, settings, read_only=True
        )
        require(
            canonical_bytes(rebuilt) == canonical_bytes(original),
            "GENERATED_OUTPUT_ORIGINAL_OBSERVER_CHANGED",
        )
        final = rebuilt["final_garment_report"]
        require(
            canonical_bytes(final) == canonical_bytes(observers["garment"]["result"]),
            "GENERATED_FINAL_GARMENT_REBUILD_CHANGED",
        )
        journal = progress["outputs"][format].get("consumer")
        if selection["require_consumer"]:
            require(journal is not None, "GENERATED_REQUESTED_CONSUMER_ORIGINAL_MISSING")
            authenticate_consumer_journal(
                session.bridge,
                config["consumers"][format],
                format,
                journal,
                session=session,
                selection=selection,
            )
