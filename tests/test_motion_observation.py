"""P03 observer: the registry seam and the refusals that must precede any native call."""
import hashlib
from types import SimpleNamespace

import pytest

from marvd_mcp import motion_observation as observation
from marvd_mcp.animation_motion import MOTION_OBSERVER, resolve_motion_observer


def bridge(**overrides):
    value = SimpleNamespace(job_context=None, bindings={}, domain_profiles={}, observation_adapters={},
                            verify_authority_root=lambda: 'unused')
    for key, item in overrides.items():
        setattr(value, key, item)
    return value


def profile():
    return {'kind': 'motion_load', 'capability_id': 'api.import_api.ImportFBXW',
            'options': {}, 'runtime_fingerprint': 'a' * 64, 'timeout': 120,
            'motion_observer': MOTION_OBSERVER, 'export_options': {'bExportAvatar': True}}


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
    with pytest.raises(ValueError, match='MOTION_OBSERVER_BINDINGS_MISSING:api.export_api.ExportFBXW'):
        resolve_motion_observer(SimpleNamespace(bridge=bridge(bindings=missing,
                                                  observation_adapters=adapters)), profile())
    del adapters[MOTION_OBSERVER]
    with pytest.raises(ValueError, match='MOTION_OBSERVER_UNAVAILABLE'):
        resolve_motion_observer(SimpleNamespace(bridge=bridge(bindings=bindings,
                                                  observation_adapters=adapters)), profile())


def test_a_session_without_a_job_is_refused_before_any_native_call():
    session = SimpleNamespace(bridge=bridge())
    with pytest.raises(ValueError, match='MOTION_OBSERVE_JOB_REQUIRED'):
        observation.observe_loaded_motion(session, None, {'request_id': 'x'})


def test_sealed_export_options_and_a_pinned_reader_are_required(tmp_path):
    session = SimpleNamespace(bridge=bridge())
    with pytest.raises(ValueError, match='MOTION_OBSERVE_AVATAR_EXPORT_OPTIONS_UNOBSERVED'):
        observation._export_options(session)
    with pytest.raises(ValueError, match='MOTION_OBSERVE_CONSUMER_UNAVAILABLE'):
        observation._sampler(session, mode='clip', evidence_root=tmp_path)
    garment_only = {'animation': {'motion_load': {
        'export_options': {'bExportGarment': True, 'bExportAvatar': False}}}}
    with pytest.raises(ValueError, match='MOTION_OBSERVE_AVATAR_EXPORT_OPTIONS_UNOBSERVED'):
        observation._export_options(SimpleNamespace(bridge=bridge(domain_profiles=garment_only)))
    avatar = {'animation': {'motion_load': {
        'export_options': {'bExportGarment': False, 'bExportAvatar': True}}}}
    sealed = SimpleNamespace(bridge=bridge(domain_profiles=avatar))
    assert observation._export_options(sealed) == {'bExportGarment': False, 'bExportAvatar': True}
    reader = tmp_path / 'reader.exe'
    reader.write_bytes(b'reader')
    consumer = {'kind': 'blender_mesh_import', 'executable': str(reader),
                'executable_sha256': hashlib.sha256(b'reader').hexdigest()}
    with_both = SimpleNamespace(bridge=bridge(domain_profiles={
        'animation': {'motion_load': {'export_options': {'bExportAvatar': True}}},
        'export': {'obj_export': {'consumer': consumer}}}))
    sampler = observation._sampler(with_both, mode='pose', evidence_root=tmp_path / 'evidence')
    assert sampler.mode == 'pose'
    assert sampler.executable == reader.resolve()


def test_a_changed_source_file_is_refused_before_reading_frames(tmp_path, monkeypatch):
    source = tmp_path / 'walk.fbx'
    source.write_bytes(b'changed after the request was sealed')
    monkeypatch.setattr(observation, '_job_motion', lambda session: {
        'path': str(source), 'source_sha256': 'b' * 64, 'rest_pose_sha256': 'c' * 64,
        'authorized_local_source': True})
    session = SimpleNamespace(bridge=bridge())
    with pytest.raises(ValueError, match='MOTION_OBSERVE_SOURCE_CHANGED'):
        observation.observe_loaded_motion(session, None, {'request_id': 'x'})
