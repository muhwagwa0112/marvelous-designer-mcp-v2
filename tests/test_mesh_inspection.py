"""Named production inspection route, scripted native seam; no SDK/UI invocation."""

from contextlib import contextmanager
from copy import deepcopy
from types import SimpleNamespace
from uuid import uuid4

import pytest
import test_candidate_profile_v4
from test_final_policy import missing_consumers
from test_final_policy_namespace import complete_contract_runtime, request_for

from marvd_mcp.broker import JobStore
from marvd_mcp.broker.worker import JobWorker
from marvd_mcp.contracts import runtime_fingerprint
from marvd_mcp.mesh_inspection import (
    CAPABILITY,
    SIGNATURES,
    inspect_mesh_counts,
    mesh_inspection_bindings,
)
from marvd_mcp.runtime_context import RuntimeContext
from marvd_mcp.scene.snapshots import ObservedSnapshot
from marvd_mcp.shared.codec import NativeCodec
from scripts import prepare_final_policy as policy

# Shared pytest fixtures, registered in this module under their own names.
plugin = test_candidate_profile_v4.plugin


def runtime():
    value = complete_contract_runtime()
    rows = value['modules']['pattern_api']['functions']
    rows[:] = [row for row in rows if row['name'] != 'GetMeshCountByType']
    rows.append({'name': 'GetMeshCountByType', 'signatures': list(SIGNATURES)})
    return value


def test_final_builder_installs_readonly_exact_int_contract_and_required_acquisition(
    tmp_path, plugin
):
    built = policy.build_policy(runtime(), tmp_path, missing_consumers())
    binding = built['bindings'][CAPABILITY]
    assert (
        binding['effects'] == ['scene_read']
        and binding['signature'] == 'GetMeshCountByType(arg0: int) -> Dict[str, str]'
    )
    assert (
        plugin._binding(request_for(CAPABILITY, binding), built['bindings'], 'final-candidate')
        is binding
    )
    assert not any(
        'SetMeshType' in key or 'Clone' in key
        for key in mesh_inspection_bindings(runtime(), profile_id='final')
    )
    row = next(r for r in built['inventory']['rows'] if r['id'] == 'mesh_counts_inspection')
    assert row['required'] and row['status'] == 'resolved' and not row['native_verified']
    assert row['dispatch']['payload']['inspection'] == 'mesh_counts'
    assert (
        'retopology'
        in __import__(
            'marvd_mcp.qualification.surface_scope', fromlist=['DOMAIN_ROUTES']
        ).DOMAIN_ROUTES
    )


@pytest.mark.parametrize('fault', ['signature', 'overload_missing', 'build'])
def test_changed_runtime_contract_refused(fault):
    value = runtime()
    if fault == 'build':
        value['md_build'] = 'foreign'
    else:
        row = next(
            r
            for r in value['modules']['pattern_api']['functions']
            if r['name'] == 'GetMeshCountByType'
        )
        if fault == 'signature':
            row['signatures'][1] = '1. GetMeshCountByType(arg0: int) -> int'
        else:
            row['signatures'].pop()
    with pytest.raises(ValueError, match='MESH_INSPECTION_'):
        mesh_inspection_bindings(value, profile_id='final-candidate')


class Session:
    def __init__(self):
        self._runtime_snapshot = runtime()
        self.document_id = 'owned-doc'
        self.document_generation = 1
        self.instance = SimpleNamespace(
            to_dict=lambda: {'pid': 7, 'creation': 'scripted', 'nonce': 'scripted'}
        )
        self.bridge = SimpleNamespace(
            session_id='session',
            bindings=mesh_inspection_bindings(self._runtime_snapshot, profile_id='final-candidate'),
        )
        self.snapshot = {
            'document_id': self.document_id,
            'instance': self.instance.to_dict(),
            'runtime_fingerprint': runtime_fingerprint(self._runtime_snapshot),
            'topology_epoch': 3,
            'patterns': [
                {
                    'ref': 'owned-ref',
                    'index': 2,
                    'name': 'owned',
                    'resolution': 'resolved',
                    'topology_epoch': 3,
                }
            ],
            'fabrics': [],
        }
        self.calls = []
        self.raw = {'unknown vendor key': '007', 'native_return': 'not a wrapper'}
        self.change = None

    @contextmanager
    def writer(self):
        yield

    def inspect(self):
        return ObservedSnapshot(deepcopy(self.snapshot), self)

    def target_guard(self, row, snapshot):
        return {'pattern': dict(row), 'document_id': snapshot['document_id']}

    def call(self, operation, **kwargs):
        self.calls.append((operation, kwargs))
        if self.change:
            self.change()
        rid = str(uuid4())
        return {
            'request_id': rid,
            'transport_state': 'responded',
            'api_outcome': 'success',
            'postcondition_state': 'not_applicable',
            'effect_state': 'none',
            'native_started': True,
            'result': NativeCodec().encode(self.raw),
            'receipt_ref': {'request_id': rid, 'receipt_hash': 'a' * 64, 'stored': 'db'},
        }


def test_broker_named_route_calls_real_inspector_and_persists_raw_map(tmp_path, monkeypatch):
    session = Session()
    bridge = session.bridge
    bridge.job_context = None

    @contextmanager
    def job(value):
        bridge.job_context = value
        try:
            yield
        finally:
            bridge.job_context = None

    bridge.job = job

    def get_session(pid):
        assert pid == 7 and bridge.job_context['policy_grant']['mutation'] is False
        return session

    bridge.session = get_session
    monkeypatch.setattr(
        'marvd_mcp.bootstrap.create_v3_runtime',
        lambda *a, **k: RuntimeContext(state_root=tmp_path / 'state', bridge=bridge),
    )
    store = JobStore(tmp_path / 'broker')
    submitted = store.submit(
        'domain.read',
        {
            'deployment': 'D:/scripted/deployment.json',
            'pid': 7,
            'payload': {'inspection': 'mesh_counts', 'pattern_ref': 'owned-ref'},
        },
    )
    settled = JobWorker(store).run_once()
    assert settled['state'] == 'completed', settled
    result = store.status(submitted['job_id'])['result']
    assert result['raw_mesh_count_by_type'] == session.raw and result['signed_request_refs']
    assert not result['retopology_applied_verified'] and len(session.calls) == 1
    operation, kwargs = session.calls[0]
    assert operation['args'] == [2] and operation['capability_id'] == CAPABILITY
    assert kwargs['target_preconditions']['pattern']['ref'] == 'owned-ref'


@pytest.mark.parametrize(
    'fault',
    [
        'foreign_ref',
        'foreign_document',
        'foreign_instance',
        'topology',
        'signature',
        'schema',
        'post_name',
        'post_generation',
    ],
)
def test_foreign_target_and_drift_never_become_observation(fault):
    s = Session()
    ref = 'owned-ref'
    if fault == 'foreign_ref':
        ref = 'foreign-ref'
    if fault == 'foreign_document':
        s.snapshot['document_id'] = 'foreign'
    if fault == 'foreign_instance':
        s.snapshot['instance'] = {'pid': 8}
    if fault == 'topology':
        s.snapshot['patterns'][0]['topology_epoch'] = 2
    if fault == 'signature':
        s.bridge.bindings[CAPABILITY]['signature'] = (
            'GetMeshCountByType(arg0: str) -> Dict[str, str]'
        )
    if fault == 'schema':
        s.raw = {'key': 3}
    if fault == 'post_name':
        s.change = lambda: s.snapshot['patterns'][0].update(name='changed')
    if fault == 'post_generation':
        s.change = lambda: setattr(s, 'document_generation', 2)
    with pytest.raises(ValueError):
        inspect_mesh_counts(s, ref)
    assert len(s.calls) == (1 if fault in {'schema', 'post_name', 'post_generation'} else 0)
