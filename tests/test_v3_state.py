"""WP06/WP07 acceptance cases, authored without execution or host-success claims."""

from __future__ import annotations

import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from uuid import uuid4

import pytest

from marvd_mcp.ipc_v3 import DispatcherClientV3, DispatcherPortV3, QueuePaths, _publish
from marvd_mcp.shared.codec import canonical_bytes
from marvd_mcp.shared.protocol import (
    InstanceIdentity,
    ProtocolError,
    iso_time,
    make_receipt,
    signed,
)
from marvd_mcp.state import (
    InstanceBusy,
    InstanceCoordinator,
    PreparedActionStore,
    StateConflict,
    StateDatabase,
    legacy_inventory,
    recovery_inventory,
    redact_result,
)


class Clock:
    def __init__(self):
        self.now = 2_000_000_000.0

    def __call__(self):
        return self.now


@pytest.fixture
def setup(tmp_path):
    clock = Clock()
    identity = InstanceIdentity(101, "2030-01-01T00:00:00+00:00", "a" * 64, str(uuid4()))
    db = StateDatabase(tmp_path / "v3" / "state.sqlite3", clock=clock)
    coordinator = InstanceCoordinator(db)
    actions = PreparedActionStore(db)
    session = str(uuid4())
    paths = QueuePaths(tmp_path / "v3" / "queue", identity)
    secret = b"acceptance-only-key-not-a-host-secret"
    owner = coordinator.claim_instance(identity, session)
    port = DispatcherPortV3(
        paths,
        coordinator,
        secret=secret,
        clock=clock,
        config_sha256="b" * 64,
        contract_sha256="c" * 64,
    )
    return clock, identity, db, coordinator, actions, session, paths, secret, owner, port


def prepared(setup):
    clock, identity, _, _, actions, session, _, secret, _, _ = setup
    action = actions.prepare_action(
        instance=identity,
        document_id="managed-document",
        session_id=session,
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
    return action, request


def claimed_action(setup):
    action, request = prepared(setup)
    assert setup[4].claim_action(
        action.id,
        action_hash=action.action_hash,
        approval_id=action.approval_id,
        instance=setup[1],
        document_id="managed-document",
    )
    return action, request


def published(setup):
    _, request = claimed_action(setup)
    _, identity, _, coordinator, _, _, paths, _, owner, _ = setup
    assert coordinator.register_ready(request, owner)
    assert coordinator.transition(
        request["request_id"],
        instance=identity,
        expected="ready",
        state="dispatching",
        owner_token=owner,
    )
    _publish(paths.file("inbox", request["request_id"]), request)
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


def test_two_servers_only_one_instance_writer(tmp_path):
    # AC-035: distinct DB handles, simultaneous CAS, never two owners.
    clock = Clock()
    path = tmp_path / "state.sqlite3"
    coordinators = [
        InstanceCoordinator(StateDatabase(path, clock=clock, busy_timeout=0.5)) for _ in range(2)
    ]
    identity = InstanceIdentity(1, "2030-01-01T00:00:00Z", "a" * 64, str(uuid4()))
    gate = threading.Barrier(2)

    def claim(coordinator):
        gate.wait()
        try:
            return coordinator.claim_instance(identity, str(uuid4()))
        except InstanceBusy:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        owners = list(pool.map(claim, coordinators))
    assert sum(owner is not None for owner in owners) == 1


def test_wrong_instance_inbox_is_rejected_without_native(setup):
    # AC-036: a validly signed foreign request copied into our inbox cannot claim.
    request = published(setup)
    _, identity, _, coordinator, _, _, paths, secret, _, port = setup
    foreign = replace(identity, plugin_session_nonce=str(uuid4()))
    altered = signed({**request, "instance": foreign.to_dict()}, secret)
    path = paths.file("inbox", request["request_id"])
    path.write_bytes(canonical_bytes(altered))
    with pytest.raises(ProtocolError):
        port.claim_request(request["request_id"])
    assert not path.exists()
    assert list(paths.quarantine.iterdir())
    assert coordinator.get_request(request["request_id"])["native_started"] == 0


@pytest.mark.parametrize(
    "field,value",
    [
        ("process_created_at", "2030-01-01T00:00:01Z"),
        ("plugin_session_nonce", "11111111-2222-4333-8444-555555555555"),
        ("executable_identity", "e" * 64),
    ],
)
def test_stale_prepared_identity_cannot_claim(setup, field, value):
    # AC-037/046/047: unchanged PID never rescues changed identity.
    action, _ = prepared(setup)
    with pytest.raises(StateConflict):
        setup[4].claim_action(
            action.id,
            action_hash=action.action_hash,
            approval_id=action.approval_id,
            instance=replace(setup[1], **{field: value}),
            document_id="managed-document",
        )
    assert setup[4].get(action.id).state == "authorized"


def test_immutable_payload_and_fixed_monitor_identity(setup):
    # AC-045/047: caller mutation cannot edit stored approval targets or fixed IDs.
    action, _ = prepared(setup)
    action.payload["operation"]["args"][1] = "tampered"
    recovered = setup[4].get(action.id)
    assert recovered.payload["operation"]["args"][1] == "new"
    assert (action.request_id, action.callback_id, action.job_id, action.monitor_id) == (
        recovered.request_id,
        recovered.callback_id,
        recovered.job_id,
        recovered.monitor_id,
    )
    with pytest.raises(StateConflict):
        setup[4].claim_action(
            action.id,
            action_hash="f" * 64,
            approval_id=action.approval_id,
            instance=setup[1],
            document_id="managed-document",
        )


def test_action_claim_is_one_way_and_not_reset_by_expiry(setup):
    # AC-048: a second caller/restart cannot create a second submission.
    action, _ = claimed_action(setup)
    restarted = PreparedActionStore(StateDatabase(setup[2].path, clock=setup[0]))
    assert not restarted.claim_action(
        action.id,
        action_hash=action.action_hash,
        approval_id=action.approval_id,
        instance=setup[1],
        document_id="managed-document",
    )
    setup[0].now += 10000
    assert restarted.get(action.id).state == "submitting"
    assert restarted.resume_observation(action.id)["replay_allowed"] is False


def test_two_connections_compete_for_one_prepared_action(setup):
    # AC-048: the DB CAS, not an in-process lock, decides simultaneous submissions.
    action, _ = prepared(setup)
    stores = [
        PreparedActionStore(StateDatabase(setup[2].path, clock=setup[0], busy_timeout=0.5))
        for _ in range(2)
    ]
    barrier = threading.Barrier(2)

    def claim(store):
        barrier.wait()
        return store.claim_action(
            action.id,
            action_hash=action.action_hash,
            approval_id=action.approval_id,
            instance=setup[1],
            document_id="managed-document",
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(claim, stores)) == [False, True]


def test_signed_type_changed_operation_cannot_reuse_approval(setup):
    # Python considers False == 0; canonical semantic contents must distinguish them.
    _, request = claimed_action(setup)
    request["operation"]["args"][0] = False
    altered = signed(request, setup[7])
    with pytest.raises(StateConflict):
        setup[3].register_ready(altered, setup[8])


def test_valid_signature_wrong_correlation_is_quarantined(setup):
    # AC-038: HMAC alone is insufficient.
    request = published(setup)
    setup[9].claim_request(request["request_id"])
    setup[9].mark_native_started(request["request_id"])
    receipt = make_receipt(request, result(request), setup[7])
    receipt = signed({**receipt, "session_id": str(uuid4())}, setup[7])
    _publish(setup[6].file("responses", request["request_id"]), receipt)
    client = DispatcherClientV3(
        setup[6],
        setup[3],
        secret=setup[7],
        trigger=lambda *_: pytest.fail("replayed"),
        clock=setup[0],
        monotonic=time.monotonic,
        sleep=time.sleep,
    )
    assert client.reconcile_request(request["request_id"])["effect_state"] == "unknown"
    assert list(setup[6].quarantine.iterdir())
    with pytest.raises(InstanceBusy):
        setup[3].release_instance(setup[1], setup[8])


def test_timeout_blocks_writer_after_lease_expiry(setup):
    # AC-039/040: elapsed TTL does not free published work.
    _, request = claimed_action(setup)
    client = DispatcherClientV3(
        setup[6],
        setup[3],
        secret=setup[7],
        trigger=lambda *_: None,
        clock=setup[0],
        monotonic=time.monotonic,
        sleep=time.sleep,
    )
    # The budget must cover the durable registration itself; 20ms is a scheduling race, not the
    # property under test (a no-op trigger still ends as uncertain).
    outcome = client.submit_v3(request, setup[8], timeout=0.5)
    assert outcome["transport_state"] == "uncertain"
    assert outcome["effect_state"] == "unknown"
    setup[0].now += 1000
    with pytest.raises(InstanceBusy):
        setup[3].claim_instance(setup[1], str(uuid4()))
    with pytest.raises(InstanceBusy):
        setup[3].release_instance(setup[1], setup[8], recovery_acknowledgement=str(uuid4()))


def test_restart_late_receipt_reconciles_without_trigger(setup):
    # AC-041/042: native result file persisted, DB update lost, no native replay.
    request = published(setup)
    setup[9].claim_request(request["request_id"])
    setup[9].mark_native_started(request["request_id"])
    setup[3].mark_unknown(request["request_id"], reason_code="REQUEST_UNCERTAIN")
    before = recovery_inventory(setup[3], setup[6], secret=setup[7])
    assert before["requests"][0]["journal_state"] == "unknown"
    _publish(
        setup[6].file("responses", request["request_id"]),
        make_receipt(request, result(request), setup[7]),
    )
    restarted = InstanceCoordinator(StateDatabase(setup[2].path, clock=setup[0]))
    client = DispatcherClientV3(
        setup[6],
        restarted,
        secret=setup[7],
        trigger=lambda *_: pytest.fail("replayed"),
        clock=setup[0],
        monotonic=time.monotonic,
        sleep=time.sleep,
    )
    assert client.reconcile_request(request["request_id"])["api_outcome"] == "success"
    assert restarted.get_request(request["request_id"])["state"] == "responded"
    with pytest.raises(InstanceBusy):
        restarted.release_instance(setup[1], setup[8])
    restarted.release_instance(setup[1], setup[8], recovery_acknowledgement=str(uuid4()))
    assert restarted.claim_instance(setup[1], str(uuid4()))


def test_wall_clock_jump_and_blocked_trigger_keep_monotonic_budget(setup):
    # AC-043/044 software seam only; no real UI-worker/Windows claim.
    _, request = claimed_action(setup)
    unblock = threading.Event()
    began = threading.Event()

    def trigger(*_):
        setup[0].now -= 100000
        began.set()
        unblock.wait(2)

    client = DispatcherClientV3(
        setup[6],
        setup[3],
        secret=setup[7],
        trigger=trigger,
        clock=setup[0],
        monotonic=time.monotonic,
        sleep=time.sleep,
    )
    started = time.monotonic()
    try:
        # Same reason as above: the delivery thread must actually get the budget.
        outcome = client.submit_v3(request, setup[8], timeout=1.0)
        assert began.is_set()
        # A blocked trigger must not extend the budget: the call returns within the timeout,
        # never after the 2s the trigger itself waits for.
        assert time.monotonic() - started < 2.0
        assert outcome["effect_state"] == "unknown"
    finally:
        unblock.set()


def test_claim_and_native_start_cannot_be_replayed(setup):
    request = published(setup)
    port = setup[9]
    assert port.claim_request(request["request_id"]) == request
    assert port.claim_request(request["request_id"]) is None
    port.mark_native_started(request["request_id"])
    with pytest.raises(StateConflict):
        port.mark_native_started(request["request_id"])
    receipt = port.write_result(request["request_id"], result(request))
    assert port.write_result(request["request_id"], result(request)) == receipt


@pytest.mark.parametrize(
    "bad_id", ["../bad", "0" * 32, "00000000-0000-0000-0000-000000000000", "bad.json"]
)
def test_queue_rejects_non_uuid_path(setup, bad_id):
    with pytest.raises(ProtocolError):
        setup[6].file("inbox", bad_id)


def test_expired_deadline_never_starts(setup):
    request = published(setup)
    setup[0].now += 20
    with pytest.raises(ProtocolError):
        setup[9].claim_request(request["request_id"])
    assert not setup[3].get_request(request["request_id"])["native_started"]


def test_observation_cancel_does_not_cancel_or_resend_external_request(setup):
    # AC-049/051: fixed job tuple, cancelled observation, first terminal wins.
    action, _ = claimed_action(setup)
    actions = setup[4]
    actions.finish_action(action.id, state="submitted", result={"native_accepted": True})
    actions.cancel_observation(action.id)
    resumed = actions.resume_observation(action.id)
    assert resumed["replay_allowed"] is False
    assert resumed["observation_allowed"] is False
    assert resumed["external_request_cancelled"] is False
    kwargs = dict(
        callback_id=action.callback_id, job_id=action.job_id, monitor_id=action.monitor_id
    )
    assert not actions.record_observation(
        action.id, **{**kwargs, "job_id": str(uuid4())}, result={}
    )
    assert actions.record_observation(
        action.id, **kwargs, result={"callback_result": False, "http_success": "unknown"}
    )
    assert not actions.record_observation(action.id, **kwargs, result={"callback_result": True})
    assert actions.resume_observation(action.id)["result"]["callback_result"] is False


def test_redaction_and_no_raw_credentials_in_action_db(setup):
    # AC-050: never duplicate headers, cookies or URL credentials in durable results.
    action, _ = claimed_action(setup)
    raw = {
        "Authorization": "Bearer unique-secret",
        "Cookie": "session=secret",
        "url": "https://user:pass@example.test/upload?signature=secret",
        "ok": False,
    }
    setup[4].finish_action(action.id, state="unknown", result=raw)
    result_bytes = canonical_bytes(setup[4].resume_observation(action.id)["result"])
    assert b"unique-secret" not in result_bytes and b"session=secret" not in result_bytes
    assert b"user:pass" not in result_bytes and b"signature=secret" not in result_bytes
    assert redact_result(raw)["ok"] is False


def test_legacy_inventory_never_upgrades_or_writes_legacy(tmp_path):
    identifier = str(uuid4())
    jobs = tmp_path / "jobs.json"
    original = canonical_bytes(
        {identifier: {"status": "running", "authorization": "legacy-secret"}}
    )
    jobs.write_bytes(original)
    db_path = tmp_path / "callbacks.sqlite3"
    with sqlite3.connect(db_path) as db:
        db.execute("CREATE TABLE callback_actions(id TEXT,state TEXT,payload TEXT)")
        db.execute(
            "INSERT INTO callback_actions VALUES(?,?,?)",
            (str(uuid4()), "submitting", "legacy-secret"),
        )
    before = db_path.read_bytes()
    inventory = legacy_inventory(json_paths=[jobs], callback_db=db_path)
    assert inventory["migration_applied"] is False and inventory["backup_verified"] is False
    assert {row["legacy_state"] for row in inventory["records"]} == {"running", "submitting"}
    assert all(row["recovery_state"] == "legacy_recovery_required" for row in inventory["records"])
    assert b"legacy-secret" not in canonical_bytes(inventory)
    assert jobs.read_bytes() == original and db_path.read_bytes() == before


def test_prepublication_cancel_is_only_certain_cancellation(setup):
    _, request = claimed_action(setup)
    coordinator = setup[3]
    coordinator.register_ready(request, setup[8])
    assert coordinator.cancel_ready(request["request_id"], setup[8])
    assert not coordinator.cancel_ready(request["request_id"], setup[8])
    coordinator.release_instance(setup[1], setup[8])


def test_receipt_crypto_does_not_hold_sqlite_writer_lock(setup, monkeypatch):
    import marvd_mcp.state.coordinator as module

    request = published(setup)
    _, _, database, coordinator, _, _, _, secret, _, port = setup
    assert port.claim_request(request["request_id"])
    port.mark_native_started(request["request_id"])
    receipt = make_receipt(request, result(request), secret)
    original = module.validate_receipt

    def validate_without_writer_lock(value, expected, key):
        other = sqlite3.connect(database.path, timeout=0, isolation_level=None)
        try:
            other.execute("BEGIN IMMEDIATE")
            other.rollback()
        finally:
            other.close()
        return original(value, expected, key)

    monkeypatch.setattr(module, "validate_receipt", validate_without_writer_lock)
    assert coordinator.reconcile_receipt(receipt, secret=secret)["api_outcome"] == "success"


def test_published_receipt_db_busy_retries_observation_not_trigger(setup):
    _, request = claimed_action(setup)
    clock, identity, database, coordinator, _, _, paths, secret, owner, port = setup
    calls = []

    def trigger(identifier, budget):
        calls.append(identifier)
        claimed = port.claim_request(identifier)
        assert claimed is not None
        port.mark_native_started(identifier)
        other = sqlite3.connect(database.path, timeout=0, isolation_level=None)
        try:
            other.execute("BEGIN IMMEDIATE")
            _publish(
                paths.file("responses", identifier), make_receipt(claimed, result(claimed), secret)
            )
            time.sleep(0.075)
            other.commit()
        finally:
            other.close()

    client = DispatcherClientV3(
        paths,
        coordinator,
        secret=secret,
        trigger=trigger,
        clock=clock,
        monotonic=time.monotonic,
        sleep=time.sleep,
    )
    outcome = client.submit_v3(request, owner, timeout=2)
    assert outcome["api_outcome"] == "success"
    assert calls == [request["request_id"]]
    assert coordinator.get_request(request["request_id"])["state"] == "responded"
    coordinator.release_instance(identity, owner)
    assert coordinator.inventory()["writers"] == []
