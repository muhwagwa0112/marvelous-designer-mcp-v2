"""V3 semantic results and a single-invocation adapter, without policy bypasses.

Only call invoke_once after the common policy, ownership and deadline checks.
Observations are supplied by trusted host adapters, never caller claims.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass
from typing import Any
from uuid import UUID

from .contracts.model import MUTATING_EFFECTS, BoundCall
from .contracts.return_rules import evaluate_api_return
from .shared.codec import NativeCodec, canonical_bytes, encode_native


@dataclass(frozen=True)
class PostconditionEvaluation:
    state: str
    reason_code: str | None = None


def evaluate_postcondition(
    required: tuple[str, ...] | list[str], observations: dict[str, str | bool | None] | None = None
) -> PostconditionEvaluation:
    if not required:
        return PostconditionEvaluation("not_applicable")
    observations = observations or {}
    states = []
    for name in required:
        value = observations.get(name, "not_checked")
        state = "passed" if value is True else "failed" if value is False else value
        if state is None:
            state = "unavailable"
        if state not in {"passed", "failed", "not_checked", "unavailable"}:
            raise ValueError("Invalid postcondition observation")
        states.append(state)
    if "failed" in states:
        return PostconditionEvaluation("failed", "POSTCONDITION_FAILED")
    if "unavailable" in states:
        return PostconditionEvaluation("unavailable", "POSTCONDITION_UNAVAILABLE")
    if "not_checked" in states:
        return PostconditionEvaluation("not_checked", "POSTCONDITION_NOT_CHECKED")
    return PostconditionEvaluation("passed")


@dataclass(frozen=True)
class OperationResult:
    request_id: str
    transport_state: str
    api_outcome: str
    postcondition_state: str
    effect_state: str
    native_started: bool
    reason_code: str | None
    result: Any
    evidence_origin: str
    artifacts: tuple[dict, ...] = ()
    protocol_version: int = 3

    def __post_init__(self) -> None:
        UUID(self.request_id)
        allowed = {
            "transport_state": {"not_submitted", "uncertain", "responded"},
            "api_outcome": {"not_called", "success", "failed", "unknown"},
            "postcondition_state": {
                "passed",
                "failed",
                "not_checked",
                "not_applicable",
                "unavailable",
            },
            "effect_state": {"none", "partial", "applied", "unknown"},
            "evidence_origin": {"synthetic", "scripted", "md_native", "host_observation"},
        }
        for name, values in allowed.items():
            if getattr(self, name) not in values:
                raise ValueError(f"Invalid {name}")
        if type(self.native_started) is not bool or self.protocol_version != 3:
            raise ValueError("Invalid result protocol/native_started")
        if self.transport_state == "not_submitted" and (
            self.native_started or self.api_outcome != "not_called" or self.effect_state != "none"
        ):
            raise ValueError("Unsubmitted result cannot claim native execution")
        if not self.native_started and self.api_outcome in {"success", "failed"}:
            raise ValueError("Unstarted native call cannot report API success/failure")
        canonical_bytes(self.result)

    @property
    def completed(self) -> bool:
        return (
            self.transport_state == "responded"
            and self.api_outcome == "success"
            and self.postcondition_state in {"passed", "not_applicable"}
            and self.effect_state in {"none", "applied"}
        )

    @property
    def workflow_state(self) -> str:
        if self.completed:
            return "completed"
        if self.effect_state in {"unknown", "partial"}:
            return "recovery_required"
        if self.transport_state == "uncertain" or self.api_outcome == "unknown":
            return "unknown_outcome"
        if self.api_outcome == "failed" or self.postcondition_state == "failed":
            return "failed"
        return "waiting_external" if self.native_started else "planned"

    def to_dict(self) -> dict:
        """Projection matching operation_result_v3.schema.json (no workflow extra)."""
        value = asdict(self)
        value["artifacts"] = list(value["artifacts"])
        canonical_bytes(value)
        return value

    def to_v2(self) -> dict:
        """Conservative compatibility; callers must handle changed=None as unknown."""
        return {
            "status": "ok"
            if self.completed
            else "precondition_failed"
            if not self.native_started
            and self.api_outcome == "not_called"
            and self.effect_state == "none"
            else "error"
            if self.api_outcome == "failed" or self.postcondition_state == "failed"
            else "unknown_outcome",
            "ok": self.completed,
            "changed": None
            if self.effect_state == "unknown"
            else self.effect_state in {"partial", "applied"},
            "result": self.result,
            "reason_code": self.reason_code,
            "operation_result": self.to_dict(),
            "workflow_state": self.workflow_state,
        }


def evaluate_result(
    *,
    request_id: str,
    rule: str,
    value: Any = None,
    effects: frozenset[str] = frozenset(),
    required_postconditions: tuple[str, ...] = (),
    observations: dict[str, str | bool | None] | None = None,
    transport_state: str = "responded",
    native_started: bool = True,
    exception: BaseException | None = None,
    effect_observation: str | None = None,
    evidence_origin: str,
    artifacts: tuple[dict, ...] = (),
    codec: NativeCodec | None = None,
) -> OperationResult:
    """A return value cannot by itself prove artifact presence or that nothing changed."""
    mutating = bool(effects & MUTATING_EFFECTS)
    required = tuple(required_postconditions)
    # Even an incompletely configured binding must not let void/artifact returns
    # become completed without their defining observation.
    if not required and rule in {"VoidReadback", "ArtifactSet"}:
        required = ("readback" if rule == "VoidReadback" else "artifact_bundle_complete",)
    post = evaluate_postcondition(required, observations)
    if transport_state == "not_submitted":
        return OperationResult(
            request_id,
            transport_state,
            "not_called",
            "not_checked",
            "none",
            False,
            "NOT_SUBMITTED",
            None,
            evidence_origin,
        )
    if transport_state == "uncertain":
        return OperationResult(
            request_id,
            transport_state,
            "unknown",
            "not_checked",
            "unknown" if mutating else "none",
            native_started,
            "REQUEST_UNCERTAIN",
            None,
            evidence_origin,
        )
    if not native_started:
        return OperationResult(
            request_id,
            transport_state,
            "not_called",
            "not_checked",
            "none",
            False,
            "NOT_CALLED",
            None,
            evidence_origin,
        )
    if exception is not None:
        outcome, reason = "failed", "NATIVE_EXCEPTION"
    else:
        evaluation = evaluate_api_return(value, rule)
        outcome, reason = evaluation.api_outcome, evaluation.reason_code
        if rule == "VoidReadback" and value is None and post.state == "passed":
            outcome, reason = "success", None
    if effect_observation is not None:
        if effect_observation not in {"none", "partial", "applied", "unknown"}:
            raise ValueError("Invalid observed effect state")
        effect = effect_observation
    elif not mutating:
        effect = "none"
    elif post.state == "passed" and outcome == "success":
        effect = "applied"
    else:
        effect = "unknown"
    # Never emit exception text or repr: native exceptions can contain secrets/paths.
    try:
        encoded = encode_native(value, codec) if exception is None else None
    except Exception:
        # Execution already happened: retain a correlated result on encoding failure.
        encoded = None
        outcome, reason = "unknown", "RESULT_ENCODING_FAILED"
        if mutating and effect_observation is None:
            effect = "unknown"

    def has_opaque(item: Any) -> bool:
        if type(item) is list:
            return any(has_opaque(child) for child in item)
        if type(item) is dict:
            return item.get("$codec") == "opaque" or any(has_opaque(v) for v in item.values())
        return False

    if has_opaque(encoded):
        outcome, reason = "unknown", "NATIVE_RETURN_UNREGISTERED"
        if mutating and effect_observation is None:
            effect = "unknown"
    return OperationResult(
        request_id,
        transport_state,
        outcome,
        post.state,
        effect,
        True,
        post.reason_code if post.state == "failed" else reason or post.reason_code,
        encoded,
        evidence_origin,
        artifacts,
    )


def _decode_argument(value: Any, annotation: Any, codec: NativeCodec) -> Any:
    name = annotation.name.rsplit(".", 1)[-1].lower()
    if type(value) is dict and value.get("$codec") in {"native", "tuple", "map"}:
        return codec.decode(value)
    if name == "list":
        return [_decode_argument(child, annotation.arguments[0], codec) for child in value]
    if name == "tuple":
        specs = annotation.arguments
        if len(specs) == 2 and specs[1].name == "...":
            return tuple(_decode_argument(child, specs[0], codec) for child in value)
        return tuple(
            _decode_argument(child, spec, codec) for child, spec in zip(value, specs, strict=False)
        )
    if name in {"map", "dict"}:
        return {
            _decode_argument(k, annotation.arguments[0], codec): _decode_argument(
                v, annotation.arguments[1], codec
            )
            for k, v in value.items()
        }
    if name == "optional" and value is not None:
        return _decode_argument(value, annotation.arguments[0], codec)
    return value


def invoke_once(
    bound: BoundCall,
    native: Callable[..., Any],
    *,
    request_id: str,
    evidence_origin: str,
    codec: NativeCodec | None = None,
    observe: Callable[[], dict[str, str | bool | None]] | None = None,
) -> OperationResult:
    """Call an already policy-authorized, trusted native function at most once.

    Native lookup is the dispatcher's responsibility. No module names/import paths
    from the wire are loaded here, and no exception triggers overload fallback.
    observe runs synchronously after that call, before the result is returned:
    perform trusted native readback there in the same request and owner scope.
    """
    binding = bound.overload.binding
    if binding is None or not bound.overload.resolved:
        raise ValueError("Cannot invoke an unresolved overload")
    # Reject invalid receipt metadata before any native effect.
    UUID(request_id)
    if evidence_origin not in {"synthetic", "scripted", "md_native", "host_observation"}:
        raise ValueError("Invalid evidence origin")
    codec = codec or NativeCodec()
    parameters = bound.overload.signature.parameters
    positional = [p for p in parameters if p.kind != "keyword_only"]
    # Invalid options fail before the native function is entered.
    args = tuple(
        _decode_argument(v, p.type, codec) for p, v in zip(positional, bound.args, strict=False)
    )
    by_name = {p.name: p for p in parameters}
    kwargs = {
        key: _decode_argument(value, by_name[key].type, codec)
        for key, value in bound.kwargs.items()
    }
    value = None
    error = None
    try:
        value = native(*args, **kwargs)
    except Exception as exc:
        error = exc
    observations = None
    if observe is not None:
        try:
            observations = observe()
        except Exception:
            observations = {key: "unavailable" for key in binding.required_postconditions}
    return evaluate_result(
        request_id=request_id,
        rule=binding.return_rule,
        value=value,
        effects=binding.effects,
        required_postconditions=binding.required_postconditions,
        observations=observations,
        exception=error,
        evidence_origin=evidence_origin,
        codec=codec,
    )
