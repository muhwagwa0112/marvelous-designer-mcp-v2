"""Lower design geometry to the ordinary broker's immutable operation protocol.

Only installed native routes are emitted. A partial lowering is inspectable but
is never executable when any requested phase lacks a qualified native route.
Compilation performs no IO, acquires no writer and creates no nested jobs.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..adapters.pattern import api_operation, compile_pattern, point_payload
from ..geometry.model import GeometryError, unit_scale
from ..geometry.outline import arc_length
from ..shared.authoring_refs import validate_plan_refs
from ..shared.codec import canonical_bytes, digest, loads
from ..shared.native_call_budget import ARGUMENT as NATIVE_BUDGET_ARGUMENT
from ..shared.native_call_budget import CONTRACT as NATIVE_BUDGET_CONTRACT
from ..shared.native_semantic_sewing import MAX_EDGES, MAX_PATTERNS, MAX_SEAMS
from ..shared.seam_relations import EVIDENCE_ID as SEWING_EVIDENCE_ID
from .recipes import Recipe

BINDING_PROTOCOL = "straight_outer_edges_v1"
BINDING_WORKFLOW = "observe_pattern_binding"
CREATION_WORKFLOW = "create_semantic_pattern"
SEWING_WORKFLOW = "semantic_sew"
GRAINLINE_WORKFLOW = "set_semantic_grainline"
ARRANGEMENT_WORKFLOW = "arrange_semantic_pattern"
_BINDING_METHODS = (
    "GetPatternCount",
    "GetPatternPieceName",
    "GetPatternInputInformation",
    "GetLineLength",
)


@dataclass(frozen=True)
class GarmentAuthoringPlan:
    ordinary_plan_json: str
    unsupported_features: tuple[dict, ...]

    @property
    def plan(self):
        """A fresh JSON value; callers cannot mutate the retained compiled bytes."""
        return loads(self.ordinary_plan_json)

    @property
    def ready(self):
        return not self.unsupported_features and bool(self.plan["operations"])

    def to_dict(self):
        return {
            "status": "ready" if self.ready else "precondition_failed",
            "plan": self.plan,
            "plan_sha256": digest(self.plan),
            "unsupported_features": list(self.unsupported_features),
        }


def _stage(phase, *semantic_ids):
    return phase + ":" + digest(list(semantic_ids))


def _ref(stage_id, path=()):
    return {"$stage_ref": {"stage_id": stage_id, "path": list(path)}}


def _result(plan, blockers):
    if plan["operations"]:
        validate_plan_refs(plan)
    return GarmentAuthoringPlan(canonical_bytes(plan).decode("utf-8"), tuple(blockers))


def compile_recipe_authoring(
    recipe: Recipe,
    *,
    native_unit,
    capability_ids,
    binding_contract,
    capabilities=None,
    sewing_contract=None,
    native_call_budget=None,
    grainlines=None,
    grainline_contract=None,
    placements=None,
    arrangement_contract=None,
    arrangement_observation=None,
) -> GarmentAuthoringPlan:
    """Compile freshness-guarded semantic creation/binding; refuse missing routes.

    ``capability_ids``, ``native_unit`` and ``binding_contract`` come from installed
    host qualification, never GarmentSpec fields. Presence alone grants no effect
    authority; the submitting factory must retain that qualification's receipts.
    The ordinary broker independently enforces its grant and native ownership.
    """
    if not isinstance(recipe, Recipe):
        raise ValueError("GARMENT_RECIPE_REQUIRED")
    if native_call_budget is not None and (
        type(native_call_budget) is not int or native_call_budget < 0
    ):
        raise ValueError("GARMENT_NATIVE_CALL_BUDGET_INVALID")
    canonical_bytes(binding_contract)
    canonical_bytes(sewing_contract)
    canonical_bytes(grainline_contract)
    canonical_bytes(grainlines)
    canonical_bytes(placements)
    canonical_bytes(arrangement_contract)
    canonical_bytes(arrangement_observation)
    if grainlines is not None and (
        type(grainlines) is not dict
        or set(grainlines) != {pattern.id for pattern in recipe.patterns}
    ):
        raise ValueError("GARMENT_GRAINLINE_PANEL_SET_INVALID")
    if placements is not None and (
        type(placements) is not dict
        or not set(placements) <= {pattern.id for pattern in recipe.patterns}
    ):
        raise ValueError("GARMENT_ARRANGEMENT_PANEL_SET_INVALID")
    if capabilities is not None and type(capabilities) is not dict:
        raise ValueError("GARMENT_NATIVE_CAPABILITY_EVIDENCE_REQUIRED")
    canonical_bytes(capabilities)
    if type(capability_ids) not in (list, tuple, set, frozenset) or any(
        type(item) is not str for item in capability_ids
    ):
        raise ValueError("GARMENT_NATIVE_CAPABILITY_IDS_REQUIRED")
    available = set(capability_ids)
    plan = {
        "reference_protocol": "prior_stage_json_v1",
        "recipe_id": recipe.id,
        "stage_ids": [],
        "operations": [],
        "stage_phases": [],
        "semantic_stages": {},
    }
    if native_call_budget is not None:
        plan["native_call_budget"] = {
            "contract": NATIVE_BUDGET_CONTRACT,
            "limit": native_call_budget,
            "scope": "authoring_job_native_calls",
            "prepare_discovery_included": False,
        }
    blockers = []

    def unsupported(feature, target, reason):
        entry = {"feature": feature, "target": target, "reason_code": reason}
        if entry not in blockers:
            blockers.append(entry)

    def require_capability(capability, stage_id):
        if capability not in available:
            unsupported(capability, stage_id, "GARMENT_ORDINARY_NATIVE_CAPABILITY_UNAVAILABLE")
        row = (capabilities or {}).get(capability)
        if not (
            type(row) is dict
            and row.get("available") is True
            and row.get("contract_checked") is True
            and row.get("effect_verified") is True
            and type(row.get("evidence_id")) is str
            and bool(row["evidence_id"])
        ):
            unsupported(capability, stage_id, "GARMENT_NATIVE_ROUTE_EFFECT_EVIDENCE_UNAVAILABLE")

    def emit(phase, stage_id, operation):
        if native_call_budget is not None:
            if operation.get("kind") == "workflow" and operation.get("workflow") in {
                BINDING_WORKFLOW,
                CREATION_WORKFLOW,
                SEWING_WORKFLOW,
                GRAINLINE_WORKFLOW,
                ARRANGEMENT_WORKFLOW,
            }:
                remaining = (
                    _ref(plan["stage_ids"][-1], ["native_call_budget", "remaining"])
                    if plan["stage_ids"]
                    else native_call_budget
                )
                operation["kwargs"][NATIVE_BUDGET_ARGUMENT] = remaining
            else:
                unsupported("budget", stage_id, "GARMENT_NATIVE_CALL_ACCOUNTING_ROUTE_UNAVAILABLE")
        plan["stage_ids"].append(stage_id)
        plan["operations"].append(operation)
        plan["stage_phases"].append(phase)
        require_capability(operation["capability_id"], stage_id)
        methods = ()
        if operation.get("workflow") in {BINDING_WORKFLOW, CREATION_WORKFLOW}:
            methods = _BINDING_METHODS
        if operation.get("workflow") == CREATION_WORKFLOW:
            methods += ("CreatePatternWithPoints", "SetPatternPieceName")
        if operation.get("workflow") == SEWING_WORKFLOW:
            methods = _BINDING_METHODS + (
                "GetSeamlinePairGroupCount",
                "ExportPatternJSON",
                "AddSeamlinePairGroup",
            )
        if operation.get("workflow") == GRAINLINE_WORKFLOW:
            methods = _BINDING_METHODS + (
                "GetPatternPieceGrainDirection",
                "SetPatternPieceGrainDirection",
            )
        for method in methods:
            require_capability("api.pattern_api." + method, stage_id)
        if operation.get("workflow") == ARRANGEMENT_WORKFLOW:
            from ..shared.native_semantic_arrangement import REQUIRED_METHODS

            for module, names in REQUIRED_METHODS.items():
                for method in names:
                    require_capability("api." + module + "." + method, stage_id)

    # These are implementation bounds of the selected native observer, not
    # tunable request budgets. A caller's advertised larger limit cannot widen
    # the actual parser, and a guaranteed later refusal must precede creation.
    if len(recipe.patterns) > MAX_PATTERNS:
        unsupported("authoring.patterns", recipe.id, "GARMENT_NATIVE_PATTERN_LIMIT_EXCEEDED")
    if len(recipe.seams) > MAX_SEAMS:
        unsupported("authoring.sewing", recipe.id, "GARMENT_NATIVE_SEAM_LIMIT_EXCEEDED")
    for pattern in recipe.patterns:
        for shape_id, contour in [
            ("outline", pattern.outline),
            *((shape.id, shape.contour) for shape in pattern.internal_shapes),
        ]:
            if len(contour.segments) > MAX_EDGES:
                unsupported(
                    "authoring.bind",
                    pattern.id + ":" + shape_id,
                    "GARMENT_NATIVE_EDGE_LIMIT_EXCEEDED",
                )
    if blockers:
        return _result(plan, blockers)

    try:
        if type(native_unit) is not str:
            raise GeometryError("EXPLICIT_PHYSICAL_UNIT_REQUIRED")
        unit_scale(native_unit)
    except GeometryError as error:
        unsupported("authoring.patterns", recipe.id, error.reason_code)
        if recipe.seams:
            unsupported("authoring.sewing", recipe.id, "GARMENT_SEMANTIC_SEWING_ROUTE_UNAVAILABLE")
        return _result(plan, blockers)

    unit_binding = (
        binding_contract.get("unit_binding", {}) if type(binding_contract) is dict else {}
    )
    binding_available = (
        type(binding_contract) is dict
        and binding_contract.get("contract") == BINDING_PROTOCOL
        and binding_contract.get("available") is True
        and type(unit_binding) is dict
        and unit_binding.get("unit") == native_unit
        and type(unit_binding.get("meters_per_native_unit")) in (int, float)
        and unit_binding["meters_per_native_unit"] == unit_scale(native_unit) / 1000
        and type(unit_binding.get("evidence_id")) is str
        and bool(unit_binding["evidence_id"])
        and type(unit_binding.get("executable_sha256")) is str
        and re.fullmatch(r"[0-9a-f]{64}", unit_binding["executable_sha256"]) is not None
    )
    if not binding_available:
        unsupported("authoring.bind", recipe.id, "GARMENT_SEMANTIC_BINDING_CONTRACT_UNAVAILABLE")
    if len({pattern.name for pattern in recipe.patterns}) != len(recipe.patterns):
        unsupported("authoring.patterns", recipe.id, "GARMENT_TARGET_NAME_DUPLICATE")

    compiled = []
    for pattern in recipe.patterns:
        try:
            compiled.append(compile_pattern(pattern, native_unit=native_unit))
        except GeometryError as error:
            unsupported("authoring.patterns", pattern.id, error.reason_code)

    def semantic_paths(pattern):
        return [
            {
                "id": "outline",
                "closed": True,
                "edges": [
                    {
                        "id": edge.id,
                        "start_mm": [edge.start.x, edge.start.y],
                        "end_mm": [edge.end.x, edge.end.y],
                    }
                    for edge in pattern.paths[0].source.segments
                ],
            }
        ]

    # This native workflow checks count+fresh index BEFORE naming, then observes
    # geometry. Never fall back to a raw creator followed by a stale-index rename.
    for pattern in compiled:
        if not binding_available:
            continue
        creation = _stage("create", pattern.id)
        plan["semantic_stages"][pattern.id] = {"create": creation}
        emit(
            "create",
            creation,
            {
                "kind": "workflow",
                "capability_id": "workflow." + CREATION_WORKFLOW,
                "workflow": CREATION_WORKFLOW,
                "module": None,
                "function": None,
                "args": [],
                "kwargs": {
                    "panel_id": pattern.id,
                    "name": pattern.name,
                    "paths": semantic_paths(pattern),
                    "tolerance_mm": 0.001,
                },
            },
        )
        for shape in pattern.paths[1:]:
            emit(
                "create",
                _stage("internal", pattern.id, shape.id),
                api_operation(
                    "CreateInternalShapeWithPoints",
                    [
                        _ref(creation, ["pattern_index"]),
                        point_payload(shape),
                        shape.execution.closed,
                    ],
                ),
            )
            unsupported(
                "authoring.bind",
                pattern.id + ":" + shape.id,
                "GARMENT_INTERNAL_BINDING_ROUTE_UNAVAILABLE",
            )

    # Re-observe after all creations/internals: earlier creator bindings are not
    # asserted to survive intervening topology changes.
    for pattern in compiled:
        if not binding_available:
            continue
        outline = pattern.paths[0]
        if any(edge.controls for edge in outline.source.segments):
            unsupported("authoring.bind", pattern.id, "GARMENT_CURVE_BINDING_ROUTE_UNAVAILABLE")
            continue
        binding = _stage("bind", pattern.id)
        plan["semantic_stages"][pattern.id]["bind"] = binding
        emit(
            "bind",
            binding,
            {
                "kind": "workflow",
                "capability_id": "workflow." + BINDING_WORKFLOW,
                "workflow": BINDING_WORKFLOW,
                "module": None,
                "function": None,
                "args": [],
                "kwargs": {
                    "pattern_index": _ref(_stage("create", pattern.id), ["pattern_index"]),
                    "panel_id": pattern.id,
                    "name": pattern.name,
                    "paths": semantic_paths(pattern),
                    "tolerance_mm": 0.001,
                },
            },
        )
    if grainlines is not None:
        from ..shared.native_grainline import CONTRACT as GRAINLINE_CONTRACT
        from ..shared.native_grainline import _vector

        supported = (
            type(grainline_contract) is dict
            and grainline_contract.get("contract") == GRAINLINE_CONTRACT
            and grainline_contract.get("available") is True
            and grainline_contract.get("contract_checked") is True
            and type(grainline_contract.get("evidence_id")) is str
            and bool(grainline_contract["evidence_id"])
            and canonical_bytes(grainline_contract.get("unit_binding"))
            == canonical_bytes(unit_binding)
        )
        for pattern in recipe.patterns:
            vector = _vector(grainlines[pattern.id])
            if not supported:
                unsupported(
                    "authoring.grainline",
                    pattern.id,
                    (grainline_contract or {}).get("reason_code")
                    or "GARMENT_GRAINLINE_ANGLE_BASIS_UNQUALIFIED",
                )
                continue
            prior = plan["semantic_stages"].get(pattern.id, {}).get("bind")
            if prior is None:
                unsupported(
                    "authoring.grainline", pattern.id, "GARMENT_GRAINLINE_BINDING_UNAVAILABLE"
                )
                continue
            stage = _stage("grainline", pattern.id)
            emit(
                "grainline",
                stage,
                {
                    "kind": "workflow",
                    "capability_id": "workflow." + GRAINLINE_WORKFLOW,
                    "workflow": GRAINLINE_WORKFLOW,
                    "module": None,
                    "function": None,
                    "args": [],
                    "kwargs": {"binding": _ref(prior, ["binding"]), "vector": vector},
                },
            )
            plan["semantic_stages"][pattern.id]["grainline"] = stage
    if placements:
        from ..shared.native_semantic_arrangement import (
            CONTRACT,
            REQUIRED_METHODS,
            project_placement,
        )

        supported = (
            type(arrangement_contract) is dict
            and arrangement_contract.get("contract") == CONTRACT
            and arrangement_contract.get("available") is True
            and arrangement_contract.get("contract_checked") is True
            and canonical_bytes(arrangement_contract.get("required_methods"))
            == canonical_bytes(REQUIRED_METHODS)
            and canonical_bytes(arrangement_contract.get("unit_binding"))
            == canonical_bytes(unit_binding)
            and type(arrangement_observation) is dict
            and arrangement_contract.get("scope_sha256")
            == digest(arrangement_observation.get("source"))
            and arrangement_contract.get("evidence_id")
            == arrangement_observation.get("evidence_id")
        )
        for panel_id, placement in placements.items():
            if not supported:
                unsupported(
                    "authoring.arrange",
                    panel_id,
                    (arrangement_contract or {}).get("reason_code")
                    or "GARMENT_AVATAR_LANDMARK_FRAME_ADAPTER_UNAVAILABLE",
                )
                continue
            try:
                project_placement(placement, arrangement_observation)
            except (ValueError, TypeError) as error:
                unsupported("authoring.arrange", panel_id, str(error))
                continue
            prior = plan["semantic_stages"].get(panel_id, {}).get("bind")
            if prior is None:
                unsupported(
                    "authoring.arrange", panel_id, "GARMENT_ARRANGEMENT_BINDING_UNAVAILABLE"
                )
                continue
            stage = _stage("arrange", panel_id)
            emit(
                "arrange",
                stage,
                {
                    "kind": "workflow",
                    "capability_id": "workflow." + ARRANGEMENT_WORKFLOW,
                    "workflow": ARRANGEMENT_WORKFLOW,
                    "module": None,
                    "function": None,
                    "args": [],
                    "kwargs": {"binding": _ref(prior, ["binding"]), "placement": placement},
                },
            )
            plan["semantic_stages"][panel_id]["arrange"] = stage
    planned_pairs = {}
    for seam in recipe.seams:
        # A source-owned native workflow re-observes both geometries and the full
        # relation inventory before and after a single native mutation. Bare API
        # calls cannot substitute for that duplicate/interval/direction proof.
        supported = (
            type(sewing_contract) is dict
            and sewing_contract.get("contract") == "straight_outer_sewing_v1"
            and sewing_contract.get("available") is True
            and sewing_contract.get("evidence_id") == SEWING_EVIDENCE_ID
        )
        if not supported:
            unsupported("authoring.sewing", seam.id, "GARMENT_SEMANTIC_SEWING_ROUTE_UNAVAILABLE")
        if any(end.shape_id != "outline" for end in (seam.first, seam.second)):
            unsupported(
                "authoring.sewing", seam.id, "GARMENT_INTERNAL_SEMANTIC_SEWING_ROUTE_UNAVAILABLE"
            )
            continue
        if any(end.normalized_arc_interval != (0.0, 1.0) for end in (seam.first, seam.second)):
            unsupported(
                "authoring.sewing", seam.id, "GARMENT_PARTIAL_SEMANTIC_SEWING_ROUTE_UNAVAILABLE"
            )
            continue
        addresses = [
            (end.pattern_id, end.shape_id, end.edge_id) for end in (seam.first, seam.second)
        ]
        if addresses[0] == addresses[1]:
            unsupported("authoring.sewing", seam.id, "SELF_SEWING_EDGE_REJECTED")
            continue
        pair = tuple(sorted(addresses))
        directions = dict(zip(addresses, (seam.first.reverse, seam.second.reverse), strict=True))
        if pair in planned_pairs:
            if seam.policy.duplicate_policy == "reject":
                unsupported("authoring.sewing", seam.id, "DUPLICATE_SEAM")
                continue
            if directions != planned_pairs[pair]:
                unsupported(
                    "authoring.sewing", seam.id, "DUPLICATE_SEAM_DIRECTION_OR_MULTIPLICITY_CONFLICT"
                )
                continue
            if seam.policy.duplicate_policy == "allow_parallel":
                unsupported(
                    "authoring.sewing",
                    seam.id,
                    "GARMENT_PARALLEL_SEMANTIC_SEWING_ROUTE_UNAVAILABLE",
                )
                continue
        planned_pairs[pair] = directions
        lengths = []
        for end in (seam.first, seam.second):
            panel = next(pattern for pattern in recipe.patterns if pattern.id == end.pattern_id)
            edge = next(edge for edge in panel.outline.segments if edge.id == end.edge_id)
            lengths.append(arc_length(edge))
        if abs(lengths[0] - lengths[1]) / max(lengths) > seam.policy.max_mismatch_ratio:
            unsupported("authoring.sewing", seam.id, "SEWING_LENGTH_RATIO_EXCEEDED")
            continue
        if not supported:
            continue
        if any(
            "bind" not in plan["semantic_stages"].get(end.pattern_id, {})
            for end in (seam.first, seam.second)
        ):
            unsupported("authoring.sewing", seam.id, "GARMENT_SEMANTIC_SEWING_BINDING_UNAVAILABLE")
            continue

        def endpoint(end):
            return {
                "pattern_id": end.pattern_id,
                "shape_id": end.shape_id,
                "edge_id": end.edge_id,
                "reverse": end.reverse,
                "normalized_arc_interval": list(end.normalized_arc_interval),
            }

        emit(
            "sew",
            _stage("sew", seam.id),
            {
                "kind": "workflow",
                "capability_id": "workflow." + SEWING_WORKFLOW,
                "workflow": SEWING_WORKFLOW,
                "module": None,
                "function": None,
                "args": [],
                "kwargs": {
                    "seam": {
                        "id": seam.id,
                        "first": endpoint(seam.first),
                        "second": endpoint(seam.second),
                        "policy": {
                            "intent": seam.policy.intent,
                            "max_mismatch_ratio": seam.policy.max_mismatch_ratio,
                            "duplicate_policy": seam.policy.duplicate_policy,
                        },
                    },
                    "bindings": [
                        _ref(plan["semantic_stages"][end.pattern_id]["bind"], ["binding"])
                        for end in (seam.first, seam.second)
                    ],
                },
            },
        )
    return _result(plan, blockers)


_PHASE_BLOCKERS = {
    "preserve": "GARMENT_SELECTIVE_PRESERVATION_ADAPTER_UNAVAILABLE",
    "grainline": "GARMENT_GRAINLINE_NATIVE_ROUTE_UNAVAILABLE",
    "materials": "GARMENT_MATERIAL_SOURCE_COLORWAY_READBACK_ROUTE_UNAVAILABLE",
    "notches": "GARMENT_NOTCH_NATIVE_ROUTE_UNAVAILABLE",
    "internal_details": "GARMENT_INTERNAL_KIND_NATIVE_ROUTE_UNAVAILABLE",
    "internal_folds": "GARMENT_INTERNAL_FOLD_NATIVE_ROUTE_UNAVAILABLE",
    "rest_capture": "GARMENT_REST_CORRESPONDENCE_ADAPTER_UNAVAILABLE",
    "arrange": "GARMENT_REALIZED_3D_PLACEMENT_READBACK_UNAVAILABLE",
    "seam_folds": "GARMENT_SEAM_FOLD_NATIVE_ROUTE_UNAVAILABLE",
    "atomic_import": "GARMENT_ATOMIC_IMPORT_RESTORATION_ROUTE_UNAVAILABLE",
    "rebind_material_restore": "GARMENT_IMPORT_DETAIL_RESTORATION_ROUTE_UNAVAILABLE",
    "simulation": "GARMENT_ADAPTIVE_SIMULATION_NATIVE_ROUTE_UNAVAILABLE",
    "simulation_quality": "GARMENT_TRUSTED_SIMULATION_QUALITY_ROUTE_UNAVAILABLE",
    "retopology": "GARMENT_RETOPOLOGY_NATIVE_ROUTE_UNAVAILABLE",
    "final_quality": "GARMENT_TRUSTED_FINAL_QUALITY_ROUTE_UNAVAILABLE",
    "export": "GARMENT_VERIFIED_DELIVERY_ROUTE_UNAVAILABLE",
    "consumer_verify": "GARMENT_CONSUMER_READBACK_ROUTE_UNAVAILABLE",
}


def lower_garment_plan(
    plan,
    *,
    capabilities,
    avatar_observation,
    native_unit,
    capability_ids,
    binding_contract,
    sewing_contract=None,
    grainline_contract=None,
    material_observation=None,
    arrangement_contract=None,
    arrangement_observation=None,
    phase_factory=None,
    phase_observation=None,
    output_root=None,
) -> GarmentAuthoringPlan:
    """Lower a complete GarmentPlan, retaining all unsupported requested phases.

    Qualified recipe operations are useful source implementation, but cannot make
    a full garment ready while preservation/material/rest/quality/delivery routes
    are missing. The factory must check ``ready`` before submitting any operation.
    """
    from .garment import GarmentPlan

    if not isinstance(plan, GarmentPlan):
        raise ValueError("COMPILED_GARMENT_PLAN_REQUIRED")
    if (
        digest(capabilities) != plan.capability_sha256
        or digest(avatar_observation) != plan.avatar_sha256
    ):
        raise ValueError("GARMENT_LOWERING_OBSERVATION_CHANGED")
    blockers = list(plan.unsupported_features)
    from ..garment_materials import material_diagnostics

    blockers.extend(material_diagnostics(plan.spec, material_observation))
    if plan.recipe is None:
        ordinary = {
            "reference_protocol": "prior_stage_json_v1",
            "stage_ids": [],
            "operations": [],
            "stage_phases": [],
            "semantic_stages": {},
        }
        blockers.append(
            {
                "feature": "authoring.patterns",
                "target": plan.spec.garment_id,
                "reason_code": "GARMENT_COMPILED_RECIPE_UNAVAILABLE",
            }
        )
    else:
        lowered = compile_recipe_authoring(
            plan.recipe,
            native_unit=native_unit,
            capability_ids=capability_ids,
            binding_contract=binding_contract,
            capabilities=capabilities,
            sewing_contract=sewing_contract,
            native_call_budget=plan.spec.budget.native_calls,
            grainlines={
                panel.id: [panel.grainline.x, panel.grainline.y] for panel in plan.spec.panels
            },
            grainline_contract=grainline_contract,
            placements={
                row.panel_id: {
                    "avatar_ref": plan.spec.avatar_ref,
                    "avatar_landmark": row.avatar_landmark,
                    "offset_mm": list(row.offset_mm),
                    "rotation_degrees": list(row.rotation_degrees),
                    "layer": row.layer,
                }
                for row in plan.spec.arrangement
            },
            arrangement_contract=arrangement_contract,
            arrangement_observation=arrangement_observation,
        )
        ordinary = lowered.plan
        blockers.extend(lowered.unsupported_features)
    ordinary.update(
        garment_plan_sha256=plan.plan_sha256,
        garment_id=plan.spec.garment_id,
        requested_phases=list(plan.phases),
    )
    handled = set()
    for row in plan.spec.arrangement:
        if row.strengthen:
            blockers.append(
                {
                    "feature": "authoring.arrange",
                    "target": row.panel_id,
                    "reason_code": "GARMENT_STRENGTHEN_STATE_READBACK_UNAVAILABLE",
                }
            )
    if all(
        "grainline" in ordinary["semantic_stages"].get(panel.id, {}) for panel in plan.spec.panels
    ):
        handled.add("grainline")
    if phase_factory is not None:
        from ..ordinary_garment_phases import OrdinaryGarmentPhaseFactory

        if type(phase_factory) is not OrdinaryGarmentPhaseFactory or output_root is None:
            raise ValueError("GARMENT_ORDINARY_PHASE_FACTORY_UNAVAILABLE")
        ordinary, phase_handled, phase_blockers = phase_factory.append(
            plan, ordinary, phase_observation or {}, output_root=output_root
        )
        handled.update(phase_handled)
        blockers.extend(phase_blockers)
    for phase in plan.phases:
        if phase in {"create", "bind", "sew"} or phase in handled:
            continue
        blockers.append(
            {
                "feature": "authoring." + phase,
                "target": plan.spec.garment_id,
                "reason_code": _PHASE_BLOCKERS.get(phase, "GARMENT_PHASE_LOWERING_UNAVAILABLE"),
            }
        )
    unique = []
    for blocker in blockers:
        if blocker not in unique:
            unique.append(blocker)
    return _result(ordinary, unique)
