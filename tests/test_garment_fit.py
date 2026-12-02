"""Explicit physical surface dimension and strict GarmentSpec entry contracts."""

from copy import deepcopy

import pytest
from pydantic import ValidationError
from test_garment_compiler import observations, specimen
from test_garment_quality import cube, observation

from marvd_mcp.garment_quality import evaluate, validate_profile
from marvd_mcp.garment_specs import GarmentSpecV1
from marvd_mcp.workflows.garment import compile_garment_spec


def test_fit_dimensions_use_explicit_canonical_surface_and_never_merge_section_components():
    obs = observation()
    obs.pop("rest_correspondence")
    obs["garments"] = {"panel": cube((30, 40, 50))}
    obs["coordinate_provenance"] = {
        "units": "mm",
        "axis_transform": [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
        "basis": "right_handed_x_right_y_forward_z_up",
        "method": "qualified_export_transform_already_applied",
        "source_coordinate_provenance": {
            "physical_units_verified": True,
            "axis_basis_verified": True,
            "validation_receipts": [{"id": "synthetic-unit-reference"}],
        },
    }
    section = {
        "kind": "section_circumference",
        "panel_ids": ["panel"],
        "axis": 2,
        "coordinate_mm": 51.0,
    }
    profile = {
        "metrics": {
            "fit.chest_mm": {"unit": "mm", "min": 7.99, "max": 8.01, "measurement": section},
            "fit.height_mm": {
                "unit": "mm",
                "min": 1.99,
                "max": 2.01,
                "measurement": {"kind": "extent", "panel_ids": ["panel"], "axis": 2},
            },
        }
    }
    result = evaluate(obs, profile)
    assert result["quality_state"] == "pass"
    assert {m["name"]: m["value"] for m in result["metrics"] if m["name"].startswith("fit.")} == {
        "fit.chest_mm": 8,
        "fit.height_mm": 2,
    }
    # A disconnected second torso/limb stays a separate contour, never a hull.
    second = cube((40, 40, 50))
    panel = obs["garments"]["panel"]
    offset = len(panel["vertices"])
    panel["vertices"] += second["vertices"]
    panel["faces"] += [[offset + i for i in face] for face in second["faces"]]
    assert evaluate(obs, profile)["quality_state"] == "unknown"
    section["contour_index"] = 1
    assert evaluate(obs, profile)["quality_state"] == "pass"
    obs["coordinate_provenance"]["source_coordinate_provenance"]["physical_units_verified"] = False
    result = evaluate(obs, profile)
    assert result["quality_state"] == "unknown"
    assert all(m["value"] is None for m in result["metrics"] if m["name"].startswith("fit."))
    obs["coordinate_provenance"] = ["malformed"]
    assert evaluate(obs, profile)["quality_state"] == "unknown"
    with pytest.raises(ValueError, match="FIT_METRIC_NAME"):
        validate_profile({"metrics": {"warp_strain_p95": profile["metrics"]["fit.chest_mm"]}})

    # Rounding intersections must not close a real sub-micron slit, or merge
    # two coincident layers into a single apparently valid circumference.
    from marvd_mcp.garment_quality import section_contours

    original = cube((30, 40, 50))
    split = {"vertices": [], "faces": []}
    for index, face in enumerate(original["faces"]):
        start = len(split["vertices"])
        split["vertices"] += [
            [p[0] + (1e-8 if index == 4 else 0), p[1], p[2]]
            for p in [original["vertices"][v] for v in face]
        ]
        split["faces"].append([start, start + 1, start + 2])
    with pytest.raises(ValueError, match="SECTION_NOT_CLOSED"):
        section_contours(**split, axis=2, coordinate_mm=51.0)
    n = len(original["vertices"])
    with pytest.raises(ValueError, match="SECTION_COINCIDENT"):
        section_contours(
            original["vertices"] * 2,
            original["faces"] + [[v + n for v in f] for f in original["faces"]],
            axis=2,
            coordinate_mm=51.0,
        )


def test_surface_measurement_is_compiled_from_real_spec_and_changes_immutable_plan_hash():
    spec = specimen()
    rule = {
        "unit": "mm",
        "max": 20.0,
        "required": True,
        "minimum_coverage": 1.0,
        "measurement": {"kind": "extent", "panel_ids": ["front"], "axis": 2},
    }
    spec["quality_profile"]["metrics"]["fit.height_mm"] = rule
    typed = GarmentSpecV1.model_validate(spec)
    assert typed.quality_profile.metrics["fit.height_mm"].measurement.panel_ids == ["front"]
    capabilities, avatar = observations()
    capabilities["quality.metric.fit.height_mm"] = deepcopy(
        capabilities["quality.metric.thin_surface_collision"]
    )
    first = compile_garment_spec(spec, capabilities, avatar)
    rule["measurement"]["axis"] = 1
    assert compile_garment_spec(spec, capabilities, avatar).plan_sha256 != first.plan_sha256
    rule["measurement"]["panel_ids"] = ["missing"]
    with pytest.raises(ValidationError, match="GARMENT_FIT_PANEL_UNKNOWN"):
        GarmentSpecV1.model_validate(spec)
    rule["measurement"]["panel_ids"] = ["front"]
    rule["sample_max"] = 1.0
    with pytest.raises(ValidationError, match="FIT_SAMPLE_THRESHOLDS_FORBIDDEN"):
        GarmentSpecV1.model_validate(spec)
    del rule["sample_max"]
    rule["measurement"]["coordinate_mm"] = 4.0
    with pytest.raises(ValidationError, match="FIT_EXTENT_SECTION_ARGUMENTS_FORBIDDEN"):
        GarmentSpecV1.model_validate(spec)
