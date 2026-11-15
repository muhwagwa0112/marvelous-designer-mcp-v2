"""Pure v3 contracts. Approval objects are supplied by trusted adapter configuration."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from ..docs_api import Signature
from ..shared.codec import digest

EFFECTS = frozenset({"scene_read", "scene_write", "file_write", "destructive", "external"})
MUTATING_EFFECTS = EFFECTS - {"scene_read"}
RETURN_RULES = frozenset(
    {
        "GetterValue",
        "BooleanSuccess",
        "JSONStatusSuccess",
        "NonNegativeIndex",
        "ZeroSuccess",
        "NonEmptyPath",
        "ArtifactSet",
        "VoidReadback",
        "Unresolved",
    }
)


class ContractError(ValueError):
    def __init__(self, reason_code: str, message: str) -> None:
        super().__init__(message)
        self.reason_code = reason_code


@dataclass(frozen=True)
class PathSpec:
    """A path selected by argument name and explicit nested keys/indices.

    '*' expands a list or dict's values. Host existence/root/reparse checks are
    deliberately left to the common policy/host adapter, never guessed here.
    """

    argument: str
    role: str  # input, output, destination
    selector: tuple[str | int, ...] = ()
    required: bool = True

    def __post_init__(self) -> None:
        if not self.argument or self.role not in {"input", "output", "destination"}:
            raise ValueError("Invalid path specification")
        if any(type(part) not in (str, int) for part in self.selector):
            raise ValueError("Invalid path selector")

    def extract(self, arguments: dict[str, Any]) -> tuple[str, ...]:
        if self.argument not in arguments:
            if self.required:
                raise ContractError("ARGUMENT_INVALID", "Required path argument is missing")
            return ()
        values = [arguments[self.argument]]
        for part in self.selector:
            selected = []
            for value in values:
                if part == "*" and type(value) in (list, tuple, dict):
                    selected.extend(value.values() if type(value) is dict else value)
                elif (
                    type(value) is dict
                    and part in value
                    or type(value) in (list, tuple)
                    and type(part) is int
                    and 0 <= part < len(value)
                ):
                    selected.append(value[part])
                elif self.required:
                    raise ContractError("ARGUMENT_INVALID", "Required path selector is missing")
            values = selected
        if self.required and not values:
            raise ContractError("ARGUMENT_INVALID", "Required path set is empty")
        if any(type(value) is not str or not value.strip() or "\x00" in value for value in values):
            raise ContractError("ARGUMENT_INVALID", "Path must be a nonempty string without NUL")
        return tuple(values)


@dataclass(frozen=True)
class ArgumentValidator:
    """Additional reviewed domain restrictions, beyond the signature's type."""

    argument: str
    minimum: int | float | None = None
    maximum: int | float | None = None
    choices: tuple[Any, ...] = ()
    nonempty: bool = False

    def validate(self, value: Any) -> None:
        if self.minimum is not None or self.maximum is not None:
            if type(value) not in (int, float):
                raise ContractError("ARGUMENT_INVALID", "Numeric restriction requires a number")
            if self.minimum is not None and value < self.minimum:
                raise ContractError("ARGUMENT_INVALID", "Argument below permitted minimum")
            if self.maximum is not None and value > self.maximum:
                raise ContractError("ARGUMENT_INVALID", "Argument above permitted maximum")
        if self.choices and not any(
            type(value) is type(choice) and value == choice for choice in self.choices
        ):
            raise ContractError("ARGUMENT_INVALID", "Argument is not a permitted choice")
        if self.nonempty and (type(value) not in (str, list, tuple, dict) or len(value) == 0):
            raise ContractError("ARGUMENT_INVALID", "Argument must be nonempty")


@dataclass(frozen=True)
class ApprovedBinding:
    """An explicit reviewed binding, NOT a research seed or caller wire field.

    The registry checks identity/fingerprint/evidence, not authenticity of the
    reviewer string. Load these only from trusted server/adapter configuration.
    """

    signature: str
    effects: frozenset[str]
    return_rule: str
    approval_id: str
    runtime_fingerprint: str
    path_specs: tuple[PathSpec, ...] = ()
    preconditions: tuple[str, ...] = ()
    required_postconditions: tuple[str, ...] = ()
    validators: tuple[ArgumentValidator, ...] = ()
    option_codecs: tuple[str, ...] = ()
    modal_behavior: str = "unknown"
    thread_affinity: str = "unknown"
    retry_policy: str = "never"
    source_ids: tuple[str, ...] = ()
    # Conflict resolution needs a native fixture tied to this exact binding/fingerprint.
    resolves_conflicts: tuple[str, ...] = ()
    fixture_evidence_id: str | None = None
    # Exact reviewed documentation/runtime pair; not caller-selected approval.
    documented_signature: str | None = None
    signature_adapter_id: str | None = None
    argument_aliases: tuple[tuple[str, str], ...] = ()
    type_aliases: tuple[tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        if not self.effects <= EFFECTS or not self.approval_id or not self.runtime_fingerprint:
            raise ValueError("A reviewed binding requires effects, approval and fingerprint")
        if self.return_rule not in RETURN_RULES - {"Unresolved"}:
            raise ValueError("Reviewed binding must specify a supported return rule")
        if self.retry_policy not in {"never", "read_only_idempotent"}:
            raise ValueError("Unknown retry policy")
        if self.effects & MUTATING_EFFECTS and self.retry_policy != "never":
            raise ValueError("Mutation overload retries are forbidden")
        if self.return_rule == "VoidReadback" and not self.required_postconditions:
            raise ValueError("VoidReadback requires explicit readback postconditions")


@dataclass(frozen=True)
class OverloadContract:
    id: str
    signature: Signature
    provenance: tuple[dict, ...] = ()
    binding: ApprovedBinding | None = None
    blockers: tuple[str, ...] = ()
    documented_signatures: tuple[Signature, ...] = ()

    @property
    def resolved(self) -> bool:
        return self.binding is not None and not self.blockers and self.signature.status == "parsed"


@dataclass(frozen=True)
class APIContract:
    capability_id: str
    documented: bool
    runtime_presence: str = "unprobed"
    adapter_state: str = "missing"
    verification_level: str = "none"
    contract_state: str = "candidate"
    overloads: tuple[OverloadContract, ...] = ()
    conflicts: tuple[str, ...] = ()
    source_ids: tuple[str, ...] = ()
    provenance: tuple[dict, ...] = ()
    runtime_fingerprint: str | None = None
    blockers: tuple[str, ...] = ()
    schema_version: int = 1

    @property
    def effects(self) -> frozenset[str]:
        return frozenset(
            effect
            for overload in self.overloads
            if overload.binding
            for effect in overload.binding.effects
        )

    @property
    def return_rule(self) -> str:
        rules = {o.binding.return_rule for o in self.overloads if o.resolved}
        return (
            next(iter(rules))
            if len(rules) == 1 and self.contract_state == "resolved"
            else "Unresolved"
        )

    @property
    def required_postconditions(self) -> tuple[str, ...]:
        return tuple(
            sorted(
                {p for o in self.overloads if o.binding for p in o.binding.required_postconditions}
            )
        )

    def to_dict(self) -> dict:
        """Full internal record. The package's minimal schema is a projection only."""
        value = asdict(self)
        for overload in value["overloads"]:
            if overload["binding"]:
                overload["binding"]["effects"] = sorted(overload["binding"]["effects"])

        # asdict preserves tuples; convert explicitly, never default=str.
        def json_value(item: Any) -> Any:
            if isinstance(item, (tuple, list)):
                return [json_value(child) for child in item]
            if isinstance(item, dict):
                return {key: json_value(child) for key, child in item.items()}
            return item

        value = json_value(value)
        value.update(
            effects=sorted(self.effects),
            return_rule=self.return_rule,
            required_postconditions=list(self.required_postconditions),
        )
        return value

    @property
    def contract_hash(self) -> str:
        return digest(self.to_dict())


@dataclass(frozen=True)
class BoundCall:
    capability_id: str
    contract_hash: str
    overload: OverloadContract
    args: tuple[Any, ...]
    kwargs: dict[str, Any]
    arguments: dict[str, Any]
    paths: tuple[tuple[PathSpec, tuple[str, ...]], ...] = field(default_factory=tuple)
