"""Indispensable P03 transport/native-boundary fault cases; no actual MD process."""

from __future__ import annotations

import json
import time
from copy import deepcopy

import pytest

from marvd_mcp.atomic import atomic_write_json, read_json
from marvd_mcp.broker import authoring
from marvd_mcp.broker.store import JobStore
from marvd_mcp.ipc import DispatcherClient
from marvd_mcp.models import DispatchOperation, Risk
from marvd_mcp.security import sign_mapping, verify_mapping
from marvd_mcp.shared.authoring_scope import admit_native, runtime_key
from marvd_mcp.shared.codec import digest

SECRET = b"authoring-test-only-secret-bytes!!"


def signed(value):
    value = deepcopy(value)
    value["signature"] = sign_mapping(value, SECRET)
    return value


def response(envelope, *, count=1, status="partial"):
    value = {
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
    value.update(
        status="ok",
        capability_id=envelope["operation"]["capability_id"],
        route="workflow",
        native_started=True,
        effect_state="applied",
        postcondition_state="passed",
        changed=True,
        result={
            "status": status,
            "native_started": True,
            "effect_state": "applied",
            "postcondition_state": "passed",
            "results": [
                {"index": i, "id": f"c{i}", "ok": True, "value": i + 7} for i in range(count)
            ],
            "carry": {"c0": 7},
        },
    )
    return signed(value)


class LocalAuthority:
    def __init__(self, root, monkeypatch, *, begin_attempt=True, checkpoint=False):
        self.root, self.runtime = root / "broker", root / "runtime"
        monkeypatch.setenv("MARVD_BROKER_ROOT", str(self.root))
        self.store = JobStore(self.root)
        self.instance = {"pid": 4321, "process_start_time": 123456, "nonce": "synthetic"}
        self.observation = {
            "instance": self.instance,
            "document_id": "doc",
            "document_epoch": 4,
            "plugin_generation": "synthetic-generation",
            "scene": {"version": "synthetic-build"},
        }
        self.operation = DispatchOperation(
            kind="workflow",
            capability_id="workflow.api_batch",
            workflow="api_batch",
            kwargs={
                "calls": [
                    {"id": "c0", "module": "pattern_api", "function": "First", "args": []},
                    {"id": "c1", "module": "pattern_api", "function": "Second", "args": []},
                ],
                "stop_on_error": True,
            },
        )
        self.plan = {
            "operations": [self.operation.model_dump(mode="json")],
            "capability_key": runtime_key(self.observation),
        }
        if checkpoint:
            self.plan["checkpoint_path"] = str(self.runtime / "checkpoints" / "owned.zprj")
            self.plan["operations"].insert(
                0,
                DispatchOperation(
                    kind="workflow",
                    capability_id="workflow.checkpoint",
                    workflow="checkpoint",
                    kwargs={"path": self.plan["checkpoint_path"]},
                ).model_dump(mode="json"),
            )
        self.grant = {
            "policy_type": "authoring_v1",
            "policy_id": "local_authoring_v1",
            "grant_id": "grant",
            "intent_id": "intent",
            "plan_sha256": digest(self.plan),
            "risk": "mutating",
            "instance": self.instance,
            "document_id": "doc",
            "document_epoch": 4,
            "owner_generation": 1,
            "allowed_operations": self.plan["operations"],
            "allowed_output_roots": [str(root)],
            "expires_at": time.time() + 100,
            "runtime_root": str(self.runtime),
            "mutation": True,
        }
        self.request = {
            "runtime_root": str(self.runtime),
            "intent_id": "intent",
            "plan": self.plan,
            "grant_id": "grant",
            "approval_receipt": {},
            "timeout": 2,
            "checkpoint": False,
        }
        job = self.store.submit_intent("authoring.batch", self.request, intent_id="intent")
        self.parent = job["job_id"]
        self.store.transition(self.parent, "running")
        self.context = {
            "compiled_plan_sha256": digest(self.plan),
            "capability_key": self.plan["capability_key"],
            "document_identity": {"instance": self.instance, "document_id": "doc"},
            "document_epoch": 4,
            "owner_generation": 1,
            "checkpoint_id": None,
            "slice_start": 0,
            "slice_end": 2 + int(checkpoint),
            "carry": {},
            "confirmed_prefix": [],
            "grant_id": "grant",
        }
        self.attempt = (
            self.store.begin_attempt(self.parent, "authoring", context=self.context)
            if begin_attempt
            else None
        )
        self.job = {
            "job_id": self.parent,
            "kind": "authoring.batch",
            "request": self.request,
            "policy": self.grant,
        }
        with self.store.connect() as connection:
            connection.execute(
                "INSERT INTO authoring_sessions VALUES(?,?,?,?,?,0)",
                ("grant", "intent", "local_authoring_v1", "{}", json.dumps(self.grant)),
            )
            connection.execute(
                "INSERT INTO authoring_owners VALUES(?,?,?,?,NULL)",
                (digest(self.instance), "grant", 1, "idle"),
            )
        self.triggers = []
        self.client = DispatcherClient(
            self.trigger,
            secret=SECRET,
            requests_dir=self.runtime / "requests",
            responses_dir=self.runtime / "responses",
            pid=4321,
        )
        monkeypatch.setattr(self.client, "_process_state", lambda *_: "alive")

    def prepare(self):
        return self.client.prepare_request(
            self.operation,
            Risk.MUTATING,
            timeout=2,
            ownership_context=authoring.wire_context(self.job, self.attempt),
        )

    def record(self, prepared):
        return self.store.record_prepared(
            self.attempt["id"], prepared.envelope, expected_version=self.attempt["version"]
        )

    def trigger(self, request_id):
        self.triggers.append(request_id)
        envelope = read_json(self.client.requests_dir / f"{request_id}.json")
        assert verify_mapping(envelope, SECRET)
        with self.store.connect() as connection:
            row = connection.execute(
                "SELECT * FROM authoring_dispatches WHERE request_id=?", (request_id,)
            ).fetchone()
            assert row["state"] == "published"
        atomic_write_json(self.client.responses_dir / f"{request_id}.json", response(envelope))

    def published(self):
        prepared = self.prepare()
        dispatch = self.record(prepared)
        self.store.mark_dispatch(dispatch["id"], "publishing", expected_version=0)
        self.store.mark_dispatch(dispatch["id"], "published", expected_version=1)
        return prepared, dispatch

    def settle(self, prepared, receipt=None):
        current = self.store.inspect_attempt(self.attempt["id"])
        return self.store.settle_attempt(
            self.attempt["id"],
            request_id=prepared.request_id,
            receipt=response(prepared.envelope) if receipt is None else receipt,
            expected_version=current["version"],
            validate_receipt=lambda e, r, c: authoring.authenticated_settlement(
                e, r, c, secret=SECRET
            ),
        )


@pytest.fixture
def authority(tmp_path, monkeypatch):
    return LocalAuthority(tmp_path, monkeypatch)


def test_prepare_freezes_signed_envelope_and_requires_journal_before_publication(
    authority, monkeypatch
):
    prepared = authority.prepare()
    saved = prepared.envelope_bytes
    original = prepared.envelope
    authority.operation.kwargs["calls"][0]["args"].append("changed-after-prepare")
    original["operation"]["kwargs"]["calls"].clear()
    assert prepared.envelope_bytes == saved
    assert verify_mapping(prepared.envelope, SECRET)
    assert not authority.client.requests_dir.exists()
    rejected = authority.client.submit_prepared(prepared)
    assert rejected["error"] == "AUTHORING_JOURNAL_REQUIRED"
    assert not authority.triggers
    dispatch = authority.record(prepared)
    import marvd_mcp.ipc as ipc

    replace = ipc.os.replace
    published = []

    def inspect_before_visibility(source, target):
        if str(target) == str(authority.client.requests_dir / f"{prepared.request_id}.json"):
            with authority.store.connect() as connection:
                row = connection.execute(
                    "SELECT * FROM authoring_dispatches WHERE id=?", (dispatch["id"],)
                ).fetchone()
            assert row["state"] == "publishing"
            assert row["request_sha256"] == digest(prepared.envelope)
            assert not authority.client.requests_dir.joinpath(
                f"{prepared.request_id}.json"
            ).exists()
            published.append(True)
        return replace(source, target)

    monkeypatch.setattr(ipc.os, "replace", inspect_before_visibility)
    result = authority.client.submit_prepared(prepared, journal_dispatch_id=dispatch["id"])
    assert result["status"] == "ok"
    assert published == [True] and authority.triggers == [prepared.request_id]


def test_existing_signed_history_never_republishes_after_crash(authority):
    prepared = authority.prepare()
    dispatch = authority.record(prepared)
    atomic_write_json(
        authority.client.history_dir / f"{prepared.request_id}.json", prepared.envelope
    )
    result = authority.client.submit_prepared(prepared, journal_dispatch_id=dispatch["id"])
    assert result["status"] == "unknown_outcome"
    assert "REQUEST_ALREADY_PREPARED" in result["error"]
    assert not authority.triggers
    assert not authority.client.requests_dir.joinpath(f"{prepared.request_id}.json").exists()


def test_once_published_the_same_request_never_triggers_twice(authority):
    prepared = authority.prepare()
    dispatch = authority.record(prepared)
    assert (
        authority.client.submit_prepared(prepared, journal_dispatch_id=dispatch["id"])["status"]
        == "ok"
    )
    again = authority.client.submit_prepared(prepared, journal_dispatch_id=dispatch["id"])
    assert again["status"] != "ok"
    assert authority.triggers == [prepared.request_id]


def test_native_owner_cas_admits_exact_request_only_once(authority):
    prepared, _ = authority.published()
    observation = deepcopy(authority.observation)
    admit_native(
        prepared.envelope,
        instance=authority.instance,
        observation=observation,
        root=authority.root,
        runtime_root=authority.runtime,
    )
    with pytest.raises(ValueError, match="AUTHORING_OWNER_STALE"):
        admit_native(
            prepared.envelope,
            instance=authority.instance,
            observation=observation,
            root=authority.root,
            runtime_root=authority.runtime,
        )
    with authority.store.connect() as connection:
        owner = connection.execute("SELECT * FROM authoring_owners").fetchone()
    assert owner["state"] == "executing" and owner["active_request"] == prepared.request_id


def test_broker_issuance_rejects_competing_writer_even_before_native_entry(tmp_path, monkeypatch):
    store = JobStore(tmp_path / "broker")
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    (runtime / "secret.bin").write_bytes(SECRET)
    instance = {"pid": 4321, "process_start_time": 123456}
    observed = {"instance": instance, "document_id": "doc", "document_epoch": 4}
    monkeypatch.setattr(authoring, "_trusted_root", lambda _: runtime)
    monkeypatch.setattr(authoring, "observe_authoring", lambda *_: observed)
    plan = {
        "operations": [
            DispatchOperation(
                kind="workflow", workflow="morph_patterns", capability_id="workflow.morph_patterns"
            ).model_dump(mode="json")
        ]
    }

    def issue(intent_id):
        intent = {"runtime_root": str(runtime), "intent_id": intent_id, "plan": plan}
        approval = signed(
            {
                "intent_id": intent_id,
                "plan_sha256": digest(plan),
                "policy_id": "local_authoring_v1",
                "approval_basis": "installed_local_edit_policy",
                "expires_at": time.time() + 100,
                "risk": "mutating",
                "scope": {**observed, "output_roots": [str(tmp_path)]},
            }
        )
        return authoring.register_authoring_session(intent, approval, instance, store=store)

    first = issue("first-writer")
    assert first["owner_generation"] == 1
    with pytest.raises(ValueError, match="AUTHORING_WRITER_OWNED"):
        issue("competing-writer")
    with store.connect() as connection:
        assert connection.execute("SELECT count(*) FROM authoring_sessions").fetchone()[0] == 1


def test_failed_batch_retains_only_its_confirmed_successful_prefix(authority):
    prepared, _ = authority.published()
    receipt = response(prepared.envelope, count=2, status="failed")
    receipt["result"]["results"][1].update(ok=False, value=None, error="native failure")
    receipt["result"].update(failed_at=1, effect_state="partial", postcondition_state="failed")
    receipt = signed(receipt)
    projection = authoring.authenticated_settlement(
        prepared.envelope, receipt, authority.context, secret=SECRET
    )
    assert projection["status"] == "error"
    assert projection["next_index"] == 1
    assert len(projection["confirmed_prefix"]) == 1
    assert projection["confirmed_prefix"][0]["id"] == "c0"


def test_signed_native_budget_chain_requires_actual_metadata_and_reports_cumulative_use():
    from uuid import uuid4

    from marvd_mcp.shared.authoring_refs import resolve_operation

    def operation(allowance):
        return {
            "kind": "workflow",
            "capability_id": "workflow.observe_pattern_binding",
            "workflow": "observe_pattern_binding",
            "kwargs": {"_native_call_budget": allowance},
        }

    plan = {
        "stage_ids": ["first", "second"],
        "operations": [
            operation(10),
            operation(
                {"$stage_ref": {"stage_id": "first", "path": ["native_call_budget", "remaining"]}}
            ),
        ],
        "native_call_budget": {
            "contract": "actual_native_calls_v1",
            "limit": 10,
            "scope": "authoring_job_native_calls",
            "prepare_discovery_included": False,
        },
    }
    current = {"confirmed_prefix": [], "slice_start": 0, "slice_end": 2, "carry": {}}
    for field, value in (
        ("scope", "dispatch_native_calls"),
        ("prepare_discovery_included", True),
        ("limit", False),
    ):
        bad_plan = deepcopy(plan)
        bad_plan["native_call_budget"][field] = value
        with pytest.raises(ValueError, match="AUTHORING_NATIVE_CALL_BUDGET_PLAN_INVALID"):
            authoring.initial_context({"policy": {}, "request": {"plan": bad_plan}})
    bad_plan = deepcopy(plan)
    bad_plan["operations"][1]["kwargs"]["_native_call_budget"] = 10
    with pytest.raises(ValueError, match="AUTHORING_NATIVE_CALL_BUDGET_CHAIN_INVALID"):
        authoring.initial_context({"policy": {}, "request": {"plan": bad_plan}})

    def dispatch(index, used):
        op = resolve_operation(plan, index, current["confirmed_prefix"])
        envelope = signed({"request_id": str(uuid4()), "operation": op})
        limit = op["kwargs"]["_native_call_budget"]
        counter = {
            "contract": "actual_native_calls_v1",
            "enforced": True,
            "limit": limit,
            "used": used,
            "remaining": limit - used,
        }
        payload = {
            "status": "ok",
            "native_started": True,
            "effect_state": "none",
            "postcondition_state": "passed",
            "binding": {"schema_version": 1, "paths": {"outline": {}}},
            "native_call_budget": counter,
        }
        receipt = signed(
            {
                "request_id": envelope["request_id"],
                "capability_id": op["capability_id"],
                "status": "ok",
                "native_started": True,
                "effect_state": "none",
                "postcondition_state": "passed",
                "result": payload,
                "native_call_budget": counter,
            }
        )
        return envelope, receipt

    envelope, receipt = dispatch(0, 3)
    first = authoring.authenticated_settlement(envelope, receipt, current, secret=SECRET, plan=plan)
    assert (
        first["native_call_budget"]["used"] == 3 and first["native_call_budget"]["remaining"] == 7
    )
    for corrupted in ("missing", "false", "inconsistent"):
        bad = deepcopy(receipt)
        if corrupted == "missing":
            bad.pop("native_call_budget")
            bad["result"].pop("native_call_budget")
        elif corrupted == "false":
            bad["native_call_budget"]["used"] = False
        else:
            bad["result"]["native_call_budget"] = {**bad["native_call_budget"], "remaining": 8}
        with pytest.raises(ValueError, match="AUTHORING_NATIVE_CALL_BUDGET"):
            authoring.authenticated_settlement(
                envelope, signed(bad), current, secret=SECRET, plan=plan
            )
    current.update(confirmed_prefix=first["confirmed_prefix"], slice_start=1)
    envelope, receipt = dispatch(1, 2)
    second = authoring.authenticated_settlement(
        envelope, receipt, current, secret=SECRET, plan=plan
    )
    assert second["next_index"] == 2
    assert second["native_call_budget"] == {
        "contract": "actual_native_calls_v1",
        "enforced": True,
        "limit": 10,
        "used": 5,
        "remaining": 5,
        "scope": "authoring_job_native_calls",
        "prepare_discovery_included": False,
    }
    assert second["confirmed_prefix"][-1]["result"]["native_call_budget"]["used"] == 2
    raw = ["C:/actual-export.obj"]
    envelope = signed(
        {
            "request_id": str(uuid4()),
            "operation": {
                "kind": "api",
                "capability_id": "api.export_api.ExportOBJW",
                "module": "export_api",
                "function": "ExportOBJW",
                "kwargs": {"_native_call_budget": 1},
            },
        }
    )
    counter = {
        "contract": "actual_native_calls_v1",
        "enforced": True,
        "limit": 1,
        "used": 1,
        "remaining": 0,
    }
    receipt = signed(
        {
            "request_id": envelope["request_id"],
            "capability_id": envelope["operation"]["capability_id"],
            "status": "ok",
            "effect_state": "applied",
            "postcondition_state": "passed",
            "native_started": True,
            "native_call_budget": counter,
            "result": raw,
        }
    )
    scalar = authoring.authenticated_settlement(
        envelope,
        receipt,
        {"confirmed_prefix": [], "slice_start": 0, "slice_end": 1, "carry": {}},
        secret=SECRET,
    )
    assert scalar["result"]["result"] == raw
    assert scalar["confirmed_prefix"][0]["result"] == raw
    assert scalar["confirmed_prefix"][0]["native_call_budget"] == counter


@pytest.mark.parametrize("failure", ["epoch", "cancel", "generation", "runtime_contract"])
def test_native_stale_scope_and_cancel_reject_before_entry(authority, failure):
    prepared, _ = authority.published()
    observation = deepcopy(authority.observation)
    if failure == "epoch":
        observation["document_epoch"] = 5
    elif failure == "cancel":
        authority.store.cancel(authority.parent)
    elif failure == "runtime_contract":
        observation["plugin_generation"] = "replacement-generation"
    else:
        with authority.store.connect() as connection:
            connection.execute("UPDATE authoring_owners SET generation=2")
    with pytest.raises(
        ValueError,
        match="AUTHORING_(SCOPE_CHANGED|PARENT_STOPPED|OWNER_STALE|RUNTIME_CONTRACT_CHANGED)",
    ):
        admit_native(
            prepared.envelope,
            instance=authority.instance,
            observation=observation,
            root=authority.root,
            runtime_root=authority.runtime,
        )
    with authority.store.connect() as connection:
        row = connection.execute("SELECT * FROM authoring_dispatches").fetchone()
    assert row["state"] == "published" and row["entered_at"] is None


def test_signed_receipt_correlation_and_cancel_preserve_actual_prefix(authority):
    prepared, _ = authority.published()
    bad = response(prepared.envelope)
    bad["authoring_context"]["document_epoch"] += 1
    bad = signed(bad)
    with pytest.raises(ValueError, match="AUTHORING_RECEIPT_CORRELATION_INVALID"):
        authority.settle(prepared, bad)
    authority.store.cancel(authority.parent)
    settled = authority.settle(prepared)
    assert settled["state"] == "cancelled"
    parent = authority.store.status(authority.parent)
    assert parent["state"] == "cancelled"
    assert parent["result"]["effect_state"] == "applied"
    assert parent["result"]["native_receipt"] == response(prepared.envelope)
    assert parent["result"]["settlement"]["next_index"] == 1
    assert len(parent["result"]["settlement"]["confirmed_prefix"]) == 1
    with pytest.raises(ValueError, match="AUTHORING_CONTINUATION_UNCONFIRMED"):
        authority.store.create_continuation(
            settled["id"],
            expected_version=settled["version"],
            context={**authority.context, "slice_start": 1},
            validate_context=lambda *_: {},
        )


def test_confirmed_continuation_is_one_shot_and_retains_frozen_prefix(authority):
    prepared, _ = authority.published()
    settled = authority.settle(prepared)
    projection = settled["dispatches"][-1]["settlement"]
    context = {
        **authority.context,
        "slice_start": projection["next_index"],
        "confirmed_prefix": projection["confirmed_prefix"],
        "carry": projection["carry"],
    }

    def validate(old, new, receipt):
        return {**new, "grant_valid": True, "ownership_valid": True, "prefix_valid": True}

    child = authority.store.create_continuation(
        settled["id"],
        expected_version=settled["version"],
        context=context,
        validate_context=validate,
    )
    assert child["parent_job_id"] == authority.parent
    assert child["context"]["slice_start"] == 1
    assert child["context"]["confirmed_prefix"] == projection["confirmed_prefix"]
    with pytest.raises(ValueError, match="AUTHORING_CONTINUATION_(UNCONFIRMED|PARENT_STOPPED)"):
        authority.store.create_continuation(
            settled["id"],
            expected_version=settled["version"],
            context=context,
            validate_context=validate,
        )


def test_parent_cancel_stops_queued_continuation_before_publication(authority):
    prepared, _ = authority.published()
    settled = authority.settle(prepared)
    projection = settled["dispatches"][-1]["settlement"]
    context = {
        **authority.context,
        "slice_start": 1,
        "confirmed_prefix": projection["confirmed_prefix"],
        "carry": projection["carry"],
    }
    child = authority.store.create_continuation(
        settled["id"],
        expected_version=settled["version"],
        context=context,
        validate_context=lambda old, new, receipt: {
            **new,
            "grant_valid": True,
            "ownership_valid": True,
            "prefix_valid": True,
        },
    )
    authority.store.cancel(authority.parent)
    queued = authority.store.status(child["job_id"])
    assert queued["state"] == "cancelled" and queued["cancel_requested"] is True
    child_request = authority.client.prepare_request(
        authority.operation,
        Risk.MUTATING,
        timeout=2,
        ownership_context=authoring.wire_context(authority.job, child),
    )
    with pytest.raises(ValueError, match="AUTHORING_ATTEMPT_NOT_RUNNABLE"):
        authority.store.record_prepared(
            child["id"], child_request.envelope, expected_version=child["version"]
        )
    assert not authority.triggers
    assert not authority.client.requests_dir.exists()


@pytest.mark.parametrize("lose_first_response", [False, True])
def test_actual_authoring_runner_continues_partial_and_late_receipt_without_replay(
    tmp_path, monkeypatch, lose_first_response
):
    from types import SimpleNamespace

    from marvd_mcp.shared.api_returns import evaluate_api_return
    from marvd_mcp.shared.authoring_batch import execute as execute_native_batch

    authority = LocalAuthority(tmp_path, monkeypatch, begin_attempt=False, checkpoint=True)
    authority.runtime.mkdir()
    (authority.runtime / "secret.bin").write_bytes(SECRET)
    observed = deepcopy(authority.observation)
    # Only host discovery and owning runtime construction are replaced. The job
    # runner, grant validation, native admission, signed transport and DB are real.
    monkeypatch.setattr(authoring, "_trusted_root", lambda _: authority.runtime)
    monkeypatch.setattr(authoring, "observe_authoring", lambda *_: deepcopy(observed))
    monkeypatch.setattr(
        authoring,
        "create_authoring_runtime",
        lambda job: SimpleNamespace(
            dispatcher_factory=lambda pid: authority.client, close=lambda: None
        ),
    )
    calls, requests, withheld = [], [], []

    def native_boundary(request_id):
        envelope = read_json(authority.client.requests_dir / f"{request_id}.json")
        assert verify_mapping(envelope, SECRET)
        admit_native(
            envelope,
            instance=authority.instance,
            observation=observed,
            root=authority.root,
            runtime_root=authority.runtime,
        )
        kwargs = envelope["operation"]["kwargs"]
        requests.append(request_id)
        authority.client.requests_dir.joinpath(f"{request_id}.json").unlink()
        receipt = response(envelope)
        if envelope["operation"]["workflow"] == "checkpoint":
            path = authority.runtime / "checkpoints" / "owned.zprj"
            path.parent.mkdir()
            path.write_bytes(b"synthetic native project checkpoint")
            receipt["result"] = {"path": str(path)}
            start = None
        else:
            start = kwargs["start"]
            assert kwargs["seed"] == {}  # No completed value is referenced by the remaining call.
            assert start == len(calls)
            ticks = [0]

            def clock():
                ticks[0] += 4
                return ticks[0]

            def invoke(operation):
                calls.append(operation["function"])
                return len(calls) + 6

            receipt["result"] = execute_native_batch(
                kwargs,
                invoke,
                lambda value: value,
                clock=clock,
                return_contracts={"c0": "GetterValue", "c1": "GetterValue"},
                evaluate_return=evaluate_api_return,
            )
            assert all("index" not in row for row in receipt["result"]["results"])
        receipt = signed(receipt)
        if lose_first_response and start == 0:
            withheld.append((request_id, receipt))
            raise TimeoutError("synthetic acknowledgement loss after confirmed native call")
        atomic_write_json(authority.client.responses_dir / f"{request_id}.json", receipt)

    authority.client.trigger = native_boundary
    job = {
        **authority.job,
        "_store": authority.store,
        "cancel": lambda: authority.store.status(authority.parent)["cancel_requested"],
    }
    first = authoring.run_authoring_job(job)
    assert calls == [] and len(requests) == 1
    assert authority.store.status(authority.parent)["state"] == "running"
    checkpoint_child = authority.store.status(first["broker_continuation"])
    authority.store.transition(checkpoint_child["job_id"], "running")
    first = authoring.run_authoring_job(
        {**job, "job_id": checkpoint_child["job_id"], "request": checkpoint_child["request"]}
    )
    assert calls == ["First"]
    assert authority.store.status(authority.parent)["state"] != "completed"
    if lose_first_response:
        parent = authority.store.status(authority.parent)
        assert parent["state"] == "unknown"
        assert parent["result"]["automatic_retry_allowed"] is False
        assert len(authority.store.pending_dispatches()) == 1
        request_id, receipt = withheld.pop()
        atomic_write_json(authority.client.responses_dir / f"{request_id}.json", receipt)
        reconciled = authoring.reconcile_pending(authority.store)
        assert len(reconciled) == 1
        child_id = reconciled[0]["broker_continuation"]
        assert calls == ["First"] and requests[-1] == request_id and len(requests) == 2
    else:
        child_id = first["broker_continuation"]
    parent = authority.store.status(authority.parent)
    assert parent["state"] == "running"
    child = authority.store.status(child_id)
    assert child["state"] == "queued"
    authority.store.transition(child_id, "running")
    child_job = {**job, "job_id": child_id, "request": child["request"]}
    authoring.run_authoring_job(child_job)
    parent = authority.store.status(authority.parent)
    assert parent["state"] == "completed"
    assert calls == ["First", "Second"]
    assert len(requests) == len(set(requests)) == 3
    rows = parent["result"]["result"]["results"]
    assert [(row["id"], row["value"], row["ok"]) for row in rows] == [
        ("c0", 7, True),
        ("c1", 8, True),
    ]
    assert all(row["explicit_id"] is True and type(row["index"]) is int for row in rows)
    assert parent["result"]["result"]["executed"] == 2
    assert authority.store.status(child_id)["state"] == "completed"


@pytest.mark.parametrize("workflow", ["checkpoint", "save_project"])
def test_broker_confirms_saved_file_before_projecting_stage(tmp_path, workflow):
    path = tmp_path / "saved.zprj"
    operation = {
        "kind": "workflow",
        "workflow": workflow,
        "capability_id": "workflow." + workflow,
        "kwargs": {"path": str(path)},
    }
    plan = {"stage_ids": ["save"], "operations": [operation]}
    context = {"confirmed_prefix": [], "slice_start": 0, "slice_end": 1, "carry": {}}
    envelope = signed({"request_id": "save-file", "operation": operation})
    receipt = signed(
        {
            "request_id": "save-file",
            "capability_id": operation["capability_id"],
            "status": "ok",
            "native_started": True,
            "result": {"path": str(path)},
        }
    )

    def project():
        return authoring._receipt_projection(envelope, receipt, context, secret=SECRET, plan=plan)

    for data in (None, b"", b"saved project"):
        if data is not None:
            path.write_bytes(data)
        result = project()
        if not data:
            assert result["status"] == "error"
            assert result["next_index"] == 0
            assert not result["confirmed_prefix"]
        else:
            assert result["postcondition_state"] == "passed"
            (row,) = result["confirmed_prefix"]
            assert (row["stage_id"], row["operation_index"], row["result_state"]) == (
                "save",
                0,
                "confirmed",
            )
