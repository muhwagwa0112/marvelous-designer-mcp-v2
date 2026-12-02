"""Synthetic schema checks, not coordinate calibration evidence."""

import importlib.util
from pathlib import Path

import pytest

from marvd_mcp.export_calibration import SIGNATURE, build_calibration_binding, calibration_options
from marvd_mcp.presets.export_profiles import EXPORT_FIELD_TYPES


def runtime():
    return {
        'md_build': '2026.1.149.58486',
        'python_abi': 'cpython-311',
        'plugin_hash': 'a' * 64,
        'modules': {
            'export_api': {'functions': [{'name': 'ExportOBJW', 'signatures': [SIGNATURE]}]}
        },
        'option_types': [
            {
                'name': 'ImportExportOption',
                'error': None,
                'fields': [
                    {
                        'name': name,
                        'runtime_type': kind,
                        'default_observed': name != 'bExportAnimation',
                    }
                    for name, kind in EXPORT_FIELD_TYPES.items()
                ],
            }
        ],
    }


def test_explicit_calibration_binding_is_plugin_compatible_without_fabricated_field():
    binding = build_calibration_binding(runtime(), profile_id='test-calibration')
    options = calibration_options(binding, scale=1.0, axes=(0, 1, 2))
    assert 'bExportAnimation' not in options['fields']
    assert binding['unavailable_documented_fields'] == ['bExportAnimation']
    spec = importlib.util.spec_from_file_location(
        'marvd_mcp.export_calibration_test',
        Path(__file__).resolve().parents[1] / 'plugin/marvd_mcp_v3.py',
    )
    plugin = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(plugin)
    operation = {
        'kind': 'api',
        'module': 'export_api',
        'function': 'ExportOBJW',
        'workflow': None,
        'capability_id': 'api.export_api.ExportOBJW',
        'args': ['D:/owned/calibration.obj', options],
        'kwargs': {},
    }
    assert (
        plugin._binding(
            {'operation': operation, 'contract_sha256': binding['contract_sha256']},
            {'api.export_api.ExportOBJW': binding},
            'test-calibration',
        )
        == binding
    )
    plugin._validate_bound_arguments(operation, binding)


def test_another_missing_option_cannot_be_silently_omitted():
    observed = runtime()
    next(field for field in observed['option_types'][0]['fields'] if field['name'] == 'scale')[
        'default_observed'
    ] = False
    with pytest.raises(ValueError, match='OPTION_SCHEMA_CHANGED'):
        build_calibration_binding(observed, profile_id='test-calibration')


def test_current_runtime_admits_only_measured_mesh_overloads_and_typed_options(
    tmp_path, monkeypatch
):
    from scripts.register_candidate import _general_mesh_profiles

    observed = runtime()
    observed["md_build"] = "2026.1.263.59265"
    fields = observed["option_types"][0]["fields"]
    for row in fields:
        if row["name"] == "bExportAnimation":
            row["error"] = "AttributeError"
        else:
            row["value"] = {"bool": False, "float": 0.0, "int": 0}[row["runtime_type"]]
    binding = build_calibration_binding(observed, profile_id="test")
    assert binding["signature"] == SIGNATURE and binding["unavailable_documented_fields"] == [
        "bExportAnimation"
    ]
    with pytest.raises(ValueError, match="RUNTIME_UNSUPPORTED"):
        build_calibration_binding(observed, profile_id="test", function="ExportFBXW")
    from marvd_mcp.export_calibration import ALEMBIC_SIGNATURE, FBX_SIGNATURE

    for name, signature in (("ExportFBXW", FBX_SIGNATURE), ("ExportAlembicW", ALEMBIC_SIGNATURE)):
        with pytest.raises(ValueError, match="SIGNATURE_UNRESOLVED"):
            build_calibration_binding(
                observed, profile_id="test", function=name, signature=signature
            )
        observed["modules"]["export_api"]["functions"].append(
            {"name": name, "signatures": [signature]}
        )
        measured = build_calibration_binding(
            observed, profile_id="test", function=name, signature=signature
        )
        assert measured["signature"] == signature
        assert measured["option_fields"] == binding["option_fields"]
    executable = tmp_path / "blender.exe"
    executable.write_bytes(b"unmeasured Blender build")
    with pytest.raises(ValueError, match="OBJ_CONSUMER_CALIBRATION_IDENTITY_CHANGED"):
        _general_mesh_profiles(observed, executable, None, tmp_path)
    monkeypatch.setattr(
        "marvd_mcp.atomic.sha256_file",
        lambda _: "2157db89aa366f94a6c216078d1457ac0bd141532990c23e4e11ac7019418ed9",
    )
    profiles = _general_mesh_profiles(observed, executable, None, tmp_path)
    assert set(profiles) == {"obj_export"}
    obj = profiles["obj_export"]
    assert obj["profile"]["consumer_expectation"] == {"kind": "obj_group_meshes", "tolerance": 1e-6}
    assert obj["profile"]["options"]["bExportFabric"] is True
    assert obj["profile"]["options"]["bExportAvatar"] is False
    assert obj["consumer"]["split_groups"] is True
    fields[0]["value"] = "false"
    with pytest.raises(ValueError, match="OPTION_SCHEMA_CHANGED"):
        build_calibration_binding(observed, profile_id="test")
