"""Opt-in publisher-only fault and real MCP SDK stdio journeys."""

from __future__ import annotations

import json
import time
from pathlib import Path


def mutation_matches(operation, capability, output_path=None):
    function = operation.get("function") or ""
    cap = operation.get("capability_id") or ""
    if capability == "rename":
        return cap == "api.pattern_api.SetPatternPieceName" and function == "SetPatternPieceName"
    if capability != "save" or not (
        cap == "workflow.save_project" or cap == "api.export_api.ExportZPrjW"
    ):
        return False
    if output_path is None:
        return True
    arguments = operation.get("args") or []
    destination = (operation.get("kwargs") or {}).get("path")
    if destination is None and arguments:
        destination = arguments[0]
    return destination == str(output_path)


def install_projection_barrier(*, job_id, capability, barrier: Path, broker_id, output_path=None):
    """Pause this disposable publisher after authenticated persistence, before return.

    No production entry point imports this module. Exact job/broker and operation bindings
    prevent a preliminary getter or an unrelated job from satisfying the fault.
    """
    from marvd_mcp.ipc_v4 import DispatcherClientV4

    original = DispatcherClientV4.observe

    def observe(client, request_id):
        answer = original(client, request_id)
        command = client.execution.command(request_id) or {}
        raw = command.get("raw_bytes")
        envelope = json.loads(bytes(raw)) if raw is not None else {}
        operation = envelope.get("operation") or {}
        cap = operation.get("capability_id") or ""
        matches = mutation_matches(operation, capability, output_path)
        if (
            command.get("job_id") == job_id
            and command.get("broker_id") == broker_id
            and matches
            and answer.get("native_entry_state") == "returned"
            and answer.get("receipt_ref")
            and client.execution.receipt(request_id)
        ):
            barrier.parent.mkdir(parents=True, exist_ok=True)
            with barrier.open("x", encoding="utf-8") as stream:
                json.dump(
                    {
                        "request_id": request_id,
                        "job_id": job_id,
                        "broker_id": broker_id,
                        "capability_id": cap,
                        "operation": operation,
                        "outcome": answer,
                        "phase": "receipt_persisted_before_projection",
                    },
                    stream,
                )
                stream.flush()
                import os

                os.fsync(stream.fileno())
            # Bounded fail-closed barrier: only the owning driver terminates this child.
            time.sleep(300)
            raise RuntimeError("FAULT_BARRIER_NOT_CONSUMED")
        return answer

    DispatcherClientV4.observe = observe
    return original


async def stdio_calls(*, python: str, deployment: Path, environment: dict, calls: list):
    """Start the installed server, initialize/list/call, then close the actual pipes."""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    parameters = StdioServerParameters(
        command=python, args=["-m", "marvd_mcp", "--deployment", str(deployment)], env=environment
    )
    results = []
    async with (
        stdio_client(parameters) as (reader, writer),
        ClientSession(reader, writer) as session,
    ):
        initialized = await session.initialize()
        tools = await session.list_tools()
        for name, arguments in calls:
            result = await session.call_tool(name, arguments)
            if result.isError:
                raise RuntimeError(f"MCP_TOOL_ERROR:{name}:{result.content}")
            value = result.structuredContent
            if value is None:
                value = json.loads(
                    next(
                        part.text
                        for part in result.content
                        if getattr(part, "type", None) == "text"
                    )
                )
            results.append(value)
    return {
        "initialize": initialized.model_dump(mode="json"),
        "tools": tools.model_dump(mode="json"),
        "results": results,
        "transport": "stdio",
        "connection_closed": True,
    }
