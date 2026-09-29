"""Independent original-prefix read-only observation; never a replacement expectation."""

from contextvars import ContextVar
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest
import test_registered_prefix_recovery
from test_registered_prefix_recovery import args, cancel

from marvd_mcp.broker import (
    prefix_material_observation as observation,
)
from marvd_mcp.broker import (
    registered_prefix_recovery as prefix,
)
from marvd_mcp.broker.ownership import validate_policy_grant
from marvd_mcp.workorder.policy import resolve_execution_policy

# Shared pytest fixtures, registered in this module under their own names.
pending = test_registered_prefix_recovery.pending


@pytest.fixture
def ready(pending, monkeypatch):
    s = pending
    s.control = cancel(s)
    s.calls = []
    s.bridge._owner = ContextVar('material-owner', default=None)
    s.bridge.transactions = SimpleNamespace(owner=lambda i: None)
    s.bridge.deployment_path = Path(s.bridge.deployment['sidecar_path']).parent / 'deployment.json'
    original = __import__(
        'marvd_mcp.broker.worker', fromlist=['JobWorker']
    ).JobWorker._resolve_policy

    def resolve(self, jid, kind, request):
        if kind != 'domain.read':
            return original(self, jid, kind, request)
        return resolve_execution_policy(
            job_kind=kind,
            request=request,
            installation_policy={
                'policy_id': 'material-read',
                'allowed_job_kinds': ['domain.read'],
                'allowed_output_roots': [],
            },
        )

    monkeypatch.setattr('marvd_mcp.broker.worker.JobWorker._resolve_policy', resolve)
    rich = {
        'rollWidth': 44.0,
        'styleChipList': [{'materialFront': {'type': 'Fabric_Matte', 'baseColorName': 'FFFFFF'}}],
    }
    s.values = [
        s.scene(),
        deepcopy(s.current_patterns),
        deepcopy(s.current_fabrics),
        rich,
        s.scene(),
    ]

    def call(op, **kw):
        ctx = s.bridge.job_context
        assert ctx['policy_grant']['mutation'] is False
        assert s.h.ownership.state(s.h.identity.key)['workflow_job_id'] == ctx['job_id']
        index = len(s.calls)
        s.calls.append(op)
        assert op == observation.operations()[index]
        return s.send(
            op['capability_id'],
            s.values[index],
            op['args'],
            kwargs=op['kwargs'],
            job_id=ctx['job_id'],
            generation=s.session.document_generation,
            policy_hash=validate_policy_grant(ctx['policy_grant'], mutation=False),
        )

    s.session.call = call
    return s


def observe(s):
    return observation.observe_registered_prefix_material(**args(s), host_control_ref=s.control)


def recovery_markers(s):
    return [
        e
        for e in s.h.ownership.events(s.h.identity.key)
        if e['kind'] == 'registered_checkpoint_recovery_started'
    ]


def test_read_only_material_observation_links_prefix_without_self_approval(ready):
    s = ready
    job = s.h.store.status(s.h.job_id)
    owner = s.h.ownership.state(s.h.identity.key)
    result = observe(s)
    assert (
        result['sdk_calls'] == 5
        and result['mutation_calls'] == 0
        and result['restore_authorized'] is False
    )
    assert (
        result['observed']['scope_comparison']['matches']
        and not result['observed']['checkpoint_material_comparison']['equal']
    )
    assert (
        result['observed']['material_projection']['styleChipList']
        and not result['observed']['observed_is_expected']
    )
    assert result['observed']['historical_comparison']['status'] == 'not_compared'
    checked = observation.verify_registered_prefix_material(
        **args(s), host_control_ref=s.control, observation_ref=result['observation_ref']
    )
    assert checked['restore_authorized'] is False
    with pytest.raises(ValueError, match='ADDITIONAL_HISTORY'):
        prefix.prepare_registered_prefix_recovery(**args(s), host_control_ref=s.control)
    proof = prefix.prepare_registered_prefix_recovery(
        **args(s), host_control_ref=s.control, observation_ref=result['observation_ref']
    )
    assert proof['stop_after_properties'] == s.cp['fabric_catalog']['entries'][0]['properties']
    with pytest.raises(ValueError, match='INDEPENDENT_MATERIAL_EXPECTATION_REQUIRED'):
        prefix.recover_registered_prefix_checkpoint(
            **args(s), host_control_ref=s.control, observation_ref=result['observation_ref']
        )
    assert len(s.calls) == 5 and not recovery_markers(s) and s.h.store.status(s.h.job_id) == job
    after = s.h.ownership.state(s.h.identity.key)
    for key in ('native_state', 'document_trust', 'document_reason', 'workflow_job_id'):
        assert after[key] == owner[key]
    assert (
        len(result['native_receipts']) == 5 and not s.h.paths.file('receipts', s.pending).exists()
    )


def test_stable_scope_drift_is_recorded_not_restore_permission(ready):
    s = ready
    s.values[1][0]['name'] = 'manual-change'
    result = observe(s)
    assert (
        not result['observed']['scope_comparison']['matches'] and result['scope_status'] == 'drift'
    )
    with pytest.raises(ValueError, match='OBSERVATION_SCOPE_DRIFT'):
        prefix.recover_registered_prefix_checkpoint(
            **args(s), host_control_ref=s.control, observation_ref=result['observation_ref']
        )
    assert not recovery_markers(s)


@pytest.mark.parametrize('bad', ['foreign_generation', 'write_binding', 'scene_changed'])
def test_read_scope_or_contract_change_refuses(ready, bad):
    s = ready
    if bad == 'foreign_generation':
        s.session.document_generation += 1
    elif bad == 'write_binding':
        s.bridge.bindings['api.fabric_api.GetFabricInfo']['effects'] = ['scene_write']
    else:
        s.values[4] = {**s.values[4], 'project_path': 'D:/user-document.zprj'}
    with pytest.raises(ValueError):
        observe(s)
    assert not recovery_markers(s) and s.h.store.status(s.h.job_id)['state'] == 'unknown'


def test_read_receipt_reference_tamper_refuses_reverification(ready):
    s = ready
    result = observe(s)
    rid = result['native_receipts'][3]['request_id']
    s.h.mutate_receipt(rid, lambda r: r.update(signature='0' * 64), resign=False)
    with pytest.raises(ValueError, match='SIGNATURE'):
        observation.verify_registered_prefix_material(
            **args(s), host_control_ref=s.control, observation_ref=result['observation_ref']
        )
    assert not recovery_markers(s)


def test_material_operator_allows_exact_reads_and_refuses_restore_or_sixth(ready):
    import sys

    import marvd_mcp
    from marvd_mcp.native_runtime import NativeSession
    from scripts.registered_recovery_operator import build_registered_prefix_material_guards

    s = ready
    phase = {'name': 'prepare_prefix_material'}
    audit, profile, info = build_registered_prefix_material_guards(
        **args(s),
        request_id=s.pending,
        host_control_ref=s.control,
        phase=phase,
        expected_python=sys.executable,
        expected_package_root=Path(marvd_mcp.__file__).parent,
    )
    assert info['restore_allowed'] is False
    with pytest.raises(RuntimeError, match='UNREVIEWED_OR_EXTRA'):
        profile(
            SimpleNamespace(
                f_code=NativeSession.call.__code__,
                f_locals={'operation': observation.operations()[0]},
            ),
            'call',
            None,
        )
    phase['name'] = 'observe_prefix_material'
    for op in observation.operations():
        profile(
            SimpleNamespace(f_code=NativeSession.call.__code__, f_locals={'operation': op}),
            'call',
            None,
        )
    with pytest.raises(RuntimeError, match='UNREVIEWED_OR_EXTRA'):
        profile(
            SimpleNamespace(
                f_code=NativeSession.call.__code__,
                f_locals={'operation': observation.operations()[0]},
            ),
            'call',
            None,
        )
    with pytest.raises(RuntimeError, match='BOOTSTRAP_OR_MUTATION'):
        profile(SimpleNamespace(f_code=NativeSession.restore.__code__, f_locals={}), 'call', None)
