"""Pure preflight for MD's ExportPatternJSON / ImportPatternJSON format.

Call ``validate_native_pattern_json`` with the bytes that will be imported (or an
already decoded object). It raises NativePatternJSONError before native work and
does not repair or mutate the document. Callers own file access and must ensure
the native importer consumes the same bytes, not a subsequently edited file.

The measured v1 layout uses shape-relative cumulative arc-length ratios for
LengthParam, including internal shapes. IDs are scoped: ShapeID addresses a
pattern or internal globally, LineID within that shape; shared endpoint point
IDs repeat naturally. Seam names/relations are deliberately not deduplicated.

Straight geometry receives topology and arc-length checks. MD's Polyline and
Bezier sampling is not reconstructed here: curved paths retain structural and
reference checks and explicitly report missing geometry/arc-length coverage.
Passing preflight is not a guarantee against MD native crashes, fabric failures,
simulation failures, or other importer fields whose semantics are unknown.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import Any

MAX_BYTES = 64 * 1024 * 1024
MAX_NODES = 2_000_000
MAX_DEPTH = 64
# Resource ceilings, not claims about MD's maximum supported garment size.
MAX_ROWS = 100_000
MAX_PATH_SPANS = 16_384
# Native exports round coordinates and normalized parameters independently.
PARAMETER_TOLERANCE = 2e-6
# This shared module also runs under the dispatcher's isolated shared-package
# loader, without marvd_mcp on MD's sys.path. Keep it stdlib-only. Point types,
# physical units and the 1e9 coordinate ceiling mirror geometry/model.py and
# geometry/curve_codec.py; do not import their application package here.
_UNIT_SCALE = {'mm': 1.0, 'cm': 10.0, 'm': 1000.0, 'in': 25.4}


class NativePatternJSONError(ValueError):
    """A stable reason, JSON-pointer location and actionable native-input detail."""

    def __init__(self, reason_code: str, path: str, detail: str):
        self.reason_code = reason_code
        self.path = path
        self.detail = detail
        super().__init__(f'{reason_code} at {path or "/"}: {detail}')

    def to_dict(self) -> dict:
        return {'reason_code': self.reason_code, 'path': self.path, 'detail': self.detail}


@dataclass(frozen=True)
class NativePatternJSONValidation:
    pattern_count: int
    shape_count: int
    seam_pair_count: int
    # Each item identifies checks that were not possible, never a passing check.
    limitations: tuple[dict, ...]
    windings: tuple[dict, ...]

    def to_dict(self) -> dict:
        return {
            'pattern_count': self.pattern_count,
            'shape_count': self.shape_count,
            'seam_pair_count': self.seam_pair_count,
            'limitations': list(self.limitations),
            'windings': list(self.windings),
            'native_crash_safety_proven': False,
        }


def _fail(code, path, detail):
    raise NativePatternJSONError(code, path, detail)


def _object(value, path):
    if type(value) is not dict:
        _fail('NATIVE_PATTERN_OBJECT_REQUIRED', path, 'Expected a JSON object.')
    return value


def _rows(value, path, *, nonempty=False):
    if type(value) is not list or (nonempty and not value):
        _fail(
            'NATIVE_PATTERN_ARRAY_REQUIRED',
            path,
            'Expected an array' + (' with entries.' if nonempty else '.'),
        )
    if len(value) > MAX_ROWS:
        _fail('NATIVE_PATTERN_RESOURCE_LIMIT', path, f'More than {MAX_ROWS} rows.')
    return value


def _id(value, path):
    if type(value) is not str or not value:
        _fail('NATIVE_PATTERN_ID_REQUIRED', path, 'Expected a nonempty identifier.')
    return value


def _boolean(value, path):
    if type(value) is not bool:
        _fail('NATIVE_PATTERN_BOOLEAN_REQUIRED', path, 'Expected true or false.')
    return value


def _number(value, path):
    try:
        valid = type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        valid = False
    if not valid:
        _fail(
            'NATIVE_PATTERN_NONFINITE_NUMBER', path, 'Expected a finite JSON number, not a boolean.'
        )
    return float(value)


def _pointer(parent, key):
    return parent + '/' + str(key).replace('~', '~0').replace('/', '~1')


def _unit(unit, path):
    if type(unit) is not str or unit not in _UNIT_SCALE:
        _fail('NATIVE_PATTERN_UNIT_UNSUPPORTED', path, 'Supported physical units: mm, cm, m, in.')
    return _UNIT_SCALE[unit]


def _point(value, path, scale):
    if type(value) is dict:
        x, y = value.get('x'), value.get('y')
    elif type(value) in (list, tuple) and len(value) == 2:
        x, y = value
    else:
        _fail('NATIVE_PATTERN_POINT_REQUIRED', path, 'Expected [x, y] or an x/y object.')
    point = (_number(x, path + '/x'), _number(y, path + '/y'))
    if any(abs(axis) > 1e9 or abs(axis * scale) > 1e9 for axis in point):
        _fail(
            'GEOMETRY_RANGE_EXCEEDED',
            path,
            'Coordinate exceeds the geometry module 1e9 mm ceiling.',
        )
    return point


def _cross(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _topology(vertices, closed, path, budget=None):
    """Straight-only counterpart of geometry.outline.validate_path.

    No near-point merging or minimum-clearance heuristic: only intersections,
    coincident vertices, exact zero area and overlapping edges are rejected.
    """
    if len(vertices) < (3 if closed else 2):
        _fail(
            'TOO_FEW_POINTS', path, 'A closed contour needs three vertices; an open line needs two.'
        )
    if len(vertices) > MAX_PATH_SPANS:
        _fail('NATIVE_PATTERN_RESOURCE_LIMIT', path, 'Path exceeds topology-check span budget.')
    if len(set(vertices)) != len(vertices):
        _fail('DUPLICATE_POINT', path, 'Nonterminal vertices coincide.')
    spans = list(zip(vertices, vertices[1:] + (vertices[:1] if closed else []), strict=False))
    budget = [2_000_000] if budget is None else budget
    for i, (a, b) in enumerate(spans):
        for j in range(i + 1, len(spans)):
            budget[0] -= 1
            if budget[0] < 0:
                _fail(
                    'NATIVE_PATTERN_RESOURCE_LIMIT', path, 'Topology preflight work limit exceeded.'
                )
            c, d = spans[j]
            adjacent = j == i + 1 or (closed and i == 0 and j == len(spans) - 1)
            if adjacent:
                shared = b if j == i + 1 else a
                first = a if j == i + 1 else b
                last = d if j == i + 1 else c
                if (
                    _cross(first, shared, last) == 0
                    and (first[0] - shared[0]) * (last[0] - shared[0])
                    + (first[1] - shared[1]) * (last[1] - shared[1])
                    > 0
                ):
                    _fail(
                        'ADJACENT_EDGE_OVERLAP',
                        path,
                        f'Segments {i} and {j} backtrack over one another.',
                    )
                continue
            if (
                max(a[0], b[0]) < min(c[0], d[0])
                or max(c[0], d[0]) < min(a[0], b[0])
                or max(a[1], b[1]) < min(c[1], d[1])
                or max(c[1], d[1]) < min(a[1], b[1])
            ):
                continue
            u, v, w, z = _cross(a, b, c), _cross(a, b, d), _cross(c, d, a), _cross(c, d, b)
            if (u <= 0 <= v or v <= 0 <= u) and (w <= 0 <= z or z <= 0 <= w):
                _fail(
                    'SELF_INTERSECTION_OR_TOUCH',
                    path,
                    f'Nonadjacent segments {i} and {j} intersect or touch.',
                )
    if not closed:
        return None
    origin = vertices[0]
    area2 = math.fsum(_cross(origin, a, b) for a, b in spans)
    if area2 == 0:
        _fail('ZERO_AREA', path, 'Closed contour has zero signed area.')
    return 'ccw' if area2 > 0 else 'cw'


def validate_straight_outline(points, *, unit='mm', path='/points') -> dict:
    """Preflight complete straight vertices before CreatePattern/MovePatternPoint.

    Pass the whole proposed contour after applying a move, in native point order
    and coordinates. Accepts [x,y] pairs or x/y dicts, with optional repeated final
    closure vertex. Never apply this to a curve's control or through points.
    A move requires the caller to read all current points and confirm every edge
    is straight; a single moved coordinate cannot establish contour validity.
    """
    scale = _unit(unit, '/Unit')
    if type(points) not in (list, tuple):
        _fail('NATIVE_PATTERN_ARRAY_REQUIRED', path, 'Expected complete ordered vertices.')
    if len(points) > MAX_PATH_SPANS + 1:
        _fail('NATIVE_PATTERN_RESOURCE_LIMIT', path, 'Path exceeds topology-check span budget.')
    vertices = [_point(value, f'{path}/{i}', scale) for i, value in enumerate(points)]
    if len(vertices) > 1 and vertices[0] == vertices[-1]:
        vertices.pop()
    winding = _topology(vertices, True, path)
    return {
        'winding': winding,
        'vertex_count': len(vertices),
        'unit': unit,
        'native_crash_safety_proven': False,
    }


def _document(value):
    if type(value) in (str, bytes):
        try:
            size = len(value) if type(value) is bytes else len(value.encode('utf-8'))
            if size > MAX_BYTES:
                _fail('NATIVE_PATTERN_RESOURCE_LIMIT', '', 'Input exceeds 64 MiB.')
            text = value.decode('utf-8-sig') if type(value) is bytes else value.lstrip('\ufeff')

            def pairs(entries):
                result = {}
                for key, child in entries:
                    if key in result:
                        _fail('NATIVE_PATTERN_DUPLICATE_KEY', '', f'Duplicate JSON member {key!r}.')
                    result[key] = child
                return result

            value = json.loads(text, object_pairs_hook=pairs)
        except (UnicodeError, json.JSONDecodeError, RecursionError, ValueError) as exc:
            if isinstance(exc, NativePatternJSONError):
                raise
            _fail('NATIVE_PATTERN_INVALID_JSON', '', str(exc))
    # Check all numeric fields, not just the geometry interpreted below. The node
    # and depth bounds also terminate cyclic objects supplied by an in-process caller.
    stack, count = [(value, '', 0)], 0
    while stack:
        item, path, depth = stack.pop()
        count += 1
        if count > MAX_NODES or depth > MAX_DEPTH:
            _fail('NATIVE_PATTERN_RESOURCE_LIMIT', path, 'JSON node/depth limit exceeded.')
        if type(item) in (int, float):
            _number(item, path)
        elif type(item) is dict:
            if any(type(key) is not str for key in item):
                _fail('NATIVE_PATTERN_INVALID_JSON', path, 'Object keys must be strings.')
            if len(item) + len(stack) + count > MAX_NODES:
                _fail('NATIVE_PATTERN_RESOURCE_LIMIT', path, 'JSON node limit exceeded.')
            stack.extend((child, _pointer(path, key), depth + 1) for key, child in item.items())
        elif type(item) is list:
            if len(item) + len(stack) + count > MAX_NODES:
                _fail('NATIVE_PATTERN_RESOURCE_LIMIT', path, 'JSON node limit exceeded.')
            stack.extend((child, _pointer(path, i), depth + 1) for i, child in enumerate(item))
        elif item is not None and type(item) not in (str, bool):
            _fail('NATIVE_PATTERN_INVALID_JSON', path, 'Value is not a JSON type.')
    return _object(value, '')


@dataclass
class _Shape:
    lines: dict
    # None means curved arc length is unknown, not a zero-length path.
    intervals: dict | None


def _shape(raw, identifier, closed, path, unit, shapes, limitations, windings, budget):
    if identifier in shapes:
        _fail('NATIVE_PATTERN_DUPLICATE_SHAPE_ID', path, f'ShapeID {identifier!r} is ambiguous.')
    lines = _rows(_object(raw, path).get('LineList'), path + '/LineList', nonempty=True)
    addressed, points_by_id, vertices, lengths = {}, {}, [], []
    first, previous, straight = None, None, True
    for li, raw_line in enumerate(lines):
        lp = f'{path}/LineList/{li}'
        line = _object(raw_line, lp)
        lid = _id(line.get('ID'), lp + '/ID')
        if lid in addressed:
            _fail(
                'NATIVE_PATTERN_DUPLICATE_LINE_ID',
                lp + '/ID',
                f'LineID {lid!r} repeats in shape {identifier!r}.',
            )
        entries = _rows(line.get('PointList'), lp + '/PointList', nonempty=True)
        if len(entries) < 2:
            _fail('CURVE_POINTS_INVALID', lp + '/PointList', 'A line needs at least two points.')
        points, kinds = [], []
        for pi, raw_point in enumerate(entries):
            pp = f'{lp}/PointList/{pi}'
            entry = _object(raw_point, pp)
            kind = entry.get('PointType')
            if kind not in ('Straight', 'Polyline', 'Bezier Curve'):
                _fail('CURVE_POINT_TYPE_UNKNOWN', pp, 'Native point type is not supported.')
            points.append(
                _point(
                    _object(entry.get('Position'), pp + '/Position'),
                    pp + '/Position',
                    _UNIT_SCALE[unit],
                )
            )
            kinds.append(kind)
        for pi, (entry, point) in enumerate(zip(entries, points, strict=False)):
            pid = _id(entry.get('ID'), f'{lp}/PointList/{pi}/ID')
            old = points_by_id.get(pid)
            if old is not None and old != point:
                _fail(
                    'NATIVE_PATTERN_POINT_ID_CONFLICT',
                    f'{lp}/PointList/{pi}',
                    f'PointID {pid!r} has conflicting positions in one shape.',
                )
            points_by_id[pid] = point
        start, end = points[0], points[-1]
        if previous is not None and previous != start:
            _fail(
                'NATIVE_PATTERN_DISCONNECTED_LINES',
                lp,
                'Previous line endpoint does not equal this line start.',
            )
        if first is None:
            first = start
        previous = end
        is_straight = all(kind == 'Straight' for kind in kinds)
        straight = straight and is_straight
        addressed[lid] = line
        length = 0.0
        if is_straight:
            for _pi, (a, b) in enumerate(zip(points, points[1:], strict=False)):
                span = math.dist(a, b)
                if span == 0:
                    _fail(
                        'NATIVE_PATTERN_ZERO_LENGTH_EDGE',
                        lp,
                        'Straight line contains coincident successive points.',
                    )
                length += span
                vertices.append(a)
        lengths.append(length)
    if closed and previous != first:
        _fail(
            'NATIVE_PATTERN_OPEN_CONTOUR',
            path,
            'IsClosed is true but last endpoint does not equal first start.',
        )
    intervals = None
    if straight:
        if not closed:
            vertices.append(previous)
        winding = _topology(vertices, closed, path, budget)
        if winding is not None:
            # Both orientations are valid, including mirrored exported panels.
            windings.append({'shape_id': identifier, 'winding': winding})
        total, cumulative, intervals = math.fsum(lengths), 0.0, {}
        for lid, length in zip(addressed, lengths, strict=False):
            intervals[lid] = (cumulative / total, (cumulative + length) / total)
            cumulative += length
    else:
        limitations.append(
            {
                'path': path,
                'shape_id': identifier,
                'reason_code': 'CURVED_NATIVE_SAMPLING_UNVERIFIED',
                'detail': 'Connectivity checked; curved self-intersection, winding and target-edge '
                'arc-length intervals not established.',
            }
        )
    shapes[identifier] = _Shape(addressed, intervals)


def _seam_end(value, path, shapes):
    end = _object(value, path)
    sid = _id(end.get('ShapeID'), path + '/ShapeID')
    lid = _id(end.get('LineID'), path + '/LineID')
    if sid not in shapes or lid not in shapes[sid].lines:
        _fail('NATIVE_PATTERN_SEAM_REFERENCE_MISSING', path, f'No line {lid!r} in shape {sid!r}.')
    direction = _boolean(end.get('Direction'), path + '/Direction')
    params = _object(end.get('LengthParam'), path + '/LengthParam')
    start = _number(params.get('fStart'), path + '/LengthParam/fStart')
    finish = _number(params.get('fEnd'), path + '/LengthParam/fEnd')
    if not (0 <= start <= 1 and 0 <= finish <= 1):
        _fail(
            'NATIVE_PATTERN_SEAM_RATIO_RANGE',
            path + '/LengthParam',
            'Shape-relative length ratios must be within [0, 1].',
        )
    if start == finish:
        _fail('NATIVE_PATTERN_EMPTY_SEAM_SPAN', path, 'Sewing interval has zero length.')
    if direction != (finish > start):
        _fail(
            'NATIVE_PATTERN_SEAM_DIRECTION_MISMATCH',
            path,
            'Direction=True requires increasing length parameters; False requires decreasing '
            'parameters.',
        )
    intervals = shapes[sid].intervals
    if intervals is not None:
        low, high = intervals[lid]
        if (
            min(start, finish) < low - PARAMETER_TOLERANCE
            or max(start, finish) > high + PARAMETER_TOLERANCE
        ):
            _fail(
                'NATIVE_PATTERN_SEAM_OUTSIDE_TARGET_LINE',
                path + '/LengthParam',
                f'Interval [{start}, {finish}] exceeds LineID {lid!r} shape-relative interval '
                f'[{low}, {high}].',
            )


def validate_native_pattern_json(payload: Any) -> NativePatternJSONValidation:
    """Validate native v1 input; raise on first definite fault or unsupported schema.

    Accepts UTF-8 JSON bytes, JSON text, or a decoded dict. Has no filesystem,
    application, logging, mutation or native-call effects. In the actual importer,
    catch NativePatternJSONError and return its to_dict() before calling MD.
    The result's limitations must not be interpreted as geometry certification.
    """
    document = _document(payload)
    version = document.get('formatVersion')
    if type(version) is not int or version != 1:
        _fail(
            'NATIVE_PATTERN_SCHEMA_UNSUPPORTED',
            '/formatVersion',
            'Only observed native formatVersion 1 is supported.',
        )
    unit = document.get('Unit')
    _unit(unit, '/Unit')
    patterns = _rows(document.get('PatternList'), '/PatternList')
    shapes, pattern_ids, limitations, windings = {}, set(), [], []
    budget = [2_000_000]
    fabrics = None
    if 'FabricList' in document:
        fabrics = set()
        for i, raw in enumerate(_rows(document['FabricList'], '/FabricList')):
            path = f'/FabricList/{i}'
            fid = _id(_object(raw, path).get('FabricUUID'), path + '/FabricUUID')
            if fid in fabrics:
                _fail('NATIVE_PATTERN_DUPLICATE_FABRIC_ID', path, f'FabricUUID {fid!r} repeats.')
            fabrics.add(fid)
    for i, raw in enumerate(patterns):
        path = f'/PatternList/{i}'
        pattern = _object(raw, path)
        pid = _id(pattern.get('ID'), path + '/ID')
        pattern_ids.add(pid)
        closed = _boolean(pattern.get('IsClosed'), path + '/IsClosed')
        if not closed:
            _fail(
                'NATIVE_PATTERN_OPEN_OUTLINE',
                path + '/IsClosed',
                'A pattern outer contour must be closed.',
            )
        _shape(
            pattern.get('ShapeInfo'),
            pid,
            True,
            path + '/ShapeInfo',
            unit,
            shapes,
            limitations,
            windings,
            budget,
        )
        for j, raw_internal in enumerate(
            _rows(pattern.get('InternalLineList', []), path + '/InternalLineList')
        ):
            ip = f'{path}/InternalLineList/{j}'
            internal = _object(raw_internal, ip)
            _shape(
                internal,
                _id(internal.get('ID'), ip + '/ID'),
                _boolean(internal.get('IsClosed'), ip + '/IsClosed'),
                ip,
                unit,
                shapes,
                limitations,
                windings,
                budget,
            )
        fid = pattern.get('CurrentFabricUUID')
        if fid not in (None, '', 'None'):
            _id(fid, path + '/CurrentFabricUUID')
            if fabrics is not None and fid not in fabrics:
                _fail(
                    'NATIVE_PATTERN_FABRIC_REFERENCE_MISSING',
                    path + '/CurrentFabricUUID',
                    f'No fabric {fid!r} in FabricList.',
                )
    pair_count = 0
    for i, raw in enumerate(
        _rows(document.get('SeamLinePairGroupList', []), '/SeamLinePairGroupList')
    ):
        path = f'/SeamLinePairGroupList/{i}'
        group = _object(raw, path)
        if 'bIsTurned' in group:
            _boolean(group['bIsTurned'], path + '/bIsTurned')
        for j, raw_pair in enumerate(
            _rows(group.get('PairList'), path + '/PairList', nonempty=True)
        ):
            pp = f'{path}/PairList/{j}'
            pair = _object(raw_pair, pp)
            for side in ('First', 'Second'):
                _seam_end(pair.get(side), pp + '/' + side, shapes)
            pair_count += 1
    for key in ('InstanceDataList', 'SymmetricDataList'):
        for i, raw in enumerate(_rows(document.get(key, []), '/' + key)):
            path = f'/{key}/{i}'
            relation = _object(raw, path)
            origin = _id(relation.get('OriginPatternID'), path + '/OriginPatternID')
            if origin not in pattern_ids:
                _fail(
                    'NATIVE_PATTERN_REFERENCE_MISSING', path, f'Unknown origin pattern {origin!r}.'
                )
            if key == 'InstanceDataList':
                refs = [
                    (ref, f'{path}/InstancePatternIDArray/{j}')
                    for j, ref in enumerate(
                        _rows(
                            relation.get('InstancePatternIDArray'), path + '/InstancePatternIDArray'
                        )
                    )
                ]
            else:
                ref = relation.get('SymmetricPatternID')
                refs = [] if ref == 'None' else [(ref, path + '/SymmetricPatternID')]
            for ref, rp in refs:
                if _id(ref, rp) not in pattern_ids:
                    _fail('NATIVE_PATTERN_REFERENCE_MISSING', rp, f'Unknown pattern {ref!r}.')
    return NativePatternJSONValidation(
        len(patterns), len(shapes), pair_count, tuple(limitations), tuple(windings)
    )
