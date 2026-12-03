"""parent-owned semantic phases for generated garments at 137431e7.

Imported by production_route after deployment. SDK names come from the pinned
native semantic sources; boolean-strengthen support additionally requires an
actual installed property descriptor, never the unrelated solidify float.
"""

from __future__ import annotations

import math
from copy import deepcopy

from marvd_mcp.generated_observation_provider import feature_requirements
from marvd_mcp.installed_measurement_provider import (
    _native_return,
    _stage_value,
    native_observed_options,
    prepare_measurement_observation,
)
from marvd_mcp.semantic_calibration import current_landmark_frame
from marvd_mcp.shared import build_qualification as builds
from marvd_mcp.shared.codec import canonical_bytes, digest, loads


def _require(value, reason):
    if not value:
        raise ValueError(reason)


def _feature(session, name, keys):
    runtime = session._runtime_snapshot
    return builds.select_build_contract(
        name,
        executable_sha256=session.instance.to_dict()["executable_identity"],
        md_build=runtime["md_build"],
        python_abi=runtime["python_abi"],
        source=builds.source_contract(),
        signatures=builds.runtime_signatures(runtime, keys),
    )


def _record(context, plan, feature, projection, sources, *, extra=None):
    requirements = feature_requirements(plan)[feature]
    value = {
        "state": "verified" if requirements else "not_requested",
        "requirements_sha256": digest(requirements),
        "source_request_ids": list(dict.fromkeys(row["request_id"] for row in sources)),
        "observed_projection": projection,
    }
    if extra is not None:
        value.update(extra)
    context.record.setdefault("generated_feature_receipts", {})[feature] = value
    return {
        "status": "ok",
        "effect_state": "applied" if requirements else "none",
        "postcondition_state": "passed",
        "feature_receipt": value,
    }


def grainline(parent, plan, context, installed_bundle):
    from marvd_mcp.shared.native_grainline import SIGNATURES, _angle, _observed_vector

    requirements = feature_requirements(plan)["grain"]
    if not requirements:
        return _record(context, plan, "grain", [], [])
    session = context.session
    context.require(session)
    selected = _feature(
        session,
        "native_grainline_angle",
        [("pattern_api", name) for name in {**builds.PATTERN_SIGNATURES, **SIGNATURES}],
    )
    basis = selected["calibration"]
    sources, projection = [], []
    for row in requirements:
        panel, requested = row["panel_id"], row["grainline"]
        vector = [requested["x"], requested["y"]] if type(requested) is dict else list(requested)
        _require(
            len(vector) == 2
            and all(type(x) in (int, float) and math.isfinite(x) for x in vector)
            and math.hypot(*vector) > 0,
            "REQUESTED_GRAIN_VECTOR_INVALID",
        )
        vector = [x / math.hypot(*vector) for x in vector]
        index = context.indices[panel]
        angle = _angle(vector, basis)
        returned, source = _stage_value(
            context,
            (plan.plan_id, "grain", panel, "set"),
            "pattern_api",
            "SetPatternPieceGrainDirection",
            [index, float(angle)],
        )
        _require(returned is None, "GRAIN_SETTER_RETURN_UNCONFIRMED")
        sources.append(source)
        actual, source = _stage_value(
            context,
            (plan.plan_id, "grain", panel, "get"),
            "pattern_api",
            "GetPatternPieceGrainDirection",
            [index],
        )
        _require(
            type(actual) in (int, float) and math.isfinite(actual),
            "GRAIN_NATIVE_READBACK_UNAVAILABLE",
        )
        sources.append(source)
        observed = _observed_vector(actual, basis)
        error = abs(
            math.degrees(
                math.atan2(
                    vector[0] * observed[1] - vector[1] * observed[0],
                    vector[0] * observed[0] + vector[1] * observed[1],
                )
            )
        )
        if basis["period_degrees"] == 180:
            error = min(error, abs(180 - error))
        _require(error <= basis["tolerance_degrees"], "GRAIN_SEMANTIC_READBACK_MISMATCH")
        projection.append(
            {
                "panel_id": panel,
                "native_angle": actual,
                "vector_rest2d": observed,
                "calibration_id": selected["evidence_id"],
            }
        )
    return _record(context, plan, "grain", projection, sources)


def _source_scope(context, key):
    operation = context.session.operation("authoring_context")
    options = native_observed_options(context, operation, key)
    missing = set(context.session.binding(operation).get("preconditions", ())) - set(
        options["observed_preconditions"]
    )
    _require(not missing, "SEMANTIC_SCOPE_PRECONDITION_REQUIRED_INPUT:" + ",".join(sorted(missing)))
    answer = context.stages.call(key, operation, timeout=30, **options)
    _require(
        answer.get("api_outcome") == "success"
        and answer.get("transport_state") == "responded"
        and answer.get("effect_state") != "unknown"
        and answer.get("request_id"),
        "SEMANTIC_CURRENT_SOURCE_SCOPE_UNAVAILABLE",
    )
    value = _native_return(answer["result"])
    from marvd_mcp.shared.native_pattern_binding import _identity

    return _identity(value), {"request_id": answer["request_id"], "native_result": deepcopy(answer)}


def _pivot(points, rule):
    if rule == "bounding_box_center":
        return [(min(p[i] for p in points) + max(p[i] for p in points)) / 2 for i in range(2)]
    if rule == "area_centroid":
        terms = [
            (a[0] * b[1] - b[0] * a[1], a, b)
            for a, b in zip(points, points[1:] + points[:1], strict=False)
        ]
        area2 = sum(term for term, _, _ in terms)
        _require(abs(area2) > 1e-12, "PLACEMENT_PIVOT_DEGENERATE")
        return [sum((a[i] + b[i]) * term for term, a, b in terms) / (3 * area2) for i in range(2)]
    raise ValueError("CALIBRATED_PLACEMENT_PIVOT_RULE_REQUIRED")


def _placement_projection(measurement, context, plan, requested, frame, descriptor):
    """Actual OBJ/UV projection after arrangement, before simulation.

    Descriptor is independently measured on multiple asymmetric probes. A
    requested pivot/axis is not an observed physical point. Flat mode checks
    actual material probes; curved mode needs the explicit sampled surface
    extension described in the package, not a pretend flat result.
    """
    from marvd_mcp.garment_rest import _source_paths
    from marvd_mcp.garment_uv_rest import map_uv_panel
    from marvd_mcp.shared.native_semantic_arrangement import placement_values

    _require(
        descriptor.get("validation_receipts")
        and descriptor.get("mode") == "rigid_flat_material_frame",
        "ACTUAL_PLACEMENT_SURFACE_DESCRIPTOR_REQUIRED",
    )
    prepare_measurement_observation(measurement, context, plan)
    observation = measurement.observe(
        context,
        expected_panels=[p.id for p in plan.spec.panels],
        avatar_ref=plan.spec.avatar_ref,
        phase_key=(plan.plan_id, "arrangement_projection"),
    )
    source = measurement.rest_observer().qualification_observer(context, observation)
    projection = []
    patterns = {pattern.id: pattern for pattern in plan.recipe.patterns}
    for entry in requested:
        panel = entry["panel_id"]
        placement = {
            key: entry[key]
            for key in ("avatar_ref", "avatar_landmark", "offset_mm", "rotation_degrees", "layer")
        }
        landmark, _, _, world_target = placement_values(placement, frame)
        _require(landmark["shape"] == "Flat", "CURVED_PLACEMENT_REFERENCE_GRID_REQUIRED")
        mesh, row = observation["garments"][panel], source.value["panels"][panel]
        rest = map_uv_panel(mesh, row)
        points = [edge["start_mm"] for edge in _source_paths(patterns[panel])["outline"]["edges"]]
        pivot = _pivot(points, descriptor["pivot_rule"])
        local = descriptor["rest_axes_in_landmark"]  # observed 3x2, not assumed x/y
        theta = math.radians(entry["rotation_degrees"][2])
        directions = []
        for j in range(2):
            v = [local[i][j] for i in range(3)]
            rotated = [
                math.cos(theta) * v[0] - math.sin(theta) * v[1],
                math.sin(theta) * v[0] + math.cos(theta) * v[1],
                v[2],
            ]
            direction = [
                sum(landmark["world_axes"][i][k] * rotated[k] for k in range(3)) for i in range(3)
            ]
            directions.append(direction)
        # Inspect actual corners throughout the panel. A concave panel's area
        # centroid may lie outside cloth; do not invent a sampled physical point
        # there. The calibrated pivot anchors the full measured affine frame.
        maximum_error, checked_corners, samples = 0.0, 0, []
        for face, rest_triangle in zip(mesh["faces"], rest["face_rest2d"], strict=True):
            for vertex, material in zip(face, rest_triangle, strict=True):
                actual = mesh["vertices"][vertex]
                expected = [
                    world_target[i]
                    + sum((material[j] - pivot[j]) * directions[j][i] for j in range(2))
                    for i in range(3)
                ]
                error = math.dist(actual, expected)
                maximum_error = max(maximum_error, error)
                checked_corners += 1
                if len(samples) < 12:
                    samples.append(
                        {
                            "material_mm": material,
                            "observed_mm": actual,
                            "expected_mm": expected,
                            "residual_mm": error,
                        }
                    )
        _require(
            checked_corners and maximum_error <= descriptor["tolerance_mm"],
            "ARRANGEMENT_ACTUAL_OBJ_PLACEMENT_MISMATCH",
        )
        projection.append(
            {
                "panel_id": panel,
                "checked_face_corners": checked_corners,
                "maximum_residual_mm": maximum_error,
                "sampled_details": samples,
                "artifact_sha256": mesh["source_artifact"]["sha256"],
                "sample_id": observation["sample_identities"]["garment"]["sample_id"],
            }
        )
    return projection, observation["source_receipts"]


def arrange(parent, plan, context, installed_bundle):
    from marvd_mcp.shared.arrangement import match_pattern_arrangement
    from marvd_mcp.shared.native_semantic_arrangement import (
        EXPORT_SIGNATURES,
        PATTERN_SIGNATURES,
        UTILITY_SIGNATURES,
        placement_values,
    )

    requested = deepcopy(feature_requirements(plan)["arrangement"])
    if not requested:
        return _record(context, plan, "arrangement", [], [])
    session = context.session
    context.require(session)
    keys = [
        (module, name)
        for module, table in (
            ("pattern_api", {**builds.PATTERN_SIGNATURES, **PATTERN_SIGNATURES}),
            ("export_api", EXPORT_SIGNATURES),
            ("utility_api", UTILITY_SIGNATURES),
        )
        for name in table
    ]
    selected = _feature(session, "arrangement_metadata_basis", keys)
    unit = parent.garment_observer._journey_state["installed"]["unit_binding"]
    sources = []
    scope, source = _source_scope(context, (plan.plan_id, "arrangement", "scope"))
    sources.append(source)
    names, source = _stage_value(
        context, (plan.plan_id, "arrangement", "avatars"), "export_api", "GetAvatarNameList", []
    )
    sources.append(source)
    count, source = _stage_value(
        context, (plan.plan_id, "arrangement", "avatar_count"), "export_api", "GetAvatarCount", []
    )
    sources.append(source)
    _require(
        type(count) is int and len(names) == count and names.count(plan.spec.avatar_ref) == 1,
        "ARRANGEMENT_AVATAR_CATALOGUE_UNAVAILABLE",
    )
    avatar_index = names.index(plan.spec.avatar_ref)
    properties, source = _stage_value(
        context,
        (plan.plan_id, "arrangement", "properties"),
        "utility_api",
        "GetAvatarProperties",
        [avatar_index],
    )
    sources.append(source)
    catalog, source = _stage_value(
        context, (plan.plan_id, "arrangement", "catalog"), "pattern_api", "GetArrangementList", []
    )
    sources.append(source)
    frame = current_landmark_frame(
        runtime_identity={
            key: unit[key] for key in ("executable_sha256", "md_build", "python_abi")
        },
        source_scope=scope,
        unit_binding=unit,
        selected_basis=selected,
        avatar_names=names,
        avatar_properties=properties,
        arrangement_catalog=catalog,
        template=installed_bundle.LANDMARK_TEMPLATES[plan.spec.avatar_ref],
        authenticated_asset_binding=parent.avatar_observation,
    )
    descriptor = installed_bundle.ARRANGEMENT_PROJECTION.get(plan.spec.avatar_ref)
    _require(
        type(descriptor) is dict
        and descriptor.get("validation_receipts")
        and descriptor.get("mode") == "rigid_flat_material_frame",
        "ARRANGEMENT_REQUIRED_INPUT: measured Flat material-frame descriptor",
    )
    # Refuse unsupported shape/rotation before the first placement mutation.
    # placement_values also checks exact representability and the local-Z-only
    # native convention. A Curved requirement is never silently flattened.
    for entry in requested:
        entry["avatar_ref"] = plan.spec.avatar_ref
        placement = {
            key: entry[key]
            for key in ("avatar_ref", "avatar_landmark", "offset_mm", "rotation_degrees", "layer")
        }
        landmark, _, _, _ = placement_values(placement, frame)
        _require(
            landmark["shape"] == "Flat",
            "ARRANGEMENT_REQUIRED_INPUT: measured Curved surface grid and setter mapping",
        )
    projection = []
    for entry in requested:
        entry["avatar_ref"] = plan.spec.avatar_ref
        panel, index = entry["panel_id"], context.indices[entry["panel_id"]]
        placement = {
            key: entry[key]
            for key in ("avatar_ref", "avatar_landmark", "offset_mm", "rotation_degrees", "layer")
        }
        landmark, position, orientation, _ = placement_values(placement, frame)
        calls = [
            ("SetArrangement", [index, landmark["arrangement_index"]]),
            ("SetArrangementOrientation", [index, orientation]),
            ("SetArrangementPosition", [index, *position]),
            (
                "SetArrangementShapeStyle",
                [index, "Curved" if landmark["shape"] == "Flat" else "Flat"],
            ),
            ("SetArrangementShapeStyle", [index, landmark["shape"]]),
            ("SetPatternLayer", [index, entry["layer"]]),
        ]
        for n, (function, args) in enumerate(calls):
            returned, source = _stage_value(
                context, (plan.plan_id, "arrangement", panel, n), "pattern_api", function, args
            )
            _require(returned is None, "ARRANGEMENT_SETTER_RETURN_UNCONFIRMED")
            sources.append(source)
        metadata, source = _stage_value(
            context,
            (plan.plan_id, "arrangement", panel, "metadata"),
            "pattern_api",
            "GetArrangementOfPattern",
            [index],
        )
        sources.append(source)
        layer, source = _stage_value(
            context,
            (plan.plan_id, "arrangement", panel, "layer"),
            "pattern_api",
            "GetPatternLayer",
            [index],
        )
        sources.append(source)
        observed = match_pattern_arrangement(
            metadata, index=landmark["arrangement_index"], name=landmark["arrangement_name"]
        )
        _require(
            observed["ArrangementType"] == landmark["shape"]
            and layer == entry["layer"]
            and all(
                float(observed[key]) == value
                for key, value in zip(
                    (
                        "ArrangementOffsetX",
                        "ArrangementOffsetY",
                        "ArrangementOffsetZ",
                        "ArrangementOrientation",
                    ),
                    [*position, orientation],
                    strict=True,
                )
            ),
            "ARRANGEMENT_METADATA_READBACK_MISMATCH",
        )
        projection.append({"panel_id": panel, "arrangement": observed, "layer": layer})
        if entry.get("strengthen"):
            descriptor = installed_bundle.PHASE_DESCRIPTORS["strengthen_boolean"]
            _require(
                descriptor.get("validation_receipts")
                and descriptor.get("holdout_validation_receipts"),
                "BOOLEAN_STRENGTHEN_INDEPENDENT_DESCRIPTOR_REQUIRED",
            )
            returned, source = _stage_value(
                context,
                (plan.plan_id, "strengthen", panel, "enable"),
                "pattern_api",
                "SetPatternStrengthen",
                [index, True],
            )
            _require(returned is None, "STRENGTHEN_ENABLE_SETTER_UNCONFIRMED")
            sources.append(source)
            enabled, source = _strengthen_state(context, plan, panel, descriptor, "after_enable")
            _require(enabled is True, "STRENGTHEN_ENABLE_NOT_OBSERVED")
            sources.append(source)
    geometry, geometry_sources = _placement_projection(
        parent.garment_observer, context, plan, requested, frame, descriptor
    )
    sources.extend(geometry_sources)
    return _record(
        context,
        plan,
        "arrangement",
        projection,
        sources,
        extra={"placement_verification": geometry, "calibration_id": selected["evidence_id"]},
    )


def _strengthen_state(context, plan, panel, descriptor, label):
    read = descriptor["read_operation"]
    _require(
        read["module"] == "pattern_api"
        and read["function"] == "GetPatternInputInformation"
        and read["args"] == ["$pattern_index"],
        "OBSERVED_STRENGTHEN_GETTER_DESCRIPTOR_REQUIRED",
    )
    raw, source = _stage_value(
        context,
        (plan.plan_id, "strengthen", panel, label),
        read["module"],
        read["function"],
        [context.indices[panel]],
    )
    value = loads(raw) if type(raw) is str else raw
    for key in descriptor["path"]:
        value = value[key]
    if canonical_bytes(value) == canonical_bytes(descriptor["false_value"]):
        return False, source
    if canonical_bytes(value) == canonical_bytes(descriptor["true_value"]):
        return True, source
    raise ValueError("STRENGTHEN_PROPERTY_SCHEMA_OR_LITERAL_CHANGED")


def release_strengthen(parent, plan, context, installed_bundle):
    requested = [row for row in feature_requirements(plan)["arrangement"] if row.get("strengthen")]
    if not requested:
        return {
            "status": "ok",
            "effect_state": "none",
            "postcondition_state": "passed",
            "state": "not_requested",
        }
    descriptor = installed_bundle.PHASE_DESCRIPTORS["strengthen_boolean"]
    _require(
        descriptor.get("validation_receipts") and descriptor.get("holdout_validation_receipts"),
        "BOOLEAN_STRENGTHEN_INDEPENDENT_DESCRIPTOR_REQUIRED",
    )
    # Pin the actual runtime signature, not the unrelated solidify float getter.
    builds.runtime_signatures(
        context.session._runtime_snapshot,
        [("pattern_api", "SetPatternStrengthen"), ("pattern_api", "GetPatternInputInformation")],
    )
    receipts = []
    for row in requested:
        panel = row["panel_id"]
        before, source = _strengthen_state(context, plan, panel, descriptor, "before_release")
        receipts.append(source)
        if before:
            returned, source = _stage_value(
                context,
                (plan.plan_id, "strengthen", panel, "release"),
                "pattern_api",
                "SetPatternStrengthen",
                [context.indices[panel], False],
            )
            _require(returned is None, "STRENGTHEN_RELEASE_SETTER_UNCONFIRMED")
            receipts.append(source)
        after, source = _strengthen_state(context, plan, panel, descriptor, "after_release")
        receipts.append(source)
        _require(after is False, "STRENGTHEN_RELEASE_NOT_OBSERVED")
    context.record["strengthen_release_receipt"] = {
        "state": "verified",
        "source_request_ids": [r["request_id"] for r in receipts],
        "panels": [r["panel_id"] for r in requested],
    }
    return {
        "status": "ok",
        "effect_state": "applied",
        "postcondition_state": "passed",
        "source_receipts": receipts,
    }
