from __future__ import annotations

from marvd_mcp.atomic import read_json
from marvd_mcp.config import OFFICIAL_MANIFEST_PATH, UI_CATALOG_PATH
from marvd_mcp.manifest import CapabilityRegistry, infer_domain, infer_risk
from marvd_mcp.models import Risk


def test_official_manifest_has_full_documented_surface():
    manifest = read_json(OFFICIAL_MANIFEST_PATH)
    assert manifest["unique_functions"] == 509
    assert manifest["overload_signatures"] == 587
    assert manifest["option_type_count"] == 11
    assert set(manifest["modules"]) == {
        "export_api",
        "import_api",
        "pattern_api",
        "fabric_api",
        "utility_api",
        "rest_api",
    }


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
    assert coverage["by_route"]["python_api"] == 509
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
