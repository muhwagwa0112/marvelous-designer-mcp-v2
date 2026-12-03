"""Regression tests for shipping lifecycle fixes.

Covers WAL anchor / schema fast-path, .263 CPU simulation quality transitions,
observed_settling collision observer verdicts, and budget_exhausted classification.
All tests here are offline/scripted and never touch live MD or user configs.
"""

from __future__ import annotations

import hashlib
import threading
from copy import deepcopy
from types import SimpleNamespace

import pytest
from test_v3_simulation import ScriptedSession, binding_map

from marvd_mcp.adapters.avatar import ArrangementObservation, AvatarSource
from marvd_mcp.adapters.simulation import NativeBindingMap
from marvd_mcp.artifacts.paths import InspectionLimits, file_record
from marvd_mcp.broker.service import BrokerService
from marvd_mcp.broker.store import JobStore
from marvd_mcp.broker.worker import classify_job_result, mutation_evidence_gaps
from marvd_mcp.contracts import runtime_fingerprint
from marvd_mcp.contracts.model import ContractError
from marvd_mcp.presets.simulation_profiles import (
    RuntimeSimulationMapping,
    SimulationError,
    SimulationProfile,
)
from marvd_mcp.scene.snapshots import snapshot_hash
from marvd_mcp.settling_avatar_surface import SignedSettlingCollisionObserver
from marvd_mcp.shared.build_qualification import source_contract
from marvd_mcp.shared.codec import NativeCodec, digest
from marvd_mcp.shared.fence import FenceAuthority
from marvd_mcp.simulation_geometry import ExportGeometrySample
from marvd_mcp.simulation_quality import (
    GETTER,
    GETTER_SIGNATURE,
    MEASURED_BUILD,
    SETTER,
    SETTER_SIGNATURE,
    measured_cpu_control,
)
from marvd_mcp.workflows.simulation import SimulationRunner, run_step_chunks
from scripts import prepare_final_policy as policy


# ---------------------------------------------------------------------------
# Fix #1: SQLite WAL anchor & schema fast-path prevent WAL teardown contention
# ---------------------------------------------------------------------------
def test_wal_anchor_keeps_wal_alive_under_concurrent_fence_reads(tmp_path):
    root = tmp_path / "broker-root"
    root.mkdir()
    service = BrokerService(root, runner=lambda job: {"status": "ok", "effect_state": "none"})
    service.start()
    try:
        assert service._wal_anchor is not None
        store = JobStore(root)
        assert store._schema_current() is True
        assert store._wal_enabled is True
        errors = []

        def reader():
            try:
                authority = FenceAuthority(root)
                for _ in range(40):
                    authority.leadership("inst-1")
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        def writer():
            try:
                for i in range(40):
                    store.submit("domain.read", {"seq": i})
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=reader), threading.Thread(target=writer)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=15)
        assert not errors
    finally:
        service.stop()
    assert service._wal_anchor is None


def test_job_store_schema_current_false_before_init_and_true_after(tmp_path):
    root = tmp_path / "fresh-broker"
    store = JobStore.__new__(JobStore)
    store.root = root
    store.path = root / "jobs.sqlite3"
    store._wal_enabled = False
    assert store._schema_current() is False
    initialized = JobStore(root)
    assert initialized._schema_current() is True


# ---------------------------------------------------------------------------
# Fix #3: .263 SetSimulationQuality adapter & unrestorable GPU prior handling
# ---------------------------------------------------------------------------
def _make_263_quality_runtime():
    runtime = {
        "md_build": MEASURED_BUILD,
        "python_abi": "cpython-311",
        "plugin_hash": "a" * 64,
        "build_source_contract": source_contract(),
        "modules": {
            "utility_api": {
                "available": True,
                "functions": [
                    {"name": "Simulate", "signatures": ["Simulate(arg0: int) -> bool"]},
                    {"name": "GetSimulationQuality", "signatures": [GETTER_SIGNATURE]},
                    {"name": "SetSimulationQuality", "signatures": [SETTER_SIGNATURE]},
                ],
            }
        },
        "option_types": [],
    }
    fp = runtime_fingerprint(runtime)
    qual = measured_cpu_control(runtime)["binding"]
    official = {
        "modules": {
            "utility_api": {
                "functions": [
                    {"name": "Simulate", "signatures": ["Simulate (_steps: int) -> bool"]},
                    {
                        "name": "SetSimulationQuality",
                        "signatures": [
                            "SetSimulationQuality (_quality: int, _simulationMode: int) -> None"
                        ],
                    },
                ]
            }
        }
    }
    bindings = {
        "api.utility_api.Simulate": {
            "kind": "api",
            "module": "utility_api",
            "function": "Simulate",
            "workflow": None,
            "signature": "Simulate(arg0: int) -> bool",
            "runtime_fingerprint": fp,
            "effects": ["scene_write"],
            "return_rule": "BooleanSuccess",
            "postcondition_adapter": "fixed_steps_completed",
            "max_call_steps": 1,
            "simulation_build_qualification": qual,
            "contract_sha256": digest("sim"),
        },
        SETTER: {
            "kind": "api",
            "module": "utility_api",
            "function": "SetSimulationQuality",
            "workflow": None,
            "signature": SETTER_SIGNATURE,
            "runtime_fingerprint": fp,
            "effects": ["scene_write"],
            "preconditions": ["owned_fixture_checkpoint"],
            "return_rule": "VoidReadback",
            "validators": [
                {"argument": "arg0", "choices": [0]},
                {"argument": "arg1", "choices": [0]},
            ],
            "simulation_build_qualification": qual,
            "contract_sha256": digest("set"),
        },
        GETTER: {
            "kind": "api",
            "module": "utility_api",
            "function": "GetSimulationQuality",
            "workflow": None,
            "signature": GETTER_SIGNATURE,
            "runtime_fingerprint": fp,
            "effects": ["scene_read"],
            "return_rule": "GetterValue",
            "contract_sha256": digest("get"),
        },
    }
    roles = {
        "simulate": {
            "capability_id": "api.utility_api.Simulate",
            "parameters": {"steps": "arg0"},
            "constants": {},
        },
        "set_simulation_quality": {
            "capability_id": SETTER,
            "parameters": {"quality": "arg0", "mode": "arg1"},
            "constants": {},
        },
    }
    return official, runtime, bindings, roles, fp, qual


def test_native_binding_map_admits_263_set_simulation_quality_and_rejects_tamper():
    official, runtime, bindings, roles, _, _ = _make_263_quality_runtime()
    bmap = NativeBindingMap(official, runtime, bindings, roles)
    op = bmap.operation("set_simulation_quality", {"quality": 0, "mode": 0})
    assert op["capability_id"] == SETTER
    assert op["args"] == [] and op["kwargs"] == {"arg0": 0, "arg1": 0}
    with pytest.raises(ContractError, match="not a permitted choice"):
        bmap.operation("set_simulation_quality", {"quality": 0, "mode": 1})
    tampered = deepcopy(bindings)
    tampered[SETTER]["simulation_build_qualification"] = {"evidence_id": "forged"}
    with pytest.raises(SimulationError, match="OFFICIAL_RUNTIME_SIGNATURE_MISMATCH"):
        NativeBindingMap(official, runtime, tampered, roles)


@pytest.mark.parametrize(
    "initial_pair,tamper_during_run,expected_restore,expected_status,expected_set_calls",
    [
        ((0, 0), False, "not_needed", "completed", 0),
        ((0, 1), False, "retained_qualified_cpu_prior_unqualified", "completed", 1),
        ((0, 1), True, "conflict", "recovery_required", 1),
    ],
)
def test_simulation_runner_settings_quality_transitions_and_conflict(
    tmp_path,
    initial_pair,
    tamper_during_run,
    expected_restore,
    expected_status,
    expected_set_calls,
):
    official, runtime_manifest, bindings, roles, fp, qual = _make_263_quality_runtime()
    bmap = NativeBindingMap(official, runtime_manifest, bindings, roles)
    avatar_path = tmp_path / "avatar.fbx"
    avatar_path.write_bytes(b"synthetic-avatar")
    pose_hash = "b" * 64
    avatar_sha = hashlib.sha256(avatar_path.read_bytes()).hexdigest()
    avatar = AvatarSource(str(avatar_path), avatar_sha, "cm", 1.0, pose_hash)
    quality_state = [initial_pair[0], initial_pair[1]]
    set_calls = []

    class QualitySession(ScriptedSession):
        def call(self, operation, *, timeout, observed_preconditions):
            if operation["function"] == "SetSimulationQuality":
                assert "owned_fixture_checkpoint" in observed_preconditions
                vals = [operation["kwargs"]["arg0"], operation["kwargs"]["arg1"]]
                set_calls.append(vals)
                quality_state[0], quality_state[1] = vals
                return {
                    "request_id": self.new_id(),
                    "transport_state": "responded",
                    "api_outcome": "success",
                    "postcondition_state": "passed",
                    "effect_state": "applied",
                    "native_started": True,
                    "reason_code": None,
                    "result": NativeCodec().encode(None),
                    "artifacts": [],
                }
            if operation["function"] == "Simulate":
                if tamper_during_run:
                    quality_state[1] = 1
                steps = operation["kwargs"]["arg0"]
                self.simulation_calls.append(steps)
                return {
                    "request_id": self.new_id(),
                    "transport_state": "responded",
                    "api_outcome": "success",
                    "postcondition_state": "passed",
                    "effect_state": "applied",
                    "native_started": True,
                    "reason_code": None,
                    "result": NativeCodec().encode(
                        {
                            "native_return": True,
                            "postcondition": {
                                "adapter": "fixed_steps_completed",
                                "completed_steps": steps,
                                "observation_level": "native_completion_contract",
                            },
                        }
                    ),
                    "artifacts": [],
                }
            return super().call(
                operation, timeout=timeout, observed_preconditions=observed_preconditions
            )

    session = QualitySession()
    runtime = RuntimeSimulationMapping(
        fp,
        "cpu",
        qual["evidence_id"],
        settings=({"role": "set_simulation_quality", "values": {"quality": 0, "mode": 0}},),
        hardware_observed=True,
    )

    def arrangement(snap):
        return ArrangementObservation(
            session,
            snapshot_hash(snap.value),
            avatar.source_sha256,
            pose_hash,
            "cm",
            1.0,
            ("pattern-a",),
            True,
            True,
            False,
            "synthetic",
        )

    def observer():
        return {"set_simulation_quality": {"quality": quality_state[0], "mode": quality_state[1]}}

    sim_profile = SimulationProfile("p", "preview", "fixed_steps", 1, 1, 1, 5, backend="cpu")
    runner = SimulationRunner(
        session,
        bmap,
        runtime,
        arrangement_observer=arrangement,
        settings_observer=observer,
    )
    plan = runner.prepare(sim_profile, avatar)
    report = runner.run(plan["id"])
    assert report["status"] == expected_status
    assert report["settings_restore"] == expected_restore
    assert len(set_calls) == expected_set_calls
    if expected_status == "completed":
        assert report["native_started"] is True
        assert report["postcondition_state"] == "passed"
        classified = classify_job_result(report, mutation=True)
        assert classified["state"] == "completed"
        assert mutation_evidence_gaps(report) == []


# ---------------------------------------------------------------------------
# Fix #4: SignedSettlingCollisionObserver, observed_settling & budget_exhausted
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "body_clear,inter_clear,self_clear,expected_clear,expected_reason",
    [
        (True, True, True, True, None),
        (False, True, True, False, "GARMENT_AVATAR_INTERSECTION"),
        (True, False, True, False, "INTER_GARMENT_INTERSECTION"),
        (True, True, False, False, "CLOTH_SELF_INTERSECTION"),
        (True, True, None, None, "SELF_COLLISION_UNAVAILABLE"),
        (True, None, False, False, "CLOTH_SELF_INTERSECTION"),
    ],
)
def test_signed_settling_collision_observer_three_valued_logic(
    tmp_path, monkeypatch, body_clear, inter_clear, self_clear, expected_clear, expected_reason
):
    self_reason = (
        None
        if self_clear
        else ("CLOTH_SELF_INTERSECTION" if self_clear is False else "SELF_COLLISION_UNAVAILABLE")
    )
    fake_surface = {
        "observation": {
            "clear": body_clear,
            "reason_code": None if body_clear else "GARMENT_AVATAR_INTERSECTION",
        },
        "including_inter_panel_surfaces": {
            "clear": inter_clear,
            "reason_code": None if inter_clear else "INTER_GARMENT_INTERSECTION",
        },
        "per_panel_self_collision": {
            "clear": self_clear,
            "reason_code": self_reason,
            "panels": {},
        },
    }
    monkeypatch.setattr(
        "marvd_mcp.settling_avatar_surface.observe_final_avatar_surface",
        lambda *args, **kwargs: fake_surface,
    )
    session = SimpleNamespace(bridge=SimpleNamespace(profile_version=4))
    observer = SignedSettlingCollisionObserver(
        session, runtime_fingerprint="a" * 64, output_root=tmp_path
    )
    with pytest.raises(ValueError, match="AVATAR_SURFACE_CALIBRATION_RUNTIME_MISMATCH"):
        observer.preflight()
    result = observer("req-123")
    assert result["clear"] is expected_clear
    assert result["reason_code"] == expected_reason


def _build_calibrated_settling_env(tmp_path, monkeypatch, positions_sequence):
    """Create a scripted session + ExportGeometrySample producer with verified unit/area."""
    faces = [[0, 1, 2], [0, 2, 3]]
    topology = digest({"faces": faces, "vertex_count": 4})
    session = ScriptedSession()
    session.instance = SimpleNamespace(to_dict=lambda: {"pid": 1, "start": "t"})
    session.bridge = SimpleNamespace(observation_adapters={})
    session.scene.update(runtime_fingerprint="a" * 64, patterns_count=1, pattern_count=1)
    monkeypatch.setattr(
        "marvd_mcp.workflows.simulation._settling_area_reference",
        lambda s, sample: {
            "snapshot_sha256": snapshot_hash(s.scene),
            "pattern_areas": [{"index": 0, "area": 15000.0}],
            "unit_binding": {"unit": "mm", "meters_per_native_unit": 0.001},
            "expected_area_mm2": 15000.0,
            "limits": [],
        },
    )
    seq = list(positions_sequence)
    idx = [0]
    limits = InspectionLimits()

    def write_obj(pos, name):
        path = tmp_path / name
        lines = [f"v {x:.6f} {y:.6f} {z:.6f}" for x, y, z in pos]
        lines += [f"f {a + 1} {b + 1} {c + 1}" for a, b, c in faces]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return file_record(path, limits)

    def geometry_observer(request_id):
        pos = seq.pop(0)
        i = idx[0]
        idx[0] += 1
        art = write_obj(pos, f"sample_{i}.obj")
        evidence = {
            "scope": {
                "session_id": "s1",
                "document_id": session.scene["document_id"],
                "document_generation": 1,
                "instance": session.instance.to_dict(),
                "runtime_fingerprint": "a" * 64,
                "snapshot_sha256": snapshot_hash(session.scene),
            },
            "target_kind": "garment",
            "export_profile_sha256": "e" * 64,
            "simulation_request": None if request_id is None else {"request_id": request_id},
            "export_request": {"request_id": f"exp-{i}"},
            "evidence_id": f"ev-{i}",
            "mesh": {
                "vertices": pos,
                "faces": faces,
                "topology_sha256": topology,
                "vertex_count": 4,
                "artifact": art,
            },
        }
        return ExportGeometrySample(session, request_id, evidence)

    geometry_observer.records = []
    return session, geometry_observer


def _quad(z_mm: float):
    z = z_mm / 1000.0
    return [[0.0, 0.0, z], [0.1, 0.0, z], [0.1, 0.15, z], [0.0, 0.15, z]]


@pytest.mark.parametrize(
    "collision_outcome,expected_status,expected_settled,expected_clear,expected_state",
    [
        (
            {"clear": True, "reason_code": None},
            "completed",
            True,
            True,
            "calibrated_rest_and_collisions_clear",
        ),
        (
            {"clear": False, "reason_code": "GARMENT_AVATAR_INTERSECTION"},
            "budget_exhausted",
            False,
            False,
            "calibrated_rest_collision_detected",
        ),
        (
            {"clear": None, "reason_code": "SELF_COLLISION_UNAVAILABLE"},
            "budget_exhausted",
            None,
            None,
            "calibrated_rest_collision_unobserved",
        ),
        (None, "budget_exhausted", None, None, "calibrated_rest_collision_unobserved"),
    ],
)
def test_observed_settling_collision_verdicts(
    tmp_path,
    monkeypatch,
    collision_outcome,
    expected_status,
    expected_settled,
    expected_clear,
    expected_state,
):
    # 2 noop + 4 chunks: moves 5mm, then 0, then 0, then 0 -> physical_rest at chunk 3.
    seq = [_quad(0.0), _quad(0.0), _quad(5.0), _quad(5.0), _quad(5.0), _quad(5.0)]
    session, geom = _build_calibrated_settling_env(tmp_path, monkeypatch, seq)
    bmap = binding_map()
    sim_profile = SimulationProfile(
        "obs",
        "refine",
        "observed_settling",
        4,
        1,
        1,
        10,
        settling_metric="max_vertex_displacement_m",
        settling_threshold_m=1e-6,
        consecutive_samples=2,
    )
    calls = []

    def col_obs(req_id, *, cancel=lambda: False):
        calls.append(req_id)
        return dict(collision_outcome)

    result = run_step_chunks(
        session,
        bmap,
        sim_profile,
        [1, 1, 1, 1],
        geometry_observer=geom,
        collision_observer=None if collision_outcome is None else col_obs,
    )
    assert result["status"] == expected_status
    assert result["settled"] is expected_settled
    assert result["collisions_clear"] is expected_clear
    assert result["settling_state"] == expected_state
    assert result["native_started"] is True
    assert result["postcondition_state"] == "passed"
    if collision_outcome is not None and collision_outcome["clear"] is True:
        # Stopped early at chunk 3 and cached collision check across finish_report.
        assert result["completed_steps"] == 3
        assert len(calls) == 1
        assert classify_job_result(result, mutation=True)["state"] == "completed"
    elif expected_status == "budget_exhausted":
        classified = classify_job_result(result, mutation=True)
        assert classified["state"] == "failed"
        assert classified["classification"] == "budget_exhausted"
        assert classified["effect_state"] == "applied"


def test_observed_settling_moving_budget_exhausted_and_uncertain_collision_recovery(
    tmp_path, monkeypatch
):
    # Keeps moving every step -> physical_rest stays False, collision check runs once at end.
    seq = [_quad(0.0), _quad(0.0), _quad(5.0), _quad(9.0), _quad(12.0)]
    session, geom = _build_calibrated_settling_env(tmp_path, monkeypatch, seq)
    bmap = binding_map()
    sim_profile = SimulationProfile(
        "obs",
        "refine",
        "observed_settling",
        3,
        1,
        1,
        10,
        settling_metric="max_vertex_displacement_m",
        settling_threshold_m=1e-6,
        consecutive_samples=2,
    )
    calls = []

    def clear_obs(req_id, *, cancel=lambda: False):
        calls.append(req_id)
        return {"clear": True, "reason_code": None}

    res = run_step_chunks(
        session, bmap, sim_profile, [1, 1, 1], geometry_observer=geom, collision_observer=clear_obs
    )
    assert res["status"] == "budget_exhausted"
    assert res["settled"] is False
    assert res["collisions_clear"] is True
    assert res["reason_code"] == "SIMULATION_BUDGET_EXHAUSTED"
    assert len(calls) == 1

    # Uncertain export failure inside collision observer triggers recovery_required.
    uncertain_dir = tmp_path / "u"
    uncertain_dir.mkdir()
    seq2 = [_quad(0.0), _quad(0.0), _quad(5.0), _quad(5.0), _quad(5.0)]
    session2, geom2 = _build_calibrated_settling_env(uncertain_dir, monkeypatch, seq2)

    class UncertainObserver:
        records = [
            {
                "role": "joint",
                "export": {"effect_state": "unknown", "native_inflight_possible": True},
            }
        ]

        def __call__(self, req_id, *, cancel=lambda: False):
            raise RuntimeError("TRANSPORT_TIMEOUT")

    res2 = run_step_chunks(
        session2,
        bmap,
        sim_profile,
        [1, 1, 1],
        geometry_observer=geom2,
        collision_observer=UncertainObserver(),
    )
    assert res2["status"] == "recovery_required"
    assert res2["effect_state"] == "unknown"
    assert res2["native_inflight_possible"] is True
    assert res2["settled"] is None


def test_lifecycle_inventory_requires_collision_observer_for_observed_settling():
    inv = {
        "rows": [
            {
                "id": "simulation_full_lifecycle_profile",
                "domain": "simulation",
                "status": "unresolved",
            },
            {
                "id": "animation_full_lifecycle_profile",
                "domain": "animation",
                "status": "unresolved",
            },
        ]
    }
    base_sim = {
        "roles": {},
        "runtime": {},
        "profile": {"mode": "observed_settling"},
        "arrangement_observer": {},
        "geometry_observer": {},
    }
    profiles = {
        "simulation": {"observed_settling": dict(base_sim)},
        "animation": {},
        "export": {},
        "advanced": {},
    }
    policy._refresh_lifecycle_inventory(inv, profiles)
    sim_row = next(r for r in inv["rows"] if r["id"] == "simulation_full_lifecycle_profile")
    assert sim_row["status"] == "unresolved"

    profiles["simulation"]["observed_settling"]["collision_observer"] = {
        "kind": "signed_avatar_surface_and_self_collision",
        "export_profile_id": "obj_export",
    }
    policy._refresh_lifecycle_inventory(inv, profiles)
    assert sim_row["status"] == "resolved"
    assert sim_row["profile_ids"] == ["observed_settling"]


def test_classify_job_result_budget_exhausted_unknown_effect():
    unknown = classify_job_result(
        {"status": "budget_exhausted", "effect_state": "unknown"}, mutation=True
    )
    assert unknown["state"] == "unknown" and unknown["classification"] == "budget_exhausted"
    applied = classify_job_result(
        {"status": "budget_exhausted", "effect_state": "applied"}, mutation=True
    )
    assert applied["state"] == "failed" and applied["reason_code"] == "SIMULATION_BUDGET_EXHAUSTED"
