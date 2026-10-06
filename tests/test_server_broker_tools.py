"""MCP broker tools with MD absent: durable rows, MD-free control, no hidden autostart."""

import asyncio
import json
from datetime import timedelta

from mcp.shared.memory import create_connected_server_and_client_session

from marvd_mcp.broker import JobStore, control
from marvd_mcp.broker.worker import JobWorker
from marvd_mcp.server import create_server


async def _call(client, name, arguments):
    response = await client.call_tool(name, arguments)
    if response.structuredContent is not None:
        return response.structuredContent
    return json.loads(response.content[0].text)


def _broker_tool_server():
    # The broker tools are on the compat surface of an offline server; the default core mode
    # hides them there (advanced shows them only with a qualified bridge).
    return create_server(tool_mode="compat")


async def _control_round_trip(job_id):
    server = _broker_tool_server()
    async with create_connected_server_and_client_session(
        server, read_timeout_seconds=timedelta(seconds=60)
    ) as client:
        status = await _call(client, "md_broker_status", {"job_id": job_id})
        events = await _call(client, "md_broker_events", {"job_id": job_id})
        cancelled = await _call(client, "md_broker_cancel", {"job_id": job_id})
    return status, events, cancelled


async def _submit_without_broker():
    server = _broker_tool_server()
    async with create_connected_server_and_client_session(
        server, read_timeout_seconds=timedelta(seconds=60)
    ) as client:
        return await _call(
            client, "md_broker_submit", {"kind": "domain.recipe", "request": {"domain": "recipe"}}
        )


def test_control_tools_answer_without_md_or_a_broker(tmp_path, monkeypatch):
    """LR10 shape: status/events/cancel answer from the store with no MD and no broker process."""
    root = tmp_path / "broker"
    monkeypatch.setenv("MARVD_BROKER_ROOT", str(root))
    seeded = control.submit("domain.recipe", {"profile_id": "outline_recipe"}, root=root)
    status, events, cancelled = asyncio.run(_control_round_trip(seeded["job_id"]))
    assert status["state"] == "queued" and status["cancel_requested"] is False
    assert [row["kind"] for row in events["events"]] == ["submitted"]
    assert cancelled["cancel_requested"] is True


def test_submit_reports_that_no_broker_is_running(tmp_path, monkeypatch):
    """Autostart is off here (conftest): the tool states the precondition instead of pretending."""
    monkeypatch.setenv("MARVD_BROKER_ROOT", str(tmp_path / "broker"))
    answer = asyncio.run(_submit_without_broker())
    assert answer["status"] == "precondition_failed"
    assert answer["reason_code"] == "broker_unavailable"


def test_job_submitted_through_mcp_is_settled_by_the_worker(tmp_path, monkeypatch):
    """The client session closes before the work runs; the broker store still holds the job."""
    root = tmp_path / "broker"
    monkeypatch.setenv("MARVD_BROKER_ROOT", str(root))
    job_id = control.submit("domain.read", {"workflows": ["scene_info"]}, root=root)["job_id"]
    assert JobStore(root).status(job_id)["state"] == "queued"
    seen = []
    worker = JobWorker(
        JobStore(root),
        runner=lambda job: (
            seen.append(job["job_id"]) or {"status": "ok", "domain": job["request"].get("domain")}
        ),
    )
    settled = worker.run_once()
    assert settled["job_id"] == job_id and settled["state"] == "completed"
    assert seen == [job_id]
