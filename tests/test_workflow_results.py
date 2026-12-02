"""Regressions for failed native workflows being projected as successful jobs."""

from types import SimpleNamespace

import pytest

from marvd_mcp import simulation_jobs
from marvd_mcp.jobs import JobStore
from marvd_mcp.shared.workflow_results import (
    aggregate_stage_result,
    normalize_workflow_result,
    project_workflow_result,
)


def test_rejected_morph_is_not_successful_envelope_or_job(tmp_path):
    payload = {
        "status": "precondition_failed",
        "native_started": False,
        "effect_state": "none",
        "changed": False,
        "error": "bad outline",
    }
    envelope = project_workflow_result("morph_patterns", {"status": "ok", "result": payload})
    assert envelope["status"] == "precondition_failed"
    assert envelope["effect_state"] == "none" and envelope["result"] is payload
    admitted = project_workflow_result(
        "morph_patterns", {"status": "ok", "native_started": True, "result": payload}
    )
    assert admitted["native_started"] is True
    assert admitted["status"] == "precondition_failed" and admitted["effect_state"] == "none"
    assert payload["native_started"] is False
    jobs = JobStore(tmp_path)
    job = jobs.create("workflow.morph_patterns")
    assert jobs.complete(job.id, {"status": "ok", "result": payload}).status == "failed"


def test_getter_status_is_payload_not_authority():
    payload = {"status": "failed", "value": 42}
    out = normalize_workflow_result("scene_info", payload, native_started=True)
    assert out["status"] == "ok" and out["result"] == payload
    assert out["success_scope"] == "call_returned"


def test_pattern_binding_requires_explicit_readback_receipt():
    payload = {
        "status": "ok",
        "effect_state": "none",
        "postcondition_state": "passed",
        "binding": {"schema_version": 1, "paths": {"outline": {"edges": {"e": {}}}}},
    }
    confirmed = normalize_workflow_result("observe_pattern_binding", payload, native_started=True)
    assert confirmed["status"] == "ok" and confirmed["effect_state"] == "none"
    for key in ("status", "effect_state", "postcondition_state", "binding"):
        incomplete = {name: value for name, value in payload.items() if name != key}
        result = normalize_workflow_result(
            "observe_pattern_binding", incomplete, native_started=True
        )
        assert result["status"] == "unknown_outcome"
        assert result["postcondition_state"] == "unavailable"


def test_semantic_creation_requires_fresh_index_and_binding_receipt():
    payload = {
        "status": "ok",
        "effect_state": "applied",
        "native_started": True,
        "postcondition_state": "passed",
        "pattern_index": 0,
        "binding": {"schema_version": 1, "paths": {"outline": {}}},
    }
    assert (
        normalize_workflow_result("create_semantic_pattern", payload, native_started=True)["status"]
        == "ok"
    )
    for changes in (
        {"pattern_index": False},
        {"native_started": False},
        {"binding": None},
        {"postcondition_state": "not_checked"},
    ):
        result = normalize_workflow_result(
            "create_semantic_pattern", {**payload, **changes}, native_started=True
        )
        assert result["status"] == "unknown_outcome" and result["effect_state"] == "unknown"


def test_unknown_transport_cannot_be_promoted_by_readback_payload():
    out = project_workflow_result(
        "delete_patterns",
        {
            "status": "unknown_outcome",
            "effect_state": "unknown",
            "result": {"status": "ok", "effect_state": "applied"},
        },
    )
    assert out["status"] == "unknown_outcome" and out["effect_state"] == "unknown"


def test_partial_slice_never_completes_parent(tmp_path):
    jobs = JobStore(tmp_path)
    job = jobs.create("workflow.api_batch")
    result = {
        "status": "ok",
        "result": {"status": "partial", "native_started": True, "failed_at": None, "next_index": 1},
    }
    assert jobs.complete(job.id, result).status == "interrupted"
    aggregate = aggregate_stage_result(
        [
            {
                "status": "ok",
                "effect_state": "applied",
                "postcondition_state": "passed",
                "phase": "partial_progress",
            }
        ],
        cancelled=False,
    )
    assert aggregate["job_state"] != "completed"


@pytest.mark.parametrize("done", [True, "3", 3.0, -1, 11])
def test_invalid_simulation_progress_stops_without_replay(tmp_path, monkeypatch, done):
    monkeypatch.setattr("marvd_mcp.shared.pump_protocol.process_start_time", lambda pid: 9)
    calls = []

    def workflow(name, arguments, **kwargs):
        calls.append(arguments)
        return {"status": "ok", "result": {"ok": True, "steps_done": done}, "request_id": "r"}

    engine = SimpleNamespace(jobs=JobStore(tmp_path), workflow=workflow)
    job = engine.jobs.create("workflow.simulation_chunks")
    job.result = {"requested_steps": 10, "completed_steps": 0, "chunk_steps": 5}
    engine.jobs.put(job)
    simulation_jobs._run(engine, job.id, 4242, 9, 30)
    stored = engine.jobs.get(job.id)
    assert len(calls) == 1 and stored.status == "unknown_outcome"
    assert stored.result["completed_steps"] == 0


def test_budget_slice_credits_only_remaining_steps(tmp_path, monkeypatch):
    monkeypatch.setattr("marvd_mcp.shared.pump_protocol.process_start_time", lambda pid: 9)
    calls = []

    def workflow(name, arguments, **kwargs):
        calls.append(arguments["steps"])
        done = 3 if len(calls) == 1 else arguments["steps"]
        return {
            "status": "ok",
            "result": {"ok": True, "steps_done": done},
            "request_id": str(len(calls)),
        }

    engine = SimpleNamespace(jobs=JobStore(tmp_path), workflow=workflow)
    job = engine.jobs.create("workflow.simulation_chunks")
    job.result = {"requested_steps": 10, "completed_steps": 0, "chunk_steps": 5}
    engine.jobs.put(job)
    simulation_jobs._run(engine, job.id, 4242, 9, 30)
    assert calls == [10, 7]
    assert engine.jobs.get(job.id).result["completed_steps"] == 10


def test_zero_progress_stops_and_cancel_preserves_native_receipt(tmp_path, monkeypatch):
    monkeypatch.setattr("marvd_mcp.shared.pump_protocol.process_start_time", lambda pid: 9)
    calls = []

    def workflow(name, arguments, **kwargs):
        calls.append(arguments)
        return {"status": "ok", "result": {"ok": True, "steps_done": 0}}

    engine = SimpleNamespace(jobs=JobStore(tmp_path), workflow=workflow)
    job = engine.jobs.create("workflow.simulation_chunks")
    job.result = {"requested_steps": 10, "completed_steps": 0, "chunk_steps": 5}
    engine.jobs.put(job)
    simulation_jobs._run(engine, job.id, 4242, 9, 30)
    assert len(calls) == 1
    assert engine.jobs.get(job.id).result["reason_code"] == "SIMULATION_NO_PROGRESS"
    job = engine.jobs.create("api.utility_api.Simulate")
    engine.jobs.start(job.id)
    engine.jobs.cancel(job.id)
    receipt = {"status": "ok", "effect_state": "applied", "result": True}
    done = engine.jobs.complete(job.id, receipt)
    assert done.status == "cancelled" and done.result == receipt


def test_authoring_admission_requires_complete_native_context_readback():
    from marvd_mcp.shared.workflow_results import normalize_workflow_result

    value = {
        "mutation_ownership_contract": "authoring_v1",
        "document_id": "doc",
        "document_epoch": 0,
        "instance": {"pid": 7},
        "plugin_generation": "source-generation",
        "scene": {
            "version": "2026.1",
            "pattern_count": 0,
            "fabric_count": 0,
            "project_name": "Untitled",
            "project_path": "",
        },
    }
    result = normalize_workflow_result("authoring_context", value, native_started=True)
    assert result["status"] == "ok" and result["postcondition_state"] == "passed"
    assert result["effect_state"] == "none" and result["changed"] is False
    for field in ("version", "pattern_count", "fabric_count", "project_name", "project_path"):
        changed = {**value, "scene": {**value["scene"], field: None}}
        result = normalize_workflow_result("authoring_context", changed, native_started=True)
        assert (
            result["status"] == "precondition_failed"
            and result["postcondition_state"] == "unavailable"
        )
        assert result["effect_state"] == "none"
