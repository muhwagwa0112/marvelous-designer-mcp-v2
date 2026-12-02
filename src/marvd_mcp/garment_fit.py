"""Explicit canonical-mm surface dimensions; no aesthetic or avatar defaults."""

from __future__ import annotations

import math


def validate_measurement(value):
    if type(value) is not dict or set(value) - {
        "kind",
        "panel_ids",
        "axis",
        "coordinate_mm",
        "contour_index",
    }:
        raise ValueError("FIT_MEASUREMENT_SCHEMA_INVALID")
    panels = value.get("panel_ids")
    if (
        type(panels) is not list
        or not 1 <= len(panels) <= 128
        or any(type(panel) is not str or not panel for panel in panels)
        or len(set(panels)) != len(panels)
        or type(value.get("axis")) is not int
        or value["axis"] not in (0, 1, 2)
    ):
        raise ValueError("FIT_EXPLICIT_PANEL_AXIS_REQUIRED")
    if value.get("kind") == "extent":
        if value.get("coordinate_mm") is not None or value.get("contour_index") is not None:
            raise ValueError("FIT_EXTENT_SECTION_ARGUMENTS_FORBIDDEN")
    elif value.get("kind") == "section_circumference":
        coordinate, selector = value.get("coordinate_mm"), value.get("contour_index")
        if (
            type(coordinate) not in (int, float)
            or not math.isfinite(coordinate)
            or (selector is not None and (type(selector) is not int or selector < 0))
        ):
            raise ValueError("FIT_SECTION_PLANE_OR_SELECTOR_INVALID")
    else:
        raise ValueError("FIT_MEASUREMENT_METHOD_UNAVAILABLE")
    return value


def measure_surface_dimension(observation, request, *, region=None):
    """Use actual referenced triangles, retaining all contour components.

    The caller's admitted observation supplies canonical mm coordinates. Panel
    boundaries are not joined to repair an open section, and no convex hull or
    nearest component selection substitutes for an explicitly selected contour.
    """
    from .garment_quality import _region_faces, _vector, section_contours

    result = {
        "value": None,
        "unit": "mm",
        "sample_count": 0,
        "coverage": 0,
        "reason_code": None,
        "method": "unavailable",
        "region": region,
    }
    try:
        validate_measurement(request)
        coordinates = observation.get("coordinate_provenance") or {}
        if type(coordinates) is not dict:
            raise ValueError("FIT_CANONICAL_PHYSICAL_COORDINATES_UNQUALIFIED")
        source = coordinates.get("source_coordinate_provenance") or {}
        if (
            type(source) is not dict
            or coordinates.get("units") != "mm"
            or coordinates.get("basis") != "right_handed_x_right_y_forward_z_up"
            or coordinates.get("axis_transform") != [[1, 0, 0], [0, 1, 0], [0, 0, 1]]
            or coordinates.get("method") != "qualified_export_transform_already_applied"
            or source.get("physical_units_verified") is not True
            or source.get("axis_basis_verified") is not True
            or not source.get("validation_receipts")
        ):
            raise ValueError("FIT_CANONICAL_PHYSICAL_COORDINATES_UNQUALIFIED")
        panels = observation.get("garments")
        if type(panels) is not dict or not set(request["panel_ids"]) <= set(panels):
            raise ValueError("FIT_EXPECTED_PANEL_MISSING")
        selected = _region_faces(observation, region) if region is not None else None
        if selected is not None and not set(selected) <= set(request["panel_ids"]):
            raise ValueError("FIT_REGION_OUTSIDE_REQUESTED_PANELS")
        vertices, faces, source_faces = [], [], []
        for panel in request["panel_ids"]:
            mesh = panels[panel]
            if (
                type(mesh) is not dict
                or type(mesh.get("vertices")) is not list
                or type(mesh.get("faces")) is not list
                or not mesh["faces"]
            ):
                raise ValueError("FIT_TRIANGLE_MESH_REQUIRED")
            indices = (
                sorted(selected.get(panel, ()))
                if selected is not None
                else range(len(mesh["faces"]))
            )
            if len(faces) + len(indices) > 250000:
                raise ValueError("FIT_GEOMETRY_BUDGET_EXCEEDED")
            remap = {}
            for index in indices:
                face = mesh["faces"][index]
                if (
                    type(face) not in (list, tuple)
                    or len(face) != 3
                    or any(type(v) is not int or not 0 <= v < len(mesh["vertices"]) for v in face)
                    or len(set(face)) != 3
                ):
                    raise ValueError("FIT_TRIANGLE_INDEX_INVALID")
                current = []
                for source in face:
                    if source not in remap:
                        if len(vertices) >= 250000:
                            raise ValueError("FIT_GEOMETRY_BUDGET_EXCEEDED")
                        remap[source] = len(vertices)
                        vertices.append(_vector(mesh["vertices"][source], 3))
                    current.append(remap[source])
                a, b, c = [vertices[v] for v in current]
                u, v = [b[k] - a[k] for k in range(3)], [c[k] - a[k] for k in range(3)]
                area2 = math.hypot(
                    *(
                        u[(k + 1) % 3] * v[(k + 2) % 3] - u[(k + 2) % 3] * v[(k + 1) % 3]
                        for k in range(3)
                    )
                )
                if not math.isfinite(area2) or area2 <= 1e-12:
                    raise ValueError("FIT_DEGENERATE_TRIANGLE")
                faces.append(current)
                source_faces.append({"panel_id": panel, "face_index": index})
        if not faces:
            raise ValueError("FIT_MEASUREMENT_SURFACE_EMPTY")
        axis = request["axis"]
        if request["kind"] == "extent":
            low, high = min(v[axis] for v in vertices), max(v[axis] for v in vertices)
            value = high - low
            result.update(method="explicit_surface_axis_extent", bounds_mm=[low, high])
        else:
            contours = section_contours(
                vertices, faces, axis=axis, coordinate_mm=request["coordinate_mm"]
            )
            selector = request.get("contour_index")
            if selector is None and len(contours) != 1:
                raise ValueError("SECTION_COMPONENT_SELECTOR_REQUIRED")
            selector = 0 if selector is None else selector
            if selector >= len(contours):
                raise ValueError("SECTION_COMPONENT_SELECTOR_INVALID")
            value = contours[selector]["circumference_mm"]
            result.update(
                method="explicit_surface_closed_triangle_section",
                contours=contours,
                selected_contour=selector,
                plane={"axis": axis, "coordinate_mm": request["coordinate_mm"]},
            )
        if not math.isfinite(value):
            raise ValueError("FIT_DERIVED_NUMBER_INVALID")
        result.update(value=value, sample_count=len(faces), coverage=1, source_faces=source_faces)
    except (ValueError, TypeError, KeyError, IndexError, ArithmeticError, AttributeError) as error:
        result.update(value=None, sample_count=0, coverage=0, reason_code=str(error))
    return result
