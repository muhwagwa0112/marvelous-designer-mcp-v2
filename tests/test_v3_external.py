"""Synthetic external/advanced fixtures; no network, MD, DPAPI or credential reads."""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
from dataclasses import replace
from uuid import uuid4

import pytest

from marvd_mcp.adapters.advanced import (
    AdvancedContract,
    AdvancedDispatcher,
    AdvancedUIJournal,
    SemanticObservation,
)
from marvd_mcp.external_actions import (
    FixedExecutionContext,
    PreparedExternalActions,
    TrustedApproval,
)
from marvd_mcp.external_native import CallbackAdapter
from marvd_mcp.ipc_v3 import DispatcherClientV3, DispatcherPortV3, QueuePaths, _publish
from marvd_mcp.secret_store import DPAPISecretStore, SecretStoreError
from marvd_mcp.shared.codec import NativeCodec, canonical_bytes
from marvd_mcp.shared.protocol import InstanceIdentity, iso_time
from marvd_mcp.state import InstanceCoordinator, PreparedActionStore, StateConflict, StateDatabase

SECRET = b"synthetic-external-wire-key-32-bytes"
DESTINATION = "https://api.example.invalid/action"


@pytest.fixture
def setup(tmp_path):
    instance = InstanceIdentity(1234, "2026-09-21T00:00:00+00:00", "a" * 64, str(uuid4()))
    context = FixedExecutionContext(instance, "synthetic-document", str(uuid4()), "b" * 64)
    database = StateDatabase(tmp_path / "v3" / "state-v3.sqlite3", clock=time.time)
    store, coordinator = PreparedActionStore(database), InstanceCoordinator(database)
    paths = QueuePaths(tmp_path / "v3" / "queue", instance)
    client = DispatcherClientV3(
        paths,
        coordinator,
        secret=SECRET,
        trigger=lambda *args: None,
        clock=time.time,
        monotonic=time.monotonic,
        sleep=time.sleep,
    )
    binding = {
        "kind": "workflow",
        "module": None,
        "function": None,
        "workflow": "external_single",
        "contract_sha256": "c" * 64,
        "effects": ["external"],
        "callback_mode": "single",
        "preconditions": ["destination_approved"],
        "runtime_fingerprint": "d" * 64,
    }
    bindings = {"workflow.external_single": binding}
    current = [instance, context.document_id]
    consent = object()

    def approved(scope, evidence):
        return TrustedApproval(evidence is consent, str(uuid4()), "client_approval")

    controller = PreparedExternalActions(
        context=context,
        store=store,
        coordinator=coordinator,
        client=client,
        bindings=bindings,
        live_context=lambda: tuple(current),
        scope_validator=lambda binding, op, outputs, dest: dest == DESTINATION and not outputs,
        preconditions=lambda binding, op: ("destination_approved",),
        approval_verifier=approved,
    )
    operation = {
        "kind": "workflow",
        "capability_id": "workflow.external_single",
        "module": None,
        "function": None,
        "workflow": "external_single",
        "args": [],
        "kwargs": {"method": "POST"},
    }
    return locals()


def authorize(setup):
    controller = setup["controller"]
    prepared = controller.prepare_action(setup["operation"], outputs=[], destination=DESTINATION)
    controller.authorize_action(prepared["prepared_action_id"], setup["consent"])
    return setup["store"].get(prepared["prepared_action_id"])


def claim_for_plugin(setup, action):
    context, coordinator, store, paths = (
        setup[key] for key in ("context", "coordinator", "store", "paths")
    )
    owner = coordinator.claim_instance(context.instance, context.session_id, lease_seconds=120)
    assert store.claim_action(
        action.id,
        action_hash=action.action_hash,
        approval_id=action.approval_id,
        instance=context.instance,
        document_id=context.document_id,
    )
    request = action.request(deadline_at=iso_time(time.time() + 30), secret=SECRET)
    assert coordinator.register_ready(request, owner)
    assert coordinator.transition(
        action.request_id,
        instance=context.instance,
        expected="ready",
        state="dispatching",
        owner_token=owner,
    )
    paths.ensure()
    _publish(paths.file("inbox", action.request_id), request)
    port = DispatcherPortV3(
        paths,
        coordinator,
        secret=SECRET,
        clock=time.time,
        config_sha256=context.config_sha256,
        contract_sha256=action.payload["contract_sha256"],
    )
    assert port.claim_request(action.request_id) == request
    return request, port, owner


def callback_adapter(setup, submit):
    return CallbackAdapter(
        setup["store"],
        bindings=setup["bindings"],
        native_submit=submit,
        decode_request=lambda payload, secrets: {
            "method": payload["operation"]["kwargs"]["method"]
        },
        serialize_response=lambda value: value,
        evaluate_submission=lambda value: value,
        evaluate_http=lambda value: "success" if value["status_code"] == 200 else "failed",
        secret_resolver=lambda handle: b"unused-synthetic",
        live_context=lambda: tuple(setup["current"]),
    )


def test_prepare_has_fixed_ids_and_token_echo_is_not_approval(setup):
    controller = setup["controller"]
    prepared = controller.prepare_action(setup["operation"], outputs=[], destination=DESTINATION)
    assert (
        len({prepared[key] for key in ("request_id", "callback_id", "job_id", "monitor_id")}) == 4
    )
    with pytest.raises(StateConflict, match="TRUSTED_APPROVAL_REQUIRED"):
        controller.authorize_action(prepared["prepared_action_id"], prepared["action_sha256"])
    repeated = controller.prepare_action(
        setup["operation"],
        outputs=[],
        destination=DESTINATION,
        action_id=prepared["prepared_action_id"],
    )
    assert repeated["callback_id"] == prepared["callback_id"]
    with pytest.raises(StateConflict):
        controller.prepare_action(
            {**setup["operation"], "kwargs": {"method": "DELETE"}},
            outputs=[],
            destination=DESTINATION,
            action_id=prepared["prepared_action_id"],
        )


def test_pid_reuse_or_document_change_invalidates_approval(setup):
    action = authorize(setup)
    old = setup["instance"]
    setup["current"][0] = InstanceIdentity(
        old.pid, "2026-09-21T01:00:00+00:00", old.executable_identity, old.plugin_session_nonce
    )
    with pytest.raises(StateConflict, match="STALE"):
        setup["controller"].submit(action.id)
    assert setup["store"].get(action.id).state == "authorized"


def test_nullable_instance_rejected_before_preparation():
    with pytest.raises(ValueError, match="RESOLVED_BOOTSTRAP"):
        FixedExecutionContext(None, "doc", str(uuid4()), "b" * 64)


def test_common_prepared_claim_has_one_winner(setup):
    action = authorize(setup)

    def claim():
        # SQLite lock contention is an error, not a claim result, so retry it a bounded number
        # of times. The assertion then measures the one-winner CAS guarantee itself instead of
        # the timing luck of two threads hitting the database.
        import sqlite3
        import time

        for _ in range(200):
            try:
                return setup["store"].claim_action(
                    action.id,
                    action_hash=action.action_hash,
                    approval_id=action.approval_id,
                    instance=setup["instance"],
                    document_id=setup["context"].document_id,
                )
            except sqlite3.OperationalError as error:
                if "locked" not in str(error):
                    raise
                time.sleep(0.005)
        raise AssertionError("CLAIM_CONTENTION_NOT_RESOLVED")

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(lambda _: claim(), range(2)))
    assert sum(outcomes) == 1


def test_raw_credentials_and_query_tokens_never_enter_actions(setup):
    with pytest.raises(ValueError):
        setup["controller"].prepare_action(
            {**setup["operation"], "kwargs": {"Authorization": "Bearer PRIVATE"}},
            outputs=[],
            destination=DESTINATION,
        )
    with pytest.raises(ValueError):
        setup["controller"].prepare_action(
            setup["operation"], outputs=[], destination=DESTINATION + "?token=PRIVATE"
        )
    with setup["database"].connection() as db:
        assert db.execute("SELECT count(*) FROM actions").fetchone()[0] == 0


def test_callback_kept_alive_and_late_callback_does_not_finish_new_action(setup):
    callbacks = []

    def native(request, on_response, on_finished):
        callbacks.append(on_response)
        return True

    adapter = callback_adapter(setup, native)
    first = authorize(setup)
    request, port, owner = claim_for_plugin(setup, first)
    receipt = adapter.submit(request, port)
    assert receipt["operation_result"]["api_outcome"] == "success"
    summary = NativeCodec().decode(receipt["operation_result"]["result"])
    assert summary["native_submission"] == "accepted" and summary["http_outcome"] == "not_observed"
    setup["store"].finish_action(first.id, state="submitted", result=summary)
    setup["coordinator"].release_instance(setup["instance"], owner)
    second = authorize(setup)
    request2, port2, owner2 = claim_for_plugin(setup, second)
    adapter.submit(request2, port2)
    callbacks[0](
        {"status_code": 500, "headers": {"Authorization": "PRIVATE"}, "message": "remote failed"}
    )
    first_state = setup["controller"].resume_observation(first.id)
    second_state = setup["controller"].resume_observation(second.id)
    assert first_state["result"]["http_outcome"] == "failed"
    assert "PRIVATE" not in canonical_bytes(first_state).decode()
    assert second_state["submission_state"] == "submitting"
    callbacks[0]({"status_code": 200})
    assert setup["store"].resume_observation(first.id)["result"]["http_outcome"] == "failed"
    callbacks[1]({"status_code": 200})
    assert setup["store"].resume_observation(second.id)["result"]["http_outcome"] == "success"


def test_native_cas_prevents_reconstructed_adapter_from_replay(setup):
    calls = []

    def submit(request, response, finished):
        return calls.append(request) or True

    action = authorize(setup)
    request, port, _ = claim_for_plugin(setup, action)
    callback_adapter(setup, submit).submit(request, port)
    with pytest.raises(StateConflict, match="REPLAY_FORBIDDEN"):
        callback_adapter(setup, submit).submit(request, port)
    assert len(calls) == 1


def test_observation_cancel_does_not_cancel_http_or_replay(setup):
    calls, callbacks = [], []

    def submit(request, response, finished):
        calls.append(request)
        callbacks.append(response)
        return True

    action = authorize(setup)
    request, port, _ = claim_for_plugin(setup, action)
    callback_adapter(setup, submit).submit(request, port)
    cancelled = setup["controller"].cancel_observation(action.id)
    assert (
        cancelled["observation_cancelled"] is True
        and cancelled["external_request_cancelled"] is False
    )
    for _ in range(3):
        assert setup["controller"].resume_observation(action.id)["replay_allowed"] is False
    callbacks[0]({"status_code": 200})
    assert len(calls) == 1
    assert setup["store"].resume_observation(action.id)["result"]["http_outcome"] == "success"


def test_opaque_store_expiry_and_revocation_without_windows(tmp_path):
    now, protected = [1000.0], []

    # Explicit reversible TEST cipher. This test makes no DPAPI-security claim.
    def transform(raw):
        return bytes(value ^ 0xA5 for value in raw)

    store = DPAPISecretStore(
        tmp_path / "v3" / "secrets-v3",
        clock=lambda: now[0],
        protect=transform,
        unprotect=transform,
        restrict=lambda path: protected.append(path),
    )
    reference = store.put(b"SYNTHETIC-PRIVATE", ttl=20)
    assert store.describe(reference["handle"]) == reference
    assert store.resolve(reference["handle"]) == b"SYNTHETIC-PRIVATE"
    blobs = list((tmp_path / "v3" / "secrets-v3").glob("*.dpapi"))
    assert len(blobs) == 1 and b"SYNTHETIC-PRIVATE" not in blobs[0].read_bytes()
    assert len(protected) == 2
    now[0] = 1021
    with pytest.raises(SecretStoreError, match="EXPIRED"):
        store.resolve(reference["handle"])
    store.revoke(reference["handle"])
    assert not blobs[0].exists()


def advanced(setup, observer):
    context, coordinator = setup["context"], setup["coordinator"]

    class Session:
        def checkpoint(self, record):
            return {"valid": True, "evidence_origin": "synthetic"}

        @contextmanager
        def writer(self):
            token = coordinator.claim_instance(context.instance, context.session_id)
            try:
                yield token
            finally:
                with suppress(StateConflict):
                    coordinator.release_instance(context.instance, token)

    session = Session()
    binding = {
        "kind": "workflow",
        "module": None,
        "function": None,
        "workflow": "advanced_trim",
        "contract_sha256": "c" * 64,
        "effects": ["scene_write"],
        "runtime_fingerprint": "d" * 64,
        "preconditions": ["target_resolved"],
    }
    contract = AdvancedContract(
        "ui.trim",
        "trim",
        "ui",
        binding,
        {},
        "trim_count_and_target",
        ui_action="click",
        selector={"automation_id": "reviewed-trim", "control_type": "Button"},
    )
    deliveries = []
    dispatcher = AdvancedDispatcher(
        session,
        context,
        {"ui.trim": contract},
        live_context=lambda: tuple(setup["current"]),
        preconditions=lambda contract, values: ("target_resolved",),
        approval_verifier=lambda scope, evidence: TrustedApproval(
            evidence is setup["consent"], str(uuid4()), "client_approval"
        ),
        operation_factories={},
        output_roots=(),
        reserved_roots=(),
        ui_journal=AdvancedUIJournal(setup["paths"], coordinator, secret=SECRET),
        ui_executor=lambda **kwargs: deliveries.append(kwargs) or {"input_attempted": True},
        semantic_observer=lambda contract, values, request_id, delivery: observer(
            session, request_id
        ),
    )
    return dispatcher, deliveries, session


def test_advanced_selector_override_never_reaches_executor(setup):
    dispatcher, deliveries, _ = advanced(setup, lambda session, request: None)
    with pytest.raises(StateConflict, match="OVERRIDE"):
        dispatcher.invoke(
            "ui.trim", {"selector": {"title": "Login"}}, approval_evidence=setup["consent"]
        )
    assert deliveries == []
    assert dispatcher.invoke("unknown-retopo", {})["reason_code"] == "ADVANCED_PROFILE_UNAVAILABLE"


def test_pixel_only_ui_evidence_does_not_complete_and_quarantines_owner(setup):
    dispatcher, deliveries, _ = advanced(
        setup,
        lambda session, request: SemanticObservation(
            session,
            request,
            "trim_count_and_target",
            True,
            "applied",
            {"pixel_changed": True},
            "synthetic",
        ),
    )
    result = dispatcher.invoke("ui.trim", {}, approval_evidence=setup["consent"])
    assert len(deliveries) == 1 and result["effect_state"] == "unknown"
    assert setup["coordinator"].inventory()["writers"][0]["recovery_required"] is True


def test_semantic_ui_measurement_is_journaled_before_owner_release(setup):
    dispatcher, deliveries, _ = advanced(
        setup,
        lambda session, request: SemanticObservation(
            session,
            request,
            "trim_count_and_target",
            True,
            "applied",
            {"target_id": "fixture", "trim_count": 1},
            "synthetic",
        ),
    )
    result = dispatcher.invoke("ui.trim", {}, approval_evidence=setup["consent"])
    assert result["api_outcome"] == "success" and result["postcondition_state"] == "passed"
    assert setup["coordinator"].inventory()["writers"] == []
    assert len(deliveries) == 1


def test_authentication_dialog_never_submitted(setup):
    dispatcher, deliveries, _ = advanced(setup, lambda session, request: None)
    dispatcher.contracts["ui.trim"] = replace(
        dispatcher.contracts["ui.trim"], dialog_classification="authentication"
    )
    result = dispatcher.invoke("ui.trim", {}, approval_evidence=setup["consent"])
    assert result["reason_code"] == "AUTHENTICATION_REQUIRES_USER"
    assert deliveries == []


def test_real_prepared_controller_submits_once_and_resume_only_reads(setup):
    action = authorize(setup)
    sent = []

    def submit(request, owner, *, timeout):
        sent.append(request["request_id"])
        coordinator, paths = setup["coordinator"], setup["paths"]
        coordinator.register_ready(request, owner)
        coordinator.transition(
            request["request_id"],
            instance=setup["instance"],
            expected="ready",
            state="dispatching",
            owner_token=owner,
        )
        paths.ensure()
        _publish(paths.file("inbox", request["request_id"]), request)
        port = DispatcherPortV3(
            paths,
            coordinator,
            secret=SECRET,
            clock=time.time,
            config_sha256=setup["context"].config_sha256,
            contract_sha256=action.payload["contract_sha256"],
        )
        port.claim_request(request["request_id"])
        port.mark_native_started(request["request_id"])
        result = {
            "protocol_version": 3,
            "request_id": request["request_id"],
            "transport_state": "responded",
            "api_outcome": "success",
            "postcondition_state": "passed",
            "effect_state": "applied",
            "native_started": True,
            "reason_code": None,
            "result": True,
            "evidence_origin": "synthetic",
            "artifacts": [],
        }
        return port.write_result(request["request_id"], result)["operation_result"]

    setup["client"].submit_v3 = submit
    first = setup["controller"].submit(action.id)
    second = setup["controller"].submit(action.id)
    assert first["native_submission"] == "submitted" and first["http_outcome"] == "not_observed"
    assert second["replay_allowed"] is False and sent == [action.request_id]
