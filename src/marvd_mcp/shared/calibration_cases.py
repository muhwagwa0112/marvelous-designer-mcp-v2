"""Installed, bounded disposable calibration cases for the ordinary dispatcher.

Raw native coordinates and stable getter results do not qualify physical units,
production preservation, selection, or live capture. No caller code is executed.
"""

from __future__ import annotations

import hashlib
import math
from pathlib import Path

from . import native_call_budget as call_budget
from .build_qualification import PATTERN_SIGNATURES, documented_signatures
from .codec import digest
from .native_dto import serialize
from .native_pattern_binding import CREATION_SIGNATURES

WORKFLOW = "calibration_rectangle_2d_v1"
PROBE_ID = "rectangle_2d_v1"
RAW_OBJ_PROBE_ID = "raw_obj_export_v1"
ROLE_EXPORT_PROBES = {
    "reference_garment_obj_v1": "garment",
    "reference_avatar_obj_v1": "avatar",
    "reference_joint_obj_v1": "joint",
}
RAW_EXPORT_PROBES = frozenset({RAW_OBJ_PROBE_ID, *ROLE_EXPORT_PROBES})
MIN_RAW_CALLS = 10
MAX_JOB_CALLS = 64
POINTS = ((13.0, 17.0, 0), (213.0, 17.0, 0), (213.0, 117.0, 0), (13.0, 117.0, 0))
ASYMMETRIC_PROBE_ID = "asymmetric_2d_v1"
ASYMMETRIC_WORKFLOW = "calibration_asymmetric_2d_v1"
ASYMMETRIC_POINTS = (
    (13.0, 17.0, 0),
    (213.0, 17.0, 0),
    (239.0, 74.0, 0),
    (137.0, 159.0, 0),
    (21.0, 121.0, 0),
)
PATTERN_CASES = {
    PROBE_ID: (WORKFLOW, POINTS, "disposable_rectangle_raw_readback"),
    ASYMMETRIC_PROBE_ID: (
        ASYMMETRIC_WORKFLOW,
        ASYMMETRIC_POINTS,
        "disposable_asymmetric_raw_readback",
    ),
}


def pattern_case(probe_id):
    if probe_id not in PATTERN_CASES:
        raise ValueError("CALIBRATION_CASE_UNSUPPORTED")
    workflow, points, success_scope = PATTERN_CASES[probe_id]
    return {
        "workflow": workflow,
        "points": points,
        "success_scope": success_scope,
        "minimum_raw_calls": len(points) + 6,
    }


SIGNATURES = {
    name: PATTERN_SIGNATURES[name]
    for name in ("GetPatternCount", "GetPatternInputInformation", "GetLineLength")
}
SIGNATURES["CreatePatternWithPoints"] = CREATION_SIGNATURES["CreatePatternWithPoints"]


def source_case_sha256():
    return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def require_paired_source(expected):
    if type(expected) is not str or expected != source_case_sha256():
        raise ValueError("CALIBRATION_SOURCE_CASE_CHANGED")


def validate_exact_arguments(kwargs):
    if type(kwargs) is not dict or set(kwargs) != {
        "lease_id",
        "output_root",
        "source_case_sha256",
        call_budget.ARGUMENT,
    }:
        raise ValueError("CALIBRATION_ARGUMENTS_INVALID")
    if any(
        type(kwargs[key]) is not str or not kwargs[key]
        for key in ("lease_id", "output_root", "source_case_sha256")
    ):
        raise ValueError("CALIBRATION_ARGUMENTS_INVALID")
    allowance = kwargs[call_budget.ARGUMENT]
    if type(allowance) is not int or not 0 <= allowance <= MAX_JOB_CALLS:
        raise ValueError("CALIBRATION_ALLOWANCE_INVALID")
    require_paired_source(kwargs["source_case_sha256"])
    return dict(kwargs)


def require_remaining_budget(request, limit, *, probe_id=PROBE_ID):
    kwargs = validate_exact_arguments(request["operation"]["kwargs"])
    minimum = pattern_case(probe_id)["minimum_raw_calls"]
    # This allowance is the journal-resolved remainder, never the original cap.
    if (
        type(limit) is not int
        or not minimum <= limit <= MAX_JOB_CALLS
        or not minimum <= kwargs[call_budget.ARGUMENT] <= limit
    ):
        raise ValueError("CALIBRATION_ALLOWANCE_OUTSIDE_LEASE")


def _require_signatures(api):
    rows = {}
    for name, expected in SIGNATURES.items():
        native = getattr(api, name, None)
        actual = documented_signatures(name, getattr(native, "__doc__", None))
        if not callable(native) or actual != expected:
            raise ValueError("CALIBRATION_SIGNATURE_UNSUPPORTED:" + name)
        rows[name] = sorted(actual)
    return rows


def descriptor(api):
    result = {
        "contract": "disposable_raw_calibration_v1",
        "probe_id": PROBE_ID,
        "source_case_sha256": source_case_sha256(),
        "available": False,
        "physical_unit_qualified": False,
        "pattern_cases": {probe: pattern_case(probe) for probe in PATTERN_CASES},
    }
    try:
        result["signatures"] = _require_signatures(api)
        result["available"] = True
    except (ValueError, TypeError, AttributeError) as error:
        result["reason_code"] = str(error)
    return result


def rectangle2d_v1(kwargs, api, *, claim):
    return _pattern2d_v1(kwargs, api, claim=claim, probe_id=PROBE_ID)


def asymmetric2d_v1(kwargs, api, *, claim):
    return _pattern2d_v1(kwargs, api, claim=claim, probe_id=ASYMMETRIC_PROBE_ID)


def _pattern2d_v1(kwargs, api, *, claim, probe_id):
    from .calibration_scope import require_native_calibration_claim

    specification = pattern_case(probe_id)
    points, minimum = specification["points"], specification["minimum_raw_calls"]

    result = {
        "status": "precondition_failed",
        "changed": False,
        "effect_state": "none",
        "postcondition_state": "unavailable",
        "success_scope": "not_executed",
        "native_started": False,
        "probe_id": probe_id,
        "physical_unit_qualified": False,
        "coordinate_unit": "native_unqualified",
        "calls": [],
    }
    counter, started_at, mutation_entered = None, 0, False
    try:
        checked = validate_exact_arguments(kwargs)
        require_native_calibration_claim(claim, checked, probe_id=probe_id)
        clean, api, counter = call_budget.prepare(checked, api)
        started_at = counter.used
        if counter.limit is None:
            raise ValueError("CALIBRATION_FINITE_BUDGET_REQUIRED")
        result["signatures"] = _require_signatures(api)
        result["source_case_sha256"] = clean["source_case_sha256"]
        result["lease_id"] = clean["lease_id"]

        def invoke(name, *args):
            entry = {"function": name, "args": serialize(args)}
            result["calls"].append(entry)
            before = counter.used
            try:
                value = getattr(api, name)(*args)
                entry["returned"] = serialize(value)
                return value
            except Exception as error:
                entry["raised"] = {"type": type(error).__name__, "detail": str(error)[:240]}
                raise
            finally:
                entry["native_call_debit"] = counter.used - before

        counter.ensure(minimum)
        before = invoke("GetPatternCount")
        if type(before) is not int or before != 0:
            raise ValueError("CALIBRATION_EMPTY_PATTERN_DOCUMENT_REQUIRED")
        # Preserve the entire mandatory verification tail before mutation entry.
        counter.ensure(minimum - 1)
        mutation_entered = True
        index = invoke("CreatePatternWithPoints", list(points))
        if type(index) is not int or index != 0:
            raise ValueError("CALIBRATION_CREATE_INDEX_UNCONFIRMED")
        count = invoke("GetPatternCount")
        if type(count) is not int or count != 1:
            raise ValueError("CALIBRATION_APPEND_COUNT_UNCONFIRMED")
        raw = invoke("GetPatternInputInformation", index)
        if type(raw) is not str or not raw:
            raise ValueError("CALIBRATION_RAW_OUTLINE_UNAVAILABLE")
        lengths = [invoke("GetLineLength", index, segment) for segment in range(len(points))]
        if any(
            type(value) not in (float, int) or not math.isfinite(value) or value <= 0
            for value in lengths
        ):
            raise ValueError("CALIBRATION_RAW_LENGTH_UNAVAILABLE")
        confirmed = invoke("GetPatternInputInformation", index)
        final_count = invoke("GetPatternCount")
        if digest(raw) != digest(confirmed) or type(final_count) is not int or final_count != 1:
            raise ValueError("CALIBRATION_READBACK_CHANGED")
        result.update(
            status="ok",
            changed=True,
            effect_state="applied",
            postcondition_state="passed",
            success_scope=specification["success_scope"],
            pattern_index=index,
            requested_points_native=serialize(points),
            raw_pattern_input=raw,
            raw_segment_lengths=lengths,
            raw_pattern_input_sha256=digest(raw),
        )
    except Exception as error:
        result.update(
            status="unknown_outcome" if mutation_entered else "precondition_failed",
            effect_state="unknown" if mutation_entered else "none",
            changed=mutation_entered,
            reason_code=str(error)
            if isinstance(error, ValueError)
            else "CALIBRATION_NATIVE_FAILED",
            error=str(error)[:240],
        )
    finally:
        if counter is not None:
            result["native_started"] = counter.used > started_at
            result[call_budget.RESULT] = counter.to_dict()
    return result
