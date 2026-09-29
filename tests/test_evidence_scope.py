"""Synthetic signed envelopes test evidence identity, not actual MD execution."""

import ast
import time
from pathlib import Path
from uuid import uuid4

import pytest

from marvd_mcp.evidence import (
    DEFAULT_SOURCE_SCOPE,
    IDENTITY_FIELDS,
    KEY_FIELDS,
    EvidenceStore,
    evaluate_profile_gate,
    identity_digest,
)
from marvd_mcp.results import evaluate_result
from marvd_mcp.shared.codec import digest, sign
from marvd_mcp.shared.protocol import InstanceIdentity, iso_time, make_receipt

REPO = Path(__file__).resolve().parents[1]


def sample(tmp_path, *, failure=False):
    secret = b'synthetic-evidence-binding-key-only'
    instance = InstanceIdentity(1234, '2026-09-21T00:00:00+00:00', 'a' * 64, str(uuid4()))
    request = {
        'protocol_version': 3,
        'request_id': str(uuid4()),
        'session_id': str(uuid4()),
        'instance': instance.to_dict(),
        'document_id': 'synthetic-document',
        'transaction_id': str(uuid4()),
        'prepared_action_id': str(uuid4()),
        'plan_sha256': 'b' * 64,
        'config_sha256': 'c' * 64,
        'contract_sha256': 'd' * 64,
        'deadline_at': iso_time(time.time() + 60),
        'operation': {
            'kind': 'workflow',
            'module': None,
            'function': None,
            'workflow': 'scene_info',
            'capability_id': 'workflow.scene_info',
            'args': [],
            'kwargs': {},
        },
    }
    request['signature'] = sign(request, secret)
    result = evaluate_result(
        request_id=request['request_id'],
        rule='GetterValue',
        value=1,
        exception=RuntimeError('synthetic negative result') if failure else None,
        evidence_origin='md_native',
    ).to_dict()
    key = {field: 'synthetic' for field in KEY_FIELDS}
    key.update({field: 'e' * 64 for field in KEY_FIELDS if field.endswith('sha256')})
    key.update(
        config_sha256=request['config_sha256'],
        contract_sha256=request['contract_sha256'],
        instance_generation=instance.plugin_session_nonce,
    )
    store = EvidenceStore(tmp_path / 'evidence', secret)
    values = dict(
        key=key,
        case_ids=['AC-082'] if failure else ['AC-027'],
        layer='md_fixture',
        execution_state='verified',
        evidence_origin='md_native',
        commands=['synthetic fixture'],
        assertions=[{'passed': True, 'scope': 'synthetic expected result'}],
        artifacts=[],
        request=request,
        receipt=make_receipt(request, result, secret),
        native_secret=secret,
        native_calls_count=1,
    )
    return store, values


@pytest.mark.parametrize('field', ['config_sha256', 'contract_sha256', 'instance_generation'])
def test_different_native_scope_cannot_be_recorded_as_current(tmp_path, field):
    store, values = sample(tmp_path)
    values['key'][field] = 'f' * 64 if field.endswith('sha256') else str(uuid4())
    with pytest.raises(ValueError, match='NATIVE_EVIDENCE_SCOPE_MISMATCH'):
        store.record_evidence(**values)
    assert not store.root.exists()


def test_native_negative_case_retains_failed_axes_without_relabeling_result(tmp_path):
    store, values = sample(tmp_path, failure=True)
    recorded = store.record_evidence(**values)
    assert recorded['native_axes']['api_outcome'] == 'failed'
    assert recorded['execution_state'] == 'verified'
    assert store.records()[0] == recorded


def test_case_layer_mismatch_is_rejected_before_write(tmp_path):
    store, values = sample(tmp_path)
    values['case_ids'] = ['AC-001']
    with pytest.raises(ValueError, match='CASE_LAYER_MISMATCH'):
        store.record_evidence(**values)
    assert not store.root.exists()


RECORDERS_SHARING_ONE_SCOPE = (
    'scripts/record_offline_case_evidence.py',
    'scripts/record_package_case_evidence.py',
    'scripts/record_work_order_evidence.py',
    'scripts/record_windows_host_evidence.py',
)


def _source_scope_default(tree):
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        flags = [
            argument.value
            for argument in node.args
            if isinstance(argument, ast.Constant) and isinstance(argument.value, str)
        ]
        if '--source-scope' not in flags:
            continue
        found.extend(keyword.value for keyword in node.keywords if keyword.arg == 'default')
    return found


@pytest.mark.parametrize('relative', RECORDERS_SHARING_ONE_SCOPE)
def test_work_order_recorders_share_the_single_default_source_scope(relative):
    """Two recorders that default to different scope text split one deployment into two keys.

    That happened twice and forced a re-record, so the default must stay the shared constant
    rather than another copy of the text.
    """
    source = (REPO / relative).read_text(encoding='utf-8')
    tree = ast.parse(source)
    defaults = _source_scope_default(tree)
    assert len(defaults) == 1, defaults
    assert isinstance(defaults[0], ast.Name) and defaults[0].id == 'DEFAULT_SOURCE_SCOPE'
    imported = [
        (node.module, {alias.name for alias in node.names})
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
    ]
    assert any(
        module == 'marvd_mcp.evidence' and 'DEFAULT_SOURCE_SCOPE' in names
        for module, names in imported
    ), imported


def test_no_recorder_carries_its_own_copy_of_the_shared_scope_text():
    """The constant is the single source: an inlined copy is what split the key before."""
    for path in sorted((REPO / 'scripts').glob('record_*.py')):
        assert DEFAULT_SOURCE_SCOPE not in path.read_text(encoding='utf-8'), path.name


def test_source_scope_is_part_of_the_evidence_identity_and_stales_other_scopes(tmp_path):
    store, values = sample(tmp_path)
    values['key']['source_scope'] = DEFAULT_SOURCE_SCOPE
    recorded = store.record_evidence(**values)
    assert recorded['key_sha256'] == digest(values['key'])
    moved = {**values['key'], 'source_scope': DEFAULT_SOURCE_SCOPE + ' (a second recorder)'}
    assert digest(moved) != recorded['key_sha256']
    stale = evaluate_profile_gate('first_edit', store.records(), current_key=moved)
    assert stale['cases']['AC-027'] == 'stale'
    assert stale['verified_count'] == 0
    current = evaluate_profile_gate('first_edit', store.records(), current_key=values['key'])
    assert current['cases']['AC-027'] == 'verified'


def test_per_operation_binding_does_not_split_the_deployment_identity(tmp_path):
    """One deployment issues a contract digest per capability; that must not split its evidence.

    Measured on the anchor journal: 12 distinct contract digests over 100 requests. If the digest
    stayed in the identity, live evidence for each capability would land in its own key and no
    profile gate could aggregate it, so the identity covers build/bundle/config/fixture/scope only.
    """
    store, values = sample(tmp_path)
    values['key']['source_scope'] = DEFAULT_SOURCE_SCOPE
    recorded = store.record_evidence(**values)
    assert {'contract_sha256', 'instance_generation'} & set(IDENTITY_FIELDS) == set()
    other = {**values['key'], 'contract_sha256': 'a' * 64, 'instance_generation': str(uuid4())}
    assert identity_digest(other) == identity_digest(values['key'])
    assert digest(other) != recorded['key_sha256']
    gate = evaluate_profile_gate('first_edit', store.records(), current_key=other)
    assert gate['cases']['AC-027'] == 'verified'
    moved = {**values['key'], 'fixture_sha256': 'b' * 64}
    assert (
        evaluate_profile_gate('first_edit', store.records(), current_key=moved)['cases']['AC-027']
        == 'stale'
    )
