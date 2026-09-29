"""Scripted same-call fabric observations through the real plugin evaluator; no native proof."""

import json
import uuid
from copy import deepcopy
from types import SimpleNamespace

import pytest
import test_candidate_profile_v4

from marvd_mcp.fixture_profiles import fixture_bindings
from marvd_mcp.shared.bootstrap import file_digest
from marvd_mcp.shared.codec import NativeCodec, digest
from marvd_mcp.shared.fabric_readback import ADAPTER, material_properties
from marvd_mcp.workflows.fixture import FixtureRunner, returned
from scripts.run_native_host_cases import fixture_profile

# Shared pytest fixtures, registered in this module under their own names.
plugin = test_candidate_profile_v4.plugin


def bindings():
    signatures = {
        'pattern_api': [
            'CreatePatternWithPoints(arg0: List[Tuple[float, float, int]]) -> int',
            'GetPatternInformation(arg0: int) -> str',
            'GetAllStitchProperty() -> str',
        ],
        'fabric_api': [
            'AddFabric(arg0: str) -> int',
            'GetFabricInfo(arg0: int) -> str',
            'ReplaceFabric(arg0: int, arg1: str) -> bool',
            'ExportZFabW(arg0: str, arg1: int) -> str',
            'SetFabricNameW(arg0: int, arg1: str) -> None',
        ],
        'export_api': ['GetAvatarCount() -> int'],
    }
    runtime = {
        'md_build': 'scripted',
        'python_abi': 'cpython-311',
        'plugin_hash': 'a' * 64,
        'option_types': [],
        'modules': {
            m: {'functions': [{'name': s.split('(')[0], 'signatures': [s]} for s in rows]}
            for m, rows in signatures.items()
        },
    }
    return fixture_bindings(runtime, profile_id='test')


@pytest.fixture
def scenario(tmp_path, plugin, monkeypatch):
    source = tmp_path / 'source.zfab'
    source.write_bytes(b'opaque fixture asset bytes')
    rows = [{'index': 0, 'name': 'FABRIC 1'}, {'index': 1, 'name': 'Other'}]
    properties = [
        {
            'rollWidth': 44.0,
            'styleChipList': [
                {'id': 1, 'thumbnail': 'old', 'materialFront': {'id': 10, 'roughness': 0.5}}
            ],
        },
        {'rollWidth': 55.0, 'styleChipList': []},
    ]
    api = SimpleNamespace(
        GetFabricCount=lambda current: len(rows),
        GetFabricNameW=lambda i: rows[i]['name'],
        GetFabricInfo=lambda i: json.dumps(properties[i]),
    )
    original = plugin.importlib.import_module
    monkeypatch.setattr(
        plugin.importlib,
        'import_module',
        lambda name, *a, **k: api if name == 'fabric_api' else original(name, *a, **k),
    )
    operation = {
        'kind': 'api',
        'module': 'fabric_api',
        'function': 'ReplaceFabric',
        'workflow': None,
        'capability_id': 'api.fabric_api.ReplaceFabric',
        'args': [0, str(source)],
        'kwargs': {},
    }
    guard = {
        'fabric': dict(rows[0]),
        'fabric_catalog_sha256': digest(rows),
        'fabric_source_sha256': file_digest(source),
    }
    binding = bindings()[operation['capability_id']]
    return SimpleNamespace(
        plugin=plugin,
        source=source,
        rows=rows,
        properties=properties,
        operation=operation,
        guard=guard,
        binding=binding,
        api=api,
    )


def run(case, mutate, value=True):
    observe = case.plugin._prepare_postcondition(
        case.operation, case.binding, {}, execution_guard=case.guard
    )
    calls = []

    def call():
        calls.append(True)
        mutate()
        return value

    result = case.plugin._evaluate_call(
        {'request_id': str(uuid.uuid4()), 'operation': case.operation},
        case.binding,
        call,
        observe,
        NativeCodec(),
    )
    assert calls == [True]
    return result


def test_observable_change_passes_with_explicit_limits_and_fixture_unwrap(scenario):
    def change():
        scenario.properties[0]['rollWidth'] = 60.0

    result = run(scenario, change)
    assert result['postcondition_state'] == 'passed' and result['effect_state'] == 'applied'
    observed = NativeCodec().decode(result['result'])['postcondition']
    assert observed['before']['rollWidth'] == 44.0 and observed['after']['rollWidth'] == 60.0
    assert observed['source_preserved'] and observed['catalog_preserved']
    assert observed['other_fabrics_properties_preserved']
    assert not observed['source_material_equivalence_verified']
    assert not observed['hidden_properties_verified'] and not observed['texture_identity_verified']
    runner = FixtureRunner(SimpleNamespace(call=lambda *a, **k: result), fixture_profile())
    assert runner._call(scenario.operation, guard=scenario.guard) is True
    assert returned(result) is True
    assert len(runner.fabrics) == 3


@pytest.mark.parametrize(
    'change',
    ['none', 'generated_ids_only', 'other_fabric', 'target_name', 'source', 'false_return'],
)
def test_bool_or_slot_or_wrong_change_cannot_pass(scenario, change):
    def mutate():
        if change not in {'none', 'generated_ids_only'}:
            scenario.properties[0]['rollWidth'] = 60.0
        if change == 'generated_ids_only':
            chip = scenario.properties[0]['styleChipList'][0]
            chip.update(id=8, thumbnail='new')
            chip['materialFront']['id'] = 99
        if change == 'other_fabric':
            scenario.properties[1]['rollWidth'] = 9.0
        if change == 'target_name':
            scenario.rows[0]['name'] = 'Unreviewed renamed target'
        if change == 'source':
            scenario.source.write_bytes(b'changed source')

    result = run(scenario, mutate, value=change != 'false_return')
    assert result['postcondition_state'] == 'failed'
    assert result['effect_state'] in {'unknown', 'partial'}
    runner = FixtureRunner(SimpleNamespace(call=lambda *a, **k: result), fixture_profile())
    with pytest.raises(ValueError):
        runner._call(scenario.operation)


def test_unavailable_post_info_keeps_native_success_but_unknown_effect(scenario):
    result = run(scenario, lambda: scenario.properties.__setitem__(0, {'unsupported': True}))
    assert result['api_outcome'] == 'success' and result['native_started']
    assert result['postcondition_state'] == 'unavailable' and result['effect_state'] == 'unknown'


@pytest.mark.parametrize(
    'fault', ['hash_missing', 'source_changed', 'target_index', 'target_name', 'catalog', 'schema']
)
def test_bad_prestate_refused_before_any_mutation(scenario, fault):
    if fault == 'hash_missing':
        scenario.guard.pop('fabric_source_sha256')
    if fault == 'source_changed':
        scenario.source.write_bytes(b'changed')
    if fault == 'target_index':
        scenario.operation['args'][0] = 1
    if fault == 'target_name':
        scenario.guard['fabric']['name'] = 'foreign'
    if fault == 'catalog':
        scenario.guard['fabric_catalog_sha256'] = '0' * 64
    if fault == 'schema':
        scenario.properties[0] = {}
    with pytest.raises(ValueError):
        scenario.plugin._prepare_postcondition(
            scenario.operation, scenario.binding, {}, execution_guard=scenario.guard
        )


def test_binding_hash_and_existing_guard_bind_the_replace_argument(scenario, tmp_path):
    binding = scenario.binding
    assert binding['required_postconditions'] == [ADAPTER]
    assert binding['contract_sha256'] == digest(
        {k: v for k, v in binding.items() if k != 'contract_sha256'}
    )
    path = str(tmp_path / 'doc.zprj')
    helpers = {
        '_scene_snapshot': lambda: {'project_path': path},
        '_workflow': lambda *a: deepcopy(scenario.rows),
    }
    guard = {**scenario.guard, 'project_path': path}
    op = {**scenario.operation, 'kwargs': {'__marvd_guard_v3': guard}}
    scenario.plugin._assert_execution_guard({'operation': op}, binding, helpers)
    op['args'] = [1, str(scenario.source)]
    with pytest.raises(ValueError, match='FABRIC_TARGET_STALE'):
        scenario.plugin._assert_execution_guard({'operation': op}, binding, helpers)


def test_checkpoint_and_same_call_share_identical_projection():
    from marvd_mcp.fabric_checkpoint import material_properties as checkpoint_projection

    assert checkpoint_projection is material_properties
    raw = {'rollWidth': 44.0, 'styleChipList': []}
    assert material_properties(raw) == raw
