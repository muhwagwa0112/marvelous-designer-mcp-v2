"""Dimension intents lowered to the observed four-point MovePatternPoint contract."""

import math
from copy import deepcopy
from itertools import permutations

from .scene.snapshots import resolve_ref, snapshot_hash
from .shared.pattern_dimension import TOLERANCE, coordinate, point_geometry, validate_polygon


def dimensions(edit):
    width, height = coordinate(edit['width_mm']), coordinate(edit['height_mm'])
    if min(width, height) <= TOLERANCE:
        raise ValueError('DIMENSION_SIZE_INVALID')
    return width, height


def points_match(actual, expected):
    if type(actual) is not list or len(actual) != len(expected):
        return False
    try:
        return all(
            len(a) == 2
            and all(type(x) in (int, float) and math.isfinite(x) for x in a)
            and math.dist(a, b) <= TOLERANCE
            for a, b in zip(actual, expected, strict=False)
        )
    except (TypeError, ValueError):
        return False


def compile_moves(points, edit):
    """Scale around the observed lower bounds; prevalidate every intermediate polygon.

    The 20-unit delta belongs to the existing SDK readback adapter. It is not a
    maximum requested resize: larger resizes are lowered to additional moves.
    """
    width, height = dimensions(edit)
    points = [[coordinate(x), coordinate(y)] for x, y in points]
    validate_polygon(points)
    minimum = [min(p[a] for p in points) for a in (0, 1)]
    size = [max(p[a] for p in points) - minimum[a] for a in (0, 1)]
    if min(size) <= TOLERANCE:
        raise ValueError('DIMENSION_DEGENERATE_OUTLINE')
    final = [
        [
            coordinate(minimum[a] + (p[a] - minimum[a]) * target / size[a])
            for a, target in enumerate((width, height))
        ]
        for p in points
    ]
    validate_polygon(final)
    distance = max(math.dist(a, b) for a, b in zip(points, final, strict=False))
    rounds = max(1, math.ceil(distance / 19.0))
    # Bound the serialized plan size, not repair authority or execution attempts.
    if rounds * 4 > 4096:
        raise ValueError('DIMENSION_PLAN_SIZE_LIMIT')
    current, moves = deepcopy(points), []
    for round_index in range(1, rounds + 1):
        desired = [
            [a + (b - a) * round_index / rounds for a, b in zip(start, end, strict=False)]
            for start, end in zip(points, final, strict=False)
        ]
        pending = [i for i in range(4) if math.dist(current[i], desired[i]) > TOLERANCE]
        for order in permutations(pending):
            candidate, batch = deepcopy(current), []
            try:
                for index in order:
                    before = deepcopy(candidate)
                    candidate[index] = desired[index]
                    validate_polygon(candidate)
                    if math.dist(before[index], candidate[index]) > 20.0:
                        raise ValueError('DIMENSION_MOVE_OUTSIDE_BOUNDED_DELTA')
                    batch.append(
                        {
                            'point_index': index,
                            'position_mm': list(desired[index]),
                            'before_points': before,
                            'after_points': deepcopy(candidate),
                        }
                    )
            except ValueError:
                continue
            current, moves = candidate, moves + batch
            break
        else:
            raise ValueError('DIMENSION_INTERMEDIATE_OUTLINE_UNSUPPORTED')
    if not points_match(current, final):
        raise ValueError('DIMENSION_TARGET_NOT_REACHED')
    return moves


def observe_target(session, ref):
    from .geometry_inspection import inspect_pattern_geometry

    observed = inspect_pattern_geometry(session, ref)
    if observed['unit_binding']['unit'] != 'mm':
        raise ValueError('DIMENSION_NATIVE_UNIT_UNQUALIFIED')
    row = resolve_ref(observed['snapshot'], ref)
    geometry = point_geometry(
        observed['raw_responses']['input_information'],
        observed['raw_responses']['line_information'],
        row['index'],
        row['name'],
    )
    from .shared.codec import digest

    return {
        **row,
        'dimension_points': geometry['points'],
        'dimension_input_sha256': digest(observed['raw_responses']['input_information']),
        'dimension_snapshot_sha256': snapshot_hash(observed['snapshot']),
        'dimension_receipts': observed['native_receipts'],
    }


def observe_plan_geometry(session, edits, snapshot):
    result = {}
    for edit in edits:
        if edit['kind'] != 'resize':
            continue
        ref = edit['pattern_ref']
        observed = observe_target(session, ref)
        if observed['dimension_snapshot_sha256'] != snapshot_hash(snapshot):
            raise ValueError('DIMENSION_SEAL_TARGET_STALE')
        result[ref] = {
            'points': observed['dimension_points'],
            'unit': 'mm',
            'snapshot_sha256': observed['dimension_snapshot_sha256'],
            'receipts': observed['dimension_receipts'],
        }
    return result


def execute_move(session, step, checkpoint, observed):
    from .pattern_dimension import CAPABILITY

    if not points_match(observed.get('dimension_points'), step['before_points']):
        raise ValueError('DIMENSION_GEOMETRY_STALE')
    action = step['action']
    operation = {
        'kind': 'api',
        'capability_id': CAPABILITY,
        'module': 'pattern_api',
        'function': 'MovePatternPoint',
        'workflow': None,
        'args': [observed['index'], action['point_index'], *action['position_mm']],
        'kwargs': {},
    }
    return session.call_recipe_operation(
        operation,
        checkpoint=checkpoint,
        timeout=120,
        expected_input_sha256=observed['dimension_input_sha256'],
    )
