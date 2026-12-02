"""Source factory and current selection producer for base 137431e7.

Only installer-owned code calls these functions. Causal naming probes occur in
their own frozen, parent-owned stage after creation. Quality callbacks perform
no name change or export. No object/group name alone is a native role proof.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from copy import deepcopy
from pathlib import Path

from marvd_mcp.garment_observation import GarmentMeasurementObserver, _BorrowedSession
from marvd_mcp.scene.snapshots import ObservedSnapshot
from marvd_mcp.shared import build_qualification as builds
from marvd_mcp.shared.codec import NativeCodec, canonical_bytes, digest


def _require(value, reason):
    if not value:
        raise ValueError(reason)


def _scope(row):
    return {"object": row["object"], "groups": list(row["groups"])}


def _scope_faces(mesh):
    groups = defaultdict(list)
    for index, row in enumerate(mesh["face_scopes"]):
        groups[canonical_bytes(_scope(row))].append(index)
    return groups


def _soup(mesh, face_indices=None):
    """Exact face-corner values and cyclic winding; index renumbering is allowed."""
    result = Counter()
    for index in range(len(mesh["faces"])) if face_indices is None else face_indices:
        face = mesh["face_corners"][index]
        _require(len(face) == 3, "SELECTION_PROBE_TRIANGLES_REQUIRED")
        corners = tuple(
            (
                tuple(mesh["vertices"][corner[0]]),
                None if corner[1] is None else tuple(mesh["texture_coordinates"][corner[1]]),
                None if corner[2] is None else tuple(mesh["normals"][corner[2]]),
            )
            for corner in face
        )
        result[min(corners, corners[1:] + corners[:1], corners[2:] + corners[:2])] += 1
    return result


def _unwelded(mesh):
    used = {}
    for token, indices in _scope_faces(mesh).items():
        vertices = {vertex for index in indices for vertex in mesh["faces"][index]}
        for vertex in vertices:
            _require(vertex not in used, "NATIVE_TARGETS_SHARE_EXPORTED_VERTEX_INDEX")
            used[vertex] = token
    return {
        "route": "disjoint_source_vertex_indices_across_observed_native_scopes",
        "artifact_sha256": mesh["artifact"]["sha256"],
        "vertex_uses": len(used),
    }


def load_installed_calibration(session, configs, installed_bundle):
    """Consume installed Python records and the reviewed exact profile bundle."""
    runtime = session._runtime_snapshot
    _require(type(runtime) is dict, "INSTALLED_RUNTIME_MANIFEST_REQUIRED")
    identity = {
        "executable_sha256": session.instance.to_dict()["executable_identity"],
        "md_build": runtime["md_build"],
        "python_abi": runtime["python_abi"],
        "source": builds.source_contract(),
        "signatures": builds.runtime_signatures(
            runtime, [("pattern_api", name) for name in builds.PATTERN_SIGNATURES]
        ),
    }
    unit = builds.select_build_contract("pattern_2d_linear", **identity)
    uv = builds.select_build_contract("uv_native_mapping", **identity)
    _require(
        all(
            record["calibration"].get("candidate_only") is not True
            and not record["evidence_id"].startswith("candidate:")
            for record in (unit, uv)
        ),
        "UNREVIEWED_CALIBRATION_CANDIDATE",
    )
    _require(
        configs == installed_bundle.MEASUREMENT_CONFIGS
        and uv["calibration"]["linear_rule"]["measurement_profiles"]
        == {role: digest(config) for role, config in configs.items()},
        "INSTALLED_MEASUREMENT_CONFIG_CHANGED",
    )
    coordinates = deepcopy(installed_bundle.COORDINATES)
    _require(
        coordinates.get("physical_units_verified") is True
        and coordinates.get("axis_basis_verified") is True
        and coordinates.get("validation_receipts")
        and not coordinates.get("evidence_id", "").startswith("candidate:"),
        "REVIEWED_PHYSICAL_COORDINATE_SOURCE_REQUIRED",
    )
    from marvd_mcp.garment_quality import canonical_vertices

    canonical_vertices([], coordinates)
    unit_binding = {key: identity[key] for key in ("executable_sha256", "md_build", "python_abi")}
    unit_binding.update(
        {key: unit["calibration"][key] for key in ("unit", "meters_per_native_unit")}
    )
    unit_binding.update(evidence_id=unit["evidence_id"], build_qualification=unit["binding"])
    builds.validate_unit_binding(unit_binding, signatures=identity["signatures"])
    return {
        "unit_binding": unit_binding,
        "unit_record": unit,
        "uv_record": uv,
        "coordinates": coordinates,
        "bundle_id": installed_bundle.BUNDLE_ID,
        "source_evidence": deepcopy(installed_bundle.SOURCE_EVIDENCE),
    }


def _native_return(encoded):
    """Normalize both real NativeSession result shapes; preserve receipt bytes.

    GetterValue may return its raw value. Other verified bindings return
    {native_return, postcondition}; only that explicit wrapper is unwrapped.
    The caller still checks the authenticated outcome before using this value.
    """
    value = NativeCodec().decode(encoded)
    if type(value) is dict and "native_return" in value and "postcondition" in value:
        return value["native_return"]
    return value


def native_observed_options(context, operation, stage_key):
    """Produce supported call preconditions from actual parent-owned reads.

    This is a partial proof producer, not an approval or binding flag copier.
    Unknown preconditions remain absent; NativeSession/evaluate_effects must
    still reject them unless the caller independently supplies their evidence.
    Requires the companion NativeSession.inspect(stages=..., stage_key=...) patch.
    """
    from marvd_mcp.shared.call_binding import normalize_call

    session = context.session
    context.require(session)
    _require(isinstance(stage_key, tuple) and stage_key, "NATIVE_PRECONDITION_STAGE_KEY_REQUIRED")
    binding = session.binding(operation)
    required = set(binding.get("preconditions", ()))
    operation = normalize_call(operation, binding)
    if not required & {"scene_observed", "target_resolved", "arrangement_point_observed"}:
        return {"observed_preconditions": ()}
    observed = session.inspect(
        stages=context.stages, stage_key=(*stage_key, "native_preconditions", "inspect")
    )
    _require(
        isinstance(observed, ObservedSnapshot) and observed.source is session,
        "ACTUAL_PARENT_SCENE_OBSERVATION_REQUIRED",
    )
    snapshot = observed.value
    _require(
        snapshot.get("document_id") == session.document_id
        and snapshot.get("instance") == session.instance.to_dict(),
        "NATIVE_PRECONDITION_DOCUMENT_CHANGED",
    )
    proven, guard, target = {"scene_observed"}, None, None
    # These actual pattern APIs take the pattern index in normalized arg0.
    # Unknown API/module target layouts are deliberately not guessed.
    pattern_index_first = {
        "GetPatternPieceName",
        "SetPatternPieceName",
        "GetPatternInputInformation",
        "GetLineLength",
        "GetPatternPieceGrainDirection",
        "SetPatternPieceGrainDirection",
        "GetArrangementOfPattern",
        "SetArrangement",
        "SetArrangementOrientation",
        "SetArrangementPosition",
        "SetArrangementShapeStyle",
        "GetPatternLayer",
        "SetPatternLayer",
        "SetPatternStrengthen",
        "GetParticleDistanceOfPattern",
        "SetParticleDistanceOfPattern",
    }
    args = operation["args"]
    if (
        required & {"target_resolved", "arrangement_point_observed"}
        and operation.get("kind") == "api"
        and operation.get("module") == "pattern_api"
        and operation.get("function") in pattern_index_first
        and args
        and type(args[0]) is int
    ):
        matches = [
            row
            for row in snapshot["patterns"]
            if row.get("index") == args[0] and row.get("resolution") == "resolved"
        ]
        _require(len(matches) == 1, "NATIVE_TARGET_NOT_CURRENTLY_RESOLVED")
        target = matches[0]
        guard = session.target_guard(target, snapshot)
        _require(
            type(guard) is dict and guard.get("pattern", {}).get("index") == args[0],
            "ACTUAL_NATIVE_PATTERN_GUARD_REQUIRED",
        )
        proven.add("target_resolved")

    if (
        "arrangement_point_observed" in required
        and target is not None
        and operation.get("function") == "SetArrangement"
    ):
        from marvd_mcp.shared.arrangement import arrangement_catalog

        def read(label, function, read_args, *, targeted=False):
            read_op = {
                "kind": "api",
                "capability_id": "api.pattern_api." + function,
                "module": "pattern_api",
                "function": function,
                "workflow": None,
                "args": read_args,
                "kwargs": {},
            }
            read_required = set(session.binding(read_op).get("preconditions", ()))
            read_proven = {"scene_observed"} | ({"target_resolved"} if targeted else set())
            _require(
                not read_required - read_proven, "ARRANGEMENT_GUARD_READ_PRECONDITION_UNOBSERVED"
            )
            options = {"observed_preconditions": tuple(sorted(read_required & read_proven))}
            if targeted:
                options["target_preconditions"] = guard
            answer = context.stages.call(
                (*stage_key, "native_preconditions", label), read_op, timeout=30, **options
            )
            _require(
                answer.get("api_outcome") == "success"
                and answer.get("effect_state") != "unknown"
                and answer.get("transport_state") == "responded"
                and answer.get("request_id"),
                "ARRANGEMENT_GUARD_READ_UNCONFIRMED_OBSERVE_ONLY",
            )
            return _native_return(answer["result"])

        _require(len(args) == 2 and type(args[1]) is int, "ARRANGEMENT_POINT_INDEX_REQUIRED")
        catalog = read("arrangement_catalog", "GetArrangementList", [])
        rows = arrangement_catalog(catalog)
        _require(args[1] in rows, "ARRANGEMENT_POINT_UNOBSERVED")
        before = read(
            "arrangement_before", "GetArrangementOfPattern", [target["index"]], targeted=True
        )
        # Exact guard shape from existing arrangement_profile.arrangement_guard.
        guard = {
            **guard,
            "arrangement": {
                "index": args[1],
                "name": rows[args[1]]["ArrangementName"],
                "catalog_sha256": digest(catalog),
                "pattern_before_sha256": digest(before),
            },
        }
        proven.add("arrangement_point_observed")

    options = {"observed_preconditions": tuple(sorted(required & proven))}
    if guard is not None:
        options["target_preconditions"] = guard
    return options


def _stage_value(context, key, module, function, args):
    operation = {
        "kind": "api",
        "capability_id": f"api.{module}.{function}",
        "module": module,
        "function": function,
        "workflow": None,
        "args": list(args),
        "kwargs": {},
    }
    options = native_observed_options(context, operation, key)
    missing = set(context.session.binding(operation).get("preconditions", ())) - set(
        options["observed_preconditions"]
    )
    _require(not missing, "NATIVE_PRECONDITION_REQUIRED_INPUT:" + ",".join(sorted(missing)))
    answer = context.stages.call(key, operation, timeout=30, **options)
    _require(
        answer.get("api_outcome") == "success"
        and answer.get("effect_state") != "unknown"
        and answer.get("transport_state") == "responded"
        and answer.get("request_id"),
        "SELECTION_NATIVE_OUTCOME_UNCONFIRMED_OBSERVE_ONLY",
    )
    return _native_return(answer["result"]), {
        "request_id": answer["request_id"],
        "operation_sha256": digest(operation),
        "native_result": deepcopy(answer),
    }


def _export_joint(measurement, context, key):
    """The same existing runner/observer pair used by measurement.observe()."""
    from marvd_mcp.simulation_geometry import NativeObjGeometryObserver
    from marvd_mcp.workflows.export import ExportRunner

    config, profile = measurement.configs["joint"], measurement.profiles["joint"]
    borrowed = _BorrowedSession(measurement.session, context, key)
    borrowed.role = "joint"
    runner = ExportRunner(
        borrowed,
        output_root=Path(config["output_root"]),
        binding=measurement.bindings["joint"],
        runtime_fingerprint=measurement.bindings["joint"].runtime_fingerprint,
        limits=measurement.limits,
    )
    observer = NativeObjGeometryObserver(
        borrowed,
        lambda payload: runner.run(profile, filename=profile.expected_files[0], timeout=120),
        profile_config=config,
        target_kind="joint",
        limits=measurement.limits,
    )
    sample = observer(None)
    _require(
        sample.evidence.get("evidence_origin") == "md_native", "SELECTION_EXPORT_AUTHORITY_REQUIRED"
    )
    measurement.records.extend({"role": "selection_joint", **row} for row in observer.records)
    return deepcopy(sample.evidence)


def _causal_scope(before, renamed, *, native_name, nonce):
    """One name mutation must cause exactly one scope-label change, no mesh edit."""
    _require(_soup(before) == _soup(renamed), "NAME_PROBE_CHANGED_GEOMETRY_UV_OR_NORMALS")
    old, new = _scope_faces(before), _scope_faces(renamed)
    changed_old, changed_new = set(old) - set(new), set(new) - set(old)
    _require(len(changed_old) == len(changed_new) == 1, "NAME_PROBE_TARGET_SCOPE_NOT_UNIQUE")
    old_token, new_token = next(iter(changed_old)), next(iter(changed_new))
    from marvd_mcp.shared.codec import loads

    old_scope, new_scope = loads(old_token), loads(new_token)
    # No guessed exporter name encoding: the actual nonce was observed through
    # GetPatternPieceName. Exactly one native rename caused exactly one scope
    # change while all face-corner values were preserved. Prefix/suffix escaping
    # in OBJ labels therefore cannot be mistaken for a different native owner.
    _require(native_name != nonce and old_scope != new_scope, "SELECTION_NAME_PROBE_NO_CHANGE")
    _require(
        _soup(before, old[old_token]) == _soup(renamed, new[new_token])
        and all(_soup(before, old[key]) == _soup(renamed, new[key]) for key in set(old) & set(new)),
        "NAME_PROBE_CHANGED_ANOTHER_TARGET",
    )
    return old_scope


def build_measurement_factory(bridge, installed_bundle):
    """Matches InstalledNativeGarmentRoute.measurement_factory(context, plan)."""

    def factory(context, plan):
        session = context.session
        context.require(session)
        _require(session.bridge is bridge, "MEASUREMENT_BRIDGE_CHANGED")
        config = deepcopy(installed_bundle.MEASUREMENT_CONFIGS)
        installed = load_installed_calibration(session, config, installed_bundle)
        holder = {}

        def qualification_observer(current_context):
            # Pure callback: a separately budgeted phase refreshes this source.
            current_context.require(session)
            value = holder.get("qualification")
            _require(
                isinstance(value, ObservedSnapshot) and value.source is session,
                "CURRENT_MEASUREMENT_SCOPE_NOT_PREPARED",
            )
            return value

        measurement = GarmentMeasurementObserver(
            session, joint_config=config["joint"], qualification_observer=qualification_observer
        )
        measurement._journey_state = {
            "holder": holder,
            "installed": installed,
            "plan_sha256": plan.plan_sha256,
            "selection": None,
        }
        return measurement

    return factory


def bind_measurement_after_targets(measurement, context, plan):
    """Owned finite stage, not a callback: prove current native target->OBJ scopes.

    Native operations are Get/SetPatternPieceName and ExportOBJW, all present in
    the base manifest/bindings. Parent approval must freeze these operations and
    bound calls for every target before execution. Unknown outcomes stop here;
    no finally block blindly repeats a restore or continues the candidate.
    """
    from marvd_mcp.calibration_completion import attach_installed_uv_source

    session = measurement.session
    context.require(session)
    state = measurement._journey_state
    _require(
        state["plan_sha256"] == plan.plan_sha256 and state["selection"] is None,
        "SELECTION_SOURCE_ALREADY_BOUND_OR_PLAN_CHANGED",
    )
    snapshot, _ = measurement._snapshot(context, artifact_scope=True)
    patterns, avatars = snapshot["patterns"], snapshot["avatars"]
    _require(
        len(avatars) == 1 and patterns and len(patterns) <= 256,
        "CURRENT_SELECTION_PROBE_REQUIRES_ONE_AVATAR_AND_BOUNDED_PATTERNS",
    )
    _require(
        len({p["name"] for p in patterns}) == len(patterns)
        and all(p.get("resolution") == "resolved" for p in patterns + avatars),
        "CURRENT_NATIVE_CATALOGUE_AMBIGUOUS",
    )
    expected = {panel.id for panel in plan.spec.panels}
    _require(
        expected <= set(context.indices)
        and len({context.indices[name] for name in expected}) == len(expected),
        "CURRENT_CREATED_TARGET_BINDINGS_REQUIRED",
    )
    baseline = _export_joint(measurement, context, (plan.plan_id, "selection", "baseline"))
    original = baseline["mesh"]
    unwelded = _unwelded(original)
    mappings, receipts, experiments = {}, [baseline["export_request"]], []
    for native in patterns:
        index, name = native["index"], native["name"]
        nonce = "md_scope_" + digest({"plan": plan.plan_sha256, "index": index})[:24]
        _require(nonce not in {p["name"] for p in patterns}, "SELECTION_NONCE_COLLISION")
        key = (plan.plan_id, "selection", index)
        context.record["selection_probe"] = {
            "native_index": index,
            "original_name": name,
            "nonce": nonce,
            "phase": "renaming",
        }
        current, source = _stage_value(
            context, (*key, "before_name"), "pattern_api", "GetPatternPieceName", [index]
        )
        _require(current == name, "SELECTION_NATIVE_TARGET_CHANGED")
        receipts.append(source)
        returned, source = _stage_value(
            context, (*key, "rename"), "pattern_api", "SetPatternPieceName", [index, nonce]
        )
        _require(returned is None, "SELECTION_NAME_SETTER_RETURN_CHANGED")
        receipts.append(source)
        current, source = _stage_value(
            context, (*key, "renamed_name"), "pattern_api", "GetPatternPieceName", [index]
        )
        _require(current == nonce, "SELECTION_RENAME_READBACK_FAILED")
        receipts.append(source)
        renamed = _export_joint(measurement, context, (*key, "renamed_export"))
        mapped = _causal_scope(original, renamed["mesh"], native_name=name, nonce=nonce)
        context.record["selection_probe"]["phase"] = "restoring"
        returned, source = _stage_value(
            context, (*key, "restore"), "pattern_api", "SetPatternPieceName", [index, name]
        )
        _require(returned is None, "SELECTION_NAME_RESTORE_RETURN_CHANGED")
        receipts.append(source)
        current, source = _stage_value(
            context, (*key, "restored_name"), "pattern_api", "GetPatternPieceName", [index]
        )
        _require(current == name, "SELECTION_NAME_RESTORE_READBACK_FAILED")
        receipts.append(source)
        restored = _export_joint(measurement, context, (*key, "restored_export"))
        _require(
            _scope_faces(restored["mesh"]).keys() == _scope_faces(original).keys()
            and all(
                _soup(restored["mesh"], indices) == _soup(original, _scope_faces(original)[token])
                for token, indices in _scope_faces(restored["mesh"]).items()
            ),
            "SELECTION_ORIGINAL_EXPORT_NOT_RESTORED",
        )
        mappings[index] = {"native_name": name, "obj_scope": mapped}
        receipts.extend([renamed["export_request"], restored["export_request"]])
        experiments.append(
            {
                "native_index": index,
                "native_name": name,
                "nonce": nonce,
                "obj_scope": mapped,
                "renamed": renamed,
                "restored": restored,
            }
        )
    garment_tokens = {canonical_bytes(row["obj_scope"]) for row in mappings.values()}
    other = set(_scope_faces(original)) - garment_tokens
    _require(
        len(other) == 1 and len(garment_tokens) == len(patterns),
        "REMAINING_AVATAR_SCOPE_NOT_UNIQUE_OR_TARGETS_MERGED",
    )
    from marvd_mcp.shared.codec import loads

    selection = {
        "contract": "causal_current_obj_scope_source_v1",
        "baseline": baseline,
        "experiments": experiments,
        "pattern_scopes": mappings,
        "avatar_name": avatars[0]["name"],
        "avatar_scope": loads(next(iter(other))),
        "source_receipts": receipts,
        "unwelded": unwelded,
        "catalogue_names": {
            "patterns": [[p["index"], p["name"]] for p in patterns],
            "avatars": [[p["index"], p["name"]] for p in avatars],
        },
        "profile_sha256": digest(measurement.configs["joint"]),
        "document_instance": snapshot["document_instance"],
    }
    state["selection"] = selection
    context.record["selection_probe"] = {
        "phase": "restored_and_bound",
        "source_sha256": digest(selection),
    }
    prepare_measurement_observation(measurement, context, plan)
    # current_scope's v2 form must be selected before the existing attach helper.
    measurement._active_measurement_contract = "thin_unwelded_measurement_v2"
    attach_installed_uv_source(session, measurement, plan, context)
    return {
        "state": "measurement_bound",
        "selection": selection,
        "native_atomic_capture_verified": False,
        "live_repair_authority": False,
    }


def _roles(selection, snapshot, *, indices, expected_panels, avatar_ref):
    current = {
        "patterns": [[p["index"], p["name"]] for p in snapshot["patterns"]],
        "avatars": [[p["index"], p["name"]] for p in snapshot["avatars"]],
    }
    _require(
        current == selection["catalogue_names"], "NATIVE_TARGET_CATALOGUE_CHANGED_REBIND_REQUIRED"
    )
    targets = []
    by_index = {index: name for name, index in indices.items() if name in expected_panels}
    for row in snapshot["patterns"]:
        mapped = selection["pattern_scopes"].get(row["index"])
        if mapped is None:  # JSON-preserved locator data has string integer keys.
            mapped = selection["pattern_scopes"].get(str(row["index"]))
        _require(
            mapped is not None and mapped["native_name"] == row["name"], "TARGET_MAPPING_STALE"
        )
        targets.append(
            {
                "target_id": by_index.get(row["index"], "unselected:" + row["ref"]),
                "native_index": row["index"],
                "native_ref": row["ref"],
                "native_name": row["name"],
                "selected": row["index"] in by_index,
                "obj_scope": mapped["obj_scope"],
            }
        )
    avatar = snapshot["avatars"][0]
    common = {
        "mapping_route": "qualified_native_obj_scopes",
        "coverage": "entire_export_faces",
        "native_export_scope": "full_native_role_catalog",
        "selection_validation_receipts": deepcopy(selection["source_receipts"]),
        "unwelded_validation_receipts": [deepcopy(selection["unwelded"])],
    }
    return {
        "garment": {**deepcopy(common), "targets": targets},
        "avatar": {
            **deepcopy(common),
            "targets": [
                {
                    "target_id": avatar_ref,
                    "native_index": avatar["index"],
                    "native_ref": avatar["ref"],
                    "native_name": avatar["name"],
                    "selected": True,
                    "obj_scope": selection["avatar_scope"],
                }
            ],
        },
    }


def prepare_measurement_observation(measurement, context, plan):
    """Explicit read-only phase before each quality export, outside its callback."""
    state = measurement._journey_state
    selection = state["selection"]
    _require(selection is not None, "CURRENT_SELECTION_SOURCE_REQUIRED")
    snapshot, scope = measurement._snapshot(context, artifact_scope=True)
    _require(
        snapshot["document_instance"] == selection["document_instance"],
        "SELECTION_DOCUMENT_INSTANCE_CHANGED",
    )
    roles = _roles(
        selection,
        snapshot,
        indices=context.indices,
        expected_panels={p.id for p in plan.spec.panels},
        avatar_ref=plan.spec.avatar_ref,
    )
    value = {
        "contract": "thin_unwelded_measurement_v2",
        "claim_scope": "serialized_artifact_geometry",
        "live_repair_authority": False,
        "scope": scope,
        "profiles": {role: digest(config) for role, config in measurement.configs.items()},
        "coordinates": deepcopy(state["installed"]["coordinates"]),
        "roles": roles,
        "validation_receipts": deepcopy(selection["source_receipts"]),
        "evidence_id": "current-selection:" + digest(selection),
    }
    state["holder"]["qualification"] = ObservedSnapshot(value, measurement.session)
    return state["holder"]["qualification"]


def landmarks_from_bound_mesh(mesh, landmark_bindings, *, coordinates):
    """Exact artifact-bound barycentric landmarks; no inferred anatomical labels."""
    from marvd_mcp.garment_quality import canonical_vertices

    points = canonical_vertices(mesh["vertices"], coordinates)
    output = {}
    for name, binding in landmark_bindings.items():
        _require(
            binding.get("artifact_sha256") == mesh["artifact"]["sha256"]
            and binding.get("source_receipts"),
            "LANDMARK_ARTIFACT_CORRESPONDENCE_REQUIRED:" + name,
        )
        indices, weights = binding["vertex_indices"], binding["weights"]
        _require(
            len(indices) == len(weights) == 3
            and len(set(indices)) == 3
            and all(type(index) is int and 0 <= index < len(points) for index in indices)
            and all(type(w) in (int, float) and math.isfinite(w) and 0 <= w <= 1 for w in weights)
            and abs(sum(weights) - 1) <= 1e-12,
            "LANDMARK_BARYCENTRIC_BINDING_INVALID:" + name,
        )
        _require(
            any(set(face) == set(indices) for face in mesh["faces"]),
            "LANDMARK_SOURCE_TRIANGLE_MISSING:" + name,
        )
        output[name] = {
            "position_mm": [
                sum(
                    weight * points[index][axis]
                    for index, weight in zip(indices, weights, strict=True)
                )
                for axis in range(3)
            ],
            "source_receipts": deepcopy(binding["source_receipts"]),
        }
    return output


def rebuild_finalizer_measurement(
    *,
    sample_evidence,
    selection_evidence,
    current_catalog,
    coordinates,
    indices,
    expected_panels,
    avatar_ref,
    source_receipts,
):
    """Pure reconstruction AFTER finalizer authenticates native/export originals.

    sample_evidence is the original NativeObjGeometryObserver evidence, including
    its existing sample_identity. No fabricated StageExecutionContext, SDK call,
    new acquisition ID or caller flag can authenticate this result.
    """
    from marvd_mcp.garment_observation import _canonical_provenance
    from marvd_mcp.garment_sample_identity import validate_artifact_sample

    mesh = sample_evidence["mesh"]
    sample = validate_artifact_sample(sample_evidence["sample_identity"])
    _require(
        sample["artifact"] == mesh["artifact"]
        and sample["export_profile_sha256"] == selection_evidence["profile_sha256"],
        "FINALIZER_MEASUREMENT_SAMPLE_OR_PROFILE_CHANGED",
    )
    _unwelded(mesh)
    roles = _roles(
        selection_evidence,
        current_catalog,
        indices=indices,
        expected_panels=set(expected_panels),
        avatar_ref=avatar_ref,
    )
    tagged = GarmentMeasurementObserver._joint_targets(roles)
    lookup = {canonical_bytes(target["obj_scope"]): role for role, target in tagged}
    face_roles = {"garment": [], "avatar": []}
    for index, scope in enumerate(mesh["face_scopes"]):
        token = canonical_bytes(_scope(scope))
        _require(token in lookup, "FINALIZER_FACE_ROLE_UNRESOLVED")
        face_roles[lookup[token]].append(index)
    _require(all(face_roles.values()), "FINALIZER_ROLE_MISSING")
    parts = GarmentMeasurementObserver._partition(
        mesh,
        coordinates,
        {
            "mapping_route": "qualified_native_obj_scopes",
            "targets": [target for _, target in tagged],
        },
    )
    garments = {
        target["target_id"]: parts[target["target_id"]]
        for role, target in tagged
        if role == "garment" and target["selected"]
    }
    scope = sample_evidence["scope"]
    receipts = [
        *source_receipts,
        *selection_evidence["source_receipts"],
        sample_evidence["export_request"],
    ]
    return {
        "observation_contract": "garment_artifact_observation_v2",
        "garments": garments,
        "avatar": parts[avatar_ref],
        "avatar_required": True,
        "expected_panels": list(expected_panels),
        "identity_verified": True,
        "scope": deepcopy(scope),
        "document_id": scope["document_id"],
        "document_epoch": scope.get("document_epoch"),
        "mesh_epoch": scope.get("mesh_epoch"),
        "build_key": scope["runtime_fingerprint"],
        "coordinate_provenance": _canonical_provenance(coordinates),
        "measurement_profiles": {"joint": sample["export_profile_sha256"]},
        "native_selection": roles,
        "source_receipts": receipts,
        "artifacts": {"garment": mesh["artifact"], "avatar": mesh["artifact"]},
        "sample_identities": {"garment": deepcopy(sample), "avatar": deepcopy(sample)},
        "document_instance": sample["document_instance"],
        "correspondence_generation": sample["correspondence_generation"],
        "claim_scope": "serialized_artifact_geometry",
        "live_repair_authority": False,
        "native_atomic_capture_verified": False,
        "native_persistent_vertex_ids_verified": False,
        "joint_role_partition": {
            "route": "installed_obj_role_scopes_v1",
            "artifact_sha256": mesh["artifact"]["sha256"],
            "sample_id": sample["sample_id"],
            "selection_binding_sha256": digest(roles),
            "source_face_count": len(mesh["faces"]),
            "source_face_indices_by_role": face_roles,
            "source_receipts": receipts,
        },
        "joint_role_capture": {
            "verified": True,
            "scope": "same_serialized_artifact",
            "native_atomic_capture_verified": False,
        },
        "rest_correspondence": None,
        "seam_correspondence": None,
        "remaining": ["FINALIZER_REST_AND_SEAM_ATTACHMENT_REQUIRED"],
    }


def attach_finalizer_uv_rest(
    observation,
    *,
    native_readbacks,
    expected_paths,
    unit_binding,
    uv_calibration,
    grain_calibration,
):
    """Pure current-artifact rest/grain rebuild from authenticated getter values.

    Caller authenticates all original GetterValue receipts before calling this.
    It is deliberately not a public JSON authority. No live revision or cloth
    vertex identity is inferred from the UV map. Curves/holes use the explicit
    extension in CALIBRATION_AND_MEASUREMENT.md; this base schema is linear.
    """
    from marvd_mcp.garment_uv_rest import map_uv_panel
    from marvd_mcp.host_uv_qualification import (
        current_uv_geometry_candidate,
        parse_linear_native_contour,
    )
    from marvd_mcp.shared.native_grainline import _observed_vector
    from marvd_mcp.uv_boundary_alignment import CalibratedLinearRule

    builds.validate_unit_binding(unit_binding)
    _require(
        set(native_readbacks) == set(expected_paths) == set(observation["garments"]),
        "FINALIZER_NATIVE_REST_PANEL_SET_CHANGED",
    )
    tolerance = uv_calibration["tolerance_mm"]
    rule = uv_calibration["linear_rule"]
    _require(
        rule["measurement_profiles"] == observation["measurement_profiles"],
        "FINALIZER_UV_PROFILE_CHANGED",
    )
    linear = CalibratedLinearRule(
        rule["uv_displacements"], rule["native_displacements_mm"], rule["tolerance_mm"]
    )
    result, panels, receipts = deepcopy(observation), {}, []
    for name, mesh in result["garments"].items():
        raw, paths = native_readbacks[name], expected_paths[name]
        _require(
            raw["native_name"] == mesh["native_target"]["native_name"]
            and raw.get("source_receipts")
            and set(paths) == {"outline"}
            and paths["outline"]["closed"] is True
            and all(not edge["controls_mm"] for edge in paths["outline"]["edges"]),
            "FINALIZER_NATIVE_LINEAR_PATH_SOURCE_REQUIRED",
        )
        contour = parse_linear_native_contour(raw["raw_pattern_input"], raw["native_name"])
        points = contour["points_native"]
        expected = [edge["start_mm"] for edge in paths["outline"]["edges"]]
        _require(
            len(points)
            == len(expected)
            == len(raw["raw_line_lengths"])
            == len(raw["raw_child_line_lengths"]),
            "FINALIZER_NATIVE_CONTOUR_CHANGED",
        )
        matches = sum(
            all(
                math.dist(points[i], expected[(shift + direction * i) % len(points)]) <= tolerance
                for i in range(len(points))
            )
            for direction in (1, -1)
            for shift in range(len(points))
        )
        _require(matches == 1, "FINALIZER_NATIVE_SOURCE_PATH_CHANGED")
        for i, length in enumerate(contour["line_lengths_native"]):
            _require(
                all(
                    type(v) in (int, float) and math.isfinite(v) and abs(v - length) <= tolerance
                    for v in (
                        raw["raw_line_lengths"][i],
                        raw["raw_child_line_lengths"][i],
                        math.dist(points[i], points[(i + 1) % len(points)]),
                    )
                ),
                "FINALIZER_NATIVE_EDGE_READBACK_CHANGED",
            )
        candidate = current_uv_geometry_candidate(
            mesh, points, tolerance, source_paths_sha256=digest(paths), linear_rule=linear
        )
        _require(
            candidate["candidate"]["orientation"] == uv_calibration["orientation"],
            "FINALIZER_UV_ORIENTATION_CHANGED",
        )
        angle = raw["raw_grain_angle"]
        _require(
            type(angle) in (int, float)
            and math.isfinite(angle)
            and grain_calibration.get("validation_receipts"),
            "FINALIZER_NATIVE_GRAIN_CALIBRATION_REQUIRED",
        )
        grain = _observed_vector(angle, grain_calibration)
        qualified = {
            **candidate["candidate"],
            "native_contours_mm": [points],
            "source_paths_sha256": digest(paths),
            "native_target": mesh["native_target"],
            "grainline": {
                "vector_rest2d": grain,
                "validation_receipts": [
                    *raw["source_receipts"],
                    *grain_calibration["validation_receipts"],
                ],
            },
        }
        panels[name] = map_uv_panel(mesh, qualified)
        mesh["grainline"] = panels[name]["grainline"]
        receipts.extend(raw["source_receipts"])
    result["rest_correspondence"] = {
        "route": "qualified_unpacked_uv",
        "source_semantics_verified": True,
        "observation_scope": "material_rest2d",
        "panels": panels,
        "claim_scope": "serialized_artifact_geometry",
        "source_artifact_sha256": result["artifacts"]["garment"]["sha256"],
        "live_revision_verified": False,
        "validation_receipts": [*uv_calibration["validation_receipts"], *receipts],
        "transform_validation_receipts": deepcopy(uv_calibration["transform_validation_receipts"]),
        **{
            key: result[key] for key in ("document_id", "document_epoch", "mesh_epoch", "build_key")
        },
        "observation_contract": "garment_artifact_rest_v2",
        "sample_id": result["sample_identities"]["garment"]["sample_id"],
        "document_instance": deepcopy(result["document_instance"]),
    }
    result["remaining"] = [
        reason
        for reason in result.get("remaining", [])
        if reason
        not in {"REST_CORRESPONDENCE_UNAVAILABLE", "FINALIZER_REST_AND_SEAM_ATTACHMENT_REQUIRED"}
    ]
    if result.get("seam_correspondence") is None:
        result["remaining"].append("FINALIZER_SEAM_ATTACHMENT_REQUIRED")
    return result
