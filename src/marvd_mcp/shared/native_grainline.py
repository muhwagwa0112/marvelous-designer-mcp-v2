"""Semantic grain vectors through an independently qualified native angle basis.

The API's degree scalar does not establish its zero axis or handedness. Only
source-installed evidence bound to the actual image/build/ABI may supply them.
No qualification or effect flags are accepted in workflow arguments.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass

from . import build_qualification as builds
from . import native_call_budget as call_budget
from . import native_pattern_binding as binding
from .codec import canonical_bytes, digest, loads

CONTRACT = "semantic_grainline_angle_v1"
WORKFLOW = "set_semantic_grainline"
SIGNATURES = {
    "GetPatternPieceGrainDirection": {"GetPatternPieceGrainDirection(arg0: int) -> float"},
    "SetPatternPieceGrainDirection": {
        "SetPatternPieceGrainDirection(arg0: int, arg1: float) -> None"
    },
}
REQUIRED_METHODS = sorted({**binding.SIGNATURES, **SIGNATURES})


@dataclass(frozen=True)
class NativeAngleBasis:
    executable_sha256: str
    md_build: str
    python_abi: str
    zero_axis: tuple[float, float]
    positive_rotation: str
    period_degrees: float
    evidence_id: str
    validation_receipts: tuple[str, ...]
    tolerance_degrees: float = 0.0001
    build_qualification: dict | None = None


def installed_angle_bases():
    """Installation source registry; current host has no independent angle proof."""
    result = []
    for record, calibration in builds.feature_calibrations("native_grainline_angle"):
        selected = builds.select_build_contract(
            "native_grainline_angle",
            executable_sha256=record.executable_sha256,
            md_build=record.md_build,
            python_abi=record.python_abi,
            source=builds.source_contract(),
        )
        result.append(
            NativeAngleBasis(
                executable_sha256=record.executable_sha256,
                md_build=record.md_build,
                python_abi=record.python_abi,
                evidence_id=record.evidence_id,
                **{
                    **calibration,
                    "zero_axis": tuple(calibration["zero_axis"]),
                    "validation_receipts": tuple(calibration["validation_receipts"]),
                },
                build_qualification=selected["binding"],
            )
        )
    return tuple(result)


def _vector(value):
    if (
        type(value) not in (list, tuple)
        or len(value) != 2
        or any(type(x) not in (int, float) or not math.isfinite(x) for x in value)
    ):
        raise ValueError("GRAINLINE_VECTOR_INVALID")
    length = math.hypot(*value)
    if not math.isfinite(length) or length <= 0:
        raise ValueError("GRAINLINE_VECTOR_INVALID")
    return [x / length for x in value]


def qualify(api, pattern_contract):
    result = {
        "contract": CONTRACT,
        "available": False,
        "contract_checked": False,
        "effect_verified": False,
        "required_methods": REQUIRED_METHODS,
    }
    try:
        records = installed_angle_bases()
        if not records:
            raise ValueError("NATIVE_GRAINLINE_ANGLE_BASIS_UNQUALIFIED")
        unit = binding._unit(pattern_contract)
        matches = [
            record
            for record in records
            if type(record) is NativeAngleBasis
            and all(
                getattr(record, field) == unit.get(field)
                for field in ("executable_sha256", "md_build", "python_abi")
            )
        ]
        if len(matches) != 1:
            raise ValueError("NATIVE_GRAINLINE_RUNTIME_UNQUALIFIED")
        basis = matches[0]
        builds.validate_feature_binding(
            "native_grainline_angle",
            basis.build_qualification,
            unit,
            signatures={
                ("pattern_api", name): docs
                for name, docs in {**binding.SIGNATURES, **SIGNATURES}.items()
            },
            calibration={
                "zero_axis": list(basis.zero_axis),
                "positive_rotation": basis.positive_rotation,
                "period_degrees": basis.period_degrees,
                "validation_receipts": list(basis.validation_receipts),
            },
        )
        zero = _vector(basis.zero_axis)
        if (
            abs(math.hypot(*basis.zero_axis) - 1) > 1e-12
            or basis.positive_rotation not in {"clockwise", "counterclockwise"}
            or type(basis.period_degrees) not in (int, float)
            or basis.period_degrees not in (180, 360)
            or type(basis.tolerance_degrees) not in (int, float)
            or not 0 < basis.tolerance_degrees <= 0.001
            or type(basis.evidence_id) is not str
            or not basis.evidence_id
            or type(basis.validation_receipts) is not tuple
            or not basis.validation_receipts
            or any(type(receipt) is not str or not receipt for receipt in basis.validation_receipts)
        ):
            raise ValueError("NATIVE_GRAINLINE_ANGLE_EVIDENCE_INVALID")
        binding._signatures(api, {**binding.SIGNATURES, **SIGNATURES})
        result.update(
            available=True,
            contract_checked=True,
            reason_code=None,
            angle_basis={
                **asdict(basis),
                "zero_axis": zero,
                "angle_unit": "degree",
                "validation_receipts": list(basis.validation_receipts),
            },
            unit_binding=unit,
            evidence_id=basis.evidence_id,
        )
    except (ValueError, TypeError, AttributeError) as error:
        result["reason_code"] = str(error)
    return result


def _angle(vector, basis):
    zero = basis["zero_axis"]
    angle = math.degrees(
        math.atan2(
            zero[0] * vector[1] - zero[1] * vector[0], zero[0] * vector[0] + zero[1] * vector[1]
        )
    )
    return (angle if basis["positive_rotation"] == "counterclockwise" else -angle) % basis[
        "period_degrees"
    ]


def _observed_vector(angle, basis):
    radians = math.radians(angle if basis["positive_rotation"] == "counterclockwise" else -angle)
    x, y = basis["zero_axis"]
    return [
        x * math.cos(radians) - y * math.sin(radians),
        x * math.sin(radians) + y * math.cos(radians),
    ]


def execute(kwargs, api, *, pattern_contract, source, budget=None):
    result = {
        "status": "precondition_failed",
        "effect_state": "none",
        "changed": False,
        "postcondition_state": "unavailable",
        "success_scope": "not_confirmed",
        "native_started": False,
        "automatic_retry_allowed": False,
    }
    counter, mutation_entered, started_at = None, False, 0
    try:
        kwargs, api, counter = call_budget.prepare(kwargs, api, budget=budget)
        started_at = counter.used
        if type(kwargs) is not dict or set(kwargs) != {"binding", "vector"}:
            raise ValueError("GRAINLINE_INPUT_INVALID")
        vector = _vector(kwargs["vector"])
        contract = qualify(api, pattern_contract)
        if contract["available"] is not True:
            raise ValueError(contract["reason_code"])
        previous = kwargs["binding"]
        fence = binding._identity(source())
        if (
            type(previous) is not dict
            or binding._identity(previous) != fence
            or previous.get("observation_sha256")
            != digest(
                {key: value for key, value in previous.items() if key != "observation_sha256"}
            )
        ):
            raise ValueError("GRAINLINE_BINDING_STALE")
        design = {
            "pattern_index": previous.get("pattern_index"),
            "panel_id": previous.get("panel_id"),
            "name": previous.get("name"),
            "paths": previous.get("design_paths"),
        }
        observed = binding.observe(design, api, contract=pattern_contract, source=source)
        if (
            observed.get("status") != "ok"
            or observed["binding"].get("paths") != previous.get("paths")
            or observed["binding"].get("native_geometry_sha256")
            != previous.get("native_geometry_sha256")
        ):
            raise ValueError(observed.get("reason_code") or "GRAINLINE_BINDING_STALE")
        catalog = binding._catalog(api)
        index = design["pattern_index"]
        if (
            index >= len(catalog)
            or catalog[index] != design["name"]
            or catalog.count(design["name"]) != 1
        ):
            raise ValueError("GRAINLINE_BINDING_STALE")
        if binding._identity(source()) != fence:
            raise ValueError("GRAINLINE_SOURCE_CHANGED")
        basis = contract["angle_basis"]
        target = _angle(vector, basis)
        edge_count = len(design["paths"][0]["edges"])
        # One setter, its scalar getter, then full bounded identity/geometry
        # readback. Reserve before mutation so exhaustion cannot omit that tail.
        counter.ensure(2 + binding.observation_calls(len(catalog), edge_count))
        mutation_entered = True
        returned = api.SetPatternPieceGrainDirection(index, target)
        if returned is not None:
            raise ValueError("GRAINLINE_SET_RETURN_UNCONFIRMED")
        actual = api.GetPatternPieceGrainDirection(index)
        if type(actual) not in (int, float) or not math.isfinite(actual):
            raise ValueError("GRAINLINE_READBACK_UNCONFIRMED")
        period = basis["period_degrees"]
        difference = abs((actual - target + period / 2) % period - period / 2)
        if difference > basis["tolerance_degrees"]:
            raise ValueError("GRAINLINE_READBACK_MISMATCH")
        after = binding.observe(
            design, api, contract=pattern_contract, source=source, expected_catalog=catalog
        )
        if (
            after.get("status") != "ok"
            or binding._identity(source()) != fence
            or after["binding"].get("paths") != previous.get("paths")
        ):
            raise ValueError(after.get("reason_code") or "GRAINLINE_TARGET_CHANGED_AFTER_SET")
        result.update(
            status="ok",
            effect_state="applied",
            changed=True,
            postcondition_state="passed",
            success_scope="semantic_grainline_readback",
            binding=after["binding"],
            grainline={
                "requested_vector": vector,
                "observed_vector": _observed_vector(actual, basis),
                "native_degrees": actual,
                "target_degrees": target,
                "angle_basis": loads(canonical_bytes(basis)),
            },
        )
    except Exception as error:
        result.update(
            status="unknown_outcome" if mutation_entered else "precondition_failed",
            effect_state="unknown" if mutation_entered else "none",
            changed=mutation_entered,
            reason_code=str(error) if isinstance(error, ValueError) else "GRAINLINE_NATIVE_FAILED",
            error=str(error)[:240],
        )
    finally:
        if counter is not None:
            result["native_started"] = counter.used > started_at
            result[call_budget.RESULT] = counter.to_dict()
    return result
