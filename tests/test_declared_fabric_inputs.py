"""Pinned historical expectations plus independent scripted readback; no native qualification."""

import json
from copy import deepcopy
from pathlib import Path

import pytest
import test_candidate_profile_v4
import test_fabric_replace_readback
import test_final_policy
from test_fabric_replace_readback import bindings, run
from test_final_policy import missing_consumers
from test_final_policy_namespace import complete_contract_runtime

from marvd_mcp.qualification import fabric_inputs
from marvd_mcp.shared.codec import NativeCodec, digest
from marvd_mcp.shared.fabric_readback import PATH_STEM_NAME_BASIS, validate_source_expectation
from scripts import prepare_final_policy as policy

# Shared pytest fixtures, registered in this module under their own names.
plugin = test_candidate_profile_v4.plugin
scenario = test_fabric_replace_readback.scenario
asset_tree = test_final_policy.asset_tree


def add_expectation(case):
    properties = {'rollWidth': 44.0, 'styleChipList': [{'materialFront': {'roughness': 0.8}}]}
    capture = case.source.parent / 'capture.json'
    capture.write_text(
        json.dumps(
            {
                'complete': True,
                'entries': [
                    {
                        'index': 1,
                        'name': 'Fusible (Common)',
                        'sha256': policy._hash(case.source),
                        'information': properties,
                        'properties': properties,
                    }
                ],
            }
        )
    )
    expected = {
        'kind': 'historical_capture_expected_input',
        'native_verified': False,
        'asset_path': str(case.source),
        'asset_sha256': policy._hash(case.source),
        'name': 'Fusible (Common)',
        'properties': properties,
        'capture_index': 1,
        'capture_ref': {
            'path': str(capture),
            'size': capture.stat().st_size,
            'sha256': policy._hash(capture),
        },
    }
    case.guard['fabric_source_expectation'] = expected
    return expected


@pytest.mark.parametrize('path_name', [False, True])
@pytest.mark.parametrize(
    'fault',
    [
        None,
        'no_change',
        'name_only',
        'wrong_name',
        'wrong_properties',
        'other_name',
        'other_properties',
        'count',
        'source_ref',
    ],
)
def test_declared_projection_and_only_expected_target_rename(scenario, fault, path_name):
    expected = add_expectation(scenario)
    if path_name:
        expected.update(target_name=scenario.source.stem, target_name_basis=PATH_STEM_NAME_BASIS)
    target_name = expected.get('target_name', expected['name'])
    if fault == 'no_change':
        scenario.properties[0] = deepcopy(expected['properties'])
        scenario.rows[0]['name'] = target_name
        scenario.guard['fabric'] = dict(scenario.rows[0])
        scenario.guard['fabric_catalog_sha256'] = digest(scenario.rows)

    def sdk():
        if fault != 'name_only':
            scenario.properties[0] = deepcopy(expected['properties'])
        scenario.rows[0]['name'] = target_name
        if fault == 'wrong_name':
            scenario.rows[0]['name'] = 'unapproved'
        if fault == 'wrong_properties':
            scenario.properties[0]['rollWidth'] = 99
        if fault == 'other_name':
            scenario.rows[1]['name'] = 'unapproved'
        if fault == 'other_properties':
            scenario.properties[1]['rollWidth'] = 99
        if fault == 'count':
            scenario.rows.append({'index': 2, 'name': 'extra'})
            scenario.properties.append({'rollWidth': 22, 'styleChipList': []})
        if fault == 'source_ref':
            Path(expected['capture_ref']['path']).write_bytes(b'changed expectation')

    result = run(scenario, sdk)
    assert (result['postcondition_state'] == 'passed') is (fault is None)
    assert (result['effect_state'] == 'applied') is (fault is None)
    observation = NativeCodec().decode(result['result'])['postcondition']
    assert observation['target_after'] == scenario.rows[0]
    assert observation['expected_target_name'] == target_name
    assert (
        not observation['hidden_properties_verified']
        and not observation['texture_identity_verified']
    )
    if fault is None:
        assert (
            observation['declared_projection_matched']
            and observation['expected_target_name_matched']
        )
        assert not observation['catalog_preserved'] and observation['non_target_catalog_preserved']


def test_capture_ref_drift_refuses_before_callback(scenario):
    expected = add_expectation(scenario)
    Path(expected['capture_ref']['path']).write_bytes(b'changed')
    with pytest.raises(ValueError, match='CAPTURE_CHANGED'):
        scenario.plugin._prepare_postcondition(
            scenario.operation, scenario.binding, {}, execution_guard=scenario.guard
        )


def discovery(tree):
    repo, exe, public = tree
    return policy.discover_fixture_assets(repo=repo, md_executables=[exe], public_documents=public)


def test_declared_three_assets_preserve_tail_and_copy_capture_bytes(asset_tree, tmp_path):
    original = discovery(asset_tree)
    selected = fabric_inputs.select_declared_fabrics(original)
    entries = selected['fabric_assets']['entries']
    assert selected['fabric_assets']['status'] == 'resolved' and len(entries) == 3
    assert [e['sha256'] for e in entries[1:]] == [
        e['sha256'] for e in original['fabric_assets']['entries'][1:]
    ]
    assert entries[0]['expected_input']['native_verified'] is False
    raw = Path(entries[0]['expected_input']['capture_ref']['path']).read_bytes()
    copied = policy._materialize_assets(selected, tmp_path / 'outputs/fixtures')
    expected = copied['fabric_assets']['entries'][0]['expected_input']
    assert expected['target_name'] == Path(expected['asset_path']).stem
    assert expected['target_name_basis'] == PATH_STEM_NAME_BASIS
    assert expected['name'] == 'Fusible (Common)'
    assert Path(expected['capture_ref']['path']).read_bytes() == raw
    assert validate_source_expectation(expected, expected['asset_path']) == expected


@pytest.mark.parametrize('fault', ['asset', 'capture', 'empty', 'missing_tail'])
def test_no_valid_fallback_on_missing_or_unproven_selection(asset_tree, fault):
    selected = fabric_inputs.selection_manifest()
    root = asset_tree[0] / 'artifacts/host-fixtures/checkpoint-fabrics'
    if fault == 'asset':
        (root / selected['first']['path']).write_bytes(b'changed')
    elif fault == 'capture':
        (root / selected['first']['capture_path']).write_bytes(b'changed')
    elif fault == 'missing_tail':
        (root / selected['remaining'][0]['path']).unlink()
    else:
        path = root / selected['first']['capture_path']
        record = json.loads(path.read_text())
        properties = {'rollWidth': 44.0, 'styleChipList': []}
        record['entries'][0].update(information=properties, properties=properties)
        path.write_text(json.dumps(record))
        selected['first']['capture_sha256'] = policy._hash(path)
    result = fabric_inputs.select_declared_fabrics(discovery(asset_tree))['fabric_assets']
    assert result['status'] == 'unresolved' and result['entries'] == []


def test_final_prepare_loader_and_native_asset_selector_use_same_sealed_inputs(
    asset_tree, tmp_path, monkeypatch
):
    from test_final_native_driver import load_driver

    observed = complete_contract_runtime()
    for binding in bindings().values():
        rows = observed['modules'].setdefault(binding['module'], {'functions': []})['functions']
        rows[:] = [row for row in rows if row['name'] != binding['function']]
        rows.append({'name': binding['function'], 'signatures': [binding['signature']]})
    source = tmp_path / 'runtime.json'
    source.write_text(json.dumps(observed))
    found = discovery(asset_tree)
    monkeypatch.setattr(policy, 'discover_fixture_assets', lambda: found)
    monkeypatch.setattr(policy, '_consumers', missing_consumers)
    prepared = policy.prepare_policy(source, tmp_path / 'prepared')
    root = Path(prepared['output_root'])
    build = {
        'bindings_sha256': policy._hash(root / 'bindings.json'),
        'domain_profiles_sha256': policy._hash(root / 'domain-profiles.json'),
    }
    admitted = policy.load_sealed_policy(root, build, observed, tmp_path / 'private')
    profile = admitted['domain_profiles']['qualification']['candidate']
    assert profile['require_declared_fabric_source']
    assert (
        profile['first_fabric_source'] == admitted['fabric_assets']['entries'][0]['expected_input']
    )
    driver = load_driver()
    monkeypatch.setattr(
        driver,
        '_install',
        lambda: {
            'fixture_fabric_assets': admitted['fabric_assets'],
            'artifact_roots': list(map(str, admitted['artifact_roots'])),
        },
    )
    assert driver._fabric_assets() == [
        Path(e['path']) for e in admitted['fabric_assets']['entries']
    ]
    Path(profile['first_fabric_source']['capture_ref']['path']).write_bytes(b'changed')
    with pytest.raises(ValueError):
        policy.load_sealed_policy(root, build, observed, tmp_path / 'private')


@pytest.mark.parametrize(
    'field,value', [('target_name', 'arbitrary'), ('target_name_basis', 'native_observed')]
)
def test_path_name_declaration_drift_refused(scenario, field, value):
    expected = add_expectation(scenario)
    expected.update(target_name=scenario.source.stem, target_name_basis=PATH_STEM_NAME_BASIS)
    expected[field] = value
    with pytest.raises(ValueError, match='TARGET_NAME_INVALID'):
        validate_source_expectation(expected, scenario.source)
