"""Strict tool JSON -> design objects. No native handles or observation claims accepted."""

from __future__ import annotations

from ..adapters.pattern import InternalShape, PatternSpec
from ..adapters.sewing import LengthPolicy
from ..shared.codec import canonical_bytes
from .model import Contour, GeometryError, GeometryTolerance, Point, Segment, contour_from_points
from .outline import validate_outline, validate_path

_DEFAULT_TOLERANCE = GeometryTolerance()


def _object(value, required, optional=()):
    if (
        type(value) is not dict
        or not set(required) <= set(value)
        or set(value) - set(required) - set(optional)
    ):
        raise GeometryError("RECIPE_PAYLOAD_FIELDS_INVALID")
    return value


def _text(value):
    if type(value) is not str or not value.strip() or len(value) > 256:
        raise GeometryError("RECIPE_PAYLOAD_TEXT_INVALID")
    return value


def _array(value, limit, minimum=0):
    if type(value) is not list or not minimum <= len(value) <= limit:
        raise GeometryError("RECIPE_PAYLOAD_ARRAY_LIMIT")
    return value


def _point(value):
    _array(value, 2, 2)
    return Point(value[0], value[1])


def _contour(value, *, outline, tolerance):
    _object(value, {"unit", "closed"}, {"points", "segments"})
    _text(value["unit"])
    if type(value["closed"]) is not bool or ("points" in value) == ("segments" in value):
        raise GeometryError("RECIPE_CONTOUR_REPRESENTATION_INVALID")
    if "points" in value:
        points = [_point(item) for item in _array(value["points"], tolerance.max_segments, 2)]
        contour = contour_from_points(points, unit=value["unit"], closed=value["closed"])
    else:
        edges = []
        for item in _array(value["segments"], tolerance.max_segments, 1):
            _object(item, {"id", "start", "end"}, {"controls"})
            controls = tuple(_point(point) for point in _array(item.get("controls", []), 2))
            edges.append(
                Segment(_text(item["id"]), _point(item["start"]), _point(item["end"]), controls)
            )
        contour = Contour(tuple(edges), value["unit"], value["closed"])
    (validate_outline if outline else validate_path)(contour, tolerance=tolerance)
    return contour


def recipe_from_payload(value: dict, *, tolerance: GeometryTolerance = _DEFAULT_TOLERANCE):
    """Version 1 wire design; all IDs are semantic IDs, never native indices.

    See geometry/INTEGRATION.md for the exact tool payload. Native unit, parser,
    return contracts, approval and instance identity are trusted host configuration.
    """
    from ..workflows.recipes import EdgeTarget, Recipe, RecipeSeam

    canonical_bytes(value)  # Shared finite/type/depth/size limits; never coerce objects.
    _object(value, {"schema_version", "id", "patterns"}, {"seams"})
    if type(value["schema_version"]) is not int or value["schema_version"] != 1:
        raise GeometryError("RECIPE_SCHEMA_VERSION_UNSUPPORTED")
    patterns = []
    for item in _array(value["patterns"], 128, 1):
        _object(item, {"id", "name", "outline"}, {"internal_shapes"})
        internals = []
        for shape in _array(item.get("internal_shapes", []), 64):
            _object(shape, {"id", "contour"})
            internals.append(
                InternalShape(
                    _text(shape["id"]),
                    _contour(shape["contour"], outline=False, tolerance=tolerance),
                )
            )
        patterns.append(
            PatternSpec(
                _text(item["id"]),
                _text(item["name"]),
                _contour(item["outline"], outline=True, tolerance=tolerance),
                tuple(internals),
            )
        )
    seams = []
    for item in _array(value.get("seams", []), 1024):
        _object(item, {"id", "first", "second", "policy"})
        targets = []
        for endpoint in (item["first"], item["second"]):
            _object(
                endpoint,
                {"pattern_id", "edge_id", "reverse"},
                {"shape_id", "normalized_arc_interval"},
            )
            if type(endpoint["reverse"]) is not bool:
                raise GeometryError("SEWING_DIRECTION_REQUIRED")
            targets.append(
                EdgeTarget(
                    _text(endpoint["pattern_id"]),
                    _text(endpoint["edge_id"]),
                    _text(endpoint.get("shape_id", "outline")),
                    endpoint["reverse"],
                    tuple(endpoint.get("normalized_arc_interval", [0.0, 1.0])),
                )
            )
        policy = _object(item["policy"], {"intent", "max_mismatch_ratio", "duplicate_policy"})
        _text(policy["intent"])
        _text(policy["duplicate_policy"])
        seams.append(RecipeSeam(_text(item["id"]), targets[0], targets[1], LengthPolicy(**policy)))
    return Recipe(_text(value["id"]), tuple(patterns), tuple(seams))
