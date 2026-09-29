from copy import deepcopy

import pytest

from marvd_mcp.artifacts.obj_groups import compare_groups, source_groups
from marvd_mcp.presets.export_profiles import ExportError

OBJ = '''v 0 0 0
v 0.1 0 0
v 0 0.15 0
vt 0 0
vt 1 0
vt 0 1
g front
usemtl fabric
f 1/1 2/2 3/3
g back
f 1/1 2/2 3/3
'''


def observed(tmp_path):
    path = tmp_path / 'cloth.obj'
    path.write_text(OBJ)
    source = source_groups(path)
    return {
        'measurements': {
            'format': 'obj',
            'source_groups': source,
            'source_pattern_fabrics': {'front': 0, 'back': 0},
            'meshes': [
                {
                    'name': name,
                    'vertices': 3,
                    'polygons': 1,
                    'uv_layers': 1,
                    'dimensions': [0.1, 0.15, 0],
                    'materials': ['fabric'],
                }
                for name in source
            ],
        }
    }


EXPECT = {'kind': 'obj_group_meshes', 'tolerance': 1e-6}


@pytest.mark.parametrize(
    'change',
    [None, 'name', 'dimensions', 'vertices', 'polygons', 'uv_layers', 'materials', 'fabric'],
)
def test_named_groups_compare_geometry_materials_and_native_partition(tmp_path, change):
    value = observed(tmp_path)
    if change == 'fabric':
        value['measurements']['source_pattern_fabrics']['back'] = 1
    elif change:
        value['measurements']['meshes'][0][change] = {
            'name': 'wrong-target',
            'dimensions': [0.1, 0.16, 0],
            'vertices': 4,
            'polygons': 2,
            'uv_layers': 0,
            'materials': ['wrong-fabric'],
        }[change]
    comparison = compare_groups(value, EXPECT, require_materials=True)
    assert comparison['passed'] is (change is None)
    assert comparison['absolute_axes_verified'] is False


def test_duplicate_imported_names_and_missing_native_mapping_are_rejected(tmp_path):
    value = observed(tmp_path)
    value['measurements']['meshes'][1] = deepcopy(value['measurements']['meshes'][0])
    assert not compare_groups(value, EXPECT, require_materials=True)['passed']
    value['measurements']['source_pattern_fabrics'] = None
    with pytest.raises(ExportError, match='OBJ_GROUP_MEASUREMENT_REQUIRED'):
        compare_groups(value, EXPECT, require_materials=True)


def test_export_projects_native_axes_for_broker_without_inventing_entry(tmp_path):
    from test_v3_export import SyntheticSession

    from marvd_mcp.broker.worker import classify_job_result
    from marvd_mcp.workflows.export import ExportRunner

    class Session(SyntheticSession):
        def call(self, operation, **kwargs):
            return {**super().call(operation, **kwargs), 'native_started': True}

    result = ExportRunner(Session(), output_root=tmp_path).run_bundle(
        filename='cloth.obj',
        format='obj',
        expected_files=('cloth.obj',),
        required_level='dependency_closure',
        metadata={},
        operation_factory=lambda path: {
            'kind': 'api',
            'capability_id': 'api.export_api.ExportOBJW',
            'module': 'export_api',
            'function': 'ExportOBJW',
            'workflow': None,
            'args': [str(path)],
            'kwargs': {},
        },
    )
    assert classify_job_result(result, mutation=True)['state'] == 'completed'
    result['native_started'] = None
    assert classify_job_result(result, mutation=True)['state'] == 'unknown'
