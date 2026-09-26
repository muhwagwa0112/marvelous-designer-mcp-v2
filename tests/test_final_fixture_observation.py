"""F04 offline counterexamples; these do not count as the FC native executions."""

import pytest

from marvd_mcp.workflows.fixture_observation import dimensions_from_geometry, dimensions_match


def observation(width, height):
    points = [[0, 0], [width, 0], [width, height], [0, height]]
    return {
        "geometry": {
            "outline_complete": True,
            "outline": {
                "area_mm2": width * height,
                "edges": [
                    {"start_mm": p, "end_mm": points[(i + 1) % 4]} for i, p in enumerate(points)
                ],
            },
        },
        "unit_binding": {"unit": "mm", "meters_per_native_unit": 0.001},
        "native_receipts": [{"origin": "scripted"}],
    }


def test_same_area_different_dimensions_is_refused():
    expected = {"width_mm": 100, "height_mm": 150}
    wrong = dimensions_from_geometry(observation(75, 200))
    assert wrong["area_mm2"] == 15000
    assert not dimensions_match(wrong, expected)
    assert dimensions_match(dimensions_from_geometry(observation(100, 150)), expected)


@pytest.mark.parametrize("number", [float("nan"), float("inf"), True])
def test_invalid_coordinates_are_refused(number):
    with pytest.raises(ValueError, match="NONFINITE"):
        dimensions_from_geometry(observation(number, 150))


def test_unqualified_units_do_not_become_mm():
    record = observation(100, 150)
    record["unit_binding"]["unit"] = "cm"
    with pytest.raises(ValueError, match="UNIT_UNQUALIFIED"):
        dimensions_from_geometry(record)
