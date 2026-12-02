"""Fault cases for the durable authoring journal; no native process is involved."""

import hashlib
import hmac
import json
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest

from marvd_mcp.broker.store import JobStore


def context():
    return {
        "compiled_plan_sha256": "a" * 64,
        "capability_key": "build-session-1",
        "document_identity": {
            "pid": 123,
            "process_created": 456,
            "session_id": "session",
            "document_id": "document",
        },
        "document_epoch": 1,
        "owner_generation": 1,
        "checkpoint_id": "checkpoint-1",
        "slice_start": 0,
        "slice_end": 2,
        "carry": {},
        "confirmed_prefix": [],
        "grant_id": "grant-1",
    }


def started(store):
    job = store.submit_intent("authoring.batch", {"calls": [1, 2]}, intent_id="intent-1")
    store.claim_next()
    attempt = store.begin_attempt(job["job_id"], "create", context=context())
    envelope = {"request_id": str(uuid4()), "operation": {"function": "CreatePattern"}}
    dispatch = store.record_prepared(attempt["id"], envelope, expected_version=0)
    return job, store.inspect_attempt(attempt["id"]), dispatch


def signed_projection(dispatch, *, unknown=False):
    projection = {
        "authenticated": True,
        "request_id": dispatch["request_id"],
        "status": "unknown_outcome" if unknown else "ok",
        "native_started": True,
        "effect_state": "unknown" if unknown else "applied",
        "postcondition_state": "not_checked" if unknown else "passed",
        "confirmed_prefix": [{"call": 0, "request_id": dispatch["request_id"]}],
        "next_index": 1,
        "carry": {"created": 0},
    }
    payload = json.dumps(projection, sort_keys=True).encode()
    return {
        "projection": projection,
        "signature": hmac.new(b"test-transport-key", payload, hashlib.sha256).hexdigest(),
    }


def validate_receipt(envelope, receipt, _context):
    projection = receipt["projection"]
    expected = hmac.new(
        b"test-transport-key", json.dumps(projection, sort_keys=True).encode(), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(receipt["signature"], expected):
        raise ValueError("TEST_SIGNATURE_INVALID")
    if projection["request_id"] != envelope["request_id"]:
        raise ValueError("TEST_CORRELATION_INVALID")
    return projection


def next_context(attempt, receipt):
    return {
        **attempt["context"],
        "slice_start": 1,
        "confirmed_prefix": receipt["projection"]["confirmed_prefix"],
        "carry": receipt["projection"]["carry"],
    }


def validated_context(_old, current, _settlement):
    return {**current, "grant_valid": True, "ownership_valid": True, "prefix_valid": True}


def test_intent_deduplication_is_atomic_and_hash_conflicts_do_not_queue(tmp_path):
    first, second = JobStore(tmp_path), JobStore(tmp_path)
    with ThreadPoolExecutor(max_workers=2) as executor:
        rows = list(
            executor.map(
                lambda store: store.submit_intent("authoring.batch", {"x": 1}, intent_id="same"),
                (first, second),
            )
        )
    assert rows[0]["job_id"] == rows[1]["job_id"]
    assert sorted(row["duplicate"] for row in rows) == [False, True]
    assert second.find_intent("same", rows[0]["payload_sha256"])["job_id"] == rows[0]["job_id"]
    with pytest.raises(ValueError, match="INTENT_PAYLOAD_CONFLICT"):
        second.submit_intent("authoring.batch", {"x": 2}, intent_id="same")
    assert first.claim_next() is not None and second.claim_next() is None


def test_prepared_and_publishing_are_not_proof_of_no_send_or_permission_to_replay(tmp_path):
    store = JobStore(tmp_path)
    job, attempt, dispatch = started(store)
    publishing = store.mark_dispatch(dispatch["id"], "publishing", expected_version=0)
    assert publishing["state"] == "publishing"
    reopened = JobStore(tmp_path)
    reopened.reconcile_running()
    assert reopened.status(job["job_id"])["state"] == "unknown"
    assert reopened.pending_dispatches()[0]["envelope"] == dispatch["envelope"]
    with pytest.raises(ValueError, match="CONTINUATION_UNCONFIRMED"):
        reopened.create_continuation(
            attempt["id"],
            expected_version=attempt["version"],
            context=attempt["context"],
            validate_context=validated_context,
        )
    assert reopened.claim_next() is None


def test_unknown_receipt_remains_observable_and_late_success_after_cancel_stays_cancelled(tmp_path):
    store = JobStore(tmp_path)
    job, attempt, dispatch = started(store)
    unknown = store.settle_attempt(
        attempt["id"],
        request_id=dispatch["request_id"],
        receipt=signed_projection(dispatch, unknown=True),
        expected_version=attempt["version"],
        validate_receipt=validate_receipt,
    )
    assert unknown["state"] == "unknown"
    assert store.pending_dispatches()[0]["state"] == "observing"
    store.transition(job["job_id"], "unknown", result={"status": "unknown_outcome"})
    assert store.cancel(job["job_id"])["cancel_requested"] is True
    receipt = signed_projection(dispatch)
    settled = store.settle_attempt(
        attempt["id"],
        request_id=dispatch["request_id"],
        receipt=receipt,
        expected_version=unknown["version"],
        validate_receipt=validate_receipt,
    )
    assert settled["state"] == "cancelled"
    assert settled["dispatches"][0]["receipt"] == receipt
    assert receipt["projection"]["status"] == "ok"
    with pytest.raises(ValueError, match="CONTINUATION_UNCONFIRMED"):
        store.create_continuation(
            attempt["id"],
            expected_version=settled["version"],
            context=next_context(attempt, receipt),
            validate_context=validated_context,
        )
    store.transition(job["job_id"], "completed", result={"status": "ok"})
    assert store.status(job["job_id"])["state"] == "cancelled"
    assert store.claim_next() is None


def test_settlement_authentication_and_continuation_cas_preserve_exact_prefix(tmp_path):
    store = JobStore(tmp_path)
    job, attempt, dispatch = started(store)
    receipt = signed_projection(dispatch)
    forged = {**receipt, "signature": "0" * 64}
    with pytest.raises(ValueError, match="SIGNATURE_INVALID"):
        store.settle_attempt(
            attempt["id"],
            request_id=dispatch["request_id"],
            receipt=forged,
            expected_version=attempt["version"],
            validate_receipt=validate_receipt,
        )
    settled = store.settle_attempt(
        attempt["id"],
        request_id=dispatch["request_id"],
        receipt=receipt,
        expected_version=attempt["version"],
        validate_receipt=validate_receipt,
    )
    following = next_context(attempt, receipt)
    with pytest.raises(ValueError, match="CONTEXT_CHANGED"):
        store.create_continuation(
            attempt["id"],
            expected_version=settled["version"],
            context={**following, "document_epoch": 2},
            validate_context=validated_context,
        )
    with pytest.raises(ValueError, match="CONTEXT_UNVERIFIED"):
        store.create_continuation(
            attempt["id"],
            expected_version=settled["version"],
            context=following,
            validate_context=lambda *_: True,
        )
    continuation = store.create_continuation(
        attempt["id"],
        expected_version=settled["version"],
        context=following,
        validate_context=validated_context,
    )
    assert continuation["parent_job_id"] == job["job_id"]
    assert continuation["context"]["slice_start"] == 1
    assert continuation["dispatches"] == []
    with pytest.raises(ValueError, match="PARENT_STOPPED"):
        store.create_continuation(
            attempt["id"],
            expected_version=settled["version"],
            context=following,
            validate_context=validated_context,
        )
    queued = store.claim_next()
    assert queued["job_id"] == continuation["job_id"] and store.claim_next() is None


def test_additive_schema_preserves_unknown_jobs_and_newer_schema_is_read_only(tmp_path):
    store = JobStore(tmp_path)
    old = store.submit("domain.read", {})
    store.transition(old["job_id"], "unknown", result={"status": "unknown", "receipt": "retained"})
    reopened = JobStore(tmp_path)
    assert reopened.status(old["job_id"])["state"] == "unknown"
    with reopened.connect() as connection:
        connection.execute("UPDATE meta SET value=999 WHERE key='authoring_schema_version'")
    future = JobStore(tmp_path)
    assert future.read_only and future.status(old["job_id"])["result"]["receipt"] == "retained"
    with pytest.raises(Exception, match="readonly"):
        future.submit("domain.read", {})


def test_continuation_refuses_native_index_zero_replaced_with_false(tmp_path):
    store = JobStore(tmp_path)
    _, attempt, dispatch = started(store)
    receipt = signed_projection(dispatch)
    settled = store.settle_attempt(
        attempt["id"],
        request_id=dispatch["request_id"],
        receipt=receipt,
        expected_version=attempt["version"],
        validate_receipt=validate_receipt,
    )
    following = next_context(attempt, receipt)
    assert type(following["carry"]["created"]) is int and following["carry"]["created"] == 0
    for changed in (
        {**following, "carry": {"created": False}},
        {**following, "confirmed_prefix": [{**following["confirmed_prefix"][0], "call": False}]},
    ):
        with pytest.raises(ValueError, match="CONTINUATION_PREFIX_INVALID"):
            store.create_continuation(
                attempt["id"],
                expected_version=settled["version"],
                context=changed,
                validate_context=validated_context,
            )
    for field, value in (
        ("carry", {"created": False}),
        ("confirmed_prefix", [{**following["confirmed_prefix"][0], "call": False}]),
    ):
        with pytest.raises(ValueError, match="CONTINUATION_CONTEXT_UNVERIFIED"):
            store.create_continuation(
                attempt["id"],
                expected_version=settled["version"],
                context=following,
                validate_context=lambda old, current, settlement, field=field, value=value: {
                    **validated_context(old, current, settlement),
                    field: value,
                },
            )
    continuation = store.create_continuation(
        attempt["id"],
        expected_version=settled["version"],
        context=following,
        validate_context=validated_context,
    )
    assert type(continuation["context"]["carry"]["created"]) is int
    assert continuation["context"]["carry"]["created"] == 0
    assert store.claim_next()["job_id"] == continuation["job_id"] and store.claim_next() is None


def test_migration_failure_rolls_back_ddl_without_losing_existing_jobs(tmp_path, monkeypatch):
    from marvd_mcp.broker import store as store_module

    store = JobStore(tmp_path)
    job = store.submit("domain.read", {"original": True})
    monkeypatch.setattr(
        store_module,
        "AUTHORING_SCHEMA",
        store_module.AUTHORING_SCHEMA
        + "; CREATE TABLE migration_probe(id TEXT); INVALID MIGRATION SQL;",
    )
    with pytest.raises(Exception, match="syntax"):
        JobStore(tmp_path)
    assert store.status(job["job_id"])["request"] == {"original": True}
    with store.connect() as connection:
        assert (
            connection.execute(
                "SELECT name FROM sqlite_master WHERE name='migration_probe'"
            ).fetchone()
            is None
        )
