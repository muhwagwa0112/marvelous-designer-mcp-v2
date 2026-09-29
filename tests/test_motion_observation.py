"""P03 observer: the registry seam and the refusals that must precede any native call."""

import hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from marvd_mcp import motion_observation as observation
from marvd_mcp.animation_motion import MOTION_OBSERVER, resolve_motion_observer


def bridge(**overrides):
    value = SimpleNamespace(
        job_context=None,
        bindings={},
        domain_profiles={},
        observation_adapters={},
        verify_authority_root=lambda: 'unused',
    )
    for key, item in overrides.items():
        setattr(value, key, item)
    return value


def profile():
    return {
        'kind': 'motion_load',
        'capability_id': 'api.import_api.ImportFBXW',
        'options': {},
        'runtime_fingerprint': 'a' * 64,
        'timeout': 120,
        'motion_observer': MOTION_OBSERVER,
        'export_profile': {
            'profile': {'options': {'bExportAvatar': True, 'bExportGarment': False}},
            'binding': {'runtime_fingerprint': 'a' * 64},
        },
    }


def test_the_observer_is_the_name_the_profile_requires_and_declares_its_bindings():
    assert observation.MOTION_OBSERVER == MOTION_OBSERVER
    assert observation.observe_loaded_motion.required_bindings == observation.REQUIRED_BINDINGS
    assert 'api.export_api.ExportFBXW' in observation.REQUIRED_BINDINGS
    assert 'api.utility_api.SetCurrentAnimationFrame' in observation.REQUIRED_BINDINGS


def test_the_registry_accepts_it_only_with_its_capabilities_bound():
    adapters = {MOTION_OBSERVER: observation.observe_loaded_motion}
    bindings = {capability: {} for capability in observation.REQUIRED_BINDINGS}
    live = SimpleNamespace(bridge=bridge(bindings=bindings, observation_adapters=adapters))
    assert resolve_motion_observer(live, profile()) is observation.observe_loaded_motion
    missing = {capability: {} for capability in observation.REQUIRED_BINDINGS[:-1]}
    with pytest.raises(
        ValueError, match='MOTION_OBSERVER_BINDINGS_MISSING:api.export_api.ExportFBXW'
    ):
        resolve_motion_observer(
            SimpleNamespace(bridge=bridge(bindings=missing, observation_adapters=adapters)),
            profile(),
        )
    del adapters[MOTION_OBSERVER]
    with pytest.raises(ValueError, match='MOTION_OBSERVER_UNAVAILABLE'):
        resolve_motion_observer(
            SimpleNamespace(bridge=bridge(bindings=bindings, observation_adapters=adapters)),
            profile(),
        )


def test_a_session_without_a_job_is_refused_before_any_native_call():
    session = SimpleNamespace(bridge=bridge())
    with pytest.raises(ValueError, match='MOTION_OBSERVE_JOB_REQUIRED'):
        observation.observe_loaded_motion(session, None, {'request_id': 'x'})


def test_sealed_export_profile_and_a_pinned_reader_are_required(tmp_path):
    session = SimpleNamespace(bridge=bridge())
    with pytest.raises(ValueError, match='MOTION_OBSERVE_AVATAR_EXPORT_PROFILE_UNOBSERVED'):
        observation.export_profile(session)
    with pytest.raises(ValueError, match='MOTION_OBSERVE_CONSUMER_UNAVAILABLE'):
        observation._sampler(session, mode='clip', evidence_root=tmp_path)
    garment_only = {
        'animation': {
            'motion_load': {
                'export_profile': {
                    'profile': {'options': {'bExportGarment': True, 'bExportAvatar': False}},
                    'binding': {'runtime_fingerprint': 'a' * 64},
                }
            }
        }
    }
    with pytest.raises(ValueError, match='MOTION_OBSERVE_AVATAR_EXPORT_PROFILE_UNOBSERVED'):
        observation.export_profile(SimpleNamespace(bridge=bridge(domain_profiles=garment_only)))
    avatar = {
        'animation': {
            'motion_load': {
                'export_profile': {
                    'profile': {'options': {'bExportGarment': False, 'bExportAvatar': True}},
                    'binding': {'runtime_fingerprint': 'a' * 64},
                }
            }
        }
    }
    sealed = SimpleNamespace(bridge=bridge(domain_profiles=avatar))
    assert observation.export_profile(sealed)['profile']['options']['bExportAvatar'] is True
    reader = tmp_path / 'reader.exe'
    reader.write_bytes(b'reader')
    consumer = {
        'kind': 'blender_mesh_import',
        'executable': str(reader),
        'executable_sha256': hashlib.sha256(b'reader').hexdigest(),
    }
    with_both = SimpleNamespace(
        bridge=bridge(
            domain_profiles={
                'animation': {
                    'motion_load': {
                        'export_profile': {
                            'profile': {
                                'options': {'bExportAvatar': True, 'bExportGarment': False}
                            },
                            'binding': {'runtime_fingerprint': 'a' * 64},
                        }
                    }
                },
                'export': {'obj_export': {'consumer': consumer}},
            }
        )
    )
    sampler = observation._sampler(with_both, mode='pose', evidence_root=tmp_path / 'evidence')
    assert sampler.mode == 'pose'
    assert sampler.executable == reader.resolve()


def test_a_changed_source_file_is_refused_before_reading_frames(tmp_path, monkeypatch):
    source = tmp_path / 'walk.fbx'
    source.write_bytes(b'changed after the request was sealed')
    monkeypatch.setattr(
        observation,
        '_job_motion',
        lambda session: {
            'path': str(source),
            'source_sha256': 'b' * 64,
            'rest_pose_sha256': 'c' * 64,
            'authorized_local_source': True,
        },
    )
    session = SimpleNamespace(bridge=bridge())
    with pytest.raises(ValueError, match='MOTION_OBSERVE_SOURCE_CHANGED'):
        observation.observe_loaded_motion(session, None, {'request_id': 'x'})


def avatar_export_profile(**overrides):
    from marvd_mcp.presets.export_profiles import EXPORT_FIELD_TYPES

    options = {name: False for name, kind in EXPORT_FIELD_TYPES.items() if kind == 'bool'}
    options.update(
        bExportAvatar=True,
        bExportGarment=False,
        bExportFabric=True,
        bThin=True,
        bSingleObject=False,
        unifiedTextureSize=2048.0,
        unifiedTextureFillSeamSize=0,
        unifiedTextureBakeMargin=0.0,
        scale=0.1,
        axisX=0,
        axisY=1,
        axisZ=2,
        bInvertX=False,
        bInvertY=False,
        bInvertZ=False,
    )
    options.pop('bExportAnimation', None)
    options.update(overrides.pop('options', {}))
    entry = {
        'profile': {
            'id': 'motion_export',
            'format': 'fbx',
            'coordinates': {
                'unit': 'mm',
                'meters_per_unit': 0.001,
                'scale': 0.1,
                'axes': ['X', 'Y', 'Z'],
                'native_axes': [0, 1, 2],
                'invert': [False, False, False],
                'evidence_id': 'e',
            },
            'options': options,
            'required_level': 'dependency_closure',
            'require_uv': False,
            'require_materials': False,
            'material_scope': 'current_colorway',
            'expected_files': ['motion.fbx'],
        },
        'binding': {
            'approval_id': 'a',
            'runtime_fingerprint': 'f' * 64,
            'coordinate_evidence_id': 'e',
            'option_fields': {
                'ImportExportOption': {
                    name: kind
                    for name, kind in EXPORT_FIELD_TYPES.items()
                    if name != 'bExportAnimation'
                }
            },
            'inactive_fields': [],
            'unavailable_fields': ['bExportAnimation'],
            'unavailable_field_evidence': {'bExportAnimation': 'AttributeError'},
        },
    }
    entry.update(overrides)
    return entry


def test_the_observation_export_is_built_by_the_reviewed_export_compiler(tmp_path):
    from marvd_mcp.presets.export_profiles import ExportError

    profiles = {'animation': {'motion_load': {'export_profile': avatar_export_profile()}}}
    live = SimpleNamespace(bridge=bridge(domain_profiles=profiles))
    target = tmp_path / 'pose-0.fbx'
    operation = observation._export_operation(live, target)
    assert operation['capability_id'] == 'api.export_api.ExportFBXW'
    assert operation['args'][0] == str(target)
    envelope = operation['args'][1]
    assert envelope['$codec'] == 'native' and envelope['type'] == 'ImportExportOption'
    assert envelope['fields']['bExportAvatar'] is True
    broken = {
        'animation': {
            'motion_load': {
                'export_profile': avatar_export_profile(
                    options={'bExportAvatar': False, 'bExportGarment': True}
                )
            }
        }
    }
    with pytest.raises(ValueError, match='MOTION_OBSERVE_AVATAR_EXPORT_PROFILE_UNOBSERVED'):
        observation._export_operation(
            SimpleNamespace(bridge=bridge(domain_profiles=broken)), target
        )
    incomplete = {'animation': {'motion_load': {'export_profile': avatar_export_profile()}}}
    entry = incomplete['animation']['motion_load']['export_profile']
    entry['profile']['options'] = {
        key: value for key, value in entry['profile']['options'].items() if key != 'bThin'
    }
    with pytest.raises(ExportError, match='EXPLICIT_EXPORT_OPTIONS_REQUIRED'):
        observation._export_operation(
            SimpleNamespace(bridge=bridge(domain_profiles=incomplete)), target
        )


def test_the_alembic_export_is_recorded_as_evidence_not_as_a_gate(tmp_path):
    class ExportSession:
        """A session whose export call writes the target, like the host does."""

        def __init__(self, profiles):
            self.bridge = bridge(domain_profiles=profiles)
            self.calls = []

        def call(self, operation, *, timeout, observed_preconditions=()):
            self.calls.append(operation)
            Path(operation['args'][0]).write_bytes(b'alembic-archive')
            return {
                'transport_state': 'responded',
                'api_outcome': 'success',
                'postcondition_state': 'passed',
                'effect_state': 'applied',
                'request_id': 'abc-1',
                'reason_code': None,
            }

    profiles = {
        'animation': {
            'motion_load': {
                'alembic_export_profile': avatar_export_profile(
                    profile={
                        'id': 'alembic_export',
                        'format': 'alembic',
                        'coordinates': {
                            'unit': 'mm',
                            'meters_per_unit': 0.001,
                            'scale': 0.1,
                            'axes': ['X', 'Y', 'Z'],
                            'native_axes': [0, 1, 2],
                            'invert': [False, False, False],
                            'evidence_id': 'e',
                        },
                        'options': avatar_export_profile()['profile']['options'],
                        'required_level': 'dependency_closure',
                        'require_uv': False,
                        'require_materials': False,
                        'material_scope': 'current_colorway',
                        'expected_files': ['motion.abc'],
                    }
                )
            }
        }
    }
    session = ExportSession(profiles)
    evidence = observation.export_alembic_evidence(
        session, tmp_path, document_start=0.0, document_end=100.0, timeout=5
    )
    assert evidence['exists'] is True and evidence['size'] == len(b'alembic-archive')
    assert evidence['document_frame_range'] == [0.0, 100.0]
    assert session.calls[0]['function'] == 'ExportAlembicW'
    assert session.calls[0]['args'][0].endswith('motion.abc')
    written = tmp_path / 'alembic-export.json'
    assert written.is_file() and '"api_outcome": "success"' in written.read_text(encoding='utf-8')
    assert (
        observation.export_alembic_evidence(
            SimpleNamespace(bridge=bridge()),
            tmp_path,
            document_start=0.0,
            document_end=1.0,
            timeout=5,
        )
        is None
    )


class FrameSession:
    """The least a frame-range read needs: bound capabilities and one receipt per call."""

    def __init__(self, results):
        self.bridge = bridge(
            bindings={
                'api.utility_api.GetAnimationLayerFrameRange': {},
                'api.utility_api.GetStartAnimationFrame': {},
                'api.utility_api.GetEndAnimationFrame': {},
                'api.utility_api.RunAnimationRecording': {},
            }
        )
        self.results = list(results)
        self.calls = []
        self.preconditions = []

    def call(self, operation, *, timeout, observed_preconditions=()):
        self.calls.append(operation['capability_id'])
        self.preconditions.append(tuple(observed_preconditions))
        value = self.results.pop(0)
        return {
            'transport_state': 'responded',
            'api_outcome': 'success',
            'postcondition_state': 'not_applicable',
            'effect_state': 'none',
            'request_id': 'r' + str(len(self.calls)),
            'result': value,
        }


class RecordingSession(FrameSession):
    """A settled recording receipt plus the layer range the same call observed."""

    def call(self, operation, *, timeout, observed_preconditions=()):
        if operation['function'] == 'RunAnimationRecording':
            self.calls.append(operation['capability_id'])
            self.preconditions.append(tuple(observed_preconditions))
            return {
                'transport_state': 'responded',
                'api_outcome': 'success',
                'postcondition_state': 'passed',
                'effect_state': 'applied',
                'request_id': 'recording',
                'result': None,
            }
        return super().call(
            operation, timeout=timeout, observed_preconditions=observed_preconditions
        )


def test_the_recording_is_a_native_observation_over_the_clip_span():
    session = RecordingSession([[1.0, 25.0]])
    recorded = observation._record_animation(session, 1, 25, timeout=5)
    assert recorded['requested_range'] == [1.0, 25.0]
    assert recorded['layer_after_recording']['frame_end'] == 25.0
    assert session.calls == [
        'api.utility_api.RunAnimationRecording',
        'api.utility_api.GetAnimationLayerFrameRange',
    ]
    assert session.preconditions[0] == ('owned_fixture_checkpoint',)


def test_an_unsettled_recording_is_refused():
    class Unsettled(RecordingSession):
        def call(self, operation, *, timeout, observed_preconditions=()):
            if operation['function'] == 'RunAnimationRecording':
                self.calls.append(operation['capability_id'])
                return {
                    'transport_state': 'responded',
                    'api_outcome': 'success',
                    'postcondition_state': 'failed',
                    'effect_state': 'unknown',
                    'request_id': 'recording',
                    'result': None,
                    'reason_code': 'READBACK_MISMATCH',
                }
            return super().call(
                operation, timeout=timeout, observed_preconditions=observed_preconditions
            )

    with pytest.raises(ValueError, match='MOTION_OBSERVE_RECORDING_UNSETTLED:READBACK_MISMATCH'):
        observation._record_animation(Unsettled([[1.0, 25.0]]), 1, 25, timeout=5)


def test_the_animation_layer_range_wins_over_the_document_range():
    session = FrameSession([[1.0, 25.0]])
    assert observation._layer_range(session, timeout=5) == {
        'layer': 0,
        'frame_start': 1.0,
        'frame_end': 25.0,
        'request_id': 'r1',
    }
    assert session.calls == ['api.utility_api.GetAnimationLayerFrameRange']


def test_an_absent_layer_range_is_reported_absent_not_read_as_a_frame(monkeypatch):
    sentinel = [
        {'$codec': 'animation_frame_value', 'state': 'invalid_sentinel', 'raw': -3.4e38},
        {'$codec': 'animation_frame_value', 'state': 'invalid_sentinel', 'raw': -3.4e38},
    ]
    monkeypatch.setattr(observation, 'returned', lambda receipt: receipt['result'])
    assert observation._layer_range(FrameSession([sentinel]), timeout=5) is None
    monkeypatch.undo()
    assert observation._layer_range(FrameSession([[25.0, 25.0]]), timeout=5) is None
    unbound = SimpleNamespace(bridge=bridge())
    assert observation._layer_range(unbound, timeout=5) is None


def test_the_host_is_sampled_at_the_same_physical_times_as_the_source():
    source = {'sample_frames': [1, 13, 25], 'frame_start': 1.0, 'fps': 24.0}
    host = {'fps': 30.0, 'frame_start': 0.0, 'evidence_id': 'control'}
    samples = observation._sample_frames(source, host, document_start=0.0, document_end=100.0)
    # 24 fps source frames 1/13/25 are 0.0/0.5/1.0 s; at 30 fps those are host frames 0/15/30,
    # not 1/13/25.
    assert [s['seconds'] for s in samples] == [0.0, 0.5, 1.0]
    assert [s['host_frame'] for s in samples] == [0.0, 15.0, 30.0]
    same = observation._sample_frames(
        source, {**host, 'fps': 24.0, 'frame_start': 1.0}, document_start=0.0, document_end=100.0
    )
    assert [s['host_frame'] for s in same] == [1.0, 13.0, 25.0]
    with pytest.raises(ValueError, match='MOTION_OBSERVE_HOST_TIMEBASE_UNOBSERVED'):
        observation._sample_frames(source, None, document_start=0.0, document_end=100.0)
    with pytest.raises(ValueError, match='MOTION_OBSERVE_SOURCE_TIMEBASE_UNOBSERVED'):
        observation._sample_frames(
            {'sample_frames': [1, 13]}, host, document_start=0.0, document_end=100.0
        )
    with pytest.raises(ValueError, match='MOTION_OBSERVE_SOURCE_FRAME_OUTSIDE_HOST_RANGE:150'):
        observation._sample_frames(
            {**source, 'sample_frames': [1, 121]}, host, document_start=0.0, document_end=100.0
        )
    with pytest.raises(ValueError, match='MOTION_OBSERVE_SOURCE_FRAMES_UNOBSERVED'):
        observation._sample_frames(
            {**source, 'sample_frames': [7]}, host, document_start=0.0, document_end=100.0
        )
