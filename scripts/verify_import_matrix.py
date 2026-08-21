from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from marvd_mcp.atomic import atomic_write_json, sha256_file
from marvd_mcp.config import EVIDENCE_DIR
from marvd_mcp.engine import Engine
from marvd_mcp.process import select_instance, window_responsive
from marvd_mcp.verification import CapabilityVerificationStore

SOURCE_DIR = Path(r"D:\MarvD\artifacts\exports-b66afefc-8ea6-4272-b4ee-c6def22dd59a")
PROJECT = Path(r"D:\MarvD\artifacts\fixture-5f0d8f3c-ab6d-4e4d-95ac-28e7a50a23c0\fixture.zprj")

CONDITIONAL_IMPORTS = {
    "api.import_api.ImportAvatarMeasurement": "avatar_measurement_file",
    "api.import_api.ImportMeasurement": "measurement_file",
    "api.import_api.ImportSMP": "smp_measurement_file",
    "api.import_api.ImportSMPW": "smp_measurement_file",
}


def main() -> None:
    source_dir = SOURCE_DIR.resolve(strict=True)
    project = PROJECT.resolve(strict=True)
    pid = int(select_instance()["pid"])
    engine = Engine()
    store = CapabilityVerificationStore()
    results: dict[str, dict[str, Any]] = {}
    transaction_id = None

    def call(function: str, args: list[Any], timeout: float = 180) -> dict[str, Any]:
        result = engine.api_invoke(
            "import_api",
            function,
            args,
            pid=pid,
            timeout=timeout,
            checkpoint=False,
        )
        if result.get("status") != "ok":
            raise RuntimeError(f"{function}: {json.dumps(result, ensure_ascii=False, default=str)}")
        results[f"api.import_api.{function}"] = result
        return result

    try:
        begin = engine.transaction_begin(pid=pid)
        if begin.get("status") != "ok":
            raise RuntimeError(begin)
        transaction_id = begin["result"]["id"]
        zprj_option = {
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
        call("ImportZprj", [str(project), zprj_option])
        common_option = {"$type": "ImportExportOption", "fields": {}}
        alembic_option = {"$type": "ImportAlembicOption", "fields": {}}
        cases = [
            ("ImportPose", [str(source_dir / "pose.pos")], 120),
            ("ImportPoseW", [str(source_dir / "pose-w.pos")], 120),
            ("ImportAlembic", [str(source_dir / "garment.abc"), alembic_option], 180),
            ("ImportFBX", [str(source_dir / "garment.fbx"), common_option], 180),
            ("ImportFBXW", [str(source_dir / "garment-w.fbx"), common_option], 180),
            ("ImportOBJ", [str(source_dir / "garment.obj"), common_option], 180),
            ("ImportOBJW", [str(source_dir / "garment.obj"), common_option], 180),
            ("ImportFile", [str(source_dir / "garment.zpac"), common_option], 120),
            ("ImportFileW", [str(source_dir / "garment-w.zpac"), common_option], 120),
        ]
        for function, call_args, timeout in cases:
            call(function, call_args, timeout)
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
        raise RuntimeError("Marvelous Designer is not responsive after import matrix")
    receipt = EVIDENCE_DIR / f"import-matrix-{uuid.uuid4()}.json"
    atomic_write_json(
        receipt,
        {
            "verified_at": datetime.now(UTC).isoformat(),
            "source_dir": str(source_dir),
            "results": results,
        },
    )
    for capability_id, result in results.items():
        store.mark_result(capability_id, result, evidence=str(receipt))
    for capability_id, precondition in CONDITIONAL_IMPORTS.items():
        store.mark(
            capability_id,
            status="conditional_import_fixture",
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
                "conditional": len(CONDITIONAL_IMPORTS),
                "coverage": Engine().registry.coverage(),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
