"""Offline tests for chunked simulation jobs and late-response job settlement."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

import marvd_mcp.shared.pump_protocol as pump_protocol
from marvd_mcp import simulation_jobs
from marvd_mcp.jobs import JobStore
from marvd_mcp.shared.simulation_limits import MAX_NATIVE_SIMULATION_STEPS, simulation_steps

SIMULATE = "api.utility_api.Simulate"


class _Observer:
    def __init__(self, responses=None):
        self.responses = responses or {}
        self.calls = []

    def observe(self, request_id):
        self.calls.append(request_id)
        return self.responses.get(
            request_id,
            {
                "status": "unknown_outcome",
                "request_id": request_id,
                "authenticated_response": False,
                "transport_state": "native_busy",
            },
        )


def _late(request_id, *, capability_id=SIMULATE, status="ok", result=True, **extra):
    return {
        "status": status,
        "request_id": request_id,
        "capability_id": capability_id,
        "result": result,
        "authenticated_response": True,
        "transport_state": "responded",
        **extra,
    }


def _engine(tmp_path, results):
    calls = []
    script = iter(results)

    def api_invoke(module, function, args, **kwargs):
        calls.append((module, function, list(args), kwargs))
        item = next(script)
        if isinstance(item, Exception):
            raise item
        return item

    engine = SimpleNamespace(jobs=JobStore(tmp_path / "jobs"), api_invoke=api_invoke)
    return engine, calls


def _job(engine, steps=12, chunk=5):
    job = engine.jobs.create("workflow.simulation_chunks")
    job.result = {
        "requested_steps": steps,
        "completed_steps": 0,
        "chunk_steps": chunk,
        "pid": 4242,
        "process_start_time": 9,
    }
    engine.jobs.put(job)
    return job


@pytest.fixture(autouse=True)
def _same_process(monkeypatch):
    monkeypatch.setattr(pump_protocol, "process_start_time", lambda pid: 9)


def _ok(request_id=None):
    return {
        "status": "ok",
        "result": True,
        "request_id": request_id or str(uuid.uuid4()),
        "capability_id": SIMULATE,
    }


@pytest.mark.parametrize("steps", [1, MAX_NATIVE_SIMULATION_STEPS])
def test_simulation_step_limit_accepts_small_native_calls(steps):
    assert simulation_steps([steps], {}) == steps
    assert simulation_steps((), {"arg0": steps}) == steps


@pytest.mark.parametrize(
    "args, kwargs, message",
    [
        ([11], {}, "SIMULATION_BATCH_REQUIRED"),
        ([0], {}, "SIMULATION_BATCH_REQUIRED"),
        ([True], {}, "SIMULATION_BATCH_REQUIRED"),
        ([5.0], {}, "SIMULATION_BATCH_REQUIRED"),
        ([], {}, "SIMULATION_STEP_ARGUMENT_REQUIRED"),
        ([5], {"arg0": 5}, "SIMULATION_STEP_ARGUMENT_REQUIRED"),
        ([], {"steps": 5}, "SIMULATION_STEP_ARGUMENT_REQUIRED"),
    ],
)
def test_simulation_step_limit_rejects_large_or_ambiguous_calls(args, kwargs, message):
    with pytest.raises(ValueError, match=message):
        simulation_steps(args, kwargs)


def test_chunks_run_to_completion_in_bounded_calls(tmp_path):
    engine, calls = _engine(tmp_path, [_ok(), _ok(), _ok()])
    job = _job(engine)
    simulation_jobs._run(engine, job.id, 4242, 9, 30.0)
    assert [call[2] for call in calls] == [[5], [5], [2]]
    # Draping no longer saves a hidden project checkpoint first (opt-in: checkpoint=True).
    assert [call[3]["checkpoint"] for call in calls] == [False, False, False]
    done = engine.jobs.get(job.id)
    assert done.status == "completed"
    assert done.result["completed_steps"] == 12 and done.result["effect_state"] == "applied"


def test_unknown_chunk_is_not_replayed_and_settles_from_late_response(tmp_path):
    pending_id = str(uuid.uuid4())
    unknown = {
        "status": "unknown_outcome",
        "request_id": pending_id,
        "capability_id": SIMULATE,
        "effect_state": "unknown",
        "result": None,
    }
    engine, calls = _engine(tmp_path, [_ok(), unknown])
    job = _job(engine)
    simulation_jobs._run(engine, job.id, 4242, 9, 30.0)
    assert len(calls) == 2
    stored = engine.jobs.get(job.id)
    assert stored.status == "unknown_outcome" and stored.request_id == pending_id
    assert stored.result["pending_chunk_steps"] == 5
    assert stored.result["completed_steps"] == 5

    observer = _Observer({pending_id: _late(pending_id, viewport_refresh={"ok": True})})
    settled = engine.jobs.reconcile(job.id, observer)
    assert observer.calls == [pending_id]
    assert settled.status == "interrupted"  # Remaining steps are never resumed.
    assert settled.result["completed_steps"] == 10
    assert settled.result["remaining_steps"] == 2
    assert settled.result["effect_state"] == "partial"
    assert settled.result["viewport_refresh"] == {"ok": True}
    assert len(calls) == 2


def test_late_final_chunk_completes_job(tmp_path):
    pending_id = str(uuid.uuid4())
    unknown = {"status": "unknown_outcome", "request_id": pending_id, "capability_id": SIMULATE}
    engine, _ = _engine(tmp_path, [_ok(), _ok(), unknown])
    job = _job(engine)
    simulation_jobs._run(engine, job.id, 4242, 9, 30.0)
    settled = engine.jobs.reconcile(job.id, _Observer({pending_id: _late(pending_id)}))
    assert settled.status == "completed"
    assert settled.result["completed_steps"] == 12
    assert settled.result["effect_state"] == "applied"


def test_unsettled_late_response_leaves_job_unknown(tmp_path):
    pending_id = str(uuid.uuid4())
    unknown = {"status": "unknown_outcome", "request_id": pending_id, "capability_id": SIMULATE}
    engine, _ = _engine(tmp_path, [unknown])
    job = _job(engine)
    simulation_jobs._run(engine, job.id, 4242, 9, 30.0)
    assert engine.jobs.reconcile(job.id, _Observer()).status == "unknown_outcome"


def test_failed_late_chunk_after_progress_reports_partial_effect(tmp_path):
    pending_id = str(uuid.uuid4())
    unknown = {"status": "unknown_outcome", "request_id": pending_id, "capability_id": SIMULATE}
    engine, _ = _engine(tmp_path, [_ok(), unknown])
    job = _job(engine)
    simulation_jobs._run(engine, job.id, 4242, 9, 30.0)
    late = _late(pending_id, status="precondition_failed", result=None, effect_state="none")
    settled = engine.jobs.reconcile(job.id, _Observer({pending_id: late}))
    assert settled.status == "interrupted"
    assert settled.result["completed_steps"] == 5
    assert settled.result["effect_state"] == "partial"  # The first chunk remains applied.


def test_exception_during_chunk_never_credits_previous_receipt(tmp_path):
    """Regression: a prior chunk's ok receipt must not settle an uncorrelated chunk."""
    first_id = str(uuid.uuid4())
    engine, calls = _engine(tmp_path, [_ok(first_id), RuntimeError("bridge broke")])
    job = _job(engine)
    simulation_jobs._run(engine, job.id, 4242, 9, 30.0)
    stored = engine.jobs.get(job.id)
    assert stored.status == "unknown_outcome"
    assert stored.result["pending_chunk_steps"] == 5
    assert stored.result.get("native_result") is None
    observer = _Observer({first_id: _late(first_id)})
    settled = engine.jobs.reconcile(job.id, observer)
    assert settled.status == "unknown_outcome"
    assert settled.result["completed_steps"] == 5
    assert observer.calls == []
    assert len(calls) == 2


def test_failed_chunk_after_progress_reports_partial(tmp_path):
    refused = {
        "status": "precondition_failed",
        "request_id": str(uuid.uuid4()),
        "effect_state": "none",
        "reason_code": "NATIVE_BUSY",
    }
    engine, _ = _engine(tmp_path, [_ok(), refused])
    job = _job(engine)
    simulation_jobs._run(engine, job.id, 4242, 9, 30.0)
    stored = engine.jobs.get(job.id)
    assert stored.status == "failed"
    assert stored.result["effect_state"] == "partial"
    assert stored.result["pending_chunk_steps"] == 0


def test_error_before_any_chunk_reports_no_effect(tmp_path, monkeypatch):
    engine, calls = _engine(tmp_path, [])
    job = _job(engine)

    def gone(pid):
        raise OSError("process gone")

    monkeypatch.setattr(pump_protocol, "process_start_time", gone)
    simulation_jobs._run(engine, job.id, 4242, 9, 30.0)
    stored = engine.jobs.get(job.id)
    assert stored.status == "failed" and stored.result["effect_state"] == "none"
    assert calls == []


def test_process_change_and_cancel_stop_between_calls(tmp_path, monkeypatch):
    engine, calls = _engine(tmp_path, [_ok()])
    job = _job(engine)
    engine.jobs.cancel(job.id)
    simulation_jobs._run(engine, job.id, 4242, 9, 30.0)
    assert engine.jobs.get(job.id).status == "cancelled" and calls == []

    job = _job(engine)
    monkeypatch.setattr(pump_protocol, "process_start_time", lambda pid: 10)
    simulation_jobs._run(engine, job.id, 4242, 9, 30.0)
    stored = engine.jobs.get(job.id)
    assert stored.result["reason_code"] == "SIMULATION_PROCESS_CHANGED"
    assert calls == []


def test_generic_job_reconcile_requires_matching_capability(tmp_path):
    jobs = JobStore(tmp_path / "jobs")
    job = jobs.create("api.pattern_api.MovePatternPoint")
    request_id = str(uuid.uuid4())
    jobs.complete(job.id, {"status": "unknown_outcome", "request_id": request_id})
    assert jobs.get(job.id).request_id == request_id
    wrong = _Observer({request_id: _late(request_id, capability_id="api.other.Call")})
    with pytest.raises(ValueError, match="capability"):
        jobs.reconcile(job.id, wrong)
    assert jobs.get(job.id).status == "unknown_outcome"
    right = _Observer(
        {request_id: _late(request_id, capability_id="api.pattern_api.MovePatternPoint")}
    )
    assert jobs.reconcile(job.id, right).status == "completed"
    # Terminal jobs are never observed again.
    again = _Observer()
    assert jobs.reconcile(job.id, again).status == "completed" and again.calls == []


def test_mismatched_late_request_is_rejected(tmp_path):
    jobs = JobStore(tmp_path / "jobs")
    job = jobs.create("api.pattern_api.MovePatternPoint")
    request_id = str(uuid.uuid4())
    jobs.complete(job.id, {"status": "unknown_outcome", "request_id": request_id})
    forged = _Observer({request_id: {**_late(str(uuid.uuid4())), "request_id": "other"}})
    with pytest.raises(ValueError, match="does not match"):
        jobs.reconcile(job.id, forged)


def _submit_engine(tmp_path, *, bridge=None, mode="windows_legacy"):
    jobs = JobStore(tmp_path / "jobs")
    return SimpleNamespace(
        context=SimpleNamespace(bridge=bridge, mode=mode),
        jobs=jobs,
        _dispatcher=lambda pid: SimpleNamespace(pid=4242),
    )


class _Executor:
    def __init__(self, error=None):
        self.submitted = []
        self.error = error

    def submit(self, *args):
        if self.error:
            raise self.error
        self.submitted.append(args)


@pytest.mark.parametrize(
    "kwargs, reason",
    [
        ({"steps": 0}, "SIMULATION_STEPS_INVALID"),
        ({"steps": True}, "SIMULATION_STEPS_INVALID"),
        ({"steps": 20, "chunk_steps": 11}, "SIMULATION_CHUNK_INVALID"),
        ({"steps": 20, "timeout_per_chunk": float("inf")}, "SIMULATION_TIMEOUT_INVALID"),
        ({"steps": 20, "timeout_per_chunk": 0}, "SIMULATION_TIMEOUT_INVALID"),
    ],
)
def test_submit_simulation_validates_before_creating_jobs(tmp_path, kwargs, reason):
    engine = _submit_engine(tmp_path)
    executor = _Executor()
    result = simulation_jobs.submit_simulation(engine, executor, **kwargs)
    assert result["reason_code"] == reason
    assert executor.submitted == [] and engine.jobs.list() == []


def test_submit_simulation_requires_authoring_runtime(tmp_path):
    engine = _submit_engine(tmp_path, bridge=object())
    result = simulation_jobs.submit_simulation(engine, _Executor(), steps=20)
    assert result["reason_code"] == "AUTHORING_RUNTIME_REQUIRED"


def test_submit_simulation_returns_job_and_records_process(tmp_path):
    engine = _submit_engine(tmp_path)
    executor = _Executor()
    result = simulation_jobs.submit_simulation(engine, executor, steps=20, chunk_steps=4)
    assert result["status"] == "working"
    job = engine.jobs.get(result["job"]["id"])
    assert job.result["pid"] == 4242 and job.result["process_start_time"] == 9
    assert job.result["chunk_steps"] == 4
    assert len(executor.submitted) == 1


def test_submit_simulation_shutdown_executor_fails_job(tmp_path):
    engine = _submit_engine(tmp_path)
    result = simulation_jobs.submit_simulation(
        engine, _Executor(RuntimeError("cannot schedule new futures")), steps=20
    )
    assert result["status"] == "precondition_failed"
    assert [job["status"] for job in engine.jobs.list()] == ["failed"]
