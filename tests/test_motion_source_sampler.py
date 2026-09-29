"""P03 source side: measured source facts are bound, ordered and non-static; no MD involved."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from marvd_mcp.artifacts.motion_source_sampler import (
    MOTION_SUFFIX,
    MotionSourceSampler,
    evaluate_motion_source_response,
    evaluate_pose_response,
)
from marvd_mcp.atomic import sha256_file

BONES = ['root', 'tip']
NONCE = '0f8e6f2e-2b1a-4c1e-9d3a-4a3f0f4f2a11'
SOURCE_SHA = 'a' * 64


def _identity(offset=0.0):
    matrix = [1.0 if row == column else 0.0 for row in range(4) for column in range(4)]
    matrix[3] = offset
    return matrix


def response(**overrides):
    rest = [
        {'bone': 'root', 'parent': None, 'matrix_local': _identity()},
        {'bone': 'tip', 'parent': 'root', 'matrix_local': _identity(1.0)},
    ]
    samples = [
        {
            'frame': frame,
            'poses': [
                {'bone': 'root', 'matrix': _identity(), 'values': [0.0] * 10},
                {'bone': 'tip', 'matrix': _identity(0.5 * index), 'values': [0.0] * 10},
            ],
        }
        for index, frame in enumerate((0, 12, 24))
    ]
    value = {
        'nonce': NONCE,
        'source_sha256': SOURCE_SHA,
        'format': 'fbx',
        'blender_version': '4.5.8',
        'import_axes': 'auto_detected_by_importer',
        'armature': 'Rig',
        'bone_count': len(BONES),
        'bones': list(BONES),
        'rest': rest,
        'action': 'Walk',
        'frame_start': 0.0,
        'frame_end': 24.0,
        'fps_numerator': 24,
        'fps_denominator': 1,
        'sample_frames': [0, 12, 24],
        'sample_seconds': [0.0, 0.5, 1.0],
        'samples': samples,
        'distinct_pose': True,
        'measurement_scope': 'imported_armature_rest_pose_and_sampled_armature_space_pose_matrices',
        'animation_scope': 'action_frame_range_and_scene_fps_only_no_curve_interpolation_claim',
    }
    value.update(overrides)
    return value


def evaluate(**overrides):
    return evaluate_motion_source_response(
        response(**overrides), nonce=NONCE, source_sha256=SOURCE_SHA
    )


def test_measured_source_facts_bind_provenance_skeleton_and_timebase():
    measurements = evaluate()
    assert measurements['source_sha256'] == SOURCE_SHA
    assert measurements['skeleton']['bones'] == BONES
    assert measurements['skeleton']['armature'] == 'Rig'
    assert measurements['timebase']['fps_numerator'] == 24
    assert measurements['timebase']['fps_denominator'] == 1
    assert measurements['timebase']['sample_seconds'] == [0.0, 0.5, 1.0]
    assert measurements['timebase']['timecode_origin'] == 'frame_zero'
    assert measurements['sample_digest'] and measurements['rest_pose_digest']
    assert 'tolerance comparison' in measurements['digest_scope']
    assert 'native' not in json.dumps(measurements['measurement_scope'])


def test_other_source_bytes_or_nonce_are_refused():
    with pytest.raises(ValueError, match='MOTION_SOURCE_RESPONSE_NOT_BOUND'):
        evaluate_motion_source_response(
            response(source_sha256='b' * 64), nonce=NONCE, source_sha256=SOURCE_SHA
        )
    with pytest.raises(ValueError, match='MOTION_SOURCE_RESPONSE_NOT_BOUND'):
        evaluate_motion_source_response(
            response(), nonce='3b1f0d16-0b34-4a1a-9b0f-1f0a1a2b3c4d', source_sha256=SOURCE_SHA
        )


def test_source_without_a_usable_skeleton_or_action_is_refused():
    with pytest.raises(ValueError, match='MOTION_SOURCE_SKELETON_UNOBSERVED'):
        evaluate(bones=[], rest=[])
    with pytest.raises(ValueError, match='MOTION_SOURCE_SKELETON_UNOBSERVED'):
        evaluate(rest=[])
    with pytest.raises(ValueError, match='MOTION_SOURCE_BONE_ORDER_UNSTABLE'):
        evaluate(bones=['tip', 'root'])
    with pytest.raises(ValueError, match='MOTION_SOURCE_NO_ACTION'):
        evaluate(action='')
    with pytest.raises(ValueError, match='MOTION_SOURCE_FPS_UNOBSERVED'):
        evaluate(fps_numerator=0)
    with pytest.raises(ValueError, match='MOTION_SOURCE_RANGE_EMPTY'):
        evaluate(frame_start=24.0, frame_end=24.0)


def test_static_clip_or_out_of_range_sample_is_refused():
    # A refusal the reader measured is named exactly instead of being read as a crash.
    with pytest.raises(ValueError, match='MOTION_SOURCE_NO_ARMATURE'):
        evaluate(refusal='MOTION_SOURCE_NO_ARMATURE')
    with pytest.raises(ValueError, match='MOTION_SOURCE_RESPONSE_NOT_BOUND'):
        evaluate_motion_source_response(
            response(refusal='MOTION_SOURCE_NO_ACTION'), nonce=NONCE, source_sha256='b' * 64
        )
    with pytest.raises(ValueError, match='MOTION_SOURCE_CLIP_IS_STATIC'):
        evaluate(distinct_pose=False)
    with pytest.raises(ValueError, match='MOTION_SOURCE_SAMPLE_FRAME_OUT_OF_RANGE'):
        evaluate(sample_frames=[0, 12, 25])
    with pytest.raises(ValueError, match='MOTION_SOURCE_SAMPLES_UNOBSERVED'):
        evaluate(sample_frames=[0, 12, 12])


def test_sample_bone_mismatch_and_unstable_order_are_refused():
    shuffled = response()['samples']
    shuffled[1]['poses'] = list(reversed(shuffled[1]['poses']))
    with pytest.raises(ValueError, match='MOTION_SOURCE_SAMPLE_BONE_MISMATCH'):
        evaluate(samples=shuffled)
    reordered = response()['samples']
    reordered[1] = dict(reordered[1], frame=0)
    reordered[0] = dict(reordered[0], frame=12)
    with pytest.raises(ValueError, match='MOTION_SOURCE_SAMPLE_ORDER_UNSTABLE'):
        evaluate(samples=reordered)


def test_sampled_pose_change_changes_the_sample_digest():
    first = evaluate()['sample_digest']
    moved = response()
    moved['samples'][2]['poses'][1]['matrix'] = _identity(9.0)
    second = evaluate_motion_source_response(moved, nonce=NONCE, source_sha256=SOURCE_SHA)
    assert first != second['sample_digest']


def test_sampler_refuses_a_changed_or_wrong_reader_before_reading_anything(tmp_path):
    source = tmp_path / ('walk' + MOTION_SUFFIX)
    source.write_bytes(b'not an fbx yet')
    other = tmp_path / 'walk.obj'
    other.write_bytes(b'v 0 0 0')
    reader = Path(__file__).resolve().parents[1] / '.venv' / 'Scripts' / 'python.exe'
    assert reader.is_file(), 'the pinned reader file must exist for this refusal check'
    sampler = MotionSourceSampler(
        executable=str(reader),
        executable_sha256='0' * 64,
        sampler_id='test-blender',
        evidence_root=tmp_path / 'evidence',
    )
    assert sampler(source, {})['reason_code'] == 'MOTION_SAMPLER_EXECUTABLE_CHANGED_OR_MISSING'
    pinned = MotionSourceSampler(
        executable=str(reader),
        executable_sha256=sha256_file(reader),
        sampler_id='test-blender',
        evidence_root=tmp_path / 'evidence',
    )
    assert pinned(other, {})['reason_code'] == 'MOTION_SAMPLER_FORMAT_UNSUPPORTED'
    # Both refusals are decisions about the pinned reader and the input name: nothing ran.
    assert not (tmp_path / 'evidence').exists()
    failed = pinned(source, {})
    assert failed['state'] == 'failed' and failed['reason_code'] == 'MOTION_SAMPLER_PROCESS_FAILED'


def test_sampler_requires_a_finite_bounded_timeout(tmp_path):
    with pytest.raises(ValueError, match='MOTION_SAMPLER_CONFIGURATION_INVALID'):
        MotionSourceSampler(
            executable=str(tmp_path / 'missing.exe'),
            executable_sha256='1' * 64,
            sampler_id='test-blender',
            evidence_root=tmp_path / 'evidence',
            timeout=0,
        )


def pose_response(**overrides):
    rest = [
        {'bone': 'root', 'parent': None, 'matrix_local': _identity()},
        {'bone': 'tip', 'parent': 'root', 'matrix_local': _identity(1.0)},
    ]
    samples = [
        {
            'frame': 1,
            'poses': [
                {'bone': 'root', 'matrix': _identity(), 'values': [0.0] * 10},
                {'bone': 'tip', 'matrix': _identity(0.25), 'values': [0.0] * 10},
            ],
        }
    ]
    value = {
        'nonce': NONCE,
        'source_sha256': SOURCE_SHA,
        'format': 'fbx',
        'blender_version': '4.5.8',
        'mode': 'pose',
        'armature': 'Rig',
        'bone_count': len(BONES),
        'bones': list(BONES),
        'rest': rest,
        'action': None,
        'frame_start': None,
        'frame_end': None,
        'fps_numerator': 24,
        'fps_denominator': 1,
        'sample_frames': [1],
        'samples': samples,
        'distinct_pose': False,
        'measurement_scope': 'host export read as one armature-space pose',
        'animation_scope': 'pose only; no action playback claim',
    }
    value.update(overrides)
    return value


def test_pose_reader_accepts_one_host_pose_without_claiming_movement():
    measurements = evaluate_pose_response(pose_response(), nonce=NONCE, source_sha256=SOURCE_SHA)
    assert measurements['mode'] == 'pose' and measurements['action'] is None
    assert measurements['skeleton']['bones'] == BONES
    assert measurements['pose_digest'] and measurements['skeleton']['rest_pose_digest']
    assert len(measurements['pose_samples']) == 1
    assert measurements['fps']['numerator'] == 24 and measurements['fps']['denominator'] == 1


def test_pose_reader_refuses_wrong_mode_unbound_or_empty_answers():
    with pytest.raises(ValueError, match='MOTION_SOURCE_RESPONSE_MODE_MISMATCH'):
        evaluate_pose_response(response(), nonce=NONCE, source_sha256=SOURCE_SHA)
    with pytest.raises(ValueError, match='MOTION_SOURCE_RESPONSE_NOT_BOUND'):
        evaluate_pose_response(
            pose_response(), nonce='3b1f0d16-0b34-4a1a-9b0f-1f0a1a2b3c4d', source_sha256=SOURCE_SHA
        )
    with pytest.raises(ValueError, match='MOTION_SOURCE_SAMPLES_UNOBSERVED'):
        evaluate_pose_response(
            pose_response(samples=[], sample_frames=[]), nonce=NONCE, source_sha256=SOURCE_SHA
        )
    with pytest.raises(ValueError, match='MOTION_SOURCE_NO_ACTION'):
        evaluate_pose_response(
            pose_response(refusal='MOTION_SOURCE_NO_ACTION'), nonce=NONCE, source_sha256=SOURCE_SHA
        )
    with pytest.raises(ValueError, match='MOTION_SOURCE_SAMPLE_BONE_MISMATCH'):
        shuffled = pose_response()
        shuffled['samples'][0]['poses'] = list(reversed(shuffled['samples'][0]['poses']))
        evaluate_pose_response(shuffled, nonce=NONCE, source_sha256=SOURCE_SHA)


def test_pose_mode_is_stored_and_sent_to_the_reader(tmp_path):
    source = tmp_path / ('pose' + MOTION_SUFFIX)
    source.write_bytes(b'not an fbx yet')
    reader = Path(__file__).resolve().parents[1] / '.venv' / 'Scripts' / 'python.exe'
    with pytest.raises(ValueError, match='MOTION_SAMPLER_CONFIGURATION_INVALID'):
        MotionSourceSampler(
            executable=str(reader),
            executable_sha256=sha256_file(reader),
            sampler_id='test-blender',
            evidence_root=tmp_path / 'evidence',
            mode='clip+',
        )
    sampler = MotionSourceSampler(
        executable=str(reader),
        executable_sha256=sha256_file(reader),
        sampler_id='test-blender',
        evidence_root=tmp_path / 'evidence',
        mode='pose',
    )
    assert sampler.mode == 'pose'
    result = sampler(source, {})
    assert result['reason_code'] == 'MOTION_SAMPLER_PROCESS_FAILED'
    request = json.loads(
        (Path(result['evidence_path']) / 'request.json').read_text(encoding='utf-8')
    )
    assert request['mode'] == 'pose'
