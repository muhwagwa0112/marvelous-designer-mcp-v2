"""Authenticated raw inputs and geometric candidates for first calibration.

No production measurement qualification is required to read a settled probe.
Independent UI/import/anchor readings are not supplied by the current native
source; this module preserves that gap instead of issuing a build record.
"""

from __future__ import annotations

import hashlib
import math
from copy import deepcopy

from .calibration import _runtime, observe_raw_obj_calibration
from .calibration_resume import observe_pattern_calibration
from .host_uv_qualification import parse_linear_native_contour
from .known_reference_fixture import reference_payloads
from .shared import calibration_cases as cases
from .shared.codec import digest, loads
from .uv_boundary_alignment import (
    UVBoundaryError,
    enumerate_boundary_transforms,
    ordered_uv_boundary,
)


def _require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _contour(evidence):
    result = evidence["raw_result"]
    _require(
        type(result) is dict
        and result.get("coordinate_unit") == "native_unqualified"
        and result.get("physical_unit_qualified") is False,
        "CALIBRATION_RAW_PATTERN_RESULT_REQUIRED",
    )
    payload = loads(result["raw_pattern_input"])
    patterns = payload.get("Pattern InputInformation") if type(payload) is dict else None
    _require(
        type(patterns) is list
        and len(patterns) == 1
        and type(patterns[0]) is dict
        and type(patterns[0].get("Pattern name")) is str,
        "CALIBRATION_RAW_CONTOUR_SCHEMA_UNSUPPORTED",
    )
    contour = parse_linear_native_contour(result["raw_pattern_input"], patterns[0]["Pattern name"])
    lengths, points = result["raw_segment_lengths"], contour["points_native"]
    _require(
        len(lengths) == len(points) == len(contour["line_lengths_native"])
        and all(
            type(length) in (int, float) and math.isfinite(length) and 0 < length <= 1e9
            for length in lengths
        ),
        "CALIBRATION_RAW_LENGTH_LAYOUT_CHANGED",
    )
    return contour


def _native_lengths(evidence, contour, tolerance):
    """Check API readback against authored native numbers, never against mm."""
    # Use the original signed request's returned input values, not today's
    # definition of a case when observing a historical source version.
    points = evidence["raw_result"]["requested_points_native"]
    _require(
        type(points) in (list, tuple)
        and 4 <= len(points) <= 256
        and all(
            type(point) in (list, tuple)
            and len(point) == 3
            and all(
                type(value) in (int, float) and math.isfinite(value) and abs(value) <= 1e9
                for value in point
            )
            for point in points
        ),
        "CALIBRATION_RAW_REQUESTED_POINTS_INVALID",
    )
    expected = [
        math.dist(a[:2], b[:2]) for a, b in zip(points, points[1:] + points[:1], strict=False)
    ]
    lengths = evidence["raw_result"]["raw_segment_lengths"]
    _require(len(lengths) == len(expected), "CALIBRATION_RAW_LENGTH_LAYOUT_CHANGED")
    # Two fit edges and the remaining holdouts are independent computations of
    # one native-coordinate readback. They are not independent physical inputs.
    scale = math.fsum(lengths[i] * expected[i] for i in (0, 1)) / math.fsum(
        lengths[i] ** 2 for i in (0, 1)
    )
    _require(math.isfinite(scale) and scale > 0, "CALIBRATION_RAW_LENGTH_FIT_INVALID")
    residuals = [
        abs(length * scale - reference) for length, reference in zip(lengths, expected, strict=True)
    ]
    contour_errors = [
        abs(a - b) for a, b in zip(lengths, contour["line_lengths_native"], strict=True)
    ]
    return {
        "kind": "native_input_readback_numeric_candidate_v1",
        "native_input_units_per_getter_length_unit": scale,
        "fit_indices": [0, 1],
        "holdout_indices": list(range(2, len(lengths))),
        "residuals_native_input_units": residuals,
        "contour_length_residuals_native": contour_errors,
        "consistent_with_requested_native_input": max(residuals + contour_errors) <= tolerance,
        "tolerance_native": tolerance,
        "coordinate_unit": "native_unqualified",
        "physical_calibration_verified": False,
    }


def _raw_uv(mesh, contour, tolerance):
    """Find all geometric fits without treating native coordinates as mm."""
    indices, boundary = ordered_uv_boundary(mesh)
    candidates = enumerate_boundary_transforms(boundary, contour["points_native"], tolerance)
    return {
        "kind": "raw_uv_native_numeric_candidates_v1",
        "state": "unique_geometric_candidate" if len(candidates) == 1 else "ambiguous",
        "source_boundary_vt_indices": indices,
        "geometric_candidate_count": len(candidates),
        "candidates": [
            {
                "uv_to_native_unqualified": [list(row) for row in item.matrix],
                "maximum_boundary_residual_native": item.maximum_boundary_residual_mm,
                "source_corner_vt_indices": [indices[i] for i in item.uv_corner_positions],
                "source_boundary_vt_spans": [[indices[i] for i in span] for span in item.uv_spans],
                "native_boundary_point_spans": [list(span) for span in item.native_spans],
                "alignment_shift": item.shift,
                "alignment_direction": item.direction,
            }
            for item in candidates
        ],
        "coordinate_unit": "native_unqualified",
        "tolerance_native": tolerance,
        "physical_calibration_verified": False,
        "independent_transform_verified": False,
    }


def _export_inputs(engine, pattern, lease_id, intent_id):
    # OrdinaryArtifactAuthority verifies original signed request/receipt,
    # approval, final plan, journal settlement, and actual OBJ bytes.
    raw = observe_raw_obj_calibration(engine, lease_id=lease_id, intent_id=intent_id)
    _, _, _, store = _runtime(engine)
    with store.connect() as connection:
        row = connection.execute(
            "SELECT * FROM calibration_leases WHERE lease_id=?", (lease_id,)
        ).fetchone()
    _require(
        row is not None and row["state"] == "settled" and row["intent_id"] == intent_id,
        "CALIBRATION_PRODUCER_EXPORT_LEASE_CHANGED",
    )
    lease = loads(row["payload_json"])
    parent = store.find_intent(intent_id)
    _require(parent is not None, "CALIBRATION_PRODUCER_EXPORT_PARENT_MISSING")
    plan = parent["request"]["plan"]
    approved = raw["authority"]
    source = approved["source_receipts"]
    _require(
        len(source) == 1
        and source[0]["request_id"] == row["request_id"]
        and source[0]["plan_sha256"] == digest(plan)
        and approved["scope"] == pattern["document_scope"]
        and lease["host_policy"] == pattern["host_policy"]
        and lease.get("predecessor_request_id") == pattern["request_id"]
        and lease.get("predecessor_intent_id") == pattern["intent_id"]
        and lease["source_case_sha256"] == pattern["source_case_sha256"],
        "CALIBRATION_PRODUCER_PATTERN_EXPORT_PAIR_CHANGED",
    )
    metadata = plan.get("calibration", {})
    _require(
        metadata.get("probe_id") == cases.RAW_OBJ_PROBE_ID
        and metadata.get("lease_id") == lease_id
        and metadata.get("source_case_sha256") == pattern["source_case_sha256"]
        and metadata.get("predecessor_request_id") == pattern["request_id"]
        and metadata.get("predecessor_intent_id") == pattern["intent_id"]
        and metadata.get("predecessor_plan_sha256") == lease["predecessor_plan_sha256"],
        "CALIBRATION_PRODUCER_EXPORT_APPROVAL_CHANGED",
    )
    return raw


def produce_calibration_candidates(
    engine,
    *,
    pattern_lease_id,
    pattern_intent_id,
    export_lease_id=None,
    export_intent_id=None,
    tolerance_native=0.001,
):
    """Read accepted work; no new SDK calls, approval, export or registry write.

    Reference bytes are returned for the next actual host import/measurement.
    Their declared units do not establish physical interpretation inside MD.
    ``tolerance_native`` is solely the raw-coordinate computation tolerance.
    """
    _require(
        type(tolerance_native) in (int, float)
        and math.isfinite(tolerance_native)
        and 0 < tolerance_native <= 0.1,
        "CALIBRATION_RAW_NUMERIC_TOLERANCE_INVALID",
    )
    _require(
        (export_lease_id is None) == (export_intent_id is None),
        "CALIBRATION_EXPORT_LEASE_AND_INTENT_REQUIRED",
    )
    pattern = observe_pattern_calibration(
        engine, lease_id=pattern_lease_id, intent_id=pattern_intent_id
    )
    contour = _contour(pattern)
    references = reference_payloads()
    result = {
        "contract": "ordinary_calibration_numeric_producer_v1",
        "state": "numeric_candidates_only",
        "pattern_evidence": pattern,
        "document_scope": deepcopy(pattern["document_scope"]),
        "process_identity": deepcopy(pattern["host_policy"]["process_identity"]),
        "source_case_sha256": pattern["source_case_sha256"],
        "native_length_candidate": _native_lengths(pattern, contour, tolerance_native),
        "raw_uv_candidate": None,
        "raw_export": None,
        "reference_inputs": references,
        "reference_sha256": {
            name: hashlib.sha256(payload).hexdigest() for name, payload in references.items()
        },
        "missing_observations": [
            "independent_display_unit_and_lengths",
            "actual_reference_import_scale_axis_and_landmarks",
            "independent_same_artifact_uv_native_anchors",
        ],
        "unit_candidate": None,
        "coordinate_candidate": None,
        "uv_rule_candidate": None,
        "physical_calibration_verified": False,
        "independent_transform_verified": False,
        "registry_write_performed": False,
        "production_source_registration_performed": False,
        "computed_records": [],
        "current_scene_verified": False,
    }
    if export_lease_id is None:
        result["missing_observations"].append("settled_raw_obj_export")
        return result
    raw = _export_inputs(engine, pattern, export_lease_id, export_intent_id)
    result["raw_export"] = raw
    try:
        result["raw_uv_candidate"] = _raw_uv(raw["mesh"], contour, tolerance_native)
    except UVBoundaryError as error:
        # Authenticated bytes are retained even when their UV layout cannot
        # support this straight single-contour numerical experiment.
        result["raw_uv_candidate"] = {
            "state": "unavailable",
            "reason_code": error.reason_code,
            "physical_calibration_verified": False,
        }
    return result


def produce_completed_calibration_candidate(
    engine,
    *,
    pattern_lease_id,
    pattern_intent_id,
    reference_run_path,
    reference_spec,
    independent,
    runtime_manifest,
    measurement_config_templates,
    tolerance_mm,
    orthogonality_tolerance=1e-3,
):
    """Complete collected calibration through original-source reauthentication.

    Independent observations are numerical candidate inputs. This path computes
    the real consumer fields but never installs records or source factories.
    """
    from .calibration_completion import complete_calibration

    return complete_calibration(
        engine,
        pattern_lease_id=pattern_lease_id,
        pattern_intent_id=pattern_intent_id,
        reference_run_path=reference_run_path,
        reference_spec=reference_spec,
        independent=independent,
        runtime_manifest=runtime_manifest,
        measurement_config_templates=measurement_config_templates,
        tolerance_mm=tolerance_mm,
        orthogonality_tolerance=orthogonality_tolerance,
    )
