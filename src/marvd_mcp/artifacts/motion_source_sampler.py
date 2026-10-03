"""Real Blender read of an FBX motion source: provenance, skeleton, timebase, pose samples.

Measures the source file itself. It never speaks about the loaded motion inside Marvelous
Designer: the source's own rest pose and sampled poses are the comparison basis for the
separate native observation, so provenance (bytes, path) and semantics (skeleton, time range,
sampled poses) are reported apart and never conflated.
"""

from __future__ import annotations

import math
import os
import subprocess
from fractions import Fraction
from pathlib import Path
from uuid import uuid4

from ..atomic import sha256_file
from ..shared.codec import canonical_bytes, digest, loads
from ..shared.protocol import sha256

SAMPLE_COUNT = 3
MOTION_SUFFIX = '.fbx'
MODES = ('clip', 'pose')


def _numbers(values, *, count):
    if type(values) is not list or len(values) != count:
        raise ValueError('MOTION_SOURCE_VECTOR_INVALID')
    result = [float(value) for value in values]
    if any(not math.isfinite(value) for value in result):
        raise ValueError('MOTION_SOURCE_VECTOR_INVALID')
    return result


def evaluate_motion_source_response(response, *, nonce, source_sha256):
    """Turn one Blender response into the source facts the observer compares against.

    Every refusal here is a property of the measured source (or of the response binding),
    never of the later native load.
    """
    if type(response) is not dict:
        raise ValueError('MOTION_SOURCE_RESPONSE_INVALID')
    if response.get('nonce') != nonce or response.get('source_sha256') != source_sha256:
        raise ValueError('MOTION_SOURCE_RESPONSE_NOT_BOUND')
    if response.get('format') != 'fbx' or not response.get('blender_version'):
        raise ValueError('MOTION_SOURCE_RESPONSE_INVALID')
    if response.get('refusal') is not None:
        # The reader measured a source that cannot carry a motion; name it exactly.
        raise ValueError(str(response['refusal']) or 'MOTION_SOURCE_REFUSED')
    bones = response.get('bones')
    rest = response.get('rest')
    if type(bones) is not list or not bones or type(rest) is not list or len(rest) != len(bones):
        raise ValueError('MOTION_SOURCE_SKELETON_UNOBSERVED')
    if bones != sorted(bones) or len(set(bones)) != len(bones):
        raise ValueError('MOTION_SOURCE_BONE_ORDER_UNSTABLE')
    rest_rows = []
    for row in rest:
        if (
            type(row) is not dict
            or row.get('bone') not in bones
            or (row.get('parent') is not None and row.get('parent') not in bones)
        ):
            raise ValueError('MOTION_SOURCE_REST_POSE_INVALID')
        rest_rows.append(
            {
                'bone': row['bone'],
                'parent': row.get('parent'),
                'matrix_local': _numbers(row.get('matrix_local'), count=16),
            }
        )
    if [row['bone'] for row in rest_rows] != bones:
        raise ValueError('MOTION_SOURCE_BONE_ORDER_UNSTABLE')
    try:
        fps = Fraction(
            int(response.get('fps_numerator')), int(response.get('fps_denominator') or 1)
        )
    except (TypeError, ValueError, ZeroDivisionError):
        raise ValueError('MOTION_SOURCE_FPS_UNOBSERVED') from None
    start, end = response.get('frame_start'), response.get('frame_end')
    if fps <= 0 or type(start) not in (int, float) or type(end) not in (int, float):
        raise ValueError('MOTION_SOURCE_FPS_UNOBSERVED')
    if (
        not math.isfinite(float(start))
        or not math.isfinite(float(end))
        or float(end) <= float(start)
    ):
        raise ValueError('MOTION_SOURCE_RANGE_EMPTY')
    if not response.get('action'):
        raise ValueError('MOTION_SOURCE_NO_ACTION')
    frames = response.get('sample_frames')
    samples = response.get('samples')
    if type(frames) is not list or type(samples) is not list or len(frames) != len(samples):
        raise ValueError('MOTION_SOURCE_SAMPLES_UNOBSERVED')
    if len(frames) < 2 or len(set(frames)) != len(frames):
        raise ValueError('MOTION_SOURCE_SAMPLES_UNOBSERVED')
    if any(type(frame) is not int or not float(start) <= frame <= float(end) for frame in frames):
        raise ValueError('MOTION_SOURCE_SAMPLE_FRAME_OUT_OF_RANGE')
    if response.get('distinct_pose') is not True:
        raise ValueError('MOTION_SOURCE_CLIP_IS_STATIC')
    sample_rows = []
    for sample in samples:
        if (
            type(sample) is not dict
            or type(sample.get('poses')) is not list
            or len(sample['poses']) != len(bones)
        ):
            raise ValueError('MOTION_SOURCE_SAMPLES_UNOBSERVED')
        poses = []
        for name, pose in zip(bones, sample['poses'], strict=False):
            if type(pose) is not dict or pose.get('bone') != name:
                raise ValueError('MOTION_SOURCE_SAMPLE_BONE_MISMATCH')
            poses.append({'bone': name, 'matrix': _numbers(pose.get('matrix'), count=16)})
        sample_rows.append({'frame': sample.get('frame'), 'poses': poses})
    if [sample['frame'] for sample in sample_rows] != frames:
        raise ValueError('MOTION_SOURCE_SAMPLE_ORDER_UNSTABLE')
    skeleton = {
        'armature': response.get('armature'),
        'bone_count': len(bones),
        'bones': bones,
        'rest': rest_rows,
    }
    timebase = {
        'action': response['action'],
        'frame_start': float(start),
        'frame_end': float(end),
        'fps_numerator': fps.numerator,
        'fps_denominator': fps.denominator,
        'fps': float(fps),
        'timecode_origin': 'frame_zero',
        'sample_frames': list(frames),
        'sample_seconds': [float(Fraction(frame) / fps) for frame in frames],
    }
    return {
        'source_sha256': source_sha256,
        'file_unit_cm': response.get('file_unit_cm'),
        'world_geometry': response.get('world_geometry'),
        'blender_version': response['blender_version'],
        'import_axes': response.get('import_axes'),
        'skeleton': skeleton,
        'timebase': timebase,
        'samples': sample_rows,
        'rest_pose_digest': digest({row['bone']: row['matrix_local'] for row in rest_rows}),
        'sample_digest': digest(
            [
                {'frame': sample['frame'], 'matrices': [pose['matrix'] for pose in sample['poses']]}
                for sample in sample_rows
            ]
        ),
        # Measured: two FBX exports of one unchanged rig differ by up to 6.4e-3 in their
        # imported rest matrices, so these digests are per-read evidence. Rig and clip
        # identity come from the tolerance comparison of the values, never from digest
        # equality between two reads.
        'digest_scope': 'per_read_evidence_only; identity requires the tolerance comparison',
        'measurement_scope': response.get('measurement_scope'),
        'animation_scope': response.get('animation_scope'),
    }


def evaluate_pose_response(response, *, nonce, source_sha256):
    """One host export read as a pose: no action and no distinctness claim.

    A host export of a motion it loaded carries the rig's pose; whether that pose tracks the
    animation is exactly what the comparison decides, so this reader never claims movement.
    """
    if type(response) is not dict:
        raise ValueError('MOTION_SOURCE_RESPONSE_INVALID')
    if response.get('nonce') != nonce or response.get('source_sha256') != source_sha256:
        raise ValueError('MOTION_SOURCE_RESPONSE_NOT_BOUND')
    if response.get('format') != 'fbx' or not response.get('blender_version'):
        raise ValueError('MOTION_SOURCE_RESPONSE_INVALID')
    if response.get('refusal') is not None:
        raise ValueError(str(response['refusal']) or 'MOTION_SOURCE_REFUSED')
    if response.get('mode') != 'pose':
        raise ValueError('MOTION_SOURCE_RESPONSE_MODE_MISMATCH')
    bones = response.get('bones')
    rest = response.get('rest')
    if type(bones) is not list or not bones or type(rest) is not list or len(rest) != len(bones):
        raise ValueError('MOTION_SOURCE_SKELETON_UNOBSERVED')
    if bones != sorted(bones) or len(set(bones)) != len(bones):
        raise ValueError('MOTION_SOURCE_BONE_ORDER_UNSTABLE')
    rest_rows = []
    for row in rest:
        if (
            type(row) is not dict
            or row.get('bone') not in bones
            or (row.get('parent') is not None and row.get('parent') not in bones)
        ):
            raise ValueError('MOTION_SOURCE_REST_POSE_INVALID')
        rest_rows.append(
            {
                'bone': row['bone'],
                'parent': row.get('parent'),
                'matrix_local': _numbers(row.get('matrix_local'), count=16),
            }
        )
    if [row['bone'] for row in rest_rows] != bones:
        raise ValueError('MOTION_SOURCE_BONE_ORDER_UNSTABLE')
    frames = response.get('sample_frames')
    samples = response.get('samples')
    if (
        type(frames) is not list
        or not frames
        or type(samples) is not list
        or len(frames) != len(samples)
        or len(set(frames)) != len(frames)
    ):
        raise ValueError('MOTION_SOURCE_SAMPLES_UNOBSERVED')
    pose_samples = []
    for sample in samples:
        if (
            type(sample) is not dict
            or type(sample.get('poses')) is not list
            or len(sample['poses']) != len(bones)
        ):
            raise ValueError('MOTION_SOURCE_SAMPLES_UNOBSERVED')
        poses = []
        for name, pose in zip(bones, sample['poses'], strict=False):
            if type(pose) is not dict or pose.get('bone') != name:
                raise ValueError('MOTION_SOURCE_SAMPLE_BONE_MISMATCH')
            poses.append({'bone': name, 'matrix': _numbers(pose.get('matrix'), count=16)})
        pose_samples.append({'frame': sample.get('frame'), 'poses': poses})
    if [sample['frame'] for sample in pose_samples] != frames:
        raise ValueError('MOTION_SOURCE_SAMPLE_ORDER_UNSTABLE')
    try:
        fps = Fraction(
            int(response.get('fps_numerator')), int(response.get('fps_denominator') or 1)
        )
    except (TypeError, ValueError, ZeroDivisionError):
        raise ValueError('MOTION_SOURCE_FPS_UNOBSERVED') from None
    return {
        'source_sha256': source_sha256,
        'mode': 'pose',
        'world_geometry': response.get('world_geometry'),
        'blender_version': response['blender_version'],
        'action': response.get('action'),
        'fps': {'numerator': fps.numerator, 'denominator': fps.denominator, 'fps': float(fps)},
        'skeleton': {
            'armature': response.get('armature'),
            'bone_count': len(bones),
            'bones': list(bones),
            'rest': rest_rows,
            'rest_pose_digest': digest({row['bone']: row['matrix_local'] for row in rest_rows}),
        },
        'pose_samples': pose_samples,
        'pose_digest': digest(
            [
                {'frame': sample['frame'], 'matrices': [pose['matrix'] for pose in sample['poses']]}
                for sample in pose_samples
            ]
        ),
        'measurement_scope': response.get('measurement_scope'),
        'animation_scope': response.get('animation_scope'),
    }


class MotionSourceSampler:
    """Reads one local FBX with the pinned Blender build; no native authority is involved."""

    def __init__(
        self,
        *,
        executable: str,
        executable_sha256: str,
        sampler_id: str,
        evidence_root: Path,
        timeout: float = 120,
        sample_count: int = SAMPLE_COUNT,
        mode: str = 'clip',
    ):
        sha256(executable_sha256)
        if (
            not sampler_id
            or type(timeout) not in (int, float)
            or not math.isfinite(timeout)
            or not 0 < timeout <= 300
        ):
            raise ValueError('MOTION_SAMPLER_CONFIGURATION_INVALID')
        if type(sample_count) is not int or sample_count < 2:
            raise ValueError('MOTION_SAMPLER_CONFIGURATION_INVALID')
        if mode not in MODES:
            raise ValueError('MOTION_SAMPLER_CONFIGURATION_INVALID')
        self.executable = Path(executable).resolve()
        self.expected_executable_hash = executable_sha256.lower()
        self.sampler_id, self.evidence_root, self.timeout = (
            sampler_id,
            Path(evidence_root),
            float(timeout),
        )
        self.sample_count = sample_count
        self.mode = mode

    def __call__(self, source, context: dict | None = None) -> dict:
        identifier = str(uuid4())
        base = {
            'sampler_id': self.sampler_id,
            'evidence_id': identifier,
            'evidence_origin': 'installed_blender_process',
            'state': 'unavailable',
        }
        if (
            not self.executable.is_file()
            or sha256_file(self.executable) != self.expected_executable_hash
        ):
            return {**base, 'reason_code': 'MOTION_SAMPLER_EXECUTABLE_CHANGED_OR_MISSING'}
        source = Path(source).resolve(strict=True)
        if source.suffix.lower() != MOTION_SUFFIX:
            return {**base, 'reason_code': 'MOTION_SAMPLER_FORMAT_UNSUPPORTED'}
        before_hash = sha256_file(source)
        directory = self.evidence_root / identifier
        directory.mkdir(parents=True, exist_ok=False)
        request_path, response_path = directory / 'request.json', directory / 'response.json'
        request = {
            'nonce': identifier,
            'source': str(source),
            'source_sha256': before_hash,
            'format': 'fbx',
            'sample_count': self.sample_count,
            'mode': self.mode,
        }
        request_path.write_bytes(canonical_bytes(request))
        script = Path(__file__).with_name('motion_source_measure.py')
        command = [
            str(self.executable),
            '--background',
            '--factory-startup',
            '--disable-autoexec',
            '--python-exit-code',
            '23',
            '--python',
            str(script),
            '--',
            str(request_path),
            str(response_path),
        ]
        try:
            with (directory / 'process.log').open('wb') as log:
                completed = subprocess.run(
                    command,
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    timeout=self.timeout,
                    check=False,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0,
                )
            if completed.returncode != 0 or not response_path.is_file():
                return {
                    **base,
                    'state': 'failed',
                    'reason_code': 'MOTION_SAMPLER_PROCESS_FAILED',
                    'evidence_path': str(directory),
                    'process_log': str(directory / 'process.log'),
                }
            response = loads(response_path.read_bytes())
        except subprocess.TimeoutExpired:
            return {
                **base,
                'state': 'failed',
                'reason_code': 'MOTION_SAMPLER_TIMEOUT',
                'evidence_path': str(directory),
            }
        if sha256_file(source) != before_hash:
            return {
                **base,
                'state': 'failed',
                'reason_code': 'MOTION_SAMPLER_INPUT_CHANGED',
                'evidence_path': str(directory),
            }
        try:
            evaluator = (
                evaluate_pose_response if self.mode == 'pose' else evaluate_motion_source_response
            )
            measurements = evaluator(response, nonce=identifier, source_sha256=before_hash)
        except ValueError as error:
            return {
                **base,
                'state': 'failed',
                'reason_code': str(error) or error.__class__.__name__,
                'evidence_path': str(directory),
                'response_path': str(response_path),
            }
        return {
            **base,
            'state': 'passed',
            'reason_code': None,
            'measurements': measurements,
            'evidence_path': str(directory),
            'request_path': str(request_path),
            'response_path': str(response_path),
            'response_sha256': sha256_file(response_path),
            'skipped_native_claim': 'source file facts only; loaded motion is observed separately',
        }
