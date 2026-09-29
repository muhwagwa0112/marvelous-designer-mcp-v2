"""The broker (not a client) runs a sealed edit plan and a bounded read batch (R5)."""

from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from types import SimpleNamespace
from uuid import uuid4

import pytest

from marvd_mcp.broker import JobStore
from marvd_mcp.broker.worker import JobWorker, plan_runner, read_runner
from marvd_mcp.scene import ObservedSnapshot
from marvd_mcp.shared.codec import digest


class ScriptedBackend:
    """Same scripted seam the sealed-plan tests use: no MD, no native, no evidence claim."""

    evidence_origin = "scripted"

    def __init__(self):
        self.document_id = str(uuid4())
        self.state = {
            "document_id": self.document_id,
            "topology_epoch": 0,
            "patterns": [
                {
                    "ref": "front",
                    "index": 0,
                    "name": "Front",
                    "fabric_index": 0,
                    "topology_epoch": 0,
                    "resolution": "resolved",
                    "field_errors": {},
                }
            ],
            "fabrics": [
                {
                    "ref": "silk",
                    "index": 1,
                    "name": "Silk",
                    "topology_epoch": 0,
                    "resolution": "resolved",
                }
            ],
        }
        self.checkpoints = 0
        self.calls = []
        self.blockers = []
        self.reads = []
        self.unknown_step = False

    def new_id(self):
        return str(uuid4())

    def inspect(self):
        return ObservedSnapshot(deepcopy(self.state), self)

    def plan_blockers(self, intent):
        return list(self.blockers)

    def approval_scope(self, intent, snapshot):
        return {
            "intent": intent["plan_sha256"],
            "snapshot": digest(snapshot),
            "document_id": self.document_id,
        }

    def authorize(self, scope):
        if scope["document_id"] != self.document_id:
            raise ValueError("APPROVAL_STALE")

    @contextmanager
    def writer(self, record):
        yield

    def checkpoint(self, record):
        self.checkpoints += 1
        return {"valid": True, "fixture_only": True}

    def _pattern(self, reference):
        rows = [row for row in self.state["patterns"] if row["ref"] == reference]
        if len(rows) != 1:
            raise ValueError("PATTERN_REF_UNRESOLVED")
        return rows[0]

    def inspect_target(self, reference):
        return deepcopy(self._pattern(reference))

    def inspect_fabric(self, reference):
        return deepcopy(self.state["fabrics"][0])

    def execute_step(self, step, snapshot):
        self.calls.append(deepcopy(step))
        if self.unknown_step:
            return {
                "api_outcome": "unknown",
                "effect_state": "unknown",
                "reason_code": "NATIVE_UNCERTAIN",
            }
        action = step["action"]
        row = self._pattern(action["pattern_ref"])
        if action["kind"] == "rename":
            row["name"] = action["name"]
        else:
            row["fabric_index"] = 1
        return {"api_outcome": "success", "effect_state": "applied", "evidence_origin": "scripted"}

    def save_copy(self, path):
        return {"valid": True, "fixture_only": True, "path": path}

    def read(self, workflow, kwargs=None):
        self.reads.append(workflow)
        values = {
            "scene_info": {"project_path": "D:/fixture/current.zprj"},
            "runtime_manifest": {"md_build": "synthetic"},
            "list_patterns": [{"index": 0, "name": self.state["patterns"][0]["name"]}],
            "list_fabrics": [{"index": 1, "name": "Silk"}],
        }
        if workflow not in values:
            raise ValueError("WORKFLOW_UNAVAILABLE")
        return deepcopy(values[workflow])


def edits():
    return [
        {"kind": "rename", "pattern_ref": "front", "name": "Bodice"},
        {
            "kind": "assign_fabric",
            "pattern_ref": "front",
            "fabric_ref": "silk",
            "scope": "current_colorway",
        },
    ]


@pytest.fixture
def wired(tmp_path, monkeypatch):
    backend = ScriptedBackend()
    contexts = []

    class JobContext:
        def __init__(self, value):
            self.value = value

        def __enter__(self):
            contexts.append(self.value)
            return self

        def __exit__(self, *exc):
            return None

    bridge = SimpleNamespace(
        root=tmp_path / "state",
        secret=b"s" * 32,
        session=lambda pid=None: backend,
        job=lambda value: JobContext(value),
        contexts=contexts,
    )
    runtime = SimpleNamespace(bridge=bridge, closed=False)

    def fake_runtime(deployment, **kwargs):
        runtime.closed = False
        return runtime

    def close():
        runtime.closed = True

    runtime.close = close
    monkeypatch.setattr("marvd_mcp.bootstrap.create_v3_runtime", fake_runtime)
    return backend, bridge, runtime


def plan_job(**request_overrides):
    request = {
        "deployment": "D:/fixture/deployment.json",
        "pid": 4242,
        "edits": edits(),
        "output_path": "D:/fixture/result.zprj",
        **request_overrides,
    }
    return {"job_id": str(uuid4()), "kind": "domain.plan", "request": request}


def test_plan_job_runs_rename_fabric_and_save_in_one_session(wired):
    backend, bridge, runtime = wired
    result = plan_runner(plan_job())
    assert result["status"] == "ok" and result["plan_status"] == "completed"
    assert (
        result["completed_steps"] == ["rename", "assign_fabric"]
        or len(result["completed_steps"]) == 2
    )
    assert backend.state["patterns"][0]["name"] == "Bodice"
    assert backend.state["patterns"][0]["fabric_index"] == 1
    assert backend.checkpoints == 1 and len(backend.calls) == 2
    assert result["checkpoint_recorded"] is True
    assert result["save_result"]["valid"] is True
    assert runtime.closed is True  # the broker closes its own runtime
    assert (bridge.root / "plans").is_dir()  # the sealed plan lives under the state root


def test_plan_job_resolves_index_intents_inside_its_own_snapshot(wired):
    """The client submits intents, not refs: the job resolves them against its own observation."""
    backend, _, _ = wired
    intents = [
        {"kind": "rename", "pattern_index": 0, "name": "Bodice"},
        {
            "kind": "assign_fabric",
            "pattern_index": 0,
            "fabric_index": 1,
            "scope": "current_colorway",
        },
    ]
    result = plan_runner(plan_job(edits=intents))
    assert result["status"] == "ok" and result["plan_status"] == "completed"
    assert backend.state["patterns"][0]["name"] == "Bodice"
    assert backend.state["patterns"][0]["fabric_index"] == 1
    assert len(backend.calls) == 2


def test_unresolvable_edit_intent_is_refused_not_guessed(wired):
    backend, _, _ = wired
    with pytest.raises(ValueError, match="EDIT_TARGET_UNRESOLVED"):
        plan_runner(plan_job(edits=[{"kind": "rename", "pattern_index": 7, "name": "Nowhere"}]))
    assert backend.calls == []


def test_cancel_before_native_work_leaves_the_document_untouched(wired):
    """The broker's cancel flag is honoured at the boundary, not in the middle of a step."""
    backend, _, _ = wired
    job = plan_job()
    job["cancel"] = lambda: True
    result = plan_runner(job)
    # Cancelled before any native step: a cancellation with no effect, never a failure (06.2).
    assert result["status"] == "cancelled" and result["plan_status"] == "cancelled"
    assert result["partial"] is False and result["completed_steps"] == []
    assert result["reason_code"] == "CANCEL_BEFORE_NATIVE"
    assert backend.calls == [] and backend.checkpoints == 0


def test_cancel_during_the_plan_stops_at_the_next_step_boundary(wired):
    backend, _, _ = wired
    state = {"cancel": False}
    original = backend.execute_step

    def execute(step, snapshot):
        outcome = original(step, snapshot)
        state["cancel"] = True  # the operator cancels while the first step runs
        return outcome

    backend.execute_step = execute
    job = plan_job()
    job["cancel"] = lambda: state["cancel"]
    result = plan_runner(job)
    assert result["plan_status"] == "cancelled"
    assert result["status"] == "cancelled" and result["partial"] is True
    # The running step completed; the next never started.
    assert len(backend.calls) == 1
    # What did land is retained, not rolled back silently.
    assert result["effect_state"] == "partial"
    assert result["completed_steps"]  # the finished step is preserved, not collapsed
    assert backend.state["patterns"][0]["name"] == "Bodice"
    assert backend.state["patterns"][0]["fabric_index"] == 0


def test_unresolvable_fabric_intent_is_refused_not_guessed(wired):
    backend, _, _ = wired
    with pytest.raises(ValueError, match="EDIT_FABRIC_UNRESOLVED"):
        plan_runner(
            plan_job(
                edits=[{"kind": "assign_fabric", "pattern_index": 0, "fabric_name": "Missing"}]
            )
        )
    assert backend.calls == []


def test_plan_job_reports_blockers_without_touching_native(wired):
    backend, _, _ = wired
    backend.blockers = ["MOTION_FIXTURE_REQUIRED"]
    result = plan_runner(plan_job())
    assert result["status"] == "blocked" and result["reason_code"] == "PLAN_BLOCKED"
    assert result["blockers"] == ["MOTION_FIXTURE_REQUIRED"]
    assert backend.calls == [] and backend.checkpoints == 0


def test_plan_job_keeps_an_unknown_native_outcome_unknown(wired):
    backend, _, _ = wired
    backend.unknown_step = True
    result = plan_runner(plan_job())
    assert result["status"] == "unknown"
    assert result["plan_status"] == "unknown_outcome"
    assert result["completed_steps"] == []
    assert backend.checkpoints == 1


def test_read_job_collects_one_bounded_batch(wired):
    backend, _, _ = wired
    result = read_runner(
        {
            "job_id": str(uuid4()),
            "kind": "domain.read",
            "request": {
                "deployment": "D:/fixture/deployment.json",
                "pid": 1,
                "workflows": ["scene_info", "list_patterns", "missing"],
            },
        }
    )
    # A partly read batch is a partial observation, never a quiet ok (06.3).
    assert result["status"] == "partial" and result["calls"] == 3
    assert result["values"]["scene_info"]["project_path"] == "D:/fixture/current.zprj"
    assert result["field_errors"]["missing"] == {
        "reason_code": "WORKFLOW_UNAVAILABLE",
        "error_type": "ValueError",
        "must_stop": False,
    }
    assert result["counts"] == {"requested": 3, "completed": 2, "failed": 1, "not_attempted": 0}
    assert backend.reads == ["scene_info", "list_patterns", "missing"]
    assert [step["id"] for step in result["steps"]] == ["scene_info", "list_patterns", "missing"]
    assert result["steps"][2]["detail"]["error"] == "WORKFLOW_UNAVAILABLE"
    assert result["steps"][2]["detail"]["error_type"] == "ValueError"
    assert result["budget_exceeded"] is False and result["partial"] is True


def test_read_job_states_its_compute_budget(wired):
    backend, _, _ = wired
    ticks = iter([0.0, 100.0, 200.0, 300.0])
    result = read_runner(
        {
            "job_id": str(uuid4()),
            "kind": "domain.read",
            "clock": lambda: next(ticks),
            "request": {
                "deployment": "D:/fixture/deployment.json",
                "pid": 1,
                "workflows": ["scene_info", "list_patterns"],
                "compute_budget_seconds": 50.0,
            },
        }
    )
    assert result["budget_exceeded"] is True
    assert result["status"] == "failed" and result["reason_code"] == "READ_BUDGET_EXCEEDED"
    assert backend.reads == []


def test_read_job_cancel_is_reported_at_the_boundary(wired):
    backend, _, _ = wired
    result = read_runner(
        {
            "job_id": str(uuid4()),
            "kind": "domain.read",
            "cancel": lambda: True,
            "request": {
                "deployment": "D:/fixture/deployment.json",
                "pid": 1,
                "workflows": ["scene_info"],
            },
        }
    )
    assert result["status"] == "cancelled" and result["reason_code"] == "CANCEL_AT_BOUNDARY"
    assert result["calls"] == 0 and backend.reads == []


def test_reader_refuses_more_workflows_than_the_read_budget(wired):
    backend, _, _ = wired
    result = read_runner(
        {
            "job_id": str(uuid4()),
            "kind": "domain.read",
            "request": {
                "deployment": "D:/fixture/deployment.json",
                "pid": 1,
                "workflows": [f"workflow-{index}" for index in range(20)],
            },
        }
    )
    assert result["status"] == "failed" and result["reason_code"] == "READ_BUDGET_EXCEEDED"
    assert backend.reads == []


def test_read_job_that_reads_nothing_is_a_failure_not_a_quiet_success(wired):
    backend, _, _ = wired

    def broken(workflow, kwargs=None):
        raise ValueError("WORKFLOW_UNAVAILABLE")

    backend.read = broken
    result = read_runner(
        {
            "job_id": str(uuid4()),
            "kind": "domain.read",
            "request": {
                "deployment": "D:/fixture/deployment.json",
                "pid": 1,
                "workflows": ["scene_info", "list_patterns"],
            },
        }
    )
    assert result["status"] == "failed" and result["reason_code"] == "READ_BATCH_FAILED"
    assert sorted(result["field_errors"]) == ["list_patterns", "scene_info"]


def test_worker_marks_a_failed_result_as_a_failed_job(tmp_path, wired):
    backend, _, _ = wired

    def broken(workflow, kwargs=None):
        raise ValueError("WORKFLOW_UNAVAILABLE")

    backend.read = broken
    store = JobStore(tmp_path / "broker")
    submitted = store.submit(
        "domain.read",
        {"deployment": "D:/fixture/deployment.json", "pid": 1, "workflows": ["scene_info"]},
    )
    settled = JobWorker(store).run_once()
    assert settled["job_id"] == submitted["job_id"]
    assert settled["state"] == "failed"
    assert settled["result"]["reason_code"] == "READ_BATCH_FAILED"


def test_worker_settles_a_plan_job_with_the_real_status(tmp_path, wired, grant_mutation):
    store = JobStore(tmp_path / "broker")
    submitted = store.submit("domain.plan", grant_mutation(store, plan_job()["request"]))
    settled = JobWorker(store).run_once()
    assert settled["job_id"] == submitted["job_id"]
    assert settled["state"] == "completed"
    assert settled["result"]["plan_status"] == "completed"
    kinds = [row["kind"] for row in store.events(submitted["job_id"])]
    assert kinds == ["submitted", "started", "state"]


def test_unknown_plan_outcome_is_not_reported_as_completed(tmp_path, wired, grant_mutation):
    backend, _, _ = wired
    backend.unknown_step = True
    store = JobStore(tmp_path / "broker")
    store.submit("domain.plan", grant_mutation(store, plan_job()["request"]))
    settled = JobWorker(store).run_once()
    assert settled["state"] == "unknown"
    assert settled["result"]["reason_code"] == "NATIVE_UNCERTAIN"


def test_cd040_an_unknown_runner_status_is_never_completed(tmp_path):
    """No default-to-completed path: an unrecognized status becomes unknown (06.2)."""
    from marvd_mcp.broker.worker import classify_job_result

    assert classify_job_result({"status": "new_typo"})["state"] == "unknown"
    assert (
        classify_job_result({"status": "new_typo"})["reason_code"]
        == "WORKER_STATUS_UNRECOGNIZED:new_typo"
    )
    assert classify_job_result({})["state"] == "unknown"
    assert classify_job_result(None)["state"] == "unknown"  # non-object result
    assert classify_job_result(None, exception=RuntimeError("x"))["state"] == "unknown"
    assert (
        classify_job_result({"status": "ok", "postcondition_state": "failed"})["state"] == "unknown"
    )
    assert classify_job_result({"status": "ok"})["state"] == "completed"
    store = JobStore(tmp_path)
    job = store.submit("domain.read", {})
    settled = JobWorker(store, runner=lambda payload: {"status": "new_typo"}).run_once()
    assert settled["state"] == "unknown"
    assert store.status(job["job_id"])["state"] == "unknown"
    assert (
        store.events(job["job_id"])[-1]["detail"]["detail"]["classification"]
        == "unrecognized_status"
    )


def test_cd043_a_transport_failure_ends_the_read_batch_with_no_further_calls(wired):
    backend, _, _ = wired
    original = backend.read

    def flaky(workflow, kwargs=None):
        if workflow == "list_patterns":
            backend.reads.append(workflow)
            raise RuntimeError("REQUEST_UNCERTAIN")
        return original(workflow, kwargs)

    backend.read = flaky
    result = read_runner(
        {
            "job_id": str(uuid4()),
            "kind": "domain.read",
            "request": {
                "deployment": "D:/fixture/deployment.json",
                "pid": 1,
                "workflows": ["scene_info", "list_patterns", "list_fabrics"],
            },
        }
    )
    assert result["status"] == "unknown"
    assert result["reason_code"] == "READ_STOPPED_AFTER_TRANSPORT_FAILURE"
    assert backend.reads == ["scene_info", "list_patterns"]  # no native call after the stop
    assert result["counts"] == {"requested": 3, "completed": 1, "failed": 1, "not_attempted": 1}
    assert result["not_attempted_after_transport_failure"] == ["list_fabrics"]
    assert result["values"]["scene_info"]["project_path"] == "D:/fixture/current.zprj"


def test_cd044_a_client_flag_never_widens_broker_authority(tmp_path, monkeypatch):
    """allow_local_edits is deprecated: it is a validation error, not extra authority (06.1)."""
    from marvd_mcp.broker.worker import mutation_allowed

    assert mutation_allowed({}) is False
    assert mutation_allowed({"policy": {"mutation": True}}) is False  # no owned fixture
    assert mutation_allowed({"policy": {"mutation": True, "fixture_ref": "own-1"}}) is True
    store = JobStore(tmp_path)
    job = store.submit("domain.recipe", {"allow_local_edits": True})
    settled = JobWorker(store).run_once()
    assert settled["state"] == "failed"
    assert settled["result"]["reason_code"] == "DEPRECATED_AUTHORITY_FIELD"
    assert store.events(job["job_id"])[-1]["detail"]["detail"]["reason"] == "policy_denied"
