"""Synthetic checkpoint preservation seams; not MD qualification."""
from copy import deepcopy
from types import SimpleNamespace
from uuid import uuid4

import pytest

from marvd_mcp.atomic import sha256_file
from marvd_mcp.fabric_checkpoint import FabricCatalogCheckpoint, REQUIRED_BINDINGS, material_properties
from marvd_mcp.scene.restoration import compare_restored_snapshot
from marvd_mcp.shared.codec import NativeCodec, canonical_bytes


def test_export_binding_is_accepted_by_plugin_and_observes_exact_file(tmp_path):
    import importlib.util
    from pathlib import Path
    from marvd_mcp.fixture_profiles import fixture_bindings
    # Minimal explicit observed signatures needed by the fixture profile compiler.
    signatures = {
        'pattern_api': ['CreatePatternWithPoints(arg0: List[Tuple[float, float, int]]) -> int',
                        'GetPatternInformation(arg0: int) -> str', 'GetAllStitchProperty() -> str'],
        'fabric_api': ['AddFabric(arg0: str) -> int', 'GetFabricInfo(arg0: int) -> str',
                       'ReplaceFabric(arg0: int, arg1: str) -> bool',
                       'ExportZFabW(arg0: str, arg1: int) -> str', 'SetFabricNameW(arg0: int, arg1: str) -> None'],
        'export_api': ['GetAvatarCount() -> int']}
    runtime = {'md_build': 'synthetic', 'python_abi': 'cpython-311', 'plugin_hash': 'a' * 64, 'option_types': [],
               'modules': {module: {'functions': [{'name': sig.split('(')[0], 'signatures': [sig]}
                                                  for sig in values]} for module, values in signatures.items()}}
    bindings = fixture_bindings(runtime, profile_id='synthetic')
    key = 'api.fabric_api.ExportZFabW'
    spec = importlib.util.spec_from_file_location('marvd_mcp.catalog_export_test',
        Path(__file__).resolve().parents[1] / 'plugin/marvd_mcp_v3.py')
    plugin = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(plugin)
    path = tmp_path / 'fabric.zfab'
    op = {'kind': 'api', 'module': 'fabric_api', 'function': 'ExportZFabW', 'workflow': None,
          'capability_id': key, 'args': [str(path), 0], 'kwargs': {}}
    binding = plugin._binding({'operation': op, 'contract_sha256': bindings[key]['contract_sha256']}, bindings, 'synthetic')
    observe = plugin._prepare_postcondition(op, binding, {'artifact_roots': [str(tmp_path)]})
    path.write_bytes(b'synthetic-fabric')
    assert observe(str(path))['matched'] is True


def test_uuid_mapping_does_not_hide_missing_fabrics_or_material_assignment():
    expected = {'document_id': str(uuid4()), 'instance': {'pid': 1}, 'runtime_fingerprint': 'a' * 64,
        'patterns': [{'index': 0, 'name': 'Front', 'fabric_index': 3, 'field_errors': {},
                      'information': {'uuid': str(uuid4()), 'id': 20}}],
        'fabrics': [{'index': 3, 'name': 'Cotton'}, {'index': 4, 'name': 'Unused'}]}
    actual = deepcopy(expected)
    actual['patterns'][0].update(index=7, fabric_index=1)
    actual['patterns'][0]['information']['id'] = 99
    actual['fabrics'][0]['index'] = 1
    actual['fabrics'][1]['index'] = 0
    comparison = compare_restored_snapshot(expected, actual, {3: 1, 4: 0})
    assert comparison['matches'] and comparison['pattern_index_map'] == {0: 7}
    actual['fabrics'].pop()
    assert not compare_restored_snapshot(expected, actual, {3: 1})['matches']
    actual = deepcopy(expected)
    actual['patterns'][0]['fabric_index'] = 4
    assert not compare_restored_snapshot(expected, actual, {3: 3, 4: 4})['matches']


def test_checkpoint_asset_tamper_is_rejected_without_native_calls(tmp_path):
    directory = tmp_path / 'checkpoint'
    directory.mkdir()
    path = directory / '0.zfab'
    path.write_bytes(b'synthetic-fabric')
    record = {'schema_version': 1, 'complete': True, 'directory': str(directory),
              'entries': [{'index': 0, 'name': 'Fabric', 'path': str(path), 'sha256': sha256_file(path)}]}
    session = SimpleNamespace(bridge=SimpleNamespace(bindings=dict.fromkeys(REQUIRED_BINDINGS), output_roots=(tmp_path,)))
    adapter = FabricCatalogCheckpoint(session)
    (directory / 'capture.json').write_bytes(canonical_bytes(record))
    adapter.validate(record)
    path.write_bytes(b'changed')
    with pytest.raises(ValueError, match='ASSET_CHANGED'):
        adapter.validate(record)


def test_missing_fabric_restored_and_renamed_with_observed_properties(tmp_path):
    directory = tmp_path / 'checkpoint'
    directory.mkdir()
    path = directory / '8.zfab'
    path.write_bytes(b'synthetic-fabric')
    info = {'rollWidth': 44.0, 'styleChipList': [{'id': 1, 'thumbnail': 'old.png',
            'materialFront': {'id': 10, 'roughness': 0.5}}]}
    entries = [{'index': 8, 'name': 'Unused', 'path': str(path), 'sha256': sha256_file(path),
                'properties': material_properties(info)}]
    rows, calls = [], []
    def call(op, **kwargs):
        calls.append(op['function'])
        if op['function'] == 'AddFabric':
            rows.append({'index': 2, 'name': '8', 'field_errors': {}})
            value = 2
        elif op['function'] == 'SetFabricNameW':
            assert kwargs['target_preconditions']['fabric']['index'] == 2
            rows[0]['name'] = 'Unused'
            value = None
        else:
            value = deepcopy(info)
            value['styleChipList'][0].update(id=3, thumbnail='new.png')
            value['styleChipList'][0]['materialFront']['id'] = 30
        return {'transport_state': 'responded', 'api_outcome': 'success', 'postcondition_state': 'passed',
                'effect_state': 'none' if op['function'] == 'GetFabricInfo' else 'applied',
                'result': NativeCodec().encode(value)}
    session = SimpleNamespace(bridge=SimpleNamespace(bindings=dict.fromkeys(REQUIRED_BINDINGS), output_roots=(tmp_path,)),
                              read=lambda name: deepcopy(rows), call=call, new_id=lambda: str(uuid4()))
    record = {'schema_version': 1, 'complete': True, 'directory': str(directory), 'entries': entries}
    (directory / 'capture.json').write_bytes(canonical_bytes(record))
    result = FabricCatalogCheckpoint(session).restore_missing(record)
    assert result['index_map'] == {'8': 2}
    assert result['hidden_properties_verified'] is False
    assert calls == ['AddFabric', 'SetFabricNameW', 'GetFabricInfo']
    canonical_bytes(result)  # This report is signed/stored and must be strict JSON.
    altered = deepcopy(info)
    altered['styleChipList'][0]['materialFront']['roughness'] = 0.8
    assert material_properties(altered) != material_properties(info)
