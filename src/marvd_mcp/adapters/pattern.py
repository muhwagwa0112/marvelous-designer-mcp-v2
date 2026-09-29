"""Compile geometry to documented point-call payloads; native mapping is separate."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from ..geometry.model import (
    Contour,
    GeometryError,
    GeometryTolerance,
    Point,  # noqa: F401 - re-exported
    Segment,
    finite,
    unit_scale,
)
from ..geometry.outline import flatten, validate_outline, validate_path
from ..shared.codec import NativeCodec

_DEFAULT_TOLERANCE = GeometryTolerance()


@dataclass(frozen=True)
class InternalShape:
    id: str
    contour: Contour


@dataclass(frozen=True)
class PatternSpec:
    id: str
    name: str
    outline: Contour
    internal_shapes: tuple[InternalShape, ...] = ()

    def __post_init__(self):
        if (
            not isinstance(self.id, str)
            or not self.id
            or not isinstance(self.name, str)
            or not self.name
            or type(self.internal_shapes) is not tuple
        ):
            raise GeometryError("PATTERN_ID_AND_NAME_REQUIRED")
        ids = [shape.id for shape in self.internal_shapes]
        if "outline" in ids or len(set(ids)) != len(ids) or any(not item for item in ids):
            raise GeometryError("SHAPE_IDS_INVALID")


@dataclass(frozen=True)
class CompiledPath:
    id: str
    source: Contour
    execution: Contour
    semantic_edges: tuple[str, ...]  # one logical ID per execution segment
    points: tuple[tuple[float, float, int], ...]
    approximation_tolerance_mm: float | None
    validation_tolerance_mm: float


@dataclass(frozen=True)
class CompiledPattern:
    id: str
    name: str
    paths: tuple[CompiledPath, ...]
    native_unit: str

    def creation_operation(self) -> dict:
        return api_operation("CreatePatternWithPoints", [point_payload(self.paths[0])])

    def internal_operation(self, shape_id: str, pattern_index: int) -> dict:
        valid_index(pattern_index)
        matches = [path for path in self.paths[1:] if path.id == shape_id]
        if len(matches) != 1:
            raise GeometryError("INTERNAL_SHAPE_UNKNOWN")
        shape = matches[0]
        return api_operation(
            "CreateInternalShapeWithPoints",
            [pattern_index, point_payload(shape), shape.execution.closed],
        )


def valid_index(value: int) -> int:
    if type(value) is not int or value < 0:
        raise GeometryError("INVALID_NATIVE_INDEX")
    return value


def api_operation(function: str, args: list) -> dict:
    return {
        "kind": "api",
        "capability_id": "api.pattern_api." + function,
        "module": "pattern_api",
        "function": function,
        "workflow": None,
        "args": args,
        "kwargs": {},
    }


def point_payload(path: CompiledPath) -> list:
    # Public codec tags tuples, preserving the documented list[tuple[float,float,int]].
    return NativeCodec().encode(list(path.points))


def compile_pattern(
    spec: PatternSpec,
    *,
    native_unit: str,
    tolerance: GeometryTolerance = _DEFAULT_TOLERANCE,
    approximation_tolerance_mm: float | None = None,
    curve_codec: Callable[[Contour, str], list[tuple[float, float, int]]] | None = None,
) -> CompiledPattern:
    """native_unit comes from a reviewed runtime binding, never a global preference.

    curve_codec is a trusted version-specific control-point adapter. No built-in
    Bezier->MD VertexType=3 encoding is fabricated from incomplete documentation.
    """
    scale = unit_scale(native_unit)
    if approximation_tolerance_mm is not None and finite(approximation_tolerance_mm) <= 0:
        raise GeometryError("CURVE_TOLERANCE_REQUIRED")
    compiled = []
    for shape_id, contour in [("outline", spec.outline)] + [
        (s.id, s.contour) for s in spec.internal_shapes
    ]:
        checked = (validate_outline if shape_id == "outline" else validate_path)(
            contour, tolerance=tolerance
        )
        original = checked.contour
        curves = any(edge.controls for edge in original.segments)
        execution = original
        semantic_edges = tuple(edge.id for edge in original.segments)
        approximation = None
        if curves and curve_codec is not None:
            payload = curve_codec(original, native_unit)
            if (
                not isinstance(payload, list)
                or len(payload) < (3 if original.closed else 2)
                or len(payload) > tolerance.max_segments + 1
            ):
                raise GeometryError("CURVE_CODEC_INVALID")
            for point in payload:
                if (
                    type(point) is not tuple
                    or len(point) != 3
                    or type(point[2]) is not int
                    or point[2] not in {0, 2, 3}
                ):
                    raise GeometryError("CURVE_CODEC_INVALID")
                finite(point[0])
                finite(point[1])
        else:
            if curves:
                if approximation_tolerance_mm is None:
                    raise GeometryError("NATIVE_CURVE_CODEC_OR_EXPLICIT_APPROXIMATION_REQUIRED")
                pieces, semantic = [], []
                for edge in original.segments:
                    sampled = flatten(
                        edge, approximation_tolerance_mm, max_segments=tolerance.max_segments
                    )
                    for i, (a, b) in enumerate(zip(sampled, sampled[1:], strict=False)):
                        pieces.append(Segment(f"{edge.id}#piece-{i}", a, b))
                        semantic.append(edge.id)
                execution = Contour(tuple(pieces), "mm", original.closed)
                (validate_outline if shape_id == "outline" else validate_path)(
                    execution, tolerance=tolerance
                )
                semantic_edges = tuple(semantic)
                approximation = approximation_tolerance_mm
            points = [edge.start for edge in execution.segments]
            if not execution.closed:
                points.append(execution.segments[-1].end)
            payload = [(point.x / scale, point.y / scale, 0) for point in points]
        compiled.append(
            CompiledPath(
                shape_id,
                original,
                execution,
                semantic_edges,
                tuple(payload),
                approximation,
                tolerance.curve_validation_mm,
            )
        )
    return CompiledPattern(spec.id, spec.name, tuple(compiled), native_unit)
