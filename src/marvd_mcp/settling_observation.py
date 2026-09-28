"""P04: measure what a bounded simulation did to the cloth, from the host own XYZ.

The Simulate boolean and the completed-step contract say a solver call ran and how many steps
it ran; they do not say the cloth moved, how far, or whether it came to rest. This module keeps
two results apart:

``observe_settling`` is the raw observation. It reads the host complete cloth vertex positions
through the reviewed GetClothPositions binding (three no-solver reads as the no-op control), runs
the requested bounded steps in up to four chunks and reads again after every chunk. It reports
array differences of the same array index between reads - never a physical claim: the per-
coordinate L-infinity difference, the largest per-index Euclidean difference, the net change from
the first to the last read, and whether the last chunk left the array byte-identical
(``fixed_point_observed``). Chunk sizes are reported per chunk; chunks of different sizes are not
compared as rates.

``calibrate_settling`` decides the physical claim. It needs the same-state cloth/OBJ pairs taken
before and after the observation (``cloth_geometry.acquire_cloth_obj_pair``): the native array
order must reproduce the exported OBJ vertices at both ends with identical faces (array index =
mesh vertex, stable in time), the mesh area in native units must identify millimetres against the
read-back pattern areas, and the rest tolerance is the measured no-op noise or the float32
resolution of the coordinates, whichever is larger - never a value picked from a failing run.
Only then can ``settling_verified`` be true: the cloth moved beyond that resolution and the last
two equal-size chunks both stayed within it. Solver time is counted in steps; no host wall clock is
used as solver time, so no velocity is reported.
"""
import math
from pathlib import Path

from .adapters.simulation import completed_step_count, settled_result
from .cloth_geometry import parse_cloth_coordinates
from .shared.codec import digest

CLOTH_CAPABILITY = 'api.utility_api.GetClothPositions'
SIMULATE_CAPABILITY = 'api.utility_api.Simulate'
CLOTH_POSTCONDITIONS = ['cloth_positions_sampled']
#: At most four chunks inside one already-declared step budget: enough to see the cloth move and
#: then stop. With steps divisible by four the chunks are equal; otherwise sizes differ and are
#: reported as such.
MAX_CHUNKS = 4
NOOP_READS = 3
DIFFERENCE_METRIC = ('per array index; linf = largest absolute coordinate difference, '
                     'max_vertex_l2 = largest Euclidean difference of one index, in native array units')
#: Candidate native length units and their size in millimetres, for unit identification by area.
UNIT_MM = {'mm': 1.0, 'cm': 10.0, 'inch': 25.4, 'm': 1000.0}


def _positions(session, *, timeout, expected_count=None, on_receipt=None):
    operation = {'kind': 'api', 'capability_id': CLOTH_CAPABILITY, 'module': 'utility_api',
                 'function': 'GetClothPositions', 'workflow': None, 'args': [[]], 'kwargs': {}}
    result = session.call(operation, timeout=timeout)
    if on_receipt is not None:
        on_receipt(result)
    parsed = parse_cloth_coordinates(result)
    if not parsed.read_stable:
        raise ValueError('SETTLING_CLOTH_READ_UNSTABLE')
    if expected_count is not None and len(parsed.after) != expected_count:
        raise ValueError('SETTLING_CLOTH_VERTEX_COUNT_CHANGED')
    return parsed


def array_difference(before, after):
    """Same-index differences between two reads; a raw array measure, not a physical one."""
    if len(before) != len(after):
        raise ValueError('SETTLING_CLOTH_VERTEX_COUNT_CHANGED')
    linf = l2 = 0.0
    for row_before, row_after in zip(before, after):
        deltas = [abs(left - right) for left, right in zip(row_before, row_after)]
        linf = max(linf, *deltas)
        l2 = max(l2, math.sqrt(sum(d * d for d in deltas)))
    return {'linf': linf, 'max_vertex_l2': l2}


def _chunk_sizes(steps):
    count = min(MAX_CHUNKS, steps)
    base, extra = divmod(steps, count)
    return [base + (1 if index < extra else 0) for index in range(count)]


def observe_settling(session, *, steps, timeout=120, on_receipt=None, cancel=lambda: False):
    """Run bounded solver steps and sample the cloth after every chunk (raw observation).

    Refuses before any step when the reviewed cloth read is not installed. When the no-op reads
    already differ, no step runs and the differences are returned as measured: motion that our
    steps did not cause cannot be attributed to this run, and nonzero read noise is not native
    motion either. A cancel between chunks returns the chunks that completed; it never restores.
    """
    binding = session.bridge.bindings.get(CLOTH_CAPABILITY) or {}
    if (binding.get('required_postconditions') != CLOTH_POSTCONDITIONS
            or binding.get('effects') != ['scene_read']):
        raise ValueError('SETTLING_CLOTH_BINDING_REQUIRED')
    simulate = session.bridge.bindings.get(SIMULATE_CAPABILITY) or {}
    maximum = simulate.get('max_call_steps')
    if type(steps) is not int or type(maximum) is not int or not 1 <= steps <= maximum:
        raise ValueError('SETTLING_STEPS_OUT_OF_BOUNDS')
    reads = [_positions(session, timeout=timeout, on_receipt=on_receipt)]
    for _ in range(NOOP_READS - 1):
        reads.append(_positions(session, timeout=timeout, expected_count=len(reads[0].after),
                                on_receipt=on_receipt))
    noop = [array_difference(a.after, b.after) for a, b in zip(reads, reads[1:])]
    baseline = reads[-1].after
    observation = {'adapter': 'cloth_settling_trajectory', 'requested_steps': steps,
                   'max_call_steps': maximum, 'difference_metric': DIFFERENCE_METRIC,
                   'vertex_count': len(baseline), 'coordinate_count': len(baseline) * 3,
                   'noop_control': {'reads': NOOP_READS, 'differences': noop,
                                    'noise_linf': max(d['linf'] for d in noop),
                                    'scope': 'consecutive cloth reads with no solver call in between'},
                   'baseline_positions_xyz': [list(v) for v in baseline],
                   'baseline_positions_sha256': reads[-1].positions_sha256,
                   'time_unit': 'solver_steps', 'chunks': []}
    if observation['noop_control']['noise_linf'] != 0.0:
        observation.update(status='refused_noop_reads_differ', completed_steps=0)
        return _seal(observation, baseline)
    previous, completed_total, status = baseline, 0, 'completed'
    for size in _chunk_sizes(steps):
        if cancel():
            status = 'cancelled'
            break
        operation = {'kind': 'api', 'capability_id': SIMULATE_CAPABILITY, 'module': 'utility_api',
                     'function': 'Simulate', 'workflow': None, 'args': [size], 'kwargs': {}}
        result = session.call(operation, timeout=timeout,
                              observed_preconditions=('simulation_preconditions_observed',))
        if on_receipt is not None:
            on_receipt(result)
        if not settled_result(result):
            raise ValueError('SETTLING_SIMULATE_UNSETTLED')
        completed = completed_step_count(result, size)
        if completed != size:
            raise ValueError('SETTLING_COMPLETED_STEPS_UNOBSERVED')
        completed_total += completed
        sampled = _positions(session, timeout=timeout, expected_count=len(previous),
                             on_receipt=on_receipt)
        difference = array_difference(previous, sampled.after)
        observation['chunks'].append({'requested_steps': size, 'completed_steps': completed,
            'result': result, 'difference': difference,
            'identical_to_previous': sampled.after == previous,
            'positions_sha256': sampled.positions_sha256})
        previous = sampled.after
    observation['status'] = status
    observation['completed_steps'] = completed_total
    return _seal(observation, previous)


def _seal(observation, final):
    chunks = observation['chunks']
    observation['chunk_steps'] = [chunk['requested_steps'] for chunk in chunks]
    observation['equal_chunks'] = len(set(observation['chunk_steps'])) <= 1
    observation['final_positions_xyz'] = [list(v) for v in final]
    net = array_difference([tuple(v) for v in observation['baseline_positions_xyz']], final)
    observation['net_difference'] = net
    observation['max_chunk_difference'] = {
        'linf': max((c['difference']['linf'] for c in chunks), default=0.0),
        'max_vertex_l2': max((c['difference']['max_vertex_l2'] for c in chunks), default=0.0)}
    observation['array_changed'] = any(not c['identical_to_previous'] for c in chunks)
    # Raw array statement only: the last chunk left the same bytes. Not a physical rest claim.
    observation['fixed_point_observed'] = bool(chunks) and chunks[-1]['identical_to_previous']
    observation['scope'] = ('bounded solver steps with the host complete cloth XYZ read after every '
                            'chunk; differences are same-index array differences in native units; '
                            'physical settling is decided only by calibrate_settling')
    observation['evidence_id'] = digest({key: value for key, value in observation.items()
                                        if key not in {'chunks', 'baseline_positions_xyz',
                                                       'final_positions_xyz'}})
    return observation


def _obj_quantum(path):
    """Half of the last printed decimal of the OBJ vertex lines: the export's own resolution."""
    decimals = 0
    with Path(path).open(encoding='utf-8', errors='replace') as stream:
        for line in stream:
            if line.startswith('v '):
                for token in line.split()[1:4]:
                    if '.' in token:
                        decimals = max(decimals, len(token.split('.')[1].rstrip('\n')))
    return 0.5 * 10.0 ** -decimals if decimals else None


def _float32_quantum(rows):
    """Resolution of the coordinates when every value is float32-exact, else None."""
    import struct
    largest = 0.0
    for row in rows:
        for value in row:
            if struct.unpack('f', struct.pack('f', value))[0] != value:
                return None
            largest = max(largest, abs(value))
    if largest == 0.0:
        return 0.0
    exponent = math.frexp(largest)[1]
    return 2.0 ** (exponent - 24)


def order_correspondence(native, mesh, quantum):
    """Does native array index i reproduce OBJ vertex i under one scale? Returns the fit."""
    vertices = mesh['vertices']
    if len(native) != len(vertices) or quantum is None:
        return {'verified': False, 'reason': 'VERTEX_COUNT_OR_OBJ_RESOLUTION_UNAVAILABLE',
                'native_count': len(native), 'obj_count': len(vertices)}
    dot = sum(n * o for nr, orow in zip(native, vertices) for n, o in zip(nr, orow))
    norm = sum(o * o for orow in vertices for o in orow)
    if norm == 0.0:
        return {'verified': False, 'reason': 'OBJ_DEGENERATE'}
    scale = dot / norm
    residual = max(abs(n - scale * o) for nr, orow in zip(native, vertices) for n, o in zip(nr, orow))
    native_quantum = _float32_quantum(native) or 0.0
    bound = abs(scale) * quantum + native_quantum
    return {'verified': residual <= bound, 'scale_native_per_obj_unit': scale, 'residual': residual,
            'residual_bound': bound, 'obj_quantum': quantum,
            'reason': None if residual <= bound else 'NATIVE_ORDER_DOES_NOT_REPRODUCE_OBJ'}


def mesh_area(positions, faces):
    total = 0.0
    for face in faces:
        indices = [(corner[0] if isinstance(corner, (list, tuple)) else corner) for corner in face]
        origin = positions[indices[0]]
        for left, right in zip(indices[1:], indices[2:]):
            a = [positions[left][k] - origin[k] for k in range(3)]
            b = [positions[right][k] - origin[k] for k in range(3)]
            cross = (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])
            total += 0.5 * math.sqrt(sum(c * c for c in cross))
    return total


def identify_unit(area_native, expected_area_mm2):
    """The candidate unit whose area ratio is nearest in log space, if it is unambiguous.

    A candidate is accepted only inside the half log-distance to its nearest other candidate, so
    the decision follows from the unit set itself, not from a tolerance chosen after a run.
    """
    if area_native <= 0.0 or expected_area_mm2 <= 0.0:
        return {'unit': None, 'reason': 'AREA_UNOBSERVED'}
    ratio = area_native / expected_area_mm2  # 1 for mm, 1/100 for cm, ...
    scores = {unit: abs(math.log(ratio * size * size)) for unit, size in UNIT_MM.items()}
    unit = min(scores, key=scores.get)
    others = [abs(math.log((UNIT_MM[unit] / size) ** 2)) for other, size in UNIT_MM.items() if other != unit]
    accepted = scores[unit] < 0.5 * min(others)
    return {'unit': unit if accepted else None, 'area_native': area_native,
            'expected_area_mm2': expected_area_mm2, 'area_ratio_mm': ratio * UNIT_MM[unit] ** 2,
            'reason': None if accepted else 'UNIT_AMBIGUOUS'}


def calibrate_settling(observation, before_pair, after_pair, *, expected_area_mm2):
    """Decide the physical claim from verified correspondence, units and resolution."""
    limits = []
    result = {'adapter': 'cloth_settling_calibration', 'observation_id': observation['evidence_id']}
    baseline = [tuple(v) for v in observation['baseline_positions_xyz']]
    final = [tuple(v) for v in observation['final_positions_xyz']]
    tied = (before_pair is not None and after_pair is not None
            and [tuple(v) for v in before_pair['native_positions_xyz']] == baseline
            and [tuple(v) for v in after_pair['native_positions_xyz']] == final)
    result['pairs_bracket_observation'] = tied
    if not tied:
        limits.append('SETTLING_PAIRS_DO_NOT_BRACKET_OBSERVATION')
    correspondence = {}
    for label, pair in (('before', before_pair), ('after', after_pair)):
        if pair is None:
            correspondence[label] = {'verified': False, 'reason': 'PAIR_UNAVAILABLE'}
            continue
        mesh = pair['export_geometry']['mesh']
        quantum = _obj_quantum(mesh['artifact']['path'])
        correspondence[label] = order_correspondence(
            [tuple(v) for v in pair['native_positions_xyz']], mesh, quantum)
    result['correspondence'] = correspondence
    faces_equal = (before_pair is not None and after_pair is not None
                   and before_pair['export_geometry']['mesh']['faces']
                   == after_pair['export_geometry']['mesh']['faces'])
    order_verified = all(c.get('verified') for c in correspondence.values()) and faces_equal
    result['array_index_is_mesh_vertex'] = order_verified
    result['temporal_vertex_identity'] = order_verified and tied
    if not order_verified:
        limits.append('SETTLING_VERTEX_CORRESPONDENCE_UNVERIFIED')
    unit = {'unit': None, 'reason': 'CORRESPONDENCE_REQUIRED'}
    if order_verified:
        unit = identify_unit(mesh_area(baseline, before_pair['export_geometry']['mesh']['faces']),
                             expected_area_mm2)
    result['unit'] = unit
    if unit.get('unit') != 'mm':
        limits.append('SETTLING_NATIVE_UNIT_NOT_IDENTIFIED_AS_MM')
    noise = observation['noop_control']['noise_linf']
    quantum = _float32_quantum(baseline + final)
    tolerance = max(noise, quantum or 0.0)
    result['rest_tolerance'] = {'value': tolerance, 'noise_linf': noise, 'float32_quantum': quantum,
                                'unit': unit.get('unit'), 'metric': 'linf'}
    chunks = observation['chunks']
    last_two = chunks[-2:]
    rest = (len(last_two) == 2 and last_two[0]['requested_steps'] == last_two[1]['requested_steps']
            and all(c['difference']['linf'] <= tolerance for c in last_two))
    moved = observation['net_difference']['linf'] > tolerance or any(
        c['difference']['linf'] > tolerance for c in chunks)
    result.update(moved_beyond_resolution=moved, rest_in_last_two_equal_chunks=rest)
    if observation.get('status') != 'completed':
        limits.append('SETTLING_OBSERVATION_' + str(observation.get('status')).upper())
    if not moved:
        limits.append('SETTLING_NO_MOTION_BEYOND_RESOLUTION')
    if not rest:
        limits.append('SETTLING_REST_NOT_OBSERVED_IN_LAST_TWO_EQUAL_CHUNKS')
    result['settling_verified'] = not limits
    result['limits'] = limits
    result['scope'] = ('two panels on the owned fixture, steps as solver time; no velocity, '
                       'collision or garment-fit claim')
    result['evidence_id'] = digest(result)
    return result
