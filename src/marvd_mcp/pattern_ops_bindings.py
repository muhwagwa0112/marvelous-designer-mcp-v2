"""Verified MD 2026.1.263.59265 2D pattern authoring, editing & topology bindings (WP-3).

Every signature below is pinned verbatim against the observed MD 2026.1.263.59265
runtime manifest (including the native SDK spelling
``DistribueInternalLinesbetweenSegments``). Topology-mutating calls carry
``invalidates_topology=True`` so callers re-read pattern indices safely.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from .contracts import runtime_fingerprint
from .sdk_binding_builder import BindingSpec, build_verified_bindings
from .shared.codec import digest

_OVERLOAD_PREFIX = re.compile(r"^\d+\.\s*")

CLO_API_POINT_FIELDS: dict[str, str] = {
    "x": "float",
    "y": "float",
}

CLO_API_LINE_FIELDS: dict[str, str] = {
    "lineNumber": "int",
    "start": "CloApiPoint",
    "end": "CloApiPoint",
}

CLO_API_INTERSECTION_POINT_FIELDS: dict[str, str] = {
    "coordinate": "CloApiPoint",
    "lineANumber": "int",
    "lineBNumber": "int",
}

CLO_API_INTERNAL_SHAPE_FIELDS: dict[str, str] = {
    "name": "str",
    "lines": "list[CloApiLine]",
    "intersections": "list[CloApiIntersectionPoint]",
}

INTERNAL_SHAPE_OPTION_FIELDS: dict[str, dict[str, str]] = {
    "CloApiPoint": CLO_API_POINT_FIELDS,
    "CloApiLine": CLO_API_LINE_FIELDS,
    "CloApiIntersectionPoint": CLO_API_INTERSECTION_POINT_FIELDS,
    "CloApiInternalShape": CLO_API_INTERNAL_SHAPE_FIELDS,
}

TOPOLOGY_INVALIDATING_FUNCTIONS: frozenset[str] = frozenset(
    {
        "CreatePatternWithPoints",
        "DeletePatternPiece",
        "CopyPatternPieceMove",
        "CopyPatternPiecePos",
        "SymmetryPatternPiece",
        "SymmetryPatternPieceWithPatternName",
        "UnfoldPatternPiece",
        "UnfoldPatternPieceWithPatternName",
        "CutPatternAlongInternalShapes",
        "MergeSewnPatterns",
        "InstancePatternPiece",
        "InstancePatternPieceWithPatternName",
        "LayerClonePatternPieceMove",
        "LayerClonePatternPiecePos",
        "DeleteLine",
        "DeletePoint",
    }
)


def _idx(argument: str = "arg0") -> dict[str, Any]:
    return {"argument": argument, "minimum": 0, "maximum": 16383}


PATTERN_OPS_SPECS: tuple[BindingSpec, ...] = (
    # --- Pattern Creation & Curved Geometry (pattern_api) ---
    BindingSpec(
        module="pattern_api",
        function="CreatePatternWithPoints",
        signature="CreatePatternWithPoints(arg0: List[Tuple[float, float, int]]) -> int",
        effects=("scene_write",),
        return_rule="NonNegativeIndex",
        required_postconditions=("pattern_count_delta",),
        postcondition_adapter="pattern_count_delta",
        validators=({"argument": "arg0", "nonempty": True},),
        invalidates_topology=True,
        scope="Create a 2D pattern piece from straight/curve/Bezier point triples.",
    ),
    BindingSpec(
        module="pattern_api",
        function="CreateInternalShapeWithPoints",
        signature=(
            "CreateInternalShapeWithPoints(arg0: int, "
            "arg1: List[Tuple[float, float, int]], arg2: bool) -> int"
        ),
        effects=("scene_write",),
        return_rule="NonNegativeIndex",
        required_postconditions=("pattern_geometry_readback",),
        postcondition_adapter="pattern_geometry_readback",
        validators=(_idx("arg0"), {"argument": "arg1", "nonempty": True}),
        scope="Create an open or closed internal line/polygon on a pattern piece.",
    ),
    # --- Pattern Lifecycle, Clone, Mirror, Unfold, Cut & Merge (pattern_api) ---
    BindingSpec(
        module="pattern_api",
        function="DeletePatternPiece",
        signature="DeletePatternPiece(arg0: int) -> None",
        effects=("scene_write", "destructive"),
        return_rule="VoidReadback",
        preconditions=("checkpoint_valid",),
        required_postconditions=("pattern_count_delta",),
        postcondition_adapter="pattern_count_delta",
        validators=(_idx("arg0"),),
        invalidates_topology=True,
        scope="Delete a pattern piece by index; shifts all higher indices down by 1.",
    ),
    BindingSpec(
        module="pattern_api",
        function="CopyPatternPieceMove",
        signature="CopyPatternPieceMove(arg0: int, arg1: float, arg2: float) -> int",
        effects=("scene_write",),
        return_rule="NonNegativeIndex",
        required_postconditions=("pattern_count_delta",),
        postcondition_adapter="pattern_count_delta",
        validators=(_idx("arg0"),),
        invalidates_topology=True,
        scope="Duplicate a pattern piece translated by (dx, dy) mm.",
    ),
    BindingSpec(
        module="pattern_api",
        function="CopyPatternPiecePos",
        signature="CopyPatternPiecePos(arg0: int, arg1: float, arg2: float) -> int",
        effects=("scene_write",),
        return_rule="NonNegativeIndex",
        required_postconditions=("pattern_count_delta",),
        postcondition_adapter="pattern_count_delta",
        validators=(_idx("arg0"),),
        invalidates_topology=True,
        scope="Duplicate a pattern piece placed at absolute 2D position (x, y) mm.",
    ),
    BindingSpec(
        module="pattern_api",
        function="FlipPatternPiece",
        signature="FlipPatternPiece(arg0: int, arg1: bool, arg2: bool) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=("pattern_geometry_readback",),
        postcondition_adapter="pattern_geometry_readback",
        validators=(_idx("arg0"),),
        scope="Flip a pattern piece horizontally or vertically in 2D.",
    ),
    BindingSpec(
        module="pattern_api",
        function="FlipPatternNormal",
        signature="FlipPatternNormal(arg0: List[int]) -> bool",
        effects=("scene_write",),
        return_rule="BooleanSuccess",
        required_postconditions=("pattern_property_matches",),
        postcondition_adapter="pattern_property_matches",
        validators=({"argument": "arg0", "nonempty": True},),
        scope="Flip 3D face normals for a non-empty list of pattern indices.",
    ),
    BindingSpec(
        module="pattern_api",
        function="SymmetryPatternPiece",
        signature="SymmetryPatternPiece(arg0: int, arg1: bool) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=("pattern_count_delta",),
        postcondition_adapter="pattern_count_delta",
        validators=(_idx("arg0"),),
        invalidates_topology=True,
        scope="Create a symmetric linked clone of a pattern piece by index.",
    ),
    BindingSpec(
        module="pattern_api",
        function="SymmetryPatternPieceWithPatternName",
        signature="SymmetryPatternPieceWithPatternName(arg0: str, arg1: bool) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=("pattern_count_delta",),
        postcondition_adapter="pattern_count_delta",
        validators=({"argument": "arg0", "nonempty": True},),
        invalidates_topology=True,
        scope="Create a symmetric linked clone of a pattern piece by name.",
    ),
    BindingSpec(
        module="pattern_api",
        function="UnfoldPatternPiece",
        signature="UnfoldPatternPiece(arg0: int, arg1: int, arg2: bool) -> bool",
        effects=("scene_write",),
        return_rule="BooleanSuccess",
        required_postconditions=("pattern_geometry_readback",),
        postcondition_adapter="pattern_geometry_readback",
        validators=(_idx("arg0"), _idx("arg1")),
        invalidates_topology=True,
        scope="Unfold a half-pattern piece along an outline fold edge index.",
    ),
    BindingSpec(
        module="pattern_api",
        function="UnfoldPatternPieceWithPatternName",
        signature="UnfoldPatternPieceWithPatternName(arg0: str, arg1: int, arg2: bool) -> bool",
        effects=("scene_write",),
        return_rule="BooleanSuccess",
        required_postconditions=("pattern_geometry_readback",),
        postcondition_adapter="pattern_geometry_readback",
        validators=({"argument": "arg0", "nonempty": True}, _idx("arg1")),
        invalidates_topology=True,
        scope="Unfold a half-pattern piece by name along an outline fold edge index.",
    ),
    BindingSpec(
        module="pattern_api",
        function="CutPatternAlongInternalShapes",
        signature="CutPatternAlongInternalShapes(arg0: int, arg1: int, arg2: bool) -> bool",
        effects=("scene_write",),
        return_rule="BooleanSuccess",
        required_postconditions=("pattern_count_delta",),
        postcondition_adapter="pattern_count_delta",
        validators=(_idx("arg0"), _idx("arg1")),
        invalidates_topology=True,
        scope="Split a pattern piece along an internal shape, optionally sewing cut edges.",
    ),
    BindingSpec(
        module="pattern_api",
        function="MergeSewnPatterns",
        signature="MergeSewnPatterns(arg0: int, arg1: int) -> bool",
        effects=("scene_write",),
        return_rule="BooleanSuccess",
        required_postconditions=("pattern_count_delta",),
        postcondition_adapter="pattern_count_delta",
        validators=(_idx("arg0"), _idx("arg1")),
        invalidates_topology=True,
        scope="Merge two sewn pattern pieces along their shared seamline.",
    ),
    BindingSpec(
        module="pattern_api",
        function="InstancePatternPiece",
        signature="InstancePatternPiece(arg0: int) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=("pattern_count_delta",),
        postcondition_adapter="pattern_count_delta",
        validators=(_idx("arg0"),),
        invalidates_topology=True,
        scope="Create an instance-linked clone of a pattern piece by index.",
    ),
    BindingSpec(
        module="pattern_api",
        function="InstancePatternPieceWithPatternName",
        signature="InstancePatternPieceWithPatternName(arg0: str) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=("pattern_count_delta",),
        postcondition_adapter="pattern_count_delta",
        validators=({"argument": "arg0", "nonempty": True},),
        invalidates_topology=True,
        scope="Create an instance-linked clone of a pattern piece by name.",
    ),
    BindingSpec(
        module="pattern_api",
        function="LayerClonePatternPieceMove",
        signature=(
            "LayerClonePatternPieceMove(arg0: int, arg1: float, arg2: float, arg3: bool) -> None"
        ),
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=("pattern_count_delta",),
        postcondition_adapter="pattern_count_delta",
        validators=(_idx("arg0"),),
        invalidates_topology=True,
        scope="Layer-clone a pattern piece over or under at relative 2D offset (dx, dy).",
    ),
    BindingSpec(
        module="pattern_api",
        function="LayerClonePatternPiecePos",
        signature=(
            "LayerClonePatternPiecePos(arg0: int, arg1: float, arg2: float, arg3: bool) -> None"
        ),
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=("pattern_count_delta",),
        postcondition_adapter="pattern_count_delta",
        validators=(_idx("arg0"),),
        invalidates_topology=True,
        scope="Layer-clone a pattern piece over or under at absolute 2D position (x, y).",
    ),
    # --- Internal Lines, Offsets, Point/Line Editing (pattern_api) ---
    BindingSpec(
        module="pattern_api",
        function="OffsetAsInternalLine",
        signature=(
            "OffsetAsInternalLine(arg0: int, arg1: int, arg2: int, arg3: float, "
            "arg4: bool, arg5: bool) -> None"
        ),
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=("pattern_geometry_readback",),
        postcondition_adapter="pattern_geometry_readback",
        validators=(
            _idx("arg0"),
            _idx("arg1"),
            {"argument": "arg2", "minimum": 1, "maximum": 256},
            {"argument": "arg3", "minimum": 0.01, "maximum": 10000.0},
        ),
        scope="Offset an outline edge inward/outward as one or more internal lines.",
    ),
    BindingSpec(
        module="pattern_api",
        function="DistribueInternalLinesbetweenSegments",
        signature=(
            "DistribueInternalLinesbetweenSegments(arg0: int, arg1: List[int], "
            "arg2: int, arg3: bool, arg4: bool, arg5: bool) -> None"
        ),
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=("pattern_geometry_readback",),
        postcondition_adapter="pattern_geometry_readback",
        validators=(
            _idx("arg0"),
            {"argument": "arg1", "nonempty": True},
            {"argument": "arg2", "minimum": 1, "maximum": 256},
        ),
        scope=(
            "Distribute internal lines evenly between two segments "
            "(exact MD 2026.1.263 SDK spelling without 't' in Distribue)."
        ),
    ),
    BindingSpec(
        module="pattern_api",
        function="DeleteLine",
        signature="DeleteLine(arg0: int, arg1: int) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=("pattern_geometry_readback",),
        postcondition_adapter="pattern_geometry_readback",
        validators=(_idx("arg0"), _idx("arg1")),
        invalidates_topology=True,
        scope="Delete a line segment from a pattern piece by pattern and line index.",
    ),
    BindingSpec(
        module="pattern_api",
        function="DeletePoint",
        signature="DeletePoint(arg0: int, arg1: int) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=("pattern_geometry_readback",),
        postcondition_adapter="pattern_geometry_readback",
        validators=(_idx("arg0"), _idx("arg1")),
        invalidates_topology=True,
        scope="Delete a vertex point from a pattern piece by pattern and point index.",
    ),
    BindingSpec(
        module="pattern_api",
        function="MovePatternPoint",
        signature="MovePatternPoint(arg0: int, arg1: int, arg2: float, arg3: float) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=("pattern_geometry_readback",),
        postcondition_adapter="pattern_geometry_readback",
        validators=(_idx("arg0"), _idx("arg1")),
        scope="Move an existing pattern vertex to (x, y) in native 2D coordinates.",
    ),
    # --- 2D Placement, Grainline, Classification, Selection & Geometry Readback ---
    BindingSpec(
        module="pattern_api",
        function="SetPatternPieceName",
        signature="SetPatternPieceName(arg0: int, arg1: str) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=("pattern_name_matches",),
        postcondition_adapter="pattern_name_matches",
        validators=(_idx("arg0"), {"argument": "arg1", "nonempty": True}),
        scope="Rename a pattern piece by index.",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetPatternPieceName",
        signature="GetPatternPieceName(arg0: int) -> str",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_idx("arg0"),),
        scope="Read pattern piece name by index.",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetPatternCount",
        signature="GetPatternCount() -> int",
        effects=("scene_read",),
        return_rule="GetterValue",
        scope="Read total number of pattern pieces in the active project.",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetPatternPiecePos",
        signature="GetPatternPiecePos(arg0: int) -> List[float]",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_idx("arg0"),),
        scope="Read pattern piece 2D world position [x, y].",
    ),
    BindingSpec(
        module="pattern_api",
        function="SetPatternPiecePos",
        signature="SetPatternPiecePos(arg0: int, arg1: float, arg2: float) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=("pattern_property_matches",),
        postcondition_adapter="pattern_property_matches",
        validators=(_idx("arg0"),),
        scope="Set pattern piece 2D world position to (x, y).",
    ),
    BindingSpec(
        module="pattern_api",
        function="SetPatternPieceMove",
        signature="SetPatternPieceMove(arg0: int, arg1: float, arg2: float) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=("pattern_property_matches",),
        postcondition_adapter="pattern_property_matches",
        validators=(_idx("arg0"),),
        scope="Translate pattern piece 2D position by relative offset (dx, dy).",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetPatternPieceGrainDirection",
        signature="GetPatternPieceGrainDirection(arg0: int) -> float",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_idx("arg0"),),
        scope="Read pattern piece grainline angle in degrees.",
    ),
    BindingSpec(
        module="pattern_api",
        function="SetPatternPieceGrainDirection",
        signature="SetPatternPieceGrainDirection(arg0: int, arg1: float) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=("pattern_property_matches",),
        postcondition_adapter="pattern_property_matches",
        validators=(_idx("arg0"), {"argument": "arg1", "minimum": -360.0, "maximum": 360.0}),
        scope="Set pattern piece grainline angle in degrees.",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetPatternPieceClassification",
        signature="GetPatternPieceClassification(arg0: int) -> str",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_idx("arg0"),),
        scope="Read pattern piece classification label.",
    ),
    BindingSpec(
        module="pattern_api",
        function="SetPatternPieceClassification",
        signature="SetPatternPieceClassification(arg0: int, arg1: str) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=("pattern_property_matches",),
        postcondition_adapter="pattern_property_matches",
        validators=(_idx("arg0"),),
        scope="Assign a classification label to a pattern piece.",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetPatternOutlinePoints",
        signature="GetPatternOutlinePoints(arg0: int) -> List[List[float]]",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_idx("arg0"),),
        scope="Read sampled 2D outline vertices for a pattern piece.",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetPatternInternalShapePoints",
        signature="GetPatternInternalShapePoints(arg0: int, arg1: int) -> List[List[float]]",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_idx("arg0"), _idx("arg1")),
        scope="Read sampled 2D vertices for a specific internal shape on a pattern piece.",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetBoundingBoxOfPattern",
        signature="GetBoundingBoxOfPattern(arg0: int) -> Dict[str, str]",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_idx("arg0"),),
        scope="Read 2D bounding box metadata dictionary for one pattern piece by index.",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetBoundingBoxOfPattern",
        signature="GetBoundingBoxOfPattern() -> List[Dict[str, str]]",
        effects=("scene_read",),
        return_rule="GetterValue",
        capability_suffix="all",
        scope="Read 2D bounding box metadata dictionaries for all pattern pieces.",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetBoundingBoxOfPatternW",
        signature="GetBoundingBoxOfPatternW(arg0: str) -> Dict[str, str]",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=({"argument": "arg0", "nonempty": True},),
        scope="Read 2D bounding box metadata dictionary for one pattern piece by name.",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetPatternPieceArea",
        signature="GetPatternPieceArea(arg0: int) -> float",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_idx("arg0"),),
        scope="Read pattern piece 2D surface area.",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetPatternIndexW",
        signature="GetPatternIndexW(arg0: str) -> int",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=({"argument": "arg0", "nonempty": True},),
        scope="Look up pattern piece index from Unicode pattern name.",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetLinkedPatternIndex",
        signature="GetLinkedPatternIndex(arg0: int) -> List[int]",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_idx("arg0"),),
        scope="Read indices of symmetric/instance-linked pattern pieces.",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetLinkedPatternLists",
        signature="GetLinkedPatternLists() -> str",
        effects=("scene_read",),
        return_rule="GetterValue",
        scope="Read JSON list of all symmetric/instance-linked pattern groups.",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetUnusedSinglePatterns",
        signature="GetUnusedSinglePatterns() -> str",
        effects=("scene_read",),
        return_rule="GetterValue",
        scope="Read JSON report of isolated/unsewn pattern pieces.",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetPatternComponents",
        signature="GetPatternComponents(arg0: int, arg1: List[str]) -> str",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_idx("arg0"),),
        scope="Read component metadata JSON (graphics, buttons, internal shapes) for a pattern.",
    ),
    BindingSpec(
        module="pattern_api",
        function="SelectPatternViaIndex",
        signature="SelectPatternViaIndex(arg0: int, arg1: bool) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=("pattern_property_matches",),
        postcondition_adapter="pattern_property_matches",
        validators=(_idx("arg0"),),
        scope="Select a pattern piece by index, optionally preserving prior selection.",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetSelectedPattern",
        signature="GetSelectedPattern() -> List[str]",
        effects=("scene_read",),
        return_rule="GetterValue",
        scope="Read list of currently selected pattern names.",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetSelectedPatternViaIndex",
        signature="GetSelectedPatternViaIndex(arg0: int) -> bool",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_idx("arg0"),),
        scope="Check whether a pattern piece at index is currently selected.",
    ),
    BindingSpec(
        module="pattern_api",
        function="SelectPatternViaName",
        signature="SelectPatternViaName(arg0: str, arg1: bool) -> None",
        effects=("scene_write",),
        return_rule="VoidReadback",
        required_postconditions=("pattern_property_matches",),
        postcondition_adapter="pattern_property_matches",
        validators=({"argument": "arg0", "nonempty": True},),
        scope="Select a pattern piece by name (arg1 keeps previous selection).",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetPatternInformationW",
        signature="GetPatternInformationW(arg0: int) -> str",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_idx("arg0"),),
        scope="Read full pattern piece metadata JSON string (Unicode).",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetPatternLineInfo",
        signature="GetPatternLineInfo(arg0: int) -> str",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_idx("arg0"),),
        scope="Read outline/internal line metadata JSON string for a pattern piece.",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetPatternSize",
        signature="GetPatternSize() -> int",
        effects=("scene_read",),
        return_rule="GetterValue",
        scope="Read total pattern piece count via GetPatternSize.",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetLineLength",
        signature="GetLineLength(arg0: int, arg1: int) -> float",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_idx("arg0"), _idx("arg1")),
        scope="Read exact curved/straight length of a pattern outline segment.",
    ),
    BindingSpec(
        module="pattern_api",
        function="GetLineLength",
        signature="GetLineLength(arg0: int, arg1: int, arg2: int) -> float",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_idx("arg0"), _idx("arg1"), _idx("arg2")),
        capability_suffix="internal",
        scope="Read exact curved/straight length of an internal-shape line segment.",
    ),
    # --- Geometric Utility (utility_api) ---
    BindingSpec(
        module="utility_api",
        function="GetInternalShapeInformation",
        signature="GetInternalShapeInformation(arg0: int) -> List[Marvelous::CloApiInternalShape]",
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=(_idx("arg0"),),
        option_fields=INTERNAL_SHAPE_OPTION_FIELDS,
        scope="Read structured CloApiInternalShape descriptors for a pattern piece.",
    ),
    BindingSpec(
        module="utility_api",
        function="GetIntersectionPoints",
        signature=(
            "GetIntersectionPoints(arg0: List[Marvelous::CloApiLine]) -> "
            "Marvelous::CloApiInternalShape"
        ),
        effects=("scene_read",),
        return_rule="GetterValue",
        validators=({"argument": "arg0", "nonempty": True},),
        option_fields=INTERNAL_SHAPE_OPTION_FIELDS,
        scope="Compute geometric intersection points across a list of CloApiLine segments.",
    ),
)


def _normalize_overload_signatures(runtime: Mapping[str, Any]) -> tuple[dict[str, Any], bool]:
    modules = runtime.get("modules")
    if not isinstance(modules, Mapping):
        return dict(runtime), False
    changed = False
    normalized_modules: dict[str, Any] = {}
    for mod_name, mod_data in modules.items():
        if not isinstance(mod_data, Mapping) or not isinstance(mod_data.get("functions"), list):
            normalized_modules[mod_name] = mod_data
            continue
        new_funcs = []
        for entry in mod_data["functions"]:
            if not isinstance(entry, Mapping):
                new_funcs.append(entry)
                continue
            raw_sigs = list(entry.get("signatures") or [])
            expanded: list[str] = []
            seen: set[str] = set()
            for raw in raw_sigs:
                sig = str(raw)
                if sig not in seen:
                    expanded.append(sig)
                    seen.add(sig)
                stripped = _OVERLOAD_PREFIX.sub("", sig).strip()
                if stripped != sig and stripped not in seen:
                    expanded.append(stripped)
                    seen.add(stripped)
                    changed = True
            new_funcs.append({**entry, "signatures": expanded})
        normalized_modules[mod_name] = {**mod_data, "functions": new_funcs}
    if not changed:
        return dict(runtime), False
    return {**runtime, "modules": normalized_modules}, True


def pattern_ops_bindings(
    runtime: Mapping[str, Any],
    *,
    profile_id: str = "pattern_ops",
    strict_option_types: bool = False,
) -> dict[str, dict[str, Any]]:
    """Build verbatim verified V4 binding records for all WP-3 pattern editing/topology APIs."""
    original_fp = runtime_fingerprint(dict(runtime))
    if original_fp is None:
        raise ValueError("RUNTIME_FINGERPRINT_UNRESOLVED")
    normalized_runtime, changed = _normalize_overload_signatures(runtime)
    bindings = build_verified_bindings(
        normalized_runtime,
        PATTERN_OPS_SPECS,
        profile_id=profile_id,
        strict_option_types=strict_option_types,
    )
    if changed:
        for record in bindings.values():
            record["runtime_fingerprint"] = original_fp
            unsigned = {k: v for k, v in record.items() if k != "contract_sha256"}
            record["contract_sha256"] = digest(unsigned)
    return bindings
