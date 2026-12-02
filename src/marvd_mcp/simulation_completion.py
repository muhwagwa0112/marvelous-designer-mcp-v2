"""exact-build simulation controls and a finite generated trajectory.

No discovery, writer acquisition, permission grant or fallback solver is performed here.
The existing measurement source supplies actual serialized-artifact samples;
this trajectory never promotes them to live-repair authority.
"""

from __future__ import annotations

from copy import deepcopy

from marvd_mcp.shared import build_qualification as builds
from marvd_mcp.shared.codec import digest

CONTROL_SIGNATURES = (
    ("utility_api", "Simulate"),
    ("utility_api", "GetSimulationQuality"),
    ("utility_api", "SetSimulationQuality"),
)


def _require(condition, reason):
    if not condition:
        raise ValueError(reason)


def require_simulation_control(session, runtime_manifest):
    """Select the new static, measured build feature; MD presence is not proof.

    Required calibration fields are defined in PHASES_AND_CAPABILITIES.md and
    acquired by the calibration journey. There is no .149/.237 special case.
    Existing binding validators and mandatory native readback still execute.
    """
    signatures = builds.runtime_signatures(runtime_manifest, CONTROL_SIGNATURES)
    instance = session.instance.to_dict()
    record = builds.select_build_contract(
        "garment_simulation_control_v1",
        executable_sha256=instance["executable_identity"],
        md_build=runtime_manifest["md_build"],
        python_abi=runtime_manifest["python_abi"],
        signatures=signatures,
        source=builds.source_contract(),
    )
    calibration = record["calibration"]
    _require(
        not calibration.get("candidate_only")
        and not record["evidence_id"].startswith("candidate:")
        and calibration.get("execution_model") == "synchronous_bounded_cpu_chunks"
        and type(calibration.get("max_call_steps")) is int
        and calibration["max_call_steps"] > 0
        and type(calibration.get("quality_pairs")) is list
        and calibration["quality_pairs"]
        and calibration.get("validation_receipts"),
        "SIMULATION_CONTROL_BUILD_RECORD_INCOMPLETE",
    )
    for pair in calibration["quality_pairs"]:
        _require(
            type(pair) is list
            and len(pair) == 2
            and all(type(value) is int for value in pair)
            and pair[0] in (0, 1, 2)
            and pair[1] == 0,
            "SIMULATION_CONTROL_PAIR_UNSUPPORTED",
        )
    binding = session.bridge.bindings.get("api.utility_api.Simulate", {})
    _require(
        binding.get("return_rule") == "BooleanSuccess"
        and binding.get("postcondition_adapter") == "fixed_steps_completed"
        and type(binding.get("max_call_steps")) is int
        and 0 < binding["max_call_steps"] <= calibration["max_call_steps"],
        "SIMULATION_CONTROL_BINDING_NOT_MEASURED",
    )
    return record


def _configuration(bundle, plan, control):
    value = deepcopy(bundle.SIMULATION)
    fields = {"quality_pair", "chunk_steps", "max_steps", "convergence"}
    _require(
        type(value) is dict and set(value) == fields, "GENERATED_SIMULATION_CONFIGURATION_INVALID"
    )
    _require(
        value["quality_pair"] in control["calibration"]["quality_pairs"],
        "GENERATED_SIMULATION_PAIR_NOT_MEASURED",
    )
    chunk, maximum = value["chunk_steps"], value["max_steps"]
    _require(
        type(chunk) is int
        and type(maximum) is int
        and 0 < chunk <= maximum
        and maximum % chunk == 0
        and chunk <= control["calibration"]["max_call_steps"],
        "GENERATED_SIMULATION_FINITE_CHUNKS_REQUIRED",
    )
    from marvd_mcp.settling_observation import ConvergenceTracker

    tracker = ConvergenceTracker(value["convergence"])
    requested = plan.spec.quality_profile.model_dump(mode="json")
    names = set(value["convergence"]["metric_deltas"])
    _require(
        names <= set(requested["metrics"]) and not names & set(requested["not_applicable"]),
        "GENERATED_CONVERGENCE_REQUIRED_MEASUREMENT_MISSING",
    )
    return value, tracker, requested


def simulate_generated(parent, plan, context, *, installed_bundle):
    """One finite trajectory. Candidate changes occur in a new approved worker.

    Native request unknowns propagate unchanged. On an exhausted known trajectory
    the immediately following quality phase uses the last actual observation.
    It never reruns a started trajectory to reconstruct missing Python state.
    """
    from marvd_mcp.garment_repair import AdaptiveObservation
    from marvd_mcp.garment_simulation import OwnedSimulationSource
    from marvd_mcp.native_runtime import NativeJobBudget

    context.require(context.session)
    _require(
        plan.spec.execution_scope.mode == "generated_candidate",
        "GENERATED_TRAJECTORY_SCOPE_REQUIRED",
    )
    _require(
        not context.record.get("generated_simulation"),
        "GENERATED_SIMULATION_EXISTING_TRAJECTORY_OBSERVE_ONLY",
    )
    session = context.session
    control = require_simulation_control(session, session._runtime_snapshot)
    config, tracker, profile = _configuration(installed_bundle, plan, control)
    budget = NativeJobBudget.require_active(
        session, job_id=parent.parent_job_id, limit=plan.spec.budget.native_calls
    )
    source = OwnedSimulationSource(context, session._runtime_snapshot)
    measurement = parent.garment_observer
    observer = measurement.adaptive_observer(context, plan, simulation=source)
    state = context.record["generated_simulation"] = {
        "state": "entering",
        "configuration_sha256": digest(config),
        "quality_profile_sha256": digest(profile),
        "control_binding": control["binding"],
        "samples": [],
        "chunks": [],
        "converged": False,
    }
    # The installed caller's record_phase writes the same existing parent record.
    # Save intention before the first solver/configuration call.
    parent.record_phase(
        "simulation_intent",
        {"state": "entering", "configuration_sha256": state["configuration_sha256"]},
        plan,
    )

    def remaining():
        current = NativeJobBudget.require_active(
            session, job_id=parent.parent_job_id, limit=plan.spec.budget.native_calls
        )
        _require(
            current is budget
            and digest(plan.spec.quality_profile.model_dump(mode="json"))
            == state["quality_profile_sha256"],
            "GENERATED_SIMULATION_OWNER_CHANGED",
        )
        return current.remaining

    def acquire():
        remaining()
        from marvd_mcp.installed_measurement_provider import prepare_measurement_observation

        prepare_measurement_observation(measurement, context, plan)
        observed = observer.acquire(locked_profile=profile, require_live_authority=False)
        _require(
            type(observed) is AdaptiveObservation and observed.source is session,
            "GENERATED_SIMULATION_ACTUAL_OBSERVATION_REQUIRED",
        )
        parent._generated_last_observation = observed
        settled = tracker.append(observed.value)
        _require(
            settled.get("converged") is not None,
            "GENERATED_SIMULATION_CONVERGENCE_SOURCE_UNAVAILABLE:"
            + str(settled.get("reason_code")),
        )
        state["samples"].append(
            {
                "sample_id": observed.value["convergence"]["sample_id"],
                "completed_steps": observed.value["convergence"]["completed_steps"],
                "quality_state": observed.value["quality"]["quality_state"],
                "convergence": settled,
            }
        )
        parent.record_phase("simulation_sample", state["samples"][-1], plan)
        return settled

    try:
        source.configure_quality(*config["quality_pair"], native_call_budget=remaining())
        acquire()
        for ordinal in range(config["max_steps"] // config["chunk_steps"]):
            if context.cancel():
                raise ValueError("GARMENT_CANCELLED_AT_BOUNDARY")
            receipt = source.simulate_slice(config["chunk_steps"], native_call_budget=remaining())
            state["chunks"].append(
                {
                    "ordinal": ordinal,
                    "request_id": receipt["request_id"],
                    "steps": config["chunk_steps"],
                }
            )
            settled = acquire()
            if settled["converged"]:
                state["converged"] = True
                break
        state["state"] = "settled"
        return {
            "status": "ok",
            "effect_state": "applied",
            "postcondition_state": "passed",
            "converged": state["converged"],
            "samples": deepcopy(state["samples"]),
            "completed_steps": source.completed_step_observation(),
            "claim_scope": "material_displacement_between_serialized_artifacts",
        }
    except BaseException as error:
        state["state"] = (
            "unknown" if getattr(error, "native_outcome_unknown", False) else "interrupted"
        )
        raise


def generated_simulation_quality(parent, plan, context):
    """Use the immediately preceding admitted sample; no duplicate export."""
    from marvd_mcp.garment_repair import AdaptiveObservation

    context.require(context.session)
    state = context.record.get("generated_simulation") or {}
    last = getattr(parent, "_generated_last_observation", None)
    _require(
        state.get("state") == "settled"
        and type(last) is AdaptiveObservation
        and last.source is context.session
        and state.get("samples")
        and state["samples"][-1]["sample_id"] == last.value["convergence"]["sample_id"]
        and state["quality_profile_sha256"]
        == digest(plan.spec.quality_profile.model_dump(mode="json")),
        "GENERATED_SIMULATION_LAST_SAMPLE_UNAVAILABLE",
    )
    quality = deepcopy(last.value["quality"])
    passed = quality["quality_state"] == "pass" and state["converged"] is True
    return {
        "status": "ok",
        "postcondition_state": "passed",
        "effect_state": "applied",
        "quality_state": "pass" if passed else "fail",
        "quality": quality,
        "observation": deepcopy(last.value["observation"]),
        "convergence_passed": state["converged"],
        "reason_code": None if passed else "GENERATED_SIMULATION_QUALITY_OR_CONVERGENCE_FAILED",
    }
