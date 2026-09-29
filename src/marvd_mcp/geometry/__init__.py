"""Pure geometry validation and explicit native observation contracts."""

from .binding import (
    EdgeBinding,
    NativeEdgeObservation,
    NativePathObservation,
    NativePatternObservation,
    PatternBinding,
    bind_native_edges,
    next_topology_epoch,
    require_current,
)
from .model import Contour, GeometryError, GeometryTolerance, Point, Segment, contour_from_points
from .outline import flatten, validate_outline, validate_path

__all__ = [
    "Contour",
    "GeometryError",
    "GeometryTolerance",
    "Point",
    "Segment",
    "contour_from_points",
    "flatten",
    "validate_outline",
    "validate_path",
    "EdgeBinding",
    "PatternBinding",
    "NativeEdgeObservation",
    "NativePathObservation",
    "NativePatternObservation",
    "bind_native_edges",
    "next_topology_epoch",
    "require_current",
]
