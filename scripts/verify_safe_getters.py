from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime

from marvd_mcp.atomic import atomic_write_json, read_json
from marvd_mcp.config import EVIDENCE_DIR, RUNTIME_MANIFEST_PATH
from marvd_mcp.engine import Engine
from marvd_mcp.manifest import infer_risk
from marvd_mcp.models import Risk
from marvd_mcp.process import select_instance, window_responsive
from marvd_mcp.verification import CapabilityVerificationStore, empty_call_signature


def candidates() -> list[dict]:
    runtime = read_json(RUNTIME_MANIFEST_PATH, {}) or {}
    rows = []
    for module, details in runtime.get("modules", {}).items():
        for function in details.get("functions", []):
            name = str(function.get("name", ""))
            cap_id = f"api.{module}.{name}"
            if infer_risk(name, module) != Risk.READ_ONLY:
                continue
            signatures = list(function.get("signatures", []))
            if not any(empty_call_signature(signature, name) for signature in signatures):
                continue
            rows.append(
                {
                    "capability_id": cap_id,
                    "module": module,
                    "function": name,
                    "signatures": signatures,
                }
            )
    return sorted(rows, key=lambda item: item["capability_id"])


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Dry-run or execute zero-argument, read-only runtime API verification"
    )
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--pid", type=int)
    args = parser.parse_args()

    rows = candidates()
    if not args.execute:
        print(json.dumps({"count": len(rows), "candidates": rows}, indent=2))
        return

    instance = select_instance(args.pid)
    pid = int(instance["pid"])
    engine = Engine()
    store = CapabilityVerificationStore()
    existing = store.load()
    selected = [
        row
        for row in rows
        if existing.get(row["capability_id"], {}).get("status") != "live_verified"
        and not str(existing.get(row["capability_id"], {}).get("status", "")).startswith(
            "conditional_"
        )
    ][: max(1, args.limit)]
    results = []
    for row in selected:
        if not window_responsive(pid):
            results.append(
                {
                    **row,
                    "status": "stopped",
                    "error": "Marvelous Designer became unresponsive before dispatch",
                }
            )
            break
        result = engine.api_invoke(
            row["module"],
            row["function"],
            [],
            pid=pid,
            timeout=15,
            checkpoint=False,
        )
        results.append({**row, "result": result})
        store.mark_result(row["capability_id"], result)
        if result.get("status") == "unknown_outcome":
            results[-1]["stopped"] = (
                "unknown outcome may indicate a modal; manual reconciliation required"
            )
            break

    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    receipt = EVIDENCE_DIR / f"safe-getters-{timestamp}.json"
    atomic_write_json(
        receipt,
        {
            "verified_at": datetime.now(UTC).isoformat(),
            "pid": pid,
            "candidate_count": len(rows),
            "selected_count": len(selected),
            "results": results,
        },
    )
    print(
        json.dumps(
            {
                "receipt": str(receipt),
                "attempted": len(results),
                "ok": sum(item.get("result", {}).get("status") == "ok" for item in results),
                "failed": sum(item.get("result", {}).get("status") != "ok" for item in results),
                "coverage": Engine().registry.coverage(),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
