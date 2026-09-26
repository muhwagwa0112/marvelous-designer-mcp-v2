"""Native fixture dimensions and separately scoped reopen comparisons."""

from __future__ import annotations

import math
from typing import Any


def dimensions_from_geometry(observation: dict[str, Any]) -> dict[str, Any]:
    geometry = observation["geometry"]
    if geometry.get("outline_complete") is not True:
        raise ValueError("FIXTURE_OUTLINE_INCOMPLETE")
    unit = observation["unit_binding"]
    if unit.get("unit") != "mm" or unit.get("meters_per_native_unit") != 0.001:
        raise ValueError("FIXTURE_GEOMETRY_UNIT_UNQUALIFIED")
    edges = geometry["outline"]["edges"]
    points = [point for edge in edges for point in (edge["start_mm"], edge["end_mm"])]
    if not points or any(
        len(p) != 2 or any(type(v) not in (int, float) or not math.isfinite(v) for v in p)
        for p in points
    ):
        raise ValueError("FIXTURE_GEOMETRY_NONFINITE")
    return {
        "width_mm": max(p[0] for p in points) - min(p[0] for p in points),
        "height_mm": max(p[1] for p in points) - min(p[1] for p in points),
        "vertices_mm": points,
        "area_mm2": geometry["outline"]["area_mm2"],
        "unit_binding": unit,
        "native_receipts": observation["native_receipts"],
    }


def dimensions_match(measured: dict[str, Any], declared: dict[str, Any]) -> bool:
    return all(
        type(measured.get(axis)) in (int, float)
        and math.isfinite(measured[axis])
        and abs(measured[axis] - declared[axis]) <= 0.1
        for axis in ("width_mm", "height_mm")
    )
