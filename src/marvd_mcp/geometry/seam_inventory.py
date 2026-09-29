"""Seam inventory from MD's own pattern JSON plus native per-pattern addressing.

Observed live on MD 2026.1.149.58486 (probe journey
``sewing-probe-7e042c5e-4c0e-40c2-a10a-f16be7128b49``): ``ExportPatternJSON`` carries
``SeamLinePairGroupList`` with, per side, the pattern ``ShapeID``, the ``LineID`` and the
``Direction`` boolean that was requested. The seamline getters expose only count, membership
and group name, so this export is the only public route to seam endpoints and direction.

The observer exports to a fresh artifact path, parses it with the strict schema in
``seam_json``, and resolves every exported pattern and line to the native
``(pattern_index, child_index, segment_index)`` addressing read from
``GetPatternInputInformation`` for that pattern. Coordinates decide every mapping, the
exported pattern name must match, and anything ambiguous or missing fails closed instead of
guessing a seam target. The runner's own ``straight_paths_v1`` observation still confirms
every edge length, so one inventory costs one addressing read per managed pattern plus the
export and the group count.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from ..adapters.md2026_geometry import _index, _object, _rows
from ..adapters.sewing import NativeSeamEnd, NativeSeamObservation, SeamInventory
from ..shared.codec import NativeCodec, digest
from .model import GeometryError, Point, finite
from .outline import distance
from .seam_json import (
    ExportedLine,
    ExportedShape,
    parse_seams,
    parse_shapes,
    shape_by_id,
)

EXPORT_FUNCTION = "ExportPatternJSON"
EXPORT_CAPABILITY = "api.pattern_api.ExportPatternJSON"
INPUT_FUNCTION = "GetPatternInputInformation"
INPUT_CAPABILITY = "api.pattern_api.GetPatternInputInformation"
GROUP_COUNT_CAPABILITY = "api.pattern_api.GetSeamlinePairGroupCount"
BASE_KIND = "Base Line"
INNER_KIND = "InnerShape"


@dataclass(frozen=True)
class AddressingEdge:
    segment_index: int
    start: Point
    end: Point


@dataclass(frozen=True)
class AddressingChild:
    child_index: int | None
    edges: tuple[AddressingEdge, ...]


@dataclass(frozen=True)
class PatternAddressing:
    pattern_index: int
    name: str
    children: tuple[AddressingChild, ...]

    @property
    def base(self) -> AddressingChild:
        matches = [child for child in self.children if child.child_index is None]
        if len(matches) != 1:
            raise GeometryError("SEAM_INVENTORY_ADDRESSING_UNOBSERVED")
        return matches[0]


def _same_edge(
    first: tuple[Point, Point], second: tuple[Point, Point], tolerance_mm: float
) -> bool:
    return (
        distance(first[0], second[0]) <= tolerance_mm
        and distance(first[1], second[1]) <= tolerance_mm
    )


class SeamInventoryObserver:
    """One complete seam inventory per call; never reuses a previous observation id."""

    observer_id = "seam_inventory_v1"

    def __init__(
        self,
        *,
        tolerance_mm: float = 0.001,
        max_seams: int = 256,
        output_subdirectory: str = "seam-observations",
    ):
        if not 0 < finite(tolerance_mm) <= 1:
            raise GeometryError("SEAM_INVENTORY_TOLERANCE_INVALID")
        if type(max_seams) is not int or not 1 <= max_seams <= 4096:
            raise GeometryError("SEAM_INVENTORY_LIMIT_INVALID")
        self.tolerance_mm, self.max_seams = float(tolerance_mm), max_seams
        self.output_subdirectory = output_subdirectory

    def _fresh_path(self, session) -> Path:
        roots = getattr(session.bridge, "output_roots", ())
        if not roots:
            raise GeometryError("SEAM_INVENTORY_ARTIFACT_ROOT_MISSING")
        directory = Path(roots[0]) / self.output_subdirectory
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / (str(uuid4()) + ".json")
        if path.exists():
            raise GeometryError("SEAM_INVENTORY_PATH_COLLISION")
        return path

    def _export(self, session, path: Path) -> dict:
        receipt = session.call(
            {
                "kind": "api",
                "capability_id": EXPORT_CAPABILITY,
                "module": "pattern_api",
                "function": EXPORT_FUNCTION,
                "workflow": None,
                "args": [str(path)],
                "kwargs": {},
            },
            timeout=120,
        )
        if (
            not isinstance(receipt, dict)
            or receipt.get("transport_state") != "responded"
            or receipt.get("api_outcome") != "success"
            or receipt.get("native_started") is not True
            or receipt.get("postcondition_state") not in {"passed", "not_applicable"}
        ):
            raise GeometryError("SEAM_INVENTORY_EXPORT_FAILED")
        if not path.is_file() or path.stat().st_size <= 0:
            raise GeometryError("SEAM_INVENTORY_EXPORT_MISSING")
        try:
            payload = json.loads(path.read_text(encoding="utf-8-sig"))
        except (ValueError, UnicodeError, OSError) as error:
            raise GeometryError("SEAM_INVENTORY_EXPORT_UNREADABLE") from error
        return {"receipt": receipt, "payload": payload}

    def _count(self, session) -> int:
        receipt = session.call(
            {
                "kind": "api",
                "capability_id": GROUP_COUNT_CAPABILITY,
                "module": "pattern_api",
                "function": "GetSeamlinePairGroupCount",
                "workflow": None,
                "args": [],
                "kwargs": {},
            },
            timeout=60,
            observed_preconditions=("scene_observed",),
        )
        raw = receipt.get("result")
        if isinstance(raw, dict) and "$codec" in raw:
            raw = NativeCodec().decode(raw)
        if isinstance(raw, dict) and "native_return" in raw:
            raw = raw["native_return"]
        if type(raw) is not int or raw < 0:
            raise GeometryError("SEAM_INVENTORY_COUNT_UNOBSERVED")
        return raw

    def _addressing(self, session, pattern_index: int) -> PatternAddressing:
        """Native child/segment addressing for one pattern, straight lines only."""
        receipt = session.call(
            {
                "kind": "api",
                "capability_id": INPUT_CAPABILITY,
                "module": "pattern_api",
                "function": INPUT_FUNCTION,
                "workflow": None,
                "args": [pattern_index],
                "kwargs": {},
            },
            timeout=120,
            observed_preconditions=("scene_observed", "target_resolved"),
        )
        if (
            not isinstance(receipt, dict)
            or receipt.get("api_outcome") != "success"
            or receipt.get("native_started") is not True
        ):
            raise GeometryError("SEAM_INVENTORY_ADDRESSING_FAILED")
        raw = receipt.get("result")
        if isinstance(raw, dict) and "$codec" in raw:
            raw = NativeCodec().decode(raw)
        if isinstance(raw, dict) and "native_return" in raw:
            raw = raw["native_return"]
        source = _object(raw)
        patterns = source.get("Pattern InputInformation")
        if type(patterns) is not list or len(patterns) != 1 or not isinstance(patterns[0], dict):
            raise GeometryError("SEAM_INVENTORY_ADDRESSING_INVALID")
        pattern = patterns[0]
        name = pattern.get("Pattern name")
        children = pattern.get("Children Information")
        if (
            type(name) is not str
            or not name
            or type(children) is not list
            or not children
            or type(children[0]) is not dict
            or set(children[0]) != {"Children shape count"}
        ):
            raise GeometryError("SEAM_INVENTORY_ADDRESSING_INVALID")
        rows = children[1:]
        if any(type(row) is not dict for row in rows):
            raise GeometryError("SEAM_INVENTORY_ADDRESSING_INVALID")
        kinds = [row.get("Shape type") for row in rows]
        if (
            any(kind not in {BASE_KIND, INNER_KIND} for kind in kinds)
            or kinds.count(BASE_KIND) != 1
        ):
            raise GeometryError("SEAM_INVENTORY_ADDRESSING_UNOBSERVED")
        resolved = []
        for row in rows:
            base = row.get("Shape type") == BASE_KIND
            child_index = None if base else _index(row.get("Shape index"))
            points = _rows(row.get("PointList"), "Point count", "Point index")
            lines = _rows(row.get("LineList"), "Line count", "Line index")
            if any(line.get("Line type") != "Straight type" for line in lines):
                raise GeometryError("SEAM_INVENTORY_CURVE_UNSUPPORTED")
            if len(lines) not in {len(points), len(points) - 1}:
                raise GeometryError("SEAM_INVENTORY_LINE_POINT_INVENTORY_MISMATCH")
            closed = len(lines) == len(points)
            edges = []
            for index, line in enumerate(lines):
                following = (
                    points[index + 1]
                    if index + 1 < len(points)
                    else (points[0] if closed else None)
                )
                if following is None:
                    raise GeometryError("SEAM_INVENTORY_LINE_POINT_INVENTORY_MISMATCH")
                start = Point(points[index]["Point positionX"], points[index]["Point positionY"])
                end = Point(following["Point positionX"], following["Point positionY"])
                length = finite(line["Line length"])
                if length <= 0 or abs(distance(start, end) - length) > self.tolerance_mm:
                    raise GeometryError("SEAM_INVENTORY_LENGTH_POINT_MISMATCH")
                edges.append(AddressingEdge(index, start, end))
            resolved.append(AddressingChild(child_index, tuple(edges)))
        return PatternAddressing(pattern_index, name, tuple(resolved))

    def _map_shapes(
        self, addressing: tuple[PatternAddressing, ...], shapes: tuple[ExportedShape, ...]
    ) -> dict[str, PatternAddressing]:
        """Exported ShapeID -> native addressing, decided by base-line coordinates."""
        if len(addressing) != len(shapes) or not addressing:
            raise GeometryError("SEAM_INVENTORY_PATTERN_UNRESOLVED")
        mapping, used = {}, set()
        for shape in shapes:
            candidates = []
            for entry in addressing:
                if entry.name != shape.name:
                    continue
                base = entry.base
                if len(base.edges) != len(shape.base_lines):
                    continue
                matched = {}
                for line in shape.base_lines:
                    found = [
                        edge.segment_index
                        for edge in base.edges
                        if _same_edge(
                            (line.start, line.end), (edge.start, edge.end), self.tolerance_mm
                        )
                    ]
                    if len(found) != 1 or found[0] in matched.values():
                        matched = None
                        break
                    matched[line.identifier] = found[0]
                if matched is None or len(matched) != len(base.edges):
                    continue
                candidates.append(entry)
            if len(candidates) != 1 or candidates[0].pattern_index in used:
                raise GeometryError("SEAM_INVENTORY_PATTERN_UNRESOLVED")
            used.add(candidates[0].pattern_index)
            mapping[shape.identifier] = candidates[0]
        return mapping

    def _line_target(self, entry: PatternAddressing, line: ExportedLine) -> tuple[int | None, int]:
        candidates = [
            (child.child_index, edge.segment_index)
            for child in entry.children
            for edge in child.edges
            if _same_edge((line.start, line.end), (edge.start, edge.end), self.tolerance_mm)
        ]
        if len(candidates) != 1:
            raise GeometryError("SEAM_INVENTORY_LINE_UNRESOLVED")
        return candidates[0]

    def observe_seams(self, session, snapshot) -> SeamInventory:
        value = getattr(snapshot, "value", None)
        identity = (
            session.instance.to_dict() if hasattr(session.instance, "to_dict") else session.instance
        )
        instance_key = digest(identity)
        epoch = value.get("topology_epoch") if isinstance(value, dict) else None
        document_id = value.get("document_id") if isinstance(value, dict) else None
        if (
            not isinstance(value, dict)
            or type(epoch) is not int
            or epoch < 0
            or epoch != getattr(session, "topology_epoch", None)
            or not isinstance(document_id, str)
            or not document_id
        ):
            raise GeometryError("SEAM_INVENTORY_IDENTITY_STALE")
        rows = [row for row in value.get("patterns", []) if row.get("resolution") == "resolved"]
        if any(type(row.get("index")) is not int for row in rows):
            raise GeometryError("SEAM_INVENTORY_PATTERN_UNRESOLVED")
        addressing = tuple(self._addressing(session, row["index"]) for row in rows)
        path = self._fresh_path(session)
        exported = self._export(session, path)
        payload = exported["payload"]
        shapes = parse_shapes(payload)
        seams = parse_seams(payload)
        if len(seams) > self.max_seams:
            raise GeometryError("SEAM_INVENTORY_LIMIT_EXCEEDED")
        if any(seam.pair_count != 1 for seam in seams):
            raise GeometryError("SEAM_INVENTORY_MULTIPAIR_GROUP_UNSUPPORTED")
        if self._count(session) != len(seams):
            raise GeometryError("SEAM_INVENTORY_COUNT_MISMATCH")
        mapping = self._map_shapes(addressing, shapes)
        records = []
        for seam in seams:
            ends = []
            for end in (seam.first, seam.second):
                shape = shape_by_id(shapes, end.shape_id)
                entry = mapping.get(shape.identifier)
                if entry is None:
                    raise GeometryError("SEAM_INVENTORY_PATTERN_UNRESOLVED")
                is_base, export_index, line = shape.line(end.line_id)
                child_index, segment_index = self._line_target(entry, line)
                if is_base and child_index is not None:
                    raise GeometryError("SEAM_INVENTORY_BASE_LINE_MISMATCH")
                if not is_base and child_index is None:
                    raise GeometryError("SEAM_INVENTORY_INNER_LINE_MISMATCH")
                ends.append(
                    NativeSeamEnd(entry.pattern_index, child_index, segment_index, end.direction)
                )
            records.append(NativeSeamObservation(seam.name, ends[0], ends[1]))
        return SeamInventory(
            session,
            exported["receipt"]["request_id"],
            instance_key,
            document_id,
            epoch,
            tuple(records),
            True,
        )
