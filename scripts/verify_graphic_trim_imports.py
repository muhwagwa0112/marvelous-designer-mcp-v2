from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path

from marvd_mcp.atomic import atomic_write_json, sha256_file
from marvd_mcp.config import EVIDENCE_DIR
from marvd_mcp.engine import Engine
from marvd_mcp.process import select_instance, window_responsive
from marvd_mcp.verification import CapabilityVerificationStore

PROJECT = Path(r"D:\MarvD\artifacts\fixture-5f0d8f3c-ab6d-4e4d-95ac-28e7a50a23c0\fixture.zprj")
IMAGE = Path(r"D:\MarvD\artifacts\fixture-5f0d8f3c-ab6d-4e4d-95ac-28e7a50a23c0\scene.png")
TRIM = Path(r"D:\MarvD\artifacts\exports-b66afefc-8ea6-4272-b4ee-c6def22dd59a\garment.obj")


def main() -> None:
    for path in (PROJECT, IMAGE, TRIM):
        path.resolve(strict=True)
    pid = int(select_instance()["pid"])
    engine = Engine()
    store = CapabilityVerificationStore()
    results = {}
    transaction_id = None

    def call(function: str, args: list):
        result = engine.api_invoke(
            "import_api", function, args, pid=pid, timeout=120, checkpoint=False
        )
        if result.get("status") != "ok":
            raise RuntimeError(f"{function}: {json.dumps(result, default=str)}")
        results[f"api.import_api.{function}"] = result
        store.mark_result(f"api.import_api.{function}", result)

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
            "import_api", "ImportZprjW", [str(PROJECT), option], pid=pid, timeout=180
        )
        if loaded.get("status") != "ok":
            raise RuntimeError(loaded)
        selected = engine.api_invoke(
            "pattern_api", "SelectPatternViaIndex", [0, True], pid=pid, timeout=30
        )
        if selected.get("status") != "ok":
            raise RuntimeError(selected)
        call("ImportAsGraphic", [str(IMAGE)])
        call("ImportAsGraphicW", [str(IMAGE)])
        call("ImportGraphicStyleFromImage", [str(IMAGE)])
        call("ImportTrim", [str(TRIM), False])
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
        raise RuntimeError("Marvelous Designer is not responsive after graphic/trim imports")
    receipt = EVIDENCE_DIR / f"graphic-trim-imports-{uuid.uuid4()}.json"
    atomic_write_json(
        receipt,
        {"verified_at": datetime.now(UTC).isoformat(), "results": results},
    )
    for capability_id, result in results.items():
        store.mark_result(capability_id, result, evidence=str(receipt))
    print(
        json.dumps(
            {
                "status": "ok",
                "receipt": str(receipt),
                "sha256": sha256_file(receipt),
                "verified": sorted(results),
                "coverage": Engine().registry.coverage(),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
