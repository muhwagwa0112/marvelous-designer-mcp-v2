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

CONDITIONAL_EXPORTS = {
    "api.export_api.ExportAnimationVideo": "animation_and_xvid_codec",
    "api.export_api.ExportAnimationVideoW": "animation_and_xvid_codec",
    "api.export_api.ExportCustomViewSnapshot": "custom_view_configuration",
    "api.export_api.ExportCustomViewSnapshotW": "custom_view_configuration",
    "api.export_api.ExportSnapshot3D": "interactive_snapshot_configuration",
    "api.export_api.ExportSnapshot3DW": "interactive_snapshot_configuration",
    "api.export_api.ExportTopStitchStyle": "topstitch_style",
    "api.export_api.ExportTurntableVideo": "xvid_codec",
    "api.export_api.ExportTurntableVideoW": "xvid_codec",
    "api.export_api.ExportZCMR": "custom_view_configuration",
    "api.export_api.GenerateZcmrFrom3DWindow": "custom_view_configuration",
}


def main() -> None:
    project = PROJECT.resolve(strict=True)
    pid = int(select_instance()["pid"])
    engine = Engine()
    store = CapabilityVerificationStore()
    run_id = str(uuid.uuid4())
    artifact_dir = REPO_ROOT / "artifacts" / f"exports-{run_id}"
    artifact_dir.mkdir(parents=True, exist_ok=False)
    results: dict[str, dict[str, Any]] = {}
    transaction_id = None

    def call(function: str, args: list[Any], timeout: float = 180) -> dict[str, Any]:
        result = engine.api_invoke(
            "export_api",
            function,
            args,
            pid=pid,
            timeout=timeout,
            checkpoint=False,
        )
        if result.get("status") != "ok":
            raise RuntimeError(f"{function}: {json.dumps(result, ensure_ascii=False, default=str)}")
        results[f"api.export_api.{function}"] = result
        return result

    try:
        begin = engine.transaction_begin(pid=pid)
        if begin.get("status") != "ok":
            raise RuntimeError(begin)
        transaction_id = begin["result"]["id"]
        import_option = {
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
            "import_api",
            "ImportZprjW",
            [str(project), import_option],
            pid=pid,
            timeout=180,
        )
        if imported.get("status") != "ok":
            raise RuntimeError(imported)

        export_option = {
            "$type": "ImportExportOption",
            "fields": {
                "bExportGarment": True,
                "bExportAvatar": False,
                "bSingleObject": True,
                "bThin": True,
            },
        }
        usd_option = {"$type": "ExportUSDOption", "fields": {}}
        cases = [
            ("ExportAVT", [str(artifact_dir / "avatar.avt")], 120),
            ("ExportAVTW", [str(artifact_dir / "avatar-w.avt")], 120),
            ("ExportAlembic", [str(artifact_dir / "garment.abc"), export_option], 180),
            ("ExportAlembicW", [str(artifact_dir / "garment-w.abc"), export_option], 180),
            ("ExportFBX", [str(artifact_dir / "garment.fbx"), export_option], 180),
            ("ExportFBXW", [str(artifact_dir / "garment-w.fbx"), export_option], 180),
            ("ExportOBJ", [str(artifact_dir / "garment.obj"), export_option], 180),
            ("ExportPose", [str(artifact_dir / "pose.pos")], 120),
            ("ExportPoseW", [str(artifact_dir / "pose-w.pos")], 120),
            ("ExportSnapshot2D", [str(artifact_dir / "snapshot2d.png"), 0], 120),
            ("ExportThumbnail3DW", [str(artifact_dir / "thumbnail-w.png")], 120),
            ("ExportTurntableImages", [str(artifact_dir / "turntable.png"), 2, 256, 256, 0], 180),
            (
                "ExportTurntableImagesW",
                [str(artifact_dir / "turntable-w.png"), 2, 256, 256, 0],
                180,
            ),
            ("ExportUSD", [str(artifact_dir / "garment.usd"), export_option, usd_option], 180),
            ("ExportUSDW", [str(artifact_dir / "garment-w.usd"), export_option, usd_option], 180),
            ("ExportZPac", [str(artifact_dir / "garment.zpac")], 120),
            ("ExportZPacW", [str(artifact_dir / "garment-w.zpac")], 120),
            ("ExportZPrj", [str(artifact_dir / "project.zprj"), False], 120),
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
        raise RuntimeError("Marvelous Designer is not responsive after export matrix")
    files = [
        {"path": str(path), "size": path.stat().st_size, "sha256": sha256_file(path)}
        for path in sorted(artifact_dir.rglob("*"))
        if path.is_file() and path.stat().st_size > 0
    ]
    if len(files) < 15:
        raise RuntimeError(f"Expected at least 15 non-empty export artifacts, found {len(files)}")
    receipt = EVIDENCE_DIR / f"export-matrix-{run_id}.json"
    atomic_write_json(
        receipt,
        {
            "verified_at": datetime.now(UTC).isoformat(),
            "project": str(project),
            "artifact_dir": str(artifact_dir),
            "files": files,
            "results": results,
        },
    )
    for capability_id, result in results.items():
        store.mark_result(capability_id, result, evidence=str(receipt))
    for capability_id, precondition in CONDITIONAL_EXPORTS.items():
        store.mark(
            capability_id,
            status="conditional_export_precondition",
            evidence=str(receipt),
            details={"precondition": precondition},
        )
    print(
        json.dumps(
            {
                "status": "ok",
                "receipt": str(receipt),
                "sha256": sha256_file(receipt),
                "artifact_dir": str(artifact_dir),
                "verified": len(results),
                "conditional": len(CONDITIONAL_EXPORTS),
                "file_count": len(files),
                "coverage": Engine().registry.coverage(),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
