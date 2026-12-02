"""Internal raw calibration acquisition; raw responses grant no physical meaning.

The ordinary path authenticates an already settled direct export. The native
path uses its installed session and export policy; neither path submits a retry.
"""

from collections import Counter, defaultdict
from copy import deepcopy
from pathlib import Path

from .artifacts.mesh_observation import read_obj_geometry
from .artifacts.paths import InspectionLimits, checked_path, file_record
from .ordinary_artifacts import OrdinaryArtifactAuthority
from .presets.export_profiles import EXPORT_FIELD_TYPES, ExportError
from .scene.snapshots import ObservedSnapshot
from .shared.codec import NativeCodec, canonical_bytes, digest, loads


def _require(condition, reason):
    if not condition:
        raise ExportError(reason)


def api_operation(module, function, args=()):
    return {
        "kind": "api",
        "capability_id": f"api.{module}.{function}",
        "module": module,
        "function": function,
        "workflow": None,
        "args": list(args),
        "kwargs": {},
    }


def collect_read(session, module, function, args=(), *, timeout=30, context=None, key=None):
    """Preserve one signed native getter, including its actual request locator."""
    operation = api_operation(module, function, args)
    if context is None:
        result = session.call(operation, timeout=timeout)
    else:
        context.require(session)
        _require(key is not None, "RAW_PARENT_STAGE_KEY_REQUIRED")
        result = context.stages.call(key, operation, timeout=timeout)
    _require(
        result.get("api_outcome") == "success",
        result.get("reason_code") or "RAW_NATIVE_READ_FAILED",
    )
    _require(result.get("effect_state") != "unknown", "RAW_NATIVE_READ_UNKNOWN_OBSERVE_ONLY")
    _require(
        result.get("transport_state") == "responded" and result.get("request_id"),
        "RAW_NATIVE_READ_UNCONFIRMED",
    )
    return {
        "operation": operation,
        "request_id": result["request_id"],
        "native_result": deepcopy(result),
        "value": NativeCodec().decode(result["result"]),
    }


def collect_pattern_raw(session, pattern_index, *, context=None, key=None):
    _require(
        type(pattern_index) is int and 0 <= pattern_index <= 16384, "RAW_PATTERN_INDEX_INVALID"
    )
    values = {}
    for label, function in (
        ("name", "GetPatternPieceName"),
        ("shape", "GetPatternInputInformation"),
        ("grain_angle_raw", "GetPatternPieceGrainDirection"),
    ):
        values[label] = collect_read(
            session,
            "pattern_api",
            function,
            [pattern_index],
            context=context,
            key=None if context is None else (key, label),
        )
    return {
        "pattern_index": pattern_index,
        **values,
        "physical_unit": None,
        "grainline_vector_rest2d": None,
    }


def observe_export_options(session, *, context=None, key=None, timeout=30):
    """Read the existing bounded manifest's actual DTO descriptor/value probe."""
    from .contracts import runtime_fingerprint

    before = session.inspect()
    _require(
        isinstance(before, ObservedSnapshot) and before.source is session,
        "RAW_CAPTURE_SNAPSHOT_SOURCE_MISMATCH",
    )
    operation = session.operation("runtime_manifest")
    if context is None:
        result = session.call(operation, timeout=timeout)
    else:
        context.require(session)
        _require(key is not None, "RAW_PARENT_STAGE_KEY_REQUIRED")
        result = context.stages.call(key, operation, timeout=timeout)
    _require(
        result.get("transport_state") == "responded"
        and result.get("api_outcome") == "success"
        and result.get("effect_state") != "unknown"
        and result.get("request_id"),
        "RAW_EXPORT_OPTION_READ_UNCONFIRMED",
    )
    runtime = NativeCodec().decode(result["result"])
    after = session.inspect()
    _require(
        isinstance(after, ObservedSnapshot)
        and after.source is session
        and before.value["runtime_fingerprint"]
        == after.value["runtime_fingerprint"]
        == runtime_fingerprint(runtime),
        "RAW_EXPORT_OPTION_RUNTIME_CHANGED",
    )
    rows = [
        row for row in runtime.get("option_types", []) if row.get("name") == "ImportExportOption"
    ]
    _require(
        len(rows) == 1 and rows[0].get("error") is None, "RAW_EXPORT_OPTION_CONSTRUCTOR_UNOBSERVED"
    )
    fields = rows[0].get("fields")
    _require(type(fields) is list, "RAW_EXPORT_OPTION_FIELDS_UNOBSERVED")
    observed_types, unavailable, observed_values = {}, {}, {}
    for name, expected in EXPORT_FIELD_TYPES.items():
        matches = [row for row in fields if row.get("name") == name]
        _require(len(matches) == 1, "RAW_EXPORT_OPTION_FIELD_UNOBSERVED:" + name)
        row = matches[0]
        if row.get("error") == "AttributeError":
            unavailable[name] = "runtime_manifest ImportExportOption." + name + ": AttributeError"
        else:
            _require(
                row.get("error") is None
                and row.get("default_observed") is True
                and row.get("runtime_type") == expected,
                "RAW_EXPORT_OPTION_TYPE_UNOBSERVED:" + name,
            )
            observed_types[name] = expected
            observed_values[name] = deepcopy(row["value"])
    return ObservedSnapshot(
        {
            "contract": "raw_export_option_observation_v1",
            "runtime_fingerprint": runtime_fingerprint(runtime),
            "observed_option_types": observed_types,
            "observed_values": observed_values,
            "unavailable_field_evidence": unavailable,
            "validation_receipts": [
                {
                    "request_id": result["request_id"],
                    "operation_sha256": digest(operation),
                    "receipt_sha256": digest(result),
                }
            ],
        },
        session,
    )


def _explicit_options(session, observation, values, runtime):
    """Only an installed session's actual DTO observation may omit fields."""
    _require(
        isinstance(observation, ObservedSnapshot) and observation.source is session,
        "RAW_EXPORT_OPTION_OBSERVER_REQUIRED",
    )
    source = observation.value
    _require(
        source.get("contract") == "raw_export_option_observation_v1"
        and source.get("runtime_fingerprint") == runtime
        and type(source.get("validation_receipts")) is list
        and source["validation_receipts"],
        "RAW_EXPORT_OPTION_OBSERVATION_STALE",
    )
    unavailable = source.get("unavailable_field_evidence", {})
    _require(
        type(unavailable) is dict
        and set(unavailable) <= set(EXPORT_FIELD_TYPES)
        and all(type(value) is str and value.strip() for value in unavailable.values()),
        "RAW_EXPORT_UNAVAILABLE_FIELD_EVIDENCE_REQUIRED",
    )
    expected = set(EXPORT_FIELD_TYPES) - set(unavailable)
    _require(
        type(values) is dict and set(values) == expected, "RAW_CAPTURE_EXPLICIT_OPTIONS_REQUIRED"
    )
    _require(
        all(
            source.get("observed_option_types", {}).get(name) == EXPORT_FIELD_TYPES[name]
            for name in expected
        ),
        "RAW_CAPTURE_OPTION_TYPE_UNOBSERVED",
    )
    from .adapters.export import _typed_fields

    _typed_fields(values, {name: EXPORT_FIELD_TYPES[name] for name in expected})
    _require(
        {"bExportGarment", "bExportAvatar"} <= expected
        and (values["bExportGarment"] or values["bExportAvatar"]),
        "RAW_CAPTURE_EMPTY_TARGET",
    )
    _require(not values.get("bExportAnimation", False), "RAW_CAPTURE_STATIC_ONLY")
    _require(
        not any(
            values.get(k, False)
            for k in ("bSaveInZip", "bSaveColorWays", "bSaveColorWaysSingleFile")
        ),
        "RAW_CAPTURE_SINGLE_STATIC_FILE_REQUIRED",
    )
    return loads(canonical_bytes(values))


def collect_obj_raw(
    session, *, root, filename, option_values, option_observation, limits=None, timeout=120
):
    from .workflows.export import ExportRunner

    limits = limits or InspectionLimits()
    _require(session.evidence_origin == "md_native", "RAW_CAPTURE_NATIVE_SESSION_REQUIRED")
    before = session.inspect()
    _require(
        isinstance(before, ObservedSnapshot) and before.source is session,
        "RAW_CAPTURE_SNAPSHOT_SOURCE_MISMATCH",
    )
    runtime = before.value["runtime_fingerprint"]
    values = _explicit_options(session, option_observation, option_values, runtime)
    roots = tuple(Path(path).resolve() for path in session.bridge.output_roots)
    root = checked_path(Path(root).resolve(), roots)
    holder = {}

    def operation_factory(path):
        operation = api_operation(
            "export_api",
            "ExportOBJW",
            [str(path), {"$codec": "native", "type": "ImportExportOption", "fields": values}],
        )
        holder["operation"] = operation
        return operation

    exported = ExportRunner(session, output_root=root, limits=limits).run_bundle(
        filename=filename,
        format="obj",
        expected_files=(filename,),
        required_level="structure",
        operation_factory=operation_factory,
        metadata={
            "kind": "raw_host_calibration_v1",
            "runtime_fingerprint": runtime,
            "option_values": values,
            "physical_units_verified": False,
            "native_selection_verified": False,
            "live_repair_authority": False,
        },
        timeout=timeout,
        observed_preconditions=(
            "calibration_options_explicit",
            "export_options_validated",
            "fresh_output_approved",
        ),
    )
    _require(
        exported.get("complete") is True, exported.get("reason_code") or "RAW_EXPORT_UNCONFIRMED"
    )
    after = session.inspect()
    _require(
        isinstance(after, ObservedSnapshot)
        and after.source is session
        and after.value["runtime_fingerprint"] == runtime,
        "RAW_CAPTURE_RUNTIME_CHANGED",
    )
    stage = checked_path(Path(exported["staging_path"]), roots)
    path = checked_path(stage / filename, (stage,))
    mesh = read_obj_geometry(path, limits=limits, require_uv=False)
    native = exported["native_result"]
    signed = [
        row for row in native.get("artifacts", []) if Path(row["path"]).resolve() == path.resolve()
    ]
    _require(
        len(signed) == 1
        and signed[0].get("sha256") == mesh["artifact"]["sha256"]
        and ("bytes" not in signed[0] or signed[0]["bytes"] == mesh["artifact"]["bytes"])
        and file_record(path, limits) == mesh["artifact"],
        "RAW_CAPTURE_SIGNED_PRIMARY_ARTIFACT_MISMATCH",
    )
    return {
        "kind": "raw_host_calibration_v1",
        "request_id": native["request_id"],
        "operation": holder["operation"],
        "export": exported,
        "mesh": mesh,
        "before": deepcopy(before.value),
        "after": deepcopy(after.value),
        "option_observation": deepcopy(option_observation.value),
        "physical_units_verified": False,
        "native_selection_verified": False,
        "atomic_capture_verified": False,
        "live_repair_authority": False,
    }


def collect_ordinary_obj_raw(authority, request_id, *, approved_operation, approved_scope):
    """Read an authenticated ordinary artifact; never manufacture a v3 sample."""
    _require(type(authority) is OrdinaryArtifactAuthority, "ORDINARY_ARTIFACT_AUTHORITY_REQUIRED")
    _require(
        approved_operation.get("kind") == "api"
        and approved_operation.get("module") == "export_api"
        and approved_operation.get("function") == "ExportOBJW",
        "RAW_ORDINARY_OBJ_REQUIRED",
    )
    first = authority.authenticate(
        request_id, expected_operation=approved_operation, expected_scope=approved_scope
    )
    mesh = read_obj_geometry(
        Path(first["artifact"]["path"]), limits=authority.limits, require_uv=False
    )
    _require(mesh["artifact"] == first["artifact"], "RAW_ORDINARY_ARTIFACT_CHANGED")
    after = authority.authenticate(
        request_id, expected_operation=approved_operation, expected_scope=approved_scope
    )
    _require(first == after, "RAW_ORDINARY_AUTHORITY_CHANGED")
    return {
        "kind": "raw_host_calibration_v1",
        "mesh": mesh,
        "authority": first,
        "scope_kind": "historical_approved_export",
        "physical_units_verified": False,
        "native_selection_verified": False,
        "current_scene_verified": False,
        "atomic_capture_verified": False,
        "live_repair_authority": False,
    }


def role_scope_candidates(garment_only, avatar_only, joint):
    """Exact geometry experiment, not target/selection qualification."""

    def face_key(mesh, face):
        _require(len(face) == 3, "JOINT_ROLE_TRIANGLES_REQUIRED")
        return tuple(sorted(tuple(mesh["vertices"][index]) for index in face))

    remaining = {
        role: Counter(face_key(mesh, face) for face in mesh["faces"])
        for role, mesh in (("garment", garment_only), ("avatar", avatar_only))
    }
    scopes = defaultdict(set)
    for face, scope in zip(joint["faces"], joint["face_scopes"], strict=True):
        key = face_key(joint, face)
        choices = [role for role, counts in remaining.items() if counts[key] > 0]
        _require(len(choices) == 1, "JOINT_ROLE_FACE_AMBIGUOUS_OR_UNMATCHED")
        role = choices[0]
        remaining[role][key] -= 1
        token = (scope["object"], tuple(scope["groups"]))
        _require(token[0] or token[1], "JOINT_ROLE_SCOPE_UNLABELLED")
        scopes[token].add(role)
    _require(
        not any(count for counts in remaining.values() for count in counts.values()),
        "JOINT_ROLE_COVERAGE_INCOMPLETE",
    )
    _require(scopes and all(len(roles) == 1 for roles in scopes.values()), "JOINT_ROLE_SCOPE_MIXED")
    return [
        {"object": obj, "groups": list(groups), "role": next(iter(roles))}
        for (obj, groups), roles in scopes.items()
    ]
