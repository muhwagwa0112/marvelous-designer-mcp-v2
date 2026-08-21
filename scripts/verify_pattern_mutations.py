from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from marvd_mcp.atomic import atomic_write_json, sha256_file
from marvd_mcp.config import EVIDENCE_DIR, REPO_ROOT
from marvd_mcp.engine import Engine
from marvd_mcp.process import select_instance, window_responsive
from marvd_mcp.verification import CapabilityVerificationStore

PROJECT = Path(r"D:\MarvD\artifacts\fixture-5f0d8f3c-ab6d-4e4d-95ac-28e7a50a23c0\fixture.zprj")

PRECONDITION_GROUPS = {
    "graphic_style": {"AddGraphicStyleToPattern"},
    "seamline_or_topstitch_style": {
        "AddSeamlinePairGroup",
        "AddSeamlineTopstitch",
        "AddSegmentTopstitch",
        "ImportTopStitchStyle",
        "SetPatternAssignedTopstitchStyle",
    },
    "specific_line_or_point_topology": {
        "ConvertToBaseLine",
        "ConvertToInternalLine",
        "DeleteLine",
        "DeletePoint",
        "DistribueInternalLinesbetweenSegments",
        "MovePatternPoint",
        "OffsetAsInternalLine",
        "RemovePin",
        "SetPatternPieceElastic",
        "SetPatternPieceElasticSegmentLength",
        "SetPatternPieceElasticStrength",
        "SetPatternPieceElasticStrengthRatio",
        "SetPatternPieceElasticTotalLength",
        "SetPatternPieceSametapingWidth",
        "SetPatternPieceSeamtaping",
        "SetPatternPieceShirring",
        "SetPatternPieceShirringExtend",
        "SetPatternPieceShirringHeight",
        "SetPatternPieceShirringInterval",
    },
    "arrangement_points": {
        "SetArrangement",
        "SetArrangementOrientation",
        "SetArrangementPosition",
        "SetArrangementShapeStyle",
        "SetArrangementShapeStyleW",
    },
    "supported_mesh_type_name": {"SetMeshType", "SetMeshTypeW"},
    "grading_or_shrinkage_configuration": {
        "SetHeightShrinkagePercentage",
        "SetWidthShrinkagePercentage",
    },
    "valid_unfold_segment": {
        "UnfoldPatternPiece",
        "UnfoldPatternPieceWithPatternName",
    },
}


def main() -> None:
    project = PROJECT.resolve(strict=True)
    pid = int(select_instance()["pid"])
    engine = Engine()
    store = CapabilityVerificationStore()
    run_id = str(uuid.uuid4())
    artifact_dir = REPO_ROOT / "artifacts" / f"pattern-{run_id}"
    artifact_dir.mkdir(parents=True, exist_ok=False)
    results: dict[str, dict[str, Any]] = {}
    transaction_id = None
    existing = store.load()

    def call(function: str, args: list[Any], timeout: float = 60):
        capability_id = f"api.pattern_api.{function}"
        if existing.get(capability_id, {}).get("status") == "live_verified":
            return {"status": "skipped", "capability_id": capability_id}
        result = engine.api_invoke(
            "pattern_api",
            function,
            args,
            pid=pid,
            timeout=timeout,
            checkpoint=False,
        )
        if result.get("status") == "input_required":
            result = engine.api_invoke(
                "pattern_api",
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
        imported = engine.api_invoke(
            "import_api", "ImportZprjW", [str(project), option], pid=pid, timeout=180
        )
        if imported.get("status") != "ok":
            raise RuntimeError(imported)
        name_result = engine.api_invoke(
            "pattern_api", "GetPatternPieceName", [0], pid=pid, timeout=30
        )
        position_result = engine.api_invoke(
            "pattern_api", "GetPatternPiecePos", [0], pid=pid, timeout=30
        )
        distance_result = engine.api_invoke(
            "pattern_api", "GetParticleDistanceOfPattern", [0], pid=pid, timeout=30
        )
        thickness_result = engine.api_invoke(
            "pattern_api", "GetAddlThicknessCollisionValue", [0], pid=pid, timeout=30
        )
        pattern_name = str(name_result["result"])
        position = list(position_result["result"])
        particle_distance = float(distance_result["result"])
        thickness = float(thickness_result["result"])

        call("SelectPatternViaIndex", [0, True])
        call("SelectPatternViaName", [pattern_name, True])
        call("SetAddlThicknessCollision", [0, thickness])
        call("SetPatternFreeze", [0, False])
        call("SetPatternHide3D", [0, False])
        call("SetPatternLock", [0, False])
        call("SetPatternStrengthen", [0, False])
        call("SetPatternPieceMove", [0, float(position[0]), float(position[1])])
        call("SetPatternPiecePos", [0, float(position[0]), float(position[1])])
        call("SetParticleDistanceOfPatterns", [particle_distance])
        call("FitPatternUVToUDIM", [0, 1001, 1.0])
        call("FlipPatternPiece", [0, True, False])
        call("FlipPatternPiece", [0, True, False])

        call("CopyPatternPieceMove", [0, 50.0, 0.0])
        call("CopyPatternPiecePos", [0, 100.0, 0.0])
        call("InstancePatternPiece", [0])
        call("InstancePatternPieceWithPatternName", [pattern_name])
        call("LayerClonePatternPieceMove", [0, 150.0, 0.0, False])
        call("LayerClonePatternPiecePos", [0, 200.0, 0.0, False])
        call("SymmetryPatternPiece", [0, False])
        call("SymmetryPatternPieceWithPatternName", [pattern_name, False])

        internal_points = [(20.0, 20.0, 0), (40.0, 20.0, 0), (40.0, 40.0, 0)]
        call("CreateBaseShapeWithPoints", [0, internal_points, True])
        call("CreateInternalShapeWithPoints", [0, internal_points, True])
        call("RemoveAllPins", [])

        pattern_json = artifact_dir / "patterns.json"
        call("ExportPatternJSON", [str(pattern_json)])
        if not pattern_json.is_file() or pattern_json.stat().st_size == 0:
            raise RuntimeError("Pattern JSON export missing")
        call("ImportPatternJSON", [str(pattern_json)])
        call("ExportObjectBrowserMaterialsList", [])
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
        raise RuntimeError("Marvelous Designer is not responsive after pattern mutations")
    receipt = EVIDENCE_DIR / f"pattern-mutations-{run_id}.json"
    atomic_write_json(
        receipt,
        {
            "verified_at": datetime.now(UTC).isoformat(),
            "artifact_dir": str(artifact_dir),
            "results": results,
        },
    )
    for capability_id, result in results.items():
        store.mark_result(capability_id, result, evidence=str(receipt))
    for precondition, functions in PRECONDITION_GROUPS.items():
        for function in functions:
            capability_id = f"api.pattern_api.{function}"
            if store.load().get(capability_id, {}).get("status") == "live_verified":
                continue
            store.mark(
                capability_id,
                status="conditional_pattern_topology",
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
                "conditional": sum(len(items) for items in PRECONDITION_GROUPS.values()),
                "coverage": Engine().registry.coverage(),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
