"""v4 wire end-to-end with a scripted native call (N02 CD-014/016/017/018/020).

The trigger performs the kernel side in-process (claim under the guard, scripted native result,
signed receipt), so the whole path runs against real files and the real state DB with
``evidence_origin=scripted`` - no MD, no native API.
"""

import hashlib
import json
import os
import sys
import time
from pathlib import Path
from uuid import uuid4

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from marvd_mcp.ipc_v4 import (  # noqa: E402
    CommandPaths,
    DispatcherClientV4,
    DispatcherPortV4,
    ExecutionRefused,
)
from marvd_mcp.native_runtime import V4_DATABASE_BUSY_TIMEOUT_SECONDS  # noqa: E402
from marvd_mcp.shared.codec import canonical_bytes  # noqa: E402
from marvd_mcp.shared.command_v4 import parse_command  # noqa: E402
from marvd_mcp.shared.fence import InstanceGuard, execution_guard_name  # noqa: E402
from marvd_mcp.shared.protocol import (  # noqa: E402
    InstanceIdentity,
    iso_time,
    signed,  # noqa: E402
)
from marvd_mcp.state import StateDatabase  # noqa: E402
from marvd_mcp.state.execution import ExecutionStore  # noqa: E402

SECRET = b"v4-transport-test-secret"


def scripted_result(request_id: str, *, value: int = 7) -> dict:
    # The embedded operation result keeps the unchanged v3 result contract (04.A); only the
    # receipt that wraps it is a v4 envelope.
    return {
        "protocol_version": 3,
        "request_id": request_id,
        "transport_state": "responded",
        "api_outcome": "success",
        "postcondition_state": "passed",
        "effect_state": "applied",
        "native_started": True,
        "reason_code": None,
        "result": {"value": value},
        "evidence_origin": "scripted",
        "artifacts": [],
    }


class Harness:
    def __init__(
        self, tmp_path, *, authority: str | None = None, port_authority: str | None = None
    ):
        self.clock = time.time
        # Broker and fake-plugin threads write concurrently, as production's v4 candidate profile
        # does; take the same bounded wait instead of failing fast on ordinary lock contention.
        self.database = StateDatabase(
            tmp_path / "state-v3.sqlite3",
            clock=self.clock,
            busy_timeout=V4_DATABASE_BUSY_TIMEOUT_SECONDS,
        )
        self.execution = ExecutionStore(self.database, clock=self.clock)
        # Simultaneous pytest processes own separate fake physical MD sessions;
        # the real OS execution guard intentionally ignores the plugin nonce.
        self.identity = InstanceIdentity(
            os.getpid(), "2030-01-01T00:00:00+00:00", "a" * 64, str(uuid4())
        )
        self.paths = CommandPaths(tmp_path / "queue", self.identity)
        self.authority = authority or str(tmp_path / "cdwo-root")
        self.broker_id = str(uuid4())
        self.native_calls: list[str] = []
        self.trigger_calls: list[str] = []
        self.port = DispatcherPortV4(
            self.paths,
            self.execution,
            secret=SECRET,
            authority_root=port_authority or self.authority,
            config_sha256="c" * 64,
            contract_sha256="d" * 64,
            instance_process_key=self.identity.key,
            clock=self.clock,
        )
        self.client = DispatcherClientV4(
            self.paths,
            self.execution,
            secret=SECRET,
            broker_id=self.broker_id,
            authority_root=self.authority,
            epoch=1,
            trigger=self._trigger,
            clock=self.clock,
            monotonic=time.monotonic,
            sleep=time.sleep,
        )

    def _trigger(self, request_id: str, budget: float) -> None:
        self.trigger_calls.append(request_id)
        with self.port.claim(request_id) as claimed:
            self.native_calls.append(request_id)  # the one scripted native call
            result = scripted_result(request_id)
            self.port.write_receipt(claimed, result)

    def request(self, *, request_id: str | None = None) -> dict:
        request_id = request_id or str(uuid4())
        return signed(
            {
                "protocol_version": 3,
                "request_id": request_id,
                "session_id": str(uuid4()),
                "instance": self.identity.to_dict(),
                "document_id": "fixture-document",
                "transaction_id": str(uuid4()),
                "prepared_action_id": str(uuid4()),
                "plan_sha256": "b" * 64,
                "config_sha256": "c" * 64,
                "contract_sha256": "d" * 64,
                "deadline_at": iso_time(self.clock() + 600),
                "operation": {
                    "kind": "api",
                    "capability_id": "api.pattern_api.SetPatternName",
                    "module": "pattern_api",
                    "function": "SetPatternPieceName",
                    "workflow": None,
                    "args": [0, "x"],
                    "kwargs": {},
                },
            },
            SECRET,
        )

    def fence_fields(self, request: dict, *, permit_id: str | None = None) -> dict:
        return {
            "job_id": str(uuid4()),
            "step_id": "api.pattern_api.SetPatternName",
            "permit_id": permit_id or str(uuid4()),
            "document_generation": 3,
        }

    def publish(self, request: dict, *, timeout: float = 5.0, **overrides):
        fields = {**self.fence_fields(request), **overrides.pop("fence_fields", {})}
        return self.client.publish(
            request,
            fence_fields=fields,
            policy_hash="e" * 64,
            document_id="fixture-document",
            document_generation=fields["document_generation"],
            instance_process_key=self.identity.key,
            plugin_nonce=str(self.identity.plugin_session_nonce),
            job_id=fields["job_id"],
            step_id=fields["step_id"],
            permit_id=fields["permit_id"],
            timeout=timeout,
            **overrides,
        )


@pytest.fixture
def harness(tmp_path):
    return Harness(tmp_path)


def test_publication_can_consume_the_wakeup_budget(harness, monkeypatch):
    from marvd_mcp import ipc_v4

    elapsed = 0.0
    publish = ipc_v4.publish

    def slow_publish(path, encoded):
        nonlocal elapsed
        publish(path, encoded)
        elapsed += 1.0

    monkeypatch.setattr(ipc_v4, "publish", slow_publish)
    harness.client.monotonic = lambda: elapsed
    request = harness.request()
    outcome = harness.publish(request, timeout=0.01)
    assert outcome["transport_state"] == "uncertain"
    assert harness.paths.file("commands", request["request_id"]).is_file()
    assert not harness.trigger_calls


def test_cd014_round_trip_correlates_one_command_hash(harness):
    request = harness.request()
    outcome = harness.publish(request)
    request_id = request["request_id"]
    assert outcome["transport_state"] == "responded"
    # The encoded native payload is the result; the axes sit beside it and the signed receipt is
    # referenced separately instead of being nested inside result (M02 D-M02.1 / RW-013).
    assert outcome["result"] == {"value": 7}
    assert outcome["api_outcome"] == "success"
    # The signed receipt is referenced, not nested: whichever copy was read, it is the one the
    # store already holds.
    assert outcome["receipt_ref"]["stored"] in {"db", "file"}
    assert (
        outcome["receipt_ref"]["receipt_hash"]
        == harness.execution.receipt(request_id)["receipt_hash"]
    )
    assert outcome["transport_meta"]["physical_instance_key"] == harness.identity.key
    assert outcome["command_state"] == "receipted"
    assert "operation_result" not in outcome
    assert outcome["native_entry_state"] == "returned"
    published = harness.paths.file("commands", request_id).read_bytes()
    parsed = parse_command(
        json.loads(published), SECRET, instance=harness.identity, authority_root=harness.authority
    )
    expected = hashlib.sha256(
        canonical_bytes(
            {key: value for key, value in json.loads(published).items() if key != "signature"}
        )
    ).hexdigest()
    assert parsed.command_sha256 == expected
    assert harness.execution.command(request_id)["command_sha256"] == expected
    assert harness.execution.receipt(request_id)["command_sha256"] == expected
    assert [row["kind"] for row in harness.execution.events(request_id)] == [
        "issued",
        "entered",
        "receipt",
    ]
    assert harness.native_calls == [request_id]


def test_cd016_a_v3_command_is_refused_before_native(harness):
    legacy = harness.request()
    harness.paths.ensure()
    path = harness.paths.file("commands", legacy["request_id"])
    path.write_bytes(canonical_bytes(legacy))
    with pytest.raises(ExecutionRefused) as refusal, harness.port.claim(legacy["request_id"]):
        harness.native_calls.append(legacy["request_id"])
    assert refusal.value.reason_code == "LEGACY_COMMAND_VERSION_REJECTED"
    assert harness.native_calls == []
    assert path.exists() is False and list(harness.paths.quarantine.glob("*.rejected"))


def test_cd017_a_foreign_authority_signature_is_refused(tmp_path):
    harness = Harness(tmp_path)
    request = harness.request()
    harness.publish(request)
    harness.paths.ensure()
    request_id = request["request_id"]
    foreign = DispatcherPortV4(
        harness.paths,
        harness.execution,
        secret=SECRET,
        authority_root=str(tmp_path / "other-root"),
        config_sha256="c" * 64,
        contract_sha256="d" * 64,
        instance_process_key=harness.identity.key,
        clock=time.time,
    )
    with pytest.raises(ExecutionRefused) as refusal, foreign.claim(request_id):
        harness.native_calls.append(request_id)
    assert refusal.value.reason_code == "FENCE_AUTHORITY_MISMATCH"
    assert harness.native_calls == [request_id]  # only the successful first run
    assert harness.execution.receipt(request_id) is not None


def test_cd018_a_receipt_for_another_command_is_quarantined(tmp_path):
    harness = Harness(tmp_path)
    first = harness.request()
    harness.publish(first)
    # Obtain a genuine receipt, then place it under a different request's receipt path.
    receipt = harness.execution.receipt(first["request_id"])["receipt"]
    second = harness.request()
    harness.client.trigger = lambda request_id, budget: None  # publish only, never enter
    assert harness.publish(second, timeout=0.2)["transport_state"] == "uncertain"
    foreign_path = harness.paths.file("receipts", second["request_id"])
    foreign_path.write_bytes(canonical_bytes(receipt))
    observed = harness.client.observe(second["request_id"])
    assert observed["reason_code"] == "RECEIPT_REJECTED"
    assert observed["transport_state"] == "uncertain"
    assert foreign_path.exists() is False
    assert list(harness.paths.quarantine.glob("*.rejected"))
    assert harness.execution.receipt(second["request_id"]) is None


def test_cd020_republishing_identical_bytes_runs_native_once(harness):
    request = harness.request()
    fields = harness.fence_fields(request)
    first = harness.client.publish(
        request,
        fence_fields=fields,
        policy_hash="e" * 64,
        document_id="fixture-document",
        document_generation=fields["document_generation"],
        instance_process_key=harness.identity.key,
        plugin_nonce=str(harness.identity.plugin_session_nonce),
        job_id=fields["job_id"],
        step_id=fields["step_id"],
        permit_id=fields["permit_id"],
        timeout=5.0,
    )
    second = harness.client.publish(
        request,
        fence_fields=fields,
        policy_hash="e" * 64,
        document_id="fixture-document",
        document_generation=fields["document_generation"],
        instance_process_key=harness.identity.key,
        plugin_nonce=str(harness.identity.plugin_session_nonce),
        job_id=fields["job_id"],
        step_id=fields["step_id"],
        permit_id=fields["permit_id"],
        timeout=5.0,
    )
    assert first["transport_state"] == second["transport_state"] == "responded"
    assert harness.native_calls == [request["request_id"]]
    assert harness.trigger_calls == [request["request_id"]]
    entered = [
        row for row in harness.execution.events(request["request_id"]) if row["kind"] == "entered"
    ]
    assert len(entered) == 1


def test_cancel_before_native_revokes_the_permit(harness):
    request = harness.request()
    harness.client.trigger = lambda request_id, budget: None  # never wakes the kernel
    outcome = harness.publish(request, timeout=0.2)
    assert outcome["transport_state"] == "uncertain"
    cancelled = harness.client.cancel_queued(request["request_id"])
    assert cancelled == {"revoked": True, "reason_code": None}
    assert harness.execution.permit(request["request_id"])["state"] == "revoked"
    with pytest.raises(ExecutionRefused) as refusal, harness.port.claim(request["request_id"]):
        harness.native_calls.append(request["request_id"])
    assert refusal.value.reason_code in {"COMMAND_TERMINAL", "PERMIT_REVOKED"}
    assert harness.native_calls == []


def test_execution_guard_identity_is_nonce_independent():
    key = "sid+session+pid+created+digest"
    assert execution_guard_name(sid="S-1-5-21-1", process_key=key) == execution_guard_name(
        sid="S-1-5-21-1", process_key=key
    )
    assert execution_guard_name(sid="S-1-5-21-1", process_key=key) != execution_guard_name(
        sid="S-1-5-21-1", process_key=key + "x"
    )
    name = execution_guard_name(sid="S-1-5-21-1", process_key=key)
    guard = InstanceGuard(name, timeout_ms=0)
    assert guard.acquire().acquired
    guard.release()
