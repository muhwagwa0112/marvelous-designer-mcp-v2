"""Compare a source motion measurement with the measurement of what MD loaded.

Both sides come from the same pinned-Blender reader (:mod:`marvd_mcp.artifacts.motion_source_sampler`),
so a match is a statement about the measured skeleton, rest pose, sampled poses and time mapping -
never about file hashes. Source provenance stays in the measurement's own fields.
"""
from .shared.codec import digest

#: Measured 2026-09-28: two FBX exports of one unchanged rig differ by up to 6.37e-3 in their
#: imported rest matrices, so a comparison tolerance must sit above that re-export noise.
REST_POSE_TOLERANCE = 2.0e-2
SAMPLE_POSE_TOLERANCE = 2.0e-2
IDENTITY_KIND = 'semantic_signature'


def _skeleton(measurement):
    skeleton = measurement.get('skeleton') if isinstance(measurement, dict) else None
    if not isinstance(skeleton, dict) or not skeleton.get('bones') or not skeleton.get('rest'):
        raise ValueError('MOTION_COMPARISON_SKELETON_UNOBSERVED')
    return skeleton


def _samples(measurement):
    samples = measurement.get('samples') if isinstance(measurement, dict) else None
    if not isinstance(samples, list) or len(samples) < 2 or not all(isinstance(row, dict) for row in samples):
        raise ValueError('MOTION_COMPARISON_SAMPLES_UNOBSERVED')
    return samples


def _matrix_delta(left, right):
    if type(left) is not list or type(right) is not list or len(left) != len(right):
        raise ValueError('MOTION_COMPARISON_MATRIX_SHAPE')
    return max(abs(a - b) for a, b in zip(left, right))


def _rest_delta(source_skeleton, exported_skeleton):
    rows = {row['bone']: row['matrix_local'] for row in source_skeleton['rest']}
    worst = 0.0
    for row in exported_skeleton['rest']:
        if row['bone'] not in rows:
            raise ValueError('MOTION_COMPARISON_REST_BONE_MISSING:' + str(row['bone']))
        worst = max(worst, _matrix_delta(rows[row['bone']], row['matrix_local']))
    return worst


def _sample_deltas(source_samples, exported_samples, *, tolerance):
    if len(source_samples) != len(exported_samples):
        return None, 'MOTION_COMPARISON_SAMPLE_COUNT_DIFFERS'
    deltas = []
    for index, (left, right) in enumerate(zip(source_samples, exported_samples)):
        left_poses = {row['bone']: row['matrix'] for row in left['poses']}
        worst = 0.0
        for row in right['poses']:
            if row['bone'] not in left_poses:
                return None, 'MOTION_COMPARISON_SAMPLE_BONE_MISSING:' + str(row['bone'])
            worst = max(worst, _matrix_delta(left_poses[row['bone']], row['matrix']))
        deltas.append(worst)
    return deltas, None


def compare_motion(source, exported, *, rest_tolerance=REST_POSE_TOLERANCE,
                   sample_tolerance=SAMPLE_POSE_TOLERANCE):
    """Measured comparison of the source clip with the motion the host reports it loaded.

    Sample rows are compared in their own order; both readers sample start, middle and end of
    their own frame range, and the two ranges are reported in ``timebase`` so a caller can judge
    the mapping instead of assuming equal frame numbers.
    """
    source_skeleton = _skeleton(source)
    exported_skeleton = _skeleton(exported)
    source_bones = list(source_skeleton['bones'])
    exported_bones = list(exported_skeleton['bones'])
    result = {'identity_kind': IDENTITY_KIND,
              'skeleton': {'source_bones': source_bones, 'exported_bones': exported_bones},
              'timebase': {'source': source.get('timebase'), 'exported': exported.get('timebase')},
              'tolerance': {'rest_pose': rest_tolerance, 'sample_pose': sample_tolerance,
                            'basis': 'measured re-export noise 6.37e-3 for the same unchanged rig'},
              'rest_pose_max_delta': None, 'sample_pose_max_delta': None,
              'matches': False, 'reason_code': None}
    if source_bones != exported_bones:
        result['reason_code'] = 'MOTION_SKELETON_NAMES_DIFFER'
        return result
    rest_delta = _rest_delta(source_skeleton, exported_skeleton)
    result['rest_pose_max_delta'] = rest_delta
    if rest_delta > rest_tolerance:
        result['reason_code'] = 'MOTION_REST_POSE_DIFFERS'
        return result
    deltas, reason = _sample_deltas(_samples(source), _samples(exported), tolerance=sample_tolerance)
    if reason is not None:
        result['reason_code'] = reason
        return result
    result['sample_pose_deltas'] = deltas
    result['sample_pose_max_delta'] = max(deltas)
    if result['sample_pose_max_delta'] > sample_tolerance:
        result['reason_code'] = 'MOTION_SAMPLE_POSE_DIFFERS'
        return result
    exported_distinct = bool(exported.get('samples')) and len({digest(row['poses']) for row in _samples(exported)}) > 1
    result['exported_poses_distinct'] = exported_distinct
    if not exported_distinct:
        result['reason_code'] = 'MOTION_OBSERVED_CLIP_IS_STATIC'
        return result
    result['matches'] = True
    return result


def semantic_identity(source, exported, comparison=None):
    """Derived, explicitly-marked identity for a loaded motion without a native clip id."""
    comparison = comparison if isinstance(comparison, dict) else compare_motion(source, exported)
    if comparison.get('matches') is not True:
        raise ValueError('MOTION_IDENTITY_REQUIRES_A_MATCHING_COMPARISON')
    exported_skeleton = _skeleton(exported)
    samples = _samples(exported)
    skeleton_identity = digest({'bones': list(exported_skeleton['bones']),
                                'rest': [row['matrix_local'] for row in exported_skeleton['rest']]})
    clip_identity = digest({'skeleton_identity': skeleton_identity,
                            'sample_matrices': [[row['matrix'] for row in sample['poses']] for sample in samples],
                            'sample_seconds': [row.get('seconds') for row in samples],
                            'timebase': exported.get('timebase')})
    return {'identity_kind': IDENTITY_KIND, 'skeleton_identity': skeleton_identity,
            'clip_identity': clip_identity,
            'basis': ('derived from the reader measurement of the exported motion, its skeleton '
                      'and its sampled poses; the host exposes no native clip identifier'),
            'comparison': comparison}
