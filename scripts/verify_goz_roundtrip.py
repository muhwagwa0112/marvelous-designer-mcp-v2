from __future__ import annotations

import argparse
import json
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psutil

from marvd_mcp.atomic import atomic_write_json, sha256_file
from marvd_mcp.config import EVIDENCE_DIR
from marvd_mcp.engine import Engine
from marvd_mcp.process import select_instance, window_responsive


def require_ok(label: str, result: dict[str, Any]) -> dict[str, Any]:
    if result.get("status") != "ok":
        raise RuntimeError(f"{label} failed: {json.dumps(result, ensure_ascii=False, default=str)}")
    return result


def zbrush_processes() -> list[dict[str, Any]]:
    processes: list[dict[str, Any]] = []
    for process in psutil.process_iter(["pid", "name", "exe", "create_time"]):
        try:
            if str(process.info.get("name", "")).lower() != "zbrush.exe":
                continue
            processes.append(dict(process.info))
        except (psutil.AccessDenied, psutil.NoSuchProcess):
            continue
    return processes


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Load a disposable fixture and verify the guarded MD-to-ZBrush GoZ handoff"
    )
    parser.add_argument("project", type=Path)
    parser.add_argument("--wait-seconds", type=float, default=60.0)
    parser.add_argument(
        "--dependency-ready",
        action="store_true",
        help="retry after the user has activated or selected the ZBrush license in Maxon App",
    )
    args = parser.parse_args()
    project = args.project.resolve(strict=True)

    instance = select_instance()
    pid = int(instance["pid"])
    if not window_responsive(pid):
        raise RuntimeError("Marvelous Designer is not responsive")

    engine = Engine()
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
    results: dict[str, Any] = {}
    results["import_project"] = require_ok(
        "fixture import",
        engine.api_invoke(
            "import_api", "ImportZprjW", [str(project), option], pid=pid, timeout=180
        ),
    )
    results["pattern_count"] = require_ok(
        "pattern count",
        engine.api_invoke("pattern_api", "GetPatternCount", [], pid=pid, timeout=30),
    )
    if int(results["pattern_count"]["result"]) < 1:
        raise RuntimeError("GoZ fixture has no garment pattern")

    results["zbrush_before"] = zbrush_processes()
    ui_arguments = {"dependency_ready": True} if args.dependency_ready else {}
    planned = engine.ui_invoke("ui.goz", "click", arguments=ui_arguments, pid=pid)
    if planned.get("status") != "input_required" or not planned.get("confirmation_token"):
        if planned.get("status") == "input_required":
            raise RuntimeError(
                "GoZ dependency requires user input; complete the reported action and rerun "
                f"with --dependency-ready: {planned}"
            )
        raise RuntimeError(f"GoZ did not require confirmation: {planned}")
    results["confirmation"] = planned
    results["export_to_zbrush"] = require_ok(
        "GoZ export",
        engine.ui_invoke(
            "ui.goz",
            "click",
            arguments=ui_arguments,
            pid=pid,
            confirmation_token=planned["confirmation_token"],
        ),
    )

    deadline = time.monotonic() + args.wait_seconds
    observed = zbrush_processes()
    while not observed and time.monotonic() < deadline:
        time.sleep(0.5)
        observed = zbrush_processes()
    if not observed:
        raise RuntimeError("GoZ QAction executed, but no ZBrush process appeared")
    results["zbrush_after"] = observed

    receipt = EVIDENCE_DIR / f"goz-export-{uuid.uuid4()}.json"
    atomic_write_json(
        receipt,
        {
            "verified_at": datetime.now(UTC).isoformat(),
            "md_instance": instance,
            "fixture": {"path": str(project), "sha256": sha256_file(project)},
            "results": results,
            "next_step": "Use ZBrush GoZ to return the tool, then record the MD scene fingerprint.",
        },
    )
    print(json.dumps({"receipt": str(receipt), "results": results}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
