"""Qualified samples from authenticated parent-owned exports and rest lineage.

Acquisition is concrete. The budgeted adaptive port additionally requires the
real NativeSession's accepted-parent cumulative native budget. An estimated
solver counter cannot authorize inspect/export/semantic observer calls.
"""

from __future__ import annotations

import math
import time
from copy import deepcopy
from dataclasses import asdict
from uuid import uuid4

from .garment_observation import GarmentMeasurementObserver
from .garment_quality import evaluate, topology_digest, validate_profile
from .garment_repair import AdaptiveObservation
from .garment_rest import GarmentPlanarRestObserver
from .garment_simulation import OwnedSimulationSource
from .garment_uv_rest import GarmentUVRestObserver
from .shared.codec import digest
from .shared.protocol import ProtocolError
from .simulation_geometry import _geometry_evidence_digest
from .workflows.garment import GarmentPlan
from .workflows.recipes import StageExecutionContext

ACCOUNTING_GAP = "GARMENT_PARENT_SESSION_NATIVE_CALL_ACCOUNTING_UNAVAILABLE"


class AdaptiveObservationUncertain(ValueError):
    """Actual export/relation entry could not be authenticated or settled."""

    native_outcome_unknown = True


def _require(condition, reason):
    if not condition:
        raise ValueError(reason)


class GarmentAdaptiveObservationSource:
    """One plan, writer, native session and independently qualified rest source.

    ``acquire`` performs real existing role exports, then rest and native seam
    observation. It never derives physical identity from matching OBJ topology.
    ``observe`` is the AdaptiveRuntime-shaped port and requires actual accounting
    across the concrete parent's entire call path before any native entry.
    V2 observations describe serialized artifacts only; the budgeted adaptive
    port refuses them before export because atomic live capture is unqualified.
    Neither method supplies best-checkpoint restoration or repair authority.
    """

    def __init__(self, context, plan, *, measurement, simulation):
        _require(isinstance(context, StageExecutionContext), "PARENT_STAGE_CONTEXT_REQUIRED")
        context.require(context.session)
        session = context.session
        _require(
            isinstance(plan, GarmentPlan) and plan.ready, "ADAPTIVE_IMMUTABLE_GARMENT_PLAN_REQUIRED"
        )
        _require(
            isinstance(measurement, GarmentMeasurementObserver) and measurement.session is session,
            "ADAPTIVE_MEASUREMENT_SOURCE_REQUIRED",
        )
        rest = measurement.rest_observer()
        _require(
            type(rest) in (GarmentPlanarRestObserver, GarmentUVRestObserver)
            and rest.session is session
            and rest.measurement is measurement,
            "ADAPTIVE_PLANAR_REST_SOURCE_REQUIRED",
        )
        _require(
            isinstance(simulation, OwnedSimulationSource)
            and simulation.context is context
            and simulation.session is session,
            "ADAPTIVE_OWNED_SIMULATION_SOURCE_REQUIRED",
        )
        self.context, self.session, self.plan = context, session, plan
        self.parent_job_id = (session.bridge.job_context or {}).get("job_id")
        self.measurement, self.rest, self.simulation = measurement, rest, simulation
        self.lease, self.identity = context.writer_lease, context.identity
        # Match run_adaptive's immutable model_dump(exclude_none=True) profile.
        self.profile = plan.spec.quality_profile.model_dump(mode="json", exclude_none=True)
        validate_profile(self.profile)
        self.panels = sorted(panel.id for panel in plan.spec.panels)
        _require(
            self.panels == sorted(pattern.id for pattern in plan.recipe.patterns),
            "ADAPTIVE_PLAN_PANEL_SET_CHANGED",
        )
        self.profiles = {role: digest(config) for role, config in measurement.configs.items()}
        self.plan_sha256 = self._plan_digest()
        self._last = None
        self.state = context.record.setdefault(
            "adaptive_physical_observation",
            {"plan_sha256": self.plan_sha256, "acquisitions": [], "unknown": False},
        )
        _require(
            self.state.get("plan_sha256") == self.plan_sha256
            and self.state.get("acquisitions") == []
            and self.state.get("unknown") is False,
            "ADAPTIVE_ACQUISITION_ALREADY_STARTED_OBSERVE_ONLY",
        )
        self.acquisitions = self.state["acquisitions"]

    def _plan_digest(self):
        return _geometry_evidence_digest(
            {"plan": self.plan.to_dict(), "recipe": asdict(self.plan.recipe)},
            self.measurement.limits,
        )

    def _require_owner(self, locked_profile):
        _require(self.state["unknown"] is False, "ADAPTIVE_OBSERVATION_UNKNOWN_OBSERVE_ONLY")
        self.context.require(self.session)
        _require(
            self.context.writer_lease is self.lease
            and self.context.identity == self.identity
            and self.simulation.ownership_valid()
            and (self.session.bridge.job_context or {}).get("job_id") == self.parent_job_id,
            "ADAPTIVE_OBSERVATION_OWNERSHIP_LOST",
        )
        _require(
            self._plan_digest() == self.plan_sha256 and locked_profile == self.profile,
            "LOCKED_QUALITY_PROFILE_OR_PLAN_CHANGED",
        )
        _require(
            self.measurement.rest_observer() is self.rest
            and {role: digest(config) for role, config in self.measurement.configs.items()}
            == self.profiles,
            "ADAPTIVE_MEASUREMENT_PROFILE_OR_SOURCE_CHANGED",
        )

    def observe(self, *, native_call_budget, locked_profile):
        """Use only an active concrete accepted-parent budget, never a counter flag."""
        from .native_runtime import NativeJobBudget, NativeSession

        _require(isinstance(self.session, NativeSession), ACCOUNTING_GAP)
        budget = NativeJobBudget.require_active(
            self.session, job_id=self.parent_job_id, limit=self.plan.spec.budget.native_calls
        )
        _require(
            type(native_call_budget) is int and native_call_budget == budget.remaining,
            "ADAPTIVE_NATIVE_BUDGET_REMAINING_CHANGED",
        )
        _require(native_call_budget > 0, "ADAPTIVE_NATIVE_BUDGET_EXHAUSTED")
        _require(
            self.simulation._actual_native_budget(native_call_budget) is budget,
            "ADAPTIVE_SIMULATION_NATIVE_BUDGET_SOURCE_CHANGED",
        )
        self._require_owner(locked_profile)
        before = budget.used
        try:
            taken = self.acquire(locked_profile=locked_profile, require_live_authority=True)
            _require(
                NativeJobBudget.require_active(
                    self.session,
                    job_id=self.parent_job_id,
                    limit=self.plan.spec.budget.native_calls,
                )
                is budget,
                "ADAPTIVE_NATIVE_BUDGET_SOURCE_CHANGED",
            )
        except Exception as error:
            if getattr(error, "native_outcome_unknown", False) is True:
                self.state["unknown"] = True
            raise
        # This is accepted signed accounting across inspect, both exports and
        # every nested rest/seam read. No operation count is substituted for it.
        taken.value["native_call_accounting"] = {
            "contract": "actual_native_calls_v1",
            "scope": "authoring_job_native_calls",
            "limit": self.plan.spec.budget.native_calls,
            "used": budget.used,
            "remaining": budget.remaining,
            "sample_used": budget.used - before,
            "parent_job_id": self.parent_job_id,
        }
        return taken

    def acquire(self, *, locked_profile, require_live_authority=False):
        """Acquire a qualified sample under the existing parent owner.

        This is not a substitute for AdaptiveRuntime.observe. Installed code may
        use it for observation under its existing session policy. The budgeted
        port additionally verifies the real accepted-parent allowance.
        """
        self._require_owner(locked_profile)
        # Independent order/units/selection proofs must exist before any export.
        _, scope, _, _, _ = self.measurement._preflight(
            self.context, self.panels, self.plan.spec.avatar_ref
        )
        _require(
            not require_live_authority or not self.measurement._artifact_scope(),
            "ADAPTIVE_LIVE_REPAIR_CAPTURE_UNQUALIFIED",
        )
        _require(
            scope["runtime_fingerprint"] == self.simulation.fingerprint,
            "ADAPTIVE_SIMULATION_MEASUREMENT_BUILD_CHANGED",
        )
        self.rest._qualify(self.context, capture=False)
        _require(self.rest._capture["plan_id"] == self.plan.plan_id, "ADAPTIVE_REST_PLAN_CHANGED")
        before = self.simulation.completed_step_observation()
        ordinal = len(self.acquisitions)
        attempt = {"ordinal": ordinal, "state": "acquiring"}
        self.acquisitions.append(attempt)
        start_records = len(self.measurement.records)
        observation = None
        try:
            raw = self.measurement.observe(
                self.context,
                expected_panels=self.panels,
                avatar_ref=self.plan.spec.avatar_ref,
                phase_key=(self.plan.plan_id, "adaptive_sample", ordinal),
            )
            _require(self.measurement.admits(raw), "ADAPTIVE_MEASUREMENT_NOT_ADMITTED")
            # Renew the route's independent source proof: vertex order on the
            # planar path, or same-file UV/native geometry on the material path.
            rest = self.rest.current(raw, context=self.context)
            observation = self.measurement.attach_correspondence(
                raw, context=self.context, plan=self.plan
            )
            _require(
                observation.get("rest_correspondence") == rest, "ADAPTIVE_REST_ATTACHMENT_CHANGED"
            )
            _require(
                observation.get("seam_observation", {}).get("effect_state") != "unknown",
                "ADAPTIVE_NATIVE_SEAM_OBSERVATION_UNKNOWN",
            )
            after = self.simulation.completed_step_observation()
            _require(before == after, "ADAPTIVE_SOLVER_CHANGED_DURING_ACQUISITION")
            _require(
                self.rest.current(raw, context=self.context) == rest,
                "ADAPTIVE_REST_SOURCE_CHANGED_DURING_ACQUISITION",
            )
            self._require_owner(locked_profile)
            _require(set(raw["garments"]) == set(self.panels), "ADAPTIVE_PANEL_SET_CHANGED")
            positions, faces, lineage, partitions = [], [], {}, []
            for panel_id in self.panels:
                mesh = raw["garments"][panel_id]
                _require(
                    mesh.get("units") == "mm"
                    and mesh.get("coordinate_provenance", {}).get("basis")
                    == "right_handed_x_right_y_forward_z_up",
                    "ADAPTIVE_CANONICAL_MM_GEOMETRY_REQUIRED",
                )
                start = len(positions)
                _require(
                    mesh["vertices"]
                    and all(
                        type(row) is list
                        and len(row) == 3
                        and all(type(v) in (int, float) and math.isfinite(v) for v in row)
                        for row in mesh["vertices"]
                    ),
                    "ADAPTIVE_FINITE_POSITIONS_REQUIRED",
                )
                _require(
                    mesh["faces"]
                    and all(
                        type(face) is list
                        and len(face) == 3
                        and len(set(face)) == 3
                        and all(type(i) is int and 0 <= i < len(mesh["vertices"]) for i in face)
                        for face in mesh["faces"]
                    ),
                    "ADAPTIVE_TRIANGLE_CONNECTIVITY_REQUIRED",
                )
                positions.extend(deepcopy(mesh["vertices"]))
                faces.extend([[start + index for index in face] for face in mesh["faces"]])
                lineage[panel_id] = (
                    rest["panels"][panel_id]["source_paths_sha256"]
                    if type(self.rest) is GarmentUVRestObserver
                    else self.rest._lineage(mesh)
                )
                partitions.append(
                    {
                        "panel_id": panel_id,
                        "vertex_offset": start,
                        "vertex_count": len(mesh["vertices"]),
                        "face_count": len(mesh["faces"]),
                    }
                )
            _require(len(positions) <= 1_000_000, "ADAPTIVE_GEOMETRY_BUDGET_EXCEEDED")
            identity = {
                "panels": partitions,
                "lineage": lineage,
                "profiles": self.profiles,
                "scope": {
                    key: raw["scope"][key]
                    for key in (
                        "session_id",
                        "document_id",
                        "document_generation",
                        "instance",
                        "runtime_fingerprint",
                        "document_epoch",
                        "mesh_epoch",
                        "native_catalog_sha256",
                    )
                },
            }
            temporal_identity = _geometry_evidence_digest(identity, self.measurement.limits)
            material_route = type(self.rest) is GarmentUVRestObserver
            mesh_topology = topology_digest({"vertices": positions, "faces": faces})
            if material_route:
                positions, temporal_identity = self.rest.temporal_positions(raw, rest)
            timestamp = time.monotonic()
            _require(
                math.isfinite(timestamp)
                and (self._last is None or timestamp > self._last["observed_monotonic"]),
                "ADAPTIVE_MONOTONIC_TIME_UNOBSERVED",
            )
            _require(
                self._last is None
                or temporal_identity == self._last["temporal_correspondence_sha256"],
                "ADAPTIVE_TEMPORAL_CORRESPONDENCE_CHANGED",
            )
            _require(
                self._last is None or after["completed_steps"] >= self._last["completed_steps"],
                "ADAPTIVE_SOLVER_STEP_COUNTER_REGRESSED",
            )
            receipts = [
                *raw["source_receipts"],
                *rest["validation_receipts"],
                *after["source_receipts"],
            ]
            seam = observation.get("seam_correspondence")
            if seam is not None:
                receipts.extend(
                    row["receipt"] for row in seam["native_relation_observation"]["native_calls"]
                )
            observation["source_receipts"] = deepcopy(receipts)
            quality = evaluate(observation, deepcopy(self.profile))
            sample = {
                "positions_mm": positions,
                "faces": faces,
                "panels": partitions,
                "topology_sha256": mesh_topology,
                "temporal_correspondence_sha256": temporal_identity,
                "temporal_identity_route": "independently_verified_export_vertex_order_v1",
                "sample_id": str(uuid4()),
                "observed_monotonic": timestamp,
                "completed_steps": after["completed_steps"],
                "source_receipts": deepcopy(receipts),
                **{
                    key: raw[key]
                    for key in ("document_id", "document_epoch", "mesh_epoch", "build_key")
                },
                "plan_id": self.plan.plan_id,
                "plan_sha256": self.plan_sha256,
                "quality_profile_sha256": digest(self.profile),
            }
            if material_route:
                sample.update(
                    temporal_identity_route="qualified_material_coordinates_v1",
                    material_sample_domain_sha256=temporal_identity,
                    faces=[],
                    mesh_partitions=partitions,
                    panels=[
                        {"panel_id": name, "material_sample_count": len(points)}
                        for name, points in sorted(self.rest._points.items())
                    ],
                    persistent_native_vertex_ids_verified=False,
                )
                if self.measurement._artifact_scope():
                    sample.update(
                        observation_contract="garment_artifact_convergence_v2",
                        claim_scope="material_displacement_between_serialized_artifacts",
                        document_instance=deepcopy(raw["document_instance"]),
                        sample_identity=deepcopy(raw["sample_identities"]["garment"]),
                        sample_id=raw["sample_identities"]["garment"]["sample_id"],
                        live_repair_authority=False,
                    )
            self._last = {
                key: sample[key]
                for key in (
                    "observed_monotonic",
                    "temporal_correspondence_sha256",
                    "completed_steps",
                )
            }
            attempt.update(
                state="observed",
                sample_id=sample["sample_id"],
                completed_steps=sample["completed_steps"],
                quality_state=quality["quality_state"],
            )
            return AdaptiveObservation(
                self.session,
                {"quality": quality, "convergence": sample, "observation": observation},
            )
        except Exception as error:
            records = deepcopy(self.measurement.records[start_records:])
            exports = [row["export"] for row in records]
            unknown = (
                any(row.get("effect_state") == "unknown" for row in exports)
                or isinstance(error, ProtocolError)
                and bool(exports)
                or getattr(error, "native_outcome_unknown", False) is True
                or observation is not None
                and observation.get("seam_observation", {}).get("effect_state") == "unknown"
            )
            self.state["unknown"] = unknown
            attempt.update(
                state="unknown" if unknown else "unavailable",
                exports=records,
                reason_code=getattr(error, "reason_code", str(error)),
            )
            if observation is not None and observation.get("seam_observation"):
                attempt["seam_observation"] = deepcopy(observation["seam_observation"])
            if unknown and getattr(error, "native_outcome_unknown", False) is not True:
                raise AdaptiveObservationUncertain(attempt["reason_code"]) from error
            raise
