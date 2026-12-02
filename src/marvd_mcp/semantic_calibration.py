"""numeric/source builders for independent semantic calibrations.

Every result is a review candidate. Exact native receipts, UI readings and
artifact hashes remain installation inputs. No 2D-mm record qualifies particle
distance, cloth coordinates, grain handedness or arrangement offsets.
"""

from __future__ import annotations

import math
from copy import deepcopy

from marvd_mcp.calibration_numeric_candidates import (
    coordinate_mapping_candidate,
    unit_scale_candidate,
)
from marvd_mcp.shared import build_qualification as builds
from marvd_mcp.shared.codec import canonical_bytes, digest


def _require(value, reason):
    if not value:
        raise ValueError(reason)


def _finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def _sources(samples):
    rows = [source for sample in samples for source in sample.get("source_receipts", [])]
    _require(
        rows and all(type(row) is dict and row for row in rows),
        "ORIGINAL_EXPERIMENT_SOURCES_REQUIRED",
    )
    return rows


def record_candidate(
    feature, calibration, *, runtime_manifest, executable_sha256, signature_keys, source_receipts
):
    source = builds.source_contract()
    return {
        "feature": feature,
        "executable_sha256": executable_sha256,
        "md_build": runtime_manifest["md_build"],
        "python_abi": runtime_manifest["python_abi"],
        "dispatcher_version": source["dispatcher_version"],
        "source_version": source["source_version"],
        "signatures": builds.signature_rows(
            builds.runtime_signatures(runtime_manifest, signature_keys)
        ),
        "calibration_json": canonical_bytes(calibration).decode(),
        "evidence_id": "candidate:" + feature + ":" + digest(source_receipts),
        "legacy": False,
    }


def grain_vector_from_captured_pixels(
    native_corners_mm, corner_pixels, grain_pixels, *, tolerance_mm
):
    """UIA fallback: manually labelled actual screenshot, with one held-out corner.

    Readable screenshot labels are observations, not synthetic renderings. The
    transform calibrates the actual 2D viewport from native corner coordinates;
    no guessed screen-Y convention or pixel-to-mm scale is used.
    """
    from marvd_mcp.uv_boundary_alignment import affine_from_three, transform2

    _require(
        len(native_corners_mm) == len(corner_pixels) >= 4 and len(grain_pixels) == 2,
        "SCREENSHOT_CORNER_AND_GRAIN_LABELS_REQUIRED",
    )
    matrix = affine_from_three(corner_pixels[:3], native_corners_mm[:3])
    _require(
        all(
            math.dist(transform2(matrix, pixel), point) <= tolerance_mm
            for pixel, point in zip(corner_pixels, native_corners_mm, strict=True)
        ),
        "SCREENSHOT_VIEWPORT_MAPPING_INCONSISTENT",
    )
    start, end = [transform2(matrix, p) for p in grain_pixels]
    vector = [end[i] - start[i] for i in range(2)]
    length = math.hypot(*vector)
    _require(length > tolerance_mm, "SCREENSHOT_GRAIN_DIRECTION_UNRESOLVED")
    return [value / length for value in vector]


def grain_basis_candidate(samples, *, tolerance_degrees):
    """Actual setter/getter normalization plus independent displayed directions.

    Samples include requested_degrees, returned_degrees, vector_native2d,
    directed (actual arrow, not an assumed sign), and original source_receipts.
    Include distinct non-cardinal angles and normalization observations around
    the observed period. Ambiguous 180/360 conventions remain unavailable.
    """
    _require(
        len(samples) >= 4 and 0 < tolerance_degrees <= 0.001,
        "GRAIN_CALIBRATION_EXCITATION_REQUIRED",
    )
    sources = _sources(samples)
    for row in samples:
        _require(
            _finite(row["requested_degrees"])
            and _finite(row["returned_degrees"])
            and len(row["vector_native2d"]) == 2
            and all(_finite(x) for x in row["vector_native2d"])
            and abs(math.hypot(*row["vector_native2d"]) - 1) <= 1e-9
            and type(row["directed"]) is bool,
            "GRAIN_OBSERVATION_INVALID",
        )
    candidates = []
    first = samples[0]
    for period in (180, 360):
        if not all(
            abs((row["requested_degrees"] % period) - row["returned_degrees"]) <= tolerance_degrees
            for row in samples
        ):
            continue
        for sign, rotation in ((1, "counterclockwise"), (-1, "clockwise")):
            theta = math.atan2(first["vector_native2d"][1], first["vector_native2d"][0])
            zero_angle = theta - math.radians(sign * first["returned_degrees"])
            zero = [math.cos(zero_angle), math.sin(zero_angle)]
            errors = []
            for row in samples:
                expected = zero_angle + math.radians(sign * row["returned_degrees"])
                observed = math.atan2(row["vector_native2d"][1], row["vector_native2d"][0])
                signed_error = math.degrees(
                    math.atan2(math.sin(expected - observed), math.cos(expected - observed))
                )
                error = abs(signed_error)
                if not row["directed"]:
                    error = min(error, abs(180 - error))
                errors.append(error)
            if max(errors) <= tolerance_degrees:
                candidates.append(
                    {
                        "zero_axis": zero,
                        "positive_rotation": rotation,
                        "period_degrees": period,
                        "tolerance_degrees": tolerance_degrees,
                        # NativeAngleBasis currently consumes string receipt IDs.
                        "validation_receipts": ["observation:" + digest(row) for row in sources],
                    }
                )
    _require(len(candidates) == 1, "GRAIN_ZERO_SIGN_OR_PERIOD_NOT_INDEPENDENTLY_RESOLVED")
    return {
        "calibration": candidates[0],
        "source_receipts": sources,
        "candidate_only": True,
        "registry_write_performed": False,
    }


def arrangement_basis_candidate(offset_samples, *, tolerance_mm):
    """Fit independently observed world translation from actual integer offsets.

    Four non-coplanar native offsets fit; subsequent offsets are holdouts. World
    origins come from same-artifact UV-rest/3D correspondence of the actual
    arrangement probe, not requested target positions. Orientation zero/sign/
    period uses grain_basis_candidate on separate actual orientation probes.
    """
    _require(len(offset_samples) >= 5, "ARRANGEMENT_OFFSET_HOLDOUT_REQUIRED")
    sources = _sources(offset_samples)
    raw = [row["native_offset"] for row in offset_samples]
    actual = [row["observed_origin_mm"] for row in offset_samples]
    _require(
        all(len(p) == 3 and all(type(x) is int for x in p) for p in raw),
        "ACTUAL_INTEGER_ARRANGEMENT_OFFSETS_REQUIRED",
    )
    fit = coordinate_mapping_candidate(
        raw,
        actual,
        fit_indices=(0, 1, 2, 3),
        holdout_indices=tuple(range(4, len(raw))),
        tolerance_mm=tolerance_mm,
        orthogonality_tolerance=1e-8,
    )
    # InstalledLandmarkFrame matrices must really be orthonormal at <=1e-8.
    axes = fit["axis_transform_candidate"]
    _require(fit["maximum_orthogonality_error"] <= 1e-8, "ARRANGEMENT_OFFSET_FRAME_UNSUPPORTED")
    return {
        "mm_per_native_offset": fit["mm_per_export_unit"],
        "position_mm": fit["translation_mm_candidate"],
        "world_axes": axes,
        # Here the landmark-local axes are DEFINED by the observed offset axes.
        # For an anatomical frame A instead, use transpose(axes) @ A explicitly.
        "offset_to_native": [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
        "fit": fit,
        "source_receipts": sources,
        "candidate_only": True,
    }


def simulation_control_candidate(trials, *, binding_contracts):
    """Match root simulation_completion's actual exact-build record schema."""
    _require(trials, "ACTUAL_CPU_SIMULATION_TRIALS_REQUIRED")
    _require(
        binding_contracts.get("Simulate", {}).get("return_contract") == "BooleanSuccess"
        and binding_contracts["Simulate"].get("postcondition_adapter") == "fixed_steps_completed"
        and binding_contracts.get("SetSimulationQuality", {}).get("return_contract")
        == "VoidReadback"
        and binding_contracts["SetSimulationQuality"].get("postcondition_adapter")
        == "cpu_simulation_quality_matches",
        "OBSERVED_SIMULATION_BINDINGS_REQUIRED",
    )
    sources, pairs, steps = _sources(trials), set(), []
    for row in trials:
        pair = row["quality_pair"]
        _require(
            type(pair) in (list, tuple)
            and len(pair) == 2
            and all(type(x) is int for x in pair)
            and pair[1] == 0
            and row["quality_readback"] == list(pair)
            and row["set_return"] is None
            and row["simulate_return"] is True
            and type(row["steps"]) is int
            and row["steps"] > 0
            and row.get("fixed_steps_postcondition") == "passed",
            "CPU_CONTROL_RETURN_OR_READBACK_NOT_OBSERVED",
        )
        pairs.add(tuple(pair))
        steps.append(row["steps"])
    advertised = binding_contracts["Simulate"].get("max_call_steps")
    _require(
        type(advertised) is int and advertised > 0 and max(steps) <= advertised,
        "SIMULATION_CALL_BOUND_UNOBSERVED",
    )
    return {
        "calibration": {
            "execution_model": "synchronous_bounded_cpu_chunks",
            "max_call_steps": min(max(steps), advertised),
            "quality_pairs": [list(p) for p in sorted(pairs)],
            "validation_receipts": sources,
        },
        "candidate_only": True,
    }


def arrangement_record_calibration(offset_candidate, orientation_candidate):
    """Convert measured angle convention into placement_values' inverse mapping."""
    basis = orientation_candidate["calibration"]
    sign = 1 if basis["positive_rotation"] == "counterclockwise" else -1
    physical_zero = math.degrees(math.atan2(basis["zero_axis"][1], basis["zero_axis"][0]))
    return {
        "mm_per_native_offset": offset_candidate["mm_per_native_offset"],
        "orientation_zero_degrees": (-sign * physical_zero) % basis["period_degrees"],
        "orientation_sign": sign,
        "orientation_period_degrees": basis["period_degrees"],
        "validation_receipts": [
            *offset_candidate["source_receipts"],
            *orientation_candidate["source_receipts"],
        ],
    }


def particle_distance_candidate(samples, *, tolerance_mm):
    """Independent UI particle-distance property, separate from 2D length units.

    Each actual GetParticleDistanceOfPattern value is paired with that native
    property editor's own unit-bearing UI reading and remeshed artifact summary.
    A request value or average mesh edge length is not the physical reference.
    """
    _require(4 <= len(samples) <= 32, "PARTICLE_DISTANCE_FIT_AND_HOLDOUT_REQUIRED")
    sources = _sources(samples)
    raw = [row["native_particle_distance"] for row in samples]
    ui_mm = [row["independent_property_mm"] for row in samples]
    fit = unit_scale_candidate(
        raw,
        ui_mm,
        fit_indices=(0, 1),
        holdout_indices=tuple(range(2, len(samples))),
        tolerance_mm=tolerance_mm,
    )
    _require(
        all(
            row.get("artifact_sha256")
            and row.get("remesh_source_receipts")
            and type(row.get("vertex_count")) is int
            and row["vertex_count"] > 0
            for row in samples
        ),
        "ACTUAL_PARTICLE_DISTANCE_REMESH_OBSERVATIONS_REQUIRED",
    )
    return {
        "calibration": {
            "mm_per_native_particle_unit": fit["mm_per_native_unit"],
            "native_property": "GetParticleDistanceOfPattern",
            "independent_reference": "particle_distance_UI_property_with_its_display_unit",
            "observed_native_values": raw,
            "observed_property_mm": ui_mm,
            "fit_indices": fit["fit_indices"],
            "holdout_indices": fit["holdout_indices"],
            "residuals_mm": fit["residuals_mm"],
            "validation_receipts": sources,
        },
        "candidate_only": True,
    }


def cloth_position_mapping_candidate(
    raw_positions, exported_landmarks_mm, labelled_raw_indices, *, tolerance_mm, source_receipts
):
    """Fit raw GetClothPositions triplets using independently labelled landmarks.

    Four non-coplanar fitting landmarks + holdouts are mandatory. A single flat
    panel cannot qualify a 3D basis. This feature maps positions only; the API's
    List[float] has no persistent vertex IDs and grants no remesh lineage.
    """
    _require(
        type(raw_positions) is list
        and len(raw_positions) % 3 == 0
        and 0 < len(raw_positions) <= 600000
        and all(_finite(x) for x in raw_positions),
        "BOUNDED_RAW_CLOTH_OUTPUT_ARGUMENT_REQUIRED",
    )
    points = [raw_positions[i : i + 3] for i in range(0, len(raw_positions), 3)]
    _require(
        5 <= len(labelled_raw_indices) <= 64
        and len(set(labelled_raw_indices)) == len(labelled_raw_indices)
        and all(type(i) is int and 0 <= i < len(points) for i in labelled_raw_indices),
        "INDEPENDENT_CLOTH_LANDMARK_CORRESPONDENCE_REQUIRED",
    )
    fit = coordinate_mapping_candidate(
        [points[i] for i in labelled_raw_indices],
        exported_landmarks_mm,
        fit_indices=(0, 1, 2, 3),
        holdout_indices=tuple(range(4, len(labelled_raw_indices))),
        tolerance_mm=tolerance_mm,
        orthogonality_tolerance=1e-8,
    )
    _require(type(source_receipts) is list and source_receipts, "CLOTH_SOURCE_ORIGINALS_REQUIRED")
    return {
        "calibration": {
            "api": "utility_api.GetClothPositions",
            "layout": "flat_xyz_triplets_from_actual_output_argument",
            "mm_per_native_position_unit": fit["mm_per_export_unit"],
            "axis_transform": fit["axis_transform_candidate"],
            "translation_mm": fit["translation_mm_candidate"],
            "fit_indices": fit["fit_indices"],
            "holdout_indices": fit["holdout_indices"],
            "residuals_mm": fit["residuals_mm"],
            "validation_receipts": deepcopy(source_receipts),
            "native_persistent_vertex_ids_verified": False,
            "native_atomic_capture_verified": False,
            "index_scope": "one_GetClothPositions_return_buffer_only",
        },
        "candidate_only": True,
    }


def current_landmark_frame(
    *,
    runtime_identity,
    source_scope,
    unit_binding,
    selected_basis,
    avatar_names,
    avatar_properties,
    arrangement_catalog,
    template,
    authenticated_asset_binding,
):
    """Produce the actual current InstalledLandmarkFrame used by placement_values.

    Native getters and the asset binding are collected/authenticated by the
    calling parent stage. Static source data stores calibrated geometry, not a
    reusable old document epoch. The current scope is bound only here.
    """
    from marvd_mcp.shared.arrangement import select_arrangement
    from marvd_mcp.shared.native_pattern_binding import _identity
    from marvd_mcp.shared.native_semantic_arrangement import InstalledLandmarkFrame, _landmarks

    scope = _identity(source_scope)
    avatar_ref = template["avatar_ref"]
    _require(
        type(avatar_names) is list and avatar_names.count(avatar_ref) == 1,
        "ARRANGEMENT_CURRENT_AVATAR_AMBIGUOUS",
    )
    index = avatar_names.index(avatar_ref)
    _require(
        authenticated_asset_binding["source_sha256"] == template["asset_source_sha256"]
        and authenticated_asset_binding["avatar_ref"] == avatar_ref
        and authenticated_asset_binding["document_id"] == scope["document_id"]
        and authenticated_asset_binding.get("source_receipts"),
        "ARRANGEMENT_ORIGINAL_ASSET_BINDING_REQUIRED",
    )
    _require(
        digest(avatar_properties) == template["avatar_properties_sha256"]
        and digest(arrangement_catalog) == template["arrangement_catalog_sha256"],
        "ARRANGEMENT_ASSET_PROPERTIES_OR_CATALOG_CHANGED",
    )
    calibration = selected_basis["calibration"]
    _require(
        selected_basis["binding"]["feature"] == "arrangement_metadata_basis"
        and selected_basis["binding"]["executable_sha256"] == unit_binding["executable_sha256"]
        and selected_basis["binding"]["source"] == builds.source_contract(),
        "ARRANGEMENT_INSTALLED_EXACT_BASIS_REQUIRED",
    )
    for row in template["landmarks"].values():
        select_arrangement(
            arrangement_catalog, index=row["arrangement_index"], name=row["arrangement_name"]
        )
    frame = InstalledLandmarkFrame(
        **runtime_identity,
        scope_sha256=digest(scope),
        avatar_ref=avatar_ref,
        avatar_index=index,
        avatar_properties_sha256=digest(avatar_properties),
        arrangement_catalog_sha256=digest(arrangement_catalog),
        landmarks_json=canonical_bytes(template["landmarks"]).decode(),
        **{
            key: calibration[key]
            for key in (
                "mm_per_native_offset",
                "orientation_zero_degrees",
                "orientation_sign",
                "orientation_period_degrees",
            )
        },
        evidence_id=selected_basis["evidence_id"],
        validation_receipts=tuple(template["validation_receipts"]),
        build_qualification=selected_basis["binding"],
    )
    _landmarks(frame)
    return frame


def boolean_property_descriptor(before_false, after_true, restored_false, *, source_receipts):
    """Find actual boolean getter-JSON leaves changed by a known toggle experiment.

    Uses only keys/indices present in raw results. Multiple changed bool leaves
    require a separately observed UI/property match; never choose the first.
    Repeat the same candidate path on a holdout pattern before installation.
    """

    def leaves(value, path=()):
        if type(value) is dict:
            return {
                k: v
                for key, child in value.items()
                for k, v in leaves(child, path + (key,)).items()
            }
        if type(value) is list:
            return {
                k: v
                for key, child in enumerate(value)
                for k, v in leaves(child, path + (key,)).items()
            }
        return {path: value}

    a, b, c = (leaves(value) for value in (before_false, after_true, restored_false))
    matches = [
        list(path)
        for path, value in a.items()
        if value is False and b.get(path) is True and c.get(path) is False
    ]
    _require(len(matches) == 1 and source_receipts, "BOOLEAN_PROPERTY_DESCRIPTOR_NOT_UNIQUE")
    return {
        "path": matches[0],
        "value_type": "bool",
        "false_value": False,
        "true_value": True,
        "source_receipts": deepcopy(source_receipts),
        "candidate_only": True,
    }
