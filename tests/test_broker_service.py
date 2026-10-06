"""Resident broker slice (R1): one instance per root, session pipe, sequential worker."""

import asyncio
import base64
import json
import time
from datetime import timedelta

import pytest
from mcp.shared.memory import create_connected_server_and_client_session

from marvd_mcp.broker import named_pipe
from marvd_mcp.broker.client import BrokerClient
from marvd_mcp.broker.service import BrokerService, read_descriptor
from marvd_mcp.broker.store import JobStore


def wait_for(client, job_id, states, *, timeout=15.0):
    deadline = time.monotonic() + timeout
    while True:
        status = client.status(job_id)
        if status.get("state") in states:
            return status
        if time.monotonic() >= deadline:
            raise AssertionError(f"job {job_id} stuck in {status.get('state')}")
        time.sleep(0.05)


def read_result(client, reference):
    """Status is a bounded summary; read the durable result explicitly over the client, in
    chunks pinned to the summary's result reference."""
    data, offset = b"", 0
    while True:
        chunk = client.result(reference["job_id"], offset=offset, sha256=reference["sha256"])
        assert chunk["status"] == "ok", chunk
        data += base64.b64decode(chunk["data"])
        offset = chunk["next_offset"]
        if chunk["eof"]:
            assert len(data) == reference["byte_length"]
            return json.loads(data)


@pytest.fixture
def service(tmp_path):
    broker = BrokerService(tmp_path / "broker", poll_seconds=0.05)
    broker.start()
    try:
        yield broker
    finally:
        broker.stop()


def test_one_broker_per_state_root(tmp_path):
    first = BrokerService(tmp_path, poll_seconds=0.05)
    first.start()
    try:
        with pytest.raises(TimeoutError):
            BrokerService(tmp_path, poll_seconds=0.05).start()
    finally:
        first.stop()
    assert read_descriptor(tmp_path) is None


def test_a_new_leader_settles_jobs_left_running_by_a_dead_one(tmp_path):
    """Broker crash orphan: the job becomes unknown with the real result kept, never replayed."""
    store = JobStore(tmp_path)
    abandoned = store.submit("broker.selftest", {"sleep_seconds": 0})["job_id"]
    finished = store.submit("broker.selftest", {"sleep_seconds": 0})["job_id"]
    assert store.claim_next()["job_id"] == abandoned  # owned by the process that died
    store.transition(finished, "completed", result={"status": "ok"})
    reconciled = JobStore(tmp_path).reconcile_running()
    assert reconciled == [abandoned]
    status = store.status(abandoned)
    assert status["state"] == "unknown"
    assert status["result"] == {"status": "unknown", "error": "LEADER_LOST"}
    kinds = [row["kind"] for row in store.events(abandoned)]
    assert kinds == ["submitted", "started", "leader_lost"]
    assert store.status(finished)["state"] == "completed"  # settled work is untouched


def test_broker_start_reconciles_a_running_row_left_behind(tmp_path):
    root = tmp_path / "broker"
    store = JobStore(root)
    job_id = store.submit("broker.selftest", {"sleep_seconds": 0})["job_id"]
    assert store.claim_next()["job_id"] == job_id
    broker = BrokerService(root, poll_seconds=0.05)
    broker.start()
    try:
        assert store.status(job_id)["state"] == "unknown"
        log = (root / "broker.log").read_text(encoding="utf-8")
        assert "reconciled_running" in log and job_id in log
    finally:
        broker.stop()


def test_leader_loss_keeps_committed_phase_data_without_resurrecting_job(tmp_path):
    store = JobStore(tmp_path)
    job_id = store.submit('broker.selftest', {'sleep_seconds': 0})['job_id']
    assert store.claim_next()['job_id'] == job_id
    prefix = {
        'request_id': 'observed-request',
        'effect_state': 'applied',
        'path': 'owned-cache.usd',
        'cache_verified': False,
    }
    store.record_progress(job_id, 'native_cache_export', prefix)
    assert store.status(job_id)['state'] == 'running'
    assert store.reconcile_running() == [job_id]
    result = store.status(job_id)['result']
    assert result['status'] == 'unknown' and result['error'] == 'LEADER_LOST'
    assert result['progress']['native_cache_export'] == prefix
    with pytest.raises(ValueError, match='JOB_PROGRESS_NOT_RUNNING'):
        store.record_progress(job_id, 'native_cache_export', {'cache_verified': True})
    assert store.status(job_id)['result'] == result
    assert store.claim_next() is None


def test_leader_epoch_increments_per_start(tmp_path):
    store = JobStore(tmp_path)
    assert store.claim_epoch() == 1
    assert store.claim_epoch() == 2
    assert JobStore(tmp_path).leader_epoch() == 2


def test_job_settles_over_the_pipe_and_survives_the_client(service):
    """LR01 shape: the broker runs the job, not the client that submitted it."""
    client = BrokerClient(service.root)
    submitted = client.submit("broker.selftest", {"sleep_seconds": 0.2})
    job_id = submitted["job_id"]
    assert submitted["state"] == "queued"
    settled = wait_for(client, job_id, {"completed", "failed", "cancelled"})
    assert settled["state"] == "completed", settled
    result = read_result(client, settled["result_ref"])
    assert result["broker_pid"] == service.descriptor["pid"]
    assert result["slept_seconds"] == 0.2
    kinds = [row["kind"] for row in client.events(job_id)["events"]]
    assert kinds == ["submitted", "started", "state"]


def test_reused_request_identity_is_refused(service):
    client = BrokerClient(service.root)
    first = client.submit(
        "broker.selftest", {"sleep_seconds": 0}, job_id="1c9a5f14-7c3e-4b0a-9d3f-0d5f3f6a1a11"
    )
    assert first["state"] == "queued"
    second = client.submit(
        "broker.selftest", {"sleep_seconds": 0}, job_id="1c9a5f14-7c3e-4b0a-9d3f-0d5f3f6a1a11"
    )
    assert second == {
        "status": "rejected",
        "reason_code": "request_identity_reused",
        "detail": "JOB_ID_ALREADY_EXISTS",
    }


def test_wrong_instance_nonce_is_refused(service):
    descriptor = read_descriptor(service.root)
    job_id = BrokerClient(service.root).submit("broker.selftest", {"sleep_seconds": 0})["job_id"]
    answer = named_pipe.call(
        descriptor["pipe"], {"op": "status", "nonce": "stale", "args": {"job_id": job_id}}
    )
    assert answer == {"status": "rejected", "reason_code": "instance_nonce_invalid"}


def test_cancel_while_running_keeps_the_real_result(service):
    """LR09 over the real transport: the applied result is preserved, not reported as cancelled."""
    client = BrokerClient(service.root)
    job_id = client.submit("broker.selftest", {"sleep_seconds": 1.0})["job_id"]
    wait_for(client, job_id, {"running"})
    assert client.cancel(job_id)["cancel_requested"] is True
    settled = wait_for(client, job_id, {"completed", "failed", "cancelled"})
    assert settled["state"] == "completed"
    assert read_result(client, settled["result_ref"])["slept_seconds"] == 1.0


def test_client_that_disappears_mid_request_leaves_the_broker_serving(service):
    descriptor = read_descriptor(service.root)
    handle = named_pipe.connect(descriptor["pipe"])
    import win32file

    win32file.WriteFile(handle, named_pipe.encode_frame({"op": "ping"}))
    win32file.CloseHandle(handle)  # client left without reading the answer
    answer = named_pipe.call(descriptor["pipe"], {"op": "ping"}, wait_ms=5000)
    assert answer["status"] == "ok" and answer["instance_id"] == descriptor["instance_id"]


def test_mcp_submit_reaches_the_resident_broker(service, monkeypatch):
    """MCP -> pipe -> broker worker: the client session owns nothing of the job's lifetime."""
    monkeypatch.setenv("MARVD_BROKER_ROOT", str(service.root))
    monkeypatch.setenv("MARVD_BROKER_AUTOSTART", "1")

    async def scenario():
        from marvd_mcp.server import create_server

        # md_broker_submit is on the compat surface of an offline server; the default core mode
        # hides it there (advanced shows it only with a qualified bridge).
        server = create_server(tool_mode="compat")
        async with create_connected_server_and_client_session(
            server, read_timeout_seconds=timedelta(seconds=60)
        ) as client:
            response = await client.call_tool(
                "md_broker_submit", {"kind": "broker.selftest", "request": {"sleep_seconds": 0.1}}
            )
            payload = response.structuredContent or json.loads(response.content[0].text)
        return payload

    submitted = asyncio.run(scenario())
    # The resident broker may already have claimed the job before the submit answer is serialised;
    # the property under test is that the client session owns nothing of the job's lifetime.
    assert submitted["state"] in {"queued", "running", "completed"}, submitted
    # The client session is closed here; the job is still owned by the broker store.
    assert service.store.status(submitted["job_id"])["state"] in {"queued", "running", "completed"}
    client = BrokerClient(service.root)
    settled = wait_for(client, submitted["job_id"], {"completed", "failed"})
    assert settled["state"] == "completed"
    assert read_result(client, settled["result_ref"])["broker_pid"] == service.descriptor["pid"]


def test_cli_reports_and_stops_a_live_broker(service, capsys):
    from marvd_mcp import cli

    assert cli.main(["--root", str(service.root), "broker-status"]) == 0
    live = json.loads(capsys.readouterr().out.strip())
    assert live["status"] == "ok" and live["pid"] == service.descriptor["pid"]
    assert live["epoch"] == service.descriptor["epoch"]
    assert cli.main(["--root", str(service.root), "broker-stop"]) == 0
    assert json.loads(capsys.readouterr().out.strip())["stopped"] is True
    assert read_descriptor(service.root) is None
    assert cli.main(["--root", str(service.root), "broker-status"]) == 0
    assert json.loads(capsys.readouterr().out.strip())["status"] == "not_running"
