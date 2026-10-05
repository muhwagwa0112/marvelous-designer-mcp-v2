from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def invoke_many(
    calls: list[dict[str, Any]],
    *,
    deployment: Path | None = None,
    allow_local_edits: bool = False,
    allow_local_restore: bool = False,
) -> list[dict[str, Any]]:
    arguments = ["-m", "marvd_mcp"]
    if deployment is not None:
        arguments.extend(["--deployment", str(deployment.resolve(strict=True))])
    if allow_local_edits:
        arguments.append("--allow-local-edits")
    if allow_local_restore:
        arguments.append("--allow-local-restore")
    parameters = StdioServerParameters(
        command=sys.executable,
        args=arguments,
        cwd=str(Path(__file__).resolve().parents[1]),
    )
    async with (
        stdio_client(parameters) as (read_stream, write_stream),
        ClientSession(read_stream, write_stream) as session,
    ):
        await session.initialize()
        values: list[dict[str, Any]] = []
        for call in calls:
            result = await session.call_tool(str(call["tool"]), dict(call.get("arguments", {})))
            if result.isError:
                message = "\n".join(item.text for item in result.content if hasattr(item, "text"))
                raise RuntimeError(f"MCP tool {call['tool']} failed: {message}")
            value = result.structuredContent
            if value is None and result.content:
                value = json.loads(result.content[0].text)
            if not isinstance(value, dict):
                raise RuntimeError(f"MCP result was not an object: {value!r}")
            values.append(value)
        return values


def main() -> None:
    parser = argparse.ArgumentParser(description="Invoke one MarvD MCP tool over stdio")
    parser.add_argument("tool", nargs="?")
    parser.add_argument("--arguments", default="{}")
    parser.add_argument("--batch", help="JSON array of {tool, arguments} calls")
    parser.add_argument("--deployment", type=Path, help="Installed v3 deployment to invoke")
    parser.add_argument("--allow-local-edits", action="store_true")
    parser.add_argument("--allow-local-restore", action="store_true")
    args = parser.parse_args()
    options = {
        "deployment": args.deployment,
        "allow_local_edits": args.allow_local_edits,
        "allow_local_restore": args.allow_local_restore,
    }
    if args.batch:
        calls = json.loads(args.batch)
        if not isinstance(calls, list) or not all(isinstance(item, dict) for item in calls):
            raise ValueError("--batch must decode to a JSON object array")
        value: Any = asyncio.run(invoke_many(calls, **options))
    else:
        if not args.tool:
            parser.error("tool is required unless --batch is used")
        arguments = json.loads(args.arguments)
        if not isinstance(arguments, dict):
            raise ValueError("--arguments must decode to a JSON object")
        value = asyncio.run(invoke_many([{"tool": args.tool, "arguments": arguments}], **options))[
            0
        ]
    print(json.dumps(value, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
