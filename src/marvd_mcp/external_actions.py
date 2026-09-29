"""Prepared external effects: fixed scope, trusted approval, one submission, observation only."""

from __future__ import annotations

import time
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from .ipc_v3 import DispatcherClientV3
from .policy import OperationContext, evaluate_effects
from .shared.codec import canonical_bytes, digest, loads
from .shared.protocol import (
    InstanceIdentity,
    iso_time,
    positive_seconds,
    sha256,
    strict_uuid,
    validate_operation,
)
from .state.coordinator import InstanceCoordinator
from .state.db import InstanceBusy, StateConflict
from .state.prepared import PreparedAction, PreparedActionStore, require_secret_free


@dataclass(frozen=True)
class TrustedApproval:
    """Return only from an injected trusted client/local-policy approval verifier."""

    approved: bool
    approval_id: str
    basis: str

    def __post_init__(self):
        strict_uuid(self.approval_id)
        if type(self.approved) is not bool or self.basis not in {"client_approval", "local_policy"}:
            raise ValueError("TRUSTED_APPROVAL_INVALID")


@dataclass(frozen=True)
class FixedExecutionContext:
    instance: InstanceIdentity
    document_id: str
    session_id: str
    config_sha256: str

    def __post_init__(self):
        if not isinstance(self.instance, InstanceIdentity) or not self.document_id:
            raise ValueError("RESOLVED_BOOTSTRAP_CONTEXT_REQUIRED")
        strict_uuid(self.session_id)
        sha256(self.config_sha256)


def action_scope(action: PreparedAction) -> dict:
    return {
        "prepared_action_id": action.id,
        "action_sha256": action.action_hash,
        "request_id": action.request_id,
        "callback_id": action.callback_id,
        "job_id": action.job_id,
        "monitor_id": action.monitor_id,
        "expires_at": action.expires_at,
        "payload": action.payload,
    }


class PreparedExternalActions:
    """All dependencies are trusted host objects; none can be selected by wire input.

    scope_validator(binding, operation, outputs, destination) must enforce the
    reviewed endpoint and ALL path roles and return True. preconditions is a live
    observer. approval_verifier(scope,evidence) validates consent; echoing a token
    or action hash alone has no authority. writer may be session.writer for scene
    checkpoints; otherwise the shared coordinator is used directly.
    """

    def __init__(
        self,
        *,
        context: FixedExecutionContext,
        store: PreparedActionStore,
        coordinator: InstanceCoordinator,
        client: DispatcherClientV3,
        bindings: dict,
        live_context: Callable[[], tuple[InstanceIdentity, str]],
        scope_validator: Callable,
        preconditions: Callable,
        approval_verifier: Callable[[dict, Any], TrustedApproval],
        secret_metadata: Callable[[str], dict] | None = None,
        checkpoint: Callable[[], dict] | None = None,
        writer: Callable | None = None,
        clock: Callable[[], float] = time.time,
    ):
        if client.paths.instance != context.instance:
            raise ValueError("TRANSPORT_INSTANCE_MISMATCH")
        if not (
            store.database.path == coordinator.database.path == client.coordinator.database.path
        ):
            raise ValueError("SHARED_V3_DATABASE_REQUIRED")
        self.context, self.store, self.coordinator, self.client = (
            context,
            store,
            coordinator,
            client,
        )
        self.bindings = loads(canonical_bytes(bindings))
        self.live_context, self.scope_validator, self.preconditions = (
            live_context,
            scope_validator,
            preconditions,
        )
        self.approval_verifier, self.secret_metadata = approval_verifier, secret_metadata
        self.checkpoint, self.writer, self.clock = checkpoint, writer, clock

    def _identity(self, action: PreparedAction | None = None) -> None:
        actual, document = self.live_context()
        if actual != self.context.instance or document != self.context.document_id:
            raise StateConflict("APPROVAL_INSTANCE_OR_DOCUMENT_STALE")
        if action is not None:
            payload = action.payload
            if (
                payload["instance"] != actual.to_dict()
                or payload["document_id"] != document
                or payload["session_id"] != self.context.session_id
                or payload["config_sha256"] != self.context.config_sha256
            ):
                raise StateConflict("PREPARED_CONTEXT_STALE")

    def _policy(self, operation: dict, outputs: list, destination: Any, *, approved: bool) -> dict:
        validate_operation(operation)
        binding = self.bindings.get(operation["capability_id"])
        if not binding or any(
            binding.get(key) != operation[key] for key in ("kind", "module", "function", "workflow")
        ):
            raise StateConflict("EXTERNAL_BINDING_UNRESOLVED")
        effects = frozenset(binding.get("effects", ()))
        if "external" not in effects:
            raise StateConflict("EXTERNAL_EFFECT_CONTRACT_REQUIRED")
        if self.scope_validator(binding, operation, outputs, destination) is not True:
            raise StateConflict("EXTERNAL_DESTINATION_OR_PATH_REJECTED")
        observed = frozenset(self.preconditions(binding, operation))
        context = OperationContext(
            operation["capability_id"],
            effects,
            instance=self.context.instance.to_dict(),
            document_id=self.context.document_id,
            contract_sha256=binding["contract_sha256"],
            config_sha256=self.context.config_sha256,
            required_preconditions=tuple(binding.get("preconditions", ())),
            observed_preconditions=observed,
        )
        decision = evaluate_effects(context, approved_scope=approved)
        if not decision.permitted and (approved or decision.reason_code != "APPROVAL_REQUIRED"):
            raise StateConflict(decision.reason_code)
        if decision.checkpoint_required and (self.checkpoint is None or self.writer is None):
            raise StateConflict("EXTERNAL_SCENE_CHECKPOINT_OWNER_ADAPTER_REQUIRED")
        return binding

    def prepare_action(
        self,
        operation: dict,
        *,
        outputs: list,
        destination: Any,
        plan_sha256: str | None = None,
        secret_handles: list[dict] | None = None,
        ttl: float = 300,
        action_id: str | None = None,
    ) -> dict:
        self._identity()
        operation = loads(require_secret_free(operation))
        outputs, destination = (
            loads(require_secret_free(outputs)),
            loads(require_secret_free(destination)),
        )
        binding = self._policy(operation, outputs, destination, approved=False)
        handles = loads(require_secret_free(secret_handles or []))
        for reference in handles:
            if self.secret_metadata is None or set(reference) != {"handle", "expires_at"}:
                raise StateConflict("SECRET_METADATA_PROVIDER_REQUIRED")
            actual = self.secret_metadata(reference["handle"])
            if actual != reference or reference["expires_at"] <= self.clock():
                raise StateConflict("SECRET_SCOPE_STALE")
        semantic = {
            "operation": operation,
            "outputs": outputs,
            "destination": destination,
            "secret_handles": handles,
            "instance": self.context.instance.to_dict(),
            "document_id": self.context.document_id,
        }
        action = self.store.prepare_action(
            instance=self.context.instance,
            document_id=self.context.document_id,
            session_id=self.context.session_id,
            transaction_id=self.context.session_id,
            operation=operation,
            outputs=outputs,
            destination=destination,
            plan_sha256=plan_sha256 or digest(semantic),
            config_sha256=self.context.config_sha256,
            contract_sha256=binding["contract_sha256"],
            ttl=ttl,
            secret_handles=handles,
            action_id=action_id,
        )
        return {**action_scope(action), "state": action.state, "approval_required": True}

    def authorize_action(self, action_id: str, evidence: Any) -> dict:
        action = self.store.get(action_id)
        self._identity(action)
        decision = self.approval_verifier(action_scope(action), evidence)
        if not isinstance(decision, TrustedApproval) or decision.approved is not True:
            raise StateConflict("TRUSTED_APPROVAL_REQUIRED")
        approved = self.store.authorize_action(
            action.id,
            action_hash=action.action_hash,
            instance=self.context.instance,
            document_id=self.context.document_id,
            approval_id=decision.approval_id,
            approval_basis=decision.basis,
        )
        return {**action_scope(approved), "state": approved.state, "approval_basis": decision.basis}

    @contextmanager
    def _writer(self, report: dict, timeout: float):
        if self.writer is not None:
            with self.writer() as token:
                yield token
            return
        token = self.coordinator.claim_instance(
            self.context.instance, self.context.session_id, lease_seconds=max(30, timeout + 5)
        )
        try:
            yield token
        finally:
            try:
                self.coordinator.release_instance(self.context.instance, token)
            except InstanceBusy:
                report["recovery_required"] = True

    def submit(self, action_id: str, *, timeout: float = 120) -> dict:
        action = self.store.get(action_id)
        self._identity(action)
        if action.state in {"submitting", "submitted", "unknown", "observed", "rejected"}:
            return self.resume_observation(
                action_id
            )  # Never construct a new request for this action.
        if action.state != "authorized" or action.approval_id is None:
            raise StateConflict("ACTION_NOT_AUTHORIZED")
        timeout = min(positive_seconds(timeout), action.expires_at - self.clock())
        if timeout <= 0:
            raise StateConflict("APPROVAL_EXPIRED")
        payload = action.payload
        binding = self._policy(
            payload["operation"], payload["outputs"], payload["destination"], approved=True
        )
        if binding["contract_sha256"] != payload["contract_sha256"]:
            raise StateConflict("APPROVAL_CONTRACT_STALE")
        report = {
            "prepared_action_id": action.id,
            "request_id": action.request_id,
            "callback_id": action.callback_id,
            "job_id": action.job_id,
            "monitor_id": action.monitor_id,
            "native_submission": "not_submitted",
            "http_outcome": "not_observed",
            "recovery_required": False,
        }
        with self._writer(report, timeout) as owner:
            self._identity(action)
            if not self.store.claim_action(
                action.id,
                action_hash=action.action_hash,
                approval_id=action.approval_id,
                instance=self.context.instance,
                document_id=self.context.document_id,
            ):
                return self.resume_observation(action_id)
            try:
                if set(binding["effects"]) & {"scene_write", "destructive"}:
                    checkpoint = self.checkpoint()
                    if checkpoint.get("valid") is not True:
                        raise StateConflict("CHECKPOINT_INVALID")
                self._identity(action)
                deadline = min(action.expires_at, self.clock() + timeout)
                request = action.request(deadline_at=iso_time(deadline), secret=self.client.secret)
                result = self.client.submit_v3(
                    request, owner, timeout=min(timeout, deadline - self.clock())
                )
                report["operation_result"] = result
                accepted = (
                    result["transport_state"] == "responded"
                    and result["api_outcome"] == "success"
                    and result["postcondition_state"] == "passed"
                )
                unstarted = result["transport_state"] == "not_submitted" or (
                    result["transport_state"] == "responded"
                    and result["native_started"] is False
                    and result["api_outcome"] == "not_called"
                )
                state = "submitted" if accepted else "rejected" if unstarted else "unknown"
                report["native_submission"] = state
                if result["effect_state"] == "unknown" or result["transport_state"] == "uncertain":
                    report["recovery_required"] = True
                try:
                    self.store.finish_action(action.id, state=state, result=report)
                except StateConflict:
                    if self.store.get(action.id).state != "observed":
                        raise
            except Exception:
                # A transport exception can follow durable publication. Never roll
                # the immutable action back to prepared/authorized for a retry.
                report.update(
                    native_submission="unknown",
                    recovery_required=True,
                    reason_code="EXTERNAL_SUBMISSION_UNCERTAIN",
                )
                if self.store.get(action.id).state == "submitting":
                    self.store.finish_action(action.id, state="unknown", result=report)
        report["observation"] = self.store.resume_observation(action.id)
        return report

    def cancel_observation(self, action_id: str) -> dict:
        self.store.cancel_observation(action_id)
        return self.resume_observation(action_id)

    def resume_observation(self, action_id: str) -> dict:
        # No native/client/secret lookup or live-instance selection on recovery.
        return self.store.resume_observation(action_id)
