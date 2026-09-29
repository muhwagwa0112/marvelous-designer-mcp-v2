"""Actual session getter calls with an installed, version-pinned topology parser.

Native JSON layout is not known here. Parser output is our typed internal model,
not a proposed MD wire schema. A missing/incomplete parser fails closed.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from ..adapters.pattern import api_operation, valid_index
from ..adapters.sewing import NativeSeamObservation, SeamInventory
from ..shared.codec import NativeCodec, canonical_bytes, digest
from ..shared.protocol import positive_seconds, sha256, strict_uuid
from .binding import NativePathObservation, NativePatternObservation
from .model import GeometryError, unit_scale


@dataclass(frozen=True)
class ObservationContext:
    instance_key: str
    document_id: str
    topology_epoch: int
    runtime_fingerprint: str
    native_unit: str


@dataclass(frozen=True)
class ParsedPatternTopology:
    pattern_index: int
    name: str
    paths: tuple[NativePathObservation, ...]
    complete: bool


@dataclass(frozen=True)
class ParsedSeamRelations:
    seams: tuple[NativeSeamObservation, ...]
    complete: bool


class NativeTopologyParser(Protocol):
    """Installed host code. Construct neither this object nor its methods from tool JSON.

    Convert actual observed coordinates/lengths to mm using the verified native
    unit. Return complete=False when the observed format lacks any target,
    direction, length, winding, child index, or relation required by the DTO.
    """

    def parse_pattern(
        self, raw: Any, *, pattern_index: int, context: ObservationContext
    ) -> ParsedPatternTopology: ...

    def parse_seams(self, raw: Any, *, context: ObservationContext) -> ParsedSeamRelations: ...


class NativeTopologyObserver:
    """Production observer callable pair for RecipeRunner; no native call bypass.

    GetPatternInformation/GetAllStitchProperty are documented getters. Their raw
    responses are delivered unchanged (except the shared native codec envelope)
    to the installed parser; field names are never guessed or inferred here.
    """

    def __init__(
        self,
        session: object,
        *,
        parser: NativeTopologyParser,
        parser_id: str,
        runtime_fingerprint: str,
        native_unit: str,
        timeout: float = 30.0,
    ):
        if (
            parser is None
            or not callable(getattr(parser, "parse_pattern", None))
            or not callable(getattr(parser, "parse_seams", None))
            or not isinstance(parser_id, str)
            or not parser_id.strip()
        ):
            raise GeometryError("NATIVE_TOPOLOGY_PARSER_REQUIRED")
        sha256(runtime_fingerprint)
        unit_scale(native_unit)
        self.session, self.parser, self.parser_id = session, parser, parser_id
        self.runtime_fingerprint, self.native_unit = runtime_fingerprint, native_unit
        self.timeout = positive_seconds(timeout)

    def _context(self, session, snapshot) -> ObservationContext:
        if session is not self.session or getattr(snapshot, "source", None) is not session:
            raise GeometryError("UNTRUSTED_TOPOLOGY_OBSERVATION_SOURCE")
        value = getattr(snapshot, "value", None)
        if (
            not isinstance(value, dict)
            or value.get("runtime_fingerprint") != self.runtime_fingerprint
        ):
            raise GeometryError("TOPOLOGY_PARSER_RUNTIME_MISMATCH")
        identity = getattr(session, "instance", None)
        if hasattr(identity, "to_dict"):
            identity = identity.to_dict()
        if not isinstance(identity, dict) or canonical_bytes(
            value.get("instance")
        ) != canonical_bytes(identity):
            raise GeometryError("TOPOLOGY_IDENTITY_STALE")
        epoch = value.get("topology_epoch")
        document_id = value.get("document_id")
        if (
            type(epoch) is not int
            or epoch < 0
            or epoch != getattr(session, "topology_epoch", None)
            or not isinstance(document_id, str)
            or not document_id
            or document_id != getattr(session, "document_id", None)
        ):
            raise GeometryError("TOPOLOGY_IDENTITY_STALE")
        return ObservationContext(
            digest(identity), document_id, epoch, self.runtime_fingerprint, self.native_unit
        )

    def _read(self, operation) -> tuple[Any, str]:
        response = self.session.call(operation, timeout=self.timeout)
        if (
            not isinstance(response, dict)
            or response.get("transport_state") != "responded"
            or response.get("api_outcome") != "success"
            or response.get("native_started") is not True
            or response.get("effect_state") != "none"
            or response.get("postcondition_state") in {"failed", "unavailable"}
        ):
            raise GeometryError("NATIVE_TOPOLOGY_OBSERVATION_FAILED")
        request_id = strict_uuid(response.get("request_id"))
        raw = response.get("result")
        canonical_bytes(raw)
        if isinstance(raw, dict) and "$codec" in raw:
            raw = NativeCodec().decode(raw)
        if isinstance(raw, dict) and "native_return" in raw:
            raw = raw["native_return"]
        return raw, request_id

    def observe_pattern(self, session, snapshot, pattern_index: int) -> NativePatternObservation:
        valid_index(pattern_index)
        context = self._context(session, snapshot)
        targets = [
            row for row in snapshot.value.get("patterns", []) if row.get("index") == pattern_index
        ]
        if len(targets) != 1:
            raise GeometryError("PATTERN_OBSERVATION_TARGET_STALE")
        raw, request_id = self._read(api_operation("GetPatternInformation", [pattern_index]))
        if self._context(session, snapshot) != context:
            raise GeometryError("TOPOLOGY_CHANGED_DURING_OBSERVATION")
        parsed = self.parser.parse_pattern(raw, pattern_index=pattern_index, context=context)
        if self._context(session, snapshot) != context:
            raise GeometryError("TOPOLOGY_CHANGED_DURING_OBSERVATION")
        if (
            not isinstance(parsed, ParsedPatternTopology)
            or parsed.complete is not True
            or type(parsed.pattern_index) is not int
            or parsed.pattern_index != pattern_index
            or parsed.name != targets[0].get("name")
            or type(parsed.paths) is not tuple
            or not parsed.paths
            or not all(isinstance(path, NativePathObservation) for path in parsed.paths)
        ):
            raise GeometryError("NATIVE_EDGE_MAP_UNOBSERVED")
        return NativePatternObservation(
            session,
            request_id,
            context.instance_key,
            context.document_id,
            context.topology_epoch,
            pattern_index,
            parsed.name,
            parsed.paths,
            True,
        )

    def observe_seams(self, session, snapshot) -> SeamInventory:
        context = self._context(session, snapshot)
        raw, request_id = self._read(api_operation("GetAllStitchProperty", []))
        if self._context(session, snapshot) != context:
            raise GeometryError("TOPOLOGY_CHANGED_DURING_OBSERVATION")
        parsed = self.parser.parse_seams(raw, context=context)
        if self._context(session, snapshot) != context:
            raise GeometryError("TOPOLOGY_CHANGED_DURING_OBSERVATION")
        if (
            not isinstance(parsed, ParsedSeamRelations)
            or parsed.complete is not True
            or type(parsed.seams) is not tuple
            or not all(isinstance(seam, NativeSeamObservation) for seam in parsed.seams)
        ):
            raise GeometryError("SEWING_RELATIONS_UNOBSERVED")
        inventory = SeamInventory(
            session,
            request_id,
            context.instance_key,
            context.document_id,
            context.topology_epoch,
            parsed.seams,
            True,
        )
        inventory.require(
            session, context.instance_key, context.document_id, context.topology_epoch
        )
        return inventory
