"""installed candidate stages, ending at a sealed editable candidate.

The finalizer owns derived topology, skinning, all requested deliverables and
consumer imports. Candidate success never means production delivery success.
"""

from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import asdict
from pathlib import Path

from marvd_mcp.qualified_phase_program import execute_program, require
from marvd_mcp.scene.snapshots import ObservedSnapshot
from marvd_mcp.shared.codec import digest

_PHASE_FEATURE = {
    "materials": "materials",
    "notches": "notches",
    "internal_details": "patterns",
    "internal_folds": "folds",
    "seam_folds": "folds",
    "atomic_import": "seams",
    "rebind_material_restore": "materials",
}


def _rows(phase, spec):
    value = spec.model_dump(mode="json")
    if phase == "materials":
        return value["materials"]
    if phase == "notches":
        return [
            {"panel_id": panel["id"], **notch}
            for panel in value["panels"]
            for notch in panel["notches"]
        ]
    if phase == "internal_details":
        return [
            {"panel_id": panel["id"], **shape}
            for panel in value["panels"]
            for shape in panel["internal_shapes"]
            if shape["kind"] != "internal"
        ]
    if phase in {"internal_folds", "seam_folds"}:
        return [
            fold
            for fold in value["folds"]
            if fold["kind"] == ("internal" if phase == "internal_folds" else "seam")
        ]
    if phase in {"atomic_import", "rebind_material_restore"}:
        return [value]
    raise ValueError("GENERATED_PHASE_UNKNOWN:" + phase)


def _program_phase(parent, plan, context, phase, bundle):
    from marvd_mcp.generated_observation_provider import feature_requirements

    feature = _PHASE_FEATURE[phase]
    outputs = []
    for ordinal, row in enumerate(_rows(phase, plan.spec)):
        from marvd_mcp.artifacts.paths import checked_path

        kind = row.get("kind", phase)
        identifier = bundle.FEATURE_PROGRAM_IDS[phase].get(kind)
        require(identifier, "GENERATED_FEATURE_PROGRAM_NOT_INSTALLED:" + phase + ":" + kind)
        root = Path(plan.spec.execution_scope.output_root).resolve()
        artifact_paths = {
            name: str(
                checked_path(
                    root
                    / (
                        "feature-"
                        + digest(
                            {
                                "plan": plan.plan_sha256,
                                "phase": phase,
                                "ordinal": ordinal,
                                "kind": name,
                            }
                        )
                        + ".json"
                    ),
                    tuple(Path(path).resolve() for path in context.session.bridge.output_roots),
                    must_exist=False,
                )
            )
            for name in ("before", "after", "source")
        }
        inputs = {
            "row": deepcopy(row),
            "native_indices": deepcopy(context.indices),
            "native_refs": {name: binding.ref for name, binding in context.bindings.items()},
            "compiled_patterns": [asdict(pattern) for pattern in context.compiled_recipe],
            "output_root": plan.spec.execution_scope.output_root,
            "artifact_paths": artifact_paths,
            "plan_sha256": plan.plan_sha256,
        }
        outputs.append(
            execute_program(
                parent,
                plan,
                context,
                installed_bundle=bundle,
                program_id=identifier,
                inputs=inputs,
                ordinal=f"{phase}:{ordinal}",
            )
        )
        imports = context.record.get("generated_feature_imports", [])
        if imports and imports[-1]["rebind_state"] == "required":
            from marvd_mcp.generated_feature_import import rebind_after_import
            from marvd_mcp.installed_measurement_provider import build_measurement_factory

            projection = outputs[-1]["observed_projection"]
            require(
                type(projection) is dict and type(projection.get("native_indices")) is dict,
                "GENERATED_IMPORT_ACTUAL_INDEX_READBACK_REQUIRED",
            )
            rebind_after_import(parent, plan, context, projection["native_indices"])
            parent.garment_observer = build_measurement_factory(context.session.bridge, bundle)(
                context, plan
            )
            after_bind(parent, plan, context)
    state = context.record.setdefault("generated_feature_receipts", {})
    prior = state.get(feature, {})
    previous = prior.get("observed_projection", [])
    projections = deepcopy(previous) if type(previous) is list else [deepcopy(previous)]
    projections.extend(output["observed_projection"] for output in outputs)
    requests = list(prior.get("source_request_ids", []))
    requests.extend(request for output in outputs for request in output["source_request_ids"])
    requirements = feature_requirements(plan)[feature]
    state[feature] = {
        "requirements_sha256": digest(requirements),
        "source_request_ids": requests,
        "observed_projection": projections,
        "state": "verified" if requirements else "not_requested",
    }
    if phase == "atomic_import":
        requirement_map = feature_requirements(plan)
        covered = outputs[-1]["observed_projection"].get("features", {})
        for name in ("seams", "notches", "folds"):
            if requirement_map[name]:
                require(
                    name in covered and covered[name],
                    "ATOMIC_REQUESTED_FEATURE_READBACK_MISSING:" + name,
                )
                state[name] = {
                    "requirements_sha256": digest(requirement_map[name]),
                    "source_request_ids": requests,
                    "observed_projection": deepcopy(covered[name]),
                    "state": "verified",
                }
    return {
        "status": "ok",
        "postcondition_state": "passed",
        "effect_state": "applied",
        "feature": feature,
        "program_results": outputs,
    }


def after_bind(parent, plan, context):
    from marvd_mcp.installed_measurement_provider import bind_measurement_after_targets

    bind_measurement_after_targets(parent.garment_observer, context, plan)
    # Compiled requested geometry and actual binding observations remain separate.
    context.record["generated_native_bindings"] = {
        "indices": deepcopy(context.indices),
        "observation_request_ids": [
            binding.observation_id for binding in context.bindings.values()
        ],
        "bindings": {name: asdict(binding) for name, binding in context.bindings.items()},
    }


def candidate_quality(parent, plan, context):
    from marvd_mcp.simulation_completion import generated_simulation_quality

    result = generated_simulation_quality(parent, plan, context)
    result.update(
        claim_scope="candidate_physical_quality_and_convergence",
        output_profile_sha256=digest(plan.spec.output_profile.model_dump(mode="json")),
        final_deliverables_verified=False,
    )
    return result


class _BorrowedCandidateSession:
    """Borrow the actual parent lease; never create a fake writer or nested job."""

    def __init__(self, context, plan):
        context.require(context.session)
        self.context, self.plan, self.original = context, plan, context.session
        self.submitted = False

    def __getattr__(self, name):
        return getattr(self.original, name)

    @contextmanager
    def writer(self):
        self.context.require(self.original)
        yield self.context.writer_lease
        self.context.require(self.original)

    def inspect(self):
        observed = self.original.inspect()
        require(
            type(observed) is ObservedSnapshot and observed.source is self.original,
            "GENERATED_CANDIDATE_CURRENT_CATALOGUE_REQUIRED",
        )
        return ObservedSnapshot(deepcopy(observed.value), self)

    def call(self, operation, **options):
        self.context.require(self.original)
        require(not self.submitted, "GENERATED_CANDIDATE_EXPORT_OBSERVE_ONLY")
        self.submitted = True
        return self.context.stages.call(
            (self.plan.plan_id, "candidate_project"), operation, **options
        )


def candidate_seal(parent, plan, context):
    from marvd_mcp.artifacts.paths import checked_path
    from marvd_mcp.generated_observation_provider import capture_generated_feature_baseline
    from marvd_mcp.installed_measurement_provider import prepare_measurement_observation
    from marvd_mcp.workflows.export import ExportRunner

    require(
        candidate_quality(parent, plan, context)["quality_state"] == "pass",
        "GENERATED_CANDIDATE_QUALITY_REQUIRED",
    )
    require(
        "generated_candidate_seal" not in context.record,
        "GENERATED_CANDIDATE_SEAL_STARTED_OBSERVE_ONLY",
    )
    prepare_measurement_observation(parent.garment_observer, context, plan)
    baseline = capture_generated_feature_baseline(
        context, plan, measurement=parent.garment_observer
    )
    context.record["generated_semantic_baseline"] = baseline
    context.record["generated_candidate_seal"] = {
        "state": "entering",
        "semantic_baseline_sha256": digest(baseline),
        "output_profile_sha256": digest(plan.spec.output_profile.model_dump(mode="json")),
    }
    parent.record_phase(
        "candidate_seal_intent", deepcopy(context.record["generated_candidate_seal"]), plan
    )
    root = checked_path(
        Path(plan.spec.execution_scope.output_root),
        tuple(Path(path).resolve() for path in context.session.bridge.output_roots),
    )
    runner = ExportRunner(_BorrowedCandidateSession(context, plan), output_root=root)
    exported = runner.run_bundle(
        filename="candidate.zprj",
        format="zprj",
        expected_files=("candidate.zprj",),
        required_level="dependency_closure",
        operation_factory=lambda path: {
            "kind": "api",
            "capability_id": "api.export_api.ExportZPrjW",
            "module": "export_api",
            "function": "ExportZPrjW",
            "workflow": None,
            "args": [str(path), False],
            "kwargs": {},
        },
        metadata={
            "garment_plan_sha256": plan.plan_sha256,
            "semantic_baseline_sha256": digest(baseline),
            "scope": "candidate_only",
            "output_profile_sha256": digest(plan.spec.output_profile.model_dump(mode="json")),
        },
        observed_preconditions=("fresh_output_approved",),
    )
    require(
        exported.get("complete") is True and exported.get("effect_state") != "unknown",
        "GENERATED_CANDIDATE_PROJECT_UNCONFIRMED",
    )
    # _rehash_exports is performed again by the existing authenticated child
    # verifier with ORIGINAL signed native artifacts, not a constructed receipt.
    state = context.record["generated_candidate_seal"]
    state.update(state="sealed", exports={"zprj": exported})
    return {
        "status": "ok",
        "postcondition_state": "passed",
        "effect_state": "applied",
        "candidate_state": "sealed",
        "delivery_state": "pending",
        "exports": {"zprj": exported},
        "semantic_baseline_sha256": digest(baseline),
        "production_ready": False,
        "editable_project_verified": False,
        "claim_scope": "sealed_candidate_artifact_only",
    }


def build_generated_phase_factory(installed_bundle):
    def factory(parent, plan, context):
        from marvd_mcp.generated_observation_provider import feature_requirements
        from marvd_mcp.installed_measurement_provider import prepare_measurement_observation
        from marvd_mcp.semantic_phase_handlers import arrange, grainline, release_strengthen
        from marvd_mcp.simulation_completion import generated_simulation_quality, simulate_generated

        require(
            plan.spec.execution_scope.mode == "generated_candidate",
            "GENERATED_PHASE_SCOPE_REQUIRED",
        )
        parent.after_bind = after_bind
        context.record.setdefault("generated_feature_receipts", {}).update(
            {
                feature: {
                    "requirements_sha256": digest(requirement),
                    "source_request_ids": [],
                    "observed_projection": [],
                    "state": "not_requested",
                }
                for feature, requirement in feature_requirements(plan).items()
                if not requirement
            }
        )

        def rest(parent, plan, context):
            prepare_measurement_observation(parent.garment_observer, context, plan)
            observer = parent.garment_observer.rest_observer()
            require(observer is not None, "GENERATED_UV_REST_SOURCE_REQUIRED")
            return observer.phase_handler(parent, plan, context)

        def simulation(parent, plan, context):
            release_strengthen(parent, plan, context, installed_bundle=installed_bundle)
            return simulate_generated(parent, plan, context, installed_bundle=installed_bundle)

        result = {
            "grainline": lambda p, s, c: grainline(p, s, c, installed_bundle=installed_bundle),
            "arrange": lambda p, s, c: arrange(p, s, c, installed_bundle=installed_bundle),
            "rest_capture": rest,
            "simulation": simulation,
            "simulation_quality": generated_simulation_quality,
            "candidate_quality": candidate_quality,
            "candidate_seal": candidate_seal,
        }
        for phase in _PHASE_FEATURE:
            result[phase] = lambda p, s, c, phase=phase: _program_phase(
                p, s, c, phase, installed_bundle
            )
        return result

    return factory
