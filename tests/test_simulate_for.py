"""Time-budgeted draping slices: one dispatch runs several <=10-step Simulate calls."""

from __future__ import annotations

import ast
import sys
import types
from pathlib import Path

import pytest

from marvd_mcp import simulation_jobs
from marvd_mcp.jobs import JobStore

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def plugin(tmp_path, monkeypatch):
    monkeypatch.setenv("MARVD_MCP_STATE", str(tmp_path / "md-state"))
    tree = ast.parse((ROOT / "plugin/marvd_mcp_dispatcher.py").read_text(encoding="utf-8"))
    assert isinstance(tree.body[-1], ast.Expr) and tree.body[-1].value.func.id == "main"
    tree.body.pop()
    namespace = {
        "__name__": "offline_dispatcher",
        "__file__": str(ROOT / "plugin/marvd_mcp_dispatcher.py"),
    }
    exec(compile(tree, "dispatcher-under-test", "exec"), namespace)
    return namespace


def fake_utility(monkeypatch, results=None):
    calls = {"simulate": [], "refresh": 0}
    module = types.ModuleType("utility_api")

    def simulate(count):
        calls["simulate"].append(count)
        return True if results is None else results.pop(0)

    def refresh():
        calls["refresh"] += 1
        return True

    module.Simulate = simulate
    module.Refresh3DWindow = refresh
    monkeypatch.setitem(sys.modules, "utility_api", module)
    return calls


def test_slice_runs_capped_chunks_until_steps_and_refreshes_once(plugin, monkeypatch):
    calls = fake_utility(monkeypatch)
    out = plugin["_simulate_for"]({"steps": 25, "chunk": 10, "budget_ms": 10000})
    assert out["ok"] and out["steps_done"] == 25 and out["native_calls"] == 3
    assert calls["simulate"] == [10, 10, 5] and calls["refresh"] == 1


def test_slice_stops_at_its_time_budget(plugin, monkeypatch):
    calls = fake_utility(monkeypatch)
    ticks = iter(i * 0.4 for i in range(100))  # each native call "takes" 400 ms
    plugin["perf_counter"] = lambda: next(ticks)
    out = plugin["_simulate_for"]({"steps": 200, "budget_ms": 1000})
    assert out["ok"] and out["steps_done"] == 30 and calls["simulate"] == [10, 10, 10]


def test_slice_reports_a_failed_native_call(plugin, monkeypatch):
    fake_utility(monkeypatch, results=[True, False])
    out = plugin["_simulate_for"]({"steps": 50, "budget_ms": 10000})
    assert out["ok"] is False and out["steps_done"] == 10 and out["native_calls"] == 2


@pytest.mark.parametrize(
    "kwargs",
    [{"steps": 0}, {"steps": 5, "chunk": 11}, {"steps": 5, "budget_ms": 20000}, {"steps": "5"}],
)
def test_slice_validates_its_inputs(plugin, monkeypatch, kwargs):
    fake_utility(monkeypatch)
    with pytest.raises(Exception, match="simulate_for"):
        plugin["_simulate_for"](kwargs)


class FakeEngine:
    def __init__(self, tmp_path, sliced=True):
        self.jobs = JobStore(tmp_path / "jobs")
        self.sliced = sliced
        self.workflows = []
        self.invokes = []
        self.checkpoints = 0

    def workflow(self, name, arguments, **kwargs):
        self.workflows.append((name, dict(arguments), kwargs))
        if not self.sliced:
            return {"status": "precondition_failed", "error": "Unknown workflow: simulate_for"}
        done = min(arguments["steps"], 30)
        return {"status": "ok", "result": {"ok": True, "steps_done": done}}

    def api_invoke(self, module, function, args, **kwargs):
        self.invokes.append((function, list(args), kwargs))
        return {"status": "ok", "result": True}

    def _automatic_checkpoint(self, pid, timeout):
        self.checkpoints += 1
        return {"status": "ok"}


def run_job(engine, steps, checkpoint=False):
    job = engine.jobs.create("workflow.simulation_chunks")
    job.result = {
        "requested_steps": steps,
        "completed_steps": 0,
        "chunk_steps": 10,
        "checkpoint": checkpoint,
    }
    engine.jobs.put(job)
    simulation_jobs._run(engine, job.id, 1234, 99, 30.0)
    return engine.jobs.get(job.id)


@pytest.fixture
def same_process(monkeypatch):
    import marvd_mcp.shared.pump_protocol as pump_protocol

    monkeypatch.setattr(pump_protocol, "process_start_time", lambda pid: 99)


def test_job_drives_slices_without_checkpoint_by_default(tmp_path, same_process):
    engine = FakeEngine(tmp_path)
    job = run_job(engine, 100)
    assert job.result["status"] == "ok"
    assert job.result["completed_steps"] == 100 and len(engine.workflows) == 4
    assert all(call[2]["checkpoint"] is False for call in engine.workflows)
    assert engine.checkpoints == 0 and engine.invokes == []


def test_job_checkpoints_once_when_asked(tmp_path, same_process):
    engine = FakeEngine(tmp_path)
    run_job(engine, 30, checkpoint=True)
    assert engine.checkpoints == 1


def test_old_dispatcher_falls_back_to_single_chunks(tmp_path, same_process):
    engine = FakeEngine(tmp_path, sliced=False)
    job = run_job(engine, 25)
    assert job.result["completed_steps"] == 25
    assert [call[1] for call in engine.invokes] == [[10], [10], [5]]
    assert len(engine.workflows) == 1  # tried once, then remembered


def _late_slice(request_id, steps_done, ok=True):
    return {
        "status": "ok",
        "request_id": request_id,
        "capability_id": "workflow.simulate_for",
        "result": {"ok": ok, "steps_done": steps_done},
        "authenticated_response": True,
        "transport_state": "responded",
    }


class _Observer:
    def __init__(self, responses):
        self.responses = responses

    def observe(self, request_id):
        return self.responses[request_id]


def _unknown_slice_job(tmp_path):
    import uuid

    pending_id = str(uuid.uuid4())

    class Engine(FakeEngine):
        def workflow(self, name, arguments, **kwargs):
            self.workflows.append((name, dict(arguments), kwargs))
            if len(self.workflows) == 1:
                return {"status": "ok", "result": {"ok": True, "steps_done": 30}}
            return {
                "status": "unknown_outcome",
                "request_id": pending_id,
                "capability_id": "workflow.simulate_for",
                "effect_state": "unknown",
            }

    engine = Engine(tmp_path)
    job = run_job(engine, 100)
    assert job.status == "unknown_outcome" and job.result["completed_steps"] == 30
    assert job.result["pending_chunk_steps"] == 70
    return engine, job, pending_id


def test_late_slice_credits_its_own_step_count(tmp_path, same_process):
    engine, job, pending_id = _unknown_slice_job(tmp_path)
    settled = engine.jobs.reconcile(job.id, _Observer({pending_id: _late_slice(pending_id, 40)}))
    assert settled.status == "interrupted"  # remaining steps are never resumed
    assert settled.result["completed_steps"] == 70 and settled.result["remaining_steps"] == 30
    assert settled.result["effect_state"] == "partial"


def test_late_final_slice_completes_the_job(tmp_path, same_process):
    engine, job, pending_id = _unknown_slice_job(tmp_path)
    settled = engine.jobs.reconcile(job.id, _Observer({pending_id: _late_slice(pending_id, 70)}))
    assert settled.status == "completed" and settled.result["effect_state"] == "applied"


def test_late_slice_with_impossible_count_is_rejected(tmp_path, same_process):
    engine, job, pending_id = _unknown_slice_job(tmp_path)
    with pytest.raises(ValueError, match="slice"):
        engine.jobs.reconcile(job.id, _Observer({pending_id: _late_slice(pending_id, 71)}))
