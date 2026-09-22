"""Bounded batches and consistent read batches: explicit limits, honest partial results (R5)."""
import pytest

from marvd_mcp.broker.batches import BatchPlan, BatchRunner
from marvd_mcp.broker.snapshots import (DEFAULT_READ_PLAN, MAX_READ_CALLS, collect_read_batch,
                                        refresh_read_batch)


class FakeSession:
    def __init__(self, *, failing=()):
        self.reads = []
        self.failing = set(failing)

    def read(self, workflow, kwargs=None):
        self.reads.append(workflow)
        if workflow in self.failing:
            raise ValueError("WORKFLOW_UNAVAILABLE")
        return {"workflow": workflow, "rows": [{"index": 0}]}


def test_read_batch_counts_calls_and_hands_out_copies():
    session = FakeSession()
    batch = collect_read_batch(session, workflows=("scene_info", "list_patterns"))
    assert batch.calls == 2 and session.reads == ["scene_info", "list_patterns"]
    first = batch.get("scene_info")
    first["rows"].append({"index": 99})
    assert batch.get("scene_info")["rows"] == [{"index": 0}]     # never a live mutable row
    assert batch.field_errors == {} and batch.stale == ()


def test_read_batch_records_partial_failures_instead_of_hiding_them():
    session = FakeSession(failing=("runtime_manifest",))
    batch = collect_read_batch(session, workflows=("scene_info", "runtime_manifest"))
    assert batch.field_errors == {"runtime_manifest": "ValueError"}
    assert batch.values["scene_info"]["workflow"] == "scene_info"
    assert batch.calls == 2


def test_read_budget_is_enforced_before_any_call():
    session = FakeSession()
    with pytest.raises(ValueError, match="READ_BUDGET_EXCEEDED"):
        collect_read_batch(session, workflows=tuple(f"workflow-{i}" for i in range(MAX_READ_CALLS + 1)))
    assert session.reads == []
    with pytest.raises(ValueError, match="READ_BUDGET_INVALID"):
        collect_read_batch(session, workflows=("scene_info",), max_calls=0)


def test_refresh_marks_everything_it_did_not_reread_as_stale():
    session = FakeSession()
    batch = collect_read_batch(session, workflows=DEFAULT_READ_PLAN)
    refreshed = refresh_read_batch(batch, session, workflows=("list_patterns",))
    assert refreshed.calls == 1
    assert set(refreshed.stale) == set(DEFAULT_READ_PLAN) - {"list_patterns"}
    with pytest.raises(ValueError, match="READ_BATCH_STALE"):
        refreshed.get("scene_info")
    assert refreshed.get("list_patterns")["workflow"] == "list_patterns"


def step(identifier, *, status="ok"):
    return {"id": identifier, "status": status}


def test_batch_runs_every_step_and_reports_durations():
    seen = []
    runner = BatchRunner(lambda step_, context: seen.append(step_["id"]) or {"status": "ok"})
    report = runner.run(BatchPlan("rename-fabric-save", [step("a"), step("b"), step("c")]))
    assert report["status"] == "completed" and report["completed_steps"] == 3
    assert seen == ["a", "b", "c"] and report["cancelled_at_boundary"] is False
    assert all("duration_ms" in row for row in report["steps"])


def test_cancel_is_honoured_only_between_steps():
    executed = []

    def execute(step_, context):
        executed.append(step_["id"])
        return {"status": "ok"}

    cancel_after_first = {"flag": False}

    def cancel():
        if executed and not cancel_after_first["flag"]:
            cancel_after_first["flag"] = True
            return True
        return False

    runner = BatchRunner(execute, cancel=cancel)
    report = runner.run(BatchPlan("bounded", [step("a"), step("b"), step("c")]))
    assert executed == ["a"]                              # the running step was never interrupted
    assert report["status"] == "cancelled" and report["cancelled_at_boundary"] is True
    assert report["completed_steps"] == 1


def test_compute_budget_stops_before_the_next_step():
    now = {"value": 0.0}

    def clock():
        now["value"] += 10.0
        return now["value"]

    executed = []
    runner = BatchRunner(lambda step_, context: executed.append(step_["id"]) or {"status": "ok"},
                         clock=clock)
    report = runner.run(BatchPlan("budgeted", [step("a"), step("b"), step("c")],
                                  compute_budget_seconds=25.0))
    assert report["budget_exceeded"] is True and report["status"] == "budget_exceeded"
    assert executed == ["a"]


def test_failing_step_stops_the_batch_and_keeps_partial_results():
    executed = []

    def execute(step_, context):
        executed.append(step_["id"])
        if step_["id"] == "b":
            return {"status": "failed", "reason_code": "READBACK_MISMATCH",
                    "effect_state": "partial"}
        return {"status": "ok", "effect_state": "applied"}

    report = BatchRunner(execute).run(BatchPlan("partial", [step("a"), step("b"), step("c")]))
    assert executed == ["a", "b"] and report["status"] == "failed"
    assert report["steps"][-1]["reason_code"] == "READBACK_MISMATCH"
    assert report["completed_steps"] == 1


def test_exception_inside_a_step_is_recorded_not_swallowed():
    def execute(step_, context):
        raise RuntimeError("NATIVE_UNCERTAIN")

    report = BatchRunner(execute).run(BatchPlan("raising", [step("a")]))
    assert report["status"] == "failed"
    assert report["steps"][0]["reason_code"] == "RuntimeError"


def test_batch_plan_refuses_limits_it_cannot_keep():
    with pytest.raises(ValueError, match="BATCH_STEP_LIMIT_EXCEEDED"):
        BatchPlan("too-many", [step("a"), step("b")], max_steps=1)
    with pytest.raises(ValueError, match="BATCH_NAME_REQUIRED"):
        BatchPlan("", [step("a")])
    with pytest.raises(ValueError, match="BATCH_BUDGET_INVALID"):
        BatchPlan("no-budget", [step("a")], compute_budget_seconds=0)
    with pytest.raises(ValueError, match="BATCH_STEP_LIMIT_INVALID"):
        BatchPlan("no-steps", [step("a")], max_steps=0)
