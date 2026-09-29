"""Orphan adoption and reconciliation keep every surviving row (R2 / LR02-LR08 shapes)."""

from __future__ import annotations

import threading
import time
from uuid import uuid4

import pytest

from marvd_mcp.broker import JobStore
from marvd_mcp.broker.ownership import OwnershipStore, VerifiedResolutionProof
from marvd_mcp.broker.recovery import (
    RecoveryBlocked,
    apply_recovery,
    classify_outcome,
    plan_recovery,
)
from marvd_mcp.ipc_v3 import DispatcherClientV3, DispatcherPortV3, QueuePaths, _publish
from marvd_mcp.shared.fence import InstanceGuard
from marvd_mcp.shared.protocol import InstanceIdentity, iso_time, make_receipt
from marvd_mcp.state import InstanceBusy, InstanceCoordinator, PreparedActionStore, StateDatabase

BROKER = str(uuid4())


def trust_with_resolution(
    ownership,
    instance_key,
    *,
    classification="no_native_permit",
    settled_requests=(),
    guard_abandoned=False,
):
    """Promote document trust the way recovery does: a recorded resolution plus a typed proof.

    A nonempty dict is not evidence any more (CD-029); this helper records the resolution first so
    the proof can be verified against persisted broker state.
    """
    resolution = ownership.record_resolution(
        instance_key,
        "orphan_adopted",
        detail={
            "classification": classification,
            "epoch": 1,
            "guard_abandoned": guard_abandoned,
            "unsettled_before": list(settled_requests),
        },
    )
    proof = VerifiedResolutionProof(
        resolution_id=resolution["resolution_id"],
        classification=classification,
        settled_requests=tuple(settled_requests),
        guard_abandoned=guard_abandoned,
    )
    return ownership.set_document_trust(
        instance_key, "trusted", reason=classification, evidence=proof
    )


class Clock:
    def __init__(self):
        self.now = 2_000_000_000.0

    def __call__(self):
        return self.now


@pytest.fixture
def instance(tmp_path):
    """One live v3 instance: state DB, queue, writer claim and prepared-action store."""
    clock = Clock()
    identity = InstanceIdentity(101, "2030-01-01T00:00:00+00:00", "a" * 64, str(uuid4()))
    db = StateDatabase(tmp_path / "v3" / "state.sqlite3", clock=clock)
    coordinator = InstanceCoordinator(db)
    actions = PreparedActionStore(db)
    paths = QueuePaths(tmp_path / "v3" / "queue", identity)
    secret = b"recovery-fixture-key"
    session = str(uuid4())
    owner = coordinator.claim_instance(identity, session)
    port = DispatcherPortV3(
        paths,
        coordinator,
        secret=secret,
        clock=clock,
        config_sha256="b" * 64,
        contract_sha256="c" * 64,
    )
    store = JobStore(tmp_path / "broker")
    ownership = OwnershipStore(store)
    return {
        "clock": clock,
        "identity": identity,
        "coordinator": coordinator,
        "actions": actions,
        "session": session,
        "paths": paths,
        "secret": secret,
        "owner": owner,
        "port": port,
        "store": store,
        "ownership": ownership,
    }


def publish(instance):
    clock, identity, actions, secret = (
        instance["clock"],
        instance["identity"],
        instance["actions"],
        instance["secret"],
    )
    action = actions.prepare_action(
        instance=identity,
        document_id="managed-document",
        session_id=instance["session"],
        transaction_id=str(uuid4()),
        operation={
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
    )
    action = actions.authorize_action(
        action.id,
        action_hash=action.action_hash,
        instance=identity,
        document_id="managed-document",
        approval_id=str(uuid4()),
        approval_basis="local_policy",
    )
    request = action.request(deadline_at=iso_time(clock() + 10), secret=secret)
    assert actions.claim_action(
        action.id,
        action_hash=action.action_hash,
        approval_id=action.approval_id,
        instance=identity,
        document_id="managed-document",
    )
    assert instance["coordinator"].register_ready(request, instance["owner"])
    assert instance["coordinator"].transition(
        request["request_id"],
        instance=identity,
        expected="ready",
        state="dispatching",
        owner_token=instance["owner"],
    )
    _publish(instance["paths"].file("inbox", request["request_id"]), request)
    return request


def result(request, *, started=True):
    return {
        "protocol_version": 3,
        "request_id": request["request_id"],
        "transport_state": "responded",
        "api_outcome": "success" if started else "not_called",
        "postcondition_state": "passed",
        "effect_state": "applied" if started else "none",
        "native_started": started,
        "reason_code": None,
        "result": None,
        "evidence_origin": "synthetic",
        "artifacts": [],
    }


def plan(instance, **kwargs):
    return plan_recovery(
        instance["identity"].key,
        coordinator=instance["coordinator"],
        store=instance["store"],
        ownership=instance["ownership"],
        paths=instance["paths"],
        **kwargs,
    )


def adopt(instance, recovery_plan, **kwargs):
    return apply_recovery(
        recovery_plan,
        coordinator=instance["coordinator"],
        store=instance["store"],
        ownership=instance["ownership"],
        broker_instance_id=BROKER,
        paths=instance["paths"],
        **kwargs,
    )


def rows(instance):
    with instance["coordinator"].database.connection() as db:
        db.execute("BEGIN")
        return {
            "writers": [dict(row) for row in db.execute("SELECT * FROM writers")],
            "requests": [dict(row) for row in db.execute("SELECT * FROM requests")],
            "journal": [dict(row) for row in db.execute("SELECT * FROM journal ORDER BY sequence")],
            "retired": [dict(row) for row in db.execute("SELECT * FROM retired_instances")],
        }


def test_live_writer_is_not_adopted(instance):
    plan_ = plan(instance)
    assert plan_.classification == "no_action" and plan_.writer_present is True
    assert (
        apply_recovery(
            plan_,
            coordinator=instance["coordinator"],
            store=instance["store"],
            ownership=instance["ownership"],
            broker_instance_id=BROKER,
        )["status"]
        == "no_action"
    )
    assert rows(instance)["writers"] and not rows(instance)["retired"]


def test_empty_orphan_is_adopted_and_every_row_survives(instance):
    request = publish(instance)
    instance["port"].claim_request(request["request_id"])
    # Settle the journal honestly, then quarantine the writer like a died broker would.
    assert (
        instance["port"].write_result(request["request_id"], result(request, started=False))
        is not None
    )
    instance["coordinator"].reconcile_receipt(
        make_receipt(request, result(request, started=False), instance["secret"]),
        secret=instance["secret"],
    )
    with instance["coordinator"].database.transaction() as db:
        db.execute(
            "UPDATE writers SET recovery_required=1 WHERE instance_key=?",
            (instance["identity"].key,),
        )
    before = rows(instance)
    plan_ = plan(instance)
    assert plan_.classification == "empty_orphan" and plan_.adoptable is True
    outcome = adopt(instance, plan_)
    assert outcome["status"] == "adopted" and outcome["epoch"] == 1
    assert outcome["document_trust"] == "trusted" and outcome["native_calls"] == 0
    after = rows(instance)
    assert after["requests"] == before["requests"]  # no request row was touched
    assert after["journal"] == before["journal"]  # no journal rewrite
    assert after["writers"] == []  # the identity was retired, not edited
    assert after["retired"][0]["instance_key"] == instance["identity"].key
    assert (
        instance["ownership"].resolutions(instance["identity"].key)[0]["kind"] == "orphan_adopted"
    )
    # The same MD process can continue under a fresh plugin session identity.
    fresh = InstanceIdentity(101, "2030-01-01T00:00:00+00:00", "a" * 64, str(uuid4()))
    assert instance["coordinator"].claim_instance(fresh, str(uuid4()))


def test_unfenced_unsettled_work_needs_an_operator_decision(instance):
    publish(instance)
    plan_ = plan(instance)
    assert plan_.classification == "legacy_effect_unknown"
    with pytest.raises(RecoveryBlocked) as blocked:
        adopt(instance, plan_)
    assert blocked.value.reason_code == "LEGACY_EFFECT_UNKNOWN"
    assert rows(instance)["writers"]  # nothing was released silently
    before = rows(instance)["requests"][0]
    outcome = adopt(
        instance,
        plan_,
        operator_decision={"decision_id": str(uuid4()), "reason_code": "OPERATOR_RESOLUTION"},
    )
    assert outcome["status"] == "sealed" and outcome["promotion"] == "none"
    assert outcome["settled_without_effect"] == []  # never promoted to no-effect
    settled = rows(instance)["requests"][0]
    assert settled["state"] == before["state"]  # the row is preserved
    assert settled["reason_code"] == before["reason_code"]
    assert settled["native_started"] == 0
    assert outcome["document_trust"] == "recovery_required"
    assert outcome["retirement"] is None
    assert rows(instance)["retired"] == []  # sealed: nothing is released
    assert rows(instance)["writers"]  # the quarantined writer stays


def test_an_unjoinable_v3_permit_never_proves_non_execution(instance):
    """A permit without an exact request join cannot settle any request (N04 CD-031)."""
    publish(instance)
    ownership = instance["ownership"]
    ownership.claim_leadership(instance["identity"].key, broker_instance_id=BROKER, epoch=1)
    trust_with_resolution(ownership, instance["identity"].key)
    ownership.issue_permit(instance["identity"].key, job_id="job-1")  # never consumed
    plan_ = plan(instance)
    assert plan_.classification == "legacy_effect_unknown"
    assert plan_.unconsumed_permits and plan_.no_effect == ()
    assert [row["classification"] for row in plan_.evidence] == ["legacy_unknown"]
    with pytest.raises(RecoveryBlocked) as blocked:
        adopt(instance, plan_)
    assert blocked.value.reason_code == "LEGACY_EFFECT_UNKNOWN"
    assert rows(instance)["requests"][0]["state"] != "cancelled"


def test_recovery_waits_while_the_native_guard_is_held(instance):
    publish(instance)
    with instance["coordinator"].database.transaction() as db:
        db.execute("UPDATE writers SET recovery_required=1")
    # The guard is held from another thread, because a Windows mutex is owned per thread.
    held, release = {}, threading.Event()

    def hold():
        guard = InstanceGuard.for_instance(instance["identity"], timeout_ms=0)
        held["result"] = guard.acquire()
        release.wait(30)
        guard.release()

    holder = threading.Thread(target=hold)
    holder.start()
    for _ in range(200):
        if held:
            break
        time.sleep(0.01)
    assert held["result"].acquired
    try:
        plan_ = plan(instance)
        assert plan_.classification == "native_in_progress" and plan_.guard_free is False
        with pytest.raises(RecoveryBlocked) as blocked:
            adopt(instance, plan_, guard_timeout_ms=200)
        assert blocked.value.reason_code == "NATIVE_IN_PROGRESS"
        assert rows(instance)["writers"]
    finally:
        release.set()
        holder.join(10)


def test_effect_unresolved_keeps_the_original_and_blocks_mutation(instance):
    request = publish(instance)
    port = instance["port"]
    port.claim_request(request["request_id"])
    port.mark_native_started(request["request_id"])
    instance["coordinator"].mark_unknown(request["request_id"], reason_code="REQUEST_UNCERTAIN")
    plan_ = plan(instance)
    assert plan_.classification == "effect_unresolved"
    assert plan_.native_started == (request["request_id"],)
    with pytest.raises(RecoveryBlocked) as blocked:
        adopt(instance, plan_)
    assert blocked.value.reason_code == "EFFECT_UNRESOLVED"
    outcome = adopt(
        instance,
        plan_,
        operator_decision={"decision_id": str(uuid4()), "reason_code": "OPERATOR_KEEP_UNKNOWN"},
    )
    assert outcome["status"] == "blocked" and outcome["writer_retired"] is False
    assert rows(instance)["requests"][0]["receipt"] is None
    assert rows(instance)["writers"]  # quarantine stays until evidence exists


def test_late_receipt_reconciles_without_native_replay(instance):
    request = publish(instance)
    port, coordinator, paths = instance["port"], instance["coordinator"], instance["paths"]
    port.claim_request(request["request_id"])
    port.mark_native_started(request["request_id"])
    coordinator.mark_unknown(request["request_id"], reason_code="REQUEST_UNCERTAIN")
    _publish(
        paths.file("responses", request["request_id"]),
        make_receipt(request, result(request), instance["secret"]),
    )
    plan_ = plan(instance)
    assert plan_.classification == "late_receipt"
    client = DispatcherClientV3(
        paths,
        coordinator,
        secret=instance["secret"],
        trigger=lambda *_: pytest.fail("native replay attempted"),
        clock=instance["clock"],
        monotonic=time.monotonic,
        sleep=time.sleep,
    )
    outcome = adopt(instance, plan_, reconcile=client.reconcile_request)
    assert outcome["status"] == "adopted"
    settled = rows(instance)["requests"][0]
    assert settled["state"] == "responded" and settled["receipt"] is not None
    assert rows(instance)["writers"] == [] and rows(instance)["retired"]


def test_outcome_classification_separates_value_and_document_failures():
    # LR07: a reviewed zero-effect getter that could not be decoded is a value failure.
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
    assert value_failure == {
        "classification": "value_failure",
        "document_trust": None,
        "native_slot": "idle",
        "reason_code": "VALUE_DECODE_FAILED",
    }
    # LR08: a mutation whose postcondition failed keeps the document untrusted.
    postcondition = classify_outcome(
        {
            "native_started": True,
            "api_outcome": "success",
            "postcondition_state": "failed",
            "effect_state": "applied",
            "reason_code": "READBACK_MISMATCH",
        },
        zero_effect_reviewed=False,
    )
    assert postcondition["classification"] == "mutation_postcondition_failed"
    assert postcondition["document_trust"] == "recovery_required"
    assert (
        classify_outcome({"native_started": False}, zero_effect_reviewed=True)["document_trust"]
        is None
    )
    assert (
        classify_outcome(
            {"native_started": True, "effect_state": "unknown"}, zero_effect_reviewed=False
        )["native_slot"]
        == "unknown"
    )


def test_an_unknown_effect_cannot_be_unlocked_by_release_or_rollback(instance):
    """Rollback discipline (R7): unknown work stays unknown until new evidence resolves it.

    Neither the owner-token release path nor the token-less orphan retirement may clear it, and the
    broker-side ownership gate keeps refusing a trust upgrade without evidence.
    """
    request = publish(instance)
    port, coordinator = instance["port"], instance["coordinator"]
    port.claim_request(request["request_id"])
    port.mark_native_started(request["request_id"])
    coordinator.mark_unknown(request["request_id"], reason_code="EFFECT_UNRESOLVED")
    assert rows(instance)["requests"][0]["state"] == "unknown"
    assert rows(instance)["writers"][0]["recovery_required"] == 1

    # A token-holding client cannot release it, even with an acknowledgement id.
    with pytest.raises(InstanceBusy):
        coordinator.release_instance(
            instance["identity"], instance["owner"], recovery_acknowledgement=str(uuid4())
        )
    # A token-less retirement cannot either: the unsettled journal is the blocker.
    with pytest.raises(InstanceBusy):
        coordinator.retire_orphan(
            instance["identity"].key, resolution_id=str(uuid4()), reason_code="ROLLBACK_ATTEMPT"
        )

    ownership = instance["ownership"]
    ownership.claim_leadership(
        instance["identity"].key,
        broker_instance_id=BROKER,
        epoch=1,
        recovery={"classification": "effect_unresolved"},
    )
    ownership.mark_native_unknown(instance["identity"].key, reason_code="EFFECT_UNRESOLVED")
    assert ownership.state(instance["identity"].key)["document_trust"] == "recovery_required"
    with pytest.raises(Exception) as refusal:
        ownership.issue_permit(instance["identity"].key, job_id="job-after-unknown")
    assert "TRUST" in str(refusal.value)
    # A rollback-style trust upgrade still needs evidence; only then may work continue.
    with pytest.raises(Exception) as upgrade:
        ownership.set_document_trust(instance["identity"].key, "trusted", reason="rollback")
    assert "EVIDENCE" in str(upgrade.value)
    state = trust_with_resolution(ownership, instance["identity"].key)
    assert state["document_trust"] == "trusted"
    assert rows(instance)["requests"][0]["state"] == "unknown"  # the request itself stays unknown
