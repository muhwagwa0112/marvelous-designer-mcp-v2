"""Synthetic journal checks, not evidence of native checkpoint recovery."""

import time
from uuid import uuid4

import pytest

from marvd_mcp.shared.codec import canonical_bytes
from marvd_mcp.shared.protocol import InstanceIdentity, iso_time, make_receipt, signed
from marvd_mcp.state import InstanceBusy, InstanceCoordinator, StateConflict, StateDatabase
from marvd_mcp.state.compensation import record_compensation, retire_compensated_instance


def setup_case(tmp_path, failed_route=('fabric_api', 'AddFabric'), capability=None):
    secret = b'synthetic-recovery-test-key'
    instance = InstanceIdentity(123, '2026-09-21T00:00:00Z', 'a' * 64, str(uuid4()))
    db = StateDatabase(tmp_path / 'state.sqlite3', clock=time.time)
    coordinator = InstanceCoordinator(db)
    session = str(uuid4())
    owner = coordinator.claim_instance(instance, session)
    ids = [str(uuid4()), str(uuid4())]
    with db.transaction() as connection:
        for index, request_id in enumerate(ids):
            module, function = ('export_api', 'ExportZPrj') if index == 0 else failed_route
            request = signed(
                {
                    'protocol_version': 3,
                    'request_id': request_id,
                    'session_id': session,
                    'instance': instance.to_dict(),
                    'document_id': 'synthetic',
                    'transaction_id': str(uuid4()),
                    'prepared_action_id': str(uuid4()),
                    'plan_sha256': 'b' * 64,
                    'config_sha256': 'c' * 64,
                    'contract_sha256': 'd' * 64,
                    'deadline_at': iso_time(time.time() - 60),
                    'operation': {
                        'kind': 'api',
                        'capability_id': (
                            f'api.{module}.{function}'
                            if index == 0
                            else (capability or f'api.{module}.{function}')
                        ),
                        'module': module,
                        'function': function,
                        'workflow': None,
                        'args': [],
                        'kwargs': {},
                    },
                },
                secret,
            )
            result = {
                'protocol_version': 3,
                'request_id': request_id,
                'transport_state': 'responded',
                'api_outcome': 'success',
                'postcondition_state': 'passed' if index == 0 else 'failed',
                'effect_state': 'applied' if index == 0 else 'unknown',
                'native_started': True,
                'reason_code': None,
                'result': None,
                'evidence_origin': 'synthetic',
                'artifacts': [
                    {
                        'path': 'checkpoint.zprj',
                        'sha256': 'e' * 64,
                        'verification_level': 'presence',
                    }
                ]
                if index == 0
                else [],
            }
            connection.execute(
                'INSERT INTO requests VALUES(?,?,?,?,?,?,?,?,?,?)',
                (
                    request_id,
                    instance.key,
                    owner,
                    request['prepared_action_id'],
                    canonical_bytes(request),
                    'responded' if index == 0 else 'unknown',
                    1,
                    canonical_bytes(make_receipt(request, result, secret)),
                    None,
                    time.time() + index,
                ),
            )
        connection.execute('UPDATE writers SET recovery_required=1')
    evidence = {
        'kind': 'operator_owned_checkpoint_recovery',
        'user_reported_manual_edits': False,
        'original_file_preserved': True,
        'original_v3_request_unchanged': True,
        'v3_rollback_verified': False,
        'checkpoint_path': 'checkpoint.zprj',
        'checkpoint_sha256': 'e' * 64,
    }
    kwargs = dict(
        request_id=ids[1],
        instance=instance,
        owner_token=owner,
        checkpoint_request_id=ids[0],
        decision_id=str(uuid4()),
        approval_id=str(uuid4()),
        operator_evidence=evidence,
        secret=secret,
    )
    return coordinator, kwargs


REVIEWED_ROUTES = (
    ('fabric_api', 'AddFabric', 'api.fabric_api.AddFabric'),
    ('pattern_api', 'CreatePatternWithPoints', 'api.pattern_api.CreatePatternWithPoints'),
    ('pattern_api', 'SetPatternPieceName', 'api.pattern_api.SetPatternPieceName'),
    (
        'pattern_api',
        'CreateInternalShapeWithPoints',
        'api.pattern_api.CreateInternalShapeWithPoints',
    ),
    ('pattern_api', 'AddSeamlinePairGroup', 'api.pattern_api.AddSeamlinePairGroup'),
    ('pattern_api', 'AddSeamlinePairGroup', 'api.pattern_api.AddSeamlinePairGroup.inner'),
)


@pytest.mark.parametrize('module,function,capability', REVIEWED_ROUTES)
def test_reviewed_scene_mutations_are_checkpoint_recoverable(
    tmp_path, module, function, capability
):
    coordinator, kwargs = setup_case(
        tmp_path, failed_route=(module, function), capability=capability
    )
    decision = record_compensation(coordinator, **kwargs)
    assert decision['original_outcome_preserved'] is True
    assert decision['replay_allowed'] is False
    assert coordinator.get_request(kwargs['request_id'])['state'] == 'unknown'


@pytest.mark.parametrize(
    'module,function',
    [
        ('export_api', 'ExportOBJW'),
        ('export_api', 'ExportZPrjW'),
        ('import_api', 'ImportZprjW'),
        ('rest_api', 'CallbackRestRequest'),
        ('pattern_api', 'ExportPatternJSON'),
    ],
)
def test_unreviewed_routes_are_refused(tmp_path, module, function):
    coordinator, kwargs = setup_case(
        tmp_path, failed_route=(module, function), capability=f'api.{module}.{function}'
    )
    with pytest.raises(StateConflict, match='RECOVERY_OPERATION_UNSUPPORTED'):
        record_compensation(coordinator, **kwargs)
    with coordinator.database.connection() as connection:
        assert connection.execute('SELECT COUNT(*) FROM recovery_decisions').fetchone()[0] == 0


@pytest.mark.parametrize('obstacle', [None, 'stale', 'another_request'])
def test_retirement_preserves_failed_history_and_forbids_old_identity(tmp_path, obstacle):
    coordinator, kwargs = setup_case(tmp_path)
    evidence = kwargs['operator_evidence']
    evidence.update(
        observed_restore_scope={'pattern_count': 0}, global_fabric_count=1, avatar_count=0
    )
    decision = record_compensation(coordinator, **kwargs)
    before = coordinator.get_request(kwargs['request_id'])
    observation = {
        'observed_at': time.time() - (31 if obstacle == 'stale' else 0),
        'instance': kwargs['instance'].to_dict(),
        'checkpoint_path': evidence['checkpoint_path'],
        'checkpoint_sha256': evidence['checkpoint_sha256'],
        'original_file_preserved': True,
        'restore_returned_true': True,
        'active_path_matches': True,
        'pattern_count': 0,
        'global_fabric_count': 1,
        'avatar_count': 0,
    }
    if obstacle == 'another_request':
        with coordinator.database.transaction() as db:
            db.execute(
                'INSERT INTO requests VALUES(?,?,?,?,?,?,?,?,?,?)',
                (
                    str(uuid4()),
                    kwargs['instance'].key,
                    kwargs['owner_token'],
                    str(uuid4()),
                    canonical_bytes(before['payload']),
                    'dispatching',
                    0,
                    None,
                    None,
                    time.time(),
                ),
            )

    def retire():
        return retire_compensated_instance(
            coordinator,
            instance=kwargs['instance'],
            owner_token=kwargs['owner_token'],
            decision=decision,
            live_observation=observation,
            secret=kwargs['secret'],
        )

    if obstacle is not None:
        with pytest.raises(StateConflict):
            retire()
        assert len(coordinator.inventory()['writers']) == 1
    else:
        assert retire()['v3_rollback_verified'] is False
        assert coordinator.inventory()['writers'] == []
        with pytest.raises(InstanceBusy, match='INSTANCE_RETIRED'):
            coordinator.claim_instance(kwargs['instance'], str(uuid4()))
    assert coordinator.get_request(kwargs['request_id']) == before


def test_operator_decision_preserves_unknown_and_does_not_unlock(tmp_path):
    coordinator, kwargs = setup_case(tmp_path)
    before = coordinator.get_request(kwargs['request_id'])
    decision = record_compensation(coordinator, **kwargs)
    assert decision['v3_rollback_verified'] is False
    assert coordinator.get_request(kwargs['request_id']) == before
    assert record_compensation(coordinator, **kwargs) == decision
    with pytest.raises(InstanceBusy):
        coordinator.release_instance(
            kwargs['instance'], kwargs['owner_token'], recovery_acknowledgement=str(uuid4())
        )
    with pytest.raises(StateConflict, match='IMMUTABLE'):
        record_compensation(coordinator, **{**kwargs, 'approval_id': str(uuid4())})


@pytest.mark.parametrize(
    'field,value',
    [
        ('user_reported_manual_edits', True),
        ('original_file_preserved', False),
        ('v3_rollback_verified', True),
        ('checkpoint_sha256', 'f' * 64),
    ],
)
def test_scope_conflict_creates_no_decision(tmp_path, field, value):
    coordinator, kwargs = setup_case(tmp_path)
    kwargs['operator_evidence'][field] = value
    with pytest.raises(StateConflict):
        record_compensation(coordinator, **kwargs)
    with coordinator.database.connection() as connection:
        assert connection.execute('SELECT COUNT(*) FROM recovery_decisions').fetchone()[0] == 0
