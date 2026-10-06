"""md_api_batch: many native calls in one dispatch, validated like md_api_invoke."""

from __future__ import annotations

import pytest

from marvd_mcp.bootstrap import create_offline_runtime
from marvd_mcp.engine import Engine
from marvd_mcp.shared import authoring_batch


def fake_invoke(log):
    counter = {"n": 0}

    def invoke(operation):
        log.append(operation)
        if operation["function"] == "Boom":
            raise RuntimeError("native failure")
        if operation["function"] == "CreatePatternWithPoints":
            counter["n"] += 1
            return counter["n"] - 1
        if operation["function"] == "AddSeamlinePairGroup":
            return operation["args"][0] != operation["args"][2]
        return {"echo": operation["args"]}

    return invoke


def test_refs_chain_results_into_later_calls():
    log = []
    calls = [
        {
            "id": "a",
            "module": "pattern_api",
            "function": "CreatePatternWithPoints",
            "args": [[[0, 0, 0]]],
        },
        {
            "id": "b",
            "module": "pattern_api",
            "function": "CreatePatternWithPoints",
            "args": [[[0, 0, 0]]],
        },
        {"module": "pattern_api", "function": "SetPatternPieceName", "args": [{"$ref": "b"}, "B"]},
        {
            "module": "pattern_api",
            "function": "AddSeamlinePairGroup",
            "args": [{"$ref": "a"}, 1, {"$ref": "b"}, 3, True, False],
            "expect": True,
        },
    ]
    out = authoring_batch.execute({"calls": calls}, fake_invoke(log), lambda v: v)
    assert out["status"] == "ok" and out["succeeded"] == 4
    assert log[2]["args"] == [1, "B"] and log[3]["args"][:4] == [0, 1, 1, 3]


def test_failed_expectation_stops_and_reports():
    log = []
    calls = [
        {"id": "a", "module": "pattern_api", "function": "CreatePatternWithPoints", "args": [[]]},
        {"module": "pattern_api", "function": "GetPatternCount", "expect": {"type": "int"}},
        {"module": "pattern_api", "function": "SetPatternPieceName", "args": [0, "never"]},
    ]
    out = authoring_batch.execute({"calls": calls}, fake_invoke(log), lambda v: v)
    assert out["status"] == "failed" and out["failed_at"] == 1 and len(log) == 2
    assert "expectation failed" in out["results"][1]["error"]


def test_self_sewing_through_refs_is_refused_in_process():
    """Refs are compared after resolution: two refs to one pattern/line never reach MD."""
    log = []
    calls = [
        {"id": "a", "module": "pattern_api", "function": "CreatePatternWithPoints", "args": [[]]},
        {"id": "b", "module": "pattern_api", "function": "GetPatternCount"},
        {
            "module": "pattern_api",
            "function": "AddSeamlinePairGroup",
            "args": [{"$ref": "a"}, 1, {"$ref": "a"}, 1, True, False],
        },
    ]
    out = authoring_batch.execute({"calls": calls}, fake_invoke(log), lambda v: v)
    assert out["status"] == "failed" and out["failed_at"] == 2
    assert "MODAL_HAZARD" in out["results"][2]["error"] and len(log) == 2


def test_native_started_is_exact():
    calls = [{"module": "pattern_api", "function": "F", "args": [{"$ref": "missing"}]}]
    out = authoring_batch.execute({"calls": calls}, fake_invoke([]), lambda v: v)
    assert out["status"] == "failed" and out["native_started"] is False
    calls = [{"module": "pattern_api", "function": "GetPatternCount"}]
    assert authoring_batch.execute({"calls": calls}, fake_invoke([]), lambda v: v)[
        "native_started"
    ] is True


def test_time_budget_slices_and_continues_with_carried_refs():
    log = []
    ticks = iter(range(0, 10_000, 40))  # every clock() call advances 40 ms

    def clock():
        return next(ticks) / 1000

    calls = [
        {"id": "a", "module": "pattern_api", "function": "CreatePatternWithPoints", "args": [[]]},
        {"id": "b", "module": "pattern_api", "function": "CreatePatternWithPoints", "args": [[]]},
        {"module": "pattern_api", "function": "SetPatternPieceName", "args": [{"$ref": "a"}, "A"]},
        {"module": "pattern_api", "function": "SetPatternPieceName", "args": [{"$ref": "b"}, "B"]},
    ]
    invoke = fake_invoke(log)  # one native session across both dispatches
    first = authoring_batch.execute(
        {"calls": calls, "budget_ms": 100}, invoke, lambda v: v, clock=clock
    )
    assert first["status"] == "partial" and 0 < first["next_index"] < 4
    assert set(first["carry"]) <= {"a", "b"}
    rest = authoring_batch.execute(
        {"calls": calls, "start": first["next_index"], "seed": first["carry"]},
        invoke,
        lambda v: v,
    )
    assert rest["status"] == "ok" and first["executed"] + rest["executed"] == 4
    assert [entry["args"] for entry in log if entry["function"] == "SetPatternPieceName"] == [
        [0, "A"],
        [1, "B"],
    ]


def test_slice_never_breaks_on_a_non_json_value_still_referenced():
    ticks = iter(range(0, 10_000, 500))

    def invoke(operation):
        return object() if operation["function"] == "Opaque" else True

    calls = [
        {"id": "o", "module": "pattern_api", "function": "Opaque"},
        {"module": "pattern_api", "function": "Use", "args": [{"$ref": "o"}]},
    ]
    out = authoring_batch.execute(
        {"calls": calls, "budget_ms": 100}, invoke, repr, clock=lambda: next(ticks) / 1000
    )
    assert out["status"] == "ok" and out["executed"] == 2


def test_continue_on_error_and_errors_only_output():
    log = []
    calls = [
        {"module": "utility_api", "function": "Boom"},
        {"module": "pattern_api", "function": "X"},
    ]
    out = authoring_batch.execute(
        {"calls": calls, "stop_on_error": False, "return_values": "errors"},
        fake_invoke(log),
        lambda v: v,
    )
    assert len(log) == 2 and out["failed_at"] == 0 and [r["id"] for r in out["results"]] == ["0"]


@pytest.mark.parametrize(
    "calls",
    [
        [],
        [{"module": "pattern_api"}] * 0,
        [{"id": "x", "module": "a", "function": "b"}] * 2,
        [{"module": "pattern_api", "function": "F", "oops": 1}],
    ],
)
def test_structural_validation(calls):
    with pytest.raises(ValueError):
        authoring_batch.validate(calls)


class FakeDispatcher:
    pid = 4242

    def __init__(self):
        self.operations = []

    def submit(self, operation, risk, **kwargs):
        self.operations.append((operation, risk))
        return {"status": "ok", "result": {"status": "ok", "results": []}}


@pytest.fixture
def engine(tmp_path, monkeypatch):
    engine = Engine(create_offline_runtime(state_root=tmp_path))
    engine.context.mode = "windows_legacy"
    dispatcher = FakeDispatcher()
    monkeypatch.setattr(engine, "_dispatcher", lambda pid: dispatcher)
    engine.fake = dispatcher
    return engine


def test_batch_is_one_dispatch(engine):
    calls = [
        {"id": "p", "module": "pattern_api", "function": "GetPatternCount"},
        {"module": "pattern_api", "function": "SetPatternPieceName", "args": [0, "A"]},
    ]
    result = engine.api_batch(calls)
    assert result["status"] == "ok" and len(engine.fake.operations) == 1
    operation, risk = engine.fake.operations[0]
    assert operation.workflow == "api_batch" and risk.value == "mutating"


@pytest.mark.parametrize(
    ("call", "needle"),
    [
        ({"module": "utility_api", "function": "Simulate", "args": [5]}, "md_simulation_run"),
        (
            {
                "module": "pattern_api",
                "function": "AddSeamlinePairGroup",
                "args": [1, 2, 1, 2, True, False],
            },
            "MODAL_HAZARD",
        ),
        (
            {"module": "export_api", "function": "ExportPatternJSON", "args": ["C:/x.json"]},
            "pattern_api",
        ),
        ({"module": "rest_api", "function": "Anything"}, "allow-listed"),
    ],
)
def test_batch_refuses_bad_calls_before_dispatch(engine, call, needle):
    result = engine.api_batch([call])
    assert result["status"] == "precondition_failed" and needle in result["error"]
    assert engine.fake.operations == []


def test_output_calls_refuse_refs_so_the_path_policy_cannot_be_bypassed(engine):
    calls = [
        {"id": "p", "module": "utility_api", "function": "GetProjectFilePathW"},
        {"module": "export_api", "function": "ExportZPrjW", "args": [{"$ref": "p"}]},
    ]
    result = engine.api_batch(calls)
    assert result["status"] == "precondition_failed" and "$ref" in result["error"]
    assert engine.fake.operations == []


class SlicingDispatcher(FakeDispatcher):
    def submit(self, operation, risk, **kwargs):
        self.operations.append((operation, risk))
        start = operation.kwargs.get("start", 0)
        if start == 0:
            return {
                "status": "ok",
                "result": {
                    "status": "partial", "total": 3, "start": 0, "executed": 2,
                    "succeeded": 2, "failed_at": None, "native_started": True,
                    "results": [{"id": "a", "ok": True}, {"id": "1", "ok": True}],
                    "elapsed_ms": 3000.0, "next_index": 2, "carry": {"a": 7},
                },
            }
        return {
            "status": "ok",
            "result": {
                "status": "ok", "total": 3, "start": 2, "executed": 1, "succeeded": 1,
                "failed_at": None, "native_started": True,
                "results": [{"id": "2", "ok": True}], "elapsed_ms": 5.0,
            },
        }


def test_engine_continues_partial_slices_and_merges_reports(engine, monkeypatch):
    dispatcher = SlicingDispatcher()
    monkeypatch.setattr(engine, "_dispatcher", lambda pid: dispatcher)
    calls = [
        {"id": "a", "module": "pattern_api", "function": "GetPatternCount"},
        {"module": "pattern_api", "function": "GetPatternCount"},
        {"module": "pattern_api", "function": "SetPatternPieceName", "args": [{"$ref": "a"}, "A"]},
    ]
    result = engine.api_batch(calls)
    batch = result["result"]
    assert result["status"] == "ok" and batch["status"] == "ok" and batch["slices"] == 2
    assert batch["executed"] == 3 and [r["id"] for r in batch["results"]] == ["a", "1", "2"]
    second = dispatcher.operations[1][0].kwargs
    assert second["start"] == 2 and second["seed"] == {"a": 7}


def test_destructive_batch_needs_one_confirmation(engine):
    calls = [{"module": "pattern_api", "function": "DeletePatternPiece", "args": [0]}]
    first = engine.api_batch(calls)
    assert first["status"] == "input_required" and engine.fake.operations == []
    second = engine.api_batch(calls, confirmation_token=first["confirmation_token"])
    assert second["status"] == "ok" and len(engine.fake.operations) == 1
