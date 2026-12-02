"""Pure builders for the actual 026e31f source/config fields.

Raw capture + independently sourced reference values produce review candidates.
None of these functions installs a source, signs an observation or qualifies a
native build. Missing data stays in source_missing, never in a default transform.
"""

from __future__ import annotations

import hashlib
import json
import math
from copy import deepcopy
from itertools import permutations, product
from pathlib import Path

from marvd_mcp.calibration_numeric_candidates import (
    coordinate_mapping_candidate,
    unit_scale_candidate,
)
from marvd_mcp.shared.codec import canonical_bytes, digest


def require(value, reason):
    if not value:
        raise ValueError(reason)


def _sha(path):
    result = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(block)
    return result.hexdigest()


def _finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def read_source_json(path, *, expected_sha256):
    """An immutable data locator, not a signed native proof or approval."""
    path = Path(path).resolve(strict=True)
    require(
        _sha(path) == expected_sha256 and path.stat().st_size <= 512 * 1024 * 1024,
        "HOST_INPUT_ORIGINAL_JSON_CHANGED_OR_LIMIT",
    )
    return {
        "value": json.loads(path.read_bytes()),
        "source": {"path": str(path), "sha256": expected_sha256},
    }


def read_capture(path, *, expected_sha256):
    captured = read_source_json(path, expected_sha256=expected_sha256)
    value = captured["value"]
    require(
        value["contract"] == "md_host_input_capture_v1" and value["state"] == "raw_capture",
        "HOST_INPUT_CAPTURE_CONTRACT_CHANGED",
    )
    request_path = Path(path).resolve().with_name("request.json")
    require(
        _sha(request_path) == value["request_sha256"]
        and canonical_bytes(json.loads(request_path.read_bytes()))
        == canonical_bytes(value["request"]),
        "HOST_INPUT_ORIGINAL_REQUEST_CHANGED",
    )
    files = [
        value["collector"],
        value["blender"]["worker"],
        {"path": value["blender"]["executable"], "sha256": value["blender"]["executable_sha256"]},
    ]
    if value.get("source"):
        files.append(value["source"])
    if value.get("roundtrip"):
        files.append(value["roundtrip"]["artifact"])
    for material in value.get("materials", []):
        for node in material["nodes"]:
            image = node.get("image")
            if image is not None:
                files.append(image if image["kind"] == "file" else image["container"])
    for original in files:
        require(_sha(original["path"]) == original["sha256"], "HOST_INPUT_REFERENCED_FILE_CHANGED")
    return captured


def _candidate(value=None, *, sources=(), missing=(), **diagnostics):
    return {
        "state": "configuration_candidate",
        "value": deepcopy(value),
        "source_receipts": deepcopy(list(sources)),
        "source_missing": sorted(set(missing)),
        **diagnostics,
    }


def _import_binding(capture):
    value = capture["value"]
    return {
        "blender_version": value["blender"]["blender_version"],
        "executable_sha256": value["blender"]["executable_sha256"],
        "worker_sha256": value["blender"]["worker"]["sha256"],
        "source_format": value["source"]["format"],
        "import_options": deepcopy(value["request"].get("import_options")),
        "rig_selection": deepcopy(value["request"].get("rig_selection")),
    }


def blender_config_candidate(capture, *, execution_policy):
    actual = capture["value"]["blender"]
    require(
        set(execution_policy) == {"timeout_seconds", "max_response_bytes", "evidence_root"}
        and _finite(execution_policy["timeout_seconds"])
        and execution_policy["timeout_seconds"] > 0
        and type(execution_policy["max_response_bytes"]) is int
        and execution_policy["max_response_bytes"] > 0
        and type(execution_policy["evidence_root"]) is str
        and execution_policy["evidence_root"],
        "HOST_INPUT_EXPLICIT_EXECUTION_BOUNDS_REQUIRED",
    )
    value = {key: actual[key] for key in ("executable", "executable_sha256", "blender_version")}
    value.update(worker_sha256=actual["worker"]["sha256"], **deepcopy(execution_policy))
    return _candidate(value, sources=[capture["source"]])


def coordinate_candidate(capture, reference, *, scope):
    """Fit actual decoded points to independent mm points, then test consumers.

    reference is read_source_json output with capture_sha256, vertex_indices,
    positions_mm, tolerance_mm and original reference locators. Point indices
    label this exact capture only; they never establish persistent native IDs.
    """
    raw, refs = capture["value"]["geometry"]["vertices"], reference["value"]
    require(
        refs["capture_sha256"] == capture["source"]["sha256"] and refs.get("reference_sources"),
        "HOST_INPUT_INDEPENDENT_REFERENCE_REQUIRED",
    )
    indices, points = refs["vertex_indices"], refs["positions_mm"]
    require(
        5 <= len(indices) == len(points) <= 64
        and len(set(indices)) == len(indices)
        and all(type(i) is int and 0 <= i < len(raw) for i in indices),
        "HOST_INPUT_NONCOPLANAR_FIT_AND_HOLDOUT_REQUIRED",
    )
    observed = [raw[i] for i in indices]
    tolerance = refs["tolerance_mm"]
    fit = coordinate_mapping_candidate(
        observed,
        points,
        fit_indices=(0, 1, 2, 3),
        holdout_indices=tuple(range(4, len(indices))),
        tolerance_mm=tolerance,
        orthogonality_tolerance=1e-6,
    )
    matches = []
    for unit, scale in (("mm", 1.0), ("cm", 10.0), ("m", 1000.0)):
        for order in permutations(range(3)):
            for signs in product((-1, 1), repeat=3):
                matrix = [[signs[i] if j == order[i] else 0 for j in range(3)] for i in range(3)]
                errors = [
                    math.dist([scale * signs[i] * p[order[i]] for i in range(3)], q)
                    for p, q in zip(observed, points, strict=True)
                ]
                if max(errors) <= tolerance:
                    matches.append(({"units": unit, "axis_transform": matrix}, max(errors)))
    sources = [capture["source"], reference["source"], *refs["reference_sources"]]
    if len(matches) != 1:
        return _candidate(
            sources=sources, missing=["unique_current_consumer_coordinate_mapping"], numeric_fit=fit
        )
    value, residual = matches[0]
    if scope == "processor":
        # Existing derived delivery really requires this exact map. Equality is
        # tested AFTER measurement, not supplied as a default or a proof flag.
        if value != {"units": "m", "axis_transform": [[1, 0, 0], [0, 1, 0], [0, 0, 1]]}:
            return _candidate(
                sources=sources,
                missing=["measured_canonical_metre_processor_mapping"],
                numeric_fit=fit,
            )
    else:
        require(scope == "decoded", "HOST_INPUT_COORDINATE_SCOPE_UNSUPPORTED")
    return _candidate(
        value,
        sources=sources,
        numeric_fit=fit,
        import_binding=_import_binding(capture),
        maximum_residual_mm=residual,
        coordinate_evidence_id="candidate:blender-coordinate:" + digest(sources),
    )


def _coordinates_for(capture, candidate):
    require(
        not candidate["source_missing"]
        and candidate["value"] is not None
        and candidate["import_binding"] == _import_binding(capture),
        "HOST_INPUT_COORDINATE_CAPTURE_PROFILE_CHANGED",
    )
    return candidate["value"]


def _point_lookup(points, tolerance):
    """Exact distance after a 27-cell broad phase; no first-nearest identity."""
    buckets = {}
    for index, point in enumerate(points):
        cell = tuple(math.floor(x / tolerance) for x in point)
        buckets.setdefault(cell, []).append(index)

    def unique(point):
        cell = tuple(math.floor(x / tolerance) for x in point)
        matches = []
        for offset in product((-1, 0, 1), repeat=3):
            key = tuple(a + b for a, b in zip(cell, offset, strict=True))
            for index in buckets.get(key, ()):
                if math.dist(point, points[index]) <= tolerance:
                    matches.append(index)
                    if len(matches) > 1:
                        return matches
        return matches

    return unique


def avatar_asset_candidate(
    capture,
    reference,
    coordinates,
    *,
    avatar_ref,
    profile_id,
    measurements,
    position_tolerance_mm,
    native_profile=None,
):
    from marvd_mcp.artifacts.mesh_observation import read_obj_geometry
    from marvd_mcp.artifacts.paths import InspectionLimits
    from marvd_mcp.garment_quality import canonical_vertices

    value, refs = capture["value"], reference["value"]
    require(
        value["source"]["format"] == "obj"
        and refs["artifact_sha256"] == value["source"]["sha256"]
        and refs.get("reference_sources"),
        "HOST_INPUT_AVATAR_ORIGINAL_OBJ_REFERENCE_REQUIRED",
    )
    mesh = read_obj_geometry(value["source"]["path"], limits=InspectionLimits())
    require(
        mesh["artifact"]["sha256"] == value["source"]["sha256"], "HOST_INPUT_AVATAR_OBJ_CHANGED"
    )
    indices, target = refs["vertex_indices"], refs["positions_mm"]
    require(
        5 <= len(indices) == len(target) <= 64
        and len(set(indices)) == len(indices)
        and all(type(i) is int and 0 <= i < len(mesh["vertices"]) for i in indices),
        "HOST_INPUT_AVATAR_UNIT_REFERENCE_POINTS_REQUIRED",
    )
    raw = [mesh["vertices"][i] for i in indices]
    native_lengths = [math.dist(raw[0], p) for p in raw[1:]]
    mm_lengths = [math.dist(target[0], p) for p in target[1:]]
    fit = unit_scale_candidate(
        native_lengths,
        mm_lengths,
        fit_indices=(0, 1),
        holdout_indices=tuple(range(2, len(native_lengths))),
        tolerance_mm=refs["tolerance_mm"],
    )
    scale = fit["mm_per_native_unit"]
    require(
        all(
            math.dist([x * scale for x in p], q) <= refs["tolerance_mm"]
            for p, q in zip(raw, target, strict=True)
        ),
        "HOST_INPUT_CURRENT_AVATAR_CONSUMER_REQUIRES_CANONICAL_SOURCE_AXES_AND_ORIGIN",
    )
    expected = [[x * scale for x in p] for p in mesh["vertices"]]
    mapping = _coordinates_for(capture, coordinates)
    require(
        _finite(position_tolerance_mm) and position_tolerance_mm > 0,
        "HOST_INPUT_LANDMARK_MATCH_TOLERANCE_REQUIRED",
    )
    find_original = _point_lookup(expected, position_tolerance_mm)
    bindings, preview = {}, {}
    for name, row in value.get("landmarks", {}).items():
        require(row.get("semantic_annotation"), "HOST_INPUT_LANDMARK_MEANING_UNANNOTATED:" + name)
        points = canonical_vertices(row["vertices_world"], mapping)
        matched = []
        for p in points:
            possible = find_original(p)
            require(len(possible) == 1, "HOST_INPUT_LANDMARK_ORIGINAL_VERTEX_AMBIGUOUS:" + name)
            matched.append(possible[0])
        require(
            len(set(matched)) == 3 and any(set(face) == set(matched) for face in mesh["faces"]),
            "HOST_INPUT_LANDMARK_ORIGINAL_TRIANGLE_MISSING:" + name,
        )
        bindings[name] = {
            "artifact_sha256": value["source"]["sha256"],
            "vertex_indices": matched,
            "weights": deepcopy(row["weights"]),
            "source_receipts": [
                capture["source"],
                reference["source"],
                {
                    "semantic_annotation": row["semantic_annotation"],
                    "blender_triangle": deepcopy(row),
                },
            ],
        }
        preview[name] = [
            sum(w * expected[i][axis] for i, w in zip(matched, row["weights"], strict=True))
            for axis in range(3)
        ]
    missing = []
    if not bindings:
        missing.append("avatar_landmarks_with_authored_semantic_labels")
    for name, definition in measurements.items():
        route = definition["landmarks"]
        require(
            type(route) is list
            and len(route) >= 2
            and all(label in bindings for label in route)
            and type(definition.get("closed", False)) is bool,
            "HOST_INPUT_ACTUAL_MEASUREMENT_LANDMARK_PATH_REQUIRED:" + name,
        )
    if not measurements:
        missing.append("avatar_measurement_landmark_paths")
    if native_profile is None:
        missing.append(
            "AVATAR_PROFILES." + profile_id + ".actual_import_readback_coordinate_source"
        )
    else:
        require(
            set(native_profile)
            >= {
                "import_operation",
                "readback_operation",
                "coordinates",
                "position_tolerance_mm",
                "source_receipts",
            }
            and native_profile["source_receipts"],
            "HOST_INPUT_ACTUAL_NATIVE_AVATAR_PROFILE_REQUIRED",
        )
    result = {
        "path": value["source"]["path"],
        "sha256": value["source"]["sha256"],
        "profile_id": profile_id,
        "landmarks": bindings,
        "measurements": deepcopy(measurements),
        "meters_per_asset_unit": scale / 1000.0,
    }
    return _candidate(
        result,
        sources=[capture["source"], reference["source"]],
        missing=missing,
        avatar_ref=avatar_ref,
        preview_landmarks_mm=preview,
        numeric_unit_fit=fit,
    )


def rig_pose_candidates(
    rig_capture,
    pose_captures,
    decoded_capture,
    coordinates,
    *,
    policy,
    decoded_coordinates=None,
    avatar_candidate=None,
):
    from marvd_mcp.garment_quality import canonical_vertices

    value = rig_capture["value"]
    rig = value["rig"]
    require(
        value["request"]["kind"] == "rig"
        and value["source"]["format"] == "blend"
        and value["request"]["rig_selection"].get("weighted_body_object"),
        "HOST_INPUT_ACTUAL_WEIGHTED_RIG_ASSET_REQUIRED",
    )
    require(not rig["unreplayed_pose_dependencies"], "HOST_INPUT_RIG_POSE_EVALUATOR_NOT_REPLAYABLE")
    bones = {
        name: {key: deepcopy(row[key]) for key in ("parent", "matrix_local")}
        for name, row in rig["bones"].items()
    }
    tolerance = policy["matrix_tolerance"]
    require(_finite(tolerance) and tolerance >= 0, "HOST_INPUT_MATRIX_COMPARISON_POLICY_REQUIRED")

    def same_bones(observed):
        return set(observed) == set(bones) and all(
            observed[name]["parent"] == row["parent"]
            and all(
                abs(a - b) <= tolerance
                for left, right in zip(
                    row["matrix_local"], observed[name]["matrix_local"], strict=True
                )
                for a, b in zip(left, right, strict=True)
            )
            for name, row in bones.items()
        )

    poses, missing, sources = {}, [], [rig_capture["source"]]
    for identifier, captured in pose_captures.items():
        pose = captured["value"]["rig"]
        require(
            same_bones(pose["bones"])
            and pose["matrix_world"] == rig["matrix_world"]
            and not pose["unreplayed_pose_dependencies"]
            and set(pose["pose_matrix_basis"]) == set(bones),
            "HOST_INPUT_POSE_SOURCE_RIG_OR_EVALUATOR_CHANGED:" + identifier,
        )
        poses[identifier] = deepcopy(pose["pose_matrix_basis"])
        sources.append(captured["source"])
    require(set(poses) == set(policy["pose_rules"]), "HOST_INPUT_POSE_POLICY_COVERAGE_CHANGED")
    if not poses:
        missing.append("named_saved_pose_assets_for_requested_deformation_poses")
    expected_decoded_bones = None
    if decoded_capture is None or decoded_coordinates is None:
        missing.append("actual_rig_export_and_fresh_process_import_capture")
    else:
        decoded = decoded_capture["value"]
        require(
            value["roundtrip"]["artifact"]["sha256"] == decoded["source"]["sha256"]
            and decoded["request"]["import_options"] == value["roundtrip"]["import_options"]
            and decoded.get("armature_count") == 1
            and set(decoded["rig"]["bones"]) == set(bones)
            and all(
                decoded["rig"]["bones"][name]["parent"] == row["parent"]
                for name, row in bones.items()
            ),
            "HOST_INPUT_RIG_EXPORT_IMPORT_BONE_MAPPING_UNSUPPORTED",
        )
        sources.append(decoded_capture["source"])
    coordinate = _coordinates_for(rig_capture, coordinates)
    if coordinate != {"units": "m", "axis_transform": [[1, 0, 0], [0, 1, 0], [0, 0, 1]]}:
        return _candidate(
            sources=sources,
            missing=["rig_asset_in_measured_canonical_metre_frame_for_existing_load_rig"],
        )
    if decoded_capture is not None and decoded_coordinates is not None:
        decoded_frame = _coordinates_for(decoded_capture, decoded_coordinates)

        def physical_bone(row, frame):
            origin = canonical_vertices([row["origin_world"]], frame)[0]
            matrix, basis = row["matrix_world"], frame["axis_transform"]
            axes = [
                [sum(basis[i][k] * matrix[k][j] for k in range(3)) for i in range(3)]
                for j in range(3)
            ]
            require(
                all(math.hypot(*axis) > 0 for axis in axes), "HOST_INPUT_BONE_REST_AXIS_DEGENERATE"
            )
            return origin, [[x / math.hypot(*axis) for x in axis] for axis in axes]

        require(
            _finite(policy["bone_position_tolerance_mm"])
            and policy["bone_position_tolerance_mm"] >= 0
            and _finite(policy["bone_axis_tolerance"])
            and policy["bone_axis_tolerance"] >= 0,
            "HOST_INPUT_PHYSICAL_BONE_COMPARISON_POLICY_REQUIRED",
        )
        for name, original in rig["bones"].items():
            expected_origin, expected_axes = physical_bone(original, coordinate)
            observed_origin, observed_axes = physical_bone(
                decoded_capture["value"]["rig"]["bones"][name], decoded_frame
            )
            require(
                math.dist(expected_origin, observed_origin) <= policy["bone_position_tolerance_mm"]
                and max(math.dist(a, b) for a, b in zip(expected_axes, observed_axes, strict=True))
                <= policy["bone_axis_tolerance"],
                "HOST_INPUT_RIG_EXPORTED_PHYSICAL_REST_FRAME_CHANGED:" + name,
            )
        # Expected raw decoder matrices come from the frozen reference-rig
        # export, not from the later garment file whose quality is being tested.
        expected_decoded_bones = {
            name: {key: deepcopy(row[key]) for key in ("parent", "matrix_local")}
            for name, row in decoded_capture["value"]["rig"]["bones"].items()
        }
    per_unit = {"mm": 1.0, "cm": 10.0, "m": 1000.0}[coordinate["units"]]
    centres = canonical_vertices([rig["bones"][name]["origin_world"] for name in bones], coordinate)
    origins = dict(zip(bones, centres, strict=True))
    regions = []
    for row in policy["joint_regions"]:
        first, second = row["origin_bone"], row["axis_towards_bone"]
        require(
            first in origins and second in origins and first != second,
            "HOST_INPUT_JOINT_REGION_ACTUAL_BONE_LABELS_REQUIRED",
        )
        vector = [b - a for a, b in zip(origins[first], origins[second], strict=True)]
        length = math.hypot(*vector)
        require(
            length > 0
            and _finite(row["radius_mm"])
            and row["radius_mm"] > 0
            and _finite(row["max_absolute_axis_cosine"])
            and 0 <= row["max_absolute_axis_cosine"] <= 1,
            "HOST_INPUT_JOINT_REGION_POLICY_INVALID",
        )
        regions.append(
            {
                "centre_mm": origins[first],
                "axis": [x / length for x in vector],
                "radius_mm": row["radius_mm"],
                "max_absolute_axis_cosine": row["max_absolute_axis_cosine"],
            }
        )
    if not regions:
        missing.append("joint_edge_flow_regions_tied_to_actual_bones")
    if avatar_candidate is None:
        missing.append("weighted_body_and_avatar_actual_landmark_frame_comparison")
    else:
        actual = {
            name: canonical_vertices([row["position_world"]], coordinate)[0]
            for name, row in value.get("landmarks", {}).items()
        }
        expected = avatar_candidate["preview_landmarks_mm"]
        labels = policy["avatar_alignment_landmarks"]
        require(
            len(labels) >= 4
            and all(name in actual and name in expected for name in labels)
            and all(
                math.dist(actual[name], expected[name]) <= policy["avatar_alignment_tolerance_mm"]
                for name in labels
            ),
            "HOST_INPUT_RIG_AND_AVATAR_COORDINATE_FRAME_CHANGED",
        )
    require(
        type(policy["max_influences"]) is int
        and policy["max_influences"] > 0
        and _finite(policy["max_transfer_distance_mm"])
        and policy["max_transfer_distance_mm"] > 0,
        "HOST_INPUT_SKIN_TRANSFER_POLICY_REQUIRED",
    )
    require(
        _finite(policy["weight_tolerance"])
        and policy["weight_tolerance"] >= 0
        and all(
            _finite(row["edge_length_ratio_min"])
            and _finite(row["edge_length_ratio_max"])
            and 0 < row["edge_length_ratio_min"] <= row["edge_length_ratio_max"]
            for row in policy["pose_rules"].values()
        ),
        "HOST_INPUT_SKIN_QUALITY_POLICY_REQUIRED",
    )
    weights = value["geometry"]["vertex_weights"]
    require(
        weights
        and all(
            row
            and not set(row) - set(bones)
            and all(_finite(w) and w >= 0 for w in row.values())
            and sum(row.values()) > 0
            for row in weights
        ),
        "HOST_INPUT_WEIGHTED_BODY_SOURCE_MISSING",
    )
    skinning = {
        "asset": {key: value["source"][key] for key in ("path", "sha256")},
        "armature_object": rig["armature_object"],
        "weighted_body_object": value["request"]["rig_selection"]["weighted_body_object"],
        "bones": sorted(bones),
        "target_skeleton": policy["target_skeleton"],
        "max_influences": policy["max_influences"],
        "max_transfer_distance_blender_units": policy["max_transfer_distance_mm"] / per_unit,
    }
    skeleton = {
        "bones": expected_decoded_bones,
        "matrix_tolerance": tolerance,
        "max_influences": policy["max_influences"],
        "weight_tolerance": policy["weight_tolerance"],
        "pose_rules": deepcopy(policy["pose_rules"]),
        "joint_regions": regions,
    }
    return _candidate(
        {"skinning": skinning, "poses": poses, "skeletons": {policy["target_skeleton"]: skeleton}},
        sources=sources,
        missing=missing,
    )


def material_decoding_candidate(capture, reference=None):
    """Match actual node/socket/image labels against an authored texture reference.

    Texture channel layout, color interpretation and tangent convention cannot
    be recovered merely from a filename, enum label or TANGENT-space node.
    """
    rows = capture["value"].get("materials", [])
    source = [capture["source"]]
    observed_spaces = {
        node["image"]["color_space"] for row in rows for node in row["nodes"] if node.get("image")
    }
    if not observed_spaces and not any(
        node["type"] == "NORMAL_MAP" for row in rows for node in row["nodes"]
    ):
        return _candidate(
            {
                "color_spaces": {},
                "packed_channels": [],
                "normal_tangent_convention": None,
                "normal_validation_receipts": [],
            },
            sources=source,
            material_scope="actual_capture_has_no_image_texture_nodes",
        )
    if reference is None:
        return _candidate(
            sources=source,
            missing=["texture_authoring_reference_for_actual_color_labels_and_normal_convention"],
            observed_color_space_labels=sorted(observed_spaces),
            raw_materials=deepcopy(rows),
        )
    ref = reference["value"]
    require(
        ref["capture_sha256"] == capture["source"]["sha256"] and ref.get("authoring_sources"),
        "HOST_INPUT_MATERIAL_REFERENCE_ORIGINALS_REQUIRED",
    )
    images = {node["image"]["sha256"] for row in rows for node in row["nodes"] if node.get("image")}
    require(set(ref["image_sha256s"]) == images, "HOST_INPUT_MATERIAL_IMAGE_SOURCE_CHANGED")
    require(
        observed_spaces <= set(ref["color_spaces"])
        and set(ref["color_spaces"].values()) <= {"sRGB", "linear", "data"},
        "HOST_INPUT_MATERIAL_COLOR_INTERPRETATION_MISSING",
    )
    missing, packed = [], []
    for template in ref.get("packed_channels", []):
        require(
            template["component"] in {"R", "G", "B", "A"} and template.get("authoring_sources"),
            "HOST_INPUT_PACKED_CHANNEL_REFERENCE_REQUIRED",
        )
        matches = []
        for material in rows:
            nodes = {node["id"]: node for node in material["nodes"]}
            for link in material["links"]:
                node = nodes[link["from_node"]]
                if (
                    node["type"] == template["node_type"]
                    and link["from_socket"] == template["output_socket"]
                ):
                    incoming = [
                        x
                        for x in material["links"]
                        if x["to_node"] == node["id"]
                        and x["to_socket"] == template["input_socket"]
                        and nodes[x["from_node"]]["type"] == "TEX_IMAGE"
                    ]
                    if len(incoming) == 1:
                        matches.append(link)
        require(matches, "HOST_INPUT_PACKED_CHANNEL_NODE_PATH_UNOBSERVED")
        packed.append(
            {
                key: deepcopy(template[key])
                for key in ("node_type", "output_socket", "input_socket", "channel", "component")
            }
        )
        packed[-1]["validation_receipts"] = [reference["source"], *template["authoring_sources"]]
    normal_nodes = [node for row in rows for node in row["nodes"] if node["type"] == "NORMAL_MAP"]
    normal_receipts, convention = [], None
    if normal_nodes:
        require(
            all(node.get("space") == "TANGENT" for node in normal_nodes),
            "HOST_INPUT_NORMAL_MAP_SPACE_UNSUPPORTED",
        )
        if not ref.get("normal_tangent_convention") or not ref.get("normal_authoring_sources"):
            missing.append("actual_normal_tangent_convention_and_export_import_reference")
        else:
            convention = ref["normal_tangent_convention"]
            normal_receipts = [reference["source"], *ref["normal_authoring_sources"]]
    result = {
        "color_spaces": deepcopy(ref["color_spaces"]),
        "packed_channels": packed,
        "normal_tangent_convention": convention,
        "normal_validation_receipts": normal_receipts,
    }
    return _candidate(result, sources=[*source, reference["source"]], missing=missing)


def export_profile_fields(
    reference_capture, decoded_capture, coordinate, *, processor_coordinate, profile_policy
):
    """Populate the existing derived profile fields after actual exporter readback.

    No installer action occurs. Export file units still require an independent
    file-format reference; a successful importer roundtrip alone is insufficient.
    """
    ref, observed = reference_capture["value"], decoded_capture["value"]
    require(
        ref["request"]["kind"] == "mesh"
        and ref["source"]["format"] == "obj"
        and _coordinates_for(reference_capture, processor_coordinate)
        == {"units": "m", "axis_transform": [[1, 0, 0], [0, 1, 0], [0, 0, 1]]},
        "HOST_INPUT_ACTUAL_CANONICAL_NATIVE_OBJ_IMPORT_TRIAL_REQUIRED",
    )
    trial = ref["roundtrip"]
    require(
        trial["artifact"]["sha256"] == observed["source"]["sha256"]
        and trial["format"] == observed["source"]["format"]
        and trial["import_options"] == observed["request"]["import_options"],
        "HOST_INPUT_EXPORT_FRESH_IMPORT_PAIRING_CHANGED",
    )
    _coordinates_for(decoded_capture, coordinate)
    missing = []
    if not profile_policy.get("file_unit_reference"):
        missing.append("independent_exported_file_unit_reference")
    else:
        require(
            _finite(profile_policy["meters_per_unit"]) and profile_policy["meters_per_unit"] > 0,
            "HOST_INPUT_EXPORT_FILE_UNIT_INVALID",
        )
    field = {
        "format": trial["format"],
        "export_options": deepcopy(trial["export_options"]),
        "source_import_options": deepcopy(ref["request"].get("import_options")),
        "validation_receipts": [reference_capture["source"], decoded_capture["source"]],
        "coordinate_evidence_id": coordinate["coordinate_evidence_id"],
    }
    if not missing:
        field["meters_per_unit"] = profile_policy["meters_per_unit"]
    return _candidate(
        field,
        sources=field["validation_receipts"],
        missing=missing,
        processor_coordinates=deepcopy(processor_coordinate["value"]),
        decoded_coordinates=deepcopy(coordinate["value"]),
        decoded_import_options=deepcopy(observed["request"]["import_options"]),
    )


def configuration_fragments(
    *,
    blender,
    avatar_assets,
    exports,
    material,
    rig_by_format,
    output_policies,
    observation_policy,
    existing_consumer_candidates=None,
):
    """Export existing config fields, keeping incomplete candidates non-installable.

    observation_policy is explicitly supplied output policy, not a measurement:
    max_vertices, max_geometry_work, approved_source_roots and silhouette_views.
    output_policies contain the actual requested IDs/files/quality/face budgets.
    """
    required_observation = {
        "max_vertices",
        "max_geometry_work",
        "approved_source_roots",
        "silhouette_views",
    }
    require(
        set(observation_policy) == required_observation
        and all(
            type(observation_policy[key]) is int and observation_policy[key] > 0
            for key in ("max_vertices", "max_geometry_work")
        ),
        "HOST_INPUT_OUTPUT_POLICY_REQUIRED",
    )
    require(set(exports) == set(output_policies), "HOST_INPUT_OUTPUT_FORMAT_COVERAGE_CHANGED")
    fragments = {
        "avatar_assets": {},
        "observation": {
            **deepcopy(observation_policy),
            "blender": deepcopy(blender["value"]),
            "material_decoding": deepcopy(material["value"]),
            "formats": {},
        },
        "derived_profiles": {},
        "consumers": {},
    }
    missing = [*blender["source_missing"], *material["source_missing"]]
    sources = [*blender["source_receipts"], *material["source_receipts"]]
    for name, item in avatar_assets.items():
        require(item["avatar_ref"] == name, "HOST_INPUT_AVATAR_REFERENCE_CHANGED")
        fragments["avatar_assets"][name] = deepcopy(item["value"])
        missing.extend(item["source_missing"])
        sources.extend(item["source_receipts"])
    processor_maps = set()
    for format, item in exports.items():
        missing.extend(item["source_missing"])
        sources.extend(item["source_receipts"])
        if item["value"] is None:
            missing.append("derived_profiles." + format)
            continue
        policy = output_policies[format]
        row = {
            **deepcopy(item["value"]),
            **{
                key: deepcopy(policy[key])
                for key in (
                    "id",
                    "expected_files",
                    "require_materials",
                    "consumer_expectation",
                    "retopology",
                )
            },
        }
        processor_maps.add(canonical_bytes(item["processor_coordinates"]))
        skeletons, poses, skinning = {}, {}, None
        if policy["skinned"]:
            rig = rig_by_format.get(format)
            if rig is None or rig["value"] is None:
                missing.append("actual_rig_pose_reference_for_" + format)
            else:
                missing.extend(rig["source_missing"])
                sources.extend(rig["source_receipts"])
                skinning, poses, skeletons = (
                    deepcopy(rig["value"][key]) for key in ("skinning", "poses", "skeletons")
                )
        require(
            set(poses) == set(policy["deformation_poses"]),
            "HOST_INPUT_REQUESTED_POSES_NOT_CAPTURED",
        )
        row.update(skinning=skinning, poses=poses)
        fragments["derived_profiles"][format] = row
        fragments["observation"]["formats"][format] = {
            "import_options": deepcopy(item["decoded_import_options"]),
            "decoded_coordinates": deepcopy(item["decoded_coordinates"]),
            "poses": poses,
            "skeletons": skeletons,
        }
        if policy["require_consumer"] and format == "gltf":
            fragments["consumers"][format] = {
                "kind": "blender_generated_gltf",
                "format": "gltf",
                "blender": deepcopy(blender["value"]),
                "import_options": deepcopy(item["decoded_import_options"]),
                "decoded_coordinates": deepcopy(item["decoded_coordinates"]),
                "max_vertices": observation_policy["max_vertices"],
                "poses": poses,
            }
        elif policy["require_consumer"]:
            consumer = (existing_consumer_candidates or {}).get(format)
            if consumer is None or consumer["value"] is None:
                missing.append("existing_" + format + "_consumer_constructor_configuration")
            else:
                fragments["consumers"][format] = deepcopy(consumer["value"])
                missing.extend(consumer["source_missing"])
                sources.extend(consumer["source_receipts"])
    if len(processor_maps) == 1:
        fragments["observation"]["processor_coordinates"] = json.loads(next(iter(processor_maps)))
    else:
        missing.append("one_measured_canonical_metre_processor_frame")
    return _candidate(
        fragments,
        sources=sources,
        missing=missing,
        installation_scope="existing_original_evidence_review_and_paired_source_installation_only",
    )
