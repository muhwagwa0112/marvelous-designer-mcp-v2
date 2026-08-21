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


def main() -> None:
    project = PROJECT.resolve(strict=True)
    pid = int(select_instance()["pid"])
    engine = Engine()
    store = CapabilityVerificationStore()
    results = {}
    transaction_id = None

    def call(module: str, function: str, args: list, timeout: float = 60) -> dict:
        result = engine.api_invoke(
            module,
            function,
            args,
            pid=pid,
            timeout=timeout,
            checkpoint=False,
        )
        if result.get("status") != "ok":
            raise RuntimeError(f"{module}.{function}: {json.dumps(result, default=str)}")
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
        call("import_api", "ImportZprjW", [str(project), option], 180)

        color_before = call("fabric_api", "GetFabricPBRMaterialBaseColor", [0, 0])
        color = list(color_before["result"])
        color_set = call("fabric_api", "SetFabricPBRMaterialBaseColor", [0, 0, *color])
        color_after = call("fabric_api", "GetFabricPBRMaterialBaseColor", [0, 0])
        if any(
            abs(float(before) - float(after)) > 1e-5
            for before, after in zip(color, color_after["result"], strict=True)
        ):
            raise RuntimeError("PBR color did not roundtrip")
        results["api.fabric_api.SetFabricPBRMaterialBaseColor"] = color_set

        for suffix in ("Intensity", "Roughness"):
            getter = f"GetReflection{suffix}"
            setter = f"SetReflection{suffix}"
            before = call("fabric_api", getter, [0, 0])
            set_result = call("fabric_api", setter, [0, 0, float(before["result"]) * 100.0])
            after = call("fabric_api", getter, [0, 0])
            if abs(float(before["result"]) - float(after["result"])) > 1e-5:
                raise RuntimeError(f"{setter} did not roundtrip percentage units")
            results[f"api.fabric_api.{setter}"] = set_result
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
        raise RuntimeError("Marvelous Designer is not responsive")
    receipt = EVIDENCE_DIR / f"special-roundtrips-{uuid.uuid4()}.json"
    atomic_write_json(
        receipt,
        {
            "verified_at": datetime.now(UTC).isoformat(),
            "project": str(project),
            "results": results,
        },
    )
    for capability_id, result in results.items():
        store.mark_result(
            capability_id,
            result,
            evidence=str(receipt),
            details={"roundtrip": "same_value_with_api_unit_conversion"},
        )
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
