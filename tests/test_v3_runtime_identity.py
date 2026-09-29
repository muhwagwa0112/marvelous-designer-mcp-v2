from copy import deepcopy

from marvd_mcp.contracts import runtime_fingerprint
from marvd_mcp.shared.codec import digest


def runtime():
    return {
        "md_build": "synthetic",
        "python_abi": "cpython-311",
        "plugin_hash": "a" * 64,
        "modules": {},
        "option_types": [
            {
                "name": "ImportExportOption",
                "error": None,
                "fields": [
                    {
                        "name": "bSaveColorWaysSingleFile",
                        "documented_type": "bool",
                        "runtime_type": "bool",
                        "default_observed": True,
                        "value": True,
                    }
                ],
            }
        ],
    }


def test_instance_default_is_preserved_but_not_mistaken_for_schema_drift():
    first = runtime()
    second = deepcopy(first)
    second["option_types"][0]["fields"][0]["value"] = False
    assert digest(first) != digest(second)
    assert runtime_fingerprint(first) == runtime_fingerprint(second)
    assert first["option_types"][0]["fields"][0]["value"] is True


def test_native_field_type_and_availability_changes_still_invalidate_binding():
    first = runtime()
    second = deepcopy(first)
    second["option_types"][0]["fields"][0]["runtime_type"] = "int"
    assert runtime_fingerprint(first) != runtime_fingerprint(second)
    second = deepcopy(first)
    second["option_types"][0]["error"] = "ConstructorUnavailable"
    assert runtime_fingerprint(first) != runtime_fingerprint(second)
