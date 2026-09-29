"""P03 comparison: source measurement vs the motion the host reports it loaded.

The measured contract is a scale-normalized pose comparison: rotation blocks are compared
directly and translations in each side's own rest-pose bone length, so the source Blender FBX and
MD's own export can carry different unit conventions without reading as different motion.
"""

import math

import pytest

from marvd_mcp.motion_comparison import (
    REST_POSE_TOLERANCE,
    SAMPLE_POSE_TOLERANCE,
    compare_motion,
    semantic_identity,
)

BONES = ['root', 'mid', 'tip']
#: Rest-pose translations in metres-ish units: one bone length per row, so a side's own
#: rest scale is well defined and a 100x unit difference stays a unit difference.
REST_TRANSLATIONS = [0.5, 1.0, 1.5]


def _matrix(*, angle=0.0, translation=(0.0, 0.0, 0.0)):
    """Row-major 4x4: rotation about Y, translation in the last column (indices 3, 7, 11)."""
    cosine, sine = math.cos(angle), math.sin(angle)
    return [
        cosine,
        0.0,
        sine,
        translation[0],
        0.0,
        1.0,
        0.0,
        translation[1],
        -sine,
        0.0,
        cosine,
        translation[2],
        0.0,
        0.0,
        0.0,
        1.0,
    ]


def _rest_rows(bones, *, scale=1.0, jitter=None):
    jitter = jitter or [0.0] * len(bones)
    return [
        {
            'bone': name,
            'parent': None,
            'matrix_local': _matrix(translation=(0.0, 0.0, (length + offset) * scale)),
        }
        for name, length, offset in zip(bones, REST_TRANSLATIONS, jitter, strict=False)
    ]


def measurement(
    *,
    bones=None,
    rest_scale=1.0,
    rest_jitter=None,
    sample_angles=None,
    seconds=(0.0, 0.5, 1.0),
    frames=(1, 13, 25),
):
    bones = bones or BONES
    sample_angles = sample_angles or [[0.0] * len(bones)] * len(seconds)
    return {
        'skeleton': {
            'armature': 'Rig',
            'bone_count': len(bones),
            'bones': list(bones),
            'rest': _rest_rows(bones, scale=rest_scale, jitter=rest_jitter),
        },
        'timebase': {
            'action': 'Walk',
            'frame_start': frames[0],
            'frame_end': frames[-1],
            'fps_numerator': 24,
            'fps_denominator': 1,
            'fps': 24.0,
            'timecode_origin': 'frame_zero',
            'sample_frames': list(frames),
            'sample_seconds': list(seconds),
        },
        'samples': [
            {
                'frame': frame,
                'seconds': second,
                'poses': [
                    {
                        'bone': name,
                        'matrix': _matrix(angle=angle, translation=(0.0, 0.0, length * rest_scale)),
                    }
                    for name, length, angle in zip(bones, REST_TRANSLATIONS, row, strict=False)
                ],
            }
            for frame, second, row in zip(frames, seconds, sample_angles, strict=False)
        ],
    }


def test_identical_measurements_match_and_derive_a_marked_identity():
    moving = [[0.0, 0.1, 0.2], [0.05, 0.2, 0.3], [0.1, 0.3, 0.4]]
    source = measurement(sample_angles=moving)
    exported = measurement(sample_angles=moving)
    comparison = compare_motion(source, exported)
    assert comparison['matches'] is True and comparison['reason_code'] is None
    assert comparison['rest_rotation_max_delta'] == 0.0
    assert comparison['rest_translation_max_delta'] == 0.0
    assert comparison['sample_pose_max_delta'] == 0.0
    assert comparison['exported_poses_distinct'] is True
    assert comparison['identity_kind'] == 'semantic_signature'
    assert comparison['scale_normalized'] is True
    assert comparison['unit_factor'] == pytest.approx(1.0)
    assert comparison['rest_rms_length']['source'] == comparison['rest_rms_length']['exported']
    assert 'measured re-export noise' in comparison['tolerance']['basis']
    identity = semantic_identity(source, exported, comparison)
    assert identity['identity_kind'] == 'semantic_signature'
    assert identity['clip_identity'] and identity['skeleton_identity']
    assert 'no native clip identifier' in identity['basis']
    assert semantic_identity(source, exported)['clip_identity'] == identity['clip_identity']


def test_the_same_pose_in_another_unit_scale_still_matches():
    moving = [[0.0, 0.1, 0.2], [0.05, 0.2, 0.3], [0.1, 0.3, 0.4]]
    comparison = compare_motion(
        measurement(sample_angles=moving), measurement(rest_scale=100.0, sample_angles=moving)
    )
    assert comparison['matches'] is True and comparison['reason_code'] is None
    assert comparison['unit_factor'] == pytest.approx(0.01, rel=1e-9)
    assert comparison['rest_rms_length']['exported'] == pytest.approx(
        100.0 * comparison['rest_rms_length']['source'], rel=1e-9
    )
    assert comparison['rest_translation_max_delta'] == 0.0
    assert comparison['sample_translation_max_delta'] == 0.0


def test_a_different_skeleton_is_refused():
    comparison = compare_motion(measurement(), measurement(bones=['root', 'hand']))
    assert comparison['matches'] is False
    assert comparison['reason_code'] == 'MOTION_SKELETON_NAMES_DIFFER'


def test_rest_pose_beyond_the_measured_noise_is_refused_and_noise_itself_passes():
    moving = [[0.0, 0.1, 0.2], [0.05, 0.2, 0.3], [0.1, 0.3, 0.4]]
    noisy = measurement(rest_jitter=[0.0, 0.0, 6.37e-3], sample_angles=moving)
    assert compare_motion(measurement(sample_angles=moving), noisy)['matches'] is True
    shifted = measurement(rest_jitter=[0.0, 0.0, 0.5])
    comparison = compare_motion(measurement(), shifted)
    assert (
        comparison['matches'] is False and comparison['reason_code'] == 'MOTION_REST_POSE_DIFFERS'
    )
    assert comparison['rest_translation_max_delta'] > REST_POSE_TOLERANCE


def test_a_different_sampled_pose_is_refused():
    moving = [[0.0, 0.1, 0.2], [0.05, 0.2, 0.3], [0.1, 0.3, 0.4]]
    deviating = [[0.0, 0.1, 0.2], [0.05, 0.2, 0.3], [0.1, 0.3, 1.1]]
    comparison = compare_motion(
        measurement(sample_angles=moving), measurement(sample_angles=deviating)
    )
    assert (
        comparison['matches'] is False and comparison['reason_code'] == 'MOTION_SAMPLE_POSE_DIFFERS'
    )
    assert comparison['sample_rotation_deltas'][-1] > SAMPLE_POSE_TOLERANCE
    assert comparison['sample_pose_deltas'][-1] == comparison['sample_rotation_deltas'][-1]


def test_a_static_clip_is_refused_even_when_the_source_is_static_too():
    still = [[0.0, 0.0, 0.0]] * 3
    source = measurement(sample_angles=still)
    exported = measurement(sample_angles=still)
    comparison = compare_motion(source, exported)
    assert (
        comparison['matches'] is False
        and comparison['reason_code'] == 'MOTION_OBSERVED_CLIP_IS_STATIC'
    )
    with pytest.raises(ValueError, match='MOTION_IDENTITY_REQUIRES_A_MATCHING_COMPARISON'):
        semantic_identity(source, exported, comparison)


def test_a_sample_count_mismatch_is_named():
    exported = measurement(seconds=(0.0, 1.0), frames=(1, 25), sample_angles=[[0.0, 0.1, 0.2]] * 2)
    comparison = compare_motion(measurement(), exported)
    assert comparison['reason_code'] == 'MOTION_COMPARISON_SAMPLE_COUNT_DIFFERS'


def test_a_rest_pose_without_length_is_refused():
    without_length = measurement()
    for row in without_length['skeleton']['rest']:
        row['matrix_local'][11] = 0.0
    with pytest.raises(ValueError, match='MOTION_COMPARISON_REST_SCALE_UNOBSERVED'):
        compare_motion(without_length, measurement())


def test_missing_measurements_are_refused():
    with pytest.raises(ValueError, match='MOTION_COMPARISON_SKELETON_UNOBSERVED'):
        compare_motion({}, measurement())
    with pytest.raises(ValueError, match='MOTION_COMPARISON_SAMPLES_UNOBSERVED'):
        compare_motion({'skeleton': measurement()['skeleton'], 'samples': []}, measurement())
