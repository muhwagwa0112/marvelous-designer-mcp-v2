"""Avatar import: the workflow that consumes the reviewed ImportAvatar binding."""

from types import SimpleNamespace

import pytest

from marvd_mcp.avatar_import import (
    AVATAR_COUNT,
    AVATAR_NAMES,
    CAPABILITY,
    avatar_load_profile,
    load_avatar,
)
from marvd_mcp.avatar_import_profile import _FIELD_TYPES
from marvd_mcp.avatar_import_profile import SIGNATURE as AVATAR_SIGNATURE


def test_current_avatar_profile_requires_observed_options_and_bool_abi():
    import json
    from pathlib import Path

    from marvd_mcp.shared.api_returns import evaluate_api_return, resolve_return_contract

    record = json.loads(
        (
            Path(__file__).resolve().parents[1] / 'scripts/calibration/builtin_avatar_263.json'
        ).read_bytes()
    )
    runtime = runtime_manifest()
    runtime['md_build'] = record['md_build']
    fields = runtime['option_types'][0]['fields']
    unavailable = next(row for row in fields if row['name'] == 'bExportAnimation')
    fields[:] = [
        unavailable,
        *[
            {
                'name': name,
                'documented_type': type(value).__name__,
                'runtime_type': type(value).__name__,
                'value': value,
                'default_observed': True,
                'error': None,
            }
            for name, value in record['options'].items()
        ],
    ]
    profile = avatar_load_profile(runtime, profile_id='test')
    assert profile['profile']['options']['fields'] == record['options']
    assert profile['bindings'][CAPABILITY]['required_postconditions'] == ['avatar_import_observed']
    rule = resolve_return_contract('import_api', 'ImportAvatar', record['signature'])
    assert evaluate_api_return(True, rule)['api_outcome'] == 'success'
    assert evaluate_api_return(False, rule)['api_outcome'] == 'failed'
    assert (
        resolve_return_contract(
            'import_api', 'ImportAvatar', record['signature'].replace('bool', 'int')
        )
        == 'Unresolved'
    )
    # The opened garment toggles this export preference on .263. Only the
    # live FBX schema check accepts the measured alternative; send sealed values.
    from marvd_mcp.avatar_import_profile import avatar_import_binding

    colorway = next(row for row in fields if row['name'] == 'bSaveColorWaysSingleFile')
    colorway['value'] = False
    with pytest.raises(ValueError, match='AVATAR_IMPORT_MEASURED_OPTIONS_CHANGED'):
        avatar_load_profile(runtime, profile_id='test')
    _, options = avatar_import_binding(runtime, profile_id='test', live_motion_schema=True)
    assert options['fields'] == record['options']
    scale = next(row for row in fields if row['name'] == 'scale')
    scale['value'] *= 2.0
    with pytest.raises(ValueError, match='AVATAR_IMPORT_MEASURED_OPTIONS_CHANGED'):
        avatar_load_profile(runtime, profile_id='test')
    with pytest.raises(ValueError, match='AVATAR_IMPORT_MEASURED_OPTIONS_CHANGED'):
        avatar_import_binding(runtime, profile_id='test', live_motion_schema=True)


def runtime_manifest():
    fields = []
    for name, kind in _FIELD_TYPES.items():
        value = True if kind == 'bool' else (1 if kind == 'int' else 1.0)
        fields.append(
            {
                'name': name,
                'documented_type': kind,
                'runtime_type': kind,
                'default_observed': True,
                'error': None,
                'value': value,
            }
        )
    fields.append(
        {
            'name': 'bExportAnimation',
            'documented_type': 'bool',
            'default_observed': False,
            'error': 'AttributeError',
        }
    )
    return {
        'md_build': '2026.1.149.58486',
        'python_abi': 'cpython-311',
        'plugin_hash': 'a' * 64,
        'option_types': [{'name': 'ImportExportOption', 'fields': fields, 'error': None}],
        'modules': {
            'import_api': {
                'available': True,
                'functions': [{'name': 'ImportAvatar', 'signatures': [AVATAR_SIGNATURE]}],
            },
            'export_api': {'available': True, 'functions': []},
        },
    }


class FakeSession:
    """The least the avatar workflow needs, with the inventory answers it reads."""

    def __init__(self, profile, binding, counts, names=('Avatar1',), settled=True, grant=True):
        self.profile = profile
        self.counts = list(counts)
        self.names = list(names)
        self.settled = settled
        self.calls = []
        self.transitions = []
        bridge = SimpleNamespace(
            bindings={
                CAPABILITY: binding,
                AVATAR_COUNT: {},
                AVATAR_NAMES: {'preconditions': ['scene_observed']},
            },
            job_context={
                'policy_grant': ({'mutation': True, 'fixture_ref': 'cdwo-source'} if grant else {})
            },
            verify_authority_root=lambda: 'unused',
        )
        self.bridge = bridge
        self.bridge.domain_profiles = {'avatar': {'import': profile}}
        self.bridge.observation_adapters = {}

    def writer(self):
        class _Writer:
            def __enter__(self_inner):
                return None

            def __exit__(self_inner, *exc):
                return False

        return _Writer()

    def read(self, workflow):
        assert workflow == 'runtime_manifest'
        return runtime_manifest()

    def call(self, operation, *, timeout, observed_preconditions=()):
        function = operation.get('function')
        self.calls.append((operation.get('capability_id'), tuple(observed_preconditions)))
        if function == 'GetAvatarCount':
            value = self.counts.pop(0)
        elif function == 'GetAvatarNameList':
            value = self.names
        else:
            assert function == 'ImportAvatar'
            value = True
        return {
            'transport_state': 'responded',
            'api_outcome': 'success',
            'postcondition_state': 'passed'
            if (self.settled or function != 'ImportAvatar')
            else 'failed',
            'effect_state': 'applied'
            if (self.settled or function != 'ImportAvatar')
            else 'unknown',
            'native_started': True,
            'request_id': 'r' + str(len(self.calls)),
            'result': value,
        }

    def checkpoint(self, payload):
        return {'valid': True, 'sha256': 'b' * 64, 'purpose': payload.get('purpose')}

    def inspect(self):
        self.inspections = getattr(self, 'inspections', 0) + 1
        return SimpleNamespace(value={'patterns': [], 'fabrics': []}, source=self)

    def record_document_transition(self, kind):
        self.transitions.append(kind)
        return {'kind': kind, 'generation': 1}


def avatar_source(tmp_path):
    path = tmp_path / 'owned.avt'
    path.write_bytes(b'avatar-bytes')
    return SimpleNamespace(
        path=str(path),
        source_sha256=__import__('hashlib').sha256(path.read_bytes()).hexdigest(),
        unit='cm',
        scale=1.0,
        pose_sha256='c' * 64,
        pose_path=None,
    )


def prepared(tmp_path, **kwargs):
    profile = avatar_load_profile(runtime_manifest(), profile_id='final')
    session = FakeSession(profile['profile'], profile['bindings'][CAPABILITY], **kwargs)
    return session, profile['profile'], avatar_source(tmp_path)


def test_the_avatar_import_is_verified_by_the_host_inventory(tmp_path):
    session, profile, avatar = prepared(tmp_path, counts=[0, 1])
    report = load_avatar(session, profile, avatar)
    assert report['status'] == 'imported' and report['imported_verified'] is True
    assert report['avatar_count_before'] == 0 and report['avatar_count_after'] == 1
    assert report['avatar_names_after'] == ['Avatar1']
    assert report['document_transition']['kind'] == 'import_confirmed'
    assert [call[0] for call in session.calls] == [
        AVATAR_COUNT,
        CAPABILITY,
        AVATAR_COUNT,
        AVATAR_NAMES,
    ]
    assert session.calls[1][1] == ('checkpoint_valid', 'empty_avatar_scene_observed')


def test_a_document_that_already_has_an_avatar_is_refused_before_the_checkpoint(tmp_path):
    session, profile, avatar = prepared(tmp_path, counts=[1])
    with pytest.raises(ValueError, match='AVATAR_IMPORT_REQUIRES_EMPTY_AVATAR_SCENE'):
        load_avatar(session, profile, avatar)
    assert CAPABILITY not in [call[0] for call in session.calls]


def test_an_import_without_an_owned_fixture_grant_is_refused(tmp_path):
    session, profile, avatar = prepared(tmp_path, counts=[0], grant=False)
    with pytest.raises(ValueError, match='AVATAR_IMPORT_OWNED_FIXTURE_REQUIRED'):
        load_avatar(session, profile, avatar)


def test_an_unsettled_receipt_is_not_an_import(tmp_path):
    session, profile, avatar = prepared(tmp_path, counts=[0], settled=False)
    report = load_avatar(session, profile, avatar)
    assert report['status'] == 'recovery_required'
    assert (
        report['reason_code'] == 'AVATAR_IMPORT_UNSETTLED' and report['imported_verified'] is False
    )


def test_an_inventory_that_does_not_show_one_avatar_is_refused(tmp_path):
    session, profile, avatar = prepared(tmp_path, counts=[0, 2])
    report = load_avatar(session, profile, avatar)
    assert report['reason_code'] == 'AVATAR_IMPORT_INVENTORY_UNVERIFIED'
    assert report['imported_verified'] is False and report['avatar_count_after'] == 2


def test_the_name_read_declares_exactly_the_label_its_binding_requires(tmp_path):
    session, profile, avatar = prepared(tmp_path, counts=[0, 1])
    report = load_avatar(session, profile, avatar)
    assert report['status'] == 'imported'
    names_call = [call for call in session.calls if call[0] == AVATAR_NAMES][0]
    assert names_call[1] == ('scene_observed',)
    assert session.inspections >= 1


def test_a_declared_label_this_workflow_cannot_observe_is_refused(tmp_path):
    session, profile, avatar = prepared(tmp_path, counts=[0])
    session.bridge.bindings[AVATAR_COUNT] = {'preconditions': ['target_resolved']}
    with pytest.raises(
        ValueError, match='AVATAR_INVENTORY_PRECONDITION_UNSUPPORTED:target_resolved'
    ):
        load_avatar(session, profile, avatar)


def test_a_changed_live_option_default_is_not_an_abi_change(tmp_path):
    # Measured 2026-09-29 (r27): the same runtime reported a different value for one
    # ImportExportOption default between runs, and the value comparison refused an unchanged
    # profile. The ABI is the field set and the per-field types; the sealed values are sent.
    session, profile, avatar = prepared(tmp_path, counts=[0, 1])
    changed = {
        '$codec': 'native',
        'type': 'ImportExportOption',
        'fields': {
            name: (False if value is True else (True if value is False else value))
            for name, value in profile['options']['fields'].items()
        },
    }
    session.expected_options_override = changed
    original_read = session.read

    def read(workflow):
        manifest = original_read(workflow)
        return manifest

    import marvd_mcp.avatar_import as module

    original_profile = module.avatar_load_profile

    def patched(mantest, *, profile_id):
        value = original_profile(mantest, profile_id=profile_id)
        value['profile']['options'] = changed
        return value

    module.avatar_load_profile = patched
    try:
        report = load_avatar(session, profile, avatar)
    finally:
        module.avatar_load_profile = original_profile
    assert report['status'] == 'imported' and report['imported_verified'] is True
