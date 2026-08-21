from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from PIL import Image, ImageStat

from marvd_mcp.atomic import atomic_write_json, sha256_file
from marvd_mcp.config import EVIDENCE_DIR, REPO_ROOT
from marvd_mcp.engine import Engine
from marvd_mcp.process import select_instance, window_responsive
from marvd_mcp.verification import CapabilityVerificationStore

AVATAR = Path(
    r"C:\Program Files\Marvelous Designer Personal\Preset\Avatar\Converting\Female"
    r"\Genesis9_Female.avt"
)
GARMENT = Path(r"C:\Program Files\Marvelous Designer Personal\Preset\Skinsuit\SkinSuit.zpac")
FABRIC = Path(r"C:\Program Files\Marvelous Designer Personal\Preset\Fold3D\folding fabric.zfab")


def require_ok(label: str, result: dict[str, Any]) -> dict[str, Any]:
    if result.get("status") != "ok":
        raise RuntimeError(f"{label} failed: {json.dumps(result, ensure_ascii=False, default=str)}")
    return result


def main() -> None:
    for path in (AVATAR, GARMENT, FABRIC):
        if not path.is_file():
            raise FileNotFoundError(path)
    instance = select_instance()
    pid = int(instance["pid"])
    if not window_responsive(pid):
        raise RuntimeError("Marvelous Designer is not responsive")

    engine = Engine()
    store = CapabilityVerificationStore()
    run_id = str(uuid.uuid4())
    artifact_dir = REPO_ROOT / "artifacts" / f"fixture-{run_id}"
    artifact_dir.mkdir(parents=True, exist_ok=False)
    results: dict[str, dict[str, Any]] = {}
    transaction_id = None

    def api(
        module: str,
        function: str,
        args: list[Any],
        *,
        timeout: float = 120,
        confirm: bool = False,
    ) -> dict[str, Any]:
        result = engine.api_invoke(
            module,
            function,
            args,
            pid=pid,
            timeout=timeout,
        )
        if result.get("status") == "input_required" and confirm:
            result = engine.api_invoke(
                module,
                function,
                args,
                pid=pid,
                timeout=timeout,
                confirmation_token=result["confirmation_token"],
            )
        return require_ok(f"{module}.{function}", result)

    baseline = api("pattern_api", "GetPatternCount", [])
    if baseline.get("result") != 0:
        raise RuntimeError(
            "Fixture smoke requires the current disposable project to have zero patterns"
        )

    try:
        begin = require_ok("transaction begin", engine.transaction_begin(pid=pid))
        results["transaction_begin"] = begin
        transaction_id = begin["result"]["id"]
        option = {"$type": "ImportExportOption", "fields": {}}

        results["import_avatar"] = api(
            "import_api", "ImportAvatar", [str(AVATAR), option], timeout=120
        )
        results["avatar_count"] = api("export_api", "GetAvatarCount", [])
        if int(results["avatar_count"]["result"]) < 1:
            raise RuntimeError("Avatar import did not increase avatar count")

        results["import_garment"] = api(
            "import_api", "ImportZpac", [str(GARMENT), option], timeout=120
        )
        results["pattern_count"] = api("pattern_api", "GetPatternCount", [])
        if int(results["pattern_count"]["result"]) < 1:
            raise RuntimeError("Garment import did not create pattern pieces")

        results["add_fabric"] = api("fabric_api", "AddFabric", [str(FABRIC)])
        results["fabric_count"] = api("fabric_api", "GetFabricCount", [])
        if int(results["fabric_count"]["result"]) < 1:
            raise RuntimeError("Fabric import did not create a fabric")

        results["patterns"] = require_ok(
            "list patterns", engine.workflow("list_patterns", pid=pid, timeout=30)
        )
        results["fabrics"] = require_ok(
            "list fabrics", engine.workflow("list_fabrics", pid=pid, timeout=30)
        )
        results["simulate"] = api("utility_api", "Simulate", [1], timeout=120)

        thumbnail = artifact_dir / "scene.png"
        results["thumbnail"] = api("export_api", "ExportThumbnail3D", [str(thumbnail)], timeout=120)
        if not thumbnail.is_file() or thumbnail.stat().st_size == 0:
            raise RuntimeError("3D thumbnail was not created")
        with Image.open(thumbnail) as image:
            stats = ImageStat.Stat(image.convert("RGB"))
            if sum(stats.var) <= 0:
                raise RuntimeError("3D thumbnail has no pixel variance")
            results["thumbnail_evidence"] = {
                "status": "ok",
                "path": str(thumbnail),
                "sha256": sha256_file(thumbnail),
                "size": image.size,
                "variance": stats.var,
            }

        project = artifact_dir / "fixture.zprj"
        results["export_project"] = api(
            "export_api", "ExportZPrjW", [str(project), False], timeout=120
        )
        if not project.is_file() or project.stat().st_size == 0:
            raise RuntimeError("Fixture project export was not created")

        obj = artifact_dir / "fixture.obj"
        export_option = {
            "$type": "ImportExportOption",
            "fields": {
                "bExportGarment": True,
                "bExportAvatar": False,
                "bSingleObject": True,
                "bThin": True,
            },
        }
        results["export_obj"] = api(
            "export_api", "ExportOBJW", [str(obj), export_option], timeout=180
        )
        if not obj.is_file() or obj.stat().st_size == 0:
            raise RuntimeError("OBJ export was not created")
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
        results["cleanup"] = cleanup
        if transaction_id:
            results["transaction_commit"] = engine.transaction_commit(transaction_id)

    require_ok("cleanup", results["cleanup"])
    final_count = api("pattern_api", "GetPatternCount", [])
    results["final_pattern_count"] = final_count
    if final_count.get("result") != 0:
        raise RuntimeError("Fixture cleanup did not restore an empty project")
    if not window_responsive(pid):
        raise RuntimeError("Marvelous Designer is not responsive after fixture smoke")

    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    receipt = EVIDENCE_DIR / f"live-fixture-smoke-{run_id}.json"
    atomic_write_json(
        receipt,
        {
            "verified_at": datetime.now(UTC).isoformat(),
            "pid": pid,
            "assets": {
                "avatar": str(AVATAR),
                "garment": str(GARMENT),
                "fabric": str(FABRIC),
            },
            "artifact_dir": str(artifact_dir),
            "results": results,
        },
    )
    mapping = {
        "api.import_api.ImportAvatar": results["import_avatar"],
        "api.export_api.GetAvatarCount": results["avatar_count"],
        "api.import_api.ImportZpac": results["import_garment"],
        "api.pattern_api.GetPatternCount": results["final_pattern_count"],
        "api.fabric_api.AddFabric": results["add_fabric"],
        "api.fabric_api.GetFabricCount": results["fabric_count"],
        "workflow.list_patterns": results["patterns"],
        "workflow.list_fabrics": results["fabrics"],
        "api.utility_api.Simulate": results["simulate"],
        "api.export_api.ExportThumbnail3D": results["thumbnail"],
        "api.export_api.ExportZPrjW": results["export_project"],
        "api.export_api.ExportOBJW": results["export_obj"],
        "api.utility_api.NewProject": results["cleanup"],
    }
    for capability_id, result in mapping.items():
        store.mark_result(capability_id, result, evidence=str(receipt))
    print(
        json.dumps(
            {
                "status": "ok",
                "receipt": str(receipt),
                "sha256": sha256_file(receipt),
                "artifact_dir": str(artifact_dir),
                "coverage": Engine().registry.coverage(),
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
