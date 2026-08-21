from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from marvd_mcp.atomic import atomic_write_json, read_json, sha256_file
from marvd_mcp.config import EVIDENCE_DIR, REPO_ROOT, RUNTIME_MANIFEST_PATH
from marvd_mcp.engine import Engine
from marvd_mcp.process import select_instance, window_responsive
from marvd_mcp.verification import CapabilityVerificationStore

PROJECT = Path(r"D:\MarvD\artifacts\fixture-5f0d8f3c-ab6d-4e4d-95ac-28e7a50a23c0\fixture.zprj")

PRECONDITION_RULES = (
    (("ABPNetworkAuth",), "authenticated_abp_network_service"),
    (("RegisterWidget", "DeleteWidgets", "ResetWidgetRegistry"), "in_process_qwidget"),
    (("RegisterPythonScript",), "explicit_plugin_registry_write"),
    (("DisplayMessageBox",), "interactive_message_dialog"),
    (("Progress",), "active_interactive_progress_session"),
    (("Animation", "ClothCache"), "loaded_animation_or_cloth_cache"),
    (("CustomView",), "configured_custom_view"),
    (("ColorSwatch",), "color_swatch_library_context"),
    (("Graphic",), "graphic_style_and_pattern_context"),
    (("Button", "Trim", "TopStitch", "Zipper"), "loaded_style_index"),
    (("UserCustomLibrary", "Library"), "user_library_filesystem_context"),
    (("BlockType", "LineToCategory", "StyleToCategory"), "modular_style_category"),
    (("PinsForFabricValidation",), "fabric_validation_context"),
    (("AutoHang",), "auto_hang_source_and_target_paths"),
    (("BakeUVTexture",), "uv_bake_output_configuration"),
    (("MetaData",), "metadata_key_and_target"),
    (("GenerateZippersFromObj",), "zipper_obj_source"),
    (("Open",), "existing_style_or_asset_index"),
    (("AvatarMeshTexture", "AvatarOpacityMap", "AvatarTexureMap"), "avatar_texture_file"),
    (("APF",), "apf_fixture"),
    (("EnvironmentDisplayProperties",), "environment_display_options"),
    (("GarmentDisplayProperties",), "garment_display_options"),
    (("Format3DBackground",), "background_format_options"),
    (("BaseTextureMapImageDesaturation",), "fabric_texture_context"),
    (("RepositionGraphicByAnchor",), "graphic_anchor_points"),
    (("SaveCLOFileThumbnail",), "clo_file_thumbnail_output_contract"),
    (("CurrentlyThemeInCLO",), "registered_python_clotheme_return_type"),
    (("StyleSheetCodeForWidget", "UpdateCloStyleForPlugIn"), "in_process_clo_widget"),
)


def classify_precondition(function: str) -> str | None:
    for fragments, precondition in PRECONDITION_RULES:
        if any(fragment in function for fragment in fragments):
            return precondition
    return None


def main() -> None:
    project = PROJECT.resolve(strict=True)
    pid = int(select_instance()["pid"])
    engine = Engine()
    store = CapabilityVerificationStore()
    run_id = str(uuid.uuid4())
    artifact_dir = REPO_ROOT / "artifacts" / f"utility-{run_id}"
    artifact_dir.mkdir(parents=True, exist_ok=False)
    results: dict[str, dict[str, Any]] = {}
    transaction_id = None
    existing = store.load()

    def call(function: str, args: list[Any], timeout: float = 120):
        capability_id = f"api.utility_api.{function}"
        if existing.get(capability_id, {}).get("status") == "live_verified":
            return {"status": "skipped", "capability_id": capability_id}
        result = engine.api_invoke(
            "utility_api",
            function,
            args,
            pid=pid,
            timeout=timeout,
            checkpoint=False,
        )
        if result.get("status") == "input_required":
            result = engine.api_invoke(
                "utility_api",
                function,
                args,
                pid=pid,
                timeout=timeout,
                checkpoint=False,
                confirmation_token=result["confirmation_token"],
            )
        if result.get("status") != "ok":
            raise RuntimeError(f"{function}: {json.dumps(result, ensure_ascii=False, default=str)}")
        results[capability_id] = result
        store.mark_result(capability_id, result)
        return result

    try:
        begin = engine.transaction_begin(pid=pid)
        if begin.get("status") != "ok":
            raise RuntimeError(begin)
        transaction_id = begin["result"]["id"]
        option = {
            "$type": "ImportZPRJOption",
            "fields": {
                "bAppend": False,
                "bLoadGarment": True,
                "bLoadAvatar": True,
                "bLoadSceneAndProps": True,
                "bLoadRenderProperties": True,
                "bLoadCustomView": True,
            },
        }
        loaded = engine.api_invoke(
            "import_api", "ImportZprjW", [str(project), option], pid=pid, timeout=180
        )
        if loaded.get("status") != "ok":
            raise RuntimeError(loaded)
        avatar_names = engine.api_invoke(
            "export_api", "GetAvatarNameListW", [], pid=pid, timeout=30
        )
        avatar_name = str(avatar_names.get("result", [""])[0])

        call("AlignAvatarsAndGarmentToCenter", [])
        call("CheckZPRJForUnsavedChanges", [])
        call("FitAllUV", [0, 0, False, 1.0])
        call("ReDrape3DArrangement", [{"$type": "ImportExportOption", "fields": {}}])
        call("Refresh3DWindow", [])
        call("ResetClothArrangement", [])
        call("ResetUVTo2DArrangement", [])
        call("Set3DWindowTitle", ["fixture.zprj"])
        call("Set3DWindowTitleW", ["fixture.zprj"])
        call("SetAvatarActivation", [avatar_name, True])
        call("SetAvatarSmooth", [0, 0])
        call("SetCamViewPoint", [0])
        call("SetCropBackground", [False])
        call("SetQualityRender", [False])
        call("SetSchematicBrightness", [0])
        call("SetSchematicClothColor", [128, 128, 128])
        call("SetSchematicClothRenderType", [False])
        call("SetSchematicInternalLineWidth", [1])
        call("SetSchematicSeamLineWidth", [1])
        call("SetSchematicSilhouetteLineWidth", [1])
        call("SetSchematicTopstitchLineScalePercent", [100])
        call("SetShowHideAvatar", [True])
        call("SetShowHideColorOptions", [0, True])
        call("SetShowSchematicInternalLine", [True])
        call("SetShowSchematicSeamLine", [True])
        call("SetShowSchematicSilhouetteLine", [True])
        call("SetShowSchematicTopstitchLine", [True])

        call("SetSimulationAirDamping", [0.0])
        call("SetSimulationCGFinishCondition", [0])
        call("SetSimulationCGIterationCount", [10])
        call("SetSimulationCGResidual", [0.001])
        call("SetSimulationGravity", [-980.0])
        call("SetSimulationGroundCollision", [True])
        call("SetSimulationGroundHeight", [0.0])
        call("SetSimulationLayerBasedCollisionDetection", [False])
        call("SetSimulationNonlinearSimulation", [True])
        call("SetSimulationNumberOfCPUInUse", [1])
        call("SetSimulationNumberOfSimulation", [1])
        call("SetSimulationQuality", [0, 0])
        call("SetSimulationSelfCollisionAvoidanceStiffness", [1.0])
        call("SetSimulationSelfCollisionIterationCount", [1])
        call("SetSimulationTimeStep", [0.033])

        call("SetViewControlDefaults", [0.0, 0.0, 0.0])
        call("SetWindPosition", [0.0, 0.0, 0.0])
        call("SetWindRotation", [0.0, 0.0, 0.0])
        call("SetZoomView", [])
        call("UVPacking", [False, False, False, 1.0, 3, [0]])
        call("UpdatePropertyWindow", [])
        call("ValidateCLOFile", [str(project)])
        call("ValidateCLOFileW", [str(project)])
        call("stringToMD5", ["MarvD MCP v2"])
        call("toUtf8", ["마블러스 디자이너"])
        call("DeleteAvatar", [[0]])
    finally:
        cleanup = engine.api_invoke("utility_api", "NewProject", [], pid=pid, timeout=60)
        if cleanup.get("status") == "input_required":
            cleanup = engine.api_invoke(
                "utility_api",
                "NewProject",
                [],
                pid=pid,
                timeout=60,
                confirmation_token=cleanup["confirmation_token"],
            )
        if transaction_id:
            engine.transaction_commit(transaction_id)

    if not window_responsive(pid):
        raise RuntimeError("Marvelous Designer is not responsive after utility matrix")
    runtime = read_json(RUNTIME_MANIFEST_PATH, {}) or {}
    verification = store.load()
    conditional = {}
    unclassified = []
    for function in runtime.get("modules", {}).get("utility_api", {}).get("functions", []):
        name = str(function["name"])
        capability_id = f"api.utility_api.{name}"
        status = str(verification.get(capability_id, {}).get("status", ""))
        if status == "live_verified" or status.startswith("conditional_"):
            continue
        precondition = classify_precondition(name)
        if precondition is None:
            unclassified.append(capability_id)
            continue
        conditional[capability_id] = precondition
    if unclassified:
        raise RuntimeError(f"Utility precondition rules did not classify: {unclassified}")

    receipt = EVIDENCE_DIR / f"utility-matrix-{run_id}.json"
    atomic_write_json(
        receipt,
        {
            "verified_at": datetime.now(UTC).isoformat(),
            "project": str(project),
            "artifact_dir": str(artifact_dir),
            "results": results,
            "conditional": conditional,
        },
    )
    for capability_id, result in results.items():
        store.mark_result(capability_id, result, evidence=str(receipt))
    for capability_id, precondition in conditional.items():
        store.mark(
            capability_id,
            status="conditional_utility_precondition",
            evidence=str(receipt),
            details={"precondition": precondition},
        )
    print(
        json.dumps(
            {
                "status": "ok",
                "receipt": str(receipt),
                "sha256": sha256_file(receipt),
                "verified": len(results),
                "conditional": len(conditional),
                "coverage": Engine().registry.coverage(),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
