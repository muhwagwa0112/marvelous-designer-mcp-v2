"""Real queue/export/rest join at an offline native boundary; no live MD qualification."""

from copy import deepcopy
from types import SimpleNamespace
from uuid import uuid4

import pytest
import test_simulation_export_geometry as export_boundary
from test_garment_compiler import observations, specimen

from marvd_mcp.garment_adaptive_observation import ACCOUNTING_GAP, GarmentAdaptiveObservationSource
from marvd_mcp.garment_observation import GarmentMeasurementObserver
from marvd_mcp.garment_rest import GarmentPlanarRestObserver, _expected_anchors, _source_paths
from marvd_mcp.garment_simulation import OwnedSimulationSource
from marvd_mcp.presets.export_profiles import EXPORT_FIELD_TYPES
from marvd_mcp.scene.snapshots import ObservedSnapshot
from marvd_mcp.settling_observation import ConvergenceTracker
from marvd_mcp.shared.codec import digest
from marvd_mcp.shared.protocol import signed
from marvd_mcp.workflows.garment import compile_garment_spec
from marvd_mcp.workflows.recipes import StageExecutionContext


def test_authenticated_role_exports_produce_physical_samples_but_budgeted_port_refuses(
    tmp_path, monkeypatch, simulation_contract
):
    # Only this fake native boundary signs an md_native result; production never
    # promotes a session label, caller flags, or scripted signed receipt to native.
    original_result = export_boundary.scripted_result
    monkeypatch.setattr(
        export_boundary,
        "scripted_result",
        lambda request_id: {**original_result(request_id), "evidence_origin": "md_native"},
    )
    monkeypatch.setattr("marvd_mcp.garment_simulation.runtime_fingerprint", lambda _: "a" * 64)
    session = export_boundary.Session(tmp_path)
    session.evidence_origin = "md_native"
    runtime = {
        "md_build": "2026.1.149.58486",
        "python_abi": "cpython-311",
        "modules": {
            "utility_api": {
                "functions": [
                    {"name": signature.split("(")[0], "signatures": [signature]}
                    for signature in (
                        "Simulate(arg0: int) -> bool",
                        "GetSimulationQuality() -> Tuple[int, int]",
                        "SetSimulationQuality(arg0: int, arg1: int) -> None",
                    )
                ]
            }
        },
    }
    binding = {
        "kind": "api",
        "module": "utility_api",
        "function": "Simulate",
        "workflow": None,
        "signature": "Simulate(arg0: int) -> bool",
        "runtime_fingerprint": "a" * 64,
        "effects": ["scene_write"],
        "preconditions": [],
        "return_rule": "BooleanSuccess",
        "postcondition_adapter": "fixed_steps_completed",
        "max_call_steps": 10,
    }
    binding["contract_sha256"] = digest(binding)
    session.bridge.bindings["api.utility_api.Simulate"] = binding
    simulation_contract(session, runtime)
    session._runtime_snapshot = runtime
    snapshot = {
        "document_id": session.document_id,
        "instance": session.instance.to_dict(),
        "runtime_fingerprint": "a" * 64,
        "provenance": "native_observation",
        "topology_epoch": 1,
        "document_epoch": 3,
        "mesh_epoch": 2,
        "patterns": [
            {"ref": "native-front", "index": 0, "name": "Front", "resolution": "resolved"}
        ],
        "avatars": [
            {"ref": "native-avatar", "index": 0, "name": "Avatar", "resolution": "resolved"}
        ],
    }
    session.inspect = lambda: ObservedSnapshot(deepcopy(snapshot), session)
    session.writer = lambda: (_ for _ in ()).throw(AssertionError("nested writer"))
    request = session.h.request
    active = {}
    session.h.request = lambda: signed(
        {**request(), "contract_sha256": active["contract"]}, export_boundary.SECRET
    )
    stage_calls = []

    def call(key, operation, **options):
        stage_calls.append(key)
        operation = deepcopy(operation)
        active["contract"] = session.bridge.bindings[operation["capability_id"]]["contract_sha256"]
        session.h.port.contract_sha256 = active["contract"]
        if operation["function"] == "Simulate":
            operation["kwargs"]["_steps"] = operation["args"][
                0
            ]  # Fake SDK's existing completion encoder.
        elif key[-1] == "garment":
            monkeypatch.setattr(
                export_boundary,
                "OBJ",
                "o Front\nv 0 0 0\nv 10 0 0\nv 10 10 0\nv 0 10 0\nf 1 2 4\nf 2 3 4\n",
            )
        else:
            monkeypatch.setattr(
                export_boundary,
                "OBJ",
                "o Avatar\nv 100 0 0\nv 110 0 0\nv 100 10 0\nv 100 0 10\n"
                "f 1 3 2\nf 1 2 4\nf 2 3 4\nf 3 1 4\n",
            )
        return session.call(operation, **options)

    context = StageExecutionContext(
        session,
        SimpleNamespace(call=call),
        object(),
        {"valid": True},
        (),
        {},
        (digest(snapshot["instance"]), session.document_id),
        indices={"front": 0},
    )
    configs = {}
    for role in ("garment", "avatar"):
        config = deepcopy(session.config)
        config["profile"]["coordinates"]["unit"] = "mm"
        config["profile"]["options"].update(
            bExportGarment=role == "garment",
            bExportAvatar=role == "avatar",
            bIncludeHiddenObject=True,
        )
        configs[role] = config
    measurement = GarmentMeasurementObserver(
        session, garment_config=configs["garment"], avatar_config=configs["avatar"]
    )
    _, scope = measurement._snapshot(context)
    profiles = {role: digest(config) for role, config in configs.items()}
    proof = [{"independent_test_boundary": "not installed host evidence"}]
    qualified = {
        "contract": "thin_unwelded_measurement_v1",
        "scope": scope,
        "profiles": profiles,
        "evidence_id": "test-boundary",
        "validation_receipts": proof,
        "coordinates": {
            "route": "independent_meter_reference_3d",
            "units": "mm",
            "axis_transform": [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
            "basis": "right_handed_x_right_y_forward_z_up",
            "physical_units_verified": True,
            "axis_basis_verified": True,
            "evidence_id": "test",
            "validation_receipts": proof,
        },
        "roles": {
            role: {
                "targets": [
                    {
                        "target_id": target,
                        "native_ref": native,
                        "native_index": 0,
                        "native_name": name,
                        "selected": True,
                    }
                ],
                "mapping_route": "whole_single_native_target",
                "native_export_scope": "full_native_role_catalog",
                "coverage": "entire_export_faces",
                "selection_validation_receipts": proof,
                "unwelded_validation_receipts": proof,
            }
            for role, target, native, name in (
                ("garment", "front", "native-front", "Front"),
                ("avatar", "avatar", "native-avatar", "Avatar"),
            )
        },
    }
    measurement.qualification = ObservedSnapshot(qualified, session)
    spec = specimen()
    spec["quality_profile"]["metrics"].update(
        warp_strain_p95={"unit": "ratio", "max": 0.01, "required": True, "minimum_coverage": 1},
        self_collision={"unit": "boolean", "max": 0, "required": True, "minimum_coverage": 1},
    )
    capabilities, avatar = observations()
    for feature in (
        "quality.metric.warp_strain_p95",
        "quality.metric.self_collision",
        "authoring.rest_capture",
    ):
        capabilities[feature] = deepcopy(capabilities["authoring.patterns"])
    plan = compile_garment_spec(spec, capabilities, avatar)
    assert plan.ready, plan.unsupported_features
    pattern = plan.recipe.patterns[0]
    anchors, _ = _expected_anchors(pattern, ())
    points = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
    rest_qualification = {
        "contract": "verified_planar_rest_v1",
        "scope": scope,
        "profiles": profiles,
        "validation_receipts": proof,
        "pristine_state": {"state": "undeformed_before_arrangement", "validation_receipts": proof},
        "vertex_order_retention": {
            "contract": "independently_verified_export_vertex_order_v1",
            "through_simulation": True,
            "build_key": "a" * 64,
            "garment_profile_sha256": profiles["garment"],
            "validation_receipts": proof,
        },
        "panels": {
            "front": {
                "native_target": qualified["roles"]["garment"]["targets"][0],
                "source_paths_sha256": digest(_source_paths(pattern)),
                "validation_receipts": proof,
                "anchors": [
                    {
                        "key": list(key),
                        "vertex_index": points.index(point),
                        "point_mm": list(point),
                        "validation_receipts": proof,
                    }
                    for key, point in anchors.items()
                ],
                "boundary_samples": [
                    {"shape_id": "outline", "edge_id": edge.id, "t": 0.0, "vertex_index": i}
                    for i, edge in enumerate(pattern.outline.segments)
                ],
                "boundary_validation_receipts": proof,
                "normal_world3d": [0, 0, 1],
                "normal_validation_receipts": proof,
                "grainline": {
                    "vector_rest2d": [0, 2],
                    "vector_world3d": [0, 1, 0],
                    "validation_receipts": proof,
                },
            }
        },
    }
    rest = GarmentPlanarRestObserver(
        session, measurement, qualification=ObservedSnapshot(rest_qualification, session)
    )
    measurement.set_rest_source(rest)
    simulation = OwnedSimulationSource(context, runtime)
    source = measurement.adaptive_observer(context, plan, simulation=simulation)
    locked = plan.spec.quality_profile.model_dump(mode="json", exclude_none=True)
    with pytest.raises(ValueError, match=ACCOUNTING_GAP):
        source.observe(native_call_budget=100, locked_profile=locked)
    assert stage_calls == []
    with pytest.raises(ValueError, match="REST_CAPTURE_REQUIRED"):
        source.acquire(locked_profile=locked)
    assert stage_calls == []
    rest.capture(context, plan)
    first = source.acquire(locked_profile=locked)
    assert first.source is session and first.value["quality"]["quality_state"] == "pass"
    physical = first.value["convergence"]
    assert physical["positions_mm"] == [list(point) + [0] for point in points]
    assert physical["faces"] == [[0, 1, 3], [1, 2, 3]] and physical["completed_steps"] == 0
    assert len([row for row in measurement.records if row["role"] == "avatar"]) == 2
    assert all(row["geometry"]["evidence_origin"] == "md_native" for row in measurement.records)
    tracker = ConvergenceTracker(
        {
            "minimum_interval_seconds": 0.000001,
            "displacement_mm": 0.01,
            "metric_deltas": {"warp_strain_p95": 0.001, "thin_surface_collision": 0},
            "consecutive": 2,
        }
    )
    assert tracker.append(first.value)["reason_code"] == "CONVERGENCE_BASELINE_ONLY"
    receipt = simulation.simulate_slice(5, native_call_budget=1)
    second = source.acquire(locked_profile=locked)
    assert second.value["convergence"]["completed_steps"] == 5
    assert receipt in second.value["convergence"]["source_receipts"]
    assert second.value["convergence"]["observed_monotonic"] > physical["observed_monotonic"]
    assert tracker.append(second.value)["consecutive"] == 1
    before = len(stage_calls)
    simulation.state["completed_steps"] = 99
    with pytest.raises(ValueError, match="COMPLETED_STEPS_UNCONFIRMED"):
        source.acquire(locked_profile=locked)
    assert len(stage_calls) == before
    simulation.state["completed_steps"] = 5
    # Identical topology is still insufficient after independent order proof is lost.
    rest_qualification["vertex_order_retention"]["through_simulation"] = False
    with pytest.raises(ValueError, match="VERTEX_ORDER_RETENTION_UNQUALIFIED"):
        source.acquire(locked_profile=locked)
    assert len(stage_calls) == before
    assert measurement.admits(first.value["observation"]) is False
    rest_qualification["vertex_order_retention"]["through_simulation"] = True
    session.fault = "receipt_signature"
    with pytest.raises(ValueError, match="SIGNATURE_INVALID"):
        source.acquire(locked_profile=locked)
    assert source.acquisitions[-1]["state"] == "unknown"
    assert source.acquisitions[-1]["exports"]
    before = len(stage_calls)
    with pytest.raises(ValueError, match="UNKNOWN_OBSERVE_ONLY"):
        source.acquire(locked_profile=locked)
    with pytest.raises(ValueError, match="ALREADY_STARTED_OBSERVE_ONLY"):
        GarmentAdaptiveObservationSource(
            context, plan, measurement=measurement, simulation=simulation
        )
    assert len(stage_calls) == before


def test_real_budgeted_session_accounts_prefix_and_refuses_unobserved_physical_epochs(
    tmp_path, monkeypatch, simulation_contract
):
    from test_native_job_budget import make_native_budget_session

    fixture = make_native_budget_session(tmp_path, monkeypatch, simulation_controls=True)
    session, bridge = fixture.session, fixture.bridge
    simulation_contract(session, session._runtime_snapshot)
    parent = str(uuid4())
    spec = specimen()
    spec["budget"]["native_calls"] = 100
    plan = compile_garment_spec(spec, *observations())
    locked = plan.spec.quality_profile.model_dump(mode="json", exclude_none=True)
    with bridge.job({"job_id": parent}):
        with session.native_job_budget(parent, spec["budget"]["native_calls"]) as budget:

            def run():
                with session.writer() as lease:
                    # Establish the actual managed document using authenticated
                    # reads inside this accepted parent, not uncounted discovery.
                    snapshot = session.inspect()
                    prefix = budget.used
                    assert prefix > 0 and prefix == len(fixture.calls)
                    context = StageExecutionContext(
                        session,
                        SimpleNamespace(
                            call=lambda key, operation, **options: session.call(
                                operation, **options
                            )
                        ),
                        lease,
                        {"valid": True},
                        (),
                        {},
                        (digest(session.instance.to_dict()), session.document_id),
                    )
                    fingerprint = snapshot.value["runtime_fingerprint"]
                    configs = {}
                    for role in ("garment", "avatar"):
                        options = {
                            name: False if kind == "bool" else 0 if kind == "int" else 1.0
                            for name, kind in EXPORT_FIELD_TYPES.items()
                        }
                        options.update(
                            bExportGarment=role == "garment",
                            bExportAvatar=role == "avatar",
                            bThin=True,
                            bIncludeHiddenObject=True,
                            scale=1.0,
                            axisX=0,
                            axisY=1,
                            axisZ=2,
                        )
                        configs[role] = {
                            "profile": {
                                "id": "negative-measurement",
                                "format": "obj",
                                "coordinates": {
                                    "unit": "mm",
                                    "meters_per_unit": 0.001,
                                    "scale": 1.0,
                                    "axes": ["X", "Y", "Z"],
                                    "native_axes": [0, 1, 2],
                                    "invert": [False] * 3,
                                    "evidence_id": "test-declarations-do-not-prove-physical-units",
                                },
                                "options": options,
                                "required_level": "structure",
                                "require_uv": False,
                                "require_materials": False,
                                "material_scope": "current_colorway",
                                "expected_files": ["unreachable.obj"],
                            },
                            "binding": {
                                "approval_id": "negative-source-fixture",
                                "runtime_fingerprint": fingerprint,
                                "coordinate_evidence_id": (
                                    "test-declarations-do-not-prove-physical-units"
                                ),
                                "option_fields": {"ImportExportOption": EXPORT_FIELD_TYPES},
                            },
                            "output_root": str(bridge.output_roots[0]),
                        }
                    measurement = GarmentMeasurementObserver(
                        session,
                        garment_config=configs["garment"],
                        avatar_config=configs["avatar"],
                        qualification=ObservedSnapshot(
                            {
                                "contract": "thin_unwelded_measurement_v1",
                                "evidence_id": "negative-boundary-not-physical-qualification",
                                "validation_receipts": [
                                    {"negative_test": "must never permit an export"}
                                ],
                            },
                            session,
                        ),
                    )
                    measurement.set_rest_source(GarmentPlanarRestObserver(session, measurement))
                    simulation = OwnedSimulationSource(context, session._runtime_snapshot)
                    source = measurement.adaptive_observer(context, plan, simulation=simulation)
                    # The real count includes the earlier inspect; the adapter's
                    # old solver estimate is still zero and supplies no authority.
                    assert simulation.state["native_calls"] == 0
                    assert simulation.native_call_count() == budget.used == prefix
                    before = len(fixture.calls)
                    with pytest.raises(ValueError, match="REMAINING_CHANGED"):
                        source.observe(
                            native_call_budget=budget.remaining - 1, locked_profile=locked
                        )
                    assert budget.used == prefix and len(fixture.calls) == before
                    with pytest.raises(
                        ValueError, match="MEASUREMENT_NATIVE_EPOCH_OBSERVATION_REQUIRED"
                    ):
                        source.observe(native_call_budget=budget.remaining, locked_profile=locked)
                    assert budget.used > prefix and budget.used == len(fixture.calls)
                    assert simulation.native_call_count() == budget.used
                    assert measurement.records == []  # No OBJ export reached.
                    assert (
                        "document_epoch" not in snapshot.value
                        and "mesh_epoch" not in snapshot.value
                    )
                    assert (
                        budget.state == "ready"
                    )  # Known failed precondition, not invented geometry.
                    return simulation

            simulation = fixture.invoke(run)
        with pytest.raises(ValueError, match="PARENT_NATIVE_BUDGET_CHANGED"):
            simulation.native_call_count()
