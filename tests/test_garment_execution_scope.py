"""Compiler/source boundary only; synthetic observations do not qualify an MD host."""

import uuid
from copy import deepcopy
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from test_garment_compiler import observations, specimen

from marvd_mcp.garment_execution_scope import (
    OWNED_PRESERVATION,
    REQUIRED_OWNED_STATES,
    preservation_state_diagnostics,
    require_runtime_execution_scope,
    validate_owned_preserve_receipt,
)
from marvd_mcp.garment_specs import GarmentSpecV1
from marvd_mcp.scene.snapshots import ObservedSnapshot
from marvd_mcp.workflows.garment import compile_garment_spec


def test_owned_project_scope_is_immutable_isolated_and_never_save_only_preservation(tmp_path):
    legacy = specimen()
    capabilities, avatar = observations()
    old_plan = compile_garment_spec(legacy, capabilities, avatar)
    explicit_legacy = {**legacy, 'execution_scope': {'mode': 'existing_document'}}
    assert compile_garment_spec(explicit_legacy, capabilities, avatar).plan_id == old_plan.plan_id
    assert 'execution_scope' not in old_plan.to_dict()['spec']
    requested = {
        **legacy,
        'execution_scope': {'mode': 'owned_project', 'output_root': str(tmp_path / 'owned')},
    }
    from marvd_mcp.garment_prepare_input import normalize_prepare_input

    design = {
        key: value
        for key, value in requested.items()
        if key not in {'quality_profile', 'output_profile', 'budget', 'template_assumptions'}
    }
    normalized, provenance, unresolved = normalize_prepare_input(
        None,
        {
            'prepare_version': 1,
            'design': design,
            'profile_id': 'editable_static_v1',
            'goals': {'collision_free': True},
        },
    )
    assert normalized.execution_scope.mode == 'owned_project' and not unresolved and provenance
    assert normalized.execution_scope.output_root == str(tmp_path / 'owned')
    assert (
        compile_garment_spec(normalized, capabilities, avatar).to_dict()['phases'][0][
            'required_capability'
        ]
        == 'authoring.preserve.owned_project'
    )
    refused = compile_garment_spec(requested, capabilities, avatar)
    assert not refused.ready
    assert 'GARMENT_OWNED_PROJECT_OBSERVATION_UNAVAILABLE' in {
        r['reason_code'] for r in refused.unsupported_features
    }
    assert (
        refused.to_dict()['phases'][0]['required_capability'] == 'authoring.preserve.owned_project'
    )
    instance = {
        'pid': 100,
        'process_created_at': '2026-11-16T00:00:00Z',
        'executable_identity': 'a' * 64,
        'plugin_session_nonce': str(uuid.uuid4()),
    }
    original_instance = {**instance, 'pid': 101, 'plugin_session_nonce': str(uuid.uuid4())}
    receipt = {'source': 'synthetic_compiler_boundary_only'}
    scope = {
        'mode': 'owned_project',
        'lifecycle_id': str(uuid.uuid4()),
        'instance': instance,
        'document': {'document_id': str(uuid.uuid4()), 'generation': 1},
        'project_root': str(tmp_path / 'owned' / 'project'),
        'output_roots': [str(tmp_path / 'owned')],
        'original': {
            'instance': original_instance,
            'document': {'document_id': str(uuid.uuid4()), 'generation': 2},
            'protected_roots': [str(tmp_path / 'original')],
        },
        **{
            name: [receipt]
            for name in (
                'dedicated_process_receipts',
                'document_ownership_receipts',
                'original_protection_receipts',
                'output_ownership_receipts',
            )
        },
    }
    capabilities['authoring.execution_scope'] = {
        'contract': 'garment_execution_scope_v1',
        'observation': scope,
    }
    states = {
        name: {'state': 'verified_absent', 'source_receipts': [receipt]}
        for name in REQUIRED_OWNED_STATES
    }
    states['colorway'] = {
        'state': 'not_applicable',
        'source_receipts': [receipt],
        'product_contract': {
            'feature': 'colorway',
            'supported': False,
            'evidence_id': 'synthetic',
            'source_receipts': [receipt],
        },
    }
    capabilities['authoring.preserve.owned_project'] = {
        **capabilities['authoring.preserve'],
        'preservation_scope': OWNED_PRESERVATION,
        'roundtrip_receipts': [receipt],
        'states': states,
    }
    # Owned mode does not inherit the existing document selective capability.
    capabilities.pop('authoring.preserve')
    plan = compile_garment_spec(requested, capabilities, avatar)
    assert plan.ready and plan.plan_id != old_plan.plan_id
    binding = plan.to_dict()['execution_scope']
    session = SimpleNamespace(
        instance=SimpleNamespace(to_dict=lambda: instance),
        document_id=scope['document']['document_id'],
        document_generation=1,
    )
    job = SimpleNamespace(
        capabilities=capabilities,
        execution_scope_observation=ObservedSnapshot(deepcopy(scope), session),
    )
    assert require_runtime_execution_scope(plan, job, session) == binding
    with pytest.raises(ValueError, match='PRESERVATION_READBACK_REQUIRED'):
        validate_owned_preserve_receipt(
            {'status': 'ok', 'postcondition_state': 'passed', 'saved': True, 'reopened': True},
            binding,
        )
    preserved = {
        'preservation_scope': OWNED_PRESERVATION,
        'execution_scope_sha256': binding['observation_sha256'],
        'capture_receipts': [receipt],
        'roundtrip_receipts': [receipt],
        'states': states,
    }
    validate_owned_preserve_receipt(preserved, binding)
    source_change = deepcopy(capabilities)
    source_change['authoring.execution_scope']['observation']['lifecycle_id'] = str(uuid.uuid4())
    assert compile_garment_spec(requested, source_change, avatar).plan_id != plan.plan_id
    same_process = deepcopy(capabilities)
    same_process['authoring.execution_scope']['observation']['original']['instance'] = instance
    assert 'GARMENT_OWNED_PROJECT_DEDICATED_PROCESS_REQUIRED' in {
        row['reason_code']
        for row in compile_garment_spec(requested, same_process, avatar).unsupported_features
    }
    overlap = deepcopy(capabilities)
    overlap['authoring.execution_scope']['observation']['original']['protected_roots'] = [
        str(tmp_path)
    ]
    assert 'GARMENT_OWNED_OUTPUT_OVERLAPS_PROTECTED_ROOT' in {
        row['reason_code']
        for row in compile_garment_spec(requested, overlap, avatar).unsupported_features
    }
    session.document_generation = 2
    with pytest.raises(ValueError, match='SESSION_SCOPE_CHANGED'):
        require_runtime_execution_scope(plan, job, session)
    with pytest.raises(ValidationError):
        GarmentSpecV1.model_validate(
            {**legacy, 'execution_scope': {'mode': 'owned_project', 'observation': scope}}
        )
    unknown = deepcopy(states)
    unknown['textures'] = {'state': 'unobserved'}
    assert (
        preservation_state_diagnostics(unknown, required=REQUIRED_OWNED_STATES)[0]['reason_code']
        == 'GARMENT_PRESERVATION_STATE_UNOBSERVED'
    )
    unknown['textures'] = {'state': 'verified_absent'}
    assert (
        preservation_state_diagnostics(unknown)[0]['reason_code']
        == 'GARMENT_PRESERVATION_STATE_EVIDENCE_REQUIRED'
    )
    del unknown['colorway']['product_contract']
    assert any(
        row['reason_code'] == 'GARMENT_PRESERVATION_PRODUCT_CONTRACT_REQUIRED'
        for row in preservation_state_diagnostics(unknown)
    )
