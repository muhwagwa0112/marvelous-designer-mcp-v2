from __future__ import annotations

from marvd_mcp.atomic import atomic_write_json, read_json
from marvd_mcp.ipc import DispatcherClient
from marvd_mcp.models import DispatchOperation, Risk
from marvd_mcp.security import sign_mapping, verify_mapping


def test_dispatcher_client_signed_round_trip(tmp_path):
    requests = tmp_path / "requests"
    responses = tmp_path / "responses"
    requests.mkdir()
    responses.mkdir()
    secret = b"i" * 32

    def trigger(request_id: str) -> None:
        request = read_json(requests / f"{request_id}.json")
        assert verify_mapping(request, secret)
        response = {
            "status": "ok",
            "request_id": request_id,
            "capability_id": request["operation"]["capability_id"],
            "route": "workflow",
            "changed": False,
            "result": {"pong": True},
            "artifacts": [],
            "evidence": [],
            "warnings": [],
            "duration_ms": 1,
            "scene_fingerprint": "abc",
            "error": None,
            "signature": "",
        }
        response["signature"] = sign_mapping(response, secret)
        atomic_write_json(responses / f"{request_id}.json", response)

    client = DispatcherClient(
        trigger,
        secret=secret,
        requests_dir=requests,
        responses_dir=responses,
    )
    result = client.submit(
        DispatchOperation(kind="workflow", capability_id="workflow.ping", workflow="ping"),
        Risk.READ_ONLY,
        timeout=1,
    )
    assert result["status"] == "ok"
    assert result["result"] == {"pong": True}


def test_dispatcher_timeout_is_unknown_and_not_retried(tmp_path):
    requests = tmp_path / "requests"
    responses = tmp_path / "responses"
    requests.mkdir()
    responses.mkdir()
    calls = []
    client = DispatcherClient(
        calls.append,
        secret=b"t" * 32,
        requests_dir=requests,
        responses_dir=responses,
    )
    result = client.submit(
        DispatchOperation(kind="workflow", capability_id="workflow.ping", workflow="ping"),
        Risk.READ_ONLY,
        timeout=0.1,
    )
    assert result["status"] == "unknown_outcome"
    assert len(calls) == 1
