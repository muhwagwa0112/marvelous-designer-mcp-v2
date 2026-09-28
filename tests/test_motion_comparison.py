"""P03 comparison: source measurement vs the motion the host reports it loaded."""
import pytest

from marvd_mcp.motion_comparison import (
    REST_POSE_TOLERANCE,
    compare_motion,
    semantic_identity,
)

BONES = ['root', 'tip']


def _matrix(offset=0.0):
    return [1.0 if row == column else 0.0 for row in range(4) for column in range(4)][:12] + [offset] + \
           [0.0, 0.0, 1.0] if False else _matrix_rows(offset)


def _matrix_rows(offset=0.0):
    values = [0.0] * 16
    for index in (0, 5, 10, 15):
        values[index] = 1.0
    values[3] = offset
    return values


def measurement(*, bones=None, offsets=None, sample_offsets=None, seconds=(0.0, 0.5, 1.0), frames=(1, 13, 25)):
    bones = bones or BONES
    offsets = offsets or [0.0] * len(bones)
    sample_offsets = sample_offsets or [[0.0] * len(bones)] * len(seconds)
    return {
        'skeleton': {'armature': 'Rig', 'bone_count': len(bones), 'bones': list(bones),
                     'rest': [{'bone': name, 'parent': None, 'matrix_local': _matrix_rows(offset)}
                              for name, offset in zip(bones, offsets)]},
        'timebase': {'action': 'Walk', 'frame_start': frames[0], 'frame_end': frames[-1],
                     'fps_numerator': 24, 'fps_denominator': 1, 'fps': 24.0,
                     'timecode_origin': 'frame_zero', 'sample_frames': list(frames),
                     'sample_seconds': list(seconds)},
        'samples': [{'frame': frame, 'seconds': second,
                     'poses': [{'bone': name, 'matrix': _matrix_rows(offset)}
                               for name, offset in zip(bones, row)]}
                    for frame, second, row in zip(frames, seconds, sample_offsets)],
    }


def test_identical_measurements_match_and_derive_a_marked_identity():
    source = measurement(sample_offsets=[[0.0, 0.0], [0.1, 0.2], [0.2, 0.4]])
    exported = measurement(sample_offsets=[[0.0, 0.0], [0.1, 0.2], [0.2, 0.4]])
    comparison = compare_motion(source, exported)
    assert comparison['matches'] is True and comparison['reason_code'] is None
    assert comparison['rest_pose_max_delta'] == 0.0
    assert comparison['sample_pose_max_delta'] == 0.0
    assert comparison['exported_poses_distinct'] is True
    assert comparison['identity_kind'] == 'semantic_signature'
    assert 'measured re-export noise' in comparison['tolerance']['basis']
    identity = semantic_identity(source, exported, comparison)
    assert identity['identity_kind'] == 'semantic_signature'
    assert identity['clip_identity'] and identity['skeleton_identity']
    assert 'no native clip identifier' in identity['basis']
    assert semantic_identity(source, exported)['clip_identity'] == identity['clip_identity']


def test_a_different_skeleton_is_refused():
    comparison = compare_motion(measurement(), measurement(bones=['root', 'hand']))
    assert comparison['matches'] is False
    assert comparison['reason_code'] == 'MOTION_SKELETON_NAMES_DIFFER'


def test_rest_pose_beyond_the_measured_noise_is_refused_and_noise_itself_passes():
    moving = [[0.0, 0.0], [0.1, 0.2], [0.2, 0.4]]
    noisy = measurement(offsets=[0.0, 6.37e-3], sample_offsets=moving)
    assert compare_motion(measurement(sample_offsets=moving), noisy)['matches'] is True
    shifted = measurement(offsets=[0.0, 0.5])
    comparison = compare_motion(measurement(), shifted)
    assert comparison['matches'] is False and comparison['reason_code'] == 'MOTION_REST_POSE_DIFFERS'
    assert comparison['rest_pose_max_delta'] == pytest.approx(0.5)
    assert REST_POSE_TOLERANCE < 0.5


def test_a_different_sampled_pose_is_refused():
    source = measurement(sample_offsets=[[0.0, 0.0], [0.1, 0.2], [0.2, 0.4]])
    exported = measurement(sample_offsets=[[0.0, 0.0], [0.1, 0.2], [0.2, 0.9]])
    comparison = compare_motion(source, exported)
    assert comparison['matches'] is False and comparison['reason_code'] == 'MOTION_SAMPLE_POSE_DIFFERS'
    assert comparison['sample_pose_deltas'][-1] == pytest.approx(0.5)


def test_a_static_clip_is_refused_even_when_the_source_is_static_too():
    source = measurement(sample_offsets=[[0.0, 0.0]] * 3)
    exported = measurement(sample_offsets=[[0.0, 0.0]] * 3)
    comparison = compare_motion(source, exported)
    assert comparison['matches'] is False and comparison['reason_code'] == 'MOTION_OBSERVED_CLIP_IS_STATIC'
    with pytest.raises(ValueError, match='MOTION_IDENTITY_REQUIRES_A_MATCHING_COMPARISON'):
        semantic_identity(source, exported, comparison)


def test_a_sample_count_mismatch_is_named():
    exported = measurement(seconds=(0.0, 1.0), frames=(1, 25), sample_offsets=[[0.0, 0.0], [0.2, 0.4]])
    comparison = compare_motion(measurement(), exported)
    assert comparison['reason_code'] == 'MOTION_COMPARISON_SAMPLE_COUNT_DIFFERS'


def test_missing_measurements_are_refused():
    with pytest.raises(ValueError, match='MOTION_COMPARISON_SKELETON_UNOBSERVED'):
        compare_motion({}, measurement())
    with pytest.raises(ValueError, match='MOTION_COMPARISON_SAMPLES_UNOBSERVED'):
        compare_motion({'skeleton': measurement()['skeleton'], 'samples': []}, measurement())
