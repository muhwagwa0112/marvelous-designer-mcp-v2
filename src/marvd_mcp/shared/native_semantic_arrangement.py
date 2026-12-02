"""Landmark-local arrangement metadata, with no inferred realized 3D placement.

Reuses the native catalogue schema and existing select/orient/position/shape
sequence. Landmark ownership and coordinate conversion require source-installed
current-document calibration; native avatar list order never establishes owner.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from . import build_qualification as builds
from . import native_call_budget as budget_api
from . import native_pattern_binding as binding
from .arrangement import arrangement_catalog, select_arrangement
from .codec import canonical_bytes, digest, loads

CONTRACT = "semantic_arrangement_metadata_v1"
READ_WORKFLOW = "observe_semantic_arrangement"
WORKFLOW = "arrange_semantic_pattern"
PATTERN_SIGNATURES = {
    "GetArrangementList": {"GetArrangementList() -> List[Dict[str, str]]"},
    "GetArrangementOfPattern": {
        "GetArrangementOfPattern(*args, **kwargs)",
        "GetArrangementOfPattern() -> List[Dict[str, str]]",
        "GetArrangementOfPattern(arg0: int) -> Dict[str, str]",
        "GetArrangementOfPattern(arg0: str) -> Dict[str, str]",
    },
    "SetArrangement": {"SetArrangement(arg0: int, arg1: int) -> None"},
    "SetArrangementOrientation": {"SetArrangementOrientation(arg0: int, arg1: int) -> None"},
    "SetArrangementPosition": {
        "SetArrangementPosition(arg0: int, arg1: int, arg2: int, arg3: int) -> None"
    },
    "SetArrangementShapeStyle": {"SetArrangementShapeStyle(arg0: int, arg1: str) -> None"},
    "SetPatternLayer": {"SetPatternLayer(arg0: int, arg1: int) -> None"},
    "GetPatternLayer": {"GetPatternLayer(arg0: int) -> int"},
}
EXPORT_SIGNATURES = {
    "GetAvatarCount": {"GetAvatarCount() -> int"},
    "GetAvatarNameList": {"GetAvatarNameList() -> List[str]"},
}
UTILITY_SIGNATURES = {"GetAvatarProperties": {"GetAvatarProperties(arg0: int) -> Dict[str, str]"}}
REQUIRED_METHODS = {
    "pattern_api": sorted({**binding.SIGNATURES, **PATTERN_SIGNATURES}),
    "export_api": sorted(EXPORT_SIGNATURES),
    "utility_api": sorted(UTILITY_SIGNATURES),
}


@dataclass(frozen=True)
class InstalledLandmarkFrame:
    executable_sha256: str
    md_build: str
    python_abi: str
    scope_sha256: str
    avatar_ref: str
    avatar_index: int
    avatar_properties_sha256: str
    arrangement_catalog_sha256: str
    landmarks_json: str
    mm_per_native_offset: float
    orientation_zero_degrees: float
    orientation_sign: int
    orientation_period_degrees: int
    evidence_id: str
    validation_receipts: tuple[str, ...]
    build_qualification: dict | None = None


def installed_landmark_frames():
    """No current ordinary avatar/frame ownership calibration is installed."""
    return ()


def _vector(value):
    if (
        type(value) is not list
        or len(value) != 3
        or any(type(x) not in (int, float) or not math.isfinite(x) or abs(x) > 1e8 for x in value)
    ):
        raise ValueError("SEMANTIC_ARRANGEMENT_VECTOR_INVALID")
    return [float(x) for x in value]


def _matrix(value):
    if type(value) is not list or len(value) != 3:
        raise ValueError("SEMANTIC_ARRANGEMENT_FRAME_INVALID")
    matrix = [_vector(row) for row in value]
    for i in range(3):
        for j in range(3):
            if abs(sum(matrix[k][i] * matrix[k][j] for k in range(3)) - int(i == j)) > 1e-8:
                raise ValueError("SEMANTIC_ARRANGEMENT_FRAME_INVALID")
    return matrix


def _landmarks(frame):
    rows = loads(frame.landmarks_json)
    if type(rows) is not dict or not rows or len(rows) > 128:
        raise ValueError("SEMANTIC_ARRANGEMENT_LANDMARKS_INVALID")
    for name, row in rows.items():
        if (
            type(name) is not str
            or not name
            or type(row) is not dict
            or set(row)
            != {
                "position_mm",
                "world_axes",
                "offset_to_native",
                "arrangement_index",
                "arrangement_name",
                "shape",
            }
            or type(row["arrangement_index"]) is not int
            or not 0 <= row["arrangement_index"] <= 16383
            or type(row["arrangement_name"]) is not str
            or not row["arrangement_name"]
            or row["shape"] not in {"Flat", "Curved"}
        ):
            raise ValueError("SEMANTIC_ARRANGEMENT_LANDMARKS_INVALID")
        _vector(row["position_mm"])
        _matrix(row["world_axes"])
        _matrix(row["offset_to_native"])
    return rows


def _qualified(load_module, pattern_contract, source):
    records = installed_landmark_frames()
    if not records:
        raise ValueError("SEMANTIC_ARRANGEMENT_LANDMARK_FRAME_UNQUALIFIED")
    unit, scope = binding._unit(pattern_contract), binding._identity(source())
    matches = [
        record
        for record in records
        if type(record) is InstalledLandmarkFrame
        and record.scope_sha256 == digest(scope)
        and all(
            getattr(record, field) == unit.get(field)
            for field in ("executable_sha256", "md_build", "python_abi")
        )
    ]
    if len(matches) != 1:
        raise ValueError("SEMANTIC_ARRANGEMENT_SOURCE_SCOPE_UNQUALIFIED")
    frame = matches[0]
    builds.validate_feature_binding(
        "arrangement_metadata_basis",
        frame.build_qualification,
        unit,
        signatures={
            (module, name): docs
            for module, table in (
                ("pattern_api", {**binding.SIGNATURES, **PATTERN_SIGNATURES}),
                ("export_api", EXPORT_SIGNATURES),
                ("utility_api", UTILITY_SIGNATURES),
            )
            for name, docs in table.items()
        },
        calibration={
            key: getattr(frame, key)
            for key in (
                "mm_per_native_offset",
                "orientation_zero_degrees",
                "orientation_sign",
                "orientation_period_degrees",
            )
        },
    )
    if (
        type(frame.avatar_ref) is not str
        or not frame.avatar_ref
        or type(frame.avatar_index) is not int
        or not 0 <= frame.avatar_index < 8
        or type(frame.mm_per_native_offset) not in (int, float)
        or not math.isfinite(frame.mm_per_native_offset)
        or frame.mm_per_native_offset <= 0
        or type(frame.orientation_zero_degrees) not in (int, float)
        or not math.isfinite(frame.orientation_zero_degrees)
        or type(frame.orientation_sign) is not int
        or frame.orientation_sign not in (-1, 1)
        or type(frame.orientation_period_degrees) is not int
        or frame.orientation_period_degrees not in (180, 360)
        or type(frame.evidence_id) is not str
        or not frame.evidence_id
        or type(frame.validation_receipts) is not tuple
        or not frame.validation_receipts
        or any(type(value) is not str or not value for value in frame.validation_receipts)
    ):
        raise ValueError("SEMANTIC_ARRANGEMENT_CALIBRATION_INVALID")
    _landmarks(frame)
    for module, signatures in (
        ("pattern_api", {**binding.SIGNATURES, **PATTERN_SIGNATURES}),
        ("export_api", EXPORT_SIGNATURES),
        ("utility_api", UTILITY_SIGNATURES),
    ):
        binding._signatures(load_module(module), signatures)
    return frame


def qualify(load_module, pattern_contract, source):
    result = {
        "contract": CONTRACT,
        "available": False,
        "contract_checked": False,
        "effect_verified": False,
        "realized_3d_state": "unverified",
        "strengthen_readback_available": False,
        "required_methods": REQUIRED_METHODS,
    }
    try:
        frame = _qualified(load_module, pattern_contract, source)
        result.update(
            available=True,
            contract_checked=True,
            reason_code=None,
            evidence_id=frame.evidence_id,
            avatar_ref=frame.avatar_ref,
            scope_sha256=frame.scope_sha256,
            landmarks=sorted(_landmarks(frame)),
            rotation_scope="landmark_local_z_only",
            offset_scope="exact_integer_native_offsets",
            unit_binding=binding._unit(pattern_contract),
        )
    except (ValueError, TypeError, AttributeError, OSError) as error:
        result["reason_code"] = str(error)
    return result


def _observation(load_module, frame, source):
    scope = binding._identity(source())
    if digest(scope) != frame.scope_sha256:
        raise ValueError("SEMANTIC_ARRANGEMENT_SOURCE_CHANGED")
    avatars, utility, patterns = (
        load_module(name) for name in ("export_api", "utility_api", "pattern_api")
    )
    count, names = avatars.GetAvatarCount(), avatars.GetAvatarNameList()
    if (
        type(count) is not int
        or not 0 <= count <= 8
        or type(names) is not list
        or len(names) != count
        or any(type(name) is not str for name in names)
        or frame.avatar_index >= count
        or names[frame.avatar_index] != frame.avatar_ref
        or names.count(frame.avatar_ref) != 1
    ):
        raise ValueError("SEMANTIC_ARRANGEMENT_AVATAR_TARGET_CHANGED")
    properties = utility.GetAvatarProperties(frame.avatar_index)
    raw_catalog = patterns.GetArrangementList()
    catalog = arrangement_catalog(raw_catalog)
    if (
        digest(properties) != frame.avatar_properties_sha256
        or digest(raw_catalog) != frame.arrangement_catalog_sha256
    ):
        raise ValueError("SEMANTIC_ARRANGEMENT_AVATAR_OR_CATALOG_CHANGED")
    rows = _landmarks(frame)
    for row in rows.values():
        select_arrangement(
            raw_catalog, index=row["arrangement_index"], name=row["arrangement_name"]
        )
    if binding._identity(source()) != scope:
        raise ValueError("SEMANTIC_ARRANGEMENT_SOURCE_CHANGED")
    return {
        "contract": CONTRACT,
        "source": scope,
        "avatar_ref": frame.avatar_ref,
        "avatar_index": frame.avatar_index,
        "avatar_properties_sha256": digest(properties),
        "arrangement_catalog_sha256": digest(raw_catalog),
        "arrangement_count": len(catalog),
        "landmarks_mm": {name: row["position_mm"] for name, row in rows.items()},
        "landmark_frames": rows,
        "evidence_id": frame.evidence_id,
        "conversion": {
            "mm_per_native_offset": frame.mm_per_native_offset,
            "orientation_zero_degrees": frame.orientation_zero_degrees,
            "orientation_sign": frame.orientation_sign,
            "orientation_period_degrees": frame.orientation_period_degrees,
        },
        "realized_3d_state": "unverified",
        "placement_verified": False,
    }


def _ports(kwargs, load_module, budget):
    kwargs, pattern, counter = budget_api.prepare(kwargs, load_module("pattern_api"), budget=budget)

    def modules(name):
        return pattern if name == "pattern_api" else budget_api.wrap(load_module(name), counter)

    return kwargs, modules, counter


def observe(kwargs, load_module, *, pattern_contract, source, budget=None):
    result = {
        "status": "precondition_failed",
        "effect_state": "none",
        "changed": False,
        "native_started": False,
        "postcondition_state": "unavailable",
    }
    counter, start = None, 0
    try:
        kwargs, modules, counter = _ports(kwargs, load_module, budget)
        start = counter.used
        if kwargs:
            raise ValueError("SEMANTIC_ARRANGEMENT_OBSERVATION_INPUT_INVALID")
        frame = _qualified(modules, pattern_contract, source)
        result.update(
            observation=_observation(modules, frame, source),
            status="ok",
            postcondition_state="passed",
            success_scope="avatar_landmark_arrangement_metadata_readback",
        )
    except Exception as error:
        result.update(
            reason_code=str(error)
            if isinstance(error, ValueError)
            else "SEMANTIC_ARRANGEMENT_READ_FAILED",
            error=str(error)[:240],
        )
    finally:
        if counter is not None:
            result.update(native_started=counter.used > start, native_call_budget=counter.to_dict())
    return result


def placement_values(placement, frame):
    return _placement_values(
        placement,
        frame.avatar_ref,
        _landmarks(frame),
        frame.mm_per_native_offset,
        frame.orientation_zero_degrees,
        frame.orientation_sign,
        frame.orientation_period_degrees,
    )


def project_placement(placement, observation):
    """Pure prepare-time representability check; never native qualification.

    The factory supplies its authenticated observation. The native entry point
    independently uses installed_landmark_frames and never accepts this basis.
    """
    if (
        type(observation) is not dict
        or observation.get("contract") != CONTRACT
        or observation.get("placement_verified") is not False
        or observation.get("realized_3d_state") != "unverified"
    ):
        raise ValueError("SEMANTIC_ARRANGEMENT_OBSERVATION_UNAVAILABLE")
    conversion = observation.get("conversion")
    if (
        type(conversion) is not dict
        or set(conversion)
        != {
            "mm_per_native_offset",
            "orientation_zero_degrees",
            "orientation_sign",
            "orientation_period_degrees",
        }
        or type(conversion["mm_per_native_offset"]) not in (int, float)
        or not math.isfinite(conversion["mm_per_native_offset"])
        or conversion["mm_per_native_offset"] <= 0
        or type(conversion["orientation_zero_degrees"]) not in (int, float)
        or not math.isfinite(conversion["orientation_zero_degrees"])
        or type(conversion["orientation_sign"]) is not int
        or conversion["orientation_sign"] not in (-1, 1)
        or type(conversion["orientation_period_degrees"]) is not int
        or conversion["orientation_period_degrees"] not in (180, 360)
    ):
        raise ValueError("SEMANTIC_ARRANGEMENT_CONVERSION_INVALID")

    # Validate the same finite orthonormal frames as the native installed route.
    class Frames:
        landmarks_json = canonical_bytes(observation.get("landmark_frames")).decode("utf-8")

    return _placement_values(
        placement,
        observation.get("avatar_ref"),
        _landmarks(Frames),
        conversion["mm_per_native_offset"],
        conversion["orientation_zero_degrees"],
        conversion["orientation_sign"],
        conversion["orientation_period_degrees"],
    )


def _placement_values(placement, avatar_ref, landmarks, scale, zero, sign, period):
    if (
        type(placement) is not dict
        or set(placement)
        != {"avatar_ref", "avatar_landmark", "offset_mm", "rotation_degrees", "layer"}
        or placement["avatar_ref"] != avatar_ref
        or type(placement["layer"]) is not int
        or not 0 <= placement["layer"] < 2**31
    ):
        raise ValueError("SEMANTIC_ARRANGEMENT_INPUT_INVALID")
    landmark = landmarks.get(placement["avatar_landmark"])
    if landmark is None:
        raise ValueError("SEMANTIC_ARRANGEMENT_LANDMARK_UNAVAILABLE")
    offset, rotation = _vector(placement["offset_mm"]), _vector(placement["rotation_degrees"])
    if rotation[0] != 0 or rotation[1] != 0:
        raise ValueError("SEMANTIC_ARRANGEMENT_ROTATION_AXES_UNSUPPORTED")

    def multiply(matrix, vector):
        return [sum(a * b for a, b in zip(row, vector, strict=False)) for row in matrix]

    native = [value / scale for value in multiply(landmark["offset_to_native"], offset)]
    orientation = (zero + sign * rotation[2]) % period
    if any(
        abs(value - round(value)) > 1e-8 or not -(2**31) <= round(value) < 2**31
        for value in [*native, orientation]
    ):
        raise ValueError("SEMANTIC_ARRANGEMENT_TRANSFORM_NOT_REPRESENTABLE")
    target = [
        a + b
        for a, b in zip(
            landmark["position_mm"], multiply(landmark["world_axes"], offset), strict=False
        )
    ]
    return landmark, [round(value) for value in native], round(orientation), target


def execute(kwargs, load_module, *, pattern_contract, source, budget=None):
    result = {
        "status": "precondition_failed",
        "effect_state": "none",
        "changed": False,
        "native_started": False,
        "postcondition_state": "unavailable",
        "automatic_retry_allowed": False,
        "placement_verified": False,
        "realized_3d_state": "unverified",
        "full_placement_postcondition": "unavailable",
    }
    counter, mutation, start = None, False, 0
    try:
        kwargs, modules, counter = _ports(kwargs, load_module, budget)
        start = counter.used
        if type(kwargs) is not dict or set(kwargs) != {"binding", "placement"}:
            raise ValueError("SEMANTIC_ARRANGEMENT_INPUT_INVALID")
        frame = _qualified(modules, pattern_contract, source)
        landmark, position, orientation, world_target = placement_values(kwargs["placement"], frame)
        previous, scope = kwargs["binding"], binding._identity(source())
        if (
            type(previous) is not dict
            or binding._identity(previous) != scope
            or previous.get("observation_sha256")
            != digest({k: v for k, v in previous.items() if k != "observation_sha256"})
        ):
            raise ValueError("SEMANTIC_ARRANGEMENT_BINDING_STALE")
        api = modules("pattern_api")
        design = {
            "pattern_index": previous.get("pattern_index"),
            "panel_id": previous.get("panel_id"),
            "name": previous.get("name"),
            "paths": previous.get("design_paths"),
        }
        current = binding.observe(design, api, contract=pattern_contract, source=source)
        if current.get("status") != "ok" or current["binding"]["paths"] != previous.get("paths"):
            raise ValueError(current.get("reason_code") or "SEMANTIC_ARRANGEMENT_BINDING_STALE")
        before = _observation(modules, frame, source)
        index = design["pattern_index"]
        prior_metadata, prior_layer = api.GetArrangementOfPattern(index), api.GetPatternLayer(index)
        if type(prior_metadata) is not dict or type(prior_layer) is not int:
            raise ValueError("SEMANTIC_ARRANGEMENT_PATTERN_READBACK_INVALID")
        arrangement_catalog([prior_metadata])
        catalog = binding._catalog(api)
        if (
            index >= len(catalog)
            or catalog[index] != design["name"]
            or catalog.count(design["name"]) != 1
        ):
            raise ValueError("SEMANTIC_ARRANGEMENT_BINDING_STALE")
        # Six setters, two metadata getters, four avatar/catalog reads and a
        # complete semantic target observation; all are reserved before mutation.
        counter.ensure(
            12 + binding.observation_calls(len(catalog), len(design["paths"][0]["edges"]))
        )
        calls = [
            ("SetArrangement", [index, landmark["arrangement_index"]]),
            ("SetArrangementOrientation", [index, orientation]),
            ("SetArrangementPosition", [index, *position]),
            (
                "SetArrangementShapeStyle",
                [index, "Curved" if landmark["shape"] == "Flat" else "Flat"],
            ),
            ("SetArrangementShapeStyle", [index, landmark["shape"]]),
            ("SetPatternLayer", [index, kwargs["placement"]["layer"]]),
        ]
        for method, arguments in calls:
            if binding._identity(source()) != scope:
                raise ValueError("SEMANTIC_ARRANGEMENT_SOURCE_CHANGED")
            mutation = True
            if getattr(api, method)(*arguments) is not None:
                raise ValueError("SEMANTIC_ARRANGEMENT_SET_RETURN_UNCONFIRMED")
        after_metadata, after_layer = api.GetArrangementOfPattern(index), api.GetPatternLayer(index)
        selected = select_arrangement(
            [after_metadata], index=landmark["arrangement_index"], name=landmark["arrangement_name"]
        )
        if (
            selected["ArrangementType"] != landmark["shape"]
            or type(after_layer) is not int
            or after_layer != kwargs["placement"]["layer"]
            or any(
                float(selected[key]) != expected
                for key, expected in zip(
                    (
                        "ArrangementOffsetX",
                        "ArrangementOffsetY",
                        "ArrangementOffsetZ",
                        "ArrangementOrientation",
                    ),
                    [*position, orientation],
                    strict=False,
                )
            )
        ):
            raise ValueError("SEMANTIC_ARRANGEMENT_METADATA_READBACK_MISMATCH")
        after = _observation(modules, frame, source)
        observed = binding.observe(
            design, api, contract=pattern_contract, source=source, expected_catalog=catalog
        )
        if (
            digest(after) != digest(before)
            or observed.get("status") != "ok"
            or observed["binding"]["paths"] != previous.get("paths")
            or binding._identity(source()) != scope
        ):
            raise ValueError("SEMANTIC_ARRANGEMENT_TARGET_CHANGED_AFTER_SET")
        result.update(
            status="ok",
            effect_state="applied",
            changed=True,
            postcondition_state="passed",
            success_scope="arrangement_metadata_readback",
            metadata_postcondition="passed",
            arrangement_after=after_metadata,
            layer=after_layer,
            binding=observed["binding"],
            expected_world_position_mm=world_target,
            expected_world_position_state="design_target_only",
            source_observation=after,
        )
    except Exception as error:
        result.update(
            status="unknown_outcome" if mutation else "precondition_failed",
            effect_state="unknown" if mutation else "none",
            changed=mutation,
            reason_code=str(error)
            if isinstance(error, ValueError)
            else "SEMANTIC_ARRANGEMENT_NATIVE_FAILED",
            error=str(error)[:240],
        )
    finally:
        if counter is not None:
            result.update(native_started=counter.used > start, native_call_budget=counter.to_dict())
    return result
