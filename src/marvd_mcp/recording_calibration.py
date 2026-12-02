"""Derive installer cadence from authenticated native recording and authored USD.

This reads prior evidence, never updates its outcome or certifies a new recording.
"""

from __future__ import annotations

import json
import math
import sqlite3
from fractions import Fraction
from pathlib import Path

from .artifacts.paths import checked_path, file_record
from .artifacts.usd_cache import read_usd_cache
from .current_animation import _LIMITS, _mesh_paths
from .qt_dependencies import QT_VERSION
from .qt_recording_observer import NativeQtRecordingReader
from .shared.bootstrap import verify_bundle
from .shared.codec import NativeCodec
from .shared.config_codec import compute_config_digest, load_bridge_config, read_secret
from .shared.protocol import strict_uuid, validate_receipt, validate_request


def _require(condition, reason):
    if not condition:
        raise ValueError('HOST_CADENCE_' + reason)


def _stopped_readback(config, secret, binding, export_request, expected):
    """Find the original signed Qt observation, without creating a new app read."""
    database = Path(config['state_root']) / 'state-v3.sqlite3'
    with sqlite3.connect(database.as_uri() + '?mode=ro', uri=True) as connection:
        connection.execute('PRAGMA query_only=ON')
        rows = connection.execute(
            "SELECT payload,receipt FROM requests WHERE "
            "json_extract(CAST(payload AS TEXT),'$.session_id')=? AND "
            "json_extract(CAST(payload AS TEXT),'$.operation.capability_id')=? "
            "ORDER BY updated_at DESC LIMIT 64",
            (export_request['session_id'], 'workflow.qt_animation_state'),
        ).fetchall()
    for payload, receipt in rows:
        if receipt is None:
            continue
        request = validate_request(json.loads(payload), secret)
        result = validate_receipt(json.loads(receipt), request, secret)['operation_result']
        if (
            request['config_sha256'] == export_request['config_sha256']
            and request['contract_sha256'] == binding['contract_sha256']
            and request['instance'] == export_request['instance']
            and request['document_id'] == export_request['document_id']
            and result['native_started'] is True
            and result['transport_state'] == 'responded'
            and result['api_outcome'] == 'success'
            and result['effect_state'] == 'none'
            and NativeCodec().decode(result['result']) == expected
        ):
            return request['request_id']
    raise ValueError('HOST_CADENCE_SIGNED_STOP_READBACK_REQUIRED')


def load_recording_calibration(deployment_path: Path, job_id: str) -> dict:
    """Accept a completed cadence component of this deployment, including in a failed job."""
    strict_uuid(job_id)
    deployment = json.loads(Path(deployment_path).read_text(encoding='utf-8'))
    anchor = Path(deployment['deployment_path']).resolve(strict=True)
    _require(json.loads(anchor.read_text(encoding='utf-8')) == deployment, 'ANCHOR_MISMATCH')
    version = deployment['profile_version']
    _require(version in (3, 4), 'RECEIPT_VERSION_UNSUPPORTED')
    config = load_bridge_config(deployment['sidecar_path'])
    _require(
        config == deployment['config']
        and compute_config_digest(config) == deployment['config_sha256'],
        'CONFIG_MISMATCH',
    )
    verify_bundle(deployment['bundle_root'], deployment['bundle_id'])
    secret = read_secret(config)
    database = Path(deployment['broker_root']) / 'jobs.sqlite3'
    with sqlite3.connect(database.as_uri() + '?mode=ro', uri=True) as connection:
        connection.execute('PRAGMA query_only=ON')
        row = connection.execute(
            'SELECT state,request_json,result_json FROM jobs WHERE id=?', (job_id,)
        ).fetchone()
    _require(row is not None and row[0] in {'completed', 'failed'}, 'TERMINAL_JOB_REQUIRED')
    request, result = json.loads(row[1]), json.loads(row[2])
    _require(type(request) is dict and type(result) is dict, 'JOB_RESULT_INVALID')
    _require(Path(request['deployment']).resolve(strict=True) == anchor, 'JOB_DEPLOYMENT_MISMATCH')
    route = request.get('domain'), request.get('profile_id')
    if route == ('animation', 'record_current'):
        candidate = result
    elif route == ('animation', 'measure_motion_cadence'):
        _require(
            row[0] == 'completed'
            and result.get('scope') == 'measured_host_recording_cadence'
            and result.get('animation_complete') is False,
            'MEASUREMENT_COMPONENT_REQUIRED',
        )
        candidate = result.get('cadence_measurement', {})
    elif route == ('recipe', 'final.animation'):
        lifecycle = result.get('lifecycle')
        candidate = lifecycle.get('cadence_measurement') if type(lifecycle) is dict else None
    else:
        raise ValueError('HOST_CADENCE_JOB_PROFILE_UNSUPPORTED')
    _require(
        type(candidate) is dict
        and candidate.get('status') == 'completed'
        and all(
            candidate.get(k) is True
            for k in (
                'recording_complete',
                'native_recording_verified',
                'exported_cache_geometry_verified',
                'exact_sample_coverage_verified',
            )
        ),
        'COMPLETED_COMPONENT_REQUIRED',
    )
    qt_after_cache = candidate.get('qt_after_cache')
    _require(
        type(qt_after_cache) is dict and qt_after_cache.get('recording_armed') is False,
        'RECORDING_STOP_UNOBSERVED',
    )
    native = {}
    bindings = deployment['native_bindings']
    if version == 4:
        from .recording_calibration_v4 import read_cadence_sequence

        native, stopped_request = read_cadence_sequence(
            deployment, config, secret, job_id, candidate
        )
    for phase, capability in (
        ('recording', 'api.utility_api.RunAnimationRecording'),
        ('export', 'api.export_api.ExportUSDW'),
    ):
        if version == 4:
            signed_request, value = native[phase]
        else:
            signed_request = validate_request(candidate['signed_' + phase + '_request'], secret)
            receipt = validate_receipt(
                candidate['signed_' + phase + '_receipt'], signed_request, secret
            )
            value = receipt['operation_result']
        _require(
            signed_request['config_sha256'] == deployment['config_sha256']
            and signed_request['contract_sha256'] == bindings[capability]['contract_sha256']
            and signed_request['operation']['capability_id'] == capability
            and signed_request['document_id'] == candidate['document']['document_id']
            and signed_request['instance'] == candidate['document']['instance'],
            'SIGNED_SCOPE_MISMATCH',
        )
        _require(
            value['native_started'] is True
            and value['transport_state'] == 'responded'
            and value['api_outcome'] == 'success'
            and value['postcondition_state'] == 'passed'
            and value['effect_state'] == 'applied'
            and value['evidence_origin'] == 'md_native',
            'NATIVE_RESULT_UNCONFIRMED',
        )
        native[phase] = (signed_request, value)
    _require(
        native['recording'][0]['session_id'] == native['export'][0]['session_id'],
        'SESSION_MISMATCH',
    )
    if version == 3:
        stopped_request = _stopped_readback(
            config,
            secret,
            bindings['workflow.qt_animation_state'],
            native['export'][0],
            candidate['qt_after_cache'],
        )
    path = checked_path(
        Path(candidate['cache_artifact']['path']),
        tuple(Path(p).resolve() for p in config['artifact_roots']),
    )
    before = file_record(path, _LIMITS)
    exports = native['export'][1]['artifacts']
    _require(
        native['export'][0]['operation']['args'][0] == str(path)
        and before['sha256'] == candidate['cache_artifact']['sha256']
        and len(
            [
                a
                for a in exports
                if a.get('path') == str(path) and a.get('sha256') == before['sha256']
            ]
        )
        == 1,
        'CACHE_RECEIPT_MISMATCH',
    )
    requested = candidate['range']
    start, end = requested['start_frame'], requested['end_frame']
    _require(
        type(start) is int and type(end) is int and 0 <= start < end and end - start < 10_000,
        'SAMPLE_RANGE_INVALID',
    )
    capture = native['recording'][0]['operation']['args']
    _require(
        len(capture) == 2
        and all(type(v) in (int, float) and math.isfinite(v) for v in capture)
        and capture[0] <= start
        and capture[1] >= end,
        'CAPTURE_RANGE_MISMATCH',
    )
    observed = read_usd_cache(
        path,
        mesh_paths=_mesh_paths(path),
        limits=_LIMITS,
        max_samples=end - start + 1,
        allow_local_material_connections=True,
    )
    _require(
        before == file_record(path, _LIMITS) and before['sha256'] == observed['cache_sha256'],
        'CACHE_CHANGED',
    )
    rate = Fraction(str(observed['metadata']['stage_metadata']['timeCodesPerSecond']))
    _require(
        rate == Fraction(requested['fps_numerator'], requested['fps_denominator'])
        and 0 < rate <= 1000
        and observed['authored_time_codes'] == list(range(start, end + 1))
        and observed['recorded_frame_count'] == end - start + 1
        and all(m['distinct_point_samples'] >= 2 for m in observed['motion'].values()),
        'AUTHORED_SAMPLES_MISMATCH',
    )
    step = NativeQtRecordingReader._sample_cadence(observed['time_samples_seconds'], rate)
    _require(step == 1, 'CADENCE_UNRESOLVED')
    return {
        'scope': 'measured_host_recording_cadence',
        'runtime_fingerprint': bindings['api.utility_api.SetAnimationRecording'][
            'runtime_fingerprint'
        ],
        'qt_version': QT_VERSION,
        'fps_numerator': rate.numerator,
        'fps_denominator': rate.denominator,
        'sample_every_frames': step,
        'evidence_id': observed['evidence_id'],
        'measurement': {
            'cache_sha256': before['sha256'],
            'time_samples_seconds': observed['time_samples_seconds'],
        },
        'provenance': {
            'deployment': str(anchor),
            'job_id': job_id,
            'parent_job_state': row[0],
            'recording_request_id': native['recording'][0]['request_id'],
            'export_request_id': native['export'][0]['request_id'],
            'stopped_readback_request_id': stopped_request,
        },
    }
