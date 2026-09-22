"""MCP -> broker -> worker -> status vertical slice (R1), with MD absent."""
import asyncio
import json
from datetime import timedelta

from mcp.shared.memory import create_connected_server_and_client_session

from marvd_mcp.broker import JobStore
from marvd_mcp.broker.worker import JobWorker
from marvd_mcp.server import create_server


async def _call(client, name, arguments):
    response = await client.call_tool(name, arguments)
    if response.structuredContent is not None:
        return response.structuredContent
    return json.loads(response.content[0].text)


async def _submit_and_cancel():
    server = create_server()
    async with create_connected_server_and_client_session(
            server, read_timeout_seconds=timedelta(seconds=60)) as client:
        submitted = await _call(client, "md_broker_submit",
                                {"kind": "domain.recipe",
                                 "request": {"domain": "recipe", "profile_id": "outline_recipe"}})
        job_id = submitted["job_id"]
        status = await _call(client, "md_broker_status", {"job_id": job_id})
        events = await _call(client, "md_broker_events", {"job_id": job_id})
        cancelled = await _call(client, "md_broker_cancel", {"job_id": job_id})
        return job_id, submitted, status, events, cancelled


def test_broker_tools_round_trip_without_md(tmp_path, monkeypatch):
    """LR10 shape: submit/status/events/cancel answer from the store with no MD session."""
    monkeypatch.setenv("MARVD_BROKER_ROOT", str(tmp_path / "broker"))
    job_id, submitted, status, events, cancelled = asyncio.run(_submit_and_cancel())
    assert submitted["state"] == "queued"
    assert status["state"] == "queued" and status["cancel_requested"] is False
    assert [row["kind"] for row in events["events"]] == ["submitted"]
    assert cancelled["cancel_requested"] is True


def test_job_submitted_through_mcp_is_settled_by_the_worker(tmp_path, monkeypatch):
    """The client session closes before the work runs; the broker store still holds the job."""
    root = tmp_path / "broker"
    monkeypatch.setenv("MARVD_BROKER_ROOT", str(root))
    job_id, _, _, _, _ = asyncio.run(_submit_and_cancel())
    assert JobStore(root).status(job_id)["state"] == "queued"
    seen = []
    worker = JobWorker(JobStore(root), runner=lambda job: seen.append(job["job_id"])
                       or {"status": "ok", "domain": job["request"].get("domain")})
    settled = worker.run_once()
    assert settled["job_id"] == job_id and settled["state"] in {"cancelled", "completed"}
    assert seen == [] if settled["state"] == "cancelled" else seen == [job_id]

