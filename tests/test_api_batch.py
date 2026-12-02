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
    log = []
    with pytest.raises(ValueError, match="earlier call"):
        authoring_batch.execute({"calls": calls}, fake_invoke(log), lambda v: v)
    assert log == []
    calls = [{"module": "pattern_api", "function": "GetPatternCount"}]
    assert (
        authoring_batch.execute({"calls": calls}, fake_invoke([]), lambda v: v)["native_started"]
        is True
    )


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


def test_slice_stops_when_an_opaque_continuation_cannot_be_serialized():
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
    assert out["status"] == "failed" and out["executed"] == 1
    assert out["reason_code"] == "OPAQUE_CONTINUATION_UNSUPPORTED"


def test_continue_on_error_and_errors_only_output():
    log = []
    calls = [
        {"module": "pattern_api", "function": "GetPatternCount", "expect": {"type": "int"}},
        {"module": "pattern_api", "function": "X"},
    ]
    out = authoring_batch.execute(
        {"calls": calls, "stop_on_error": False, "return_values": "errors"},
        fake_invoke(log),
        lambda v: v,
    )
    assert len(log) == 2 and out["failed_at"] == 0 and [r["id"] for r in out["results"]] == ["0"]


@pytest.mark.parametrize("entered,expected", [(False, "failed"), (True, "unknown_outcome")])
def test_batch_native_entry_hint_distinguishes_rejection_from_unknown(entered, expected):
    calls = [{"module": "pattern_api", "function": "F"}]

    def invoke(operation):
        error = RuntimeError("preflight rejection" if not entered else "response lost")
        error.native_started = entered
        raise error

    out = authoring_batch.execute({"calls": calls}, invoke, lambda value: value)
    assert out["status"] == expected and out["native_started"] is entered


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


@pytest.mark.parametrize(
    "bad",
    [
        {"id": ""},
        {"id": 1},
        {"args": [{"$ref": "later"}]},
        {"args": [{"$ref": "first"}]},
        {"args": [{"$ref": "earlier", "extra": 1}]},
        {"args": [{"$ref": "earlier", "key": True}]},
        {"args": [float("nan")]},
        {"kwargs": {"value": float("inf")}},
        {"expect": {}},
        {"expect": {"mim": 0}},
        {"expect": {"type": "missing"}},
        {"expect": {"type": "str", "min": 0}},
        {"expect": {"min": True}},
        {"expect": {"min": float("inf")}},
    ],
)
def test_preflight_rejects_invalid_graph_and_expectations_before_native(bad):
    log = []
    calls = [
        {"id": "earlier", "module": "pattern_api", "function": "F"},
        {"id": "first", "module": "pattern_api", "function": "F", **bad},
        {"id": "later", "module": "pattern_api", "function": "F"},
    ]
    with pytest.raises(ValueError):
        authoring_batch.execute({"calls": calls}, fake_invoke(log), lambda v: v)
    assert log == []


@pytest.mark.parametrize(
    "expect,value,accepted",
    [
        ({"type": "int", "min": 0}, -1, False),
        ({"type": "int", "min": 0, "not": 1}, 1, False),
        ({"type": "int", "min": 0, "not": 1}, 2, True),
        ({"type": "float", "min": 0}, True, False),
        ({"type": "int"}, True, False),
        ({"type": "float"}, float("nan"), False),
        ({"equals": {"answer": 1}}, {"answer": True}, False),
        ({"equals": {"answer": 1}}, {"answer": 1}, True),
        (True, 1, False),
    ],
)
def test_expectation_conditions_are_conjunctive_and_json_typed(expect, value, accepted):
    assert authoring_batch._check(expect, value) is accepted


@pytest.mark.parametrize("seed", [{"a": float("nan")}, {"later": 1}, {}])
def test_invalid_continuation_seed_never_enters_native(seed):
    calls = [
        {"id": "a", "module": "pattern_api", "function": "F"},
        {"module": "pattern_api", "function": "F", "args": [{"$ref": "a"}]},
    ]
    log = []
    with pytest.raises(ValueError):
        authoring_batch.execute(
            {"calls": calls, "start": 1, "seed": seed}, fake_invoke(log), lambda v: v
        )
    assert log == []


@pytest.mark.parametrize(
    "rule,value,status,reason",
    [
        ("BooleanSuccess", False, "failed", "API_REPORTED_FAILURE"),
        ("NonNegativeIndex", -1, "failed", "INVALID_RETURN_INDEX"),
        ("ZeroSuccess", 0, "ok", None),
        ("ZeroSuccess", 1, "failed", "API_REPORTED_FAILURE"),
        ("VoidReadback", None, "unknown_outcome", "READBACK_REQUIRED"),
    ],
)
def test_native_return_contract_is_independent_of_expect(rule, value, status, reason):
    from marvd_mcp.contracts.return_rules import evaluate_api_return

    log = []

    def invoke(operation):
        log.append(operation)
        return value

    calls = [
        {"id": "a", "module": "pattern_api", "function": "F", "expect": value},
        {"module": "pattern_api", "function": "NeverAfterFailure"},
    ]
    out = authoring_batch.execute(
        {"calls": calls},
        invoke,
        lambda v: v,
        return_contracts={"a": rule},
        evaluate_return=evaluate_api_return,
    )
    assert out["status"] == status
    if reason:
        assert out["results"][0]["reason_code"] == reason and len(log) == 1
    if status == "unknown_outcome":
        assert out["effect_state"] == "unknown"


def test_return_rule_resolution_requires_exact_code_owned_native_signature():
    from marvd_mcp.shared.api_returns import resolve_return_contract

    assert (
        resolve_return_contract("fabric_api", "AddFabric", "AddFabric(arg0: str) -> int\n")
        == "NonNegativeIndex"
    )
    assert (
        resolve_return_contract("fabric_api", "AddFabric", "AddFabric(arg0: str) -> bool\n")
        == "Unresolved"
    )
    assert (
        resolve_return_contract("fabric_api", "Unknown", "Unknown(arg0: str) -> bool\n")
        == "Unresolved"
    )


@pytest.mark.parametrize(
    "observed,expected_status", [("Front", "ok"), ("Other", "unknown_outcome")]
)
def test_void_setter_only_completes_with_exact_getter_readback(observed, expected_status):
    from types import SimpleNamespace

    from marvd_mcp.shared.api_returns import evaluate_api_return, verify_void_return

    def getter(index):
        return observed

    getter.__doc__ = "GetPatternPieceName(arg0: int) -> str"
    module = SimpleNamespace(GetPatternPieceName=getter)
    calls = [{"module": "pattern_api", "function": "SetPatternPieceName", "args": [0, "Front"]}]
    read_calls = []

    def read(operation):
        read_calls.append(operation)
        return observed

    out = authoring_batch.execute(
        {"calls": calls},
        lambda op: None,
        lambda value: value,
        return_contracts={"0": "VoidReadback"},
        evaluate_return=evaluate_api_return,
        verify_return=lambda op, value, rule: verify_void_return(
            op, value, rule, lambda name: module, read
        ),
    )
    assert out["status"] == expected_status
    assert read_calls == [
        {"module": "pattern_api", "function": "GetPatternPieceName", "args": [0], "kwargs": {}}
    ]
    assert out["results"][0]["postcondition"]["state"] == (
        "passed" if expected_status == "ok" else "failed"
    )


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
                    "status": "partial",
                    "total": 3,
                    "start": 0,
                    "executed": 2,
                    "succeeded": 2,
                    "failed_at": None,
                    "native_started": True,
                    "results": [{"id": "a", "ok": True}, {"id": "1", "ok": True}],
                    "elapsed_ms": 3000.0,
                    "next_index": 2,
                    "carry": {"a": 7},
                },
            }
        return {
            "status": "ok",
            "result": {
                "status": "ok",
                "total": 3,
                "start": 2,
                "executed": 1,
                "succeeded": 1,
                "failed_at": None,
                "native_started": True,
                "results": [{"id": "2", "ok": True}],
                "elapsed_ms": 5.0,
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
    first = engine.api_batch(calls, checkpoint=False)
    assert first["status"] == "input_required" and engine.fake.operations == []
    second = engine.api_batch(
        calls, checkpoint=False, confirmation_token=first["confirmation_token"]
    )
    assert second["status"] == "ok" and len(engine.fake.operations) == 1


@pytest.mark.parametrize(
    "observed,passed", [((0, 0), True), ([0, 1], False), ((False, 0), False), (None, False)]
)
def test_simulation_quality_uses_global_exact_tuple_readback(observed, passed):
    from types import SimpleNamespace

    from marvd_mcp.shared.api_returns import resolve_return_contract, verify_void_return

    def getter():
        """GetSimulationQuality() -> Tuple[int, int]"""

    calls = []

    def read(op):
        calls.append(op)
        return observed

    op = {"module": "utility_api", "function": "SetSimulationQuality", "args": [0, 0]}
    rule = resolve_return_contract(
        op["module"], op["function"], "SetSimulationQuality(arg0: int, arg1: int) -> None"
    )
    result = verify_void_return(
        op, None, rule, lambda _: SimpleNamespace(GetSimulationQuality=getter), read
    )
    assert (result["state"] == "passed") is passed
    assert calls == [
        {"module": "utility_api", "function": "GetSimulationQuality", "args": [], "kwargs": {}}
    ]
    assert (
        resolve_return_contract("utility_api", "Simulate", "Simulate(arg0: int) -> bool")
        == "BooleanSuccess"
    )
    assert (
        resolve_return_contract("utility_api", "Simulate", "Simulate(arg0: int) -> int")
        == "Unresolved"
    )
