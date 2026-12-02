"""Real v4 signatures/stores/guards; scripted dispatcher refusals, never live MD/state."""

from __future__ import annotations

import copy
import hashlib
import time
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from test_ipc_v4 import SECRET, Harness

from marvd_mcp.broker.no_entry_settlement import (
    NoEntrySettlementBlocked,
    reconcile_no_entry_receipts,
    settle_live_no_entry,
)
from marvd_mcp.broker.ownership import OwnershipStore
from marvd_mcp.broker.store import JobStore
from marvd_mcp.native_runtime import NativeSession
from marvd_mcp.shared.codec import canonical_bytes
from marvd_mcp.shared.protocol import signed


class RefusalHarness(Harness):
    def __init__(self, root, *, authority=None):
        super().__init__(root, authority=authority)
        self.store = JobStore(Path(self.authority))
        self.ownership = OwnershipStore(self.store)
        self.ownership.claim_leadership(
            self.identity.key, broker_instance_id=self.broker_id, epoch=1
        )
        self.job_id = self.store.submit("domain.read", {"owned_fixture": True})["job_id"]
        self.store.claim_next()
        self.results = {}
        self.client.trigger = self.refuse

    def refuse(self, request_id, budget):
        with self.port.claim(request_id) as claimed:
            result = {
                "protocol_version": 3,
                "request_id": request_id,
                "transport_state": "responded",
                "api_outcome": "not_called",
                "postcondition_state": "not_checked",
                "effect_state": "none",
                "native_started": False,
                "reason_code": "CAPABILITY_NOT_APPROVED",
                "result": None,
                "evidence_origin": "host_observation",
                "artifacts": [],
            }
            self.port.write_receipt(claimed, result, native_entry_state="entry_committed")

    def reject(self, *, old_projection=False):
        request = self.request()
        fields = {
            "job_id": self.job_id,
            "step_id": "step-" + request["request_id"],
            "permit_id": str(uuid4()),
        }
        result = self.publish(request, fence_fields=fields)
        self.results[request["request_id"]] = result
        if old_projection:
            self.ownership.enter_native_v4(
                self.identity.key,
                **fields,
                command_sha256=self.execution.command(request["request_id"])["command_sha256"],
                entered_at=time.time(),
            )
            self.ownership.finish_native(
                self.identity.key,
                outcome="unknown",
                evidence={
                    "request_id": request["request_id"],
                    "permit_id": fields["permit_id"],
                    "effect_state": "none",
                },
            )
        return request, result, fields

    def fail_job(self):
        return self.store.transition(
            self.job_id,
            "failed",
            result={
                "reason_code": "CAPABILITY_NOT_APPROVED",
                "operations": list(self.results.values()),
            },
        )

    def repair(self, ids=None):
        return reconcile_no_entry_receipts(
            client=self.client,
            ownership=self.ownership,
            request_ids=list(self.results) if ids is None else ids,
        )

    def mutate_receipt(self, request_id, change, *, resign=True):
        """Corrupt isolated fixture evidence, optionally signing an invalid typed/scope payload."""
        stored = self.execution.receipt(request_id)
        receipt = copy.deepcopy(stored["receipt"])
        change(receipt)
        if resign:
            receipt = signed(receipt, SECRET)
        raw = canonical_bytes(receipt)
        sha = hashlib.sha256(raw).hexdigest()
        self.paths.file("receipts", request_id).write_bytes(raw)
        with self.database.transaction() as db:
            db.execute(
                "UPDATE receipts_v4 SET receipt_json=?, receipt_hash=?, api_outcome=?, "
                "effect_state=? WHERE request_id=?",
                (raw.decode(), sha, receipt["api_outcome"], receipt["effect_state"], request_id),
            )
            db.execute(
                "UPDATE commands_v4 SET receipt_hash=?, native_return_kind=? WHERE request_id=?",
                (sha, receipt["return_kind"], request_id),
            )


def test_four_authenticated_refusals_settle_old_slot_but_preserve_failure_and_trust(tmp_path):
    h = RefusalHarness(tmp_path)
    for _ in range(4):
        h.reject(old_projection=True)
    job_before = h.fail_job()
    state_before = h.ownership.state(h.identity.key)
    event_count = len(h.store.events(h.job_id))
    command_events = {rid: h.execution.events(rid) for rid in h.results}
    result = h.repair()
    after = h.ownership.state(h.identity.key)
    assert result["status"] == "settled" and after["native_state"] == "idle"
    assert after["document_trust"] == state_before["document_trust"] == "recovery_required"
    assert after["document_reason"] == state_before["document_reason"]
    assert h.store.status(h.job_id) == job_before and len(h.store.events(h.job_id)) == event_count
    assert {rid: h.execution.events(rid) for rid in h.results} == command_events
    assert h.native_calls == []
    ownership_events = h.ownership.events(h.identity.key)
    assert h.repair()["status"] == "already_idle"
    assert h.ownership.events(h.identity.key) == ownership_events


def test_future_native_session_projection_keeps_original_no_call_and_document_trust(tmp_path):
    h = RefusalHarness(tmp_path)
    request, result, fields = h.reject()
    before_result = copy.deepcopy(result)
    before = h.ownership.state(h.identity.key)
    session = object.__new__(NativeSession)
    session.instance = h.identity
    session.bridge = SimpleNamespace(database=h.database)
    session._reconcile_v4(h.ownership, request, result, dispatcher=h.client, **fields)
    after = h.ownership.state(h.identity.key)
    assert after["native_state"] == "idle" and after["document_trust"] == before["document_trust"]
    assert after["document_reason"] == before["document_reason"]
    assert result == before_result and result["api_outcome"] == "not_called"
    assert h.store.status(h.job_id)["state"] == "running"


@pytest.mark.parametrize("value", [None, 0, 1, "false", "", True])
def test_signed_falsey_or_contradictory_native_started_cannot_settle(tmp_path, value):
    h = RefusalHarness(tmp_path)
    request, _, _ = h.reject(old_projection=True)
    h.fail_job()
    before = h.ownership.state(h.identity.key)
    h.mutate_receipt(
        request["request_id"], lambda r: r["operation_result"].update(native_started=value)
    )
    with pytest.raises(ValueError):
        h.repair()
    assert h.ownership.state(h.identity.key) == before


@pytest.mark.parametrize(
    "axis,value",
    [
        ("effect_state", "partial"),
        ("effect_state", "unknown"),
        ("return_kind", "starts_async_job"),
        ("return_kind", "persistent_mode"),
        ("native_entry_state", "async_pending"),
        ("transport_state", "uncertain"),
    ],
)
def test_signed_nonfinal_or_effectful_answers_stay_unknown(tmp_path, axis, value):
    h = RefusalHarness(tmp_path)
    request, _, _ = h.reject(old_projection=True)
    h.fail_job()
    before = h.ownership.state(h.identity.key)

    def change(receipt):
        receipt[axis] = value
        if axis in receipt["operation_result"]:
            receipt["operation_result"][axis] = value

    h.mutate_receipt(request["request_id"], change)
    with pytest.raises(ValueError):
        h.repair()
    assert h.ownership.state(h.identity.key) == before


@pytest.mark.parametrize(
    "field,value",
    [
        pytest.param("job_id", str(uuid4()), id="wrong-job"),
        ("epoch", 2),
        pytest.param("plugin_nonce", str(uuid4()), id="wrong-plugin-nonce"),
        ("physical_instance_key", "b" * 64),
        pytest.param("permit_id", str(uuid4()), id="wrong-permit"),
    ],
)
def test_correctly_signed_wrong_scope_is_refused(tmp_path, field, value):
    h = RefusalHarness(tmp_path)
    request, _, _ = h.reject(old_projection=True)
    h.fail_job()
    before = h.ownership.state(h.identity.key)
    h.mutate_receipt(request["request_id"], lambda r: r.update({field: value}))
    with pytest.raises(ValueError):
        h.repair()
    assert h.ownership.state(h.identity.key) == before


@pytest.mark.parametrize("signature", [None, "0" * 64])
def test_unsigned_or_bad_signature_never_changes_slot(tmp_path, signature):
    h = RefusalHarness(tmp_path)
    request, _, _ = h.reject(old_projection=True)
    h.fail_job()
    before = h.ownership.state(h.identity.key)
    h.mutate_receipt(request["request_id"], lambda r: r.update(signature=signature), resign=False)
    with pytest.raises(ValueError):
        h.repair()
    assert h.ownership.state(h.identity.key) == before


@pytest.mark.parametrize(
    "field,value", [("native_started", 0), ("transport_state", "uncertain"), ("receipt_ref", None)]
)
def test_falsey_or_unbound_projection_does_not_bypass_raw_proof(tmp_path, field, value):
    h = RefusalHarness(tmp_path)
    request, result, fields = h.reject()
    forged = {**result, field: value}
    with pytest.raises(NoEntrySettlementBlocked):
        settle_live_no_entry(client=h.client, ownership=h.ownership, result=forged, **fields)
    session = object.__new__(NativeSession)
    session.instance = h.identity
    session.bridge = SimpleNamespace(database=h.database)
    session._reconcile_v4(h.ownership, request, forged, dispatcher=h.client, **fields)
    assert h.ownership.state(h.identity.key)["native_state"] == "unknown"


def test_prior_unknown_mutation_cannot_be_cleared_by_later_refusal(tmp_path):
    h = RefusalHarness(tmp_path)
    prior, _, _ = h.reject(old_projection=True)
    h.client.trigger = lambda *_: None
    mutation = h.request()
    h.publish(mutation, timeout=0.01)
    h.client.trigger = h.refuse
    h.reject(old_projection=True)
    h.fail_job()
    before = h.ownership.state(h.identity.key)
    with pytest.raises(NoEntrySettlementBlocked, match="V4_COMMAND_UNSETTLED"):
        h.repair()
    assert h.ownership.state(h.identity.key) == before


def test_live_path_cannot_clear_a_prior_unknown_slot(tmp_path):
    h = RefusalHarness(tmp_path)
    h.reject(old_projection=True)
    request, result, fields = h.reject()
    before = h.ownership.state(h.identity.key)
    session = object.__new__(NativeSession)
    session.instance = h.identity
    session.bridge = SimpleNamespace(database=h.database)
    session._reconcile_v4(h.ownership, request, result, dispatcher=h.client, **fields)
    assert h.ownership.state(h.identity.key) == before


def test_live_broker_requires_terminal_jobs_and_quiescent_store(tmp_path):
    h = RefusalHarness(tmp_path)
    h.reject(old_projection=True)
    with pytest.raises(NoEntrySettlementBlocked, match="JOB_NOT_TERMINAL"):
        h.repair()
    h.fail_job()
    h.store.submit("domain.read", {"another": "queued"})
    with pytest.raises(NoEntrySettlementBlocked, match="BROKER_NOT_QUIESCENT"):
        h.repair()


def test_wrong_current_owner_and_step_refuse_live_settlement(tmp_path):
    h = RefusalHarness(tmp_path)
    _, result, fields = h.reject()
    with pytest.raises(NoEntrySettlementBlocked, match="LIVE_REQUEST_SCOPE_MISMATCH"):
        settle_live_no_entry(
            client=h.client, ownership=h.ownership, result=result, **{**fields, "step_id": "wrong"}
        )
    h.client.epoch = 2
    with pytest.raises(NoEntrySettlementBlocked, match="CURRENT_OWNER_SCOPE_MISMATCH"):
        settle_live_no_entry(client=h.client, ownership=h.ownership, result=result, **fields)


def test_unsettled_v3_row_prevents_recovery(tmp_path):
    h = RefusalHarness(tmp_path)
    h.reject(old_projection=True)
    h.fail_job()
    with h.database.transaction() as db:
        db.execute(
            "INSERT INTO requests(id,instance_key,owner_token,prepared_action_id,payload,"
            "state,updated_at) "
            "VALUES(?,?,?,?,?,'unknown',?)",
            (str(uuid4()), h.identity.key, str(uuid4()), str(uuid4()), b'{}', time.time()),
        )
    with pytest.raises(NoEntrySettlementBlocked, match="LEGACY_UNSETTLED"):
        h.repair()
