from __future__ import annotations

import pytest

from marvd_mcp.atomic import atomic_write_json, read_json
from marvd_mcp.config import OFFICIAL_MANIFEST_PATH, UI_CATALOG_PATH
from marvd_mcp.manifest import CapabilityRegistry, infer_domain, infer_risk, infer_ui_risk
from marvd_mcp.models import Risk


def test_official_manifest_has_bundled_surface_and_scoped_exchange_refresh():
    manifest = read_json(OFFICIAL_MANIFEST_PATH)
    assert manifest["unique_functions"] == 512
    assert manifest["overload_signatures"] == 590
    assert manifest["option_type_count"] == 11
    assert set(manifest["modules"]) == {
        "export_api",
        "import_api",
        "pattern_api",
        "fabric_api",
        "utility_api",
        "rest_api",
    }
    functions = {row["name"]: row for row in manifest["modules"]["pattern_api"]["functions"]}
    exchange = {
        "ExportPatternJSON",
        "ImportPatternJSON",
        "ExportPatternCPX",
        "ImportPatternCPX",
        "ConvertPatternJSONToCPX",
    }
    refresh = manifest["partial_updates"][0]
    assert set(refresh["capability_ids"]) == {f"api.pattern_api.{name}" for name in exchange}
    assert manifest["fetched_at"] != refresh["collected_at"]
    assert functions["ConvertPatternJSONToCPX"]["signatures"] == [
        "ConvertPatternJSONToCPX ( _jsonPath : str, _cpxPath : str ) -> bool"
    ]
    for name in exchange:
        assert functions[name]["provenance"][0]["collected_at"] == refresh["collected_at"]
    assert "Deprecated" in functions["ExportPatternJSON"]["doc"]
    assert "Deprecated" in functions["ImportPatternJSON"]["doc"]


def test_registry_classifies_every_static_capability(tmp_path):
    registry = CapabilityRegistry(
        official_path=OFFICIAL_MANIFEST_PATH,
        runtime_path=tmp_path / "runtime.json",
        ui_path=UI_CATALOG_PATH,
        runtime_ui_path=tmp_path / "runtime-ui.json",
    )
    coverage = registry.coverage()
    assert coverage["total"] >= 548
    assert coverage["unclassified"] == []
    assert coverage["unsupported_classification"] == []
    assert coverage["unjustified_unavailable"] == []
    assert set(coverage["by_support"]) <= {
        "implemented",
        "conditional",
        "unavailable_dependency",
    }
    assert coverage["by_route"]["python_api"] == 512
    assert coverage["gate_passed"] is False


def test_risk_and_domain_inference_are_conservative():
    assert infer_risk("GetPatternSize", "pattern_api") == Risk.READ_ONLY
    assert infer_risk("DeletePattern", "pattern_api") == Risk.DESTRUCTIVE
    assert infer_risk("CallRESTPost", "rest_api") == Risk.EXTERNAL
    assert infer_risk("ExportThumbnail3D", "export_api") == Risk.MUTATING
    assert infer_risk("OpenAIStudio", "utility_api") == Risk.EXTERNAL
    assert infer_risk("SetSubstancePreset", "fabric_api") == Risk.MUTATING
    assert infer_domain("CreateSewingLine", "pattern_api") == "sewing"
    assert infer_domain("ExportTurntableImages", "export_api") == "render"


def test_runtime_presence_is_distinct_from_contract_and_effect(tmp_path):
    registry = CapabilityRegistry(
        runtime_path=tmp_path / "runtime.json",
        runtime_ui_path=tmp_path / "runtime-ui.json",
        verification_root=tmp_path,
    )
    registry.save_runtime(
        {
            "modules": {
                "pattern_api": {
                    "functions": [
                        {"name": "GetPatternCount", "signatures": ["GetPatternCount() -> int"]},
                        {
                            "name": "OpaqueRuntimeFunction",
                            "signatures": ["OpaqueRuntimeFunction() -> object"],
                        },
                    ]
                }
            }
        }
    )
    known = registry.get("api.pattern_api.GetPatternCount")
    opaque = registry.get("api.pattern_api.OpaqueRuntimeFunction")
    assert known.documented and known.present and known.contract_checked
    assert not known.effect_verified
    assert not opaque.documented and opaque.present
    assert not opaque.contract_checked and not opaque.effect_verified
    registry.validate_runtime(False)
    assert registry.get(known.id).present is None
    with pytest.raises(LookupError):
        registry.get(opaque.id)


def test_localized_runtime_control_keeps_destructive_automation_identity(tmp_path):
    assert infer_ui_risk("삭제", "MVSingleApplication.actionDelete_Pattern") == Risk.DESTRUCTIVE
    runtime_ui = tmp_path / "runtime-ui.json"
    atomic_write_json(
        runtime_ui,
        {
            "capabilities": [
                {
                    "id": "ui.runtime.delete",
                    "title": "삭제",
                    "domain": "pattern",
                    "route": "ui_automation",
                    "risk": "mutating",
                    "selector": {
                        "title": "삭제",
                        "automation_id": "actionDelete_Pattern",
                        "control_type": "Button",
                    },
                }
            ]
        },
    )
    registry = CapabilityRegistry(
        runtime_path=tmp_path / "runtime.json",
        runtime_ui_path=runtime_ui,
        verification_root=tmp_path,
    )
    assert registry.get("ui.runtime.delete").risk == Risk.DESTRUCTIVE
