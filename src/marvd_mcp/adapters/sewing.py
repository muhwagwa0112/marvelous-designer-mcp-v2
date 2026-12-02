"""Documented 6/7/8-argument seam bindings, explicit length intent and relation readback.

Source: bundled official_api_manifest.json, pattern_api.AddSeamlinePairGroup.
The docs annotate bool but describe a name. Resolved live on 2026-09-22 against MD
2026.1.149.58486: all three overloads exist with ``-> bool``, a valid pair returned True,
and requesting the same pair again left the group count at one. Seam endpoints and
direction are observable through MD's own pattern JSON (``geometry/seam_json.py``), not
through the seamline getters, which return only count, membership and group name.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..geometry import GeometryError, PatternBinding, require_current
from ..geometry.model import finite
from .pattern import api_operation

DOCUMENTED_SIGNATURES = (
    "AddSeamlinePairGroup(_patternAIndex:int,_lineAIndex:int,_patternBIndex:int,_lineBIndex:int,_directionA:bool,_directionB:bool)->bool",
    "AddSeamlinePairGroup(_patternAIndex:int,_lineAIndex:int,_patternBIndex:int,_childIndex:int,_lineBIndex:int,_directionA:bool,_directionB:bool)->bool",
    "AddSeamlinePairGroup(_patternAIndex:int,_childAIndex:int,_lineAIndex:int,_patternBIndex:int,_childBIndex:int,_lineBIndex:int,_directionA:bool,_directionB:bool)->bool",
)


OBSERVED_RETURN_RULE = "BooleanSuccess"
OBSERVED_RETURN_RULE_EVIDENCE = "sewing-probe-7e042c5e-4c0e-40c2-a10a-f16be7128b49"
OBSERVED_DUPLICATE_BEHAVIOUR = "reuse_identical"
OBSERVED_SEAM_TARGET_SOURCE = "ExportPatternJSON.SeamLinePairGroupList"

# One capability per documented overload; the suffixes keep each signature exact.
SEWING_CAPABILITIES = (
    "api.pattern_api.AddSeamlinePairGroup",
    "api.pattern_api.AddSeamlinePairGroup.inner",
    "api.pattern_api.AddSeamlinePairGroup.inner_pair",
)


def _argument_shape(signature: str) -> tuple[list[str], str]:
    """Argument/return type shape only; parameter names are provenance, not dispatch."""
    from ..docs_api import parse_signature

    parsed = parse_signature(signature)
    if parsed.status != "parsed":
        raise GeometryError("SEWING_SIGNATURE_UNPARSED")
    return (
        [
            parameter.type.name
            for parameter in parsed.parameters
            if parameter.kind != "keyword_only"
        ],
        parsed.returns.name,
    )


def observed_sewing_contract(bindings: dict) -> SewingContract | None:
    """Build the sewing contract from installed bindings, never from documentation alone.

    Returns None unless every overload capability is present, its declared dispatch
    signature is its own observed runtime spelling, and that spelling has the documented
    argument/return shape. The return rule is the live-probe result (bool), so a
    deployment without resolved evidence keeps refusing seam recipes.
    """
    runtime = []
    for capability, documented in zip(SEWING_CAPABILITIES, DOCUMENTED_SIGNATURES, strict=False):
        binding = bindings.get(capability)
        if not isinstance(binding, dict):
            return None
        observed = binding.get("observed_signatures")
        if not isinstance(observed, list) or observed != [binding.get("signature")]:
            return None
        if binding.get("return_rule") != OBSERVED_RETURN_RULE:
            return None
        spelling = observed[0]
        if _argument_shape(spelling) != _argument_shape(documented):
            return None
        runtime.append(spelling)
    partial, partial_evidence = [], []
    for suffix in ("", ".inner", ".inner_pair"):
        binding = bindings.get("api.pattern_api.AddSeamlinePairGroupPartial" + suffix)
        if (
            not isinstance(binding, dict)
            or binding.get("return_rule") != "ZeroSuccess"
            or binding.get("observed_signatures") != [binding.get("signature")]
            or not isinstance(binding.get("return_rule_evidence_id"), str)
            or not binding["return_rule_evidence_id"]
        ):
            partial = []
            break
        partial.append(binding["signature"])
        partial_evidence.append(binding["return_rule_evidence_id"])
    return SewingContract(
        signatures=tuple(DOCUMENTED_SIGNATURES) + tuple(runtime),
        return_rule=OBSERVED_RETURN_RULE,
        resolution_evidence_id=OBSERVED_RETURN_RULE_EVIDENCE,
        partial_signatures=tuple(partial),
        partial_return_rule="ZeroSuccess" if partial else None,
        partial_resolution_evidence_id=";".join(partial_evidence) if partial else None,
    )


@dataclass(frozen=True)
class SewingContract:
    signatures: tuple[str, ...]
    return_rule: str  # BooleanSuccess or NonEmptyString, resolved by native fixture
    resolution_evidence_id: str
    partial_signatures: tuple[str, ...] = ()
    partial_return_rule: str | None = None
    partial_resolution_evidence_id: str | None = None

    def require(self, overload: int) -> None:
        normalized = {re.sub(r"\s+", "", signature) for signature in self.signatures}
        if DOCUMENTED_SIGNATURES[overload] not in normalized:
            raise GeometryError("SEWING_OVERLOAD_UNRESOLVED")
        if (
            self.return_rule not in {"BooleanSuccess", "NonEmptyString"}
            or not self.resolution_evidence_id
        ):
            raise GeometryError("SEAM_RETURN_BOOL_VS_NAME_UNRESOLVED")

    def require_partial(self, overload: int) -> None:
        if (
            len(self.partial_signatures) != 3
            or self.partial_return_rule != "ZeroSuccess"
            or not self.partial_resolution_evidence_id
        ):
            raise GeometryError("PARTIAL_SEWING_CONTRACT_UNRESOLVED")
        left = ["int", "int"] if overload < 2 else ["int", "int", "int"]
        right = ["int", "int"] if overload == 0 else ["int", "int", "int"]
        expected = (left + ["float", "float", "bool"] + right + ["float", "float", "bool"], "int")
        if _argument_shape(self.partial_signatures[overload]) != expected:
            raise GeometryError("PARTIAL_SEWING_OVERLOAD_UNRESOLVED")


@dataclass(frozen=True)
class LengthPolicy:
    intent: str
    max_mismatch_ratio: float  # abs(a-b)/max(a,b), chosen by recipe, no universal equality
    duplicate_policy: str

    def __post_init__(self):
        if self.intent not in {"match", "ease", "gather"}:
            raise GeometryError("SEWING_INTENT_REQUIRED")
        if not 0 <= finite(self.max_mismatch_ratio) < 1:
            raise GeometryError("EXPLICIT_LENGTH_RATIO_REQUIRED")
        if self.duplicate_policy not in {"reject", "reuse_identical", "allow_parallel"}:
            raise GeometryError("DUPLICATE_POLICY_REQUIRED")


@dataclass(frozen=True)
class SewTarget:
    pattern: PatternBinding
    shape_id: str
    edge_id: str
    reverse: bool = False
    normalized_arc_interval: tuple[float, float] = (0.0, 1.0)


@dataclass(frozen=True)
class NativeSeamEnd:
    pattern_index: int
    child_index: int | None
    segment_index: int
    forward: bool
    normalized_arc_interval: tuple[float, float] | None = None
    interval_availability: str = "unavailable"
    raw_shape_interval: tuple[float, float] | None = None
    raw_traversal_forward: bool | None = None

    def __post_init__(self):
        if any(type(i) is not int or i < 0 for i in (self.pattern_index, self.segment_index)):
            raise GeometryError("INVALID_SEAM_TARGET")
        if self.child_index is not None and (
            type(self.child_index) is not int or self.child_index < 0
        ):
            raise GeometryError("INVALID_SEAM_CHILD")
        if type(self.forward) is not bool:
            raise GeometryError("SEAM_DIRECTION_UNOBSERVED")
        if self.interval_availability not in {"observed", "unavailable", "invalid"}:
            raise GeometryError("SEAM_INTERVAL_AVAILABILITY_INVALID")
        interval = self.normalized_arc_interval
        if interval is not None:
            if (
                type(interval) is not tuple
                or len(interval) != 2
                or not 0 <= finite(interval[0]) < finite(interval[1]) <= 1
                or self.interval_availability != "observed"
            ):
                raise GeometryError("SEAM_INTERVAL_INVALID")
        elif self.interval_availability == "observed":
            raise GeometryError("SEAM_INTERVAL_UNOBSERVED")
        if self.raw_shape_interval is not None and (
            type(self.raw_shape_interval) is not tuple
            or len(self.raw_shape_interval) != 2
            or any(not 0 <= finite(value) <= 1 for value in self.raw_shape_interval)
            or type(self.raw_traversal_forward) is not bool
        ):
            raise GeometryError("SEAM_RAW_INTERVAL_INVALID")

    @property
    def address(self):
        return self.pattern_index, self.child_index, self.segment_index


@dataclass(frozen=True)
class NativeSeamObservation:
    id: str
    first: NativeSeamEnd
    second: NativeSeamEnd


@dataclass(frozen=True)
class SeamInventory:
    source: object
    observation_id: str
    instance_key: str
    document_id: str
    topology_epoch: int
    seams: tuple[NativeSeamObservation, ...]
    complete: bool
    # Observation source qualification is independent of the parser's grammar.
    # Legacy in-process inventory producers may omit this optional projection.
    backend: dict | None = None

    def require(self, source: object, instance_key: str, document_id: str, topology_epoch: int):
        if self.source is not source or self.complete is not True or not self.observation_id:
            raise GeometryError("SEWING_RELATIONS_UNOBSERVED")
        if (self.instance_key, self.document_id, self.topology_epoch) != (
            instance_key,
            document_id,
            topology_epoch,
        ):
            raise GeometryError("SEWING_INVENTORY_STALE")
        if (
            type(self.seams) is not tuple
            or len({s.id for s in self.seams}) != len(self.seams)
            or any(not s.id for s in self.seams)
        ):
            raise GeometryError("SEWING_INVENTORY_INVALID")


def _same_pair(
    seam: NativeSeamObservation, a: NativeSeamEnd, b: NativeSeamEnd, *, directions: bool
) -> bool:
    def key(end):
        # Provenance is retained on the observation but does not change semantic identity.
        # An unobserved interval can never establish a duplicate or successful readback.
        if end.interval_availability != "observed" or end.normalized_arc_interval is None:
            return None
        return (end.address, end.normalized_arc_interval, end.forward if directions else None)

    left, right, first, second = map(key, (seam.first, seam.second, a, b))
    if any(value is None for value in (left, right, first, second)):
        return False

    def same(left, right):
        return (
            left[0] == right[0]
            and left[2] == right[2]
            and all(abs(a - b) <= 1e-6 for a, b in zip(left[1], right[1], strict=True))
        )

    return (same(left, first) and same(right, second)) or (
        same(left, second) and same(right, first)
    )


@dataclass(frozen=True)
class CompiledSewing:
    first: NativeSeamEnd
    second: NativeSeamEnd
    args: tuple[int | bool, ...]
    overload: int
    mismatch_ratio: float
    intent: str
    duplicate_policy: str
    reused_seam_id: str | None
    before: SeamInventory
    function: str = "AddSeamlinePairGroup"
    return_rule: str = "BooleanSuccess"

    @property
    def operation(self) -> dict | None:
        return (
            None
            if self.reused_seam_id is not None
            else api_operation(self.function, list(self.args))
        )


def compile_sewing(
    first: SewTarget,
    second: SewTarget,
    *,
    policy: LengthPolicy,
    existing: SeamInventory,
    contract: SewingContract,
    session: object,
    instance_key: str,
    document_id: str,
    topology_epoch: int,
) -> CompiledSewing:
    existing.require(session, instance_key, document_id, topology_epoch)
    endpoints, lengths = [], []
    for target in (first, second):
        require_current(
            target.pattern,
            instance_key=instance_key,
            document_id=document_id,
            topology_epoch=topology_epoch,
        )
        if type(target.reverse) is not bool:
            raise GeometryError("SEWING_DIRECTION_REQUIRED")
        edge = target.pattern.edge(target.shape_id, target.edge_id)
        if finite(edge.length_mm) <= 0:
            raise GeometryError("ZERO_LENGTH_SEWING_EDGE")
        interval = target.normalized_arc_interval
        if (
            type(interval) is not tuple
            or len(interval) != 2
            or not 0 <= finite(interval[0]) < finite(interval[1]) <= 1
        ):
            raise GeometryError("SEWING_INTERVAL_INVALID")
        native_interval = interval if edge.native_forward else (1 - interval[1], 1 - interval[0])
        endpoints.append(
            NativeSeamEnd(
                target.pattern.pattern_index,
                edge.child_index,
                edge.segment_index,
                edge.native_forward != target.reverse,
                native_interval,
                "observed",
            )
        )
        lengths.append(edge.length_mm * (interval[1] - interval[0]))
    a, b = endpoints
    if a.address == b.address:
        raise GeometryError("SELF_SEWING_EDGE_REJECTED")
    mismatch = abs(lengths[0] - lengths[1]) / max(lengths)
    if mismatch > policy.max_mismatch_ratio:
        raise GeometryError("SEWING_LENGTH_RATIO_EXCEEDED")
    if a.child_index is not None and b.child_index is None:
        a, b = b, a  # Only documented outer->inner overload exists; swap directions too.
    if a.child_index is None and b.child_index is None:
        overload = 0
        args = (
            a.pattern_index,
            a.segment_index,
            b.pattern_index,
            b.segment_index,
            a.forward,
            b.forward,
        )
    elif a.child_index is None:
        overload = 1
        args = (
            a.pattern_index,
            a.segment_index,
            b.pattern_index,
            b.child_index,
            b.segment_index,
            a.forward,
            b.forward,
        )
    else:
        overload = 2
        args = (
            a.pattern_index,
            a.child_index,
            a.segment_index,
            b.pattern_index,
            b.child_index,
            b.segment_index,
            a.forward,
            b.forward,
        )
    partial = any(end.normalized_arc_interval != (0.0, 1.0) for end in (a, b))
    if partial:
        contract.require_partial(overload)

        def side(end):
            address = [end.pattern_index]
            if end.child_index is not None:
                address.append(end.child_index)
            return (*address, end.segment_index, *end.normalized_arc_interval, end.forward)

        args = (*side(a), *side(b))
    else:
        contract.require(overload)
    for seam in existing.seams:
        ordered = (seam.first, seam.second)
        if (ordered[0].address, ordered[1].address) == (b.address, a.address):
            ordered = tuple(reversed(ordered))
        if (ordered[0].address, ordered[1].address) != (a.address, b.address):
            continue
        if any(end.interval_availability != "observed" for end in ordered):
            raise GeometryError("SEWING_RELATION_INTERVAL_UNOBSERVED")
        overlaps = all(
            min(old.normalized_arc_interval[1], new.normalized_arc_interval[1])
            > max(old.normalized_arc_interval[0], new.normalized_arc_interval[0]) + 1e-6
            for old, new in zip(ordered, (a, b), strict=True)
        )
        if (
            overlaps
            and not _same_pair(seam, a, b, directions=False)
            and policy.duplicate_policy != "allow_parallel"
        ):
            raise GeometryError("DUPLICATE_SEAM_INTERVAL_CONFLICT")
    duplicates = [seam for seam in existing.seams if _same_pair(seam, a, b, directions=False)]
    reused = None
    if duplicates:
        if policy.duplicate_policy == "reject":
            raise GeometryError("DUPLICATE_SEAM")
        if policy.duplicate_policy == "reuse_identical":
            if len(duplicates) != 1 or not _same_pair(duplicates[0], a, b, directions=True):
                raise GeometryError("DUPLICATE_SEAM_DIRECTION_OR_MULTIPLICITY_CONFLICT")
            reused = duplicates[0].id
    return CompiledSewing(
        a,
        b,
        args,
        overload,
        mismatch,
        policy.intent,
        policy.duplicate_policy,
        reused,
        existing,
        "AddSeamlinePairGroupPartial" if partial else "AddSeamlinePairGroup",
        "ZeroSuccess" if partial else contract.return_rule,
    )


def verify_sewing_targets(
    compiled: CompiledSewing, observed: SeamInventory, *, session: object
) -> NativeSeamObservation:
    before = compiled.before
    observed.require(session, before.instance_key, before.document_id, before.topology_epoch)
    if observed.observation_id == before.observation_id:
        raise GeometryError("FRESH_SEWING_READBACK_REQUIRED")
    old = {seam.id: seam for seam in before.seams}
    current = {seam.id: seam for seam in observed.seams}
    if any(current.get(identifier) != seam for identifier, seam in old.items()):
        raise GeometryError("EXISTING_SEAM_CHANGED")
    added = [seam for seam in observed.seams if seam.id not in old]
    if compiled.reused_seam_id is not None:
        match = current.get(compiled.reused_seam_id)
        if (
            added
            or match is None
            or not _same_pair(match, compiled.first, compiled.second, directions=True)
        ):
            raise GeometryError("REUSED_SEAM_READBACK_MISMATCH")
        return match
    if len(added) != 1 or not _same_pair(
        added[0], compiled.first, compiled.second, directions=True
    ):
        raise GeometryError("SEWING_TARGET_OR_DIRECTION_MISMATCH")
    return added[0]
