from __future__ import annotations

import argparse
import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from marvd_mcp.atomic import atomic_write_json, read_json, sha256_file
from marvd_mcp.config import EVIDENCE_DIR, RUNTIME_MANIFEST_PATH
from marvd_mcp.engine import Engine
from marvd_mcp.models import Risk
from marvd_mcp.process import select_instance, window_responsive
from marvd_mcp.verification import CapabilityVerificationStore, signature_parameters

DEFAULT_PROJECT = Path(
    r"D:\MarvD\artifacts\fixture-5f0d8f3c-ab6d-4e4d-95ac-28e7a50a23c0\fixture.zprj"
)
FABRIC_SOURCE = Path(
    r"C:\Program Files\Marvelous Designer Personal\Preset\Fold3D\folding fabric.zfab"
)
IMAGE_SOURCE = Path(r"D:\MarvD\artifacts\fixture-5f0d8f3c-ab6d-4e4d-95ac-28e7a50a23c0\scene.png")


def require_ok(label: str, result: dict[str, Any]) -> dict[str, Any]:
    if result.get("status") != "ok":
        raise RuntimeError(f"{label} failed: {json.dumps(result, ensure_ascii=False, default=str)}")
    return result


def argument_for(
    module: str,
    function: str,
    type_name: str,
    position: int,
    *,
    pattern_name: str,
    fabric_name: str,
    project: Path,
) -> Any:
    if type_name == "int":
        return 0
    if type_name == "float":
        return 0.0
    if type_name == "bool":
        return False
    if type_name == "str":
        if "MetaData" in function:
            return str(FABRIC_SOURCE if module == "fabric_api" else project)
        if function in {"IsReadableImageFormat", "IsReadableImageFormatW"}:
            return str(IMAGE_SOURCE)
        if module == "fabric_api":
            return fabric_name
        if module == "pattern_api":
            return pattern_name
        return ""
    if type_name.startswith("List["):
        return []
    if type_name.startswith("Dict["):
        return {}
    if type_name.startswith("Marvelous::"):
        return {"$type": type_name.split("::", 1)[1], "fields": {}}
    raise ValueError(f"No safe fixture value for {type_name} at {module}.{function}[{position}]")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Verify read-only pattern/fabric APIs on a fixture"
    )
    parser.add_argument("--project", type=Path, default=DEFAULT_PROJECT)
    parser.add_argument("--pid", type=int)
    parser.add_argument("--limit", type=int, default=200)
    args = parser.parse_args()
    project = args.project.resolve(strict=True)
    for path in (FABRIC_SOURCE, IMAGE_SOURCE):
        if not path.is_file():
            raise FileNotFoundError(path)
    instance = select_instance(args.pid)
    pid = int(instance["pid"])
    engine = Engine()
    store = CapabilityVerificationStore()
    transaction_id = None
    results = []
    try:
        begin = require_ok("transaction begin", engine.transaction_begin(pid=pid))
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
        require_ok(
            "fixture import",
            engine.api_invoke(
                "import_api", "ImportZprjW", [str(project), option], pid=pid, timeout=180
            ),
        )
        pattern_name_result = require_ok(
            "pattern name",
            engine.api_invoke("pattern_api", "GetPatternPieceName", [0], pid=pid, timeout=30),
        )
        fabric_name_result = require_ok(
            "fabric name",
            engine.api_invoke("fabric_api", "GetFabricName", [0], pid=pid, timeout=30),
        )
        pattern_name = str(pattern_name_result["result"])
        fabric_name = str(fabric_name_result["result"])
        runtime = read_json(RUNTIME_MANIFEST_PATH, {}) or {}
        existing = store.load()
        candidates = []
        for module in ("fabric_api", "pattern_api", "utility_api"):
            for function in runtime.get("modules", {}).get(module, {}).get("functions", []):
                name = str(function["name"])
                cap_id = f"api.{module}.{name}"
                capability = engine.registry.get(cap_id)
                if capability.risk != Risk.READ_ONLY or capability.support.value != "implemented":
                    continue
                status = str(existing.get(cap_id, {}).get("status", ""))
                if status == "live_verified" or status.startswith("conditional_"):
                    continue
                signatures = list(function.get("signatures", []))
                parsed = next(
                    (
                        signature_parameters(signature, name)
                        for signature in signatures
                        if signature_parameters(signature, name) is not None
                    ),
                    None,
                )
                if parsed is None:
                    continue
                candidates.append((module, name, cap_id, parsed, signatures))

        for module, name, cap_id, parameters, signatures in candidates[: max(1, args.limit)]:
            try:
                call_args = [
                    argument_for(
                        module,
                        name,
                        type_name,
                        index,
                        pattern_name=pattern_name,
                        fabric_name=fabric_name,
                        project=project,
                    )
                    for index, (_, type_name) in enumerate(parameters)
                ]
            except ValueError as error:
                store.mark(
                    cap_id,
                    status="conditional_fixture_arguments",
                    details={"precondition": "typed_fixture_arguments", "error": str(error)},
                )
                results.append(
                    {"capability_id": cap_id, "status": "conditional", "error": str(error)}
                )
                continue
            result = engine.api_invoke(
                module,
                name,
                call_args,
                pid=pid,
                timeout=15,
                checkpoint=False,
            )
            results.append(
                {
                    "capability_id": cap_id,
                    "args": call_args,
                    "signatures": signatures,
                    "result": result,
                }
            )
            if result.get("status") == "ok":
                store.mark_result(cap_id, result)
            elif result.get("status") == "unknown_outcome":
                break
            else:
                store.mark(
                    cap_id,
                    status="conditional_fixture_state",
                    request_id=result.get("request_id"),
                    details={
                        "precondition": "fixture_object_or_style",
                        "error": result.get("error"),
                        "args": call_args,
                    },
                )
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
        raise RuntimeError("Marvelous Designer is not responsive after fixture getter verification")
    receipt = EVIDENCE_DIR / f"fixture-getters-{uuid.uuid4()}.json"
    atomic_write_json(
        receipt,
        {
            "verified_at": datetime.now(UTC).isoformat(),
            "project": str(project),
            "results": results,
        },
    )
    print(
        json.dumps(
            {
                "receipt": str(receipt),
                "sha256": sha256_file(receipt),
                "attempted": len(results),
                "ok": sum(item.get("result", {}).get("status") == "ok" for item in results),
                "conditional": sum(item.get("status") == "conditional" for item in results)
                + sum(
                    item.get("result", {}).get("status") not in {None, "ok", "unknown_outcome"}
                    for item in results
                ),
                "unknown_outcome": sum(
                    item.get("result", {}).get("status") == "unknown_outcome" for item in results
                ),
                "coverage": Engine().registry.coverage(),
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
