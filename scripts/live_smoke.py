from __future__ import annotations

import json
from datetime import UTC, datetime

from marvd_mcp.atomic import atomic_write_json, read_json, sha256_file
from marvd_mcp.bootstrap import create_windows_runtime
from marvd_mcp.config import EVIDENCE_DIR, RUNTIME_UI_CATALOG_PATH, VERIFICATION_PATH
from marvd_mcp.process import select_instance, window_responsive
from marvd_mcp.server import create_server
from marvd_mcp.verification import CapabilityVerificationStore


def require_ok(label: str, result: dict) -> dict:
    if result.get("status") != "ok":
        raise RuntimeError(f"{label} failed: {json.dumps(result, ensure_ascii=False, default=str)}")
    return result


def main() -> None:
    instance = select_instance()
    pid = int(instance["pid"])
    if not window_responsive(pid):
        raise RuntimeError("Marvelous Designer window is not responsive before the live smoke")

    server = create_server(create_windows_runtime())
    try:
        _exercise(server.marvd_exports, instance, pid)
    finally:
        server.close()


def _exercise(exports, instance, pid):
    engine = exports.engine
    results: dict[str, dict] = {}
    transaction_id = None
    created_index = None
    try:
        results["ping"] = require_ok("ping", engine.workflow("ping", pid=pid, timeout=30))
        results["runtime_manifest"] = require_ok(
            "runtime_manifest",
            engine.workflow("runtime_manifest", pid=pid, timeout=120),
        )
        results["scene_info"] = require_ok(
            "scene_info", engine.workflow("scene_info", pid=pid, timeout=30)
        )
        results["list_patterns"] = require_ok(
            "list_patterns", engine.workflow("list_patterns", pid=pid, timeout=30)
        )
        results["list_fabrics"] = require_ok(
            "list_fabrics", engine.workflow("list_fabrics", pid=pid, timeout=30)
        )
        baseline = require_ok(
            "baseline count",
            engine.api_invoke("pattern_api", "GetPatternCount", [], pid=pid, timeout=30),
        )
        results["baseline_count"] = baseline
        if baseline.get("result") != 0:
            raise RuntimeError(
                "Live mutation smoke requires the current disposable project to have zero patterns"
            )

        begin = require_ok("transaction begin", engine.transaction_begin(pid=pid))
        results["transaction_begin"] = begin
        transaction_id = begin["result"]["id"]

        points = [
            [0.0, 0.0, 0],
            [0.0, 100.0, 0],
            [100.0, 100.0, 0],
            [100.0, 0.0, 0],
        ]
        created = require_ok(
            "create pattern",
            engine.api_invoke(
                "pattern_api",
                "CreatePatternWithPoints",
                [points],
                pid=pid,
                timeout=30,
            ),
        )
        results["create_pattern"] = created
        created_index = int(created["result"])
        after_create = require_ok(
            "count after create",
            engine.api_invoke("pattern_api", "GetPatternCount", [], pid=pid, timeout=30),
        )
        results["count_after_create"] = after_create
        if after_create.get("result") != 1:
            raise RuntimeError(
                f"Expected one pattern after create, got {after_create.get('result')}"
            )

        delete_plan = engine.api_invoke(
            "pattern_api", "DeletePatternPiece", [created_index], pid=pid, timeout=30
        )
        results["delete_plan"] = delete_plan
        if delete_plan.get("status") != "input_required" or not delete_plan.get(
            "confirmation_token"
        ):
            raise RuntimeError("Destructive delete did not require a confirmation token")
        deleted = require_ok(
            "delete pattern",
            engine.api_invoke(
                "pattern_api",
                "DeletePatternPiece",
                [created_index],
                pid=pid,
                timeout=30,
                confirmation_token=delete_plan["confirmation_token"],
            ),
        )
        results["delete_pattern"] = deleted
        created_index = None
        after_delete = require_ok(
            "count after delete",
            engine.api_invoke("pattern_api", "GetPatternCount", [], pid=pid, timeout=30),
        )
        results["count_after_delete"] = after_delete
        if after_delete.get("result") != 0:
            raise RuntimeError(
                f"Expected zero patterns after delete, got {after_delete.get('result')}"
            )

        results["transaction_commit"] = require_ok(
            "transaction commit", engine.transaction_commit(transaction_id)
        )
        transaction_id = None

        ui_catalog = exports.md_ui_catalog(pid=pid, persist=True, include_menus=True)
        if not ui_catalog.get("persisted") or not ui_catalog.get("controls"):
            raise RuntimeError("Runtime UI catalog was not persisted")
        results["ui_catalog"] = {
            "status": "ok",
            "request_id": None,
            "control_count": len(ui_catalog["controls"]),
            "capability_count": len(ui_catalog["capabilities"]),
        }
        results["ui_snapshot"] = require_ok(
            "ui snapshot",
            engine.ui_invoke("ui.snapshot", "snapshot", pid=pid),
        )
        if not RUNTIME_UI_CATALOG_PATH.is_file():
            raise RuntimeError("Runtime UI catalog file is missing")
        if not window_responsive(pid):
            raise RuntimeError("Marvelous Designer window is not responsive after the live smoke")
    finally:
        if created_index is not None:
            plan = engine.api_invoke(
                "pattern_api", "DeletePatternPiece", [created_index], pid=pid, timeout=30
            )
            if plan.get("confirmation_token"):
                engine.api_invoke(
                    "pattern_api",
                    "DeletePatternPiece",
                    [created_index],
                    pid=pid,
                    timeout=30,
                    confirmation_token=plan["confirmation_token"],
                )
        if transaction_id:
            engine.transaction_commit(transaction_id)

    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    receipt_path = EVIDENCE_DIR / f"live-core-smoke-{timestamp}.json"
    receipt = {
        "verified_at": datetime.now(UTC).isoformat(),
        "pid": pid,
        "md_instance": instance,
        "window_responsive_after": True,
        "results": results,
    }
    atomic_write_json(receipt_path, receipt)

    store = CapabilityVerificationStore()
    mapping = {
        "workflow.ping": results["ping"],
        "workflow.runtime_manifest": results["runtime_manifest"],
        "workflow.scene_info": results["scene_info"],
        "workflow.list_patterns": results["list_patterns"],
        "workflow.list_fabrics": results["list_fabrics"],
        "api.pattern_api.GetPatternCount": results["count_after_delete"],
        "api.pattern_api.CreatePatternWithPoints": results["create_pattern"],
        "api.pattern_api.DeletePatternPiece": results["delete_pattern"],
        "ui.catalog": results["ui_catalog"],
        "ui.snapshot": results["ui_snapshot"],
    }
    for capability_id, result in mapping.items():
        store.mark_result(capability_id, result, evidence=str(receipt_path))

    verification = read_json(VERIFICATION_PATH, {}) or {}
    verification.update(
        {
            "live_dispatcher_verified": True,
            "live_dispatcher_verified_at": datetime.now(UTC).isoformat(),
            "live_core_suite_verified": True,
            "live_core_suite_receipt": str(receipt_path),
            "live_core_suite_sha256": sha256_file(receipt_path),
        }
    )
    atomic_write_json(VERIFICATION_PATH, verification)
    print(
        json.dumps(
            {
                "status": "ok",
                "receipt": str(receipt_path),
                "sha256": sha256_file(receipt_path),
                "coverage": engine.registry.coverage(),
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
