"""M02: the v4 result contract, late receipts, conflicts and queue fairness (RW-013..RW-020).

Everything here runs against real files, the real state database and the real entry CAS; only the
native call itself is scripted. A late but authentic receipt is settled, a tampered one is refused
and quarantined, a conflict survives the error that reported it, and a completed command can no
longer crowd a pending one out of the scan bound.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(REPO / "tests"))

from test_ipc_v4 import SECRET, Harness, scripted_result  # noqa: E402

from marvd_mcp.ipc_v4 import DispatcherClientV4, ExecutionRefused  # noqa: E402
from marvd_mcp.native_runtime import NativeSession  # noqa: E402
from marvd_mcp.shared.codec import canonical_bytes  # noqa: E402
from marvd_mcp.shared.command_v4 import (  # noqa: E402
    make_receipt_v4,
    parse_command,
    validate_receipt_v4,
)
from marvd_mcp.shared.protocol import InstanceIdentity, ProtocolError  # noqa: E402
from marvd_mcp.state.db import StateConflict  # noqa: E402


class FakeWall:
    """The wall clock the deadlines use; it can jump without consuming the wait budget."""

    def __init__(self, start: float = 1_000_000.0) -> None:
        self.value = start

    def now(self) -> float:
        return self.value

    def advance(self, seconds: float) -> None:
        self.value += float(seconds)


class FakeMono:
    """The monotonic budget the wait uses; only sleeps move it."""

    def __init__(self, start: float = 0.0) -> None:
        self.value = start
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.value

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.value += max(float(seconds), 1e-4)


def _published_envelope(harness, request) -> dict:
    """Publish one command without waiting for it and return the envelope the queue holds."""
    harness.client.trigger = lambda request_id, budget: None  # publish only, never enter
    harness.publish(request, timeout=0.02)
    return json.loads(harness.paths.file("commands", request["request_id"]).read_bytes())


def test_rw_013_the_read_result_is_the_native_payload_not_a_nested_result(tmp_path):
    harness = Harness(tmp_path)
    request = harness.request()
    outcome = harness.publish(request)
    assert outcome["transport_state"] == "responded"
    assert outcome["result"] == {"value": 7}  # the codec payload itself
    assert "operation_result" not in outcome  # no second copy of the whole result
    assert outcome["api_outcome"] == "success"
    assert outcome["native_started"] is True
    assert outcome["receipt_ref"]["request_id"] == request["request_id"]
    assert outcome["transport_meta"]["native_entry_state"] == "returned"
    # A payload that is legitimately false or empty is preserved, never read as "missing".
    falsy = scripted_result(request["request_id"], value=0)
    falsy["result"] = False
    assert (
        DispatcherClientV4.outcome(
            request["request_id"],
            submitted=True,
            reason=None,
            responded=True,
            native_entry_state="returned",
            result=falsy,
        )["result"]
        is False
    )


def test_responded_precondition_failure_retains_native_reason():
    result = DispatcherClientV4.outcome(
        str(uuid4()),
        submitted=True,
        reason=None,
        responded=True,
        native_entry_state="entry_committed",
        result={"api_outcome": "not_called", "reason_code": "DISPATCH_PRECONDITION_FAILED"},
    )
    assert result["reason_code"] == "DISPATCH_PRECONDITION_FAILED"
    assert not result["native_started"]


def test_rw_014_artifacts_survive_the_projection(tmp_path):
    harness = Harness(tmp_path)
    request = harness.request()
    artifacts = [
        {"path": "D:/out/result.zprj", "sha256": "a" * 64, "verification_level": "presence"}
    ]
    parsed = parse_command(
        _published_envelope(harness, request),
        SECRET,
        instance=harness.identity,
        authority_root=harness.authority,
        authorize_entry=False,
    )
    result = scripted_result(request["request_id"])
    result["artifacts"] = artifacts
    receipt = make_receipt_v4(
        parsed,
        result,
        secret=SECRET,
        native_entry_state="returned",
        physical_instance_key=harness.identity.key,
        plugin_nonce=str(harness.identity.plugin_session_nonce),
        document_id="fixture-document",
    )
    validated = validate_receipt_v4(
        receipt,
        parsed,
        secret=SECRET,
        physical_instance_key=harness.identity.key,
        plugin_nonce=str(harness.identity.plugin_session_nonce),
    )
    assert validated["artifacts"] == artifacts
    outcome = DispatcherClientV4.outcome(
        request["request_id"],
        submitted=True,
        reason=None,
        responded=True,
        native_entry_state="returned",
        result=validated["operation_result"],
    )
    assert outcome["artifacts"] == artifacts
    assert validated["operation_result"]["artifacts"] == artifacts


def test_rw_015_a_late_authentic_receipt_is_settled_and_native_is_not_re_run(tmp_path):
    harness = Harness(tmp_path)
    wall, mono = FakeWall(), FakeMono()
    harness.clock = wall.now
    for component in (harness.execution, harness.port, harness.client):
        component.clock = wall.now
    harness.client.monotonic, harness.client.sleep = mono.monotonic, mono.sleep
    request = harness.request()  # deadline = wall now + 600
    entered: list[str] = []

    def trigger(request_id: str, budget: float) -> None:
        with harness.port.claim(request_id) as claimed:
            entered.append(request_id)
            harness.native_calls.append(request_id)
            wall.advance(1000.0)  # the receipt arrives long after the deadline
            harness.port.write_receipt(claimed, scripted_result(request_id))

    harness.client.trigger = trigger
    outcome = harness.publish(request, timeout=5.0)
    assert entered == [request["request_id"]] and harness.native_calls == [request["request_id"]]
    assert outcome["transport_state"] == "responded"
    assert outcome["result"] == {"value": 7}
    # Reading the same command again after the deadline still returns the authentic result, and it
    # never becomes an entry right for a second native call.
    again = harness.client.observe(request["request_id"])
    assert again["transport_state"] == "responded" and again["result"] == {"value": 7}
    assert harness.native_calls == [request["request_id"]]
    with pytest.raises(ExecutionRefused) as refusal, harness.port.claim(request["request_id"]):
        harness.native_calls.append("replay")
    assert refusal.value.reason_code in {"REQUEST_DEADLINE_EXPIRED", "COMMAND_TERMINAL"}
    assert harness.native_calls == [request["request_id"]]
    # The kernel archives completed envelopes on subsequent queue scans.
    # Observation must still authenticate the exact terminal journal without another entry.
    from marvd_mcp.ipc_files import quarantine

    quarantine(harness.paths.quarantine, harness.paths.file("commands", request["request_id"]))
    observed = harness.client.authenticated_request(request["request_id"])
    receipt = harness.client.authenticated_receipt(request["request_id"], expected_request=observed)
    assert receipt["request_id"] == request["request_id"]
    assert harness.client.observe(request["request_id"])["result"] == {"value": 7}
    assert harness.native_calls == [request["request_id"]]


def test_rw_016_a_signed_receipt_that_names_another_scope_is_refused(tmp_path):
    harness = Harness(tmp_path)
    request = harness.request()
    parsed = parse_command(
        _published_envelope(harness, request),
        SECRET,
        instance=harness.identity,
        authority_root=harness.authority,
        authorize_entry=False,
    )
    result = scripted_result(request["request_id"])
    base = make_receipt_v4(
        parsed,
        result,
        secret=SECRET,
        native_entry_state="returned",
        physical_instance_key=harness.identity.key,
        plugin_nonce=str(harness.identity.plugin_session_nonce),
        document_id="fixture-document",
    )
    from marvd_mcp.shared.protocol import signed as _sign

    def resign(payload):
        return _sign({key: value for key, value in payload.items() if key != "signature"}, SECRET)

    for field, value in (
        ("document_id", "another-document"),
        ("physical_instance_key", "0" * 64),
        ("plugin_nonce", str(uuid4())),
    ):
        tampered = resign({**base, field: value})
        with pytest.raises(ProtocolError, match="V4_RECEIPT_CORRELATION_MISMATCH"):
            validate_receipt_v4(
                tampered,
                parsed,
                secret=SECRET,
                physical_instance_key=harness.identity.key,
                plugin_nonce=str(harness.identity.plugin_session_nonce),
            )
    # The outer axes may not disagree with the result they carry, even with a valid signature.
    disagreeing = resign({**base, "api_outcome": "failed"})
    with pytest.raises(ProtocolError, match="V4_RECEIPT_AXES_DISAGREE"):
        validate_receipt_v4(
            disagreeing,
            parsed,
            secret=SECRET,
            physical_instance_key=harness.identity.key,
            plugin_nonce=str(harness.identity.plugin_session_nonce),
        )
    # A receipt that was never written for this command cannot even be placed in the queue.
    from marvd_mcp.ipc_files import publish

    publish(harness.paths.file("receipts", request["request_id"]), disagreeing)
    observed = harness.client.observe(request["request_id"])
    assert observed["transport_state"] == "uncertain"
    assert observed["reason_code"] == "RECEIPT_REJECTED"
    quarantined = list(harness.paths.quarantine.glob("*.rejected"))
    assert quarantined, "a rejected receipt must be preserved, not deleted"
    assert harness.execution.receipt(request["request_id"]) is None


def test_rw_017_a_conflicting_receipt_stays_recorded_after_the_error(tmp_path):
    harness = Harness(tmp_path)
    request = harness.request()
    parsed = parse_command(
        _published_envelope(harness, request),
        SECRET,
        instance=harness.identity,
        authority_root=harness.authority,
        authorize_entry=False,
    )
    result = scripted_result(request["request_id"])
    first = make_receipt_v4(
        parsed,
        result,
        secret=SECRET,
        native_entry_state="returned",
        physical_instance_key=harness.identity.key,
        plugin_nonce=str(harness.identity.plugin_session_nonce),
        document_id="fixture-document",
    )
    harness.execution.finalize_receipt(first, receipt_hash="1" * 64)
    second = make_receipt_v4(
        parsed,
        {**result, "result": {"value": 8}},
        secret=SECRET,
        native_entry_state="returned",
        physical_instance_key=harness.identity.key,
        plugin_nonce=str(harness.identity.plugin_session_nonce),
        document_id="fixture-document",
    )
    with pytest.raises(StateConflict, match="CONFLICTING_TERMINAL"):
        harness.execution.finalize_receipt(second, receipt_hash="2" * 64)
    with harness.execution.database.connection() as db:
        row = db.execute(
            "SELECT conflicting, receipt_hash, receipt_json FROM receipts_v4 WHERE request_id=?",
            (request["request_id"],),
        ).fetchone()
    assert row["conflicting"] == 1  # the audit record survived the raise
    assert row["receipt_hash"] == "1" * 64  # the original terminal is untouched
    assert json.loads(row["receipt_json"])["operation_result"]["result"] == {"value": 7}
    kinds = [event["kind"] for event in harness.execution.events(request["request_id"])]
    assert "conflicting_terminal" in kinds


def test_rw_019_the_wakeup_consumes_part_of_one_timeout_budget(tmp_path):
    harness = Harness(tmp_path)
    wall, mono = FakeWall(), FakeMono()
    harness.client.clock = wall.now
    harness.client.monotonic, harness.client.sleep = mono.monotonic, mono.sleep
    harness.client.trigger = lambda request_id, budget: time.sleep(0.05)  # wake that does nothing
    request = harness.request()
    started = mono.value
    outcome = harness.client.publish(
        request,
        fence_fields=harness.fence_fields(request),
        policy_hash="e" * 64,
        document_id="fixture-document",
        document_generation=3,
        instance_process_key=harness.identity.key,
        plugin_nonce=str(harness.identity.plugin_session_nonce),
        job_id=str(uuid4()),
        step_id="s",
        permit_id=str(uuid4()),
        timeout=0.2,
    )
    assert outcome["transport_state"] == "uncertain"
    assert outcome["native_entry_state"] == "not_entered"
    # One budget for the wakeup and the wait together, not a fresh timeout for each phase.
    assert mono.value - started <= 0.25
    assert sum(mono.sleeps) <= 0.25


def test_rw_020_an_async_return_is_not_promoted_to_a_completion(tmp_path):
    session = object.__new__(NativeSession)
    session.instance = InstanceIdentity(4242, "2030-01-01T00:00:00+00:00", "a" * 64, str(uuid4()))
    session.bridge = object()
    recorded: list[tuple[str, object]] = []

    class Ownership:
        def enter_native_v4(self, *args, **kwargs):
            recorded.append(("enter", kwargs.get("evidence")))

        def finish_native(self, instance_key, *, outcome, evidence=None):
            recorded.append(("finish", outcome))

        def mark_native_unknown(self, instance_key, *, reason_code, evidence=None):
            recorded.append(("unknown", reason_code))

    async_result = {
        "transport_state": "responded",
        "effect_state": "none",
        "postcondition_state": "not_checked",
        "native_entry_state": "async_pending",
        "transport_meta": {"return_kind": "starts_async_job"},
    }
    session._reconcile_v4(
        Ownership(),
        {"request_id": str(uuid4())},
        async_result,
        job_id=str(uuid4()),
        step_id="s",
        permit_id=str(uuid4()),
    )
    assert ("finish", "completed") not in recorded
    assert ("unknown", "NATIVE_ASYNC_PENDING") in recorded
    # A synchronous return with the same axes is still settled normally.
    sync_result = {
        **async_result,
        "effect_state": "applied",
        "postcondition_state": "passed",
        "transport_meta": {"return_kind": "synchronous"},
    }
    session._reconcile_v4(
        Ownership(),
        {"request_id": str(uuid4())},
        sync_result,
        job_id=str(uuid4()),
        step_id="s",
        permit_id=str(uuid4()),
    )
    assert ("finish", "completed") in recorded


def test_rw_018_a_terminal_backlog_cannot_starve_a_pending_command(tmp_path):
    """The kernel selects issued rows from the database, not the first files on disk."""

    harness = Harness(tmp_path)
    pending = harness.request()
    terminal = 0
    for index in range(140):
        request = harness.request()
        request_id = request["request_id"]
        harness.execution.record_command(
            request_id=request_id,
            command_sha256=f"{index:064d}",
            raw_bytes=canonical_bytes({"index": index}),
            instance_process_key=harness.identity.key,
            plugin_nonce=str(harness.identity.plugin_session_nonce),
            job_id=str(uuid4()),
            step_id="s",
            broker_id=harness.broker_id,
            epoch=1,
            permit_id=str(uuid4()),
            policy_hash="e" * 64,
            document_id="fixture-document",
            document_generation=3,
            expires_at=harness.clock() + 600,
        )
        if index < 140:
            harness.execution.enter_native(
                request_id=request_id,
                command_sha256=f"{index:064d}",
                permit_id=harness.execution.permit(request_id)["permit_id"],
                instance_process_key=harness.identity.key,
                plugin_nonce=str(harness.identity.plugin_session_nonce),
                broker_id=harness.broker_id,
                epoch=1,
                job_id=str(uuid4()),
                step_id="s",
                document_generation=3,
                grant_hash="e" * 64,
            )
            harness.execution.finalize_receipt(
                {
                    "request_id": request_id,
                    "command_sha256": f"{index:064d}",
                    "native_entry_state": "returned",
                    "transport_state": "responded",
                    "api_outcome": "success",
                    "effect_state": "applied",
                    "return_kind": "synchronous",
                    "operation_result": {},
                },
                receipt_hash=f"{index:064d}",
            )
            terminal += 1
            # A completed command also leaves its (now terminal) file behind on disk.
            path = harness.paths.file("commands", request_id)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(canonical_bytes({"legacy": index}))
    issued = harness.execution.issued_commands(instance_process_key=harness.identity.key, limit=128)
    harness.execution.record_command(
        request_id=pending["request_id"],
        command_sha256="f" * 64,
        raw_bytes=canonical_bytes({"pending": True}),
        instance_process_key=harness.identity.key,
        plugin_nonce=str(harness.identity.plugin_session_nonce),
        job_id=str(uuid4()),
        step_id="s",
        broker_id=harness.broker_id,
        epoch=1,
        permit_id=str(uuid4()),
        policy_hash="e" * 64,
        document_id="fixture-document",
        document_generation=3,
        expires_at=harness.clock() + 600,
    )
    issued = harness.execution.issued_commands(instance_process_key=harness.identity.key, limit=128)
    assert [row["request_id"] for row in issued] == [pending["request_id"]]
    assert terminal == 140
    # Selecting from the database never returns a terminal command, however full the directory is.
    assert len(issued) == 1
    assert harness.execution.command(pending["request_id"])["state"] == "issued"
    assert all(
        harness.execution.command(row["request_id"])["state"] == "receipted"
        for row in issued
        if row["request_id"] != pending["request_id"]
    )


@pytest.mark.parametrize(
    "effects,expected", [(["scene_read"], "completed"), (["scene_read", "scene_write"], "unknown")]
)
def test_a_returned_read_with_a_failed_observation_is_not_an_unknown_effect(effects, expected):
    """r40: an empty cloth read returned with effect none; only a read-only binding settles it."""
    session = object.__new__(NativeSession)
    session.instance = InstanceIdentity(4242, "2030-01-01T00:00:00+00:00", "a" * 64, str(uuid4()))
    session.bridge = SimpleNamespace(
        bindings={"api.utility_api.GetClothPositions": {"effects": effects}}
    )
    recorded = []

    class Ownership:
        def enter_native_v4(self, *args, **kwargs):
            recorded.append(("enter", None))

        def finish_native(self, instance_key, *, outcome, evidence=None):
            recorded.append(("finish", outcome))

        def mark_native_unknown(self, instance_key, *, reason_code, evidence=None):
            recorded.append(("unknown", reason_code))

    result = {
        "transport_state": "responded",
        "effect_state": "none",
        "api_outcome": "success",
        "postcondition_state": "failed",
        "native_entry_state": "returned",
        "transport_meta": {"return_kind": "synchronous"},
    }
    session._reconcile_v4(
        Ownership(),
        {"request_id": str(uuid4())},
        result,
        job_id=str(uuid4()),
        step_id="api.utility_api.GetClothPositions",
        permit_id=str(uuid4()),
    )
    assert ("finish", expected) in recorded
