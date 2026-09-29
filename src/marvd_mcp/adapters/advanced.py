"""Named reviewed advanced API/UI routes through shared policy, ownership and journal."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

from ..external_actions import FixedExecutionContext, TrustedApproval
from ..ipc_v3 import DispatcherPortV3, QueuePaths, _publish
from ..policy import OperationContext, evaluate_effects
from ..policy.paths import PathArgumentSpec, validate_path_arguments
from ..results import evaluate_result
from ..shared.codec import canonical_bytes, digest, loads
from ..shared.protocol import positive_seconds, sha256
from ..state.coordinator import InstanceCoordinator
from ..state.db import StateConflict
from ..state.prepared import PreparedActionStore, require_secret_free


@dataclass(frozen=True)
class AdvancedContract:
    """Installed config, not request input. Missing profiles stay independently blocked."""

    name: str
    profile: str
    route: str
    binding: dict
    argument_types: dict[str, str]
    postcondition: str
    ui_action: str | None = None
    selector: dict | None = None
    ui_constants: dict | None = None
    dialog_classification: str = "none"

    def __post_init__(self):
        if (
            not self.name
            or not self.profile
            or self.route not in {"api", "ui"}
            or not self.postcondition
        ):
            raise ValueError("ADVANCED_CONTRACT_INVALID")
        sha256(self.binding["contract_sha256"])
        if not self.binding.get("runtime_fingerprint"):
            raise ValueError("ADVANCED_RUNTIME_BINDING_REQUIRED")
        if self.dialog_classification not in {"none", "reviewed_noncredential", "authentication"}:
            raise ValueError("DIALOG_CLASSIFICATION_REQUIRED")
        if self.route == "ui" and (not self.selector or not self.ui_action):
            raise ValueError("REVIEWED_UI_SELECTOR_REQUIRED")
        if set(self.argument_types) & set(self.ui_constants or {}):
            raise ValueError("REVIEWED_UI_CONSTANT_OVERRIDE")
        if self.ui_action == "hotkey" and "keys" not in (self.ui_constants or {}):
            raise ValueError("REVIEWED_FIXED_HOTKEY_REQUIRED")
        if (self.selector or {}).get(
            "dialog_confirm"
        ) and self.dialog_classification != "reviewed_noncredential":
            raise ValueError("DIALOG_CONFIRM_CLASSIFICATION_REQUIRED")
        if self.route == "api" and self.postcondition not in self.binding.get(
            "required_postconditions", ()
        ):
            raise ValueError("SAME_REQUEST_ADVANCED_POSTCONDITION_REQUIRED")
        for name in ("binding", "argument_types", "selector", "ui_constants"):
            value = getattr(self, name)
            if value is not None:
                object.__setattr__(self, name, loads(canonical_bytes(value)))


@dataclass(frozen=True)
class SemanticObservation:
    source: object
    request_id: str
    postcondition: str
    passed: bool | None
    effect_state: str
    measurements: dict
    evidence_id: str


def semantic_measurement_covers_target(measurements: dict) -> bool:
    """A screenshot, a changed pixel or a present selector is not evidence of the action.

    The observer has to name something the action was supposed to change, otherwise the UI
    journal quarantines the writer instead of reporting a completed edit.
    """
    return bool(measurements) and bool(
        set(measurements) - {"pixel_changed", "selector_present", "screenshot"}
    )


class AdvancedUIJournal:
    """Host-side UI execution has the SAME prepared/journal CAS as native requests.

    The executor is a bounded trusted worker, called only after durable native_started.
    It must use the shared desktop lock and verify process/window/focus immediately
    before input. Unknown input or missing semantic evidence retains writer recovery.
    """

    def __init__(
        self,
        paths: QueuePaths,
        coordinator: InstanceCoordinator,
        *,
        secret: bytes,
        clock: Callable[[], float] = time.time,
    ):
        self.paths, self.coordinator, self.secret, self.clock = paths, coordinator, secret, clock
        self.store = PreparedActionStore(coordinator.database)

    def invoke(
        self,
        context: FixedExecutionContext,
        operation: dict,
        contract: AdvancedContract,
        *,
        owner_token: str,
        approval: TrustedApproval,
        scope: dict,
        timeout: float,
        executor: Callable[[str], dict],
        observer: Callable[[str, dict], SemanticObservation],
        observation_source: object,
    ) -> dict:
        if self.paths.instance != context.instance:
            raise StateConflict("UI_JOURNAL_INSTANCE_MISMATCH")
        action = self.store.prepare_action(
            instance=context.instance,
            document_id=context.document_id,
            session_id=context.session_id,
            transaction_id=str(uuid4()),
            operation=operation,
            outputs=scope["paths"],
            destination=scope.get("destination"),
            plan_sha256=digest(scope),
            config_sha256=context.config_sha256,
            contract_sha256=contract.binding["contract_sha256"],
            ttl=timeout + 5,
        )
        self.store.authorize_action(
            action.id,
            action_hash=action.action_hash,
            instance=context.instance,
            document_id=context.document_id,
            approval_id=approval.approval_id,
            approval_basis=approval.basis,
        )
        if not self.store.claim_action(
            action.id,
            action_hash=action.action_hash,
            approval_id=approval.approval_id,
            instance=context.instance,
            document_id=context.document_id,
        ):
            raise StateConflict("UI_ACTION_ALREADY_CLAIMED")
        from ..shared.protocol import iso_time

        request = action.request(deadline_at=iso_time(self.clock() + timeout), secret=self.secret)
        self.paths.ensure()
        self.coordinator.register_ready(request, owner_token)
        if not self.coordinator.transition(
            action.request_id,
            instance=context.instance,
            expected="ready",
            state="dispatching",
            owner_token=owner_token,
        ):
            raise StateConflict("UI_DISPATCH_CAS_LOST")
        try:
            _publish(self.paths.file("inbox", action.request_id), request)
            port = DispatcherPortV3(
                self.paths,
                self.coordinator,
                secret=self.secret,
                clock=self.clock,
                config_sha256=context.config_sha256,
                contract_sha256=contract.binding["contract_sha256"],
            )
            if port.claim_request(action.request_id) is None:
                raise StateConflict("UI_CLAIM_LOST")
            port.mark_native_started(action.request_id)
            observed, delivery, error = None, None, None
            try:
                delivery = executor(action.request_id)
                observed = observer(action.request_id, delivery)
                if (
                    not isinstance(observed, SemanticObservation)
                    or observed.source is not observation_source
                    or observed.request_id != action.request_id
                    or observed.postcondition != contract.postcondition
                    or not observed.evidence_id
                    or type(observed.passed) not in (bool, type(None))
                ):
                    raise ValueError("SEMANTIC_OBSERVATION_INVALID")
                if not semantic_measurement_covers_target(observed.measurements):
                    raise ValueError("SEMANTIC_TARGET_MEASUREMENT_REQUIRED")
            except Exception as exc:
                error, observed = exc, None
            passed = observed.passed if observed is not None else None
            result = evaluate_result(
                request_id=action.request_id,
                rule="BooleanSuccess",
                value=passed,
                effects=frozenset(contract.binding["effects"]),
                required_postconditions=(contract.postcondition,),
                observations={contract.postcondition: passed},
                native_started=True,
                exception=error,
                effect_observation=observed.effect_state if observed else "unknown",
                evidence_origin="host_observation",
            ).to_dict()
            receipt = port.write_result(action.request_id, result)
            self.store.finish_action(
                action.id,
                state="submitted" if passed is True else "unknown",
                result=receipt["operation_result"],
            )
            return receipt["operation_result"]
        except Exception:
            self.coordinator.mark_unknown(action.request_id, reason_code="UI_EXECUTION_UNCERTAIN")
            if self.store.get(action.id).state == "submitting":
                self.store.finish_action(
                    action.id, state="unknown", result={"reason_code": "UI_EXECUTION_UNCERTAIN"}
                )
            raise


class AdvancedDispatcher:
    def __init__(
        self,
        session: Any,
        context: FixedExecutionContext,
        contracts: dict[str, AdvancedContract],
        *,
        live_context: Callable,
        preconditions: Callable,
        approval_verifier: Callable,
        operation_factories: dict[str, Callable],
        output_roots: tuple[Path, ...],
        reserved_roots: tuple[Path, ...],
        ui_journal: AdvancedUIJournal | None = None,
        ui_executor: Callable | None = None,
        semantic_observer: Callable | None = None,
        external_actions: Any = None,
        path_validator: Callable | None = None,
    ):
        self.session, self.context, self.contracts = session, context, dict(contracts)
        self.live_context, self.preconditions, self.approval_verifier = (
            live_context,
            preconditions,
            approval_verifier,
        )
        self.operation_factories, self.output_roots, self.reserved_roots = (
            operation_factories,
            output_roots,
            reserved_roots,
        )
        self.ui_journal, self.ui_executor, self.semantic_observer = (
            ui_journal,
            ui_executor,
            semantic_observer,
        )
        self.external_actions, self.path_validator = external_actions, path_validator

    def _scope(
        self, contract: AdvancedContract, values: dict, operation: dict
    ) -> tuple[dict, OperationContext]:
        actual, document = self.live_context()
        if actual != self.context.instance or document != self.context.document_id:
            raise StateConflict("ADVANCED_CONTEXT_STALE")
        binding = contract.binding
        specs = tuple(
            PathArgumentSpec(
                item["name"],
                item.get("position"),
                item["direction"],
                item.get("kind", "file"),
                tuple(item.get("extensions", ())),
                item.get("required", True),
            )
            for item in binding.get("paths", ())
        )
        if self.path_validator is not None:
            paths = self.path_validator(specs, operation["args"], operation["kwargs"])
        else:
            paths = validate_path_arguments(
                specs,
                operation["args"],
                operation["kwargs"],
                output_roots=self.output_roots,
                reserved_roots=self.reserved_roots,
            )
        if any(item.get("host_state") != "observed" for item in paths):
            raise StateConflict("ADVANCED_HOST_PATH_OBSERVATION_REQUIRED")
        observed = frozenset(self.preconditions(contract, values))
        context = OperationContext(
            contract.name,
            frozenset(binding["effects"]),
            instance=actual.to_dict(),
            document_id=document,
            contract_sha256=binding["contract_sha256"],
            config_sha256=self.context.config_sha256,
            required_preconditions=tuple(binding.get("preconditions", ())),
            observed_preconditions=observed,
        )
        return {
            "name": contract.name,
            "profile": contract.profile,
            "instance": actual.to_dict(),
            "document_id": document,
            "contract_sha256": binding["contract_sha256"],
            "operation": operation,
            "paths": paths,
            "selector": contract.selector,
            "action": contract.ui_action,
            "arguments": values,
            "destination": binding.get("destination"),
        }, context

    def invoke(
        self,
        name: str,
        arguments: dict,
        *,
        approval_evidence: Any = None,
        secret_handles: list[dict] | None = None,
        timeout: float = 30,
    ) -> dict:
        contract = self.contracts.get(name)
        if contract is None:
            return {
                "status": "blocked",
                "profile": name,
                "reason_code": "ADVANCED_PROFILE_UNAVAILABLE",
            }
        timeout = positive_seconds(timeout)
        if contract.route == "ui" and timeout > 30:
            raise ValueError("ADVANCED_UI_TIMEOUT_BOUND_EXCEEDED")
        values = loads(require_secret_free(arguments))
        forbidden = {
            "selector",
            "window",
            "pid",
            "hwnd",
            "process",
            "capability_id",
            "dialog_confirm",
        }
        if set(values) & forbidden or set(values) != set(contract.argument_types):
            raise StateConflict("ADVANCED_ARGUMENT_OR_SELECTOR_OVERRIDE")
        from ..contracts.binding import validate_type
        from ..docs_api import parse_type

        for key, annotation in contract.argument_types.items():
            validate_type(values[key], parse_type(annotation))
        if contract.dialog_classification == "authentication":
            return {
                "status": "input_required",
                "profile": contract.profile,
                "reason_code": "AUTHENTICATION_REQUIRES_USER",
            }
        if (
            contract.ui_action == "dialog_confirm"
            and contract.dialog_classification != "reviewed_noncredential"
        ):
            raise StateConflict("AUTHENTICATION_DIALOG_NOT_AUTOMATED")
        if contract.route == "api":
            factory = self.operation_factories.get(name)
            if factory is None:
                return {
                    "status": "blocked",
                    "profile": contract.profile,
                    "reason_code": "ADVANCED_NATIVE_ADAPTER_REQUIRED",
                }
            operation = factory(values)
            if any(
                operation.get(key) != contract.binding.get(key)
                for key in ("kind", "module", "function", "workflow")
            ):
                raise StateConflict("ADVANCED_NATIVE_ROUTE_MISMATCH")
        else:
            if (
                self.ui_journal is None
                or self.ui_executor is None
                or self.semantic_observer is None
            ):
                return {
                    "status": "blocked",
                    "profile": contract.profile,
                    "reason_code": "BOUNDED_UI_SEMANTIC_ADAPTER_REQUIRED",
                }
            operation = {
                "kind": "workflow",
                "capability_id": name,
                "module": None,
                "function": None,
                "workflow": contract.binding["workflow"],
                "args": [],
                "kwargs": values,
            }
        if operation.get("capability_id") != name:
            raise StateConflict("ADVANCED_CAPABILITY_MISMATCH")
        scope, context = self._scope(contract, values, operation)
        if context.effects & {"external"} and contract.route == "api":
            if self.external_actions is None:
                return {
                    "status": "blocked",
                    "profile": contract.profile,
                    "reason_code": "PREPARED_EXTERNAL_ADAPTER_REQUIRED",
                }
            prepared = self.external_actions.prepare_action(
                operation,
                outputs=scope["paths"],
                destination=scope["destination"],
                secret_handles=secret_handles,
                ttl=timeout + 5,
            )
            self.external_actions.authorize_action(
                prepared["prepared_action_id"], approval_evidence
            )
            return self.external_actions.submit(prepared["prepared_action_id"], timeout=timeout)
        if secret_handles:
            raise StateConflict("SECRET_HANDLES_REQUIRE_PREPARED_EXTERNAL_ROUTE")
        approval = self.approval_verifier(scope, approval_evidence)
        if not isinstance(approval, TrustedApproval) or approval.approved is not True:
            raise StateConflict("TRUSTED_ADVANCED_APPROVAL_REQUIRED")
        decision = evaluate_effects(context, approved_scope=True)
        if not decision.permitted:
            raise StateConflict(decision.reason_code)
        if (
            contract.ui_action in {"pointer_click", "pointer_drag"}
            and not {"viewport_observed", "zoom_observed", "tool_mode_observed", "target_resolved"}
            <= context.observed_preconditions
        ):
            raise StateConflict("CANVAS_GESTURE_CONTEXT_REQUIRED")
        with self.session.writer() as owner:
            current, current_context = self._scope(contract, values, operation)
            if digest(current) != digest(scope):
                raise StateConflict("ADVANCED_APPROVAL_STALE")
            if set(context.required_preconditions) - current_context.observed_preconditions:
                raise StateConflict("ADVANCED_PRECONDITION_CHANGED")
            if decision.checkpoint_required:
                checkpoint = self.session.checkpoint({})
                if checkpoint.get("valid") is not True:
                    return {
                        "status": "blocked",
                        "profile": contract.profile,
                        "reason_code": "CHECKPOINT_INVALID",
                        "checkpoint": checkpoint,
                    }
            if contract.route == "api":
                return self.session.call(
                    operation,
                    timeout=timeout,
                    observed_preconditions=tuple(current_context.observed_preconditions),
                )
            return self.ui_journal.invoke(
                self.context,
                operation,
                contract,
                owner_token=owner,
                approval=approval,
                scope=scope,
                timeout=timeout,
                observation_source=self.session,
                executor=lambda request_id: self.ui_executor(
                    context=self.context,
                    request_id=request_id,
                    action=contract.ui_action,
                    selector=loads(canonical_bytes(contract.selector)),
                    arguments={**(contract.ui_constants or {}), **values},
                    timeout=timeout,
                ),
                observer=lambda request_id, delivery: self.semantic_observer(
                    contract, values, request_id, delivery
                ),
            )
