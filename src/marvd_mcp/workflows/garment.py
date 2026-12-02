"""GarmentSpec compilation and parent-owned orchestration over existing native adapters."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass

from ..adapters.pattern import InternalShape, PatternSpec
from ..adapters.sewing import LengthPolicy
from ..garment_execution_scope import (
    canonical_spec,
    compile_execution_scope,
    preserve_capability,
    require_runtime_execution_scope,
    validate_owned_preserve_receipt,
)
from ..garment_specs import GarmentSpecV1
from ..geometry.model import Contour, GeometryError, Point, Segment
from ..geometry.outline import arc_length, segment_bounds, validate_outline, validate_path
from ..shared.codec import canonical_bytes, digest
from .recipes import EdgeTarget, Recipe, RecipeSeam, StageExecutionContext


@dataclass(frozen=True)
class GarmentPlan:
    plan_id: str
    plan_sha256: str
    spec_json: str
    capability_sha256: str
    avatar_sha256: str
    recipe: Recipe | None
    phases: tuple[str, ...]
    unsupported_features: tuple[dict, ...]
    measurement_residuals: tuple[dict, ...]
    execution_scope_json: str | None = None

    @property
    def ready(self):
        return not self.unsupported_features and self.recipe is not None

    @property
    def spec(self):
        return GarmentSpecV1.model_validate_json(self.spec_json)

    def lower_authoring(
        self,
        *,
        capabilities,
        avatar_observation,
        native_unit,
        capability_ids,
        binding_contract,
        sewing_contract=None,
        grainline_contract=None,
        arrangement_contract=None,
        arrangement_observation=None,
    ):
        """Compile to the ordinary broker protocol; no writer or native IO."""
        from .garment_operations import lower_garment_plan

        return lower_garment_plan(
            self,
            capabilities=capabilities,
            avatar_observation=avatar_observation,
            native_unit=native_unit,
            capability_ids=capability_ids,
            binding_contract=binding_contract,
            sewing_contract=sewing_contract,
            grainline_contract=grainline_contract,
            arrangement_contract=arrangement_contract,
            arrangement_observation=arrangement_observation,
        )

    def to_dict(self):
        contracts = {
            "preserve": ("current_document", "checkpoint_sidecars", "authoring.preserve"),
            "create": (
                "compiled_patterns_checkpoint",
                "native_pattern_indices",
                "authoring.patterns",
            ),
            "bind": ("native_pattern_indices", "semantic_refs", "authoring.bind"),
            "grainline": ("semantic_refs_grainlines", "grainline_readback", "authoring.grainline"),
            "materials": (
                "semantic_refs_material_assets",
                "material_readback",
                "authoring.materials",
            ),
            "notches": ("semantic_refs_notches", "notch_readback", "authoring.notches"),
            "internal_details": (
                "semantic_refs_internal_shapes",
                "internal_detail_readback",
                "authoring.internal_kind",
            ),
            "internal_folds": (
                "internal_refs_fold_spec",
                "internal_fold_readback",
                "authoring.folds.internal",
            ),
            "rest_capture": (
                "undeformed_mesh_semantics",
                "rest_correspondence",
                "authoring.rest_capture",
            ),
            "arrange": (
                "semantic_refs_avatar_landmarks",
                "placement_readback",
                "authoring.arrange",
            ),
            "sew": ("semantic_refs_interval_graph", "observed_seam_bindings", "authoring.sewing"),
            "seam_folds": (
                "observed_seam_bindings_fold_spec",
                "seam_fold_readback",
                "authoring.folds.seam",
            ),
            "atomic_import": (
                "created_pattern_refs_seam_fold_spec",
                "imported_document_epoch",
                "authoring.atomic_seam_fold_import",
            ),
            "rebind_material_restore": (
                "imported_document_epoch_sidecars",
                "restored_semantic_refs",
                "authoring.rebind_material_restore",
            ),
            "simulation": (
                "placed_garment_quality_profile",
                "converged_sim_mesh",
                "authoring.simulation",
            ),
            "simulation_quality": (
                "current_sim_mesh_rest_correspondence",
                "simulation_quality_evidence",
                "quality.metric",
            ),
            "retopology": (
                "passed_sim_surface_output_profile",
                "final_mesh",
                "authoring.retopology",
            ),
            "skinning": (
                "final_surface_avatar_rig",
                "verified_skin_bindings",
                "authoring.skinning",
            ),
            "candidate_quality": (
                "settled_candidate_samples",
                "candidate_physical_quality",
                "quality.metric",
            ),
            "candidate_seal": (
                "candidate_physical_quality_semantics",
                "sealed_candidate_zprj",
                "export.zprj",
            ),
            "final_quality": (
                "sim_evidence_final_mesh",
                "final_quality_evidence",
                "quality.metric",
            ),
            "export": ("final_state_output_profile", "verified_bundle", "export.zprj"),
            "consumer_verify": (
                "verified_bundle_consumer_profile",
                "consumer_readback",
                "consumer",
            ),
        }
        if self.spec.execution_scope.mode == "owned_project":
            contracts["preserve"] = (
                "isolated_owned_document_and_original_protection",
                "owned_project_checkpoint_roundtrip",
                preserve_capability(self.spec),
            )
        result = {
            "plan_id": self.plan_id,
            "plan_sha256": self.plan_sha256,
            "status": "ready" if self.ready else "precondition_failed",
            "spec": canonical_spec(self.spec),
            "capability_sha256": self.capability_sha256,
            "avatar_sha256": self.avatar_sha256,
            "phases": [
                {
                    "id": phase,
                    "depends_on": list(self.phases[index - 1 : index]),
                    "inputs": contracts[phase][0],
                    "outputs": contracts[phase][1],
                    "required_capability": contracts[phase][2],
                    "target_guard": {
                        "garment_id": self.spec.garment_id,
                        "avatar_ref": self.spec.avatar_ref,
                        "revalidate_document_epoch": True,
                    },
                    "receipt_required": True,
                }
                for index, phase in enumerate(self.phases)
            ],
            "unsupported_features": list(self.unsupported_features),
            "measurement_residuals": list(self.measurement_residuals),
        }
        if self.execution_scope_json is not None:
            from ..shared.codec import loads

            result["execution_scope"] = loads(self.execution_scope_json)
        return result


def _path(contour, transform=None):
    transform = transform or (lambda p: Point(p.x, p.y))
    if any(edge.kind == "host_sampled" for edge in contour.segments):
        raise GeometryError("HOST_SAMPLED_CONTOUR_ADAPTER_REQUIRED")
    value = Contour(
        tuple(
            Segment(
                edge.id,
                transform(edge.start),
                transform(edge.end),
                tuple(transform(point) for point in edge.controls),
            )
            for edge in contour.segments
        ),
        "mm",
        contour.closed,
    )
    (validate_outline if contour.closed else validate_path)(value)
    return value


def _bounds(contour):
    rows = [segment_bounds(edge) for edge in contour.segments]
    return (
        min(row[0] for row in rows),
        min(row[1] for row in rows),
        max(row[2] for row in rows),
        max(row[3] for row in rows),
    )


def compile_garment_spec(spec, capabilities: dict, avatar_observation: dict) -> GarmentPlan:
    """No IO or native mutation. Unavailable routes are returned before the first stage."""
    spec = spec if isinstance(spec, GarmentSpecV1) else GarmentSpecV1.model_validate(spec)
    canonical = canonical_bytes(canonical_spec(spec))
    if type(capabilities) is not dict or type(avatar_observation) is not dict:
        raise ValueError("GARMENT_CAPABILITY_AND_AVATAR_OBSERVATION_REQUIRED")
    blockers, residuals = [], []
    atomic = capabilities.get("authoring.atomic_seam_fold_import", {})
    atomic_selected = isinstance(atomic, dict) and atomic.get("selected") is True
    canonical_bytes(capabilities)
    canonical_bytes(avatar_observation)
    execution_scope, scope_diagnostics = compile_execution_scope(spec, capabilities)
    blockers.extend(scope_diagnostics)

    def unsupported(feature, target, reason):
        entry = {"feature": feature, "target": target, "reason_code": reason}
        if entry not in blockers:
            blockers.append(entry)

    def require(feature, target):
        binding = capabilities.get(feature)
        if not (
            isinstance(binding, dict)
            and binding.get("available") is True
            and binding.get("contract_checked") is True
            and binding.get("effect_verified") is True
            and isinstance(binding.get("evidence_id"), str)
            and binding["evidence_id"]
        ):
            unsupported(feature, target, "GARMENT_REQUIRED_CAPABILITY_UNAVAILABLE")

    if avatar_observation.get("avatar_ref") != spec.avatar_ref:
        unsupported("avatar", spec.avatar_ref, "AVATAR_TARGET_IDENTITY_MISMATCH")
    measurements = avatar_observation.get("measurements", {})
    if type(measurements) is not dict:
        measurements = {}
    dimensions = {}
    for binding in spec.measurement_bindings:
        row = measurements.get(binding.measurement_id, {})
        if type(row) is not dict:
            row = {}
        value = row.get("value")
        if (
            row.get("availability") != "observed"
            or row.get("unit") != "mm"
            or type(value) not in (int, float)
            or not math.isfinite(value)
            or value <= 0
            or row.get("coverage") != 1
            or not row.get("source_receipts")
            or row.get("avatar_ref") != spec.avatar_ref
        ):
            unsupported("measurement", binding.measurement_id, "GARMENT_MEASUREMENT_UNAVAILABLE")
            continue
        target = value * binding.ratio + binding.ease_mm
        key = (binding.panel_id, binding.dimension)
        previous = dimensions.get(key)
        if (
            not math.isfinite(target)
            or target <= 0
            or (previous and abs(previous[0] - target) > min(previous[1], binding.tolerance_mm))
        ):
            unsupported(
                "measurement_constraint", binding.panel_id, "MEASUREMENT_CONSTRAINT_CONFLICT"
            )
        else:
            minimum = max(previous[2], binding.scale_min) if previous else binding.scale_min
            maximum = min(previous[3], binding.scale_max) if previous else binding.scale_max
            if minimum > maximum:
                unsupported(
                    "measurement_constraint", binding.panel_id, "MEASUREMENT_SCALE_BOUNDS_CONFLICT"
                )
            else:
                dimensions[key] = (
                    previous[0] if previous else target,
                    min(previous[1], binding.tolerance_mm) if previous else binding.tolerance_mm,
                    minimum,
                    maximum,
                )

    patterns = []
    for panel in spec.panels:
        try:
            contour = _path(panel.outline)
            left, low, right, high = _bounds(contour)
            scales = [1.0, 1.0]
            for axis, dimension in enumerate(("width", "height")):
                constraint = dimensions.get((panel.id, dimension))
                if constraint:
                    current = (right - left) if axis == 0 else (high - low)
                    target, tolerance, minimum, maximum = constraint
                    scale = target / current
                    if not minimum <= scale <= maximum:
                        unsupported(
                            "measurement_constraint", panel.id, "MEASUREMENT_SCALE_OUT_OF_BOUNDS"
                        )
                    else:
                        scales[axis] = scale
                    residuals.append(
                        {
                            "panel_id": panel.id,
                            "dimension": dimension,
                            "target_mm": target,
                            "residual_mm": current * scales[axis] - target,
                            "tolerance_mm": tolerance,
                        }
                    )

            def transform(point, left=left, low=low, scales=scales):
                return Point(left + (point.x - left) * scales[0], low + (point.y - low) * scales[1])

            contour = _path(panel.outline, transform)
            bounds = _bounds(contour)
            for constraint in panel.source_constraints:
                current = (
                    bounds[2] - bounds[0]
                    if constraint.dimension == "width"
                    else bounds[3] - bounds[1]
                )
                if abs(current - constraint.target_mm) > constraint.tolerance_mm:
                    unsupported(
                        "source_constraint", panel.id, "PANEL_SOURCE_CONSTRAINT_UNSATISFIED"
                    )
            patterns.append(
                PatternSpec(
                    panel.id,
                    panel.name,
                    contour,
                    tuple(
                        InternalShape(shape.id, _path(shape.contour, transform))
                        for shape in panel.internal_shapes
                    ),
                )
            )
            if panel.notches:
                require("authoring.notches", panel.id)
            if any(edge.kind == "cubic" for edge in panel.outline.segments) or any(
                edge.kind == "cubic"
                for shape in panel.internal_shapes
                for edge in shape.contour.segments
            ):
                require("authoring.curves", panel.id)
        except GeometryError as error:
            unsupported("geometry", panel.id, error.reason_code)
    seams = []
    for seam in spec.seams:
        targets = [
            EdgeTarget(
                end.panel_id, end.edge_id, end.shape_id, end.reverse, (end.arc_start, end.arc_end)
            )
            for end in (seam.first, seam.second)
        ]
        seams.append(
            RecipeSeam(
                seam.id,
                *targets,
                LengthPolicy(
                    seam.intent,
                    seam.max_mismatch_ratio,
                    seam.duplicate_policy,
                ),
            )
        )
        if not atomic_selected:
            require(
                "authoring.partial_sewing"
                if any(end.arc_start != 0 or end.arc_end != 1 for end in (seam.first, seam.second))
                else "authoring.sewing",
                seam.id,
            )
        for opening in spec.intended_openings:
            for endpoint in (seam.first, seam.second):
                other = opening.endpoint
                if (endpoint.panel_id, endpoint.shape_id, endpoint.edge_id) == (
                    other.panel_id,
                    other.shape_id,
                    other.edge_id,
                ) and min(endpoint.arc_end, other.arc_end) > max(
                    endpoint.arc_start, other.arc_start
                ):
                    unsupported("intended_opening", opening.id, "INTENDED_OPENING_IS_SEWN")

    recipe = (
        Recipe(spec.garment_id, tuple(patterns), tuple(seams))
        if len(patterns) == len(spec.panels)
        else None
    )
    if recipe:
        for seam in recipe.seams:
            ends = []
            for end in (seam.first, seam.second):
                panel = next(panel for panel in recipe.patterns if panel.id == end.pattern_id)
                path = (
                    panel.outline
                    if end.shape_id == "outline"
                    else next(
                        shape.contour for shape in panel.internal_shapes if shape.id == end.shape_id
                    )
                )
                edge = next(edge for edge in path.segments if edge.id == end.edge_id)
                ends.append(
                    arc_length(edge)
                    * (end.normalized_arc_interval[1] - end.normalized_arc_interval[0])
                )
            if abs(ends[0] - ends[1]) / max(ends) > seam.policy.max_mismatch_ratio:
                unsupported("seam_length", seam.id, "SEWING_LENGTH_RATIO_EXCEEDED")

    generated = spec.execution_scope.mode == "generated_candidate"
    required = {
        "authoring.patterns",
        "authoring.bind",
        preserve_capability(spec),
        "authoring.arrange",
        "authoring.grainline",
        "authoring.simulation",
        "export.zprj",
    }
    # A disposable generated candidate has a real initial save in the parent;
    # it never promises lossless rollback of an existing user document.
    phases = ([] if generated else ["preserve"]) + ["create", "bind", "grainline"]
    for panel in spec.panels:
        for shape in panel.internal_shapes:
            if shape.kind != "internal":
                require("authoring.internal_kind." + shape.kind, panel.id + ":" + shape.id)
    if any(shape.kind != "internal" for panel in spec.panels for shape in panel.internal_shapes):
        phases.append("internal_details")
    if spec.materials:
        required.add("authoring.materials")
        phases.append("materials")
        for material in spec.materials:
            for property in material.required_physics:
                require("authoring.material.physics." + property, material.id)
            for property in material.required_appearance:
                require("authoring.material.appearance." + property, material.id)
            for texture in material.textures:
                require("authoring.texture." + texture.semantic, material.id)
    if any(panel.notches for panel in spec.panels):
        phases.append("notches")
    if any(fold.kind == "internal" for fold in spec.folds):
        required.add("authoring.folds.internal")
        phases.append("internal_folds")
    needs_rest = generated or any(
        name.startswith(("warp_strain", "weft_strain", "shear_deg", "seam_gap_"))
        for name in spec.quality_profile.metrics
    )
    if needs_rest:
        required.add("authoring.rest_capture")
        phases.append("rest_capture")
    phases.append("arrange")
    if spec.seams:
        phases.append("sew")
    if any(fold.kind == "seam" for fold in spec.folds):
        if not atomic_selected:
            required.add("authoring.folds.seam")
        phases.append("seam_folds")
    if atomic_selected:
        # This route changes object and mesh identity. Never reuse pre-import bindings/rest.
        required.add("authoring.atomic_seam_fold_import")
        # Import applies to the created patterns, never repeats their creation.
        phases = phases[: phases.index("arrange")]
        if "rest_capture" in phases:
            phases.remove("rest_capture")
        phases += ["atomic_import", "rebind_material_restore", "rest_capture", "arrange"]
        required.update({"authoring.rebind_material_restore", "authoring.rest_capture"})
        restore = capabilities.get("authoring.rebind_material_restore", {})
        preserved = restore.get("preserves", []) if isinstance(restore, dict) else []
        for feature in ("grainline", "materials", "notches", "internal_folds", "internal_details"):
            if feature in phases and feature not in preserved:
                unsupported(
                    "authoring.rebind_material_restore",
                    feature,
                    "IMPORT_DETAIL_PRESERVATION_UNAVAILABLE",
                )
    phases += ["simulation", "simulation_quality"]
    for name, rule in spec.quality_profile.metrics.items():
        if rule.required and name not in spec.quality_profile.not_applicable:
            required.add("quality.metric." + name)
    if spec.output_profile.retopology:
        required.add("authoring.retopology")
        if not generated:
            phases.append("retopology")
    if spec.output_profile.skinned and not generated:
        phases.append("skinning")
    phases += ["candidate_quality", "candidate_seal"] if generated else ["final_quality", "export"]
    required.update("export." + format for format in spec.output_profile.formats)
    if spec.output_profile.skinned:
        required.add("authoring.skinning")
    if spec.output_profile.formats or spec.output_profile.retopology or spec.output_profile.skinned:
        final_profile = spec.output_profile.mesh_quality
        if final_profile is None:
            unsupported(
                "output.mesh_quality",
                spec.output_profile.id,
                "GARMENT_FINAL_MESH_QUALITY_PROFILE_REQUIRED",
            )
        else:
            for name, rule in final_profile.metrics.items():
                if rule.required:
                    required.add("quality.output." + name)
    if spec.output_profile.require_consumer:
        required.add("consumer." + spec.output_profile.consumer_id)
        if not generated:
            phases.append("consumer_verify")
    for feature in sorted(required):
        require(feature, spec.garment_id)
    for arrangement in spec.arrangement:
        if arrangement.avatar_landmark not in avatar_observation.get("landmarks_mm", {}):
            unsupported("landmark", arrangement.avatar_landmark, "AVATAR_LANDMARK_UNAVAILABLE")
    if {entry.panel_id for entry in spec.arrangement} != {panel.id for panel in spec.panels}:
        unsupported("arrangement", spec.garment_id, "GARMENT_ARRANGEMENT_INCOMPLETE")
    if any(
        entry.strengthen and not entry.release_strengthen_before_final for entry in spec.arrangement
    ):
        unsupported("strengthen", spec.garment_id, "FINAL_STRENGTHEN_RELEASE_REQUIRED")
    capability_sha, avatar_sha = digest(capabilities), digest(avatar_observation)
    plan_hash = digest(
        {
            "spec": canonical_spec(spec),
            "capabilities": capability_sha,
            "avatar": avatar_sha,
            "phases": phases,
            "residuals": residuals,
        }
    )
    return GarmentPlan(
        "garment-" + plan_hash,
        plan_hash,
        canonical.decode(),
        capability_sha,
        avatar_sha,
        recipe,
        tuple(phases),
        tuple(blockers),
        tuple(residuals),
        canonical_bytes(execution_scope).decode() if execution_scope is not None else None,
    )


def compile_generated_candidate_spec(spec, capabilities, avatar_observation):
    """Compile the separate generated scope without deleting preservation errors."""
    spec = spec if isinstance(spec, GarmentSpecV1) else GarmentSpecV1.model_validate(spec)
    if spec.execution_scope.mode != "generated_candidate":
        raise ValueError("GENERATED_EXECUTION_MODE_REQUIRED")
    return compile_garment_spec(spec, capabilities, avatar_observation)


def run_garment_plan(job_context, plan: GarmentPlan) -> dict:
    """Parent-session orchestration; preparation never grants execution.

    The concrete session budget must already cover inspection and checkpointing.
    Attaching a counter here would omit earlier calls in the accepted parent job.
    """
    context = getattr(job_context, "stage_context", None)
    prior_effect = (
        context.record.get("effect_state", "unknown")
        if isinstance(context, StageExecutionContext)
        else "none"
    )
    if not plan.ready:
        return {
            "status": "precondition_failed",
            "effect_state": prior_effect,
            "unsupported_features": list(plan.unsupported_features),
        }
    runner = job_context.recipe_runner
    if digest(job_context.capabilities) != plan.capability_sha256:
        return {
            "status": "precondition_failed",
            "effect_state": prior_effect,
            "reason_code": "GARMENT_CAPABILITY_EPOCH_CHANGED",
        }
    if digest(job_context.avatar_observation) != plan.avatar_sha256:
        return {
            "status": "precondition_failed",
            "effect_state": prior_effect,
            "reason_code": "GARMENT_AVATAR_OBSERVATION_CHANGED",
        }
    try:
        scope_binding = require_runtime_execution_scope(plan, job_context, runner.session)
    except ValueError as error:
        return {
            "status": "precondition_failed",
            "effect_state": prior_effect,
            "reason_code": str(error),
        }
    try:
        reasons = runner.blockers(plan.recipe)
    except GeometryError as error:
        return {
            "status": "precondition_failed",
            "effect_state": prior_effect,
            "reason_code": error.reason_code,
        }
    from ..native_runtime import NativeJobBudget

    try:
        budget = NativeJobBudget.require_active(
            runner.session,
            job_id=getattr(job_context, "parent_job_id", None),
            limit=plan.spec.budget.native_calls,
        )
    except ValueError as error:
        if getattr(error, "native_outcome_unknown", False):
            if isinstance(context, StageExecutionContext):
                context.record["effect_state"] = "unknown"
            return {
                "status": "unknown_outcome",
                "execution_state": "interrupted",
                "effect_state": "unknown",
                "reason_code": error.reason_code,
            }
        reasons.append("GARMENT_PARENT_SESSION_NATIVE_CALL_ACCOUNTING_UNAVAILABLE")
        reasons.append(getattr(error, "reason_code", str(error)))
    phase_handlers = dict(getattr(job_context, "phase_handlers", {}))
    from ..garment_observation import GarmentMeasurementObserver

    observer = getattr(job_context, "garment_observer", None)
    if isinstance(observer, GarmentMeasurementObserver):
        phase_handlers.setdefault("simulation_quality", observer.phase_handler)
        rest = observer.rest_observer()
        if rest is not None:
            phase_handlers.setdefault("rest_capture", rest.phase_handler)
    from ..garment_delivery import GarmentDelivery

    delivery = getattr(job_context, "garment_delivery", None)
    if isinstance(delivery, GarmentDelivery):
        phase_handlers.setdefault("final_quality", delivery.final_quality)
        phase_handlers.setdefault("export", delivery.export)
        phase_handlers.setdefault("consumer_verify", delivery.consumer_verify)
    native_phases = {"create", "bind", "sew"}
    for phase in plan.phases:
        if phase not in native_phases and not callable(phase_handlers.get(phase)):
            reasons.append("GARMENT_PHASE_ADAPTER_REQUIRED:" + phase)
    if not callable(getattr(job_context, "record_phase", None)):
        reasons.append("GARMENT_PHASE_JOURNAL_REQUIRED")
    if reasons:
        return {"status": "precondition_failed", "effect_state": prior_effect, "blockers": reasons}
    context = job_context.stage_context
    if not isinstance(context, StageExecutionContext):
        raise GeometryError("PARENT_STAGE_CONTEXT_REQUIRED")
    if context.compiled_recipe != runner.compile(plan.recipe):
        raise GeometryError("GARMENT_COMPILED_RECIPE_CHANGED")
    result = {
        "status": "running",
        "plan_id": plan.plan_id,
        "execution_state": "running",
        "quality_state": "unknown",
        "delivery_state": "pending",
        "phases": [],
        "effect_state": context.record.get("effect_state", "none"),
    }
    completed = getattr(job_context, "completed_phases", {})
    if completed and not callable(getattr(job_context, "validate_completed_phase", None)):
        return {
            "status": "precondition_failed",
            "effect_state": context.record.get("effect_state", "unknown"),
            "reason_code": "GARMENT_COMPLETED_PHASE_VALIDATOR_REQUIRED",
        }
    deadline = budget.deadline_monotonic
    if deadline is None:
        # Legacy parent callers without the optional durable time budget retain
        # their local bound. NativeGarmentAuthoringFactory requires the exact
        # spec deadline before its first accepted inspection.
        deadline = time.monotonic() + plan.spec.budget.seconds
    try:
        for phase in plan.phases:
            context.require(runner.session)
            NativeJobBudget.require_active(
                runner.session,
                job_id=job_context.parent_job_id,
                limit=plan.spec.budget.native_calls,
            )
            if time.monotonic() >= deadline:
                raise GeometryError("GARMENT_BUDGET_EXHAUSTED")
            if phase in completed:
                receipt = job_context.validate_completed_phase(phase, completed[phase], plan)
            elif phase == "create":
                runner.create_patterns(context)
                receipt = {
                    "status": "ok",
                    "effect_state": context.record["effect_state"],
                    "postcondition_state": "not_checked",
                    "created": dict(context.indices),
                }
            elif phase == "bind":
                runner.bind_patterns(context)
                after_bind = getattr(job_context, "after_bind", None)
                if callable(after_bind):
                    after_bind(job_context, plan, context)
                receipt = {
                    "status": "ok",
                    "postcondition_state": "passed",
                    "bindings": {
                        key: value.observation_id for key, value in context.bindings.items()
                    },
                }
            elif phase == "sew":
                runner.apply_seams(context, plan.recipe)
                receipt = {
                    "status": "ok",
                    "postcondition_state": "passed",
                    "seams": list(context.record["seams"]),
                }
            else:
                prior_effect = context.record["effect_state"]
                context.record["effect_state"] = "unknown"
                receipt = phase_handlers[phase](job_context, plan, context)
            if type(receipt) is not dict:
                raise GeometryError("GARMENT_PHASE_RECEIPT_INVALID")
            # A save/reopen acknowledgement cannot stand in for physical restoration.
            # Refusal receipts retain their original cause and known effect.
            if phase == 'preserve' and receipt.get('status') in {'ok', 'completed'}:
                try:
                    validate_owned_preserve_receipt(receipt, scope_binding)
                except ValueError as error:
                    receipt = {
                        **receipt,
                        "status": "unverified",
                        "reason_code": str(error),
                        "postcondition_state": "not_checked",
                    }
            NativeJobBudget.require_active(
                runner.session,
                job_id=job_context.parent_job_id,
                limit=plan.spec.budget.native_calls,
            )
            if phase not in native_phases and phase not in completed:
                effect = receipt.get("effect_state", "unknown")
                context.record["effect_state"] = (
                    "unknown"
                    if effect not in {"none", "applied", "partial"}
                    else "partial"
                    if prior_effect in {"partial", "applied"} and effect != "none"
                    else prior_effect
                    if effect == "none"
                    else effect
                )
            result["effect_state"] = context.record.get("effect_state", "unknown")
            job_context.record_phase(phase, receipt, plan)
            result["phases"].append({"phase": phase, "receipt": receipt})
            if receipt.get("status") not in {"ok", "completed"}:
                return {
                    **result,
                    "status": (
                        "unknown_outcome"
                        if result["effect_state"] == "unknown"
                        else receipt.get("status", "unknown_outcome")
                    ),
                    "execution_state": "interrupted",
                    "effect_state": context.record.get("effect_state", "unknown"),
                    "reason_code": receipt.get("reason_code", "GARMENT_PHASE_UNCONFIRMED"),
                }
            if phase != "create" and receipt.get("postcondition_state") != "passed":
                return {
                    **result,
                    "status": "unknown_outcome"
                    if result["effect_state"] == "unknown"
                    else "unverified",
                    "execution_state": "interrupted",
                    "effect_state": context.record.get("effect_state", "unknown"),
                    "reason_code": "GARMENT_PHASE_READBACK_REQUIRED",
                }
            if phase not in native_phases and phase not in completed:
                effect = receipt.get("effect_state", "unknown")
                if effect not in {"none", "applied", "partial"}:
                    raise GeometryError("GARMENT_PHASE_EFFECT_UNCONFIRMED")
            if phase in {"simulation_quality", "final_quality", "candidate_quality"}:
                result["quality_state"] = receipt.get("quality_state", "unknown")
                if result["quality_state"] != "pass":
                    return {
                        **result,
                        "status": "quality_failed"
                        if result["quality_state"] == "fail"
                        else "unverified",
                        "execution_state": "interrupted",
                    }
            if phase == "candidate_seal":
                result["candidate_state"] = receipt.get("candidate_state", "unsealed")
            if phase in {"export", "consumer_verify"}:
                result["delivery_state"] = receipt.get("delivery_state", "unverified")
        result.update(execution_state="completed", effect_state=context.record["effect_state"])
        if plan.spec.execution_scope.mode == "generated_candidate":
            result["status"] = (
                "generated_candidate_sealed"
                if result["quality_state"] == "pass" and result.get("candidate_state") == "sealed"
                else "unverified"
            )
            result["delivery_state"] = "pending"
        else:
            result["status"] = (
                "completed"
                if (result["quality_state"] == "pass" and result["delivery_state"] == "verified")
                else "unverified"
            )
        if (
            result["status"] in {"completed", "generated_candidate_sealed"}
            and result["effect_state"] == "partial"
        ):
            # Each successful mutation retains a partial prefix while later
            # phases remain. All requested phases and readbacks have now passed.
            context.record["effect_state"] = result["effect_state"] = "applied"
    except Exception as error:
        effect = (
            "unknown"
            if getattr(error, "native_outcome_unknown", False)
            else context.record.get("effect_state", "unknown")
        )
        context.record["effect_state"] = effect
        reason = getattr(error, "reason_code", "GARMENT_PHASE_FAILED")
        cancelled = reason in {
            "GARMENT_CANCELLED_AT_BOUNDARY",
            "NATIVE_GARMENT_CANCELLED_AT_BOUNDARY",
        }
        result.update(
            status="unknown_outcome"
            if effect == "unknown"
            else "cancelled"
            if cancelled
            else "interrupted",
            execution_state="interrupted",
            effect_state=effect,
            reason_code=reason,
            error=str(error)[:300],
        )
    return result
