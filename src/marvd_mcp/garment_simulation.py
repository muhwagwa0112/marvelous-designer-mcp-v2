"""Native simulation controls inside an existing garment stage owner.

Raw cloth arrays and solver configuration are real observations, but neither is a
physical quality source.  The unavailable physical routes remain preconditions;
this module never upgrades a completed Simulate call to convergence or fit.
"""

from __future__ import annotations

import math
from copy import deepcopy

from .adapters.simulation import completed_step_count, settled_result
from .cloth_geometry import parse_cloth_coordinates
from .contracts import runtime_fingerprint
from .fabric_checkpoint import returned
from .shared.codec import digest
from .shared.simulation_limits import MAX_NATIVE_SIMULATION_STEPS

_READS = {
    "quality": ("utility_api", "GetSimulationQuality", "GetSimulationQuality() -> Tuple[int, int]"),
    "particle_distance": (
        "pattern_api",
        "GetParticleDistanceOfPattern",
        "GetParticleDistanceOfPattern(arg0: int) -> float",
    ),
    "positions": (
        "utility_api",
        "GetClothPositions",
        "GetClothPositions(arg0: List[float]) -> None",
    ),
}
_WRITES = {
    "simulate": ("utility_api", "Simulate", "Simulate(arg0: int) -> bool"),
    "quality": (
        "utility_api",
        "SetSimulationQuality",
        "SetSimulationQuality(arg0: int, arg1: int) -> None",
    ),
    "particle_distance": (
        "pattern_api",
        "SetParticleDistanceOfPattern",
        "SetParticleDistanceOfPattern(arg0: int, arg1: float) -> None",
    ),
}

# These are absent native provenance routes, not flags accepted from a plan.
ADAPTIVE_SOURCE_GAPS = (
    "GARMENT_PHYSICAL_POSITION_UNITS_AXES_UNQUALIFIED",
    "GARMENT_TEMPORAL_VERTEX_CORRESPONDENCE_UNQUALIFIED",
    "GARMENT_REST_STRAIN_CONTACT_OBSERVATION_UNAVAILABLE",
    "GARMENT_PARENT_BEST_CHECKPOINT_ROUTE_UNAVAILABLE",
)


class OwnedSimulationSource:
    """Concrete calls, using the parent's stage journal, writer and native session.

    Settings are explicit native values.  In particular, particle distance is not
    labelled mm: the existing 2D outline unit evidence does not calibrate this API.
    No writer, job, checkpoint or automatic recovery is acquired here.
    """

    def __init__(self, context, runtime_manifest, *, timeout=120):
        context.require(context.session)
        if (
            type(timeout) not in (int, float)
            or not math.isfinite(timeout)
            or not 0 < timeout <= 120
        ):
            raise ValueError("GARMENT_SIMULATION_TIMEOUT_INVALID")
        from .simulation_completion import require_simulation_control

        control = require_simulation_control(context.session, runtime_manifest)
        self.quality_pairs = tuple(tuple(pair) for pair in control['calibration']['quality_pairs'])
        fingerprint = runtime_fingerprint(runtime_manifest)
        if not fingerprint:
            raise ValueError("GARMENT_SIMULATION_RUNTIME_UNOBSERVED")
        self.context, self.session, self.timeout = context, context.session, timeout
        self.runtime, self.fingerprint = deepcopy(runtime_manifest), fingerprint
        self.bindings = self.session.bridge.bindings
        self.identity = (self.session.document_id, self.session.document_generation)
        self.lease = context.writer_lease
        from .native_runtime import NativeJobBudget, NativeSession

        self._parent_native_budget = None
        self._parent_job_id = (
            (self.session.bridge.job_context or {}).get("job_id")
            if isinstance(self.session, NativeSession)
            else None
        )
        if (
            isinstance(self.session, NativeSession)
            and self.session.current_native_budget is not None
        ):
            active = self.session.current_native_budget
            self._parent_native_budget = NativeJobBudget.require_active(
                self.session, job_id=self._parent_job_id, limit=active.limit
            )
        self.state = context.record.setdefault(
            "owned_simulation",
            {"native_calls": 0, "attempts": [], "unknown": False, "completed_steps": 0},
        )
        if self.state["attempts"] or self.state["unknown"]:
            # Reopening this adapter is not permission to replay a prior trajectory.
            raise ValueError("GARMENT_SIMULATION_ALREADY_STARTED_OBSERVE_ONLY")

    def ownership_valid(self):
        self.context.require(self.session)
        return self.context.writer_lease is self.lease and self.identity == (
            self.session.document_id,
            self.session.document_generation,
        )

    def native_call_count(self):
        """Actual cumulative accepted-parent count when its concrete budget is active.

        The legacy adapter-local estimate remains available to legacy test/source
        ports, but a real NativeSession without accepted accounting cannot supply
        an AdaptiveRuntime counter from that estimate.
        """
        from .native_runtime import NativeSession

        budget = self._actual_native_budget()
        if budget is not None:
            return budget.used
        if isinstance(self.session, NativeSession):
            raise ValueError("GARMENT_PARENT_SESSION_NATIVE_CALL_ACCOUNTING_UNAVAILABLE")
        return self.state["native_calls"]

    def _actual_native_budget(self, remaining=None):
        from .native_runtime import NativeJobBudget, NativeSession

        if not isinstance(self.session, NativeSession):
            return None
        active = self.session.current_native_budget
        if active is not self._parent_native_budget:
            raise ValueError("GARMENT_SIMULATION_PARENT_NATIVE_BUDGET_CHANGED")
        if active is None:
            return None
        budget = NativeJobBudget.require_active(
            self.session, job_id=self._parent_job_id, limit=self._parent_native_budget.limit
        )
        if remaining is not None and (type(remaining) is not int or remaining != budget.remaining):
            raise ValueError("GARMENT_SIMULATION_NATIVE_BUDGET_REMAINING_CHANGED")
        return budget

    def completed_step_observation(self):
        """Read this owner's settled solver receipts; no native call or estimate.

        The stored counter is cross-checked, never used as evidence by itself.
        Unknown entry cannot become a later observation baseline.
        """
        if self.state["unknown"] or not self.ownership_valid():
            raise ValueError("GARMENT_SIMULATION_TRAJECTORY_UNCONFIRMED")
        self._actual_native_budget()
        steps, receipts, requests = 0, [], set()
        for attempt in self.state["attempts"]:
            if attempt.get("state") != "returned":
                raise ValueError("GARMENT_SIMULATION_TRAJECTORY_UNCONFIRMED")
            if attempt.get("capability_id") != "api.utility_api.Simulate":
                continue
            args, result = attempt.get("args"), attempt.get("receipt")
            if (
                type(args) is not list
                or len(args) != 1
                or type(args[0]) is not int
                or args[0] <= 0
                or not isinstance(result, dict)
                or not settled_result(result)
                or result.get("native_started") is not True
                or result.get("evidence_origin") != "md_native"
                or result.get("effect_state") != "applied"
                or not result.get("request_id")
                or result["request_id"] in requests
                or completed_step_count(result, args[0]) != args[0]
            ):
                raise ValueError("GARMENT_SIMULATION_COMPLETED_STEPS_UNCONFIRMED")
            requests.add(result["request_id"])
            steps += args[0]
            receipts.append(deepcopy(result))
        if type(self.state["completed_steps"]) is not int or steps != self.state["completed_steps"]:
            raise ValueError("GARMENT_SIMULATION_COMPLETED_STEPS_UNCONFIRMED")
        return {"completed_steps": steps, "source_receipts": receipts}

    def _binding(self, descriptor, *, write=False):
        module, function, signature = descriptor
        capability = f"api.{module}.{function}"
        binding = self.bindings.get(capability, {})
        rows = [
            r
            for r in self.runtime.get("modules", {}).get(module, {}).get("functions", [])
            if r.get("name") == function
        ]
        if (
            len(rows) != 1
            or rows[0].get("signatures") != [signature]
            or binding.get("signature") != signature
            or binding.get("runtime_fingerprint") != self.fingerprint
            or binding.get("kind") != "api"
            or binding.get("module") != module
            or binding.get("function") != function
            or binding.get("workflow") is not None
            or binding.get("effects") != (["scene_write"] if write else ["scene_read"])
            or binding.get("contract_sha256")
            != digest({k: v for k, v in binding.items() if k != "contract_sha256"})
        ):
            raise ValueError("GARMENT_SIMULATION_BINDING_UNQUALIFIED:" + function)
        # A garment checkpoint is not an owned fixture checkpoint.  Do not forge
        # that precondition merely because an old fixture adapter is installed.
        if binding.get("preconditions"):
            raise ValueError("GARMENT_SIMULATION_PARENT_PRECONDITION_UNAVAILABLE:" + function)
        return capability, deepcopy(binding)

    def _call(self, descriptor, args, *, native_call_budget, write=False, cost=1):
        if self.state["unknown"]:
            raise ValueError("GARMENT_SIMULATION_UNKNOWN_OBSERVE_ONLY")
        if not self.ownership_valid():
            raise ValueError("GARMENT_SIMULATION_OWNERSHIP_LOST")
        if type(native_call_budget) is not int or native_call_budget < cost:
            raise ValueError("GARMENT_SIMULATION_NATIVE_BUDGET_EXHAUSTED")
        actual_budget = self._actual_native_budget(native_call_budget)
        capability, binding = self._binding(descriptor, write=write)
        attempt = {
            "ordinal": len(self.state["attempts"]),
            "capability_id": capability,
            "args": deepcopy(args),
            "state": "pending",
            "native_call_cost": cost,
            "native_call_cost_scope": "legacy_adapter_estimate_not_parent_total",
        }
        if actual_budget is not None:
            attempt["accepted_parent_native_calls_before"] = actual_budget.used
        self.state["attempts"].append(attempt)
        self.state["native_calls"] += cost
        operation = {
            "kind": "api",
            "capability_id": capability,
            "module": descriptor[0],
            "function": descriptor[1],
            "workflow": None,
            "args": args,
            "kwargs": {},
        }
        try:
            result = self.context.stages.call(
                ("garment_simulation", attempt["ordinal"]), operation, timeout=self.timeout
            )
            attempt["receipt"] = deepcopy(result)
            self._actual_native_budget()
            if (
                self.bindings.get(capability) != binding
                or not settled_result(result)
                or result.get("native_started") is not True
                or result.get("evidence_origin") != "md_native"
                or not result.get("request_id")
                or result.get("effect_state") != ("applied" if write else "none")
                or not self.ownership_valid()
            ):
                raise ValueError("GARMENT_SIMULATION_NATIVE_OUTCOME_UNCONFIRMED")
            attempt["state"] = "returned"
            if actual_budget is not None:
                attempt["accepted_parent_native_calls_after"] = actual_budget.used
            return result
        except Exception:
            attempt["state"] = "unknown"
            self.state["unknown"] = True
            raise  # No retry, restore, or cleanup after an uncertain entry.

    def simulate_slice(self, steps, *, native_call_budget):
        if type(steps) is not int or not 0 < steps <= MAX_NATIVE_SIMULATION_STEPS:
            raise ValueError("GARMENT_SIMULATION_SLICE_INVALID")
        _, binding = self._binding(_WRITES["simulate"], write=True)
        if (
            binding.get("return_rule") != "BooleanSuccess"
            or binding.get("postcondition_adapter") != "fixed_steps_completed"
            or type(binding.get("max_call_steps")) is not int
            or steps > binding["max_call_steps"]
        ):
            raise ValueError("GARMENT_SIMULATION_COMPLETION_CONTRACT_UNAVAILABLE")
        result = self._call(
            _WRITES["simulate"], [steps], native_call_budget=native_call_budget, write=True
        )
        if completed_step_count(result, steps) != steps:
            self.state["unknown"] = True
            raise ValueError("GARMENT_SIMULATION_COMPLETED_STEPS_UNCONFIRMED")
        self.state["completed_steps"] += steps
        return result

    def sample_positions(self, *, native_call_budget):
        _, binding = self._binding(_READS["positions"])
        if binding.get("required_postconditions") != ["cloth_positions_sampled"]:
            raise ValueError("GARMENT_SIMULATION_FULL_POSITIONS_CONTRACT_UNAVAILABLE")
        result = self._call(
            _READS["positions"], [[]], native_call_budget=native_call_budget, cost=2
        )
        coordinates = parse_cloth_coordinates(result)
        return {
            "source": self.session,
            "source_receipts": [result],
            "positions_native": coordinates.after,
            "positions_sha256": coordinates.positions_sha256,
            "read_stable": coordinates.read_stable,
            "completed_steps": self.state["completed_steps"],
            "absolute_units_verified": False,
            "topology_verified": False,
            "temporal_vertex_identity_verified": False,
            "reason_codes": list(ADAPTIVE_SOURCE_GAPS[:3]),
        }

    def read_quality(self, *, native_call_budget):
        result = self._call(_READS["quality"], [], native_call_budget=native_call_budget)
        value = returned(result)
        if (
            type(value) not in (list, tuple)
            or len(value) != 2
            or any(type(v) is not int for v in value)
        ):
            raise ValueError("GARMENT_SIMULATION_QUALITY_TUPLE_INVALID")
        return {"native_quality": list(value), "source_receipts": [result]}

    def read_particle_distance(self, pattern_index, *, native_call_budget):
        if type(pattern_index) is not int or pattern_index < 0:
            raise ValueError("GARMENT_SIMULATION_PATTERN_INDEX_INVALID")
        result = self._call(
            _READS["particle_distance"], [pattern_index], native_call_budget=native_call_budget
        )
        value = returned(result)
        if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
            raise ValueError("GARMENT_SIMULATION_PARTICLE_DISTANCE_INVALID")
        return {"value": value, "unit": "native_unqualified", "source_receipts": [result]}

    def configure_quality(self, quality, simulation_mode, *, native_call_budget):
        """Select only the existing reviewed CPU tuple, with real same-call readback.

        This deliberately refuses the current fixture-only setter binding in an
        ordinary garment context.  A caller cannot pass a precondition override.
        """
        if (
            type(quality) is not int
            or quality not in (0, 1, 2)
            or type(simulation_mode) is not int
            or (quality, simulation_mode) not in self.quality_pairs
        ):
            raise ValueError("GARMENT_SIMULATION_QUALITY_MAPPING_UNQUALIFIED")
        _, binding = self._binding(_WRITES["quality"], write=True)
        if (
            binding.get("return_rule") != "VoidReadback"
            or binding.get("postcondition_adapter") != "cpu_simulation_quality_matches"
        ):
            raise ValueError("GARMENT_SIMULATION_QUALITY_READBACK_UNAVAILABLE")
        self._binding(_READS["quality"])
        result = self._call(
            _WRITES["quality"],
            [quality, simulation_mode],
            native_call_budget=native_call_budget,
            write=True,
            cost=2,
        )
        value = returned(result)
        # The dispatcher has already checked the tuple in this signed request.
        if value is not None:
            self.state["unknown"] = True
            raise ValueError("GARMENT_SIMULATION_QUALITY_RETURN_UNCONFIRMED")
        return result

    def apply_particle_repair(self, plan, *, native_call_budget):
        """Reject physical PD repair until this parameter has its own unit proof.

        Outline-coordinate mm qualification is intentionally insufficient.  Keep
        this refusal at the native source boundary as well as in plan preflight.
        """
        if (
            not isinstance(plan, dict)
            or plan.get("status") != "planned"
            or plan.get("change", {}).get("family") != "particle_distance"
        ):
            raise ValueError("GARMENT_SIMULATION_REPAIR_FAMILY_UNSUPPORTED")
        raise ValueError("GARMENT_PARTICLE_DISTANCE_PHYSICAL_UNIT_UNQUALIFIED")

    def adaptive_blockers(self):
        """Default production evidence currently cannot admit physical adaptation."""
        return list(ADAPTIVE_SOURCE_GAPS)
