"""M03: leadership, v4-only recovery, restore grants, completion evidence (RW-021..RW-028).

Real store, real state database, real entry CAS; only native is scripted. The point of these cases
is that an unsettled v4 command cannot hide behind a v3 inventory, a restore cannot happen without
the broker's own grant, and a mutation cannot be called complete just because something reported
"ok".
"""
from __future__ import annotations

import sys
import time
from pathlib import Path
from uuid import uuid4

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(REPO / "tests"))

from test_ipc_v4 import SECRET, Harness, scripted_result  # noqa: E402

from marvd_mcp.broker.ownership import OwnershipStore  # noqa: E402
from marvd_mcp.broker.recovery import collect_request_evidence  # noqa: E402
from marvd_mcp.broker.restore_grant import issue_restore_grant, verify_restore_grant  # noqa: E402
from marvd_mcp.broker.store import JobStore  # noqa: E402
from marvd_mcp.broker.worker import classify_job_result, mutation_evidence_gaps  # noqa: E402
from marvd_mcp.ipc_v4 import DispatcherClientV4, DispatcherPortV4, ExecutionRefused  # noqa: E402
from marvd_mcp.native_runtime import NativeSession  # noqa: E402
from marvd_mcp.shared.fence import FenceAuthority  # noqa: E402
from marvd_mcp.shared.protocol import InstanceIdentity  # noqa: E402
from marvd_mcp.state import StateDatabase  # noqa: E402
from marvd_mcp.state.execution import ExecutionStore  # noqa: E402


class _Coordinator:
    """The smallest coordinator the evidence collector needs: an inventory and a journal read."""

    def __init__(self, database, *, requests=(), writers=()) -> None:
        self.database = database
        self._requests = list(requests)
        self._writers = list(writers)

    def inventory(self) -> dict:
        return {"requests": self._requests, "writers": self._writers}

    def get_request(self, request_id):
        raise LookupError("REQUEST_NOT_FOUND")


def test_rw_021_a_clean_store_records_leadership_without_promoting_trust(tmp_path):
    session = object.__new__(NativeSession)
    session.instance = InstanceIdentity(4242, "2030-01-01T00:00:00+00:00", "a" * 64, str(uuid4()))
    store = JobStore(tmp_path / "broker")
    ownership = OwnershipStore(store)
    assert ownership.recorded(session.instance.key) is False
    claimed = session.ensure_leadership(ownership=ownership, job_store=store, job_context={},
                                        fallback_broker_id=str(uuid4()))
    assert ownership.recorded(session.instance.key) is True
    assert claimed["leadership_epoch"] >= 1
    # A first read is allowed; trust is not invented for it.
    assert claimed["document_trust"] == "unknown"
    again = session.ensure_leadership(ownership=ownership, job_store=store, job_context={},
                                      fallback_broker_id=str(uuid4()))
    assert again["broker_instance_id"] == claimed["broker_instance_id"]
    assert again["leadership_epoch"] == claimed["leadership_epoch"]
    # A newer broker (another leader) replaces the recorded leadership; the fence then names it.
    newer = str(uuid4())
    moved = session.ensure_leadership(ownership=ownership, job_store=store,
                                      job_context={"broker_instance_id": newer,
                                                   "broker_epoch": claimed["leadership_epoch"] + 1},
                                      fallback_broker_id=str(uuid4()))
    assert moved["broker_instance_id"] == newer
    assert moved["leadership_epoch"] == claimed["leadership_epoch"] + 1
    assert moved["document_trust"] == "unknown"


def test_rw_022_a_v4_only_command_appears_in_the_recovery_inventory(tmp_path):
    harness = Harness(tmp_path)
    request = harness.request()
    harness.client.trigger = lambda request_id, budget: None
    harness.publish(request, timeout=0.02)
    coordinator = _Coordinator(harness.database)
    evidence = collect_request_evidence(coordinator=coordinator, ownership=None,
                                        instance_key=harness.identity.key, paths=harness.paths)
    assert [row.request_id for row in evidence] == [request["request_id"]]
    row = evidence[0]
    assert row.v4_command == "issued" and row.v4_permit == "issued"
    assert row.classification == "no_effect" and row.reason_code == "FENCED_PERMIT_UNCONSUMED"
    # A request both wires claim - one settled, the other still holding an entry right - is a
    # conflict, not a silent preference for the more convenient record.
    journal_row = {"id": request["request_id"], "instance_key": harness.identity.key,
                   "owner_token": "t", "prepared_action_id": "p", "payload": b"",
                   "state": "responded", "native_started": 1, "receipt": None,
                   "reason_code": None}
    mixed = collect_request_evidence(
        coordinator=_Coordinator(harness.database, requests=[journal_row]), ownership=None,
        instance_key=harness.identity.key, paths=harness.paths)
    assert mixed[0].classification == "unknown_effect"
    assert mixed[0].reason_code == "DUAL_WIRE_RECORD_CONFLICT"
    # A settled v4 command with its receipt is reconciled, never re-entered.
    settled_request = harness.request()
    harness.client.trigger = harness._trigger
    harness.publish(settled_request, timeout=0.5)
    settled = collect_request_evidence(coordinator=_Coordinator(harness.database), ownership=None,
                                       instance_key=harness.identity.key, paths=harness.paths)
    by_id = {row.request_id: row for row in settled}
    assert by_id[settled_request["request_id"]].classification == "reconciled"
    assert by_id[settled_request["request_id"]].reason_code == "FINAL_RECEIPT_PRESENT"
    assert by_id[request["request_id"]].classification == "no_effect"
    assert harness.native_calls == [settled_request["request_id"]]


def _checkpoint(tmp_path, *, document_id="doc-1", fixture_ref=None, payload=b"checkpoint"):
    import hashlib

    path = tmp_path / "checkpoints" / "cp-1.zprj"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return {"path": str(path), "sha256": hashlib.sha256(payload).hexdigest(),
            "document_id": document_id, "fixture_ref": fixture_ref,
            "instance": {"pid": 4242}}


def _session_with_grant(tmp_path, checkpoint, *, generation=3, instance_key=None):
    session = object.__new__(NativeSession)
    session.instance = InstanceIdentity(4242, "2030-01-01T00:00:00+00:00", "a" * 64, str(uuid4()))
    checkpoint["instance"] = session.instance.to_dict()      # the checkpoint belongs to it
    # The attributes a real session carries: authorize_restore observes the document when it was
    # never bound, and this unit case exercises the grant checks themselves.
    session.document_bound = True
    session.document_session = None
    session.topology_epoch = 0
    session._fabric_catalog = {}
    session._fabric_epochs = {}
    session._document_registry_cache = None
    session.document_id = str(checkpoint["document_id"])
    session.document_generation = generation
    grant = issue_restore_grant(
        secret=SECRET, instance_key=instance_key or session.instance.key,
        document_id=session.document_id, document_generation=generation,
        checkpoint=checkpoint, fixture_ref=checkpoint.get("fixture_ref"),
        allowed_output_roots=[str(tmp_path / "artifacts")], broker_instance_id=str(uuid4()),
        broker_epoch=1)
    session.bridge = type("Bridge", (), {"secret": SECRET, "restore_grant": grant,
                                         "allow_local_restore": False})()
    session.authorize = lambda scope: None
    return session, grant


def test_rw_023_a_broker_granted_own_checkpoint_can_be_restored(tmp_path):
    checkpoint = _checkpoint(tmp_path)
    session, grant = _session_with_grant(tmp_path, checkpoint)
    session.authorize_restore({"checkpoint": checkpoint, "approval_scope": {}})
    assert session._restore_authorized == grant["grant_id"]
    verified = verify_restore_grant(grant, secret=SECRET, instance_key=session.instance.key,
                                    document_id=session.document_id,
                                    document_generation=session.document_generation,
                                    checkpoint=checkpoint)
    assert verified["checkpoint_sha256"] == checkpoint["sha256"]
    assert grant["allowed_output_roots"] and grant["fixture_ref"] is None


def test_rw_024_a_restore_outside_the_grant_scope_never_reaches_native(tmp_path):
    checkpoint = _checkpoint(tmp_path)
    session, grant = _session_with_grant(tmp_path, checkpoint)
    # Another checkpoint for the same document.
    other = _checkpoint(tmp_path, payload=b"another-checkpoint")
    other["document_id"] = session.document_id
    with pytest.raises(ValueError, match="RESTORE_GRANT_CHECKPOINT_MISMATCH"):
        session.authorize_restore({"checkpoint": other, "approval_scope": {}})
    # Another document generation: the approval taken before the reopen no longer applies.
    session.document_generation = 9
    with pytest.raises(ValueError, match="RESTORE_GRANT_GENERATION_STALE"):
        session.authorize_restore({"checkpoint": checkpoint, "approval_scope": {}})
    session.document_generation = 3
    # An expired grant, and a grant minted for another instance or fixture.
    expired = {**grant, "expires_at": 1.0}
    session.bridge.restore_grant = expired
    with pytest.raises(ValueError, match="RESTORE_GRANT_SIGNATURE_INVALID|RESTORE_GRANT_EXPIRED"):
        session.authorize_restore({"checkpoint": checkpoint, "approval_scope": {}})
    session.bridge.restore_grant = grant
    assert session.bridge.allow_local_restore is False
    foreign = issue_restore_grant(secret=SECRET, instance_key="0" * 64,
                                  document_id=session.document_id, document_generation=3,
                                  checkpoint=checkpoint, fixture_ref=None,
                                  allowed_output_roots=[], broker_instance_id=str(uuid4()),
                                  broker_epoch=1)
    session.bridge.restore_grant = foreign
    with pytest.raises(ValueError, match="RESTORE_GRANT_INSTANCE_MISMATCH"):
        session.authorize_restore({"checkpoint": checkpoint, "approval_scope": {}})


def test_rw_025_a_mutation_claim_without_evidence_is_not_a_completion():
    bare = classify_job_result({"status": "ok"}, mutation=True)
    assert bare["state"] == "unknown"
    assert bare["reason_code"] == "MUTATION_EVIDENCE_INCOMPLETE"
    assert set(bare["missing_fields"]) == {"native_entry", "postcondition", "effect_state"}
    assert mutation_evidence_gaps({"status": "ok"}) == ["native_entry", "postcondition",
                                                        "effect_state"]
    # The reviewed carriers satisfy the contract, one piece at a time.
    assert mutation_evidence_gaps({"native_started": True, "postcondition_state": "passed",
                                   "effect_state": "applied"}) == []
    assert mutation_evidence_gaps({"plan_status": "completed"}) == []
    assert mutation_evidence_gaps({"phase": "verified_targets", "mutations": 1,
                                   "effect_state": "applied"}) == []
    complete = classify_job_result({"status": "completed", "native_started": True,
                                    "postcondition_state": "passed", "effect_state": "applied"},
                                   mutation=True)
    assert complete["state"] == "completed" and complete["effect_state"] == "applied"
    # A read is judged by its own contract, not the mutation one.
    assert classify_job_result({"status": "ok"})["state"] == "completed"


def test_rw_026_a_cancel_request_is_not_a_finished_cancellation():
    pending = classify_job_result({"status": "cancel_requested"}, mutation=True)
    assert pending["state"] == "unknown"
    assert pending["classification"] == "cancel_requested_not_terminal"
    assert pending["effect_state"] == "unknown"
    landed = classify_job_result({"status": "cancel_requested", "effect_state": "partial",
                                  "completed_steps": [{"id": "step-1"}], "partial": True},
                                 mutation=True)
    assert landed["state"] == "cancelled" and landed["effect_state"] == "partial"
    assert classify_job_result({"status": "cancelled", "completed_steps": []})["state"] == \
        "cancelled"


def _publish(harness, request, *, epoch: int):
    harness.client.epoch = epoch
    return harness.client.publish(request, fence_fields=harness.fence_fields(request),
                                  policy_hash="e" * 64, document_id="fixture-document",
                                  document_generation=3,
                                  instance_process_key=harness.identity.key,
                                  plugin_nonce=str(harness.identity.plugin_session_nonce),
                                  job_id=str(uuid4()), step_id="s", permit_id=str(uuid4()),
                                  timeout=0.0) if False else None


def test_rw_027_a_command_from_a_replaced_leader_is_refused_at_entry(tmp_path):
    harness = Harness(tmp_path)
    request = harness.request()
    harness.client.trigger = lambda request_id, budget: None
    harness.publish(request, timeout=0.02)
    # Another broker takes leadership for the same physical instance.
    store = JobStore(Path(harness.authority))
    OwnershipStore(store).claim_leadership(harness.identity.key,
                                           broker_instance_id=str(uuid4()),
                                           epoch=store.claim_epoch())
    port = DispatcherPortV4(harness.paths, harness.execution, secret=SECRET,
                            authority_root=harness.authority, config_sha256="c" * 64,
                            contract_sha256="d" * 64,
                            instance_process_key=harness.identity.key, clock=harness.clock,
                            authority=FenceAuthority(harness.authority))
    with pytest.raises(ExecutionRefused) as refusal, port.claim(request["request_id"]):
        harness.native_calls.append("entered")
    assert "EPOCH" in refusal.value.reason_code or "FENCE" in refusal.value.reason_code
    assert harness.native_calls == []
    assert harness.execution.receipt(request["request_id"]) is None


def test_rw_028_a_client_leaving_and_a_broker_restart_settle_the_same_job(tmp_path):
    harness = Harness(tmp_path)
    request = harness.request()
    harness.client.trigger = lambda request_id, budget: None
    harness.publish(request, timeout=0.02)
    # The client is gone: a fresh broker process (new objects over the same files/DB) claims and
    # runs the work, then a third observer reads the result without any client state.
    restarted_store = ExecutionStore(StateDatabase(tmp_path / "state-v3.sqlite3", clock=time.time),
                                     clock=time.time)
    restarted = DispatcherClientV4(harness.paths, restarted_store, secret=SECRET,
                                   broker_id=harness.broker_id, authority_root=harness.authority,
                                   epoch=1, trigger=lambda request_id, budget: None,
                                   clock=time.time, monotonic=time.monotonic, sleep=time.sleep)
    assert restarted.observe(request["request_id"])["transport_state"] == "uncertain"
    # The kernel finishes the native call and writes the receipt; the broker was between the
    # native return and its projection when it stopped.
    with harness.port.claim(request["request_id"]) as claimed:
        harness.native_calls.append(request["request_id"])
        receipt = harness.port.write_receipt(claimed, scripted_result(request["request_id"]))
    assert receipt["native_entry_state"] == "returned"
    observed = restarted.observe(request["request_id"])
    assert observed["transport_state"] == "responded"
    assert observed["result"] == {"value": 7}
    assert harness.native_calls == [request["request_id"]]          # no replay on recovery
