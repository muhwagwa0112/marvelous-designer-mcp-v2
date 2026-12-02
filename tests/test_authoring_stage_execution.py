"""Direct dynamic stage settlement through the ordinary journal and native fence."""

import json
import time
from copy import deepcopy
from types import SimpleNamespace

import pytest

from marvd_mcp.atomic import atomic_write_json, read_json
from marvd_mcp.broker import authoring
from marvd_mcp.broker.store import JobStore
from marvd_mcp.ipc import DispatcherClient
from marvd_mcp.models import DispatchOperation
from marvd_mcp.security import sign_mapping, verify_mapping
from marvd_mcp.shared.authoring_scope import admit_native, runtime_key
from marvd_mcp.shared.codec import digest


@pytest.mark.parametrize(
    "stage_contract,scope_matches",
    [
        (None, True),
        ("prior_stage_json_v1", True),
        ("prior_stage_json_v1", False),
    ],
)
def test_engine_negotiates_stages_before_checkpoint_and_preserves_stage_ids(
    tmp_path, monkeypatch, stage_contract, scope_matches
):
    from marvd_mcp.bootstrap import create_offline_runtime
    from marvd_mcp.engine import Engine
    from marvd_mcp.models import Capability, Route

    engine = Engine(create_offline_runtime(tmp_path / "runtime"))
    engine.context.mode = "windows_legacy"
    observed = {
        "instance": {"pid": 4321, "process_start_time": 1234, "nonce": "test"},
        "document_id": "doc",
        "document_epoch": 3,
        "plugin_generation": "generation",
        "native_call_budget_contract": "actual_native_calls_v1",
        "native_call_budget_control_contract": "native_budget_control_v1",
        "native_call_budget_admission_contract": "journaled_authoring_context_v1",
        "scene": {"version": "test-build"},
        "stage_reference_contract": stage_contract,
    }
    monkeypatch.setattr(authoring, "observe_authoring", lambda *_: deepcopy(observed))
    submissions = []

    class Broker:
        root = tmp_path / "broker"

        def request(self, operation, arguments):
            assert operation == "authoring_submit"
            submissions.append(arguments)
            job = JobStore(self.root).submit_intent(
                arguments["kind"],
                arguments["request"],
                intent_id=arguments["request"]["intent_id"],
                payload_sha256=arguments["payload_sha256"],
            )
            return {"status": "submitted", "job_id": job["job_id"]}

    monkeypatch.setattr("marvd_mcp.broker.client.BrokerClient", Broker)
    capability = Capability(
        id="workflow.garment_build", title="Garment build", domain="pattern", route=Route.WORKFLOW
    )
    scope = {
        "instance": deepcopy(observed["instance"]),
        "document_id": "doc",
        "document_epoch": 3 if scope_matches else 2,
        "runtime_key": runtime_key(observed),
    }
    plan = {
        "expected_document_scope": scope,
        "stage_phases": ["create", "create"],
        "native_call_budget": {
            "contract": "actual_native_calls_v1",
            "limit": 100,
            "scope": "authoring_job_native_calls",
            "prepare_discovery_included": False,
        },
        "stage_ids": ["create.front", "name.front"],
        "operations": [
            {
                "kind": "api",
                "capability_id": "api.pattern_api.CreatePatternWithPoints",
                "module": "pattern_api",
                "function": "CreatePatternWithPoints",
                "args": [[]],
                "kwargs": {"_native_call_budget": 100},
            },
            {
                "kind": "api",
                "capability_id": "api.pattern_api.SetPatternPieceName",
                "module": "pattern_api",
                "function": "SetPatternPieceName",
                "args": [{"$stage_ref": {"stage_id": "create.front", "path": []}}, "Front"],
                "kwargs": {
                    "_native_call_budget": {
                        "$stage_ref": {
                            "stage_id": "create.front",
                            "path": ["native_call_budget", "remaining"],
                        }
                    }
                },
            },
        ],
    }
    original = deepcopy(plan)
    result = engine.authoring_submission(
        plan,
        capability=capability,
        intent_id="staged-engine",
        pid=4321,
        checkpoint=True,
        as_job=True,
    )
    assert plan == original
    if stage_contract is None or not scope_matches:
        assert result["status"] == "precondition_failed" and submissions == []
        assert result["error"] == (
            "AUTHORING_STAGE_REFERENCE_CONTRACT_UNAVAILABLE"
            if stage_contract is None
            else "AUTHORING_PREPARED_DOCUMENT_SCOPE_CHANGED"
        )
        assert result["native_started"] is False and result["effect_state"] == "none"
        assert not (engine.context.state_root / "checkpoints").exists()
    else:
        assert result["status"] == "submitted" and len(submissions) == 1
        submitted = submissions[0]["request"]["plan"]
        assert submitted["stage_ids"] == [
            "__admission__:__checkpoint__",
            "__checkpoint__",
            "__admission__:create.front",
            "create.front",
            "__admission__:name.front",
            "name.front",
        ]
        assert submitted["stage_phases"] == [
            "admission",
            "checkpoint",
            "admission",
            "create",
            "admission",
            "create",
        ]
        assert submitted["operations"][0]["workflow"] == "authoring_context"
        assert submitted["operations"][1]["workflow"] == "checkpoint"
        assert submitted["operations"][0]["kwargs"]["_native_call_budget"] == 100
        assert submitted["operations"][1]["kwargs"] == {
            "_native_call_budget": {
                "$native_budget_ref": {
                    "stage_id": "__admission__:__checkpoint__",
                    "field": "remaining",
                }
            },
            "path": submitted["checkpoint_path"],
        }
        assert submitted["operations"][5]["args"][0] == {
            "$stage_ref": {"stage_id": "create.front", "path": []}
        }


@pytest.mark.parametrize(
    "late_create_receipt,tamper_ref_type", [(False, False), (True, False), (False, True)]
)
def test_confirmed_create_ref_survives_worker_restart_without_recreation(
    tmp_path, monkeypatch, late_create_receipt, tamper_ref_type
):
    root, runtime_root = tmp_path / "broker", tmp_path / "runtime"
    monkeypatch.setenv("MARVD_BROKER_ROOT", str(root))
    secret = b"stage-execution-only-test-secret!!"
    runtime_root.mkdir()
    (runtime_root / "secret.bin").write_bytes(secret)
    store = JobStore(root)
    instance = {"pid": 4321, "process_start_time": 5678, "nonce": "stage-test"}
    observed = {
        "instance": instance,
        "document_id": "document",
        "document_epoch": 4,
        "stage_reference_contract": "prior_stage_json_v1",
        "plugin_generation": "test-generation",
        "scene": {"version": "test-build"},
    }
    operations = [
        DispatchOperation(
            kind="api",
            capability_id="api.pattern_api.CreatePatternWithPoints",
            module="pattern_api",
            function="CreatePatternWithPoints",
            args=[[[0, 0, 0], [100, 0, 0], [100, 100, 0], [0, 100, 0]]],
        ).model_dump(mode="json"),
        DispatchOperation(
            kind="api",
            capability_id="api.pattern_api.SetPatternPieceName",
            module="pattern_api",
            function="SetPatternPieceName",
            args=[{"$stage_ref": {"stage_id": "create.front", "path": []}}, "Front"],
        ).model_dump(mode="json"),
    ]
    plan = {
        "operations": operations,
        "stage_ids": ["create.front", "name.front"],
        "capability_key": runtime_key(observed),
    }
    grant = {
        "policy_type": "authoring_v1",
        "policy_id": "local_authoring_v1",
        "grant_id": "stage-grant",
        "intent_id": "stage-intent",
        "plan_sha256": digest(plan),
        "risk": "mutating",
        "instance": instance,
        "document_id": "document",
        "document_epoch": 4,
        "owner_generation": 1,
        "allowed_operations": operations,
        "allowed_output_roots": [str(tmp_path)],
        "expires_at": time.time() + 100,
        "runtime_root": str(runtime_root),
        "mutation": True,
    }
    request = {
        "runtime_root": str(runtime_root),
        "intent_id": "stage-intent",
        "plan": plan,
        "grant_id": "stage-grant",
        "approval_receipt": {},
        "timeout": 2,
        "checkpoint": False,
    }
    parent_id = store.submit_intent("authoring.operation", request, intent_id="stage-intent")[
        "job_id"
    ]
    store.transition(parent_id, "running")
    with store.connect() as connection:
        connection.execute(
            "INSERT INTO authoring_sessions VALUES(?,?,?,?,?,0)",
            ("stage-grant", "stage-intent", "local_authoring_v1", "{}", json.dumps(grant)),
        )
        connection.execute(
            "INSERT INTO authoring_owners VALUES(?,?,?,?,NULL)",
            (digest(instance), "stage-grant", 1, "idle"),
        )

    calls, requests, withheld, runtimes = [], [], [], []
    patterns = {}

    def native_boundary(request_id):
        envelope = read_json(client.requests_dir / f"{request_id}.json")
        assert verify_mapping(envelope, secret)
        requests.append(request_id)
        client.requests_dir.joinpath(f"{request_id}.json").unlink()
        operation = envelope["operation"]
        admission_error = None
        try:
            admit_native(
                envelope,
                instance=instance,
                observation=deepcopy(observed),
                root=root,
                runtime_root=runtime_root,
            )
        except ValueError as error:
            assert tamper_ref_type and operation["args"] == [False, "Front"]
            assert str(error) == "AUTHORING_OPERATION_OUTSIDE_GRANT"
            admission_error = str(error)
        if admission_error:
            value = None
        elif operation["function"] == "CreatePatternWithPoints":
            assert patterns == {}
            patterns[0] = ""
            calls.append(("create",))
            value = 0  # A zero native index must survive receipt capture exactly.
        else:
            assert operation["function"] == "SetPatternPieceName"
            assert operation["args"] == [0, "Front"]
            assert type(operation["args"][0]) is int
            patterns[operation["args"][0]] = operation["args"][1]
            calls.append(("name", 0, "Front"))
            value = None
        receipt = {
            key: envelope.get(key)
            for key in (
                "request_id",
                "session_id",
                "protocol_version",
                "target_pid",
                "target_instance",
                "authoring_context_version",
                "authoring_context",
            )
        }
        receipt.update(
            status="ok",
            capability_id=operation["capability_id"],
            route="python_api",
            native_started=True,
            effect_state="applied",
            postcondition_state="passed",
            changed=True,
            result=value,
        )
        if admission_error:
            receipt.update(
                status="precondition_failed",
                native_started=False,
                effect_state="none",
                changed=False,
                postcondition_state="not_checked",
                error=admission_error,
            )
        receipt["signature"] = sign_mapping(receipt, secret)
        if late_create_receipt and len(requests) == 1:
            withheld.append(receipt)
            raise TimeoutError("synthetic response loss after native creation")
        atomic_write_json(client.responses_dir / f"{request_id}.json", receipt)

    client = DispatcherClient(
        native_boundary,
        secret=secret,
        pid=instance["pid"],
        requests_dir=runtime_root / "requests",
        responses_dir=runtime_root / "responses",
    )
    monkeypatch.setattr(client, "_process_state", lambda *_: "alive")
    if tamper_ref_type:
        original_prepare = client.prepare_request

        def prepare_wrong_type(operation, *args, **kwargs):
            if operation.function == "SetPatternPieceName":
                operation = operation.model_copy(update={"args": [False, "Front"]})
            return original_prepare(operation, *args, **kwargs)

        # The wrong type receives a real signed envelope and immutable journal
        # entry, so rejection must come from native semantic admission itself.
        monkeypatch.setattr(client, "prepare_request", prepare_wrong_type)
    monkeypatch.setattr(authoring, "_trusted_root", lambda _: runtime_root)
    monkeypatch.setattr(authoring, "observe_authoring", lambda *_: deepcopy(observed))

    def create_runtime(job):
        runtime = SimpleNamespace(dispatcher_factory=lambda pid: client, close=lambda: None)
        runtimes.append(runtime)
        return runtime

    monkeypatch.setattr(authoring, "create_authoring_runtime", create_runtime)
    job = {
        "job_id": parent_id,
        "kind": "authoring.operation",
        "request": request,
        "policy": grant,
        "_store": store,
        "cancel": lambda: store.status(parent_id)["cancel_requested"],
    }
    answer = authoring.run_authoring_job(job)
    assert calls == [("create",)] and len(requests) == 1
    if late_create_receipt:
        assert store.status(parent_id)["state"] == "unknown"
        assert len(store.pending_dispatches()) == 1
        receipt = withheld.pop()
        atomic_write_json(client.responses_dir / f"{receipt['request_id']}.json", receipt)
        answer = authoring.reconcile_pending(store)[0]
        assert len(requests) == 1 and calls == [("create",)]
    child_id = answer["broker_continuation"]
    child = store.status(child_id)
    confirmed = child["request"]["authoring_continuation"]["context"]["confirmed_prefix"]
    assert len(confirmed) == 1 and confirmed[0]["result"] == 0
    assert confirmed[0]["stage_id"] == "create.front" and confirmed[0]["operation_index"] == 0
    assert confirmed[0]["result_state"] == "confirmed"
    store.transition(child_id, "running")
    authoring.run_authoring_job({**job, "job_id": child_id, "request": child["request"]})
    parent = store.status(parent_id)
    if tamper_ref_type:
        assert parent["state"] == "failed" and patterns == {0: ""}
        assert calls == [("create",)] and len(requests) == len(set(requests)) == 2
        assert parent["result"]["error"] == "AUTHORING_OPERATION_OUTSIDE_GRANT"
        assert parent["result"]["native_started"] is False
        return
    assert parent["state"] == "completed" and patterns == {0: "Front"}
    assert calls == [("create",), ("name", 0, "Front")]
    assert len(requests) == len(set(requests)) == 2 and len(runtimes) == 2
    assert [row["stage_id"] for row in parent["result"]["confirmed_prefix"]] == [
        "create.front",
        "name.front",
    ]
    assert parent["result"]["quality_state"] == "not_evaluated"
    assert parent["result"]["delivery_state"] == "unverified"
