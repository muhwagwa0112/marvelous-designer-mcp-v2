from __future__ import annotations

import argparse
import json
import math
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from marvd_mcp.atomic import atomic_write_json, read_json, sha256_file
from marvd_mcp.config import EVIDENCE_DIR, RUNTIME_MANIFEST_PATH
from marvd_mcp.engine import Engine
from marvd_mcp.process import select_instance, window_responsive
from marvd_mcp.verification import CapabilityVerificationStore, signature_parameters

DEFAULT_PROJECT = Path(
    r"D:\MarvD\artifacts\fixture-5f0d8f3c-ab6d-4e4d-95ac-28e7a50a23c0\fixture.zprj"
)


def require_ok(label: str, result: dict[str, Any]) -> dict[str, Any]:
    if result.get("status") != "ok":
        raise RuntimeError(f"{label} failed: {json.dumps(result, ensure_ascii=False, default=str)}")
    return result


def safe_context_value(
    module: str,
    function: str,
    type_name: str,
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
        if module == "utility_api" and "MetaData" in function:
            return str(project)
        return fabric_name if module == "fabric_api" else pattern_name
    if type_name.startswith("List["):
        return []
    if type_name.startswith("Dict["):
        return {}
    raise ValueError(f"No context fixture for {type_name}")


def coerce_value(value: Any, type_name: str) -> Any:
    if isinstance(value, dict) and "$type" in value:
        raise ValueError(f"Cannot reconstruct serialized in-process object {value['$type']}")
    if type_name == "bool":
        if not isinstance(value, bool):
            raise ValueError("Getter did not return bool")
        return value
    if type_name == "int":
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError("Getter did not return int")
        return value
    if type_name == "float":
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            raise ValueError("Getter did not return float")
        return float(value)
    if type_name == "str":
        if not isinstance(value, str):
            raise ValueError("Getter did not return str")
        return value
    if type_name.startswith("List["):
        if not isinstance(value, list):
            raise ValueError("Getter did not return list")
        return value
    if type_name.startswith("Dict["):
        if not isinstance(value, dict):
            raise ValueError("Getter did not return dict")
        return value
    raise ValueError(f"No roundtrip codec for {type_name}")


def equivalent(before: Any, after: Any) -> bool:
    if isinstance(before, float) and isinstance(after, (int, float)):
        return math.isclose(before, float(after), rel_tol=1e-6, abs_tol=1e-6)
    return before == after


def find_roundtrip_shape(
    getter_signatures: list[str],
    getter_name: str,
    setter_signatures: list[str],
    setter_name: str,
) -> tuple[list[tuple[str, str]], list[tuple[str, str]], int] | None:
    for getter_signature in getter_signatures:
        getter_params = signature_parameters(getter_signature, getter_name)
        if getter_params is None:
            continue
        getter_types = [item[1] for item in getter_params]
        for setter_signature in setter_signatures:
            setter_params = signature_parameters(setter_signature, setter_name)
            if setter_params is None or len(setter_params) != len(getter_params) + 1:
                continue
            setter_types = [item[1] for item in setter_params]
            for insertion in range(len(setter_types)):
                if setter_types[:insertion] + setter_types[insertion + 1 :] == getter_types:
                    return getter_params, setter_params, insertion
    return None


def main() -> None:
    parser = argparse.ArgumentParser(description="Verify setters by writing their current value")
    parser.add_argument("--project", type=Path, default=DEFAULT_PROJECT)
    parser.add_argument("--pid", type=int)
    parser.add_argument("--limit", type=int, default=100)
    args = parser.parse_args()
    project = args.project.resolve(strict=True)
    pid = int(select_instance(args.pid)["pid"])
    engine = Engine()
    store = CapabilityVerificationStore()
    runtime = read_json(RUNTIME_MANIFEST_PATH, {}) or {}
    results = []
    transaction_id = None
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
        pattern_name = str(
            require_ok(
                "pattern name",
                engine.api_invoke("pattern_api", "GetPatternPieceName", [0], pid=pid, timeout=30),
            )["result"]
        )
        fabric_name = str(
            require_ok(
                "fabric name",
                engine.api_invoke("fabric_api", "GetFabricName", [0], pid=pid, timeout=30),
            )["result"]
        )
        existing = store.load()
        pairs = []
        for module in ("fabric_api", "pattern_api", "utility_api"):
            functions = {
                item["name"]: item
                for item in runtime.get("modules", {}).get(module, {}).get("functions", [])
            }
            for setter_name, setter in functions.items():
                cap_id = f"api.{module}.{setter_name}"
                if not setter_name.startswith("Set"):
                    continue
                if existing.get(cap_id, {}).get("status") == "live_verified":
                    continue
                suffix = setter_name[3:]
                getter_name = next(
                    (name for name in (f"Get{suffix}", f"Is{suffix}") if name in functions),
                    None,
                )
                if not getter_name:
                    continue
                shape = find_roundtrip_shape(
                    list(functions[getter_name].get("signatures", [])),
                    getter_name,
                    list(setter.get("signatures", [])),
                    setter_name,
                )
                if shape:
                    pairs.append((module, setter_name, getter_name, cap_id, shape))

        for module, setter_name, getter_name, cap_id, shape in pairs[: max(1, args.limit)]:
            getter_params, setter_params, insertion = shape
            try:
                getter_args = [
                    safe_context_value(
                        module,
                        getter_name,
                        type_name,
                        pattern_name,
                        fabric_name,
                        project,
                    )
                    for _, type_name in getter_params
                ]
                before_result = engine.api_invoke(
                    module,
                    getter_name,
                    getter_args,
                    pid=pid,
                    timeout=30,
                    checkpoint=False,
                )
                if before_result.get("status") != "ok":
                    raise RuntimeError(before_result.get("error") or before_result.get("status"))
                current_value = coerce_value(
                    before_result.get("result"), setter_params[insertion][1]
                )
                setter_args = list(getter_args)
                setter_args.insert(insertion, current_value)
            except (ValueError, RuntimeError) as error:
                store.mark(
                    cap_id,
                    status="conditional_roundtrip_fixture",
                    details={
                        "precondition": "roundtrip_value_codec_or_fixture_object",
                        "error": str(error),
                    },
                )
                results.append(
                    {"capability_id": cap_id, "status": "conditional", "error": str(error)}
                )
                continue

            setter_result = engine.api_invoke(
                module,
                setter_name,
                setter_args,
                pid=pid,
                timeout=30,
            )
            after_result = (
                engine.api_invoke(
                    module,
                    getter_name,
                    getter_args,
                    pid=pid,
                    timeout=30,
                    checkpoint=False,
                )
                if setter_result.get("status") == "ok"
                else None
            )
            row = {
                "capability_id": cap_id,
                "getter": getter_name,
                "getter_args": getter_args,
                "setter_args": setter_args,
                "before": before_result,
                "setter": setter_result,
                "after": after_result,
            }
            results.append(row)
            if setter_result.get("status") == "unknown_outcome":
                break
            if (
                setter_result.get("status") == "ok"
                and after_result
                and after_result.get("status") == "ok"
                and equivalent(before_result.get("result"), after_result.get("result"))
            ):
                store.mark_result(cap_id, setter_result)
            else:
                store.mark(
                    cap_id,
                    status="conditional_roundtrip_fixture",
                    request_id=setter_result.get("request_id"),
                    details={
                        "precondition": "roundtrip_setter_context",
                        "setter_error": setter_result.get("error"),
                        "after_error": after_result.get("error") if after_result else None,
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
        raise RuntimeError("Marvelous Designer is not responsive after setter roundtrips")
    receipt = EVIDENCE_DIR / f"setter-roundtrips-{uuid.uuid4()}.json"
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
                "verified": sum(
                    item.get("setter", {}).get("status") == "ok"
                    and item.get("after", {}).get("status") == "ok"
                    and equivalent(
                        item.get("before", {}).get("result"),
                        item.get("after", {}).get("result"),
                    )
                    for item in results
                ),
                "conditional": sum(item.get("status") == "conditional" for item in results),
                "unknown_outcome": sum(
                    item.get("setter", {}).get("status") == "unknown_outcome" for item in results
                ),
                "coverage": Engine().registry.coverage(),
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
