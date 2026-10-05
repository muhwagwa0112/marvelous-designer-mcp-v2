"""Production recipe execution through one injected common NativeSession.

No direct native imports, mock backend, raw Python payloads, or invented MD JSON.
Host observers convert an observed version-specific format into typed contracts.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ..adapters.pattern import (
    CompiledPattern,
    InternalShape,
    PatternSpec,
    api_operation,
    compile_pattern,
    valid_index,
)
from ..adapters.sewing import (
    LengthPolicy,
    SeamInventory,
    SewingContract,
    SewTarget,
    compile_sewing,
    verify_sewing_targets,
)
from ..geometry import (
    GeometryError,
    GeometryTolerance,
    NativePatternObservation,
    bind_native_edges,
    contour_from_points,
    next_topology_epoch,
)
from ..shared.codec import NativeCodec, digest
from ..shared.protocol import positive_seconds

_DEFAULT_TOLERANCE = GeometryTolerance()


@dataclass(frozen=True)
class EdgeTarget:
    pattern_id: str
    edge_id: str
    shape_id: str = "outline"
    reverse: bool = False


@dataclass(frozen=True)
class RecipeSeam:
    id: str
    first: EdgeTarget
    second: EdgeTarget
    policy: LengthPolicy


@dataclass(frozen=True)
class Recipe:
    id: str
    patterns: tuple[PatternSpec, ...]
    seams: tuple[RecipeSeam, ...] = ()

    def __post_init__(self):
        if (
            not self.id
            or not self.patterns
            or type(self.patterns) is not tuple
            or type(self.seams) is not tuple
        ):
            raise GeometryError("INVALID_RECIPE")
        if len({p.id for p in self.patterns}) != len(self.patterns):
            raise GeometryError("DUPLICATE_RECIPE_PATTERN")
        if len({s.id for s in self.seams}) != len(self.seams):
            raise GeometryError("DUPLICATE_RECIPE_SEAM")
        patterns = {pattern.id: pattern for pattern in self.patterns}
        for seam in self.seams:
            for target in (seam.first, seam.second):
                if target.pattern_id not in patterns or type(target.reverse) is not bool:
                    raise GeometryError("RECIPE_TARGET_UNKNOWN")
                pattern = patterns[target.pattern_id]
                shapes = {
                    "outline": pattern.outline,
                    **{s.id: s.contour for s in pattern.internal_shapes},
                }
                if target.shape_id not in shapes or target.edge_id not in {
                    e.id for e in shapes[target.shape_id].segments
                }:
                    raise GeometryError("RECIPE_EDGE_UNKNOWN")


def recipe_from_scaled_draft(value: dict, *, recipe_id: str, length_policy: LengthPolicy) -> Recipe:
    """Consume scale_draft's explicit mm output, not unresolved normalized coordinates.

    Untyped point_type 2/3 sequences have no documented control-point grouping;
    callers must construct Bezier Segments through the explicit geometry model.
    """

    def path(points, closed, prefix):
        if not isinstance(points, list) or any(
            not isinstance(p, (list, tuple)) or len(p) != 3 or type(p[2]) is not int or p[2] != 0
            for p in points
        ):
            raise GeometryError("DRAFT_CURVE_CONTROL_SEMANTICS_UNRESOLVED")
        return contour_from_points(
            [(p[0], p[1]) for p in points], unit="mm", closed=closed, prefix=prefix
        )

    if not isinstance(value, dict) or not isinstance(value.get("panels"), list):
        raise GeometryError("SCALED_DRAFT_REQUIRED")
    patterns = []
    for panel in value["panels"]:
        # These dimensions distinguish scale_draft output from the image-coordinate source.
        if "width_mm" not in panel or "height_mm" not in panel:
            raise GeometryError("SCALED_DRAFT_REQUIRED")
        internal = tuple(
            InternalShape(f"internal:{i}", path(line["points"], line["closed"], "edge"))
            for i, line in enumerate(panel.get("internal_lines", []))
        )
        patterns.append(
            PatternSpec(panel["id"], panel["name"], path(panel["points"], True, "edge"), internal)
        )
    seams = []
    for i, seam in enumerate(value.get("seams", [])):
        targets = []
        for endpoint in (seam["first"], seam["second"]):
            index = endpoint["segment_index"]
            if type(index) is not int or index < 0:
                raise GeometryError("INVALID_DRAFT_EDGE")
            targets.append(
                EdgeTarget(
                    endpoint["panel_id"], f"edge:{index}", reverse=endpoint.get("reversed", False)
                )
            )
        seams.append(RecipeSeam(f"seam:{i}", targets[0], targets[1], length_policy))
    return Recipe(recipe_id, tuple(patterns), tuple(seams))


def recipe_from_payload(
    value: dict, *, tolerance: GeometryTolerance = _DEFAULT_TOLERANCE
) -> Recipe:
    """Public production tool converter; wire data cannot choose host adapters or authority."""
    from ..geometry.payload import recipe_from_payload as convert

    return convert(value, tolerance=tolerance)


class RecipeRunner:
    """A run holds session.writer() across inspection, checkpoint, create and sewing.

    observe_pattern(session, snapshot, pattern_index) -> NativePatternObservation
    observe_seams(session, snapshot) -> SeamInventory
    checkpoint(session, record) -> {valid, effect_state, ...}

    Observers are trusted host code, not values accepted from the recipe/tool caller.
    Every actual native invocation still goes through session.call's policy and journal.
    """

    def __init__(
        self,
        session: Any,
        *,
        native_unit: str,
        observe_pattern: Callable[[Any, Any, int], NativePatternObservation] | None = None,
        observe_seams: Callable[[Any, Any], SeamInventory] | None = None,
        sewing_contract: SewingContract | None = None,
        checkpoint: Callable[[Any, dict], dict] | None = None,
        invalidate_topology: Callable[[Any], None] | None = None,
        tolerance: GeometryTolerance = _DEFAULT_TOLERANCE,
        mapping_tolerance_mm: float = 0.1,
        approximation_tolerance_mm: float | None = None,
        curve_codec: Callable | None = None,
    ):
        self.session, self.native_unit = session, native_unit
        self.observe_pattern, self.observe_seams, self.sewing_contract = (
            observe_pattern,
            observe_seams,
            sewing_contract,
        )
        self.checkpoint, self.invalidate_topology = checkpoint, invalidate_topology
        self.tolerance, self.mapping_tolerance_mm = tolerance, mapping_tolerance_mm
        self.approximation_tolerance_mm, self.curve_codec = approximation_tolerance_mm, curve_codec

    def compile(self, recipe: Recipe) -> tuple[CompiledPattern, ...]:
        return tuple(
            compile_pattern(
                pattern,
                native_unit=self.native_unit,
                tolerance=self.tolerance,
                approximation_tolerance_mm=self.approximation_tolerance_mm,
                curve_codec=self.curve_codec,
            )
            for pattern in recipe.patterns
        )

    def run_payload(self, payload: dict, *, timeout_per_call: float = 120.0) -> dict[str, Any]:
        return self.run(
            recipe_from_payload(payload, tolerance=self.tolerance),
            timeout_per_call=timeout_per_call,
        )

    def blockers(self, recipe: Recipe) -> list[str]:
        # Compilation and missing prerequisites can be inspected without any session IO.
        self.compile(recipe)
        reasons = []
        if self.observe_pattern is None:
            reasons.append("NATIVE_EDGE_MAP_ADAPTER_REQUIRED")
        if recipe.seams and self.observe_seams is None:
            reasons.append("SEWING_RELATION_OBSERVER_REQUIRED")
        if recipe.seams and self.sewing_contract is None:
            reasons.append("SEAM_RETURN_BOOL_VS_NAME_UNRESOLVED")
        elif recipe.seams:
            for seam in recipe.seams:
                overload = sum(t.shape_id != "outline" for t in (seam.first, seam.second))
                try:
                    self.sewing_contract.require(overload)
                except GeometryError as error:
                    reasons.append(error.reason_code)
        if self.checkpoint is None and not callable(getattr(self.session, "checkpoint", None)):
            reasons.append("CHECKPOINT_ADAPTER_REQUIRED")
        return reasons

    def _snapshot(self, identity=None):
        observed = self.session.inspect()
        if getattr(observed, "source", None) is not self.session or not isinstance(
            getattr(observed, "value", None), dict
        ):
            raise GeometryError("LIVE_SNAPSHOT_REQUIRED")
        value = observed.value
        current = (digest(value["instance"]), value["document_id"])
        if identity is not None and current != identity:
            raise GeometryError("RECIPE_DOCUMENT_OR_INSTANCE_CHANGED")
        epoch = value.get("topology_epoch")
        if type(epoch) is not int or epoch < 0:
            raise GeometryError("TOPOLOGY_EPOCH_UNOBSERVED")
        return observed, current, epoch

    def _bump_topology(self):
        if self.invalidate_topology is not None:
            self.invalidate_topology(self.session)
        elif not getattr(self.session, 'manages_topology_epochs', False):
            self.session.topology_epoch = next_topology_epoch(self.session.topology_epoch)

    def _call(self, operation: dict, record: dict, *, topology: bool = False, timeout: float):
        prior_effect = record["effect_state"]
        record["phase"] = "native_pending"
        record["effect_state"] = "unknown"
        try:
            guarded_call = getattr(self.session, 'call_recipe_operation', None)
            if callable(guarded_call):
                result = guarded_call(operation, checkpoint=record['checkpoint'], timeout=timeout)
            else:
                result = self.session.call(operation, timeout=timeout)
        except Exception:
            if topology:
                self._bump_topology()
            raise
        record["operations"].append({"capability_id": operation["capability_id"], "result": result})
        effect = result.get("effect_state", "unknown")
        record["effect_state"] = (
            effect
            if effect == "unknown"
            else "partial"
            if record["mutations"] or prior_effect in {"partial", "applied"}
            else effect
        )
        if result.get("transport_state") != "responded" or result.get("api_outcome") != "success":
            if topology and effect != "none":
                self._bump_topology()
            raise GeometryError(result.get("reason_code") or "RECIPE_NATIVE_OUTCOME_UNCONFIRMED")
        if effect == "unknown" or result.get("postcondition_state") in {"failed", "unavailable"}:
            if topology:
                self._bump_topology()
            raise GeometryError("RECIPE_NATIVE_POSTCONDITION_UNCONFIRMED")
        record["mutations"] += 1
        record["effect_state"] = "partial"
        if topology:
            self._bump_topology()
        raw = result.get("result")
        if isinstance(raw, dict) and "$codec" in raw:
            raw = NativeCodec().decode(raw)
        if isinstance(raw, dict) and "native_return" in raw:
            raw = raw["native_return"]
        return raw

    def run(self, recipe: Recipe, *, timeout_per_call: float = 120.0) -> dict[str, Any]:
        positive_seconds(timeout_per_call)
        compiled = self.compile(recipe)  # Invalid geometry never touches native/session.
        reasons = self.blockers(recipe)
        record = {
            "id": self.session.new_id(),
            "recipe_id": recipe.id,
            "status": "ready",
            "effect_state": "none",
            "phase": "preflight",
            "mutations": 0,
            "operations": [],
            "created": [],
            "seams": [],
            "blockers": reasons,
            "evidence_origin": getattr(self.session, "evidence_origin", "unknown"),
            "approximations": [
                {
                    "pattern_id": p.id,
                    "shape_id": s.id,
                    "tolerance_mm": s.approximation_tolerance_mm,
                    "output_segments": len(s.execution.segments),
                }
                for p in compiled
                for s in p.paths
                if s.approximation_tolerance_mm is not None
            ],
        }
        if reasons:
            return {**record, "status": "precondition_failed"}
        references, indices = {}, {}
        try:
            with self.session.writer():
                snapshot, identity, _ = self._snapshot()
                record.update(phase="checkpoint_pending", effect_state="unknown")
                checkpoint = (
                    self.checkpoint(self.session, record)
                    if self.checkpoint is not None
                    else self.session.checkpoint(record)
                )
                record["checkpoint"] = checkpoint
                # Saving a checkpoint itself can change paths/write files.
                record["effect_state"] = checkpoint.get("effect_state", "unknown")
                if checkpoint.get("valid") is not True or record["effect_state"] == "unknown":
                    raise GeometryError("CHECKPOINT_INVALID")
                snapshot, _, _ = self._snapshot(identity)
                occupied = {row["index"] for row in snapshot.value["patterns"]}
                for pattern in compiled:
                    # Revalidate document/session at every topology boundary.
                    self._snapshot(identity)
                    index = valid_index(
                        self._call(
                            pattern.creation_operation(),
                            record,
                            topology=True,
                            timeout=timeout_per_call,
                        )
                    )
                    if index in occupied:
                        raise GeometryError("CREATION_RETURNED_EXISTING_PATTERN")
                    occupied.add(index)
                    indices[pattern.id] = index
                    references[pattern.id] = self.session.new_id()
                    record["created"].append(
                        {
                            "pattern_id": pattern.id,
                            "native_index": index,
                            "resolution": "unresolved",
                        }
                    )
                    self._snapshot(identity)
                    self._call(
                        api_operation("SetPatternPieceName", [index, pattern.name]),
                        record,
                        timeout=timeout_per_call,
                    )
                    for shape in pattern.paths[1:]:
                        self._snapshot(identity)
                        # Internal creation's integer is retained in the receipt; it is NOT
                        # assumed to be a child index. The docs' description is ambiguous.
                        self._call(
                            pattern.internal_operation(shape.id, index),
                            record,
                            topology=True,
                            timeout=timeout_per_call,
                        )

                def map_all(snapshot, epoch):
                    result = {}
                    for pattern in compiled:
                        observed = self.observe_pattern(self.session, snapshot, indices[pattern.id])
                        if not isinstance(observed, NativePatternObservation):
                            raise GeometryError("NATIVE_EDGE_MAP_UNOBSERVED")
                        if observed.pattern_index != indices[pattern.id]:
                            raise GeometryError("PATTERN_OBSERVATION_WRONG_TARGET")
                        result[pattern.id] = bind_native_edges(
                            pattern,
                            observed,
                            session=self.session,
                            reference_id=references[pattern.id],
                            instance_key=identity[0],
                            document_id=identity[1],
                            topology_epoch=epoch,
                            tolerance_mm=self.mapping_tolerance_mm,
                        )
                    return result

                snapshot, _, epoch = self._snapshot(identity)
                bindings = map_all(snapshot, epoch)
                for seam in recipe.seams:
                    # Fresh full target geometry and seam inventory before each seam;
                    # a manual edit cannot be hidden by an unchanged managed epoch.
                    snapshot, _, epoch = self._snapshot(identity)
                    bindings = map_all(snapshot, epoch)
                    before = self.observe_seams(self.session, snapshot)

                    def target(t, *, bindings=bindings):
                        return SewTarget(bindings[t.pattern_id], t.shape_id, t.edge_id, t.reverse)

                    action = compile_sewing(
                        target(seam.first),
                        target(seam.second),
                        policy=seam.policy,
                        existing=before,
                        contract=self.sewing_contract,
                        session=self.session,
                        instance_key=identity[0],
                        document_id=identity[1],
                        topology_epoch=epoch,
                    )
                    if action.operation is not None:
                        raw = self._call(action.operation, record, timeout=timeout_per_call)
                        # Do not collapse False, strings, or unknown contract conflicts.
                        rule = self.sewing_contract.return_rule
                        if (rule == "BooleanSuccess" and raw is not True) or (
                            rule == "NonEmptyString" and (not isinstance(raw, str) or not raw)
                        ):
                            raise GeometryError("SEWING_RETURN_CONTRACT_MISMATCH")
                    after_snapshot, _, after_epoch = self._snapshot(identity)
                    if after_epoch != epoch:
                        raise GeometryError("TOPOLOGY_CHANGED_DURING_SEWING")
                    observed = self.observe_seams(self.session, after_snapshot)
                    actual = verify_sewing_targets(action, observed, session=self.session)
                    record["seams"].append(
                        {
                            "recipe_seam_id": seam.id,
                            "observed_seam_id": actual.id,
                            "mismatch_ratio": action.mismatch_ratio,
                            "intent": action.intent,
                            "reused": action.reused_seam_id is not None,
                            "postcondition": "passed",
                        }
                    )
                # All patterns, including recipes without seams, require geometry/name evidence.
                snapshot, _, epoch = self._snapshot(identity)
                bindings = map_all(snapshot, epoch)
                record["created"] = [
                    {
                        "pattern_id": pattern.id,
                        "ref": bindings[pattern.id].ref,
                        "native_index": indices[pattern.id],
                        "topology_epoch": epoch,
                        "observation_id": bindings[pattern.id].observation_id,
                        "resolution": "resolved",
                    }
                    for pattern in compiled
                ]
                for item in record['created']:
                    row = next(
                        row
                        for row in snapshot.value['patterns']
                        if row['index'] == item['native_index']
                    )
                    if row.get('ref') and row.get('information') is not None:
                        item.update(
                            snapshot_ref=row['ref'],
                            document_id=snapshot.value['document_id'],
                            native_identity_sha256=digest(
                                {'name': row['name'], 'information': row['information']}
                            ),
                        )
                record.update(status="completed", phase="verified_targets", effect_state="applied")
        except Exception as error:
            record["status"] = (
                "unknown_outcome" if record["effect_state"] == "unknown" else "failed"
            )
            record["reason_code"] = (
                error.reason_code if isinstance(error, GeometryError) else "RECIPE_ADAPTER_FAILED"
            )
            record["error_type"] = type(error).__name__
            # Bounded diagnostic text so an adapter-level failure is identifiable
            # without re-running the recipe or widening the record schema.
            record["error_detail"] = str(error)[:200]
            # A native read that never answered carries its bounded wake diagnostic (r49).
            from ..read_failure_diagnostics import failure_fields

            record.update(failure_fields(error))
            # Never retry, restore, delete created geometry, or overwrite uncertainty.
        return record
