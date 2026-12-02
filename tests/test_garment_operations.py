"""Direct immutable-lowering cases, with explicitly synthetic qualification data."""

from copy import deepcopy
from math import cos, pi, sin
from uuid import uuid4

from test_garment_compiler import observations, specimen

from marvd_mcp.adapters.pattern import InternalShape, PatternSpec
from marvd_mcp.adapters.sewing import LengthPolicy
from marvd_mcp.geometry.model import contour_from_points
from marvd_mcp.shared.authoring_refs import resolve_operation
from marvd_mcp.shared.codec import digest
from marvd_mcp.shared.seam_relations import EVIDENCE_ID
from marvd_mcp.workflows.garment import compile_garment_spec
from marvd_mcp.workflows.garment_operations import compile_recipe_authoring, lower_garment_plan
from marvd_mcp.workflows.recipes import EdgeTarget, Recipe, RecipeSeam


def qualification():
    ids = [
        "api.pattern_api.CreatePatternWithPoints",
        "api.pattern_api.SetPatternPieceName",
        "api.pattern_api.CreateInternalShapeWithPoints",
        "workflow.observe_pattern_binding",
        "workflow.create_semantic_pattern",
        "api.pattern_api.GetPatternCount",
        "api.pattern_api.GetPatternPieceName",
        "api.pattern_api.GetPatternInputInformation",
        "api.pattern_api.GetLineLength",
    ]
    capabilities = {
        name: {
            "available": True,
            "contract_checked": True,
            "effect_verified": True,
            "evidence_id": "synthetic-lowering-only",
        }
        for name in ids
    }
    binding = {
        "contract": "straight_outer_edges_v1",
        "available": True,
        "unit_binding": {
            "unit": "mm",
            "meters_per_native_unit": 0.001,
            "evidence_id": "synthetic-lowering-only",
            "executable_sha256": "a" * 64,
            "native_3d_basis_verified": False,
        },
    }
    return dict(
        native_unit="mm", capability_ids=ids, capabilities=capabilities, binding_contract=binding
    )


def recipe():
    outline = contour_from_points([(0, 0), (10, 0), (10, 10), (0, 10)], unit="mm", closed=True)
    return Recipe(
        "two", (PatternSpec("a", "Panel A", outline), PatternSpec("b", "Panel B", outline))
    )


def test_real_creation_name_and_outline_binding_use_confirmed_creation_indices():
    source = recipe()
    lowered = compile_recipe_authoring(source, **qualification())
    assert lowered.ready
    plan = lowered.plan
    assert plan["stage_phases"] == ["create", "create", "bind", "bind"]
    creation = plan["operations"][0]
    assert creation["workflow"] == "create_semantic_pattern"
    assert creation["kwargs"]["name"] == "Panel A"
    assert creation["kwargs"]["paths"][0]["edges"][0] == {
        "id": "edge:0",
        "start_mm": [0.0, 0.0],
        "end_mm": [10.0, 0.0],
    }
    assert "points" not in creation["kwargs"]
    assert not any(
        operation.get("function") in {"CreatePatternWithPoints", "SetPatternPieceName"}
        for operation in plan["operations"]
    )
    prefix = []
    for index, value in enumerate([{"pattern_index": 0}, {"pattern_index": 7}]):
        operation = resolve_operation(plan, index, prefix)
        assert operation["workflow"] == "create_semantic_pattern"
        prefix.append(
            {
                "stage_id": plan["stage_ids"][index],
                "operation_index": index,
                "result_state": "confirmed",
                "request_id": str(uuid4()),
                "result": value,
            }
        )
    binding = resolve_operation(plan, 2, prefix)
    assert binding["workflow"] == "observe_pattern_binding"
    assert binding["kwargs"]["pattern_index"] == 0
    assert binding["kwargs"]["paths"][0]["edges"][0]["start_mm"] == [0.0, 0.0]
    mutated = lowered.plan
    mutated["operations"].clear()
    assert len(lowered.plan["operations"]) == 4


def test_presence_and_return_contract_cannot_promote_effect_evidence():
    inputs = qualification()
    for row in inputs["capabilities"].values():
        row["effect_verified"] = False
    lowered = compile_recipe_authoring(recipe(), **inputs)
    assert not lowered.ready
    assert {row["reason_code"] for row in lowered.unsupported_features} == {
        "GARMENT_NATIVE_ROUTE_EFFECT_EVIDENCE_UNAVAILABLE"
    }
    inputs = qualification()
    inputs["capabilities"]["api.pattern_api.CreatePatternWithPoints"]["effect_verified"] = False
    lowered = compile_recipe_authoring(recipe(), **inputs)
    assert not lowered.ready
    assert any(
        row["feature"] == "api.pattern_api.CreatePatternWithPoints"
        for row in lowered.unsupported_features
    )
    inputs = qualification()
    inputs["capability_ids"].remove("workflow.create_semantic_pattern")
    lowered = compile_recipe_authoring(recipe(), **inputs)
    assert not lowered.ready and all(
        operation.get("function") != "CreatePatternWithPoints"
        for operation in lowered.plan["operations"]
    )


def test_unit_and_binding_evidence_are_mandatory():
    inputs = qualification()
    inputs["binding_contract"]["unit_binding"].pop("executable_sha256")
    lowered = compile_recipe_authoring(recipe(), **inputs)
    assert not lowered.ready and all(
        operation.get("workflow") != "observe_pattern_binding"
        for operation in lowered.plan["operations"]
    )
    inputs["native_unit"] = None
    lowered = compile_recipe_authoring(recipe(), **inputs)
    assert not lowered.ready and lowered.plan["operations"] == []


def test_internals_and_sewing_without_native_semantic_readback_block_whole_recipe():
    base = recipe()
    internal = InternalShape("fold", contour_from_points([(2, 2), (2, 8)], unit="mm", closed=False))
    first = PatternSpec("a", "Panel A", base.patterns[0].outline, (internal,))
    seam = RecipeSeam(
        "join",
        EdgeTarget("a", "edge:0"),
        EdgeTarget("b", "edge:0"),
        LengthPolicy("match", 0.01, "reject"),
    )
    source = Recipe("details", (first, base.patterns[1]), (seam,))
    lowered = compile_recipe_authoring(source, **qualification())
    assert not lowered.ready
    reasons = {row["reason_code"] for row in lowered.unsupported_features}
    assert {
        "GARMENT_INTERNAL_BINDING_ROUTE_UNAVAILABLE",
        "GARMENT_SEMANTIC_SEWING_ROUTE_UNAVAILABLE",
    } <= reasons
    assert any(
        operation.get("function") == "CreateInternalShapeWithPoints"
        for operation in lowered.plan["operations"]
    )
    assert not any(
        "Seamline" in (operation.get("function") or "") for operation in lowered.plan["operations"]
    )


def test_full_garment_never_submits_partial_supported_creation_as_complete():
    capabilities, avatar = observations()
    inputs = qualification()
    capabilities.update(inputs.pop("capabilities"))
    compiled = compile_garment_spec(specimen(), capabilities, avatar)
    lowered = lower_garment_plan(
        compiled, capabilities=capabilities, avatar_observation=avatar, **inputs
    )
    repeated = compiled.lower_authoring(
        capabilities=deepcopy(capabilities), avatar_observation=deepcopy(avatar), **inputs
    )
    assert compiled.ready and not lowered.ready
    assert digest(lowered.to_dict()) == digest(repeated.to_dict())
    reasons = {row["reason_code"] for row in lowered.unsupported_features}
    assert {
        "GARMENT_SELECTIVE_PRESERVATION_ADAPTER_UNAVAILABLE",
        "GARMENT_GRAINLINE_NATIVE_ROUTE_UNAVAILABLE",
        "GARMENT_REALIZED_3D_PLACEMENT_READBACK_UNAVAILABLE",
        "GARMENT_TRUSTED_FINAL_QUALITY_ROUTE_UNAVAILABLE",
        "GARMENT_VERIFIED_DELIVERY_ROUTE_UNAVAILABLE",
    } <= reasons
    assert lowered.plan["operations"][0]["workflow"] == "create_semantic_pattern"


def test_requested_duplicate_names_fail_preflight_before_partial_creation():
    source = recipe()
    duplicate = PatternSpec("b", "Panel A", source.patterns[1].outline)
    lowered = compile_recipe_authoring(
        Recipe("duplicate", (source.patterns[0], duplicate)), **qualification()
    )
    assert not lowered.ready
    assert any(
        row["reason_code"] == "GARMENT_TARGET_NAME_DUPLICATE"
        for row in lowered.unsupported_features
    )


def test_semantic_sewing_uses_observed_binding_refs_and_all_native_route_evidence():
    base = recipe()
    seam = RecipeSeam(
        "join",
        EdgeTarget("a", "edge:0"),
        EdgeTarget("b", "edge:0", reverse=True),
        LengthPolicy("match", 0.01, "reject"),
    )
    source = Recipe("joined", base.patterns, (seam,))
    inputs = qualification()
    for capability in (
        "workflow.semantic_sew",
        "api.pattern_api.ExportPatternJSON",
        "api.pattern_api.GetSeamlinePairGroupCount",
        "api.pattern_api.AddSeamlinePairGroup",
    ):
        inputs["capability_ids"].append(capability)
        inputs["capabilities"][capability] = {
            "available": True,
            "contract_checked": True,
            "effect_verified": True,
            "evidence_id": "synthetic-lowering-only",
        }
    inputs["sewing_contract"] = {
        "contract": "straight_outer_sewing_v1",
        "available": True,
        "partial_available": False,
        "evidence_id": EVIDENCE_ID,
    }
    lowered = compile_recipe_authoring(source, **inputs)
    assert lowered.ready
    prefix = [
        {
            "stage_id": stage_id,
            "operation_index": index,
            "result_state": "confirmed",
            "request_id": str(uuid4()),
            "result": value,
        }
        for index, (stage_id, value) in enumerate(
            zip(
                lowered.plan["stage_ids"],
                [
                    {"pattern_index": 0},
                    {"pattern_index": 7},
                    {"binding": {"panel_id": "a"}},
                    {"binding": {"panel_id": "b"}},
                ],
                strict=False,
            )
        )
    ]
    operation = resolve_operation(lowered.plan, 4, prefix)
    assert operation["workflow"] == "semantic_sew"
    assert operation["kwargs"]["bindings"] == [{"panel_id": "a"}, {"panel_id": "b"}]
    assert operation["kwargs"]["seam"]["second"]["reverse"] is True
    assert not any(
        operation.get("function") == "AddSeamlinePairGroup"
        for operation in lowered.plan["operations"]
    )
    inputs["capabilities"]["api.pattern_api.ExportPatternJSON"]["effect_verified"] = False
    rejected = compile_recipe_authoring(source, **inputs)
    assert not rejected.ready and any(
        row["feature"] == "api.pattern_api.ExportPatternJSON"
        for row in rejected.unsupported_features
    )
    partial = RecipeSeam(
        "partial",
        EdgeTarget("a", "edge:0", normalized_arc_interval=(0.2, 0.8)),
        seam.second,
        seam.policy,
    )
    rejected = compile_recipe_authoring(Recipe("partial", base.patterns, (partial,)), **inputs)
    assert not rejected.ready and any(
        row["reason_code"] == "GARMENT_PARTIAL_SEMANTIC_SEWING_ROUTE_UNAVAILABLE"
        for row in rejected.unsupported_features
    )


def test_known_native_inventory_limits_refuse_before_emitting_any_creation():
    base = recipe()
    too_many_panels = Recipe(
        "large",
        tuple(PatternSpec(f"p{i}", f"Panel {i}", base.patterns[0].outline) for i in range(65)),
    )
    too_many_seams = Recipe(
        "many-seams",
        base.patterns,
        tuple(
            RecipeSeam(
                f"s{i}",
                EdgeTarget("a", "edge:0"),
                EdgeTarget("b", "edge:0"),
                LengthPolicy("match", 0.01, "reuse_identical"),
            )
            for i in range(257)
        ),
    )
    outline = contour_from_points(
        [(1000 * cos(2 * pi * i / 513), 1000 * sin(2 * pi * i / 513)) for i in range(513)],
        unit="mm",
        closed=True,
    )
    too_many_edges = Recipe("dense", (PatternSpec("dense", "Dense", outline),))
    for source, reason in (
        (too_many_panels, "GARMENT_NATIVE_PATTERN_LIMIT_EXCEEDED"),
        (too_many_seams, "GARMENT_NATIVE_SEAM_LIMIT_EXCEEDED"),
        (too_many_edges, "GARMENT_NATIVE_EDGE_LIMIT_EXCEEDED"),
    ):
        lowered = compile_recipe_authoring(source, **qualification())
        assert not lowered.ready and lowered.plan["operations"] == []
        assert any(row["reason_code"] == reason for row in lowered.unsupported_features)
