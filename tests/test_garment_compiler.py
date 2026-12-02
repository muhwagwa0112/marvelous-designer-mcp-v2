"""Compiler admission and extracted primitive replay boundaries (synthetic native fixture)."""

from copy import deepcopy
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from test_v3_geometry import RecordingSession, runner

from marvd_mcp.workflows.garment import compile_garment_spec, run_garment_plan
from marvd_mcp.workflows.recipes import StageExecutionContext


def specimen():
    points = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
    edges = [
        {
            "id": f"e{i}",
            "kind": "line",
            "start": dict(zip(("x", "y"), start, strict=False)),
            "end": dict(zip(("x", "y"), points[(i + 1) % 4], strict=False)),
        }
        for i, start in enumerate(points)
    ]
    return {
        "spec_version": 1,
        "garment_id": "sample",
        "avatar_ref": "avatar",
        "coordinate_system": "mm_x_right_y_up",
        "measurement_bindings": [],
        "panels": [
            {
                "id": "front",
                "name": "Front",
                "outline": {"segments": edges, "closed": True},
                "grainline": {"x": 0.0, "y": 1.0},
            }
        ],
        "seams": [],
        "intended_openings": [],
        "materials": [],
        "arrangement": [
            {
                "panel_id": "front",
                "avatar_landmark": "chest",
                "offset_mm": [0.0, 0.0, 0.0],
                "rotation_degrees": [0.0, 0.0, 0.0],
                "layer": 0,
                "strengthen": False,
                "release_strengthen_before_final": True,
            }
        ],
        "folds": [],
        "quality_profile": {
            "id": "static",
            "metrics": {
                "thin_surface_collision": {
                    "unit": "boolean",
                    "max": 0.0,
                    "required": True,
                    "minimum_coverage": 1.0,
                }
            },
        },
        "output_profile": {
            "id": "editable",
            "editable_project": True,
            "formats": [],
            "consumer_id": None,
            "require_consumer": False,
            "retopology": False,
            "skinned": False,
        },
        "repair_parameters": [],
        "budget": {"seconds": 60.0, "native_calls": 20, "repairs": 0},
        "template_assumptions": [],
    }


def observations():
    features = (
        "authoring.patterns",
        "authoring.bind",
        "authoring.preserve",
        "authoring.grainline",
        "authoring.arrange",
        "authoring.simulation",
        "export.zprj",
        "quality.metric.thin_surface_collision",
    )
    capabilities = {
        feature: {
            "available": True,
            "contract_checked": True,
            "effect_verified": True,
            "evidence_id": "synthetic",
        }
        for feature in features
    }
    avatar = {
        "avatar_ref": "avatar",
        "landmarks_mm": {"chest": [0.0, 0.0, 0.0]},
        "measurements": {},
    }
    return capabilities, avatar


def test_requested_mesh_quality_and_sample_thresholds_are_real_spec_contracts():
    from marvd_mcp.garment_specs import GarmentSpecV1
    from marvd_mcp.output_quality import CORE_METRICS, METRIC_UNITS

    spec = specimen()
    spec["output_profile"]["formats"] = ["obj"]
    capabilities, avatar = observations()
    capabilities["export.obj"] = deepcopy(capabilities["export.zprj"])
    plan = compile_garment_spec(spec, capabilities, avatar)
    assert any(
        row["reason_code"] == "GARMENT_FINAL_MESH_QUALITY_PROFILE_REQUIRED"
        for row in plan.unsupported_features
    )
    metrics = {
        name: {"unit": METRIC_UNITS[name], "max": 1.0, "required": True} for name in CORE_METRICS
    }
    spec["output_profile"]["mesh_quality"] = {
        "id": "requested-final",
        "metrics": metrics,
        "material_slots": ["cloth"],
        "texture_requirements": [
            {
                "slot": "cloth",
                "channel": "albedo",
                "color_space": "sRGB",
                "tangent_convention": None,
            }
        ],
    }
    for name in CORE_METRICS:
        capabilities["quality.output." + name] = deepcopy(capabilities["export.obj"])
    plan = compile_garment_spec(spec, capabilities, avatar)
    assert plan.ready
    runtime_profile = plan.spec.output_profile.mesh_quality.to_runtime_profile()
    assert runtime_profile.metrics == metrics and runtime_profile.material_slots == ("cloth",)
    assert runtime_profile.texture_requirements[0]["tangent_convention"] is None
    spec["output_profile"]["mesh_quality"]["metrics"]["face_count"]["max"] = 2.0
    assert compile_garment_spec(spec, capabilities, avatar).plan_sha256 != plan.plan_sha256
    spec["quality_profile"]["metrics"] = {
        "warp_strain_exceedance_area_pct": {
            "unit": "%",
            "max": 1.0,
            "sample_min": -0.1,
            "sample_max": 0.1,
            "required": True,
            "minimum_coverage": 1.0,
            "region": "collar",
        }
    }
    parsed = GarmentSpecV1.model_validate(spec)
    assert parsed.quality_profile.metrics["warp_strain_exceedance_area_pct"].sample_max == 0.1
    spec["quality_profile"]["metrics"]["warp_strain_exceedance_area_pct"]["sample_min"] = 0.2
    with pytest.raises(ValidationError, match="QUALITY_SAMPLE_THRESHOLD_INTERVAL_INVALID"):
        GarmentSpecV1.model_validate(spec)


def test_compile_is_deterministic_and_solves_only_bound_dimension():
    spec = specimen()
    spec["measurement_bindings"] = [
        {
            "measurement_id": "chest",
            "panel_id": "front",
            "dimension": "width",
            "ratio": 0.5,
            "ease_mm": 0.0,
            "tolerance_mm": 0.1,
            "scale_min": 0.5,
            "scale_max": 3.0,
        }
    ]
    capabilities, avatar = observations()
    avatar["measurements"]["chest"] = {
        "value": 40.0,
        "unit": "mm",
        "coverage": 1.0,
        "availability": "observed",
        "source_receipts": ["synthetic"],
        "avatar_ref": "avatar",
    }
    plan = compile_garment_spec(spec, capabilities, avatar)
    repeated = compile_garment_spec(
        deepcopy(spec), dict(reversed(list(capabilities.items()))), avatar
    )
    assert plan.ready and plan.plan_sha256 == repeated.plan_sha256
    assert plan.measurement_residuals[0]["residual_mm"] == 0
    edge = plan.recipe.patterns[0].outline.segments[1]
    assert (edge.start.x, edge.end.y) == (20.0, 10.0)
    assert plan.phases[:4] == ("preserve", "create", "bind", "grainline")


@pytest.mark.parametrize("change", ["unknown", "nonfinite", "reference"])
def test_invalid_fields_coordinates_and_refs_rejected(change):
    spec = specimen()
    if change == "unknown":
        spec["native_index"] = 3
    elif change == "nonfinite":
        spec["panels"][0]["grainline"]["x"] = float("nan")
    else:
        spec["arrangement"][0]["panel_id"] = "missing"
    with pytest.raises(ValidationError):
        compile_garment_spec(spec, *observations())


def test_unavailable_metric_and_phase_adapter_block_before_context_or_mutation():
    capabilities, avatar = observations()
    del capabilities["quality.metric.thin_surface_collision"]
    plan = compile_garment_spec(specimen(), capabilities, avatar)
    assert not plan.ready
    assert run_garment_plan(object(), plan)["effect_state"] == "none"
    capabilities, avatar = observations()
    plan = compile_garment_spec(specimen(), capabilities, avatar)
    session = RecordingSession()
    job = SimpleNamespace(
        recipe_runner=runner(session),
        capabilities=capabilities,
        avatar_observation=avatar,
        phase_handlers={},
        record_phase=lambda *args: None,
    )
    result = run_garment_plan(job, plan)
    assert result["status"] == "precondition_failed" and session.calls == []
    assert "GARMENT_PHASE_ADAPTER_REQUIRED:grainline" in result["blockers"]


def test_extracted_create_uses_parent_journal_without_recreating_confirmed_pattern():
    plan = compile_garment_spec(specimen(), *observations())
    session = RecordingSession()
    recipe_runner = runner(session)
    cache = {}

    def stage_call(key, operation, **options):
        if key not in cache:
            cache[key] = session.call(operation, **options)
        return cache[key]

    with session.writer() as lease:
        _, identity, _ = recipe_runner._snapshot()
        context = StageExecutionContext(
            session,
            SimpleNamespace(call=stage_call),
            lease,
            session.checkpoint({}),
            recipe_runner.compile(plan.recipe),
            {"effect_state": "none", "operations": [], "mutations": 0, "created": [], "seams": []},
            identity,
        )
        recipe_runner.create_patterns(context)
        recipe_runner.bind_patterns(context)
        recipe_runner.create_patterns(context)
    assert len(session.patterns) == 1
    assert [call["function"] for call in session.calls] == [
        "CreatePatternWithPoints",
        "SetPatternPieceName",
    ]


def test_atomic_import_requires_detail_restore_and_reorders_rest_after_import():
    capabilities, avatar = observations()
    contract = {
        "available": True,
        "contract_checked": True,
        "effect_verified": True,
        "evidence_id": "synthetic",
    }
    capabilities.update(
        {
            "authoring.atomic_seam_fold_import": {**contract, "selected": True},
            "authoring.rebind_material_restore": contract,
            "authoring.rest_capture": contract,
        }
    )
    blocked = compile_garment_spec(specimen(), capabilities, avatar)
    assert any(
        row["reason_code"] == "IMPORT_DETAIL_PRESERVATION_UNAVAILABLE"
        for row in blocked.unsupported_features
    )
    capabilities["authoring.rebind_material_restore"] = {**contract, "preserves": ["grainline"]}
    plan = compile_garment_spec(specimen(), capabilities, avatar)
    assert plan.ready
    assert plan.phases.index("create") < plan.phases.index("atomic_import")
    assert (
        plan.phases.index("atomic_import")
        < plan.phases.index("rest_capture")
        < plan.phases.index("arrange")
    )


def test_runner_refuses_unaccounted_parent_calls_before_pattern_creation():
    capabilities, avatar = observations()
    plan = compile_garment_spec(specimen(), capabilities, avatar)
    session = RecordingSession()
    recipe_runner = runner(session)
    observed_phases = []

    def phase_handler(job, compiled, context):
        assert session.in_writer and context.writer_lease == "test-owner"
        return {
            "status": "ok",
            "postcondition_state": "passed",
            "effect_state": "none",
            "quality_state": "unknown",
        }

    with session.writer() as lease:
        _, identity, _ = recipe_runner._snapshot()
        context = StageExecutionContext(
            session,
            SimpleNamespace(
                call=lambda key, operation, **options: session.call(operation, **options)
            ),
            lease,
            session.checkpoint({}),
            recipe_runner.compile(plan.recipe),
            {"effect_state": "none", "operations": [], "mutations": 0, "created": [], "seams": []},
            identity,
        )
        job = SimpleNamespace(
            recipe_runner=recipe_runner,
            capabilities=capabilities,
            avatar_observation=avatar,
            stage_context=context,
            phase_handlers={
                phase: phase_handler
                for phase in plan.phases
                if phase not in {"create", "bind", "sew"}
            },
            record_phase=lambda phase, receipt, plan: observed_phases.append(phase),
        )
        result = run_garment_plan(job, plan)
        # A refusal to enter the next phase cannot erase an earlier confirmed
        # change in this same parent journal, including an epoch conflict.
        context.record["effect_state"] = "partial"
        resumed = run_garment_plan(job, plan)
        job.capabilities = {}
        stale = run_garment_plan(job, plan)
    assert result["status"] == "precondition_failed" and result["effect_state"] == "none"
    assert "GARMENT_PARENT_SESSION_NATIVE_CALL_ACCOUNTING_UNAVAILABLE" in result["blockers"]
    assert observed_phases == [] and session.calls == [] and session.patterns == []
    assert resumed["effect_state"] == stale["effect_state"] == "partial"
    assert stale["reason_code"] == "GARMENT_CAPABILITY_EPOCH_CHANGED"


def test_budgeted_phase_refusal_preserves_parent_effect_without_entering_next_stage(
    tmp_path, monkeypatch
):
    """Orchestration unit context, real authenticated counter; no native changes."""
    import uuid

    from test_native_job_budget import make_native_budget_session

    fixture = make_native_budget_session(tmp_path, monkeypatch)
    session = fixture.session
    capabilities, avatar = observations()
    plan = compile_garment_spec(specimen(), capabilities, avatar)
    recipe_runner = runner(session)
    records = []

    def forbidden_stage(*args, **kwargs):
        raise AssertionError("The next native stage must not be entered")

    # This case targets result aggregation, not checkpoint/lease qualification.
    context = StageExecutionContext(
        session,
        SimpleNamespace(call=forbidden_stage),
        object(),
        {"valid": True},
        recipe_runner.compile(plan.recipe),
        {"effect_state": "partial"},
        ("unit", "unit"),
    )
    observed_effect = {"value": "none"}

    def refuse(*args):
        return {
            "status": "precondition_failed",
            "effect_state": observed_effect["value"],
            "postcondition_state": "not_checked",
            "reason_code": "PRESERVATION_SOURCE_UNAVAILABLE",
        }

    parent = str(uuid.uuid4())
    job = SimpleNamespace(
        recipe_runner=recipe_runner,
        capabilities=capabilities,
        avatar_observation=avatar,
        stage_context=context,
        parent_job_id=parent,
        phase_handlers={
            phase: refuse for phase in plan.phases if phase not in {"create", "bind", "sew"}
        },
        record_phase=lambda phase, receipt, plan: records.append((phase, receipt)),
    )
    with (
        fixture.bridge.job({'job_id': parent}),
        session.native_job_budget(parent, plan.spec.budget.native_calls) as budget,
    ):
        result = run_garment_plan(job, plan)
        assert budget.used == 0
        assert context.record["effect_state"] == "partial"
        observed_effect["value"] = "unknown"
        uncertain = run_garment_plan(job, plan)
        assert budget.used == 0
        context.cancel = lambda: True
        context.record["effect_state"] = "partial"
        cancelled = run_garment_plan(job, plan)
        context.record["effect_state"] = "unknown"
        uncertain_cancel = run_garment_plan(job, plan)
        assert budget.used == 0
    assert result["status"] == "precondition_failed" and result["effect_state"] == "partial"
    assert uncertain["status"] == "unknown_outcome" and uncertain["effect_state"] == "unknown"
    assert cancelled["status"] == "cancelled" and cancelled["effect_state"] == "partial"
    assert (
        uncertain_cancel["status"] == "unknown_outcome"
        and uncertain_cancel["effect_state"] == "unknown"
    )
    assert context.record["effect_state"] == "unknown"
    assert [phase for phase, _ in records] == ["preserve", "preserve"] and fixture.calls == []


def test_completed_phase_readbacks_settle_partial_prefix_as_applied(tmp_path, monkeypatch):
    """Result aggregation only; retained receipts here are synthetic unit inputs."""
    import uuid

    from test_native_job_budget import make_native_budget_session

    fixture = make_native_budget_session(tmp_path, monkeypatch)
    capabilities, avatar = observations()
    plan = compile_garment_spec(specimen(), capabilities, avatar)
    recipe_runner = runner(fixture.session)
    context = StageExecutionContext(
        fixture.session,
        SimpleNamespace(call=lambda *a, **k: None),
        object(),
        {"valid": True},
        recipe_runner.compile(plan.recipe),
        {"effect_state": "partial"},
        ("unit", "unit"),
    )
    receipts = {
        phase: {
            "status": "ok",
            "postcondition_state": "passed",
            "effect_state": "none",
            "quality_state": "pass",
            "delivery_state": "verified",
        }
        for phase in plan.phases
    }
    entered = []

    def forbidden(*args):
        raise AssertionError("A confirmed prefix must not enter native again")

    parent = str(uuid.uuid4())
    job = SimpleNamespace(
        recipe_runner=recipe_runner,
        capabilities=capabilities,
        avatar_observation=avatar,
        stage_context=context,
        parent_job_id=parent,
        phase_handlers={phase: forbidden for phase in plan.phases},
        completed_phases=receipts,
        validate_completed_phase=lambda phase, receipt, plan: receipt,
        record_phase=lambda phase, receipt, plan: entered.append(phase),
    )
    with (
        fixture.bridge.job({'job_id': parent}),
        fixture.session.native_job_budget(parent, plan.spec.budget.native_calls) as budget,
    ):
        result = run_garment_plan(job, plan)
        assert budget.used == 0
    assert result["status"] == "completed" and result["effect_state"] == "applied"
    assert context.record["effect_state"] == "applied" and entered == list(plan.phases)
    assert fixture.calls == []


def test_recipe_cancel_before_primary_publication_preserves_prior_effect_and_topology(
    tmp_path, monkeypatch
):
    """Real signed hidden read; the retained prior prefix is a unit input."""
    import uuid

    from test_native_job_budget import make_native_budget_session

    from marvd_mcp.native_garment_stages import NativeGarmentStages, NativeGarmentStageStopped

    fixture = make_native_budget_session(tmp_path, monkeypatch)
    session = fixture.session
    recipe_runner = runner(session)
    parent, record = (
        str(uuid.uuid4()),
        {"effect_state": "partial", "operations": [], "mutations": 1},
    )
    hidden = [True]

    def preflight(timeout):
        if hidden[0]:
            hidden[0] = False
            session.read("scene_info")
        return {"state": "ready"}

    monkeypatch.setattr(session, "_require_background_pump", preflight)
    # Cancellation arrives after the genuine hidden read, before the primary
    # getter is published. It may not erase an earlier confirmed parent prefix.
    with (
        fixture.bridge.job({'job_id': parent}),
        session.native_job_budget(parent, 20) as budget,
    ):
        stages = NativeGarmentStages(
            session,
            job_id=parent,
            plan_sha256="f" * 64,
            record=record,
            cancel=lambda: bool(fixture.calls),
        )
        context = StageExecutionContext(
            session, stages, object(), {"valid": True}, (), record, ("unit", "unit")
        )
        epoch = session.topology_epoch
        with pytest.raises(NativeGarmentStageStopped, match="CANCELLED_AT_BOUNDARY") as stopped:
            fixture.invoke(
                lambda: recipe_runner._call(
                    fixture.operation,
                    record,
                    topology=True,
                    timeout=1,
                    context=context,
                    key=("create", "front"),
                )
            )
        assert stopped.value.native_outcome_known_none is True
        assert budget.state == "ready" and budget.used == len(fixture.calls) > 0
        assert fixture.calls.count("patterns") == 1  # Hidden scene snapshot only.
        assert record["effect_state"] == "partial" and record["mutations"] == 1
        assert session.topology_epoch == epoch and record["operations"] == []
        entered = len(fixture.calls)
        with pytest.raises(NativeGarmentStageStopped, match="SETTLED_FAILURE"):
            fixture.invoke(lambda: stages.call(("create", "front"), fixture.operation, timeout=1))
        assert len(fixture.calls) == entered
