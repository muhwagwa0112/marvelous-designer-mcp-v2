import hashlib
import time
from types import SimpleNamespace
from uuid import uuid4

import pytest

from marvd_mcp.bootstrap import create_offline_runtime
from marvd_mcp.recovery_report import inspect_recovery
from marvd_mcp.server import create_server
from marvd_mcp.shared.codec import canonical_bytes
from marvd_mcp.shared.protocol import InstanceIdentity, iso_time, make_receipt, signed
from marvd_mcp.state import StateDatabase


def test_missing_database_inspection_does_not_initialize_state(tmp_path):
    root = tmp_path / "missing"
    report = inspect_recovery(root, b"x" * 32)
    assert report["database_present"] is False
    assert not root.exists()


def test_tool_authenticates_unknown_result_without_live_selection_or_writes(tmp_path):
    secret = b"x" * 32
    database = StateDatabase(tmp_path / "state-v3.sqlite3", clock=time.time)
    identity = InstanceIdentity(12, "2026-09-21T00:00:00+00:00", "a" * 64, str(uuid4()))
    request_id = str(uuid4())
    request = signed(
        {
            "protocol_version": 3,
            "request_id": request_id,
            "session_id": str(uuid4()),
            "instance": identity.to_dict(),
            "document_id": "synthetic",
            "transaction_id": str(uuid4()),
            "prepared_action_id": str(uuid4()),
            "plan_sha256": "b" * 64,
            "config_sha256": "c" * 64,
            "contract_sha256": "d" * 64,
            "deadline_at": iso_time(time.time() - 60),
            "operation": {
                "kind": "workflow",
                "capability_id": "workflow.synthetic",
                "module": None,
                "function": None,
                "workflow": "synthetic",
                "args": [],
                "kwargs": {},
            },
        },
        secret,
    )
    result = {
        "protocol_version": 3,
        "request_id": request_id,
        "transport_state": "responded",
        "api_outcome": "success",
        "postcondition_state": "failed",
        "effect_state": "unknown",
        "native_started": True,
        "reason_code": "POSTCONDITION_FAILED",
        "result": 1,
        "evidence_origin": "scripted",
        "artifacts": [],
    }
    receipt = make_receipt(request, result, secret)
    with database.transaction() as connection:
        connection.execute(
            "INSERT INTO requests(id,instance_key,owner_token,prepared_action_id,payload,"
            "state,native_started,receipt,updated_at) "
            "VALUES(?,?,?,?,?,'unknown',1,?,?)",
            (
                request_id,
                identity.key,
                str(uuid4()),
                request["prepared_action_id"],
                canonical_bytes(request),
                canonical_bytes(receipt),
                time.time(),
            ),
        )
    before = hashlib.sha256(database.path.read_bytes()).hexdigest()

    def forbidden(*args, **kwargs):
        raise AssertionError("Recovery inspection must not select or invoke MD")

    context = create_offline_runtime(tmp_path)
    context.bridge = SimpleNamespace(secret=secret, session=forbidden)
    server = create_server(context)
    try:
        report = server.marvd_exports.md_recovery_inspect(request_id, pid=12)
    finally:
        server.close()
    assert report["requests"][0]["authenticated_receipt"] is True
    assert report["requests"][0]["requires_live_readback"] is True
    assert report["requests"][0]["can_release_writer"] is False
    assert before == hashlib.sha256(database.path.read_bytes()).hexdigest()
    with pytest.raises(ValueError, match="Signature"):
        inspect_recovery(tmp_path, b"wrong" * 8, request_id=request_id)
