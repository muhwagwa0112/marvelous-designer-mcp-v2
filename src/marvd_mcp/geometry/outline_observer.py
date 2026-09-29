"""Straight-path pattern observation from reviewed JSON getters.

Represents every straight child path of one pattern: the outline (`Base Line` child,
reported as `child_index = None`) and each `InnerShape` child (reported with that
row's own `Shape index`). Unknown child types fail closed. Native forward direction
follows the JSON point index order, the same convention the outer-outline parser was
verified against, and every edge length is confirmed with a real three-argument
`GetLineLength` readback. Sewing relations are outside this observer entirely.

Closedness is decided from the row data, never assumed: a row with one line per
point is a ring whose wrap-around edge must match the last line's length, while a row
with one line fewer is an open polyline.
"""

from __future__ import annotations

from ..adapters.md2026_geometry import _index, _object, _rows
from ..adapters.pattern import valid_index
from ..shared.codec import NativeCodec, canonical_bytes, digest
from ..shared.protocol import strict_uuid
from .binding import NativeEdgeObservation, NativePathObservation, NativePatternObservation
from .model import GeometryError, Point, finite
from .outline import distance

_INPUT = 'GetPatternInputInformation'
_LENGTH = 'GetLineLength'


class OutlinePatternObserver:
    def __init__(self, *, tolerance_mm: float = 0.001, max_edges: int = 512):
        if type(tolerance_mm) not in (int, float) or not 0 <= tolerance_mm <= 1:
            raise GeometryError('OUTLINE_OBSERVER_TOLERANCE_INVALID')
        if type(max_edges) is not int or not 3 <= max_edges <= 4096:
            raise GeometryError('OUTLINE_OBSERVER_EDGE_LIMIT_INVALID')
        self.tolerance_mm, self.max_edges = float(tolerance_mm), max_edges

    def _context(self, session, snapshot):
        if getattr(snapshot, 'source', None) is not session:
            raise GeometryError('UNTRUSTED_TOPOLOGY_OBSERVATION_SOURCE')
        value = getattr(snapshot, 'value', None)
        identity = (
            session.instance.to_dict() if hasattr(session.instance, 'to_dict') else session.instance
        )
        if canonical_bytes(value.get('instance')) != canonical_bytes(identity):
            raise GeometryError('TOPOLOGY_IDENTITY_STALE')
        epoch, document_id = value.get('topology_epoch'), value.get('document_id')
        if (
            type(epoch) is not int
            or epoch < 0
            or epoch != getattr(session, 'topology_epoch', None)
            or type(document_id) is not str
            or not document_id
        ):
            raise GeometryError('TOPOLOGY_IDENTITY_STALE')
        return digest(identity), document_id, epoch

    def _read(self, session, function: str, args: list):
        capability = 'api.pattern_api.' + function
        if function == _LENGTH and len(args) == 3:
            # GetLineLength is overloaded on this runtime; the installed bindings keep the
            # (pattern, shape, line) form as its own capability (r50: ARGUMENT_ARITY_MISMATCH).
            capability += '.internal'
        response = session.call(
            {
                'kind': 'api',
                'capability_id': capability,
                'module': 'pattern_api',
                'function': function,
                'workflow': None,
                'args': list(args),
                'kwargs': {},
            },
            observed_preconditions=('scene_observed', 'target_resolved'),
        )
        if (
            not isinstance(response, dict)
            or response.get('transport_state') != 'responded'
            or response.get('api_outcome') != 'success'
            or response.get('native_started') is not True
            or response.get('effect_state') not in {None, 'none'}
            or response.get('postcondition_state') in {'failed', 'unavailable'}
        ):
            raise GeometryError('OUTLINE_OBSERVATION_FAILED')
        raw = response.get('result')
        if isinstance(raw, dict) and '$codec' in raw:
            raw = NativeCodec().decode(raw)
        if isinstance(raw, dict) and 'native_return' in raw:
            raw = raw['native_return']
        return raw, strict_uuid(response.get('request_id'))

    def _path(
        self,
        session,
        pattern_index: int,
        child_index: int | None,
        rows: dict,
        *,
        native_index: int | None = None,
    ):
        """One straight child path. The reported identity is not the native address."""
        points = _rows(rows.get('PointList'), 'Point count', 'Point index')
        lines = _rows(rows.get('LineList'), 'Line count', 'Line index')
        # GetLineLength always needs the row's own native shape index, while the
        # Base Line child is reported with child_index=None (pattern-level identity).
        address = _index(rows.get('Shape index')) if native_index is None else native_index
        if any(row.get('Line type') != 'Straight type' for row in lines):
            raise GeometryError('OUTLINE_STRAIGHT_CLOSED_SHAPE_REQUIRED')
        count = len(points)
        if not 2 <= count <= self.max_edges or len(lines) not in {count, count - 1}:
            raise GeometryError('PATH_LINE_POINT_INVENTORY_MISMATCH')
        closed = len(lines) == count
        edges, area2 = [], 0.0
        for index, row in enumerate(lines):
            start = Point(points[index]['Point positionX'], points[index]['Point positionY'])
            following = points[(index + 1) % count]
            end = Point(following['Point positionX'], following['Point positionY'])
            length = finite(row['Line length'])
            if length <= 0 or abs(distance(start, end) - length) > self.tolerance_mm:
                raise GeometryError('OUTLINE_LENGTH_POINT_MISMATCH')
            observed, _ = self._read(session, _LENGTH, [pattern_index, address, index])
            if (
                type(observed) not in (int, float)
                or abs(float(observed) - length) > self.tolerance_mm
            ):
                raise GeometryError('OUTLINE_NATIVE_LENGTH_UNVERIFIED')
            edges.append(NativeEdgeObservation(index, (start, end), length))
            area2 += start.x * end.y - end.x * start.y
        winding = None if not closed else ('ccw' if area2 > 0 else 'cw')
        return NativePathObservation(
            child_index=child_index, closed=closed, winding=winding, edges=tuple(edges)
        )

    def observe_pattern(self, session, snapshot, pattern_index: int) -> NativePatternObservation:
        valid_index(pattern_index)
        instance_key, document_id, epoch = self._context(session, snapshot)
        targets = [
            row
            for row in snapshot.value.get('patterns', [])
            if row.get('index') == pattern_index and row.get('resolution') == 'resolved'
        ]
        if len(targets) != 1 or type(targets[0].get('name')) is not str:
            raise GeometryError('PATTERN_OBSERVATION_TARGET_STALE')
        name = targets[0]['name']
        raw, request_id = self._read(session, _INPUT, [pattern_index])
        source = _object(raw)
        patterns = source.get('Pattern InputInformation')
        if type(patterns) is not list or len(patterns) != 1 or not isinstance(patterns[0], dict):
            raise GeometryError('INDEXED_PATTERN_RESPONSE_REQUIRED')
        pattern = patterns[0]
        if pattern.get('Pattern name') != name:
            raise GeometryError('CREATED_PATTERN_READBACK_MISMATCH')
        children = pattern.get('Children Information')
        if (
            type(children) is not list
            or not children
            or type(children[0]) is not dict
            or set(children[0]) != {'Children shape count'}
        ):
            raise GeometryError('NATIVE_CHILD_SCHEMA_INVALID')
        rows = children[1:]
        if any(type(row) is not dict for row in rows):
            raise GeometryError('NATIVE_CHILD_SCHEMA_INVALID')
        types = [row.get('Shape type') for row in rows]
        base = [row for row in rows if row.get('Shape type') == 'Base Line']
        # Unknown child types are never silently dropped.
        if len(base) != 1 or any(kind not in {'Base Line', 'InnerShape'} for kind in types):
            raise GeometryError('NATIVE_EDGE_MAP_UNOBSERVED')
        paths, seen = (
            [
                self._path(
                    session,
                    pattern_index,
                    None,
                    base[0],
                    native_index=_index(base[0].get('Shape index')),
                )
            ],
            set(),
        )
        for row in rows:
            if row.get('Shape type') != 'InnerShape':
                continue
            child_index = _index(row.get('Shape index'))
            if child_index in seen:
                raise GeometryError('NATIVE_CHILD_AMBIGUOUS')
            seen.add(child_index)
            paths.append(self._path(session, pattern_index, child_index, row))
        confirmed, _ = self._read(session, _INPUT, [pattern_index])
        if digest(confirmed) != digest(raw):
            raise GeometryError('OUTLINE_GEOMETRY_CHANGED_DURING_OBSERVATION')
        if digest(session.inspect().value.get('patterns')) != digest(
            snapshot.value.get('patterns')
        ):
            raise GeometryError('SCENE_CHANGED_DURING_OUTLINE_OBSERVATION')
        return NativePatternObservation(
            session,
            request_id,
            instance_key,
            document_id,
            epoch,
            pattern_index,
            name,
            tuple(paths),
            True,
        )
