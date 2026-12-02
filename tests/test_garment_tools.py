"""Signed planning is useful even while real garment execution routes are unavailable."""

import json
from pathlib import Path

from test_garment_compiler import observations, specimen

from marvd_mcp.bootstrap import create_offline_runtime
from marvd_mcp.engine import Engine
from marvd_mcp.garment_tools import GarmentEnvironment, prepare_garment, run_garment
from marvd_mcp.server import create_server


def test_prepare_retains_source_failure_and_action_without_asking_for_sdk_material(
    tmp_path, monkeypatch
):
    import marvd_mcp.garment_tools as tools

    engine = Engine(create_offline_runtime(tmp_path))
    try:
        for failure, owner, phase in (
            ('BUILD_SOURCE_UNQUALIFIED:pattern_2d_linear', 'implementation', 'prepare'),
            ('BUILD_SOURCE_IMPLEMENTATION_CHANGED:pattern_2d_linear', 'bootstrap', 'prepare'),
            ('OWNED_PROJECT_FULL_SEMANTIC_SOURCE_UNAVAILABLE', 'implementation', 'preserve'),
        ):

            def unavailable(*args, failure=failure, **kwargs):
                raise ValueError(failure)

            monkeypatch.setattr(tools, 'observe_environment', unavailable)
            result = prepare_garment(engine, specimen())
            assert (
                result['reason_code'] == 'GARMENT_PREPARATION_FAILED'
            )  # Existing response contract.
            (action,) = result['prepare_actions']
            assert action['reason_code'] == failure.partition(':')[0]
            assert (action['resolution_owner'], action['blocking_phase']) == (owner, phase)
            assert action['detail'] == failure
            assert result['native_started'] is False and 'confirmation_token' not in result
    finally:
        engine.close()


def test_prepare_draft_profiles_freeze_grounded_limits_and_action_ownership(tmp_path):
    from copy import deepcopy

    from marvd_mcp.garment_prepare_actions import prepare_actions
    from marvd_mcp.garment_tools import GarmentPlanStore

    engine = Engine(create_offline_runtime(tmp_path))
    design = specimen()
    for field in ('quality_profile', 'output_profile', 'budget', 'template_assumptions'):
        design.pop(field)
    design['panels'] = [
        {
            'template': 'rectangle_mm_v1',
            'id': 'front',
            'name': 'Front',
            'width_mm': 10.0,
            'height_mm': 10.0,
            'grainline': {'x': 0.0, 'y': 1.0},
        }
    ]
    request = {
        'prepare_version': 1,
        'design': design,
        'profile_id': 'editable_static_v1',
        'goals': {'collision_free': True},
    }
    prepared = prepare_garment(engine, request)
    assert prepared['status'] == 'prepared'
    assert prepare_garment(engine, deepcopy(request))['plan_id'] == prepared['plan_id']
    plan, record = GarmentPlanStore(tmp_path).load(prepared['plan_id'])
    assert plan.spec.quality_profile.metrics['self_collision'].max == 0.0
    assert plan.spec.budget.native_calls == 5000
    assert (
        record['prepare_provenance']['profile']['metric_grounds']['self_collision']['kind']
        == 'design_goal'
    )
    assert all(
        {'target', 'reason_code', 'resolution_owner', 'next_action', 'blocking_phase', 'action_id'}
        <= row.keys()
        for row in prepared['unsupported_features']
    )
    assert all(
        row['resolution_owner'] != 'user_semantic'
        for row in prepared['unsupported_features']
        if 'ADAPTER_UNAVAILABLE' in row['reason_code']
    )
    changed = deepcopy(request)
    changed['budget'] = {'seconds': 90.0, 'native_calls': 900, 'repairs': 0}
    assert prepare_garment(engine, changed)['plan_id'] != prepared['plan_id']
    changed['goals']['fit'] = [
        {
            'id': 'width',
            'target_mm': 10.0,
            'tolerance_mm': 0.5,
            'measurement': {'kind': 'extent', 'panel_ids': ['front'], 'axis': 0},
        }
    ]
    fit = prepare_garment(engine, changed)
    assert fit['spec']['quality_profile']['metrics']['fit.width']['min'] == 9.5
    assert fit['plan_id'] != prepared['plan_id']
    changed['goals']['required_metrics'] = ['warp_strain_p95']
    missing = prepare_garment(engine, changed)
    assert missing['status'] == 'needs_profile' and 'plan_id' not in missing
    assert missing['unsupported_features'][0]['resolution_owner'] == 'profile_source'
    assert (
        missing['unsupported_features'] == prepare_garment(engine, changed)['unsupported_features']
    )
    changed['profile_id'] = 'unreviewed_material_profile'
    assert prepare_garment(engine, changed)['status'] == 'needs_profile'
    actions = prepare_actions(
        [
            {'reason_code': code, 'target': code}
            for code in (
                'GARMENT_ASSET_MISSING',
                'GARMENT_NATIVE_BUDGET_CONTROL_UNAVAILABLE',
                'GARMENT_HOST_UNSUPPORTED',
                'GARMENT_REST_CORRESPONDENCE_ADAPTER_UNAVAILABLE',
                'GARMENT_AVATAR_UNIQUE_TARGET_UNAVAILABLE',
            )
        ]
    )
    assert [row['resolution_owner'] for row in actions] == [
        'user_asset',
        'bootstrap',
        'host',
        'implementation',
        'user_semantic',
    ]


def test_prepare_reuses_stored_multimodal_draft_and_resolves_asset_hash_without_native_authority(
    tmp_path,
):
    from copy import deepcopy

    from test_pattern_drafts import make_analyzed_store, measurements

    from marvd_mcp.garment_tools import GarmentPlanStore
    from marvd_mcp.pattern_drafts import scale_draft

    engine = Engine(create_offline_runtime(tmp_path))
    store, draft_id = make_analyzed_store(tmp_path)
    engine.pattern_drafts = store
    design = {'garment_id': 'image-skirt', 'avatar_ref': 'avatar'}
    request = {
        'prepare_version': 1,
        'design': design,
        'draft_id': draft_id,
        'profile_id': 'editable_static_v1',
        'goals': {'collision_free': True},
        'panel_details': {
            panel: {'grainline': {'x': 0.0, 'y': 1.0}} for panel in ('front', 'back')
        },
    }
    unscaled = prepare_garment(engine, request)
    assert unscaled['status'] == 'input_required'
    assert unscaled['unsupported_features'][0]['reason_code'] == 'GARMENT_DRAFT_SCALE_REQUIRED'
    store.save_scaled(draft_id, scale_draft(store.load(draft_id), measurements()))
    prepared = prepare_garment(engine, request)
    assert prepared['status'] == 'prepared'
    assert prepared['spec']['panels'][0]['outline']['segments'][1]['start']['x'] == 371.0
    assert prepared['spec']['seams'][0]['second']['reverse'] is True
    assert prepared['prepare_provenance']['source']['draft_id'] == draft_id
    assert prepare_garment(engine, request)['plan_id'] == prepared['plan_id']
    missing_grain = deepcopy(request)
    missing_grain['panel_details'].pop('back')
    assert prepare_garment(engine, missing_grain)['status'] == 'input_required'
    override = deepcopy(request)
    override['design']['panels'] = []
    assert prepare_garment(engine, override)['status'] == 'precondition_failed'
    asset = tmp_path / 'fabric.zfab'
    request['design']['materials'] = [
        {
            'id': 'cloth',
            'asset_path': str(asset),
            'panel_ids': ['front', 'back'],
            'face': 'both',
            'required_physics': [],
            'required_appearance': [],
            'textures': [],
        }
    ]
    absent = prepare_garment(engine, request)
    assert absent['unsupported_features'][0]['resolution_owner'] == 'user_asset'
    asset.write_bytes(b'asset-1')
    first = prepare_garment(engine, request)
    _, retained = GarmentPlanStore(tmp_path).load(first['plan_id'])
    assert len(retained['spec']['materials'][0]['asset_sha256']) == 64
    asset.write_bytes(b'asset-2')
    assert prepare_garment(engine, request)['plan_id'] != first['plan_id']
    # The handoff remains design data; no source qualification or grant is accepted.
    request['capabilities'] = {'effect_verified': True}
    assert prepare_garment(engine, request)['reason_code'] == 'GARMENT_SPEC_INVALID'


def test_prepare_persists_deterministic_signed_plan_and_run_refuses_missing_real_routes(tmp_path):
    engine = Engine(create_offline_runtime(tmp_path))
    prepared = prepare_garment(engine, specimen())
    repeated = prepare_garment(engine, specimen())
    assert prepared['status'] == 'prepared' and prepared['execution_ready'] is False
    assert prepared['plan_id'] == repeated['plan_id']
    path = Path(prepared['plan_path'])
    assert path.is_file() and json.loads(path.read_text(encoding='utf-8'))['signature']
    blockers = {row['reason_code'] for row in prepared['unsupported_features']}
    assert 'GARMENT_ORDINARY_AUTHORING_PROFILE_UNAVAILABLE' in blockers
    assert 'GARMENT_SELECTIVE_PRESERVATION_ADAPTER_UNAVAILABLE' in blockers
    assert 'GARMENT_BROKER_STAGE_FACTORY_UNAVAILABLE' in blockers
    result = run_garment(engine, prepared['plan_id'], 'intent')
    assert result['status'] == 'precondition_failed' and result['effect_state'] == 'none'
    assert result['requested_operation_state'] == 'not_submitted'
    assert not (tmp_path / 'requests').exists()


def test_run_rejects_changed_signed_plan_and_plan_path_input(tmp_path):
    engine = Engine(create_offline_runtime(tmp_path))
    prepared = prepare_garment(engine, specimen())
    path = Path(prepared['plan_path'])
    changed = json.loads(path.read_text(encoding='utf-8'))
    changed['spec']['garment_id'] = 'different'
    path.write_text(json.dumps(changed), encoding='utf-8')
    rejected = run_garment(engine, prepared['plan_id'], 'intent')
    assert rejected['status'] == 'precondition_failed'
    assert rejected['error'] == 'GARMENT_PLAN_SIGNATURE_INVALID'
    assert run_garment(engine, '../secret', 'intent')['error'] == 'GARMENT_PLAN_ID_INVALID'


def test_public_spec_cannot_supply_capabilities_observations_or_grants(tmp_path):
    engine = Engine(create_offline_runtime(tmp_path))
    for field in ('capabilities', 'avatar_observation', 'grant', 'phase_handlers'):
        result = prepare_garment(engine, {**specimen(), field: {'effect_verified': True}})
        assert result['reason_code'] == 'GARMENT_SPEC_INVALID'
        assert result['native_started'] is False
    assert not (tmp_path / 'garment-plans').exists()


def test_server_registers_prepare_and_live_run_status_with_real_helpers(tmp_path):
    context = create_offline_runtime(tmp_path)
    server = create_server(context)
    try:
        prepared = server.marvd_exports.md_garment_prepare(specimen())
        assert prepared['status'] == 'prepared' and prepared['execution_ready'] is False
        assert server._tool_manager.get_tool('md_garment_prepare') is not None
        # Live execution stays hidden in offline discovery, while its helper still refuses safely.
        assert server._tool_manager.get_tool('md_garment_run') is None
        refused = server.marvd_exports.md_garment_run(prepared['plan_id'], 'intent')
        assert refused['effect_state'] == 'none'
    finally:
        server.close()


def test_installed_factory_cannot_substitute_bare_completed_for_durable_submission(tmp_path):
    engine = Engine(create_offline_runtime(tmp_path))
    engine.context.mode = 'windows_legacy'
    capabilities, avatar = observations()

    class SyntheticFactory:
        def observe(self, engine, spec, *, pid):
            return GarmentEnvironment(engine.context, capabilities, avatar, authoring_admitted=True)

        def submit(self, engine, plan, **arguments):
            assert callable(arguments['execute'])
            return {'status': 'completed'}

    engine.context.domain_factories['garment_authoring'] = SyntheticFactory()
    prepared = prepare_garment(engine, specimen())
    assert prepared['execution_ready'] is True
    rejected = run_garment(engine, prepared['plan_id'], 'intent')
    assert rejected['status'] == 'unknown_outcome' and rejected['effect_state'] == 'unknown'
    assert rejected['error'] == 'GARMENT_BROKER_SUBMISSION_RECEIPT_REQUIRED'


def test_default_ordinary_factory_signs_lowered_snapshot_without_promoting_presence(
    tmp_path, monkeypatch
):
    import hashlib
    from copy import deepcopy

    from marvd_mcp.atomic import atomic_write_json
    from marvd_mcp.bootstrap import create_windows_runtime
    from marvd_mcp.garment_tools import GarmentPlanStore
    from marvd_mcp.geometry_probe import CALIBRATED_EXECUTABLE, UNIT_EVIDENCE_ID
    from marvd_mcp.ordinary_garment import OrdinaryGarmentAuthoringFactory
    from marvd_mcp.shared.seam_relations import EVIDENCE_ID as SEWING_EVIDENCE_ID

    runtime = create_windows_runtime(tmp_path)
    assert isinstance(
        runtime.domain_factories['garment_authoring'], OrdinaryGarmentAuthoringFactory
    )
    engine = Engine(runtime)
    instance = {'pid': 123, 'process_start_time': 456, 'plugin_session_nonce': 'synthetic'}
    observed = {
        'instance': instance,
        'document_id': 'document',
        'document_epoch': 1,
        'mutation_ownership_contract': 'authoring_v1',
        'plugin_generation': 'synthetic',
        'native_call_budget_contract': 'actual_native_calls_v1',
        'native_call_budget_control_contract': 'native_budget_control_v1',
        'native_call_budget_admission_contract': 'journaled_authoring_context_v1',
        'scene': {'version': 'synthetic'},
        'pattern_binding_contract': {
            'contract': 'straight_outer_edges_v1',
            'available': True,
            'reason_code': None,
            'unit_binding': {
                'unit': 'mm',
                'meters_per_native_unit': 0.001,
                'evidence_id': UNIT_EVIDENCE_ID,
                'executable_sha256': CALIBRATED_EXECUTABLE,
                'md_build': '2026.1.149.58486',
                'python_abi': 'cpython-311',
                'native_3d_basis_verified': False,
            },
        },
    }
    observed['pattern_creation_contract'] = {
        'contract': 'straight_semantic_pattern_creation_v1',
        'available': True,
        'binding_contract': 'straight_outer_edges_v1',
        'effect_verified': False,
        'required_methods': [
            'CreatePatternWithPoints',
            'GetLineLength',
            'GetPatternCount',
            'GetPatternInputInformation',
            'GetPatternPieceName',
            'SetPatternPieceName',
        ],
        'unit_binding': deepcopy(observed['pattern_binding_contract']['unit_binding']),
    }
    observed['semantic_sewing_contract'] = {
        'contract': 'straight_outer_sewing_v1',
        'available': True,
        'partial_available': False,
        'max_patterns': 64,
        'max_seams': 256,
        'max_edges': 512,
        'effect_verified': False,
        'evidence_id': SEWING_EVIDENCE_ID,
        'required_methods': [
            'AddSeamlinePairGroup',
            'ExportPatternJSON',
            'GetSeamlinePairGroupCount',
            'GetPatternCount',
            'GetPatternPieceName',
            'GetPatternInputInformation',
            'GetLineLength',
        ],
        'unit_binding': deepcopy(observed['pattern_binding_contract']['unit_binding']),
    }
    catalog = {
        'authoring': observed,
        'modules': {
            'pattern_api': {
                'available': True,
                'functions': [
                    {
                        'name': 'CreatePatternWithPoints',
                        'doc': (
                            'CreatePatternWithPoints(arg0: List[Tuple[float, float, int]]) -> int'
                        ),
                    },
                    {
                        'name': 'SetPatternPieceName',
                        'doc': 'SetPatternPieceName(arg0: int, arg1: str) -> None',
                    },
                    {
                        'name': 'GetSeamlinePairGroupCount',
                        'doc': 'GetSeamlinePairGroupCount() -> int',
                    },
                ],
            },
            'export_api': {
                'available': True,
                'functions': [
                    {'name': 'GetAvatarCount', 'doc': 'GetAvatarCount() -> int'},
                    {'name': 'GetAvatarNameList', 'doc': 'GetAvatarNameList() -> List[str]'},
                ],
            },
        },
    }
    from marvd_mcp.shared.build_qualification import PATTERN_SIGNATURES

    catalog['modules']['pattern_api']['functions'][:0] = [
        {'name': name, 'doc': '\n'.join(sorted(signatures))}
        for name, signatures in PATTERN_SIGNATURES.items()
    ]
    atomic_write_json(engine.registry.runtime_path, catalog)
    monkeypatch.setattr(engine, '_ensure_runtime_manifest', lambda pid: True)
    calls = []
    patterns = []
    seam_count = 0

    def context(workflow, **arguments):
        assert workflow in {'authoring_context', 'list_patterns'}
        calls.append(workflow)
        return {
            'status': 'ok',
            'authenticated_response': True,
            'request_id': f'context-{len(calls)}',
            'target_instance': instance,
            'result': deepcopy(observed if workflow == 'authoring_context' else patterns),
        }

    def getter(module, function, args, **arguments):
        assert args == []
        assert module == (
            'pattern_api' if function == 'GetSeamlinePairGroupCount' else 'export_api'
        )
        calls.append(function)
        return {
            'status': 'ok',
            'authenticated_response': True,
            'request_id': function,
            'target_instance': instance,
            'result': seam_count
            if function == 'GetSeamlinePairGroupCount'
            else 1
            if function == 'GetAvatarCount'
            else ['avatar'],
        }

    monkeypatch.setattr(engine, 'workflow', context)
    monkeypatch.setattr(engine, 'api_invoke', getter)
    monkeypatch.setattr(
        engine,
        'authoring_submission',
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError('no mutation admitted')),
    )
    prepared = prepare_garment(engine, specimen(), pid=123)
    assert prepared['status'] == 'prepared' and prepared['execution_ready'] is False
    assert not (
        {
            'GARMENT_BROKER_DISCOVERY_ACCOUNTING_UNAVAILABLE',
            'GARMENT_NATIVE_BUDGET_CONTROL_UNAVAILABLE',
            'GARMENT_NATIVE_BUDGET_ADMISSION_UNAVAILABLE',
        }
        & {row['reason_code'] for row in prepared['unsupported_features']}
    )
    assert prepared['authoring_plan']['plan']['operations']
    plan, retained = GarmentPlanStore(tmp_path).load(prepared['plan_id'])
    assert retained['authoring']['native_unit'] == 'mm'
    assert retained['avatar_observation']['identity_verified'] is True
    assert (
        retained['capabilities']['api.pattern_api.CreatePatternWithPoints']['contract_checked']
        is True
    )
    assert (
        retained['capabilities']['api.pattern_api.CreatePatternWithPoints']['effect_verified']
        is False
    )
    assert (
        retained['capabilities']['authoring.patterns']['capability_id']
        == 'workflow.create_semantic_pattern'
    )
    assert retained['capabilities']['workflow.create_semantic_pattern']['contract_checked'] is True
    assert retained['capabilities']['workflow.create_semantic_pattern']['effect_verified'] is False
    assert 'workflow.create_semantic_pattern' in retained['authoring']['capability_ids']
    assert retained['capabilities']['workflow.semantic_sew']['contract_checked'] is True
    assert retained['capabilities']['workflow.semantic_sew']['effect_verified'] is False
    assert 'workflow.semantic_sew' in retained['authoring']['capability_ids']
    assert retained['authoring']['sewing_contract'] == observed['semantic_sewing_contract']
    assert (
        retained['capabilities']['workflow.observe_pattern_binding']['verification_scope']
        == 'readback_semantics_only'
    )
    assert retained['lowered'] == prepared['authoring_plan']
    native_plan = retained['lowered']['plan']
    allowance = plan.spec.budget.native_calls
    assert native_plan['native_call_budget'] == {
        'contract': 'actual_native_calls_v1',
        'limit': allowance,
        'scope': 'authoring_job_native_calls',
        'prepare_discovery_included': False,
    }
    assert native_plan['operations'][0]['kwargs']['_native_call_budget'] == allowance
    assert native_plan['operations'][1]['kwargs']['_native_call_budget'] == {
        '$stage_ref': {
            'stage_id': native_plan['stage_ids'][0],
            'path': ['native_call_budget', 'remaining'],
        }
    }
    repeated = prepare_garment(engine, specimen(), pid=123)
    assert repeated['plan_id'] == plan.plan_id
    assert calls.count('GetAvatarCount') == calls.count('GetAvatarNameList') == 2
    rejected = run_garment(engine, prepared['plan_id'], 'intent', pid=123)
    assert rejected['status'] == 'precondition_failed' and rejected['native_started'] is False
    assert 'GARMENT_AVATAR_LANDMARK_FRAME_ADAPTER_UNAVAILABLE' in {
        row['reason_code'] for row in rejected['unsupported_features']
    }
    observed['document_epoch'] = 2
    changed = prepare_garment(engine, specimen(), pid=123)
    assert changed['plan_id'] != prepared['plan_id']
    assert calls.count('GetAvatarCount') == 3
    patterns.append({'index': 0, 'name': 'Front'})
    collision = prepare_garment(engine, specimen(), pid=123)
    assert collision['plan_id'] != changed['plan_id']
    assert 'GARMENT_TARGET_NAME_ALREADY_EXISTS' in {
        row['reason_code'] for row in collision['unsupported_features']
    }
    asset = tmp_path / 'declared.zfab'
    asset.write_bytes(b'declared-source-v1')
    material_spec = specimen()
    material_spec['materials'] = [
        {
            'id': 'fabric',
            'asset_path': str(asset),
            'asset_sha256': hashlib.sha256(asset.read_bytes()).hexdigest(),
            'panel_ids': ['front'],
            'face': 'both',
            'required_physics': [],
            'required_appearance': [],
            'textures': [],
        }
    ]
    material_prepared = prepare_garment(engine, material_spec, pid=123)
    _, material_retained = GarmentPlanStore(tmp_path).load(material_prepared['plan_id'])
    source_asset = material_retained['authoring']['asset_observations'][0]
    assert (
        source_asset['declared_hash_matched'] is True and source_asset['native_verified'] is False
    )
    assert (
        prepare_garment(engine, material_spec, pid=123)['plan_id'] == material_prepared['plan_id']
    )
    asset.write_bytes(b'declared-source-v2')
    replaced_asset = prepare_garment(engine, material_spec, pid=123)
    assert replaced_asset['plan_id'] != material_prepared['plan_id']
    assert 'GARMENT_ASSET_SOURCE_HASH_CHANGED' in {
        row['reason_code'] for row in replaced_asset['unsupported_features']
    }
    sewing_spec = specimen()
    sewing_spec['seams'] = [
        {
            'id': 'join',
            'first': {
                'panel_id': 'front',
                'shape_id': 'outline',
                'edge_id': 'e0',
                'arc_start': 0.0,
                'arc_end': 1.0,
                'reverse': False,
            },
            'second': {
                'panel_id': 'front',
                'shape_id': 'outline',
                'edge_id': 'e2',
                'arc_start': 0.0,
                'arc_end': 1.0,
                'reverse': True,
            },
            'intent': 'match',
            'max_mismatch_ratio': 0.01,
            'duplicate_policy': 'reject',
        }
    ]
    patterns.clear()
    seam_count = 255
    within_capacity = prepare_garment(engine, sewing_spec, pid=123)
    _, inventory_retained = GarmentPlanStore(tmp_path).load(within_capacity['plan_id'])
    assert inventory_retained['authoring']['sewing_inventory'] == {'count': 255}
    assert not {
        'GARMENT_SEWING_PATTERN_CAPACITY_EXCEEDED',
        'GARMENT_SEWING_SEAM_CAPACITY_EXCEEDED',
    } & {row['reason_code'] for row in within_capacity['unsupported_features']}
    seam_count = 256
    full_inventory = prepare_garment(engine, sewing_spec, pid=123)
    assert full_inventory['plan_id'] != within_capacity['plan_id']
    assert 'GARMENT_SEWING_SEAM_CAPACITY_EXCEEDED' in {
        row['reason_code'] for row in full_inventory['unsupported_features']
    }
    patterns[:] = [{'index': index, 'name': f'Existing-{index}'} for index in range(64)]
    full_catalog = prepare_garment(engine, sewing_spec, pid=123)
    assert 'GARMENT_SEWING_PATTERN_CAPACITY_EXCEEDED' in {
        row['reason_code'] for row in full_catalog['unsupported_features']
    }
    catalog['modules']['pattern_api']['functions'].pop()
    atomic_write_json(engine.registry.runtime_path, catalog)
    missing_inventory = prepare_garment(engine, sewing_spec, pid=123)
    assert 'GARMENT_SEWING_INVENTORY_PREFLIGHT_UNAVAILABLE' in {
        row['reason_code'] for row in missing_inventory['unsupported_features']
    }
