"""Compare a source motion measurement with the measurement of what MD loaded.

Both sides come from the same pinned-Blender reader (marvd_mcp.artifacts.motion_source_sampler),
so a match is a statement about the measured skeleton, rest pose, sampled poses and time mapping -
never about file hashes. Source provenance stays in the measurement's own fields.

The two sides are read from files written by different tools: the source FBX comes from Blender,
the other from MD's own FBX export, and their unit conventions need not agree (measured 2026-09-28:
the same unchanged rig re-exported differs by up to 6.37e-3 in its rest matrices - re-export noise,
not a unit change). Comparing raw matrices would report a unit difference as a pose difference, so
one global unit factor is fitted on the rest translations of the two sides and applied to every
translation on the exported side before any delta is taken. Rotation blocks are already scale free
and are compared directly; translations are reported in the source's own rest-pose RMS bone length.
A uniformly scaled rig therefore reads as the same rig, while a rig of different proportions, a
different rest pose or a different sampled pose does not. The fitted factor and both measured RMS
lengths are reported so a reader can judge the unit mapping instead of assuming it.
"""

import math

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
    if (
        not isinstance(samples, list)
        or len(samples) < 2
        or not all(isinstance(row, dict) for row in samples)
    ):
        raise ValueError('MOTION_COMPARISON_SAMPLES_UNOBSERVED')
    return samples


def _matrix_row(row, key):
    value = row.get(key) if isinstance(row, dict) else None
    if type(value) is not list or len(value) != 16:
        raise ValueError('MOTION_COMPARISON_MATRIX_SHAPE')
    return value


def _rotation(matrix):
    """The 3x3 rotation block of one row-major 4x4 (translation sits at indices 3, 7, 11)."""
    return (
        matrix[0],
        matrix[1],
        matrix[2],
        matrix[4],
        matrix[5],
        matrix[6],
        matrix[8],
        matrix[9],
        matrix[10],
    )


def _translation(matrix):
    return (matrix[3], matrix[7], matrix[11])


def _rest_by_bone(skeleton):
    return {row['bone']: row for row in skeleton['rest']}


def _rms_length(rows):
    """The side's own rest-pose bone length: RMS of its rest translation magnitudes."""
    total = 0.0
    for row in rows:
        total += sum(value * value for value in _translation(_matrix_row(row, 'matrix_local')))
    length = math.sqrt(total / len(rows))
    if not length > 0.0:
        raise ValueError('MOTION_COMPARISON_REST_SCALE_UNOBSERVED')
    return length


def _unit_factor(source_rest, exported_rest, source_bones):
    """One global unit factor (source = factor * exported) fitted on the rest translations.

    A single scalar cannot repair wrong proportions, so fitting it on the rest pose separates a
    unit convention from a skeleton that really is a different one.
    """
    numerator = denominator = 0.0
    for name in source_bones:
        left = _translation(_matrix_row(source_rest[name], 'matrix_local'))
        right = _translation(_matrix_row(exported_rest[name], 'matrix_local'))
        numerator += sum(a * b for a, b in zip(left, right, strict=False))
        denominator += sum(b * b for b in right)
    if not denominator > 0.0:
        raise ValueError('MOTION_COMPARISON_REST_SCALE_UNOBSERVED')
    factor = numerator / denominator
    if not (factor > 0.0 and math.isfinite(factor)):
        raise ValueError('MOTION_COMPARISON_REST_SCALE_UNOBSERVED')
    return factor


def _deltas(left, right, *, factor, length, key):
    """Rotation delta and unit-corrected translation delta between two 4x4 blocks.

    A rotation block carries no unit, so it is compared as measured. A translation is expressed
    in the source's own rest-pose bone length for the same reason, and the exported side is first
    read in the source's unit through the fitted global factor.
    """
    rotation = max(
        abs(a - b)
        for a, b in zip(
            _rotation(_matrix_row(left, key)), _rotation(_matrix_row(right, key)), strict=False
        )
    )
    source_translation = _translation(_matrix_row(left, key))
    exported_translation = _translation(_matrix_row(right, key))
    translation = max(
        abs(a - factor * b) for a, b in zip(source_translation, exported_translation, strict=False)
    )
    return rotation, translation / length


def compare_motion(
    source, exported, *, rest_tolerance=REST_POSE_TOLERANCE, sample_tolerance=SAMPLE_POSE_TOLERANCE
):
    """Measured comparison of the source clip with the motion the host reports it loaded.

    Sample rows are compared in their own order; both readers sample start, middle and end of
    their own frame range, and the two ranges are reported in timebase so a caller can judge
    the mapping instead of assuming equal frame numbers.
    """
    source_skeleton = _skeleton(source)
    exported_skeleton = _skeleton(exported)
    source_bones = list(source_skeleton['bones'])
    exported_bones = list(exported_skeleton['bones'])
    result = {
        'identity_kind': IDENTITY_KIND,
        'skeleton': {'source_bones': source_bones, 'exported_bones': exported_bones},
        'timebase': {'source': source.get('timebase'), 'exported': exported.get('timebase')},
        'tolerance': {
            'rest_pose': rest_tolerance,
            'sample_pose': sample_tolerance,
            'basis': 'measured re-export noise 6.37e-3 for the same unchanged rig',
        },
        'scale_normalized': True,
        'unit_factor': None,
        'rest_rms_length': {},
        'rest_rotation_max_delta': None,
        'rest_translation_max_delta': None,
        'sample_rotation_max_delta': None,
        'sample_translation_max_delta': None,
        'matches': False,
        'reason_code': None,
    }
    if source_bones != exported_bones:
        result['reason_code'] = 'MOTION_SKELETON_NAMES_DIFFER'
        return result
    source_rest = _rest_by_bone(source_skeleton)
    exported_rest = _rest_by_bone(exported_skeleton)
    for name in exported_bones:
        if name not in source_rest:
            raise ValueError('MOTION_COMPARISON_REST_BONE_MISSING:' + str(name))
    length = _rms_length(source_skeleton['rest'])
    exported_length = _rms_length(exported_skeleton['rest'])
    factor = _unit_factor(source_rest, exported_rest, source_bones)
    result['unit_factor'] = factor
    result['rest_rms_length'] = {'source': length, 'exported': exported_length}
    rest_rotation = rest_translation = 0.0
    for name in source_bones:
        rotation, translation = _deltas(
            source_rest[name], exported_rest[name], factor=factor, length=length, key='matrix_local'
        )
        rest_rotation = max(rest_rotation, rotation)
        rest_translation = max(rest_translation, translation)
    result['rest_rotation_max_delta'] = rest_rotation
    result['rest_translation_max_delta'] = rest_translation
    if max(rest_rotation, rest_translation) > rest_tolerance:
        result['reason_code'] = 'MOTION_REST_POSE_DIFFERS'
        return result
    source_samples = _samples(source)
    exported_samples = _samples(exported)
    if len(source_samples) != len(exported_samples):
        result['reason_code'] = 'MOTION_COMPARISON_SAMPLE_COUNT_DIFFERS'
        return result
    rotations, translations = [], []
    for left_sample, right_sample in zip(source_samples, exported_samples, strict=False):
        left_poses = {row['bone']: row for row in left_sample['poses']}
        worst_rotation = worst_translation = 0.0
        for row in right_sample['poses']:
            left = left_poses.get(row['bone'])
            if left is None:
                result['reason_code'] = 'MOTION_COMPARISON_SAMPLE_BONE_MISSING:' + str(row['bone'])
                return result
            rotation, translation = _deltas(left, row, factor=factor, length=length, key='matrix')
            worst_rotation = max(worst_rotation, rotation)
            worst_translation = max(worst_translation, translation)
        rotations.append(worst_rotation)
        translations.append(worst_translation)
    result['sample_rotation_deltas'] = rotations
    result['sample_translation_deltas'] = translations
    result['sample_rotation_max_delta'] = max(rotations)
    result['sample_translation_max_delta'] = max(translations)
    result['sample_pose_deltas'] = [
        max(rotation, translation)
        for rotation, translation in zip(rotations, translations, strict=False)
    ]
    result['sample_pose_max_delta'] = max(result['sample_pose_deltas'])
    if result['sample_pose_max_delta'] > sample_tolerance:
        result['reason_code'] = 'MOTION_SAMPLE_POSE_DIFFERS'
        return result
    exported_distinct = (
        bool(exported.get('samples'))
        and len({digest(row['poses']) for row in exported_samples}) > 1
    )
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
    skeleton_identity = digest(
        {
            'bones': list(exported_skeleton['bones']),
            'rest': [row['matrix_local'] for row in exported_skeleton['rest']],
        }
    )
    clip_identity = digest(
        {
            'skeleton_identity': skeleton_identity,
            'sample_matrices': [[row['matrix'] for row in sample['poses']] for sample in samples],
            'sample_seconds': [row.get('seconds') for row in samples],
            'timebase': exported.get('timebase'),
        }
    )
    return {
        'identity_kind': IDENTITY_KIND,
        'skeleton_identity': skeleton_identity,
        'clip_identity': clip_identity,
        'basis': (
            'derived from the reader measurement of the exported motion, its skeleton '
            'and its sampled poses; the host exposes no native clip identifier'
        ),
        'comparison': comparison,
    }
