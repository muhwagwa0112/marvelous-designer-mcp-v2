"""Synthetic runtime wiring boundaries; no Windows or input delivery."""

import time
from contextlib import contextmanager
from types import SimpleNamespace
from uuid import uuid4

import pytest

from marvd_mcp.adapters.advanced import AdvancedContract
from marvd_mcp.advanced_runtime import ReviewedUIExecutor, build_advanced_handler
from marvd_mcp.external_actions import FixedExecutionContext
from marvd_mcp.shared.codec import canonical_bytes, sign
from marvd_mcp.shared.protocol import InstanceIdentity, iso_time
from marvd_mcp.state.db import StateConflict


def contract():
    binding = {
        'kind': 'workflow',
        'module': None,
        'function': None,
        'workflow': 'reviewed_menu',
        'effects': ['scene_read'],
        'runtime_fingerprint': 'd' * 64,
        'contract_sha256': 'c' * 64,
    }
    return AdvancedContract(
        'ui.reviewed',
        'reviewed',
        'ui',
        binding,
        {},
        'mode_observed',
        ui_action='menu_path',
        selector={'menu_path': [['3D Garment'], ['Edit']]},
    )


def test_executor_requires_started_signed_exact_scope():
    c = contract()
    identity = InstanceIdentity(1234, '2026-09-21T00:00:00+00:00', 'a' * 64, str(uuid4()))
    fixed = FixedExecutionContext(identity, 'document', str(uuid4()), 'b' * 64)
    secret, request_id = b'synthetic-reviewed-menu-key-32bytes', str(uuid4())
    request = {
        'protocol_version': 3,
        'request_id': request_id,
        'session_id': fixed.session_id,
        'instance': identity.to_dict(),
        'document_id': fixed.document_id,
        'transaction_id': str(uuid4()),
        'prepared_action_id': str(uuid4()),
        'plan_sha256': 'e' * 64,
        'config_sha256': fixed.config_sha256,
        'contract_sha256': c.binding['contract_sha256'],
        'deadline_at': iso_time(time.time() + 60),
        'operation': {
            'kind': 'workflow',
            'module': None,
            'function': None,
            'workflow': 'reviewed_menu',
            'capability_id': c.name,
            'args': [],
            'kwargs': {},
        },
    }
    request['signature'] = sign(request, secret)
    row = {'state': 'claimed', 'native_started': False, 'payload': canonical_bytes(request)}

    @contextmanager
    def transaction():
        yield SimpleNamespace(execute=lambda *args: SimpleNamespace(fetchone=lambda: row))

    deliveries = []
    session = SimpleNamespace(
        bridge=SimpleNamespace(
            secret=secret, database=SimpleNamespace(transaction=transaction, clock=time.time)
        ),
        ui=SimpleNamespace(
            invoke_reviewed_menu=lambda *args, **kw: (
                deliveries.append((args, kw)) or {'trigger_attempted': True}
            )
        ),
    )
    execute = ReviewedUIExecutor(session, c)
    args = dict(
        context=fixed,
        request_id=request_id,
        action='menu_path',
        selector=c.selector,
        arguments={},
        timeout=5,
    )
    with pytest.raises(StateConflict, match='JOURNAL_REQUIRED'):
        execute(**args)
    row.update(state='native_started', native_started=True)
    with pytest.raises(StateConflict, match='SCOPE_CHANGED'):
        execute(**{**args, 'selector': {'menu_path': [['Login']]}})
    assert deliveries == []
    execute(**args)
    assert len(deliveries) == 1


def test_missing_semantic_observer_blocks_before_host_observation():
    c = contract()
    config = {
        'contract': {k: getattr(c, k) for k in c.__dataclass_fields__},
        'semantic_observer': 'not-installed',
        'precondition_observer': 'not-installed',
    }
    session = SimpleNamespace(bridge=SimpleNamespace(observation_adapters={}))
    with pytest.raises(ValueError, match='SEMANTIC_ADAPTER_UNAVAILABLE'):
        build_advanced_handler(session, c.profile, config)
