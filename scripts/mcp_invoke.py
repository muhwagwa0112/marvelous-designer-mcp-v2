from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def invoke_many(calls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    parameters = StdioServerParameters(
        command=sys.executable,
        args=["-m", "marvd_mcp"],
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
    args = parser.parse_args()
    if args.batch:
        calls = json.loads(args.batch)
        if not isinstance(calls, list) or not all(isinstance(item, dict) for item in calls):
            raise ValueError("--batch must decode to a JSON object array")
        value: Any = asyncio.run(invoke_many(calls))
    else:
        if not args.tool:
            parser.error("tool is required unless --batch is used")
        arguments = json.loads(args.arguments)
        if not isinstance(arguments, dict):
            raise ValueError("--arguments must decode to a JSON object")
        value = asyncio.run(invoke_many([{"tool": args.tool, "arguments": arguments}]))[0]
    print(json.dumps(value, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
