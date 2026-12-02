"""Regression cases from MD's one-decimal millimeter display."""

from itertools import combinations

import pytest

from marvd_mcp.calibration_completion import numeric_ui_reading, reference_landmarks_from_ui


def test_numeric_ui_reading_requires_a_matching_explicit_unit():
    capture = {
        "controls": {"dimension": {"title": "62.6mm"}},
        "capture_sha256": "local-fixture",
        "screenshot": {"type": "screenshot"},
    }
    arguments = {"unit": "mm", "unit_source": {"control": "unit"}, "uncertainty_mm": 0.05}
    assert numeric_ui_reading(capture, "dimension", **arguments)["value"] == 62.6
    for text in ("62.6cm", "62,6mm", "length 62.6mm"):
        capture["controls"]["dimension"]["title"] = text
        with pytest.raises(ValueError, match="UI_NUMERIC_TEXT_UNAVAILABLE"):
            numeric_ui_reading(capture, "dimension", **arguments)


def test_trilateration_checks_rounded_distances_to_every_anchor():
    # Each row is a different landmark pair that was shown by the one-decimal
    # editor. Its precision is coarser than the solver's floating-point model.
    pairs = [(i, j) for i, j in combinations(range(8), 2) if i < 4]
    readings = [
        113.0,
        79.0,
        47.0,
        137.9,
        122.4,
        91.9,
        178.6,
        137.9,
        122.4,
        79.0,
        47.0,
        145.7,
        117.1,
        91.9,
        113.0,
        145.7,
        47.0,
        151.0,
        145.7,
        113.0,
        79.0,
        168.4,
    ]
    rows = [
        {
            "landmarks": pair,
            "value": value,
            "unit": "mm",
            "uncertainty_mm": 0.05,
            "source_receipts": [{"test": "rounded display"}],
        }
        for pair, value in zip(pairs, readings, strict=True)
    ]
    frame = {
        "canonical_from_reference_axes": [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
        "origin_mm": [0, 0, 0],
        "frame_sources": [{"test": "local landmark frame"}],
        "tolerance_mm": 0.1,
    }
    result = reference_landmarks_from_ui(rows, **frame)
    assert len(result["distance_residuals_mm"]) == 22
    assert max(result["distance_residuals_mm"].values()) <= 0.1
    assert result["points_mm"][7] == pytest.approx([137, 97, 61], abs=0.1)
    # Keep the first three anchor readings fixed. The fourth observation must
    # still reject an inconsistent point, including after numerical refinement.
    rows[-1]["value"] += 2.0
    with pytest.raises(ValueError, match="REFERENCE_UI_MEASUREMENTS_INCONSISTENT"):
        reference_landmarks_from_ui(rows, **frame)
