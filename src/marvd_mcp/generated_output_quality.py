"""Final-file cloth metrics and explicit frozen-avatar provenance.

The final garment file and original joint avatar remain different acquisitions.
The derived-reference check is a narrow new branch in garment_quality's
thin-surface collision input check; it never sets joint capture or native epochs.
"""

from __future__ import annotations

from collections import defaultdict
from copy import deepcopy

from marvd_mcp.shared.codec import digest


def require(value, reason):
    if not value:
        raise ValueError(reason)


def _geometry_digest(value):
    from marvd_mcp.generated_delivery_completion import _stream_digest

    return _stream_digest({k: value[k] for k in ("vertices", "faces", "source_artifact")})


def require_derived_avatar_reference(observation):
    """Pure provenance preservation AFTER original process/file authentication."""
    from marvd_mcp.garment_sample_identity import validate_artifact_sample

    proof = observation.get("derived_avatar_reference")
    require(
        type(proof) is dict and proof["contract"] == "authenticated_derived_avatar_reference_v1",
        "FINAL_FILE_AVATAR_REFERENCE_REQUIRED",
    )
    garment = validate_artifact_sample(observation["sample_identities"]["garment"])
    original = validate_artifact_sample(observation["sample_identities"]["avatar"])
    require(
        garment["target_binding"]["target_kind"] == "garment"
        and original["target_binding"]["target_kind"] == "joint"
        and garment["target_binding"]["source_joint_sample_id"] == original["sample_id"]
        and proof["source_joint_sample_id"] == original["sample_id"]
        and proof["final_sample_id"] == garment["sample_id"]
        and garment["document_instance"]
        == original["document_instance"]
        == observation["document_instance"]
        and proof["avatar_geometry_sha256"] == _geometry_digest(observation["avatar"])
        and observation["avatar"]["source_artifact"] == original["artifact"]
        and proof["coordinate_space"] == "canonical_mm"
        and proof["source_receipts"]
        and proof["live_revision_verified"] is False
        and observation["joint_role_capture"]["verified"] is False,
        "FINAL_FILE_AVATAR_REFERENCE_CHANGED",
    )
    return original["artifact"]


def _triangle_mesh(mesh):
    result = deepcopy(mesh)
    if "triangles" in result:
        result["faces"] = result["triangles"]
        result["face_corners"] = result["triangle_corners"]
        result["face_scopes"] = result["triangle_scopes"]
    require(
        all(len(face) == 3 for face in result["faces"]), "FINAL_FILE_ACTUAL_TRIANGULATION_REQUIRED"
    )
    return result


def _part(mesh, face_indices, *, panel, target):
    from marvd_mcp.garment_quality import topology_digest

    used = sorted({v for i in face_indices for v in mesh["faces"][i]})
    index = {v: i for i, v in enumerate(used)}
    part = {
        "vertices": [mesh["vertices"][i] for i in used],
        "faces": [[index[v] for v in mesh["faces"][i]] for i in face_indices],
        "source_vertex_indices": used,
        "source_face_indices": face_indices,
        "source_artifact": deepcopy(mesh["artifact"]),
        "target_id": panel,
        "native_target": deepcopy(target),
        "texture_coordinates": deepcopy(mesh["texture_coordinates"]),
        "normals": deepcopy(mesh["normals"]),
        "face_corners": [
            [[index[v], uv, normal] for v, uv, normal in mesh["face_corners"][i]]
            for i in face_indices
        ],
        "face_scopes": [deepcopy(mesh["face_scopes"][i]) for i in face_indices],
        "units": "mm",
        "index_scope": "one_final_file_not_persistent_native_vertices",
    }
    part["topology_sha256"] = topology_digest(part)
    return part


def evaluate_final_garment(
    session, selection, observed, output, context, bundle, settings, *, read_only=False
):
    """Repartition the actual final file, re-evaluate rest, seams, fit/collision."""
    from marvd_mcp.garment_quality import evaluate
    from marvd_mcp.garment_rest import _source_paths
    from marvd_mcp.generated_finalizer_seams import attach_artifact_seams
    from marvd_mcp.generated_observation_provider import (
        _load_generation,
        _perfect_matchings,
        _unit_binding,
    )
    from marvd_mcp.installed_measurement_provider import (
        attach_finalizer_uv_rest,
        load_installed_calibration,
    )
    from marvd_mcp.semantic_phase_handlers import _feature
    from marvd_mcp.shared import build_qualification as builds
    from marvd_mcp.shared.native_grainline import SIGNATURES

    plan, _ = _load_generation(session, selection)
    installed = load_installed_calibration(session, bundle.MEASUREMENT_CONFIGS, bundle)
    grain = _feature(
        session,
        "native_grainline_angle",
        [("pattern_api", name) for name in {**builds.PATTERN_SIGNATURES, **SIGNATURES}],
    )
    mesh = _triangle_mesh(output["geometry"])
    groups = defaultdict(list)
    for i, row in enumerate(mesh["face_scopes"]):
        groups[row["object"]].append(i)
    reference = observed["quality_input"]
    sample = output["sample_identity"]
    targets = {name: part["native_target"] for name, part in reference["garments"].items()}
    # Derived source object labels are deterministic SHA locators documented in
    # the signed slice mapping; native names are never changed in the ZPRJ.
    from marvd_mcp.generated_output_sources import _original_parent

    parent = _original_parent(session)
    format = context["profile"]["format"]
    slice_record = parent.get("delivery", {}).get("derived_sources", {}).get(format)
    mapping = None
    if slice_record is not None:
        from marvd_mcp.generated_derived_delivery import authenticate_source_slice

        authenticate_source_slice(session, selection, observed, format, slice_record, write=False)
        require(
            set(groups) == set(slice_record["object_to_panel"]),
            "FINAL_FILE_DERIVED_OBJECT_SET_CHANGED",
        )
        mapping = {
            name: [obj for obj, panel in slice_record["object_to_panel"].items() if panel == name]
            for name in targets
        }
    else:
        # The simple native route requires exact observed labels plus independent
        # native/UV contour readback below. Any duplicate label remains ambiguous.
        candidates = {
            name: [
                obj
                for obj in groups
                if obj == target["obj_scope"]["object"] or obj in target["obj_scope"]["groups"]
            ]
            for name, target in targets.items()
        }
        matches = _perfect_matchings(candidates)
        require(len(matches) == 1, "FINAL_FILE_OBJECT_IDENTITY_AMBIGUOUS")
        mapping = {name: [obj] for name, obj in matches[0].items()}
    require(
        set(obj for values in mapping.values() for obj in values) == set(groups),
        "FINAL_FILE_UNASSIGNED_GEOMETRY",
    )
    garments = {
        name: _part(
            mesh, [i for obj in objects for i in groups[obj]], panel=name, target=targets[name]
        )
        for name, objects in mapping.items()
    }
    current = {
        **deepcopy(reference),
        "garments": garments,
        "expected_panels": [p.id for p in plan.recipe.patterns],
        "sample_identities": {
            "garment": deepcopy(sample),
            "avatar": deepcopy(reference["sample_identities"]["avatar"]),
        },
        "artifacts": {
            "garment": deepcopy(mesh["artifact"]),
            "avatar": deepcopy(reference["artifacts"]["avatar"]),
        },
        "measurement_profiles": {"garment": sample["export_profile_sha256"]},
        "joint_role_capture": {"verified": False, "native_atomic_capture_verified": False},
        "rest_correspondence": None,
        "seam_correspondence": None,
        "source_receipts": [*deepcopy(reference["source_receipts"]), output["external_source"]],
    }
    current.pop("joint_role_partition", None)
    current["derived_avatar_reference"] = {
        "contract": "authenticated_derived_avatar_reference_v1",
        "source_joint_sample_id": reference["sample_identities"]["avatar"]["sample_id"],
        "final_sample_id": sample["sample_id"],
        "avatar_geometry_sha256": _geometry_digest(current["avatar"]),
        "coordinate_space": "canonical_mm",
        "live_revision_verified": False,
        "source_receipts": [
            reference["sample_identities"]["avatar"]["export_request"],
            output["external_source"],
        ],
    }
    # UV linear-rule calibration is against the original exporter. A final-file
    # imported UV layout is separately compared with the preserved original UV
    # coordinate stream before reusing its linear map, never qualified by name.
    uv = deepcopy(installed["uv_record"]["calibration"])
    original_uv = {
        tuple(v) for p in reference["garments"].values() for v in p["texture_coordinates"]
    }
    require(
        original_uv
        and all(
            len(v) == 2 and all(type(x) in (int, float) for x in v)
            for v in mesh["texture_coordinates"]
        ),
        "FINAL_FILE_UV_STREAM_MISSING",
    )
    from marvd_mcp.generated_uv_transfer import require_final_uv_transfer

    transfer = require_final_uv_transfer(
        current,
        reference,
        slice_record,
        output["external_source"],
        uv,
        session=session,
        format=format,
    )
    uv["linear_rule"]["measurement_profiles"] = current["measurement_profiles"]
    uv["validation_receipts"] = [*uv["validation_receipts"], transfer]
    current = attach_finalizer_uv_rest(
        current,
        native_readbacks={
            name: observed["native_rest"][str(observed["indices"][name])] for name in garments
        },
        expected_paths={p.id: _source_paths(p) for p in plan.recipe.patterns},
        unit_binding=_unit_binding(installed["unit_record"]),
        uv_calibration=uv,
        grain_calibration=grain["calibration"],
    )
    current = attach_artifact_seams(
        current,
        plan.recipe,
        native_relation_receipts=[
            {
                "request_id": observed["graph"]["pattern_json_request_id"],
                "artifact": observed["graph"]["pattern_json_artifact"],
            }
        ],
    )
    require_derived_avatar_reference(current)
    report = evaluate(current, plan.spec.quality_profile.model_dump(mode="json"))
    return {
        **report,
        "artifact_sha256": mesh["artifact"]["sha256"],
        "sample_identity": sample,
        "final_rest_transfer": {
            "contract": "serialized_final_file_rest_transfer_v1",
            "sample_id": sample["sample_id"],
            "final_artifact_sha256": mesh["artifact"]["sha256"],
            "final_topology_sha256": output["geometry"]["topology_sha256"],
            "source_topology_sha256": digest(
                {name: part["topology_sha256"] for name, part in reference["garments"].items()}
            ),
            "rest_correspondence_sha256": digest(current["rest_correspondence"]),
            "face_count": sum(len(part["faces"]) for part in current["garments"].values()),
            "validation_receipts": deepcopy(current["rest_correspondence"]["validation_receipts"]),
            "uv_transfer": transfer,
            "live_revision_verified": False,
        },
        "claim_scope": "serialized_final_file_against_frozen_avatar_reference",
        "live_repair_authority": False,
        "source_receipts": current["source_receipts"],
    }
