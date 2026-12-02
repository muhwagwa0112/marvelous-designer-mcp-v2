"""Focused offline transaction checks; synthetic observations are not MD evidence."""

from __future__ import annotations

import json
import sqlite3
import time
from copy import deepcopy
from types import SimpleNamespace
from uuid import uuid4

import pytest

from marvd_mcp import calibration, config
from marvd_mcp.broker import authoring
from marvd_mcp.broker.store import JobStore
from marvd_mcp.ipc import DispatcherClient
from marvd_mcp.models import DispatchOperation, Risk
from marvd_mcp.security import sign_mapping
from marvd_mcp.shared import calibration_cases as cases
from marvd_mcp.shared import calibration_scope as scope
from marvd_mcp.shared import native_call_budget as budget
from marvd_mcp.shared import pump_protocol
from marvd_mcp.shared.authoring_refs import resolve_operation
from marvd_mcp.shared.authoring_scope import admit_native, runtime_key
from marvd_mcp.shared.codec import canonical_bytes, digest, sign

SECRET = b"offline-calibration-transaction-secret!!"


def signed(value):
    value = deepcopy(value)
    value["signature"] = sign_mapping(value, SECRET)
    return value


class CalibrationAuthority:
    def __init__(self, root, monkeypatch, probe_id=cases.PROBE_ID):
        self.monkeypatch = monkeypatch
        self.runtime = root / "runtime"
        self.runtime.mkdir()
        (self.runtime / "secret.bin").write_bytes(SECRET)
        self.store = JobStore(root / "broker")
        monkeypatch.setenv("MARVD_BROKER_ROOT", str(self.store.root))
        monkeypatch.setenv("LOCALAPPDATA", str(root / "local"))
        monkeypatch.setattr(config, "STATE_ROOT", self.runtime)
        self.instance = {
            "pid": 4321,
            "process_start_time": 123456,
            "plugin_session_nonce": "synthetic-offline-instance",
        }
        self.process = {
            "pid": 4321,
            "process_created_at": "offline-created",
            "executable_identity": "offline-executable",
        }
        monkeypatch.setattr(scope, "observe_process_identity", lambda pid: deepcopy(self.process))
        monkeypatch.setattr(pump_protocol, "process_start_time", lambda pid: 123456)
        self.observed = {
            "instance": self.instance,
            "document_id": "offline-doc",
            "document_epoch": 2,
            "plugin_generation": "offline-generation",
            "mutation_ownership_contract": "authoring_v1",
            "scene": {"version": "offline-build", "project_path": "", "pattern_count": 0},
            "stage_reference_contract": "prior_stage_json_v1",
            "native_call_budget_control_contract": budget.CONTROL_CONTRACT,
            "native_call_budget_admission_contract": budget.ADMISSION_CONTRACT,
            "calibration_case_contract": {
                "available": True,
                "source_case_sha256": cases.source_case_sha256(),
            },
        }
        # This is the native read boundary. All policy, grant, journal and CAS
        # functions below remain their real installed implementations.
        monkeypatch.setattr(authoring, "observe_authoring", lambda *_: deepcopy(self.observed))
        self.output = root / "outputs"
        self.output.mkdir()
        marker_path = root / "local/MarvD/MCP/application-launch/md-wmi-launch.json"
        marker_path.parent.mkdir(parents=True)
        marker = {
            "state": "created",
            "attempt_id": "offline-launch",
            "record": {"process_identity": self.process},
        }
        marker_path.write_bytes(canonical_bytes(marker))
        self.host_id = "offline-host"
        install = {
            "contract": "disposable_calibration_host_install_v1",
            "host_id": self.host_id,
            "runtime_root": str(self.runtime.resolve()),
            "output_root": str(self.output),
            "launch_attempt_id": "offline-launch",
            "launch_marker": str(marker_path.resolve()),
            "launch_record_sha256": digest(marker),
            "process_identity": self.process,
            "document_scope": scope.document_scope(self.observed),
            "project_path": "",
            "source_case_sha256": cases.source_case_sha256(),
            "allowed_probes": [probe_id, cases.RAW_OBJ_PROBE_ID],
        }
        approval_scope = {
            key: self.observed[key] for key in ("instance", "document_id", "document_epoch")
        }
        approval_scope["output_roots"] = [str(self.output)]
        expiry = time.time() + 300
        host_approval = signed(
            {
                "receipt_version": 1,
                "intent_id": "offline-install",
                "policy_id": "local_authoring_v1",
                "approval_basis": "consumed_exact_confirmation",
                "capability_id": "internal.calibration.install_disposable_host",
                "risk": "external",
                "scope": approval_scope,
                "confirmation_scope": {
                    key: self.observed[key] for key in ("instance", "document_id", "document_epoch")
                },
                "expires_at": expiry,
                "plan_sha256": digest(install),
                "approval_identity": digest(
                    {
                        "intent_id": "offline-install",
                        "plan": install,
                        "scope": approval_scope,
                        "risk": "external",
                    }
                ),
            }
        )
        policy = {
            **install,
            "contract": "disposable_calibration_host_v1",
            "approval_receipt": host_approval,
            "expires_at": expiry,
        }
        policy["signature"] = sign(policy, SECRET)
        self.engine = SimpleNamespace(
            context=SimpleNamespace(mode="windows_legacy", bridge=None, state_root=self.runtime),
            confirmations=SimpleNamespace(secret=SECRET),
        )
        with self.store.connect() as connection:
            connection.execute(
                "INSERT INTO calibration_hosts VALUES(?,?)",
                (self.host_id, canonical_bytes(policy).decode()),
            )
        self.intent_id = "offline-rectangle"
        result = calibration.acquire_calibration_lease(
            self.engine, host_id=self.host_id, intent_id=self.intent_id, probe_id=probe_id
        )
        self.lease_id = result["lease_id"]
        self.lease = json.loads(self.row()["payload_json"])
        self.plan = calibration._pattern_plan(self.lease)
        self.plan["capability_key"] = runtime_key(self.observed)
        self.plan = budget.with_admission_stages(self.plan)

    def row(self):
        with self.store.connect() as connection:
            return dict(
                connection.execute(
                    "SELECT * FROM calibration_leases WHERE lease_id=?", (self.lease_id,)
                ).fetchone()
            )

    def register(self, plan=None):
        self.plan = self.plan if plan is None else plan
        self.intent = {
            "runtime_root": str(self.runtime),
            "intent_id": self.intent_id,
            "plan": self.plan,
        }
        approval = signed(
            {
                "intent_id": self.intent_id,
                "plan_sha256": digest(self.plan),
                "policy_id": "local_authoring_v1",
                "approval_basis": "installed_local_edit_policy",
                "risk": "mutating",
                "expires_at": time.time() + 200,
                "scope": {
                    key: self.observed[key] for key in ("instance", "document_id", "document_epoch")
                },
            }
        )
        approval["scope"]["output_roots"] = [str(self.output)]
        approval = signed(approval)
        self.grant = authoring.register_authoring_session(
            self.intent, approval, self.instance, store=self.store
        )
        self.request = {
            **self.intent,
            "grant_id": self.grant["grant_id"],
            "approval_receipt": approval,
            "timeout": 2,
            "checkpoint": None,
        }
        return self.grant

    def published(self, *, admission_used=6, bind_instance=False):
        self.register()
        parent = self.store.submit_intent(
            "authoring.operation", self.request, intent_id=self.intent_id
        )
        self.store.transition(parent["job_id"], "running")
        self.job = {
            "job_id": parent["job_id"],
            "kind": "authoring.operation",
            "request": self.request,
            "policy": self.grant,
        }
        context = authoring.initial_context(self.job)
        context["slice_start"] = 1
        # Synthetic prior native read, confined to this offline fixture. The
        # writer's real resolver must carry its actual remaining allowance.
        context["confirmed_prefix"] = [
            {
                "request_id": str(uuid4()),
                "operation_index": 0,
                "stage_id": self.plan["stage_ids"][0],
                "result_state": "confirmed",
                "result": self.observed,
                budget.RESULT: {
                    "contract": budget.CONTRACT,
                    "enforced": True,
                    "limit": 64,
                    "used": admission_used,
                    "remaining": 64 - admission_used,
                },
            }
        ]
        self.attempt = self.store.begin_attempt(parent["job_id"], "authoring", context=context)
        operation = resolve_operation(self.plan, 1, context["confirmed_prefix"])
        client = DispatcherClient(
            lambda _: None,
            secret=SECRET,
            requests_dir=self.runtime / "requests",
            responses_dir=self.runtime / "responses",
            pid=4321,
        )
        self.monkeypatch.setattr(client, "_process_state", lambda *_: "alive")
        if bind_instance:
            client.trigger = None
            self.monkeypatch.setattr(
                client,
                "_ensure_pump",
                lambda *_: {"instance": self.instance, "busy": False, "modal": False},
            )
        self.prepared = client.prepare_request(
            DispatchOperation.model_validate(operation),
            Risk.MUTATING,
            timeout=2,
            ownership_context=authoring.wire_context(self.job, self.attempt),
        )
        self.dispatch = self.store.record_prepared(
            self.attempt["id"], self.prepared.envelope, expected_version=self.attempt["version"]
        )
        self.store.mark_dispatch(self.dispatch["id"], "publishing", expected_version=0)
        self.store.mark_dispatch(self.dispatch["id"], "published", expected_version=1)
        return self.prepared.envelope

    def admit(self):
        return admit_native(
            self.prepared.envelope,
            instance=self.instance,
            observation=self.observed,
            root=self.store.root,
            runtime_root=self.runtime,
        )


@pytest.fixture
def authority(tmp_path, monkeypatch):
    return CalibrationAuthority(tmp_path, monkeypatch)


def test_grant_binding_rolls_back_with_session_insert(authority):
    with authority.store.connect() as connection:
        connection.execute(
            "CREATE TRIGGER fail_session BEFORE INSERT ON authoring_sessions "
            "BEGIN SELECT RAISE(ABORT,'forced session insert'); END"
        )
    with pytest.raises(sqlite3.IntegrityError, match="forced session insert"):
        authority.register()
    assert authority.row()["state"] == "acquired"
    assert authority.row()["grant_id"] is None
    with authority.store.connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM authoring_sessions").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM authoring_owners").fetchone()[0] == 0


def test_native_claim_rolls_back_with_owner_cas(authority):
    authority.published()
    with authority.store.connect() as connection:
        connection.execute(
            "CREATE TRIGGER fail_owner BEFORE UPDATE ON authoring_owners "
            "BEGIN SELECT RAISE(ABORT,'forced owner update'); END"
        )
    with pytest.raises(sqlite3.IntegrityError, match="forced owner update"):
        authority.admit()
    assert authority.row()["state"] == "bound"
    assert authority.row()["request_id"] is None
    with authority.store.connect() as connection:
        assert connection.execute("SELECT state FROM authoring_owners").fetchone()[0] == "idle"
        assert (
            connection.execute("SELECT state FROM authoring_dispatches").fetchone()[0]
            == "published"
        )


def test_duplicate_native_claim_is_refused(authority):
    authority.published()
    claim = authority.admit()
    assert type(claim) is scope.NativeCalibrationClaim
    assert authority.row()["state"] == "claimed"
    with pytest.raises(ValueError, match="AUTHORING_OWNER_STALE"):
        authority.admit()
    assert authority.row()["request_id"] == claim.request_id


@pytest.mark.parametrize("change", ["operation", "source", "budget"])
def test_exact_plan_source_and_budget_are_required_before_bind(authority, change):
    plan = deepcopy(authority.plan)
    if change == "operation":
        plan["operations"][1]["kwargs"]["extra"] = True
    elif change == "source":
        plan["calibration"]["source_case_sha256"] = "0" * 64
    else:
        plan[budget.RESULT]["limit"] = 63
        plan["operations"][0]["kwargs"][budget.ARGUMENT] = 63
    with pytest.raises(ValueError, match="CALIBRATION_"):
        authority.register(plan)
    assert authority.row()["state"] == "acquired"


def test_live_source_change_is_refused_before_native_claim(authority):
    authority.published()
    authority.observed["calibration_case_contract"]["source_case_sha256"] = "0" * 64
    with pytest.raises(ValueError, match="CALIBRATION_INSTALLED_CASE_UNAVAILABLE"):
        authority.admit()
    assert authority.row()["state"] == "bound"


def test_actual_remaining_budget_is_required_before_claim(authority):
    authority.published(admission_used=55)
    with pytest.raises(ValueError, match="CALIBRATION_REMAINING_BUDGET_INSUFFICIENT"):
        authority.admit()
    assert authority.row()["state"] == "bound"


def test_unknown_settlement_remains_claimed_and_cannot_issue_second_specimen(authority):
    envelope = authority.published()
    authority.admit()
    report = {
        "contract": budget.CONTRACT,
        "enforced": True,
        "limit": 58,
        "used": 4,
        "remaining": 54,
    }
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
        status="unknown_outcome",
        capability_id=envelope["operation"]["capability_id"],
        native_started=True,
        changed=True,
        effect_state="unknown",
        postcondition_state="unavailable",
        result={
            "status": "unknown_outcome",
            "native_started": True,
            "changed": True,
            "effect_state": "unknown",
            "postcondition_state": "unavailable",
            budget.RESULT: report,
        },
        **{budget.RESULT: report},
    )
    attempt = authority.store.inspect_attempt(authority.attempt["id"])
    settled = authority.store.settle_attempt(
        authority.attempt["id"],
        request_id=envelope["request_id"],
        receipt=signed(receipt),
        expected_version=attempt["version"],
        validate_receipt=lambda e, r, c: authoring.authenticated_settlement(
            e, r, c, secret=SECRET, plan=authority.plan
        ),
    )
    assert settled["state"] == "unknown"
    assert authority.row()["state"] == "claimed" and authority.row()["result_json"] is not None
    same = calibration.acquire_calibration_lease(
        authority.engine, host_id=authority.host_id, intent_id=authority.intent_id
    )
    assert same["observe_only"] is True and same["state"] == "claimed"
    with pytest.raises(ValueError, match="CALIBRATION_HOST_SPECIMEN_ALREADY_ISSUED"):
        calibration.acquire_calibration_lease(
            authority.engine, host_id=authority.host_id, intent_id="second"
        )


class SyntheticPatternApi:
    def __init__(self, *, fail_after_create=False):
        self.count, self.calls, self.fail_after_create = 0, [], fail_after_create

    def GetPatternCount(self):
        self.calls.append("GetPatternCount")
        return self.count

    def CreatePatternWithPoints(self, points):
        self.calls.append("CreatePatternWithPoints")
        assert points == list(cases.POINTS)
        self.count += 1
        return 0

    def GetPatternInputInformation(self, index):
        self.calls.append("GetPatternInputInformation")
        if self.fail_after_create:
            raise RuntimeError("synthetic getter failure")
        return "synthetic stable raw outline"

    def GetLineLength(self, index, segment):
        self.calls.append("GetLineLength")
        return [200.0, 100.0, 200.0, 100.0][segment]


for _name, _signatures in cases.SIGNATURES.items():
    getattr(SyntheticPatternApi, _name).__doc__ = "\n".join(sorted(_signatures))


def test_asymmetric_case_keeps_separate_exact_claim_and_eleven_call_tail(tmp_path, monkeypatch):
    import math

    from marvd_mcp.shared.workflow_results import normalize_workflow_result

    authority = CalibrationAuthority(tmp_path, monkeypatch, probe_id=cases.ASYMMETRIC_PROBE_ID)
    envelope = authority.published()
    claim = authority.admit()

    class AsymmetricApi(SyntheticPatternApi):
        def CreatePatternWithPoints(self, points):
            self.calls.append("CreatePatternWithPoints")
            assert points == list(cases.ASYMMETRIC_POINTS)
            self.count += 1
            return 0

        def GetLineLength(self, index, segment):
            self.calls.append("GetLineLength")
            points = cases.ASYMMETRIC_POINTS
            return math.dist(points[segment][:2], points[(segment + 1) % 5][:2])

    for name, signatures in cases.SIGNATURES.items():
        getattr(AsymmetricApi, name).__doc__ = "\n".join(sorted(signatures))
    api = AsymmetricApi()
    counter = budget.NativeCallBudget(58)
    counter.used = 48  # Ten calls cannot cover this case's eleven-call tail.
    refused = cases.asymmetric2d_v1(
        envelope["operation"]["kwargs"], budget.wrap(api, counter), claim=claim
    )
    assert refused["status"] == "precondition_failed" and not api.calls and api.count == 0
    result = cases.asymmetric2d_v1(envelope["operation"]["kwargs"], api, claim=claim)
    assert result["status"] == "ok" and len(api.calls) == result[budget.RESULT]["used"] == 11
    assert len(result["raw_segment_lengths"]) == 5 and result["physical_unit_qualified"] is False
    assert (
        normalize_workflow_result(cases.ASYMMETRIC_WORKFLOW, result, native_started=True)["status"]
        == "ok"
    )
    assert (
        cases.rectangle2d_v1(envelope["operation"]["kwargs"], AsymmetricApi(), claim=claim)[
            "status"
        ]
        == "precondition_failed"
    )


def test_fixed_rectangle_uses_exactly_ten_synthetic_native_calls(authority):
    envelope = authority.published()
    claim = authority.admit()
    api = SyntheticPatternApi()
    result = cases.rectangle2d_v1(envelope["operation"]["kwargs"], api, claim=claim)
    assert result["status"] == "ok"
    assert result[budget.RESULT]["used"] == 10 and len(api.calls) == 10
    assert api.count == 1 and result["physical_unit_qualified"] is False


def test_rectangle_preserves_counter_and_refuses_unaffordable_tail_without_mutation(authority):
    envelope = authority.published()
    claim = authority.admit()
    api = SyntheticPatternApi()
    counter = budget.NativeCallBudget(58)
    counter.used = 49
    result = cases.rectangle2d_v1(
        envelope["operation"]["kwargs"], budget.wrap(api, counter), claim=claim
    )
    assert result["status"] == "precondition_failed" and result["native_started"] is False
    assert result["reason_code"] == "NATIVE_CALL_BUDGET_INSUFFICIENT"
    assert counter.used == 49 and api.count == 0 and api.calls == []


def test_rectangle_failure_after_mutation_is_unknown_without_retry(authority):
    envelope = authority.published()
    claim = authority.admit()
    api = SyntheticPatternApi(fail_after_create=True)
    result = cases.rectangle2d_v1(envelope["operation"]["kwargs"], api, claim=claim)
    assert result["status"] == "unknown_outcome" and result["effect_state"] == "unknown"
    assert result["native_started"] is True and result["changed"] is True
    assert api.count == 1 and api.calls.count("CreatePatternWithPoints") == 1
    assert result[budget.RESULT]["used"] == 4


def test_signed_rectangle_predecessor_issues_exactly_one_raw_export_lease(authority):
    from marvd_mcp.host_export_options import observe_ordinary_export_options
    from marvd_mcp.presets.export_profiles import EXPORT_FIELD_TYPES
    from marvd_mcp.shared.calibration_options import CALL_LIMIT, WORKFLOW

    envelope = authority.published(bind_instance=True)
    claim = authority.admit()
    result = cases.rectangle2d_v1(
        envelope["operation"]["kwargs"], SyntheticPatternApi(), claim=claim
    )
    assert result["status"] == "ok"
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
        capability_id=envelope["operation"]["capability_id"],
        native_started=True,
        changed=True,
        effect_state="applied",
        postcondition_state="passed",
        evidence_origin="md_native",
        native_execution={
            "contract": "ordinary_fixed_calibration_v1",
            "operation_sha256": digest(envelope["operation"]),
            "source_case_sha256": cases.source_case_sha256(),
            "lease_id": authority.lease_id,
        },
        result=result,
        **{budget.RESULT: result[budget.RESULT]},
    )
    receipt = signed(receipt)
    for directory, value in (("transport_requests", envelope), ("responses", receipt)):
        path = authority.runtime / directory / (envelope["request_id"] + ".json")
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(canonical_bytes(value))
    attempt = authority.store.inspect_attempt(authority.attempt["id"])
    settled = authority.store.settle_attempt(
        authority.attempt["id"],
        request_id=envelope["request_id"],
        receipt=receipt,
        expected_version=attempt["version"],
        validate_receipt=lambda e, r, c: authoring.authenticated_settlement(
            e, r, c, secret=SECRET, plan=authority.plan
        ),
    )
    assert settled["state"] == "confirmed" and authority.row()["state"] == "settled"

    # The ordinary read boundary returns signed synthetic DTO descriptors. The
    # installed observer still opens and authenticates both original files.
    option_values = {
        name: {"bool": False, "int": 0, "float": 1.0}[kind]
        for name, kind in EXPORT_FIELD_TYPES.items()
    }
    option_values["bExportGarment"] = True
    descriptors = sorted(EXPORT_FIELD_TYPES)
    option_report = {
        "contract": budget.CONTRACT,
        "enforced": True,
        "limit": CALL_LIMIT,
        "used": len(descriptors) + 1,
        "remaining": CALL_LIMIT - len(descriptors) - 1,
    }
    option_result = {
        "status": "ok",
        "changed": False,
        "effect_state": "none",
        "postcondition_state": "passed",
        "native_started": True,
        "success_scope": "raw_export_option_fields_readback",
        budget.RESULT: option_report,
        "contract": "raw_export_option_observation_v1",
        "document_scope": scope.document_scope(authority.observed),
        "descriptor_fields": descriptors,
        "descriptor_sha256": digest(descriptors),
        "observed_option_types": EXPORT_FIELD_TYPES,
        "defaults": option_values,
        "field_errors": {},
        "physical_calibration_verified": False,
        "export_return_contract": {
            "module": "export_api",
            "function": "ExportOBJW",
            "callable": True,
            "signature_text": (
                'ExportOBJW(arg0: str, arg1: Marvelous::ImportExportOption) -> List[str]'
            ),
            "rule": "ArtifactSet",
            "available": True,
        },
    }
    option_id = str(uuid4())
    operation = {
        "kind": "workflow",
        "capability_id": "workflow." + WORKFLOW,
        "workflow": WORKFLOW,
        "module": None,
        "function": None,
        "args": [],
        "kwargs": {budget.ARGUMENT: CALL_LIMIT},
    }
    option_request = signed(
        {
            "protocol_version": 2,
            "request_id": option_id,
            "session_id": str(uuid4()),
            "created_at": "2026-11-16T00:00:00+00:00",
            "deadline_at": "2026-11-16T00:01:00+00:00",
            "risk": "read_only",
            "target_pid": authority.instance["pid"],
            "target_instance": authority.instance,
            "operation": operation,
        }
    )
    option_receipt = {
        key: option_request[key]
        for key in ("protocol_version", "request_id", "session_id", "target_pid", "target_instance")
    }
    option_receipt.update(
        status="ok",
        capability_id=operation["capability_id"],
        changed=False,
        effect_state="none",
        postcondition_state="passed",
        native_started=True,
        evidence_origin="md_native",
        native_execution={
            "contract": "ordinary_fixed_option_observation_v1",
            "operation_sha256": digest(operation),
            "source_case_sha256": None,
            "lease_id": None,
        },
        result=option_result,
        **{budget.RESULT: option_report},
    )
    option_receipt = signed(option_receipt)
    for directory, value in (("transport_requests", option_request), ("responses", option_receipt)):
        (authority.runtime / directory / (option_id + ".json")).write_bytes(canonical_bytes(value))
    authority.engine.workflow = lambda *args, **kwargs: {
        "authenticated_response": True,
        "status": "ok",
        "request_id": option_id,
        "result": option_result,
    }
    observation = observe_ordinary_export_options(authority.engine, pid=authority.instance["pid"])
    issued = calibration.acquire_export_calibration_lease(
        authority.engine,
        host_id=authority.host_id,
        intent_id="offline-raw-export",
        predecessor_request_id=envelope["request_id"],
        option_observation=observation,
        option_values=option_values,
    )
    assert issued["state"] == "acquired" and issued["observe_only"] is False
    with authority.store.connect() as connection:
        export = json.loads(
            connection.execute(
                "SELECT payload_json FROM calibration_leases WHERE lease_id=?",
                (issued["lease_id"],),
            ).fetchone()[0]
        )
    plan = calibration._raw_obj_plan(export)
    assert authority.lease["native_call_limit"] == 64  # Pattern reservation is unchanged.
    assert export["native_call_limit"] == 128  # New exports include DTO calls.
    api = plan["operations"][0]
    assert api == {
        "kind": "api",
        "capability_id": "api.export_api.ExportOBJW",
        "workflow": None,
        "module": "export_api",
        "function": "ExportOBJW",
        "args": [
            str(authority.output / "rectangle-raw.obj"),
            {"$codec": "native", "type": "ImportExportOption", "fields": option_values},
        ],
        "kwargs": {budget.ARGUMENT: 128},
    }
    assert plan["calibration"]["source_case_sha256"] == cases.source_case_sha256()
    assert export["predecessor_plan_sha256"] == digest(authority.plan)
    assert export["option_source_receipts"][0]["receipt_sha256"] == digest(option_receipt)
    assert not (authority.output / "rectangle-raw.obj").exists()
    with pytest.raises(ValueError, match="CALIBRATION_EXPORT_PREDECESSOR_ALREADY_ISSUED"):
        calibration.acquire_export_calibration_lease(
            authority.engine,
            host_id=authority.host_id,
            intent_id="second-raw-export",
            predecessor_request_id=envelope["request_id"],
            option_observation=observation,
            option_values=option_values,
        )
    with authority.store.connect() as connection:
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM calibration_leases WHERE probe_id=?",
                (cases.RAW_OBJ_PROBE_ID,),
            ).fetchone()[0]
            == 1
        )
