from __future__ import annotations

import asyncio
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from marvd_mcp.atomic import atomic_write_json, read_json
from marvd_mcp.config import VERIFICATION_PATH


async def smoke() -> dict:
    parameters = StdioServerParameters(
        command=sys.executable,
        args=["-m", "marvd_mcp"],
        cwd=str(Path(__file__).resolve().parents[1]),
    )
    async with (
        stdio_client(parameters) as (read_stream, write_stream),
        ClientSession(read_stream, write_stream) as session,
    ):
        initialized = await session.initialize()
        tools = await session.list_tools()
        resources = await session.list_resources()
        resource_templates = await session.list_resource_templates()
        status = await session.call_tool("md_status", {})
        status_payload = status.structuredContent
        if status_payload is None and status.content:
            status_payload = json.loads(status.content[0].text)
        live_ping = None
        if not status_payload or status_payload.get("status") != "ok":
            raise RuntimeError(f"MCP status failed: {status_payload}")
        pid = status_payload["result"].get("pid")
        if pid is not None:
            ping_result = await session.call_tool(
                "md_read",
                {"workflow": "ping", "pid": pid, "timeout": 30.0},
            )
            live_ping = ping_result.structuredContent
            if live_ping is None and ping_result.content:
                live_ping = json.loads(ping_result.content[0].text)
            if (
                not isinstance(live_ping, dict)
                or live_ping.get("status") != "ok"
                or live_ping.get("target_pid") != pid
                or live_ping.get("native_started") is not True
                or not isinstance(live_ping.get("result"), dict)
                or live_ping["result"].get("pong") is not True
            ):
                raise RuntimeError(f"Live MCP-to-MD ping failed: {live_ping}")
        return {
            "server": initialized.serverInfo.model_dump(mode="json"),
            "instructions": initialized.instructions,
            "tool_count": len(tools.tools),
            "tool_names": sorted(tool.name for tool in tools.tools),
            "resource_count": len(resources.resources),
            "resource_template_count": len(resource_templates.resourceTemplates),
            "status": status_payload,
            "live_ping": live_ping,
        }


def main() -> None:
    result = asyncio.run(smoke())
    if result["tool_count"] < 30:
        raise RuntimeError(f"Expected at least 30 tools, got {result['tool_count']}")
    verification = read_json(VERIFICATION_PATH, {}) or {}
    verification.update(
        {
            "mcp_handshake_verified": True,
            "mcp_handshake_verified_at": datetime.now(UTC).isoformat(),
            "mcp_tool_count": result["tool_count"],
            "mcp_resource_count": result["resource_count"],
            "mcp_resource_template_count": result["resource_template_count"],
            "mcp_server": result["server"],
            "mcp_live_ping_verified": bool(
                result.get("live_ping") and result["live_ping"].get("status") == "ok"
            ),
        }
    )
    atomic_write_json(VERIFICATION_PATH, verification)
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
