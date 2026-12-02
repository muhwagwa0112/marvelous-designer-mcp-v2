from __future__ import annotations

import argparse
import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from PIL import Image, ImageStat

from marvd_mcp.atomic import atomic_write_json, sha256_file
from marvd_mcp.bootstrap import create_windows_runtime
from marvd_mcp.config import EVIDENCE_DIR, REPO_ROOT
from marvd_mcp.engine import Engine
from marvd_mcp.process import select_instance, window_responsive
from marvd_mcp.verification import CapabilityVerificationStore


def require_ok(label: str, result: dict[str, Any]) -> dict[str, Any]:
    if result.get("status") != "ok":
        raise RuntimeError(f"{label} failed: {json.dumps(result, ensure_ascii=False, default=str)}")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Live save/reopen proof for an exported MD project"
    )
    parser.add_argument("project", type=Path)
    args = parser.parse_args()
    project = args.project.resolve(strict=True)

    instance = select_instance()
    pid = int(instance["pid"])
    if not window_responsive(pid):
        raise RuntimeError("Marvelous Designer is not responsive")
    engine = Engine(create_windows_runtime())
    try:
        exercise_reopen(engine, pid, project)
    finally:
        engine.close()


def exercise_reopen(engine: Engine, pid: int, project: Path) -> None:
    store = CapabilityVerificationStore()
    baseline = require_ok(
        "baseline pattern count",
        engine.api_invoke("pattern_api", "GetPatternCount", [], pid=pid, timeout=30),
    )
    if baseline.get("result") != 0:
        raise RuntimeError("Reopen smoke requires an empty disposable project")

    run_id = str(uuid.uuid4())
    artifact_dir = REPO_ROOT / "artifacts" / f"reopen-{run_id}"
    artifact_dir.mkdir(parents=True, exist_ok=False)
    results: dict[str, dict[str, Any]] = {}
    transaction_id = None
    try:
        begin = require_ok("transaction begin", engine.transaction_begin(pid=pid))
        transaction_id = begin["result"]["id"]
        results["transaction_begin"] = begin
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
        results["import_project"] = require_ok(
            "ImportZprjW",
            engine.api_invoke(
                "import_api",
                "ImportZprjW",
                [str(project), option],
                pid=pid,
                timeout=180,
            ),
        )
        results["pattern_count"] = require_ok(
            "pattern count",
            engine.api_invoke("pattern_api", "GetPatternCount", [], pid=pid, timeout=30),
        )
        results["avatar_count"] = require_ok(
            "avatar count",
            engine.api_invoke("export_api", "GetAvatarCount", [], pid=pid, timeout=30),
        )
        if int(results["pattern_count"]["result"]) < 1:
            raise RuntimeError("Reopened project has no pattern pieces")
        if int(results["avatar_count"]["result"]) < 1:
            raise RuntimeError("Reopened project has no avatar")

        thumbnail = artifact_dir / "reopened.png"
        results["thumbnail"] = require_ok(
            "reopened thumbnail",
            engine.api_invoke(
                "export_api",
                "ExportThumbnail3D",
                [str(thumbnail)],
                pid=pid,
                timeout=120,
            ),
        )
        if not thumbnail.is_file() or thumbnail.stat().st_size == 0:
            raise RuntimeError("Reopened thumbnail is missing")
        with Image.open(thumbnail) as image:
            stats = ImageStat.Stat(image.convert("RGB"))
            if sum(stats.var) <= 0:
                raise RuntimeError("Reopened thumbnail has no pixel variance")
            results["thumbnail_evidence"] = {
                "status": "ok",
                "path": str(thumbnail),
                "sha256": sha256_file(thumbnail),
                "size": image.size,
                "variance": stats.var,
            }
    finally:
        if transaction_id:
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
            results["transaction_commit"] = engine.transaction_commit(transaction_id)

    require_ok("cleanup", results["cleanup"])
    final_count = require_ok(
        "final count",
        engine.api_invoke("pattern_api", "GetPatternCount", [], pid=pid, timeout=30),
    )
    results["final_pattern_count"] = final_count
    if final_count.get("result") != 0 or not window_responsive(pid):
        raise RuntimeError("Reopen smoke did not restore a responsive empty project")

    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    receipt = EVIDENCE_DIR / f"live-reopen-smoke-{run_id}.json"
    atomic_write_json(
        receipt,
        {
            "verified_at": datetime.now(UTC).isoformat(),
            "project": str(project),
            "project_sha256": sha256_file(project),
            "artifact_dir": str(artifact_dir),
            "results": results,
        },
    )
    for capability_id, result in {
        "api.import_api.ImportZprjW": results["import_project"],
        "api.pattern_api.GetPatternCount": results["final_pattern_count"],
        "api.export_api.GetAvatarCount": results["avatar_count"],
        "api.export_api.ExportThumbnail3D": results["thumbnail"],
        "api.utility_api.NewProject": results["cleanup"],
    }.items():
        store.mark_result(capability_id, result, evidence=str(receipt))
    print(
        json.dumps(
            {
                "status": "ok",
                "receipt": str(receipt),
                "sha256": sha256_file(receipt),
                "artifact_dir": str(artifact_dir),
                "coverage": engine.registry.coverage(),
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
