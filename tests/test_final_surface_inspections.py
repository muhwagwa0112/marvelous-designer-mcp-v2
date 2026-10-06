"""F06 candidate inspection plumbing: real MCP/JobStore/JobWorker, scripted native seam."""

import asyncio
import base64
import json
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from marvd_mcp.broker.store import MAX_SUBMIT_WAIT_MS, JobStore
from marvd_mcp.broker.worker import JobWorker, read_runner
from marvd_mcp.runtime_context import RuntimeContext


async def broker_result(client, reference):
    """md_broker_status is a bounded summary; read the durable result explicitly, in chunks
    pinned to the summary's result reference."""
    data, offset = b"", 0
    while True:
        response = await client.call_tool(
            "md_broker_result",
            {"job_id": reference["job_id"], "offset": offset, "sha256": reference["sha256"]},
        )
        assert not response.isError
        chunk = response.structuredContent
        assert chunk["status"] == "ok" and chunk["field"] == "result", chunk
        data += base64.b64decode(chunk["data"])
        offset = chunk["next_offset"]
        if chunk["eof"]:
            assert len(data) == reference["byte_length"]
            return json.loads(data)


@pytest.mark.parametrize("version", [3, 4])
@pytest.mark.parametrize(
    "inspection,tool,parameters",
    [
        ("scene", "md_scene_inspect", {}),
        ("mesh_counts", "md_mesh_counts_inspect", {"pattern_ref": "panel-ref"}),
        ("geometry", "md_geometry_inspect", {"pattern_ref": "panel-ref"}),
        ("simulation", "md_simulation_inspect", {}),
        ("internal", "md_internal_records", {"pattern_ref": "panel-ref"}),
    ],
)
def test_mcp_inspection_binds_real_broker_job_and_preserves_v3(
    tmp_path, monkeypatch, version, inspection, tool, parameters
):
    from mcp.shared.memory import create_connected_server_and_client_session

    from marvd_mcp.server import create_server

    store = JobStore(tmp_path / "broker")
    entered, calls, submitted = [], [], []
    bridge = SimpleNamespace(
        profile_version=version,
        deployment_path=tmp_path / "deployment.json",
        job_context=None,
        secret=b"test-only-key" * 4,
    )
    snapshot = {"document_id": "owned-scripted-doc", "patterns": [{"ref": "panel-ref", "index": 0}]}

    def check(action):
        if version == 4:
            assert bridge.job_context is not None, "JOB_CONTEXT_REQUIRED"
            assert bridge.job_context["policy_grant"]["mutation"] is False
            assert bridge.job_context["policy_grant"]["job_kind"] == "domain.read"
        calls.append(action)

    session = SimpleNamespace(inspect=lambda: check("inspect") or SimpleNamespace(value=snapshot))

    def get_session(pid):
        assert pid == 123
        check("session")
        return session

    bridge.session = get_session

    @contextmanager
    def job(binding):
        assert bridge.job_context is None
        bridge.job_context = binding
        entered.append(binding)
        try:
            yield
        finally:
            bridge.job_context = None

    bridge.job = job

    def inspector(actual_session, *args):
        assert actual_session is session
        check(inspection)
        assert args == (("panel-ref",) if parameters else ())
        return {"status": "observed", "measurement": inspection, "snapshot": snapshot}

    monkeypatch.setattr("marvd_mcp.mesh_inspection.inspect_mesh_counts", inspector)
    monkeypatch.setattr("marvd_mcp.geometry_inspection.inspect_pattern_geometry", inspector)
    monkeypatch.setattr("marvd_mcp.simulation_inspection.inspect_simulation_inputs", inspector)
    monkeypatch.setattr("marvd_mcp.internal_records_inspection.inspect_internal_records", inspector)
    monkeypatch.setattr(
        "marvd_mcp.bootstrap.create_v3_runtime",
        lambda *a, **k: RuntimeContext(state_root=tmp_path / "worker", bridge=bridge),
    )

    def submit(*, kind, request, wait_ms=0):
        assert kind == "domain.read"
        assert request == {
            "deployment": str(bridge.deployment_path),
            "pid": 123,
            "payload": {"inspection": inspection, **parameters},
        }
        # The tool forwards a bounded submit wait. No worker runs during it here, so the
        # durable job is still queued when the acknowledgement returns.
        assert type(wait_ms) is int and 0 <= wait_ms <= MAX_SUBMIT_WAIT_MS
        value = store.submit(kind, request)
        submitted.append(value["job_id"])
        return {"status": "submitted", "job_id": value["job_id"], "job": value}

    monkeypatch.setattr("marvd_mcp.domain_services.submit_domain_job", submit)
    # Status and result reads go through the real MD-free control plane: with no resident
    # broker for this root, BrokerClient answers from the test store's durable rows.
    monkeypatch.setenv("MARVD_BROKER_ROOT", str(store.root))
    context = RuntimeContext(state_root=tmp_path / "server", bridge=bridge)
    server = create_server(context)

    async def exercise():
        async with create_connected_server_and_client_session(server) as client:
            response = await client.call_tool(tool, {"pid": 123, **parameters})
            assert not response.isError
            value = response.structuredContent
            if version == 4:
                assert value["status"] == "submitted"
                assert calls == []  # Public MCP invocation did not create a session.
                settled = JobWorker(store).run_once()
                assert settled["state"] == "completed", settled
                assert entered[0]["job_id"] == value["job_id"]
                assert entered[0]["broker_instance_id"] and entered[0]["broker_epoch"] >= 0
                response = await client.call_tool("md_broker_status", {"job_id": value["job_id"]})
                status = response.structuredContent
                assert status["state"] == "completed", status
                assert status["result_summary"]["status"] == "ok", status
                value = await broker_result(client, status["result_ref"])
            else:
                assert submitted == [] and entered == []
            assert value["snapshot"] == snapshot
            if inspection != "scene":
                assert value["measurement"] == inspection
            assert bridge.job_context is None

    try:
        asyncio.run(exercise())
    finally:
        server.close()


@pytest.mark.parametrize(
    "payload",
    [
        {"inspection": "generic_invoke", "function": "DeletePattern"},
        {"inspection": ["scene"]},
        {"inspection": "scene", "pattern_ref": "surprise"},
        {"inspection": "geometry"},
        {"inspection": "internal", "pattern_ref": False},
        {"inspection": "simulation", "operation": {"kind": "api"}},
    ],
)
def test_invalid_inspections_rejected_before_runtime(payload, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("invalid inspection opened a runtime")

    monkeypatch.setattr("marvd_mcp.broker.worker._open_runtime", forbidden)
    result = read_runner(
        {
            "job_id": "test",
            "kind": "domain.read",
            "request": {"deployment": "D:/owned/deployment.json", "pid": 123, "payload": payload},
        }
    )
    assert result["status"] == "failed"
    assert result["reason_code"].startswith("READ_INSPECTION_")
