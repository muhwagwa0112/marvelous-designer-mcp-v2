"""Ownership states stay separate: leadership, native slot, document trust, workflow (R2)."""

import uuid

import pytest

from marvd_mcp.broker import JobStore
from marvd_mcp.broker.ownership import OwnershipConflict, OwnershipStore, VerifiedResolutionProof
from marvd_mcp.shared.fence import Fence


def trust_with_resolution(ownership, instance_key, *, classification="no_native_permit",
                          settled_requests=(), guard_abandoned=False):
    """Promote document trust the way recovery does: a recorded resolution plus a typed proof.

    A nonempty dict is not evidence any more (CD-029); this helper records the resolution first so
    the proof can be verified against persisted broker state.
    """
    resolution = ownership.record_resolution(
        instance_key, "orphan_adopted",
        detail={"classification": classification, "epoch": 1,
                "guard_abandoned": guard_abandoned,
                "unsettled_before": list(settled_requests)})
    proof = VerifiedResolutionProof(resolution_id=resolution["resolution_id"],
                                    classification=classification,
                                    settled_requests=tuple(settled_requests),
                                    guard_abandoned=guard_abandoned)
    return ownership.set_document_trust(instance_key, "trusted", reason=classification,
                                        evidence=proof)

BROKER = str(uuid.uuid4())


def owned(tmp_path, *, trust=True):
    store = JobStore(tmp_path)
    ownership = OwnershipStore(store)
    ownership.claim_leadership("instance-a", broker_instance_id=BROKER, epoch=1)
    if trust:
        trust_with_resolution(ownership, "instance-a")
    return store, ownership


def test_document_trust_must_be_trusted_before_a_permit(tmp_path):
    _, ownership = owned(tmp_path, trust=False)
    assert ownership.state("instance-a")["document_trust"] == "unknown"
    with pytest.raises(OwnershipConflict) as refusal:
        ownership.issue_permit("instance-a", job_id="job-1")
    assert str(refusal.value) == "DOCUMENT_TRUST_UNRESOLVED"
    trust_with_resolution(ownership, "instance-a")
    assert ownership.issue_permit("instance-a", job_id="job-1")["consumed_at"] is None


def test_trusted_needs_evidence_but_recovery_required_does_not(tmp_path):
    _, ownership = owned(tmp_path, trust=False)
    with pytest.raises(OwnershipConflict) as refusal:
        ownership.set_document_trust("instance-a", "trusted", reason="because")
    assert str(refusal.value) == "TRUST_EVIDENCE_REQUIRED"
    state = ownership.set_document_trust("instance-a", "recovery_required",
                                         reason="native outcome unknown")
    assert state["document_trust"] == "recovery_required"
    with pytest.raises(OwnershipConflict):
        ownership.issue_permit("instance-a")


def test_native_slot_is_single_entry_with_fenced_permit(tmp_path):
    _, ownership = owned(tmp_path)
    permit = ownership.issue_permit("instance-a", job_id="job-1", step_id="step-1")
    fence = Fence(epoch=1, broker_instance_id=BROKER, permit_id=permit["permit_id"],
                  job_id="job-1", step_id="step-1")
    executing = ownership.begin_native("instance-a", fence)
    assert executing["native_state"] == "executing"
    with pytest.raises(OwnershipConflict) as refusal:
        ownership.issue_permit("instance-a", job_id="job-1")
    assert str(refusal.value) == "NATIVE_IN_PROGRESS"
    with pytest.raises(OwnershipConflict) as refusal:
        ownership.begin_native("instance-a", Fence(epoch=1, broker_instance_id=BROKER,
                                                   permit_id=str(uuid.uuid4())))
    assert str(refusal.value) in {"NATIVE_IN_PROGRESS", "PERMIT_UNKNOWN"}
    finished = ownership.finish_native("instance-a", outcome="completed",
                                       evidence={"receipt": "late-accepted"})
    assert finished["native_state"] == "idle"
    assert finished["document_trust"] == "trusted"


def test_stale_epoch_and_foreign_broker_permits_are_refused(tmp_path):
    store, ownership = owned(tmp_path)
    permit = ownership.issue_permit("instance-a")
    stale = Fence(epoch=0 + 2, broker_instance_id=BROKER, permit_id=permit["permit_id"])
    with pytest.raises(OwnershipConflict) as refusal:
        ownership.begin_native("instance-a", stale)
    assert str(refusal.value) == "FENCE_EPOCH_STALE"
    with pytest.raises(OwnershipConflict) as refusal:
        ownership.begin_native("instance-a", Fence(epoch=1, broker_instance_id=str(uuid.uuid4()),
                                                   permit_id=permit["permit_id"]))
    assert str(refusal.value) == "FENCE_BROKER_MISMATCH"
    assert store.leader_epoch() == 0  # nothing claimed an epoch by accident


def test_leadership_does_not_erase_an_executing_observation(tmp_path):
    _, ownership = owned(tmp_path)
    permit = ownership.issue_permit("instance-a")
    ownership.begin_native("instance-a", Fence(epoch=1, broker_instance_id=BROKER,
                                               permit_id=permit["permit_id"]))
    with pytest.raises(OwnershipConflict) as refusal:
        ownership.claim_leadership("instance-a", broker_instance_id=str(uuid.uuid4()), epoch=2)
    assert str(refusal.value) == "NATIVE_IN_PROGRESS"
    state = ownership.claim_leadership("instance-a", broker_instance_id=str(uuid.uuid4()), epoch=2,
                                       recovery={"classification": "effect_unresolved"})
    assert state["native_state"] == "executing"      # the observation survives the takeover
    assert state["leadership_epoch"] == 2
    unknown = ownership.mark_native_unknown("instance-a", reason_code="EFFECT_UNRESOLVED")
    assert unknown["native_state"] == "unknown"
    assert unknown["document_trust"] == "recovery_required"


def test_workflow_reservation_is_a_single_slot(tmp_path):
    _, ownership = owned(tmp_path)
    ownership.reserve_workflow("instance-a", "job-1")
    with pytest.raises(OwnershipConflict) as refusal:
        ownership.reserve_workflow("instance-a", "job-2")
    assert str(refusal.value) == "WORKFLOW_RESERVED"
    ownership.release_workflow("instance-a", "job-1")
    assert ownership.reserve_workflow("instance-a", "job-2")["workflow_job_id"] == "job-2"


def test_resolutions_and_events_are_append_only(tmp_path):
    _, ownership = owned(tmp_path)
    baseline = [row["resolution_id"] for row in ownership.resolutions("instance-a")]
    first = ownership.record_resolution("instance-a", "orphan_adopted", detail={"n": 1})
    second = ownership.record_resolution("instance-a", "late_receipt_accepted", detail={"n": 2})
    listed = ownership.resolutions("instance-a")
    assert [row["resolution_id"] for row in listed] == baseline + [first["resolution_id"],
                                                                  second["resolution_id"]]
    assert ownership.resolution(first["resolution_id"])["detail"] == {"n": 1}
    kinds = [row["kind"] for row in ownership.events("instance-a")]
    assert kinds == ["leadership_claimed", "resolution_recorded", "document_trust",
                     "resolution_recorded", "resolution_recorded"]
