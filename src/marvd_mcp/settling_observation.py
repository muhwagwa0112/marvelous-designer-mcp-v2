"""P04: measure what a bounded simulation did to the cloth, from host-produced geometry.

The Simulate boolean and the completed-step contract say a solver call ran and how many steps
it ran; they do not say the cloth moved, how far, or whether it came to rest. This module keeps
two results apart:

``observe_settling`` is the raw observation. It takes a *sampler* that returns the complete garment
vertex positions and connectivity of the current state, takes two samples with no solver call as
the no-op control, runs the requested bounded steps in up to four chunks and samples after every
chunk. It reports same-index array differences between samples - the per-coordinate L-infinity
difference, the largest per-index Euclidean difference, the net change first -> last - and whether
the last chunk left the array identical (``fixed_point_observed``). Chunk sizes are reported per
chunk; chunks of different sizes are not compared as rates.

Measured r40 (2026-09-29): ``utility_api.GetClothPositions(arg0: List[float]) -> None`` is an
output-list getter, and through pybind11 a Python list reaches it as a converted copy; the host
filled nothing the caller could read (``coordinate_count 0``). The production sampler is therefore
the installed garment OBJ export (``simulation_geometry.NativeObjGeometryObserver``): every sample
is an authenticated native export read back from its signed bytes, bound to the Simulate receipt
that preceded it.

``calibrate_settling`` decides the physical claim. Every sample must carry the same vertex count
and ordered faces (the same mesh indexing, so index i is the same vertex in every sample), the
mesh area in sample units must identify one length unit against the read-back pattern areas, and
the rest tolerance is the measured no-op noise or the sampler's printed resolution, converted to
millimetres, whichever is larger. Only then can ``settling_verified`` be true: the cloth moved
beyond that resolution and the last two equal-size chunks both stayed within it. Solver time is
counted in steps; no host wall clock is used as solver time, so no velocity is reported.
"""

import math
from copy import deepcopy
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .adapters.simulation import completed_step_count, settled_result
from .shared.codec import digest

SIMULATE_CAPABILITY = 'api.utility_api.Simulate'
#: At most four chunks inside one already-declared step budget: enough to see the cloth move and
#: then stop. With steps divisible by four the chunks are equal; otherwise sizes differ and are
#: reported as such.
MAX_CHUNKS = 4
NOOP_SAMPLES = 2
#: The sampler's own limit (NativeObjGeometryObserver keeps at most 16 samples) minus the no-op
#: control: the largest finite chunk recipe one observation can sample.
MAX_SAMPLED_CHUNKS = 14
DIFFERENCE_METRIC = (
    'per array index; linf = largest absolute coordinate difference, '
    'max_vertex_l2 = largest Euclidean difference of one index, in sample units'
)
#: Candidate length units and their size in millimetres, for unit identification by area.
UNIT_MM = {'mm': 1.0, 'cm': 10.0, 'inch': 25.4, 'm': 1000.0}


class ConvergenceTracker:
    """Canonical-mm geometry plus strain/contact changes over declared real intervals.

    Stability is independent of fit. Samples are admitted by the owning runtime;
    topology, document, receipt and temporal correspondence remain mandatory here.
    """

    def __init__(self, policy):
        required = {'minimum_interval_seconds', 'displacement_mm', 'metric_deltas', 'consecutive'}
        if not isinstance(policy, dict) or set(policy) != required:
            raise ValueError('CONVERGENCE_POLICY_REQUIRED')
        if type(policy['consecutive']) is not int or policy['consecutive'] < 2:
            raise ValueError('CONVERGENCE_CONSECUTIVE_INVALID')
        limits = [policy['minimum_interval_seconds'], policy['displacement_mm']]
        changes = policy['metric_deltas']
        if not isinstance(changes, dict) or not changes:
            raise ValueError('CONVERGENCE_STRAIN_CONTACT_METRICS_REQUIRED')
        limits += list(changes.values())
        if any(type(v) not in (int, float) or not math.isfinite(v) or v < 0 for v in limits):
            raise ValueError('CONVERGENCE_LIMIT_INVALID')
        if policy['minimum_interval_seconds'] <= 0:
            raise ValueError('CONVERGENCE_INTERVAL_REQUIRED')
        self.policy = deepcopy(policy)
        self.reset()

    def reset(self):
        self.before, self.consecutive = None, 0

    def append(self, observation):
        unknown = {'converged': None, 'reason_code': 'CONVERGENCE_OBSERVATION_UNAVAILABLE'}
        sample = observation.get('convergence', {})
        metrics = {
            row.get('name'): row for row in observation.get('quality', {}).get('metrics', [])
        }
        try:
            positions = sample['positions_mm']
            material_route = (
                sample.get('temporal_identity_route') == 'qualified_material_coordinates_v1'
            )
            artifact_route = sample.get('observation_contract') == 'garment_artifact_convergence_v2'
            if artifact_route:
                from .garment_sample_identity import validate_artifact_sample

                identity = validate_artifact_sample(sample.get('sample_identity'))
                if (
                    not material_route
                    or sample.get('live_repair_authority') is not False
                    or sample.get('claim_scope')
                    != 'material_displacement_between_serialized_artifacts'
                    or identity['document_instance'] != sample.get('document_instance')
                    or identity['sample_id'] != sample.get('sample_id')
                ):
                    raise ValueError('CONVERGENCE_ARTIFACT_SCOPE_UNQUALIFIED')
            if (
                not sample.get('source_receipts')
                or not sample.get('topology_sha256')
                or not sample.get('sample_id')
                or not sample.get('document_id')
                or not artifact_route
                and type(sample.get('document_epoch')) is not int
                or type(sample.get('completed_steps')) is not int
                or not positions
                or len(positions) > 1_000_000
                or any(
                    len(row) != 3
                    or any(type(v) not in (int, float) or not math.isfinite(v) for v in row)
                    for row in positions
                )
            ):
                raise ValueError('CONVERGENCE_GEOMETRY_UNQUALIFIED')
            if material_route and (
                not sample.get('material_sample_domain_sha256')
                or sample.get('material_sample_domain_sha256')
                != sample.get('temporal_correspondence_sha256')
            ):
                raise ValueError('CONVERGENCE_MATERIAL_DOMAIN_UNQUALIFIED')
            timestamp = sample['observed_monotonic']
            if type(timestamp) not in (float, int) or not math.isfinite(timestamp):
                raise ValueError('CONVERGENCE_TIME_UNOBSERVED')
            for name in self.policy['metric_deltas']:
                row = metrics.get(name, {})
                if (
                    row.get('availability') != 'observed'
                    or not row.get('source_receipts')
                    or row.get('coverage') != 1
                    or type(row.get('value')) not in (int, float)
                    or not math.isfinite(row['value'])
                ):
                    raise ValueError('CONVERGENCE_STRAIN_CONTACT_UNOBSERVED')
            previous = self.before
            if previous is None:
                self.before = (deepcopy(sample), deepcopy(metrics))
                return {'converged': False, 'reason_code': 'CONVERGENCE_BASELINE_ONLY'}
            prior, prior_metrics = previous
            identity_keys = (
                ('document_id', 'document_instance')
                if artifact_route
                else (
                    ('document_id', 'document_epoch')
                    if material_route
                    else ('document_id', 'document_epoch', 'topology_sha256')
                )
            )
            if (
                any(sample[key] != prior[key] for key in identity_keys)
                or artifact_route
                != (prior.get('observation_contract') == 'garment_artifact_convergence_v2')
                or material_route
                != (prior.get('temporal_identity_route') == 'qualified_material_coordinates_v1')
                or material_route
                and sample['material_sample_domain_sha256']
                != prior.get('material_sample_domain_sha256')
                or len(positions) != len(prior['positions_mm'])
                or sample['sample_id'] == prior['sample_id']
                or sample['completed_steps'] <= prior['completed_steps']
            ):
                raise ValueError('CONVERGENCE_CORRESPONDENCE_CHANGED')
            elapsed = timestamp - prior['observed_monotonic']
            if elapsed < self.policy['minimum_interval_seconds']:
                return {
                    'converged': False,
                    'reason_code': 'CONVERGENCE_INTERVAL_TOO_SHORT',
                    'elapsed_seconds': elapsed,
                }
            displacement = max(
                math.dist(a, b) for a, b in zip(positions, prior['positions_mm'], strict=True)
            )
            changes = {
                name: abs(metrics[name]['value'] - prior_metrics[name]['value'])
                for name in self.policy['metric_deltas']
            }
            stable = displacement <= self.policy['displacement_mm'] and all(
                changes[name] <= limit for name, limit in self.policy['metric_deltas'].items()
            )
            self.consecutive = self.consecutive + 1 if stable else 0
            self.before = (deepcopy(sample), deepcopy(metrics))
            return {
                'converged': self.consecutive >= self.policy['consecutive'],
                'claim_scope': sample.get('claim_scope', 'legacy_epoch_bound_observation'),
                'live_repair_authority': sample.get('live_repair_authority') is True,
                'displacement_mm': displacement,
                'metric_changes': changes,
                'elapsed_seconds': elapsed,
                'consecutive': self.consecutive,
                'reason_code': None if stable else 'CONVERGENCE_CHANGING',
            }
        except (ValueError, KeyError, TypeError) as error:
            self.reset()
            return {**unknown, 'reason_code': str(error)}


def array_difference(before, after):
    """Same-index differences between two samples; a raw array measure, not a physical one."""
    if len(before) != len(after):
        raise ValueError('SETTLING_VERTEX_COUNT_CHANGED')
    linf = l2 = 0.0
    for row_before, row_after in zip(before, after, strict=True):
        deltas = [abs(left - right) for left, right in zip(row_before, row_after, strict=True)]
        linf = max(linf, *deltas)
        l2 = max(l2, math.sqrt(sum(d * d for d in deltas)))
    return {'linf': linf, 'max_vertex_l2': l2}


def _chunk_sizes(steps, chunk_steps=None):
    if chunk_steps is not None:
        return [chunk_steps] * (steps // chunk_steps)
    count = min(MAX_CHUNKS, steps)
    base, extra = divmod(steps, count)
    return [base + (1 if index < extra else 0) for index in range(count)]


def chunk_plan_valid(steps, chunk_steps, maximum):
    """A finite, declared recipe: equal chunks each within the per-call bound."""
    if type(steps) is not int or type(maximum) is not int or steps < 1:
        return False
    if chunk_steps is None:
        return steps <= maximum
    return (
        type(chunk_steps) is int
        and 1 <= chunk_steps <= maximum
        and steps % chunk_steps == 0
        and 1 <= steps // chunk_steps <= MAX_SAMPLED_CHUNKS
    )


def _sample_record(sample):
    if any(
        type(row) not in (list, tuple)
        or len(row) != 3
        or any(type(value) not in (int, float) or not math.isfinite(value) for value in row)
        for row in sample['positions']
    ):
        raise ValueError('SETTLING_SAMPLE_COORDINATES_INVALID')
    positions = [tuple(float(c) for c in row) for row in sample['positions']]
    if not positions:
        raise ValueError('SETTLING_SAMPLE_EMPTY')
    return positions, {
        key: sample.get(key)
        for key in (
            'evidence_id',
            'topology_sha256',
            'vertex_count',
            'artifact',
            'request_id',
            'simulation_request_id',
            'quantum',
        )
    }


def observe_settling(
    session, *, steps, sample, chunk_steps=None, timeout=120, on_receipt=None, cancel=lambda: False
):
    """Run bounded solver steps and sample the garment after every chunk (raw observation).

    ``sample(simulation_request_id_or_None)`` returns ``positions`` (complete vertex XYZ),
    ``faces``, ``topology_sha256`` and ``quantum`` (the sample's own coordinate resolution). When
    the no-op samples already differ, no step runs and the differences are returned as measured.
    A cancel between chunks returns the chunks that completed; it never restores.

    ``chunk_steps`` declares an explicit recipe of equal chunks (each within the per-call bound,
    at most MAX_SAMPLED_CHUNKS of them); without it the steps must fit one call's bound and are
    split into up to four chunks.
    """
    simulate = session.bridge.bindings.get(SIMULATE_CAPABILITY) or {}
    maximum = simulate.get('max_call_steps')
    if (
        type(steps) is bool
        or type(chunk_steps) is bool
        or not chunk_plan_valid(steps, chunk_steps, maximum)
    ):
        raise ValueError('SETTLING_STEPS_OUT_OF_BOUNDS')
    first = sample(None)
    baseline, record = _sample_record(first)
    records, noop = [record], []
    previous = baseline
    for _ in range(NOOP_SAMPLES - 1):
        positions, record = _sample_record(sample(None))
        noop.append(array_difference(previous, positions))
        records.append(record)
        previous = positions
    observation = {
        'adapter': 'garment_settling_trajectory',
        'requested_steps': steps,
        'declared_chunk_steps': chunk_steps,
        'max_call_steps': maximum,
        'difference_metric': DIFFERENCE_METRIC,
        'vertex_count': len(baseline),
        'coordinate_count': len(baseline) * 3,
        'faces': [list(face) for face in first['faces']],
        'sample_quantum': first.get('quantum'),
        'noop_control': {
            'samples': NOOP_SAMPLES,
            'differences': noop,
            'noise_linf': max(d['linf'] for d in noop),
            'scope': 'consecutive samples with no solver call in between',
        },
        'baseline_positions_xyz': [list(v) for v in previous],
        'time_unit': 'solver_steps',
        'samples': records,
        'chunks': [],
    }
    if observation['noop_control']['noise_linf'] != 0.0:
        observation.update(status='refused_noop_samples_differ', completed_steps=0)
        return _seal(observation, previous)
    completed_total, status = 0, 'completed'
    for size in _chunk_sizes(steps, chunk_steps):
        if cancel():
            status = 'cancelled'
            break
        operation = {
            'kind': 'api',
            'capability_id': SIMULATE_CAPABILITY,
            'module': 'utility_api',
            'function': 'Simulate',
            'workflow': None,
            'args': [size],
            'kwargs': {},
        }
        result = session.call(
            operation,
            timeout=timeout,
            observed_preconditions=('simulation_preconditions_observed',),
        )
        if on_receipt is not None:
            on_receipt(result)
        if not settled_result(result):
            raise ValueError('SETTLING_SIMULATE_UNSETTLED')
        completed = completed_step_count(result, size)
        if completed != size:
            raise ValueError('SETTLING_COMPLETED_STEPS_UNOBSERVED')
        completed_total += completed
        positions, record = _sample_record(sample(result.get('request_id')))
        records.append(record)
        difference = array_difference(previous, positions)
        observation['chunks'].append(
            {
                'requested_steps': size,
                'completed_steps': completed,
                'result': result,
                'difference': difference,
                'identical_to_previous': positions == previous,
                'sample': record,
            }
        )
        previous = positions
    observation['status'] = status
    observation['completed_steps'] = completed_total
    return _seal(observation, previous)


def _seal(observation, final):
    chunks = observation['chunks']
    observation['chunk_steps'] = [chunk['requested_steps'] for chunk in chunks]
    observation['equal_chunks'] = len(set(observation['chunk_steps'])) <= 1
    observation['final_positions_xyz'] = [list(v) for v in final]
    observation['net_difference'] = array_difference(
        [tuple(v) for v in observation['baseline_positions_xyz']], final
    )
    observation['max_chunk_difference'] = {
        'linf': max((c['difference']['linf'] for c in chunks), default=0.0),
        'max_vertex_l2': max((c['difference']['max_vertex_l2'] for c in chunks), default=0.0),
    }
    observation['array_changed'] = any(not c['identical_to_previous'] for c in chunks)
    # Raw array statement only: the last chunk left the same values. Not a physical rest claim.
    observation['fixed_point_observed'] = bool(chunks) and chunks[-1]['identical_to_previous']
    observation['scope'] = (
        'bounded solver steps with the complete garment geometry sampled after '
        'every chunk; differences are same-index array differences in sample '
        'units; physical settling is decided only by calibrate_settling'
    )
    observation['evidence_id'] = digest(
        {
            key: value
            for key, value in observation.items()
            if key not in {'chunks', 'baseline_positions_xyz', 'final_positions_xyz', 'faces'}
        }
    )
    return observation


def obj_quantum(path, *, expected_artifact=None):
    """Uniform printed coordinate quantum, including scientific notation.

    Mixed precision is unqualified: neither selecting the finest token nor
    increasing the tolerance to the coarsest token establishes exporter noise.
    """
    from .artifacts.paths import InspectionLimits, file_record, text_lines

    path, limits = Path(path), InspectionLimits()
    before = file_record(path, limits)
    if expected_artifact is not None and before != expected_artifact:
        raise ValueError('SETTLING_RESOLUTION_ARTIFACT_CHANGED')
    exponent = None
    uniform = True
    count = 0
    for line in text_lines(path, limits):
        fields = line.split('#', 1)[0].split()
        if not fields or fields[0] != 'v':
            continue
        if len(fields) != 4:
            raise ValueError('SETTLING_VERTEX_COORDINATES_INVALID')
        for token in fields[1:]:
            try:
                value = Decimal(token)
            except InvalidOperation as error:
                raise ValueError('SETTLING_VERTEX_COORDINATES_INVALID') from error
            if not value.is_finite():
                raise ValueError('SETTLING_VERTEX_COORDINATES_INVALID')
            current = value.as_tuple().exponent
            if exponent is None:
                exponent = current
            uniform = uniform and current == exponent
            count += 1
    if file_record(path, limits) != before:
        raise ValueError('SETTLING_RESOLUTION_ARTIFACT_CHANGED')
    if not count or not uniform or exponent is None or exponent >= 0:
        return None
    quantum = 0.5 * 10.0**exponent
    return quantum if math.isfinite(quantum) and quantum > 0 else None


def obj_sampler(observer):
    """The production sampler: one authenticated garment OBJ export per sample."""

    def sample(simulation_request_id):
        return export_sample_data(observer._sample(simulation_request_id))

    return sample


def export_sample_data(taken):
    """Project an acquired ExportGeometrySample without issuing another native call."""
    evidence = taken.evidence
    mesh = evidence['mesh']
    return {
        'positions': mesh['vertices'],
        'faces': mesh['faces'],
        'topology_sha256': mesh['topology_sha256'],
        'vertex_count': mesh['vertex_count'],
        'quantum': obj_quantum(mesh['artifact']['path'], expected_artifact=mesh['artifact']),
        'evidence_id': evidence['evidence_id'],
        'artifact': mesh['artifact'],
        'request_id': evidence['export_request']['request_id'],
        'simulation_request_id': (evidence.get('simulation_request') or {}).get('request_id'),
    }


class ExportSettlingObservation:
    """Accumulate completed chunks for calibration; the caller owns all native calls."""

    def __init__(self, first, second, *, requested_steps, max_call_steps):
        baseline, first_record = _sample_record(first)
        previous, second_record = _sample_record(second)
        self._faces = first['faces']
        self._topology = first.get('topology_sha256')
        self._count = len(baseline)
        self._quantum = first.get('quantum')
        self._accept(first, baseline)
        self._accept(second, previous)
        noise = array_difference(baseline, previous)
        self._previous = previous
        self.observation = {
            'adapter': 'garment_settling_trajectory',
            'requested_steps': requested_steps,
            'max_call_steps': max_call_steps,
            'difference_metric': DIFFERENCE_METRIC,
            'vertex_count': self._count,
            'coordinate_count': self._count * 3,
            'faces': [list(face) for face in self._faces],
            'sample_quantum': self._quantum,
            'noop_control': {
                'samples': NOOP_SAMPLES,
                'differences': [noise],
                'noise_linf': noise['linf'],
                'scope': 'consecutive samples with no solver call in between',
            },
            'baseline_positions_xyz': [list(v) for v in previous],
            'time_unit': 'solver_steps',
            'samples': [first_record, second_record],
            'chunks': [],
            'completed_steps': 0,
            'status': 'completed',
        }

    def _accept(self, sample, positions):
        if (
            not self._topology
            or sample.get('topology_sha256') != self._topology
            or type(sample.get('vertex_count')) is not int
            or sample['vertex_count'] != self._count
            or len(positions) != self._count
            or not self._faces
            or sample['faces'] != self._faces
        ):
            raise ValueError('SETTLING_VERTEX_CORRESPONDENCE_UNVERIFIED')
        if any(len(row) != 3 or not all(math.isfinite(c) for c in row) for row in positions):
            raise ValueError('SETTLING_SAMPLE_COORDINATES_INVALID')
        quantum = sample.get('quantum')
        if (
            self._quantum is None
            or type(quantum) not in (int, float)
            or not math.isfinite(quantum)
            or quantum <= 0
        ):
            self._quantum = None
        else:
            # A precision change invalidates calibration; it must never silently
            # enlarge the rest threshold of a trajectory already in progress.
            if quantum != self._quantum:
                self._quantum = None

    def append(self, sample, *, steps, result):
        positions, record = _sample_record(sample)
        self._accept(sample, positions)
        self.observation['sample_quantum'] = self._quantum
        self.observation['chunks'].append(
            {
                'requested_steps': steps,
                'completed_steps': steps,
                'result': result,
                'difference': array_difference(self._previous, positions),
                'identical_to_previous': positions == self._previous,
                'sample': record,
            }
        )
        self.observation['completed_steps'] += steps
        self._previous = positions
        return self.finish()

    def finish(self, status='completed'):
        self.observation['status'] = status
        return _seal(self.observation, self._previous)


def mesh_area(positions, faces):
    total = 0.0
    for face in faces:
        indices = [(corner[0] if isinstance(corner, (list, tuple)) else corner) for corner in face]
        origin = positions[indices[0]]
        for left, right in zip(indices[1:], indices[2:], strict=False):
            a = [positions[left][k] - origin[k] for k in range(3)]
            b = [positions[right][k] - origin[k] for k in range(3)]
            cross = (
                a[1] * b[2] - a[2] * b[1],
                a[2] * b[0] - a[0] * b[2],
                a[0] * b[1] - a[1] * b[0],
            )
            total += 0.5 * math.sqrt(sum(c * c for c in cross))
    return total


def identify_unit(area_native, expected_area_mm2):
    """The candidate unit whose area ratio is nearest in log space, if it is unambiguous.

    A candidate is accepted only inside the half log-distance to its nearest other candidate, so
    the decision follows from the unit set itself, not from a tolerance chosen after a run.
    """
    if any(
        type(value) not in (int, float) or not math.isfinite(value) or value <= 0
        for value in (area_native, expected_area_mm2)
    ):
        return {'unit': None, 'reason': 'AREA_UNOBSERVED'}
    ratio = area_native / expected_area_mm2  # 1 for mm, 1/100 for cm, ...
    scores = {unit: abs(math.log(ratio * size * size)) for unit, size in UNIT_MM.items()}
    unit = min(scores, key=scores.get)
    others = [
        abs(math.log((UNIT_MM[unit] / size) ** 2))
        for other, size in UNIT_MM.items()
        if other != unit
    ]
    accepted = scores[unit] < 0.5 * min(others)
    return {
        'unit': unit if accepted else None,
        'area_native': area_native,
        'expected_area_mm2': expected_area_mm2,
        'area_ratio_mm': ratio * UNIT_MM[unit] ** 2,
        'reason': None if accepted else 'UNIT_AMBIGUOUS',
    }


def calibrate_settling(observation, *, expected_area_mm2):
    """Decide the physical claim from verified indexing, unit and measured resolution."""
    limits = []
    result = {
        'adapter': 'garment_settling_calibration',
        'observation_id': observation['evidence_id'],
    }
    samples = observation['samples'] + [c['sample'] for c in observation['chunks']]
    topologies = {s.get('topology_sha256') for s in samples}
    counts = {s.get('vertex_count') for s in samples}
    same_indexing = (
        len(topologies) == 1
        and None not in topologies
        and len(counts) == 1
        and counts == {observation['vertex_count']}
    )
    result['same_mesh_indexing_all_samples'] = same_indexing
    result['temporal_vertex_identity'] = same_indexing
    if not same_indexing:
        limits.append('SETTLING_VERTEX_CORRESPONDENCE_UNVERIFIED')
    baseline = [tuple(v) for v in observation['baseline_positions_xyz']]
    unit = identify_unit(mesh_area(baseline, observation['faces']), expected_area_mm2)
    result['unit'] = unit
    scale = UNIT_MM.get(unit.get('unit'))
    if scale is None:
        limits.append('SETTLING_SAMPLE_UNIT_NOT_IDENTIFIED')

    def mm(value):
        return None if scale is None else value * scale

    noise = observation['noop_control']['noise_linf']
    quantum = observation.get('sample_quantum')
    if any('quantum' in sample for sample in samples):
        recorded = [sample.get('quantum') for sample in samples]
        if any(
            type(value) not in (int, float) or not math.isfinite(value) or value <= 0
            for value in recorded
        ):
            quantum = None
        elif any(value != quantum for value in recorded):
            limits.append('SETTLING_SAMPLE_RESOLUTION_CHANGED')
            quantum = None
    if type(quantum) not in (int, float) or not math.isfinite(quantum) or quantum <= 0:
        quantum = None
        limits.append('SETTLING_SAMPLE_RESOLUTION_UNOBSERVED')
    tolerance = max(noise, quantum or 0.0)
    result['rest_tolerance'] = {
        'value_sample_units': tolerance,
        'value_mm': mm(tolerance),
        'noise_linf': noise,
        'sample_quantum': quantum,
        'metric': 'linf',
    }
    chunks = observation['chunks']
    result['chunk_differences_mm'] = [
        {
            'steps': c['requested_steps'],
            'linf': mm(c['difference']['linf']),
            'max_vertex_l2': mm(c['difference']['max_vertex_l2']),
        }
        for c in chunks
    ]
    result['net_difference_mm'] = {k: mm(v) for k, v in observation['net_difference'].items()}
    last_two = chunks[-2:]
    rest = (
        len(last_two) == 2
        and last_two[0]['requested_steps'] == last_two[1]['requested_steps']
        and all(c['difference']['linf'] <= tolerance for c in last_two)
    )
    moved = observation['net_difference']['linf'] > tolerance or any(
        c['difference']['linf'] > tolerance for c in chunks
    )
    result.update(moved_beyond_resolution=moved, rest_in_last_two_equal_chunks=rest)
    if observation.get('status') != 'completed':
        limits.append('SETTLING_OBSERVATION_' + str(observation.get('status')).upper())
    if not moved:
        limits.append('SETTLING_NO_MOTION_BEYOND_RESOLUTION')
    if not rest:
        limits.append('SETTLING_REST_NOT_OBSERVED_IN_LAST_TWO_EQUAL_CHUNKS')
    result['settling_verified'] = not limits
    result['limits'] = limits
    result['scope'] = (
        'garment on the owned fixture, steps as solver time; no velocity, '
        'collision or garment-fit claim'
    )
    result['evidence_id'] = digest(result)
    return result
