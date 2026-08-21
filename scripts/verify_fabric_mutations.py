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
ZFAB = Path(r"C:\Program Files\Marvelous Designer Personal\Preset\Fold3D\folding fabric.zfab")
SBSAR = Path(r"C:\Program Files\Marvelous Designer Personal\Preset\Render\Fur\Fur_Material.sbsar")
IMAGE = Path(r"D:\MarvD\artifacts\fixture-5f0d8f3c-ab6d-4e4d-95ac-28e7a50a23c0\scene.png")


def main() -> None:
    for path in (PROJECT, ZFAB, SBSAR, IMAGE):
        path.resolve(strict=True)
    pid = int(select_instance()["pid"])
    engine = Engine()
    store = CapabilityVerificationStore()
    run_id = str(uuid.uuid4())
    artifact_dir = REPO_ROOT / "artifacts" / f"fabric-{run_id}"
    artifact_dir.mkdir(parents=True, exist_ok=False)
    results: dict[str, dict[str, Any]] = {}
    conditional: dict[str, str] = {}
    transaction_id = None
    existing = store.load()

    def call(
        function: str,
        args: list[Any],
        timeout: float = 120,
        confirm: bool = False,
        force: bool = False,
    ):
        capability_id = f"api.fabric_api.{function}"
        if not force and existing.get(capability_id, {}).get("status") == "live_verified":
            return {"status": "skipped", "capability_id": capability_id}
        result = engine.api_invoke(
            "fabric_api",
            function,
            args,
            pid=pid,
            timeout=timeout,
            checkpoint=False,
        )
        if result.get("status") == "input_required" and confirm:
            result = engine.api_invoke(
                "fabric_api",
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
            "import_api", "ImportZprjW", [str(PROJECT), option], pid=pid, timeout=180
        )
        if imported.get("status") != "ok":
            raise RuntimeError(imported)

        added = call("AddFabricW", [str(ZFAB)], force=True)
        added_index = int(added["result"])
        call("ReplaceFabric", [added_index, str(ZFAB)])
        call("AssignFabricToPattern", [added_index, 0, 2])

        call("ExportFabric", [str(artifact_dir / "fabric.zfab"), 0])
        call("ExportFabricW", [str(artifact_dir / "fabric-w.zfab"), 0])
        call("ExportZFab", [str(artifact_dir / "selected.zfab"), 0])
        call("ExportZFabW", [str(artifact_dir / "selected-w.zfab"), 0])
        call(
            "CreateZfabFromTextures",
            [
                str(artifact_dir / "textures.zfab"),
                str(IMAGE),
                str(IMAGE),
                str(IMAGE),
                str(IMAGE),
                str(IMAGE),
                str(IMAGE),
            ],
        )
        call(
            "CombineZfab",
            [str(artifact_dir / "combined.zfab"), str(ZFAB), str(ZFAB)],
        )

        map_setters = (
            "SetBaseTextureMapImageGivenFilePath",
            "SetBaseTextureMapImageGivenFilePathW",
            "SetDisplacementMapImageGivenFilePath",
            "SetDisplacementMapImageGivenFilePathW",
            "SetMetalnessMapImageGivenFilePath",
            "SetMetalnessMapImageGivenFilePathW",
            "SetNormalMapImageGivenFilePath",
            "SetNormalMapImageGivenFilePathW",
            "SetOpacityMapImageGivenFilePath",
            "SetOpacityMapImageGivenFilePathW",
            "SetRoughnessMapImageGivenFilePath",
            "SetRoughnessMapImageGivenFilePathW",
        )
        for function in map_setters:
            call(function, [str(IMAGE), 0])
        call("SetCustomImage", [0, str(IMAGE)])
        call("SetCustomImageW", [0, str(IMAGE)])
        call("SetPBRMaterialDisplacementMap", [0, str(IMAGE)])
        call("AddTextureToPatterns", [str(IMAGE), 0, 0, 0, 0, 0])

        displacement = engine.api_invoke(
            "fabric_api",
            "GetPBRMaterialDisplacementMapValue",
            [0],
            pid=pid,
            timeout=30,
            checkpoint=False,
        )
        if displacement.get("status") == "ok" and isinstance(displacement.get("result"), list):
            values = list(displacement["result"])
            call("SetPBRMaterialDisplacementMapValue", [0, *values])

        mapping = engine.api_invoke(
            "fabric_api",
            "GetFabricTextureMappingType",
            [0],
            pid=pid,
            timeout=30,
            checkpoint=False,
        )
        if mapping.get("status") == "ok":
            call("SetTextureMapping", [0, int(mapping["result"])])

        call("ImportSubstanceFile", [0, str(SBSAR)], 180, force=True)
        call("ImportSubstanceFileW", [0, str(SBSAR)], 180)
        call("ImportSubstanceFileAsFaceType", [0, str(SBSAR), "Front"], 180)
        call("ImportSubstanceFileAsFaceTypeW", [0, str(SBSAR), "Front"], 180)
        call("SetSubstancePreset", [0, 0, 0])
        call("SetSubstanceResolution", [0, 0, 0])
        transform = {"$type": "TransformOptions", "fields": {}}
        call("TransformAOPOnFabric", [0, 0, 0, 0, transform, 0])

        for function in (
            "AutoGenerateFabricDisplacementMap",
            "AutoGenerateFabricNormalMap",
            "AutoGenerateFabricOpacityMap",
            "AutoGenerateFabricRoughnessMap",
        ):
            call(function, [0, 0], 180)
        for function in (
            "DeleteFabricDisplacementMap",
            "DeleteFabricNormalMap",
            "DeleteFabricOpacityMap",
            "DeleteFabricRoughnessMap",
        ):
            call(function, [0, 0], confirm=True)
        call("DeleteFabric", [added_index], confirm=True)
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
        raise RuntimeError("Marvelous Designer is not responsive after fabric mutations")
    files = [
        {"path": str(path), "size": path.stat().st_size, "sha256": sha256_file(path)}
        for path in sorted(artifact_dir.rglob("*"))
        if path.is_file() and path.stat().st_size > 0
    ]
    receipt = EVIDENCE_DIR / f"fabric-mutations-{run_id}.json"
    atomic_write_json(
        receipt,
        {
            "verified_at": datetime.now(UTC).isoformat(),
            "artifact_dir": str(artifact_dir),
            "files": files,
            "results": results,
            "conditional": conditional,
        },
    )
    for capability_id, result in results.items():
        store.mark_result(capability_id, result, evidence=str(receipt))
    print(
        json.dumps(
            {
                "status": "ok",
                "receipt": str(receipt),
                "sha256": sha256_file(receipt),
                "verified": len(results),
                "file_count": len(files),
                "coverage": Engine().registry.coverage(),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
