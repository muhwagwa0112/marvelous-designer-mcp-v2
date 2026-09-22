from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from marvd_mcp.atomic import atomic_write_json, sha256_file


def payload(result: Any) -> dict[str, Any]:
    value = result.structuredContent
    if value is None and result.content:
        value = json.loads(result.content[0].text)
    if not isinstance(value, dict):
        raise RuntimeError(f"MCP result was not an object: {value!r}")
    return value


def require_ok(label: str, value: dict[str, Any]) -> dict[str, Any]:
    if value.get("status") != "ok":
        raise RuntimeError(f"{label} failed: {json.dumps(value, ensure_ascii=False)}")
    return value


async def run(avatar: Path, output_dir: Path, pid: int | None) -> dict[str, Any]:
    parameters = StdioServerParameters(
        command=sys.executable,
        args=["-m", "marvd_mcp"],
        cwd=str(Path(__file__).resolve().parents[1]),
    )
    results: dict[str, Any] = {}
    transaction_id: str | None = None
    async with (
        stdio_client(parameters) as (read_stream, write_stream),
        ClientSession(read_stream, write_stream) as session,
    ):
        initialized = await session.initialize()
        tools = await session.list_tools()
        results["mcp"] = {
            "server": initialized.serverInfo.model_dump(mode="json"),
            "tool_count": len(tools.tools),
        }
        results["status"] = payload(await session.call_tool("md_status", {}))
        instances = results["status"].get("result", {}).get("instances", [])
        if pid is None:
            if len(instances) != 1:
                raise RuntimeError(f"Expected one MD instance, got: {instances}")
            pid = int(instances[0]["pid"])

        results["baseline"] = require_ok(
            "baseline scene",
            payload(
                await session.call_tool(
                    "md_workflow_execute",
                    {"workflow": "scene_info", "pid": pid, "timeout": 30.0},
                )
            ),
        )
        if int(results["baseline"]["result"].get("pattern_count", 0)) < 1:
            raise RuntimeError("The official EveryWear tutorial garment is not loaded")

        results["transaction_begin"] = require_ok(
            "transaction begin",
            payload(await session.call_tool("md_transaction_begin", {"pid": pid})),
        )
        transaction_id = results["transaction_begin"]["result"]["id"]

        option = {
            "$type": "ImportExportOption",
            "fields": {
                "bAdd": False,
                "bMoveGarment": False,
                "bAutoCreateFittingSuit": True,
            },
        }
        results["import_avatar"] = require_ok(
            "ImportAvatar",
            payload(
                await session.call_tool(
                    "md_api_invoke",
                    {
                        "module": "import_api",
                        "function": "ImportAvatar",
                        "args": [str(avatar), option],
                        "pid": pid,
                        "timeout": 180.0,
                    },
                )
            ),
        )
        results["avatar_count"] = require_ok(
            "avatar count",
            payload(
                await session.call_tool(
                    "md_api_invoke",
                    {
                        "module": "export_api",
                        "function": "GetAvatarCount",
                        "args": [],
                        "pid": pid,
                        "timeout": 30.0,
                        "checkpoint": False,
                    },
                )
            ),
        )
        if int(results["avatar_count"]["result"]) != 1:
            raise RuntimeError(f"Expected one avatar, got {results['avatar_count']['result']}")

        results["avatar_names"] = require_ok(
            "avatar names",
            payload(
                await session.call_tool(
                    "md_api_invoke",
                    {
                        "module": "export_api",
                        "function": "GetAvatarNameListW",
                        "args": [],
                        "pid": pid,
                        "timeout": 30.0,
                        "checkpoint": False,
                    },
                )
            ),
        )
        results["simulate"] = require_ok(
            "simulation",
            payload(
                await session.call_tool(
                    "md_api_invoke",
                    {
                        "module": "utility_api",
                        "function": "Simulate",
                        "args": [1],
                        "pid": pid,
                        "timeout": 180.0,
                    },
                )
            ),
        )
        results["scene_after_fit"] = require_ok(
            "scene after fit",
            payload(
                await session.call_tool(
                    "md_workflow_execute",
                    {"workflow": "scene_info", "pid": pid, "timeout": 30.0},
                )
            ),
        )

        fitted_image = output_dir / "01_fitted_avatar_garment.png"
        results["fitted_image"] = require_ok(
            "fitted thumbnail",
            payload(
                await session.call_tool(
                    "md_api_invoke",
                    {
                        "module": "export_api",
                        "function": "ExportThumbnail3D",
                        "args": [str(fitted_image)],
                        "pid": pid,
                        "timeout": 180.0,
                        "checkpoint": False,
                    },
                )
            ),
        )
        if not fitted_image.is_file() or fitted_image.stat().st_size == 0:
            raise RuntimeError("Fitted thumbnail was not created")

        fitted_project = output_dir / "01_fitted.zprj"
        results["save_fitted_project"] = require_ok(
            "save fitted project",
            payload(
                await session.call_tool(
                    "md_workflow_execute",
                    {
                        "workflow": "save_project",
                        "arguments": {"path": str(fitted_project)},
                        "pid": pid,
                        "timeout": 180.0,
                    },
                )
            ),
        )
        if not fitted_project.is_file() or fitted_project.stat().st_size == 0:
            raise RuntimeError("Fitted project was not created")

        results["transaction_commit"] = require_ok(
            "transaction commit",
            payload(
                await session.call_tool("md_transaction_commit", {"transaction_id": transaction_id})
            ),
        )
        results["artifacts"] = {
            "fitted_image": {
                "path": str(fitted_image),
                "size": fitted_image.stat().st_size,
                "sha256": sha256_file(fitted_image),
            },
            "fitted_project": {
                "path": str(fitted_project),
                "size": fitted_project.stat().st_size,
                "sha256": sha256_file(fitted_project),
            },
        }
    return results


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Prepare the official EveryWear VRChat garment with a local rigged avatar"
    )
    parser.add_argument("--avatar", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--pid", type=int)
    args = parser.parse_args()
    avatar = args.avatar.resolve(strict=True)
    output_dir = args.output_dir.resolve(strict=False)
    output_dir.mkdir(parents=True, exist_ok=True)
    receipt = output_dir / "01_prepare_receipt.json"
    try:
        results = asyncio.run(run(avatar, output_dir, args.pid))
        value = {
            "status": "ok",
            "verified_at": datetime.now(UTC).isoformat(),
            "avatar": {"path": str(avatar), "sha256": sha256_file(avatar)},
            "results": results,
        }
    except Exception as error:
        value = {
            "status": "error",
            "verified_at": datetime.now(UTC).isoformat(),
            "avatar": str(avatar),
            "error": f"{type(error).__name__}: {error}",
        }
        atomic_write_json(receipt, value)
        raise
    atomic_write_json(receipt, value)
    print(json.dumps({"receipt": str(receipt), **value}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
