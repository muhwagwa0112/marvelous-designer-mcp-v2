"""UNAPPLIED deterministic reference generator; no MD import or execution.

Generated coordinates have declared design units only. A host must independently
observe import/display units and actual landmark correspondence before any native
unit, 3D axis, or UV qualification can be computed from these reference inputs.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

# Existing shared.calibration_cases uses CreatePatternWithPoints(list(POINTS)).
# A separate source-installed case can use this fixed non-symmetric point list.
# It must retain coordinate_unit=native_unqualified until independent readback.
ASYMMETRIC_PATTERN_POINTS_NATIVE = (
    (13.0, 17.0, 0), (213.0, 17.0, 0), (239.0, 74.0, 0),
    (137.0, 159.0, 0), (21.0, 121.0, 0),
)

# Origin and three non-coplanar landmarks fit a mapping; four others are holdouts.
REFERENCE_POINTS_MM = (
    (0.0, 0.0, 0.0), (113.0, 0.0, 0.0), (0.0, 79.0, 0.0), (0.0, 0.0, 47.0),
    (113.0, 79.0, 0.0), (113.0, 0.0, 47.0), (0.0, 79.0, 47.0), (137.0, 97.0, 61.0),
)
# Closed reference surface with an asymmetric far corner, zero-based indices.
# Different distance signatures help match actual exported landmarks without
# pretending that native export vertex numbers preserve input vertex identity.
REFERENCE_FACES = (
    (0, 2, 4), (0, 4, 1), (3, 5, 7), (3, 7, 6),
    (0, 1, 5), (0, 5, 3), (2, 6, 7), (2, 7, 4),
    (0, 3, 6), (0, 6, 2), (1, 4, 7), (1, 7, 5),
)


def reference_payloads():
    """Return reproducible input bytes, never a native proof or ready record."""
    rows = ["# Declared design coordinates: millimeters; OBJ itself has no unit field.",
            "o independent_axis_reference"]
    rows += ["v " + " ".join(format(value, ".17g") for value in point) for point in REFERENCE_POINTS_MM]
    rows += ["f " + " ".join(str(index+1) for index in face) for face in REFERENCE_FACES]
    obj = ("\n".join(rows)+"\n").encode("ascii")
    specification = {
        "contract": "known_reference_input_specification_v1",
        "declared_design_unit": "mm", "native_unit_observed": None,
        "axis_reference_obj_sha256": hashlib.sha256(obj).hexdigest(),
        "reference_points_mm": REFERENCE_POINTS_MM,
        "fit_indices": [0, 1, 2, 3], "holdout_indices": [4, 5, 6, 7],
        "asymmetric_pattern_points_native": ASYMMETRIC_PATTERN_POINTS_NATIVE,
        "asymmetric_pattern_native_unit": "unqualified",
        "requires_host_observation": ["actual_import_or_display_unit",
            "actual_reference_scale", "actual_axis_and_landmark_correspondence",
            "same_artifact_uv_correspondence"],
        "physical_calibration_verified": False, "source_registration_performed": False,
    }
    return {"axis_reference.obj": obj,
        "reference_specification.json": (json.dumps(specification, ensure_ascii=False,
            sort_keys=True, indent=2, allow_nan=False)+"\n").encode("utf-8")}


def write_reference_inputs(output_directory):
    """Explicit future invocation only; refuse an existing destination directory."""
    output = Path(output_directory)
    output.mkdir(parents=True, exist_ok=False)
    for name, payload in reference_payloads().items():
        with (output/name).open("xb") as stream:
            stream.write(payload)
    return output
