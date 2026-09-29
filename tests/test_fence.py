"""Native fence and OS guard (R2): epochs, permits, abandonment (LR03/LR18 shape)."""

import subprocess
import sys
import textwrap
import threading
import uuid

import pytest

from marvd_mcp.broker.ownership import VerifiedResolutionProof
from marvd_mcp.shared import fence as fence_module
from marvd_mcp.shared.fence import Fence, InstanceGuard, guard_name, validate_fence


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


def test_fence_round_trip_and_refusals():
    broker = str(uuid.uuid4())
    permit = str(uuid.uuid4())
    value = Fence(
        epoch=7, broker_instance_id=broker, permit_id=permit, job_id="job", step_id="step"
    )
    parsed = Fence.from_mapping(value.as_dict())
    assert parsed == value
    assert Fence.from_mapping(None) is None
    assert validate_fence(value, epoch=7, broker_instance_id=broker) is None
    assert validate_fence(value, epoch=8, broker_instance_id=broker) == "fence_epoch_stale"
    assert (
        validate_fence(value, epoch=7, broker_instance_id=str(uuid.uuid4()))
        == "fence_broker_mismatch"
    )
    assert validate_fence(None, epoch=7, broker_instance_id=broker) == "fence_missing"


def test_fence_rejects_malformed_and_unsigned_fields():
    good = Fence(
        epoch=1, broker_instance_id=str(uuid.uuid4()), permit_id=str(uuid.uuid4())
    ).as_dict()
    with pytest.raises(ValueError):
        Fence.from_mapping({**good, "extra": 1})
    with pytest.raises(ValueError):
        Fence.from_mapping({**good, "broker_instance_id": "not-a-uuid"})
    with pytest.raises(ValueError):
        Fence.from_mapping({**good, "epoch": 0})
    with pytest.raises(ValueError):
        Fence.from_mapping("fence")


def test_guard_is_exclusive_within_and_across_processes():
    key = f"test-instance-{uuid.uuid4()}"
    first = InstanceGuard(key, timeout_ms=0)
    assert first.acquire().acquired is True
    try:
        # A Windows mutex is thread-owned, so exclusivity is observable from another thread.
        outcome = {}

        def contend():
            outcome["result"] = InstanceGuard(key, timeout_ms=200).acquire()

        thread = threading.Thread(target=contend)
        thread.start()
        thread.join(10)
        assert outcome["result"].acquired is False
        assert outcome["result"].reason_code == "guard_timeout"
    finally:
        first.release()
    third = InstanceGuard(key, timeout_ms=0)
    assert third.acquire().acquired is True
    assert third.result.abandoned is False
    third.release()


def test_guard_reports_abandoned_mutex_after_holder_dies():
    """LR18: the OS hands the mutex over, but that alone proves nothing about the effect."""
    import win32api
    import win32event

    key = f"test-instance-{uuid.uuid4()}"
    program = textwrap.dedent(f"""
        import sys, time
        sys.path.insert(0, {str(_repo_src())!r})
        from marvd_mcp.shared.fence import InstanceGuard
        guard = InstanceGuard({key!r}, timeout_ms=0)
        assert guard.acquire().acquired
        print('held', flush=True)
        time.sleep(120)
        """)
    # A second handle keeps the kernel object alive, so the state after the holder dies is
    # deterministically "abandoned" instead of "a brand new mutex".
    keeper = win32event.CreateMutex(None, False, guard_name(key))
    try:
        child = subprocess.Popen([sys.executable, "-c", program], stdout=subprocess.PIPE, text=True)
        assert child.stdout.readline().strip() == "held"
        child.kill()
        child.wait(timeout=10)
        guard = InstanceGuard(key, timeout_ms=1000)
        result = guard.acquire()
        try:
            assert result.acquired is True and result.abandoned is True
        finally:
            guard.release()
    finally:
        win32api.CloseHandle(keeper)
    # A follow-up acquisition is clean: abandonment is reported once, and never as success.
    after = InstanceGuard(key, timeout_ms=0)
    assert after.acquire().abandoned is False
    after.release()


def _repo_src():
    from pathlib import Path

    return Path(__file__).resolve().parents[1] / "src"


def test_guard_name_is_stable_and_scoped():
    assert guard_name("instance-a") == guard_name("instance-a")
    assert guard_name("instance-a") != guard_name("instance-b")
    assert guard_name("instance-a").startswith(fence_module.GUARD_PREFIX)
    with pytest.raises(ValueError):
        guard_name("")


def test_fence_authority_reads_the_broker_store(tmp_path):
    """The kernel's decision: epoch, broker, reserved slot and consumed permit (LR03 shape)."""
    from marvd_mcp.broker import JobStore
    from marvd_mcp.broker.ownership import OwnershipStore
    from marvd_mcp.shared.fence import FenceAuthority

    broker_id = str(uuid.uuid4())
    ownership = OwnershipStore(JobStore(tmp_path))
    instance = "instance-authority"
    authority = FenceAuthority(tmp_path)
    missing = FenceAuthority(tmp_path / "absent")
    unknown_permit = Fence(epoch=1, broker_instance_id=broker_id, permit_id=str(uuid.uuid4()))
    assert authority.check(instance, unknown_permit) == "fence_ownership_unrecorded"
    assert missing.check(instance, unknown_permit) == "fence_authority_unavailable"
    ownership.claim_leadership(instance, broker_instance_id=broker_id, epoch=1)
    trust_with_resolution(ownership, instance)
    permit = ownership.issue_permit(instance, job_id="job-1", step_id="step-1")
    fence = Fence(
        epoch=1,
        broker_instance_id=broker_id,
        permit_id=permit["permit_id"],
        job_id="job-1",
        step_id="step-1",
    )
    assert authority.check(instance, fence) == "fence_native_not_reserved"
    assert (
        authority.check(
            instance, Fence(epoch=2, broker_instance_id=broker_id, permit_id=permit["permit_id"])
        )
        == "fence_epoch_stale"
    )
    ownership.begin_native(instance, fence)
    assert authority.check(instance, fence) is None
    assert authority.check(instance, fence, job_id="job-2") == "fence_job_mismatch"
    assert authority.check(instance, fence, step_id="step-2") == "fence_step_mismatch"
    assert (
        authority.check(
            instance,
            Fence(epoch=1, broker_instance_id=str(uuid.uuid4()), permit_id=permit["permit_id"]),
        )
        == "fence_broker_mismatch"
    )
    assert (
        authority.check(
            instance, Fence(epoch=1, broker_instance_id=broker_id, permit_id=str(uuid.uuid4()))
        )
        == "fence_permit_unknown"
    )
