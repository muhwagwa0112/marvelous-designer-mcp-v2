"""N04: per-request recovery evidence, legacy sealing and evidence-based closure (CD-030..CD-036).

Everything here runs against real files, the real v4 execution tables and the real Windows mutex;
no MD process is contacted and no native call is made.
"""

from __future__ import annotations

import hashlib
import sys
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from marvd_mcp.broker.ownership import OwnershipStore, VerifiedResolutionProof  # noqa: E402
from marvd_mcp.broker.recovery import (  # noqa: E402
    RecoveryBlocked,
    apply_recovery,
    plan_recovery,
)
from marvd_mcp.broker.store import JobStore  # noqa: E402
from marvd_mcp.shared.protocol import InstanceIdentity  # noqa: E402
from marvd_mcp.state import InstanceCoordinator, PreparedActionStore, StateDatabase  # noqa: E402
from marvd_mcp.state.execution import ExecutionStore  # noqa: E402

SECRET = b"recovery-proof-v4-test-secret-32b"
BROKER = str(uuid.uuid4())


class Harness:
    def __init__(self, tmp_path):
        self.clock = time.time
        self.identity = InstanceIdentity(
            23456, "2026-09-22T00:00:00+00:00", "d" * 64, str(uuid.uuid4())
        )
        self.database = StateDatabase(
            tmp_path / "state" / "v3" / "state-v3.sqlite3", clock=self.clock
        )
        self.coordinator = InstanceCoordinator(self.database)
        self.actions = PreparedActionStore(self.database)
        self.execution = ExecutionStore(self.database, clock=self.clock)
        self.session = str(uuid.uuid4())
        self.token = self.coordinator.claim_instance(self.identity, self.session, lease_seconds=60)
        self.store = JobStore(tmp_path / "authority")
        self.ownership = OwnershipStore(self.store)
        self.ownership.claim_leadership(self.identity.key, broker_instance_id=BROKER, epoch=1)
        self.job_id = str(uuid.uuid4())

    # -- request/command fixtures -------------------------------------------
    def request(self, *, operation: dict | None = None):
        action = self.actions.prepare_action(
            instance=self.identity,
            document_id="managed-document",
            session_id=self.session,
            transaction_id=str(uuid.uuid4()),
            operation=operation
            or {
                "kind": "api",
                "capability_id": "test.rename",
                "module": "PatternAPI",
                "function": "SetPatternName",
                "workflow": None,
                "args": [0, "new"],
                "kwargs": {},
            },
            outputs=[],
            destination=None,
            plan_sha256="d" * 64,
            config_sha256="b" * 64,
            contract_sha256="c" * 64,
            ttl=120,
        )
        approval = str(uuid.uuid4())
        self.actions.authorize_action(
            action.id,
            action_hash=action.action_hash,
            instance=self.identity,
            document_id="managed-document",
            approval_id=approval,
            approval_basis="local_policy",
        )
        assert self.actions.claim_action(
            action.id,
            action_hash=action.action_hash,
            approval_id=approval,
            instance=self.identity,
            document_id="managed-document",
        )
        request = action.request(
            deadline_at=(datetime.now(UTC) + timedelta(seconds=60)).isoformat(), secret=SECRET
        )
        assert self.coordinator.register_ready(request, self.token)
        assert self.coordinator.transition(
            request["request_id"],
            instance=self.identity,
            expected="ready",
            state="dispatching",
            owner_token=self.token,
        )
        return request

    def raw_request(self, *, state: str = "dispatching", native_started: int = 0) -> str:
        """A journal row that predates this recovery session (fixture state, no live owner)."""
        request_id = str(uuid.uuid4())
        with self.database.transaction() as db:
            db.execute(
                "INSERT INTO requests(id, instance_key, owner_token, prepared_action_id, payload, "
                "state, native_started, receipt, reason_code, updated_at) "
                "VALUES(?,?,?,?,?,?,?,NULL,NULL,?)",
                (
                    request_id,
                    self.identity.key,
                    self.token,
                    str(uuid.uuid4()),
                    b"{}",
                    state,
                    int(native_started),
                    self.clock(),
                ),
            )
            db.execute(
                "INSERT INTO journal(request_id, state, recorded_at, reason_code) "
                "VALUES(?,?,?,NULL)",
                (request_id, state, self.clock()),
            )
        return request_id

    def v4_command(
        self, request_id: str, *, permit_id: str | None = None, command_sha256: str | None = None
    ) -> dict:
        return self.execution.record_command(
            request_id=request_id,
            command_sha256=command_sha256 or digest64(request_id),
            raw_bytes=b"{}",
            instance_process_key=self.identity.key,
            plugin_nonce=self.identity.plugin_session_nonce,
            job_id=self.job_id,
            step_id="step",
            broker_id=BROKER,
            epoch=1,
            permit_id=permit_id or str(uuid.uuid4()),
            policy_hash="e" * 64,
            document_id="managed-document",
            document_generation=1,
            expires_at=time.time() + 60,
        )

    def v4_receipt(self, request_id: str) -> dict:
        receipt = {
            "protocol_version": 4,
            "request_id": request_id,
            "command_sha256": digest64(request_id),
            "permit_id": str(uuid.uuid4()),
            "native_entry_state": "returned",
            "transport_state": "responded",
            "api_outcome": "success",
            "effect_state": "none",
            "return_kind": "synchronous",
            "artifacts": [],
            "operation_result": None,
        }
        self.execution.finalize_receipt(receipt, receipt_hash="f" * 64)
        return receipt

    def settle(self, request_id: str, state: str = "cancelled") -> None:
        with self.database.transaction() as db:
            db.execute("UPDATE requests SET state=? WHERE id=?", (state, request_id))
            db.execute(
                "INSERT INTO journal(request_id, state, recorded_at, reason_code) VALUES(?,?,?,?)",
                (request_id, state, self.clock(), "TEST_SETTLED"),
            )

    def quarantine_writer(self) -> None:
        with self.database.transaction() as db:
            db.execute("UPDATE writers SET recovery_required=1")

    # -- recovery ------------------------------------------------------------
    def plan(self):
        return plan_recovery(
            self.identity.key,
            coordinator=self.coordinator,
            store=self.store,
            ownership=self.ownership,
            paths=None,
        )

    def apply(self, plan, **kwargs):
        return apply_recovery(
            plan,
            coordinator=self.coordinator,
            store=self.store,
            ownership=self.ownership,
            broker_instance_id=BROKER,
            paths=None,
            **kwargs,
        )

    def rows(self, request_id: str) -> dict:
        with self.database.connection() as db:
            db.execute("BEGIN")
            row = db.execute("SELECT * FROM requests WHERE id=?", (request_id,)).fetchone()
        return dict(row)


def digest64(seed: str) -> str:
    import hashlib

    return hashlib.sha256(seed.encode("utf-8")).hexdigest()


@pytest.fixture
def harness(tmp_path):
    return Harness(tmp_path)


def test_cd030_history_never_reclassifies_a_later_request(harness):
    old = harness.raw_request(state="responded", native_started=1)
    current = harness.raw_request()
    plan = harness.plan()
    evidence = {row["request_id"]: row for row in plan.evidence}
    assert evidence[old]["classification"] == "settled"
    assert evidence[current]["classification"] == "legacy_unknown"
    assert plan.native_started == ()  # history is not "started now"
    assert plan.classification == "legacy_effect_unknown"


def test_cd031_only_the_requests_own_permit_is_evidence(harness):
    first = harness.request()
    second = harness.raw_request()
    harness.v4_command(first["request_id"])
    plan = harness.plan()
    evidence = {row["request_id"]: row for row in plan.evidence}
    assert evidence[first["request_id"]]["classification"] == "no_effect"
    assert evidence[second]["classification"] == "legacy_unknown"
    assert plan.no_effect == (first["request_id"],)
    assert plan.classification == "legacy_effect_unknown"  # never a blanket settlement
    outcome = harness.apply(
        plan,
        operator_decision={"decision_id": str(uuid.uuid4()), "reason_code": "OPERATOR_RESOLUTION"},
    )
    assert outcome["status"] == "sealed"
    assert harness.rows(second)["state"] != "cancelled"
    assert harness.rows(first["request_id"])["state"] != "cancelled"


def test_cd031_an_exact_unconsumed_permit_settles_under_the_guard(harness):
    request = harness.request()
    harness.v4_command(request["request_id"])
    harness.quarantine_writer()
    plan = harness.plan()
    assert plan.classification == "no_native_permit"
    outcome = harness.apply(plan)
    assert outcome["status"] == "adopted"
    assert outcome["settled_without_effect"] == [request["request_id"]]
    assert harness.execution.permit(request["request_id"])["state"] == "revoked"
    assert harness.execution.command(request["request_id"])["state"] == "revoked"
    settled = harness.rows(request["request_id"])
    assert settled["state"] == "cancelled"
    assert settled["reason_code"] == "NATIVE_NOT_ENTERED_UNDER_FENCE"
    assert harness.ownership.state(harness.identity.key)["document_trust"] == "trusted"


def test_cd032_a_request_that_entered_after_the_plan_blocks_apply(harness):
    harness.raw_request(state="responded")
    harness.quarantine_writer()
    plan = harness.plan()
    assert plan.classification == "empty_orphan"
    late_id = harness.raw_request()
    harness.v4_command(late_id)
    with pytest.raises(RecoveryBlocked) as blocked:
        harness.apply(plan)
    assert blocked.value.reason_code in {
        "EVIDENCE_CHANGED_UNDER_GUARD",
        "UNSETTLED_AFTER_RECONCILE",
    }
    assert harness.rows(late_id)["state"] == "dispatching"
    assert harness.ownership.state(harness.identity.key)["native_state"] == "idle"


def test_cd033_a_v4_receipt_reconciles_the_projection_without_native(harness):
    request = harness.request()
    harness.v4_receipt(request["request_id"])
    harness.quarantine_writer()
    plan = harness.plan()
    assert plan.classification == "late_receipt"
    assert plan.late_receipts == (request["request_id"],)
    harness.settle(request["request_id"], "responded")

    def reconcile(request_id: str) -> dict:
        assert request_id == request["request_id"]
        return {"request_id": request_id, "native_calls": 0, "projection": "reconciled"}

    outcome = harness.apply(plan, reconcile=reconcile)
    assert outcome["status"] == "adopted"
    assert outcome["native_calls"] == 0
    assert harness.rows(request["request_id"])["state"] == "responded"
    assert harness.execution.receipt(request["request_id"]) is not None


def test_cd034_a_stale_executing_row_with_its_own_receipt_is_closed(harness):
    request = harness.request()
    harness.v4_command(request["request_id"])
    harness.v4_receipt(request["request_id"])
    harness.ownership.enter_native_v4(
        harness.identity.key,
        permit_id=harness.execution.permit(request["request_id"])["permit_id"],
        job_id=harness.job_id,
        step_id="step",
        command_sha256=harness.execution.command(request["request_id"])["command_sha256"],
        entered_at=time.time(),
    )
    assert harness.ownership.state(harness.identity.key)["native_state"] == "executing"
    harness.settle(request["request_id"], "responded")
    harness.quarantine_writer()
    plan = harness.plan()
    assert plan.stale_executing is True
    assert plan.classification == "late_receipt"
    outcome = harness.apply(
        plan, reconcile=lambda request_id: {"request_id": request_id, "native_calls": 0}
    )
    assert outcome["status"] == "adopted"
    assert harness.ownership.state(harness.identity.key)["native_state"] == "idle"


def test_cd034_a_live_instance_blocks_takeover_without_process_death_evidence(harness):
    request = harness.request()
    harness.v4_command(request["request_id"])
    harness.settle(request["request_id"], "responded")
    harness.ownership.enter_native_v4(
        harness.identity.key,
        permit_id=harness.execution.permit(request["request_id"])["permit_id"],
        job_id=harness.job_id,
        step_id="step",
        command_sha256=harness.execution.command(request["request_id"])["command_sha256"],
        entered_at=time.time(),
    )
    harness.quarantine_writer()
    import marvd_mcp.broker.recovery as recovery

    original = recovery._instance_process_alive
    recovery._instance_process_alive = lambda writers: True  # the recorded process is alive
    try:
        plan = harness.plan()
    finally:
        recovery._instance_process_alive = original
    assert plan.stale_executing is True
    assert plan.classification == "native_in_progress"
    assert "OLD_PROCESS_NOT_PROVEN_ENDED" in plan.reason_codes
    with pytest.raises(RecoveryBlocked) as blocked:
        harness.apply(plan)
    assert blocked.value.reason_code in {"NATIVE_IN_PROGRESS", "EVIDENCE_CHANGED_UNDER_GUARD"}


def test_cd036_value_failure_never_promotes_trust(harness):
    from marvd_mcp.broker.recovery import classify_outcome

    value_failure = classify_outcome(
        {
            "native_started": True,
            "api_outcome": "success",
            "postcondition_state": "passed",
            "effect_state": "none",
            "result": None,
        },
        zero_effect_reviewed=True,
    )
    assert value_failure["classification"] == "value_failure"
    assert value_failure["document_trust"] is None
    request = harness.request()
    harness.v4_command(request["request_id"])
    harness.execution.enter_native(
        request_id=request["request_id"],
        command_sha256=harness.execution.command(request["request_id"])["command_sha256"],
        permit_id=harness.execution.permit(request["request_id"])["permit_id"],
        instance_process_key=harness.identity.key,
        plugin_nonce=harness.identity.plugin_session_nonce,
        broker_id=BROKER,
        epoch=1,
        job_id=harness.job_id,
        step_id="step",
        document_generation=1,
        grant_hash="e" * 64,
    )
    plan = harness.plan()
    assert plan.classification == "effect_unresolved"
    with pytest.raises(RecoveryBlocked) as blocked:
        harness.apply(plan)
    assert blocked.value.reason_code == "EFFECT_UNRESOLVED"
    # A proof that names an unknown resolution is refused: nothing here becomes trusted evidence.
    with pytest.raises(Exception) as refusal:
        harness.ownership.set_document_trust(
            harness.identity.key,
            "trusted",
            reason="value failure",
            evidence=VerifiedResolutionProof(
                resolution_id=str(uuid.uuid4()), classification="no_native_permit"
            ),
        )
    assert "TRUST_PROOF" in str(refusal.value)


def _checkpoint(tmp_path, payload: bytes = b"own-checkpoint-bytes") -> Path:
    path = tmp_path / "checkpoints" / "own-1.zprj"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return path


def test_cd037_an_owned_checkpoint_restores_under_a_recovery_grant(tmp_path, harness):
    from marvd_mcp.state.recovery import issue_recovery_grant, restore_owned_fixture

    roots = (tmp_path / "owned",)
    checkpoint = _checkpoint(tmp_path)
    digest = hashlib.sha256(checkpoint.read_bytes()).hexdigest()
    grant = issue_recovery_grant(
        instance_key=harness.identity.key,
        checkpoint_path=checkpoint,
        checkpoint_sha256=digest,
        staging_root=roots[0],
        owned_roots=roots,
    )
    calls: list[str] = []

    def scripted(grant_used):
        calls.append(grant_used.grant_id)
        return {
            "api_outcome": "success",
            "postcondition_state": "passed",
            "effect_state": "applied",
            "readback": {"matches": True, "paths": [str(checkpoint)]},
        }

    outcome = restore_owned_fixture(
        grant=grant,
        restore_call=scripted,
        owned_roots=roots,
        quarantine_root=tmp_path / "quarantine",
    )
    assert outcome["status"] == "restored" and outcome["readback_verified"] is True
    assert outcome["trust_promotion"] == "eligible" and outcome["native_calls"] == 1
    assert calls == [grant.grant_id]
    assert checkpoint.read_bytes() == b"own-checkpoint-bytes"  # original preserved
    resolution = harness.ownership.record_resolution(
        harness.identity.key,
        "orphan_adopted",
        detail={
            "classification": "no_native_permit",
            "guard_abandoned": False,
            "unsettled_before": [],
            "recovery_grant": grant.grant_id,
        },
    )
    proof = VerifiedResolutionProof(
        resolution_id=resolution["resolution_id"], classification="no_native_permit"
    )
    assert harness.ownership.validate_resolution_proof(harness.identity.key, proof)
    assert (
        harness.ownership.set_document_trust(
            harness.identity.key, "trusted", reason="owned fixture restored", evidence=proof
        )["document_trust"]
        == "trusted"
    )


def test_cd038_restore_never_retries_and_quarantines_an_invalid_checkpoint(tmp_path, harness):
    from marvd_mcp.state.recovery import (
        RecoveryGrantRefused,
        issue_recovery_grant,
        restore_owned_fixture,
    )

    roots = (tmp_path / "owned",)
    checkpoint = _checkpoint(tmp_path)
    digest = hashlib.sha256(checkpoint.read_bytes()).hexdigest()
    grant = issue_recovery_grant(
        instance_key=harness.identity.key,
        checkpoint_path=checkpoint,
        checkpoint_sha256=digest,
        staging_root=roots[0],
        owned_roots=roots,
    )
    attempts: list[str] = []

    def guard_busy(grant_used):
        attempts.append(grant_used.grant_id)
        raise RuntimeError("NATIVE_GUARD_HELD")

    blocked = restore_owned_fixture(
        grant=grant,
        restore_call=guard_busy,
        owned_roots=roots,
        quarantine_root=tmp_path / "quarantine",
    )
    assert blocked["status"] == "failed" and blocked["native_calls"] == 0
    assert attempts == [grant.grant_id]  # one attempt, never a retry
    assert checkpoint.is_file()

    checkpoint.write_bytes(b"tampered")
    damaged = restore_owned_fixture(
        grant=grant,
        restore_call=guard_busy,
        owned_roots=roots,
        quarantine_root=tmp_path / "quarantine",
    )
    assert damaged["status"] == "quarantined"
    assert damaged["reason_code"] == "CHECKPOINT_HASH_MISMATCH"
    assert damaged["original_preserved"] is True
    assert (
        damaged["quarantined_path"]
        and Path(damaged["quarantined_path"]).read_bytes() == b"tampered"
    )
    assert checkpoint.is_file()  # the original is never deleted
    with pytest.raises(RecoveryGrantRefused) as refused:
        issue_recovery_grant(
            instance_key=harness.identity.key,
            checkpoint_path=checkpoint,
            checkpoint_sha256=digest,
            staging_root=tmp_path / "outside",
            owned_roots=roots,
        )
    assert str(refused.value) == "STAGING_ROOT_NOT_OWNED"
