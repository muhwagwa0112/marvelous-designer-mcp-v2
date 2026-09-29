"""Typed host observation boundary. This module never parses native topology JSON."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .model import GeometryError, Point, finite
from .outline import distance, flatten, point_line_distance, signed_area


@dataclass(frozen=True)
class NativeEdgeObservation:
    segment_index: int
    points_mm: tuple[Point, ...]  # host-observed curve samples in native forward direction
    length_mm: float
    sample_error_mm: float = 0.0

    def __post_init__(self):
        if type(self.segment_index) is not int or self.segment_index < 0:
            raise GeometryError("INVALID_NATIVE_EDGE_INDEX")
        if (
            type(self.points_mm) is not tuple
            or len(self.points_mm) < 2
            or not all(isinstance(p, Point) for p in self.points_mm)
        ):
            raise GeometryError("EDGE_GEOMETRY_UNOBSERVED")
        if finite(self.length_mm) <= 0 or finite(self.sample_error_mm) < 0:
            raise GeometryError("EDGE_LENGTH_UNOBSERVED")


@dataclass(frozen=True)
class NativePathObservation:
    child_index: int | None  # None is outer boundary; zero is a valid inner child
    closed: bool
    winding: str | None
    edges: tuple[NativeEdgeObservation, ...]

    def __post_init__(self):
        if self.child_index is not None and (
            type(self.child_index) is not int or self.child_index < 0
        ):
            raise GeometryError("INVALID_NATIVE_CHILD_INDEX")
        if type(self.closed) is not bool or self.winding not in {"cw", "ccw", None}:
            raise GeometryError("WINDING_UNOBSERVED")
        if self.closed and self.winding is None:
            raise GeometryError("WINDING_UNOBSERVED")
        if (
            type(self.edges) is not tuple
            or not self.edges
            or len({e.segment_index for e in self.edges}) != len(self.edges)
        ):
            raise GeometryError("NATIVE_EDGE_INVENTORY_INVALID")


@dataclass(frozen=True)
class NativePatternObservation:
    source: object  # exact injected session object, never a wire flag
    observation_id: str
    instance_key: str
    document_id: str
    topology_epoch: int
    pattern_index: int
    name: str
    paths: tuple[NativePathObservation, ...]
    complete: bool


@dataclass(frozen=True)
class EdgeBinding:
    shape_id: str
    edge_id: str
    child_index: int | None
    segment_index: int
    native_forward: bool  # design start->end follows native forward
    length_mm: float


@dataclass(frozen=True)
class PatternBinding:
    ref: str
    instance_key: str
    document_id: str
    topology_epoch: int
    pattern_index: int
    name: str
    edges: tuple[EdgeBinding, ...]
    observation_id: str

    def edge(self, shape_id: str, edge_id: str) -> EdgeBinding:
        matches = [
            edge for edge in self.edges if edge.shape_id == shape_id and edge.edge_id == edge_id
        ]
        if not matches:
            raise GeometryError("EDGE_UNRESOLVED")
        if len(matches) != 1:
            raise GeometryError("EDGE_SPANS_MULTIPLE_NATIVE_SEGMENTS")
        return matches[0]


def _deviation(points: tuple[Point, ...], polyline: tuple[Point, ...]) -> float:
    return max(
        min(point_line_distance(point, a, b) for a, b in zip(polyline, polyline[1:], strict=False))
        for point in points
    )


def _match(edge, native: NativeEdgeObservation, tolerance_mm: float):
    samples = flatten(edge, min(tolerance_mm / 4, 0.01))
    if native.sample_error_mm > tolerance_mm / 4:
        return None
    available = tolerance_mm - native.sample_error_mm
    forward = (
        distance(edge.start, native.points_mm[0]) <= available
        and distance(edge.end, native.points_mm[-1]) <= available
    )
    reverse = (
        distance(edge.start, native.points_mm[-1]) <= available
        and distance(edge.end, native.points_mm[0]) <= available
    )
    if forward == reverse:
        return None
    if (
        max(_deviation(samples, native.points_mm), _deviation(native.points_mm, samples))
        > available
    ):
        return None
    # Reject grossly incomplete/incorrect curve length observations as well as endpoints.
    length = sum(distance(a, b) for a, b in zip(samples, samples[1:], strict=False))
    if abs(length - native.length_mm) > tolerance_mm * max(1, len(samples) - 1):
        return None
    return forward


def bind_native_edges(
    compiled: Any,
    observed: NativePatternObservation,
    *,
    session: object,
    reference_id: str,
    instance_key: str,
    document_id: str,
    topology_epoch: int,
    tolerance_mm: float,
) -> PatternBinding:
    if finite(tolerance_mm) <= 0:
        raise GeometryError("MAPPING_TOLERANCE_REQUIRED")
    if (
        not isinstance(observed, NativePatternObservation)
        or observed.source is not session
        or observed.complete is not True
        or not observed.observation_id
    ):
        raise GeometryError("NATIVE_EDGE_MAP_UNOBSERVED")
    if (observed.instance_key, observed.document_id, observed.topology_epoch) != (
        instance_key,
        document_id,
        topology_epoch,
    ):
        raise GeometryError("TOPOLOGY_IDENTITY_STALE")
    if (
        type(observed.pattern_index) is not int
        or observed.pattern_index < 0
        or observed.name != compiled.name
    ):
        raise GeometryError("CREATED_PATTERN_READBACK_MISMATCH")
    if type(observed.paths) is not tuple or len(observed.paths) != len(compiled.paths):
        raise GeometryError("NATIVE_PATH_INVENTORY_MISMATCH")
    child_indices = [path.child_index for path in observed.paths]
    if len(set(child_indices)) != len(child_indices):
        raise GeometryError("NATIVE_CHILD_AMBIGUOUS")
    bound, used_children = [], set()
    for expected in compiled.paths:
        candidates = []
        for path in observed.paths:
            if (path.child_index is None) != (
                expected.id == "outline"
            ) or path.child_index in used_children:
                continue
            if path.closed != expected.execution.closed or len(path.edges) != len(
                expected.execution.segments
            ):
                continue
            matches, used = [], set()
            for edge, logical_id in zip(
                expected.execution.segments, expected.semantic_edges, strict=False
            ):
                possible = [
                    (native, forward)
                    for native in path.edges
                    if (forward := _match(edge, native, tolerance_mm)) is not None
                ]
                if len(possible) != 1 or possible[0][0].segment_index in used:
                    break
                native, forward = possible[0]
                used.add(native.segment_index)
                matches.append(
                    EdgeBinding(
                        expected.id,
                        logical_id,
                        path.child_index,
                        native.segment_index,
                        forward,
                        native.length_mm,
                    )
                )
            else:
                if path.closed:
                    winding = "ccw" if signed_area(expected.execution) > 0 else "cw"
                    # Native path traversal must have one consistent orientation.
                    if len({match.native_forward for match in matches}) != 1:
                        continue
                    expected_winding = (
                        winding
                        if matches[0].native_forward
                        else ("cw" if winding == "ccw" else "ccw")
                    )
                    if path.winding != expected_winding:
                        continue
                candidates.append((path.child_index, matches))
        if len(candidates) != 1:
            raise GeometryError("NATIVE_EDGE_MAP_AMBIGUOUS_OR_UNRESOLVED")
        child, matches = candidates[0]
        used_children.add(child)
        bound.extend(matches)
    return PatternBinding(
        reference_id,
        instance_key,
        document_id,
        topology_epoch,
        observed.pattern_index,
        observed.name,
        tuple(bound),
        observed.observation_id,
    )


def require_current(
    binding: PatternBinding, *, instance_key: str, document_id: str, topology_epoch: int
) -> None:
    if (binding.instance_key, binding.document_id, binding.topology_epoch) != (
        instance_key,
        document_id,
        topology_epoch,
    ):
        raise GeometryError("TOPOLOGY_STALE_REBIND_REQUIRED")


def next_topology_epoch(epoch: int) -> int:
    """Creation/clone/mirror/move/split/delete invalidates all old bindings and seams."""
    if type(epoch) is not int or epoch < 0:
        raise GeometryError("INVALID_TOPOLOGY_EPOCH")
    return epoch + 1
