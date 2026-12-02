import uuid
from types import SimpleNamespace

from marvd_mcp.batch_edit import _Batch, execute_batch, observe_batch
from marvd_mcp.broker.authoring import authenticated_settlement
from marvd_mcp.broker.store import JobStore
from marvd_mcp.engine import Engine
from marvd_mcp.ipc import DispatcherClient
from marvd_mcp.models import Capability, Risk, Route
from marvd_mcp.security import sign_mapping
from marvd_mcp.shared import api_returns
from marvd_mcp.shared.authoring_batch import execute
from marvd_mcp.shared.codec import digest


def test_production_batch_is_one_owned_plan_with_native_guards_and_durable_observation(
    tmp_path, monkeypatch
):
    root = tmp_path / "broker"
    monkeypatch.setenv("MARVD_BROKER_ROOT", str(root))
    store = JobStore(root)
    secret = b"batch-edit-local-test-secret-only!"
    dispatcher = DispatcherClient(
        lambda _: None,
        secret=secret,
        requests_dir=tmp_path / "runtime" / "requests",
        responses_dir=tmp_path / "runtime" / "responses",
    )
    definitions = {
        "GetPatternCount": "GetPatternCount() -> int",
        "GetPatternPieceName": "GetPatternPieceName(arg0: int) -> str",
        "SetPatternPieceName": "SetPatternPieceName(arg0: int, arg1: str) -> None",
        "GetPatternLayer": "GetPatternLayer(arg0: int) -> int",
        "SetPatternLayer": "SetPatternLayer(arg0: int, arg1: int) -> None",
    }
    runtime = {
        "modules": {
            "pattern_api": {
                "available": True,
                "functions": [
                    {"name": name, "signatures": [signature]}
                    for name, signature in definitions.items()
                ],
            }
        }
    }

    def preflight(batch):
        batch.pid, batch.runtime, batch.catalogs = 4321, runtime, {"pattern_api": {0: "Before"}}
        batch.record["transaction_id"] = None

    monkeypatch.setattr(_Batch, "prepare", preflight)  # Source-owned read-only observations only.
    plans = []

    def capability(identifier):
        return Capability(
            id=identifier,
            title=identifier,
            domain="pattern",
            route=Route.PYTHON_API,
            risk=Risk.READ_ONLY if ".Get" in identifier else Risk.MUTATING,
        )

    def submit(plan, **kwargs):
        plans.append((plan, kwargs))
        assert kwargs["checkpoint"] is True and kwargs["kind"] == "authoring.batch"
        request = {
            "plan": {**plan, "input_plan_sha256": digest(plan)},
            "intent_id": kwargs["intent_id"],
        }
        job = store.submit_intent("authoring.batch", request, intent_id=kwargs["intent_id"])
        return {"status": "submitted", "job_id": job["job_id"], "state_root": str(root)}

    engine = SimpleNamespace(
        context=SimpleNamespace(state_root=tmp_path / "runtime"),
        registry=SimpleNamespace(get=capability),
        _dispatcher=lambda _: dispatcher,
        authoring_submission=submit,
        _result=Engine._result,
    )
    steps = [
        {
            "step_id": "rename",
            "module": "pattern_api",
            "function": "SetPatternPieceName",
            "args": [0, "After"],
            "expected_name": "Before",
        },
        {
            "step_id": "layer",
            "module": "pattern_api",
            "function": "SetPatternLayer",
            "args": [0, 3],
            "expected_name": "Before",
        },
    ]
    submitted = execute_batch(engine, steps, batch_id="stable-id")
    assert submitted["result"]["state"] == "broker_pending" and len(plans) == 1
    assert execute_batch(engine, steps, batch_id="stable-id")["result"]["replayed"] is True
    assert len(plans) == 1
    plan, options = plans[0]
    calls = plan["operations"][0]["kwargs"]["calls"]
    assert [call["id"] for call in calls if call["id"].startswith("edit:")] == [
        "edit:rename",
        "edit:layer",
    ]
    state = {"name": "Before", "layer": 0, "setters": []}

    def invoke(operation):
        name, args = operation["function"], operation.get("args", [])
        if name == "GetPatternCount":
            return 1
        if name == "GetPatternPieceName":
            return state["name"]
        if name == "GetPatternLayer":
            return state["layer"]
        state["setters"].append(name)
        state["name" if name == "SetPatternPieceName" else "layer"] = args[1]

    native = SimpleNamespace()
    for name, signature in definitions.items():

        def function(*args):
            pass

        function.__doc__ = signature
        setattr(native, name, function)
    contracts = {
        call["id"]: api_returns.resolve_return_contract(
            "pattern_api", call["function"], definitions[call["function"]]
        )
        for call in calls
    }
    result = execute(
        {"calls": calls},
        invoke,
        lambda value: value,
        return_contracts=contracts,
        evaluate_return=api_returns.evaluate_api_return,
        verify_return=lambda operation, value, rule: api_returns.verify_void_return(
            operation, value, rule, lambda _: native, invoke
        ),
    )
    assert result["status"] == "ok"
    assert state["setters"] == ["SetPatternPieceName", "SetPatternLayer"]
    assert (state["name"], state["layer"]) == ("After", 3)
    parent = submitted["job_id"]
    store.transition(parent, "running")
    context = {
        "compiled_plan_sha256": digest(plan),
        "capability_key": "qualified",
        "document_identity": {"document_id": "doc"},
        "document_epoch": 1,
        "owner_generation": 1,
        "checkpoint_id": None,
        "slice_start": 0,
        "slice_end": len(calls),
        "carry": {},
        "confirmed_prefix": [],
        "grant_id": "grant",
    }
    attempt = store.begin_attempt(parent, "batch", context=context)
    envelope = {"request_id": str(uuid.uuid4()), "operation": plan["operations"][0]}
    store.record_prepared(attempt["id"], envelope, expected_version=attempt["version"])
    receipt = {
        "request_id": envelope["request_id"],
        "capability_id": "workflow.api_batch",
        "status": "ok",
        "native_started": True,
        "result": result,
    }
    receipt["signature"] = sign_mapping(receipt, secret)
    current = store.inspect_attempt(attempt["id"])
    settled = store.settle_attempt(
        attempt["id"],
        request_id=envelope["request_id"],
        receipt=receipt,
        expected_version=current["version"],
        validate_receipt=lambda e, r, c: authenticated_settlement(e, r, c, secret=secret),
    )
    assert settled["state"] == "confirmed"
    store.transition(parent, "completed", result={"status": "ok"})
    observed = observe_batch(engine, "stable-id")
    assert observed["result"]["state"] == "completed"
    assert observed["result"]["applied_count"] == 2
    assert observed["result"]["success_scope"] == "native_property_readbacks"
    assert len(plans) == 1
    # The complete compiled guard runs before any setter when the target changed.
    state.update(name="External change", setters=[])
    blocked = execute({"calls": calls}, invoke, lambda value: value)
    assert blocked["failed_at"] is not None and state["setters"] == []
    unsupported = [{**steps[0], "function": "SetPatternFreeze", "args": [0, True]}]
    refused = execute_batch(engine, unsupported, batch_id="unsupported")
    assert refused["reason_code"] == "BATCH_EDIT_OWNED_READBACK_UNSUPPORTED"
    assert len(plans) == 1
    next(
        item
        for item in runtime["modules"]["pattern_api"]["functions"]
        if item["name"] == "GetPatternLayer"
    )["signatures"] = ["GetPatternLayer(arg0: str) -> str"]
    refused = execute_batch(engine, steps, batch_id="wrong-readback-signature")
    assert refused["reason_code"] == "BATCH_EDIT_READBACK_SIGNATURE_UNSUPPORTED"
    assert len(plans) == 1
