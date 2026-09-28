"""P04: measure what a bounded simulation did to the cloth, from the host own XYZ.

The Simulate boolean and the completed-step contract say a solver call ran and how many steps
it ran; they do not say the cloth moved, how far, or whether it came to rest. This adapter
reads the host complete cloth vertex positions through the reviewed GetClothPositions binding
(whose same-call postcondition returns both arrays and their stability), runs the requested
bounded steps in equal chunks, and reads again after every chunk. The measured trajectory is
the evidence: equal chunks make per-chunk displacements comparable, the two reads taken before
the first chunk are the no-simulation control, and the run reports settled only when the cloth
moved at all and the last chunk produced byte-identical positions - a rest state that was
measured, not a threshold picked in advance. Units, topology and temporal vertex identity are
not established here and stay declared as limits of this observation.
"""
from .adapters.simulation import completed_step_count, settled_result
from .cloth_geometry import parse_cloth_coordinates
from .shared.codec import digest

CLOTH_CAPABILITY = 'api.utility_api.GetClothPositions'
SIMULATE_CAPABILITY = 'api.utility_api.Simulate'
CLOTH_POSTCONDITIONS = ['cloth_positions_sampled']
#: Equal chunks keep the per-chunk displacement comparable; four chunks are enough to see the
#: cloth move and then stop inside one already-declared step budget.
MAX_CHUNKS = 4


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


def _displacement(before, after):
    """Largest per-vertex coordinate change between two reads of the same array shape."""
    if len(before) != len(after):
        raise ValueError('SETTLING_CLOTH_VERTEX_COUNT_CHANGED')
    return max((max(abs(left - right) for left, right in zip(row_before, row_after))
                for row_before, row_after in zip(before, after)), default=0.0)


def _chunk_sizes(steps):
    count = min(MAX_CHUNKS, steps)
    base, extra = divmod(steps, count)
    return [base + (1 if index < extra else 0) for index in range(count)]


def observe_settling(session, *, steps, timeout=120, on_receipt=None, cancel=lambda: False):
    """Run bounded solver steps and sample the cloth between equal chunks.

    Refuses before any step when the reviewed cloth read is not installed or when the cloth is
    already moving on its own between two reads: a document whose cloth changes without our
    steps cannot attribute motion to this run.
    """
    binding = session.bridge.bindings.get(CLOTH_CAPABILITY) or {}
    if (binding.get('required_postconditions') != CLOTH_POSTCONDITIONS
            or binding.get('effects') != ['scene_read']):
        raise ValueError('SETTLING_CLOTH_BINDING_REQUIRED')
    simulate = session.bridge.bindings.get(SIMULATE_CAPABILITY) or {}
    maximum = simulate.get('max_call_steps')
    if type(steps) is not int or type(maximum) is not int or not 1 <= steps <= maximum:
        raise ValueError('SETTLING_STEPS_OUT_OF_BOUNDS')
    baseline = _positions(session, timeout=timeout, on_receipt=on_receipt)
    control = _positions(session, timeout=timeout, expected_count=len(baseline.after),
                         on_receipt=on_receipt)
    control_displacement = _displacement(baseline.after, control.after)
    if control_displacement != 0.0:
        raise ValueError('SETTLING_CLOTH_MOVING_BEFORE_SIMULATION')
    previous, trajectory, chunks = control.after, [], []
    completed_total = 0
    for size in _chunk_sizes(steps):
        if cancel():
            raise ValueError('SETTLING_CANCELLED')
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
        displacement = _displacement(previous, sampled.after)
        trajectory.append(displacement)
        chunks.append({'requested_steps': size, 'completed_steps': completed, 'result': result,
                       'displacement': displacement,
                       'positions_sha256': sampled.positions_sha256})
        previous = sampled.after
    moved = any(displacement > 0.0 for displacement in trajectory)
    fixed_point = bool(trajectory) and trajectory[-1] == 0.0
    observation = {'adapter': 'cloth_settling_trajectory', 'steps': steps,
                   'completed_steps': completed_total, 'chunk_count': len(trajectory),
                   'vertex_count': len(previous), 'coordinate_count': len(previous) * 3,
                   'displacement_per_chunk': trajectory, 'total_displacement': max(trajectory),
                   'moved': moved, 'fixed_point_reached': fixed_point,
                   'settled': bool(moved and fixed_point),
                   'negative_control': {'reads': 2, 'displacement': control_displacement,
                                        'scope': 'two cloth reads with no solver call in between'},
                   'chunks': chunks}
    observation['scope'] = ('bounded solver steps with the host complete cloth XYZ read between '
                            'equal chunks; unit scale, topology and temporal vertex identity are '
                            'not verified and no cache, frame or recorded time sample is claimed')
    observation['evidence_id'] = digest({key: value for key, value in observation.items()
                                        if key != 'chunks'})
    return observation
