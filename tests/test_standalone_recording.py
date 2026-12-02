from types import SimpleNamespace

import pytest

from marvd_mcp import standalone_recording
from marvd_mcp.advanced_runtime import build_advanced_handler


def test_standalone_recording_profile_and_target_are_fixed(monkeypatch):
    monkeypatch.setattr(standalone_recording, 'supported', lambda session: True)
    bridge = SimpleNamespace(
        bindings={standalone_recording.MODE: {'runtime_fingerprint': 'qualified'}}
    )
    session = SimpleNamespace(bridge=bridge)
    config = {'kind': 'native_recording_mode', 'runtime_fingerprint': 'qualified'}
    monkeypatch.setattr(
        standalone_recording,
        'measured_recording_controls',
        lambda fingerprint, bindings: {name: config for name in standalone_recording.TARGETS},
    )
    with pytest.raises(ValueError, match='RECORDING_MODE_PROFILE_UNSUPPORTED'):
        build_advanced_handler(session, 'toggle', config)
    with pytest.raises(ValueError, match='RECORDING_MODE_RUNTIME_MISMATCH'):
        build_advanced_handler(
            session, 'animation_record_off', dict(config, runtime_fingerprint='other')
        )
    for profile_id in ('animation_record_on', 'animation_record_off'):
        handler = build_advanced_handler(session, profile_id, config)
        with pytest.raises(ValueError, match='ADVANCED_UI_ARGUMENTS_FORBIDDEN'):
            handler({'target': True})
        assert handler({}, cancel=lambda: True) == {'status': 'cancelled', 'effect_state': 'none'}


def test_recording_controls_reject_unqualified_or_tampered_bindings():
    module = standalone_recording
    assert module.measured_recording_controls('different', {}) == {}
    assert module.measured_recording_controls(module.QUALIFIED_RUNTIME, {}) == {}
    tampered = {cap: {'contract_sha256': sha} for cap, sha in module.FINAL_CONTRACTS.items()}
    assert module.measured_recording_controls(module.QUALIFIED_RUNTIME, tampered) == {}
