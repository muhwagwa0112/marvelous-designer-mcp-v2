"""Internal producer of current-build seam-source diagnostics.

Native calls use Engine.authoring_submission and its existing approval/writer/budget
journal. This file neither implements a CPX decoder nor registers a production
seam backend. Capturing authentic bytes does not prove their semantic meaning.

Entry points: prepare_capture, submit_capture, archive_capture,
read_capture_archive. The last two perform no SDK calls. Capture never creates
seams, imports a project, converts JSON to CPX, or claims disposable ownership.
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
from pathlib import Path
from uuid import UUID

from .artifacts.paths import checked_path
from .broker.authoring import (
    _position,
    _secret,
    _trusted_root,
    authenticated_settlement,
    observe_authoring,
)
from .broker.client import BrokerClient
from .broker.store import TERMINAL_STATES, JobStore
from .models import Capability, Risk, Route
from .seam_relation_fixtures import fixture_request
from .security import verify_mapping
from .shared.authoring_refs import resolve_operation, validate_plan_refs
from .shared.authoring_scope import (
    GRANT_FIELDS,
    authority_root,
    runtime_key,
    validate_legacy_request,
)
from .shared.codec import canonical_bytes, digest, loads, sign, verify

CONTRACT = "seam_source_raw_capture_v1"
MAX_JSON = 4 * 1024 * 1024
MAX_CPX = 64 * 1024 * 1024
NATIVE_CALL_LIMIT = 256
CAPABILITY = Capability(
    id="api.pattern_api.ExportPatternCPX",
    title="Capture raw seam source from the current document",
    domain="settings",
    route=Route.PYTHON_API,
    risk=Risk.EXTERNAL,
    module="pattern_api",
    function="ExportPatternCPX",
)


def _require(value, reason):
    if not value:
        raise ValueError(reason)


def _uuid(value):
    _require(type(value) is str and str(UUID(value)) == value, "SEAM_CAPTURE_UUID_REQUIRED")
    return value


def _stable_bytes(path, limit):
    """Bounded file bytes and actual host identity; no CPX grammar assumption."""
    path = Path(path)
    before = path.lstat()
    _require(
        stat.S_ISREG(before.st_mode)
        and before.st_nlink == 1
        and not (getattr(before, "st_file_attributes", 0) & 0x400),
        "SEAM_CAPTURE_NONREGULAR_FILE",
    )
    _require(0 <= before.st_size <= limit, "SEAM_CAPTURE_FILE_LIMIT")
    with path.open("rb") as stream:
        opened = os.fstat(stream.fileno())
        raw = stream.read(limit + 1)
        closed = os.fstat(stream.fileno())
    after = path.lstat()

    def key(value):
        return (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_nlink)

    _require(
        key(before) == key(opened) == key(closed) == key(after) and len(raw) == before.st_size,
        "SEAM_CAPTURE_FILE_CHANGED",
    )
    return raw, {
        "path": str(path),
        "bytes": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "device": before.st_dev,
        "inode": before.st_ino,
        "mtime_ns": before.st_mtime_ns,
    }


def _write_new(path, value, *, secret):
    value = {**value, "signature": sign(value, secret)}
    with Path(path).open("xb") as stream:
        stream.write(canonical_bytes(value))
        stream.flush()
        os.fsync(stream.fileno())
    return value


def _read_signed(path, secret):
    raw, _ = _stable_bytes(path, MAX_JSON)
    value = loads(raw)
    _require(verify(value, secret), "SEAM_CAPTURE_RECORD_SIGNATURE_INVALID")
    return value


def _runtime(engine):
    _require(
        engine.context.mode == "windows_legacy" and engine.context.bridge is None,
        "SEAM_CAPTURE_ORDINARY_RUNTIME_REQUIRED",
    )
    root = _trusted_root(engine.context.state_root)
    secret = _secret(root)
    _require(engine.confirmations.secret == secret, "SEAM_CAPTURE_APPROVAL_AUTHORITY_MISMATCH")
    client = BrokerClient()
    _require(
        Path(client.root).resolve() == authority_root().resolve(),
        "SEAM_CAPTURE_REGISTERED_BROKER_REQUIRED",
    )
    return root, secret, client, JobStore(client.root)


def _input_plan(scope, case, path):
    calls = []

    def add(stage, function, args=()):
        allowance = (
            NATIVE_CALL_LIMIT
            if not calls
            else {
                "$stage_ref": {
                    "stage_id": calls[-1][0],
                    "path": ["native_call_budget", "remaining"],
                }
            }
        )
        calls.append(
            (
                stage,
                {
                    "kind": "api",
                    "module": "pattern_api",
                    "function": function,
                    "capability_id": "api.pattern_api." + function,
                    "args": list(args),
                    "kwargs": {"_native_call_budget": allowance},
                    "workflow": None,
                },
            )
        )

    for moment in ("before", "after"):
        add(moment + ":pattern_count", "GetPatternCount")
        add(moment + ":seam_count", "GetSeamlinePairGroupCount")
        for index in range(case["expected_pattern_count"]):
            for field, function in (
                ("name", "GetPatternPieceName"),
                ("input", "GetPatternInputInformation"),
                ("membership", "GetSeamlinePairGroupListInPattern"),
            ):
                add(f"{moment}:pattern:{index}:{field}", function, [index])
        if moment == "before":
            add("cpx", "ExportPatternCPX", [str(path)])
    # Last: absence or an unfamiliar return policy cannot suppress an earlier
    # returned CPX capture. This raw string is not presumed to be sewing data.
    add("stitch_properties", "GetAllStitchProperty")
    return {
        "operations": [operation for _, operation in calls],
        "stage_ids": [stage for stage, _ in calls],
        "stage_phases": ["raw_seam_source"] * len(calls),
        "expected_document_scope": scope,
        "native_call_budget": {
            "contract": "actual_native_calls_v1",
            "limit": NATIVE_CALL_LIMIT,
            "scope": "authoring_job_native_calls",
            "prepare_discovery_included": False,
        },
    }


def prepare_capture(
    engine,
    *,
    capture_root,
    intent_id,
    pid,
    case_id,
    relation_phase="after_creation",
    fixture_request_ids=(),
):
    """Observe the real scope and save one immutable input plan before submission.

    The loaded document is not asserted to match ``case_id``. Producer request
    IDs are leads retained separately, not accepted mutation/semantic evidence.
    Use a different explicit intent for the separately authorized post-reopen
    observation; this routine itself never opens or replaces a document.
    """
    root, secret, _, _ = _runtime(engine)
    _uuid(intent_id)
    _require(type(pid) is int and pid > 0, "SEAM_CAPTURE_PID_REQUIRED")
    _require(relation_phase in {"after_creation", "after_reopen"}, "SEAM_CAPTURE_PHASE_INVALID")
    _require(len(fixture_request_ids) <= 32, "SEAM_CAPTURE_FIXTURE_REFERENCE_LIMIT")
    refs = [_uuid(value) for value in fixture_request_ids]
    case = fixture_request(case_id)
    directory = checked_path(
        Path(capture_root).absolute() / intent_id,
        tuple(Path(x).resolve() for x in engine._guarded_roots()),
        must_exist=False,
    )
    directory.mkdir(parents=True, exist_ok=False)
    observed = observe_authoring(root, pid, resident_only=True)
    scope = {
        "instance": observed["instance"],
        "document_id": observed["document_id"],
        "document_epoch": observed["document_epoch"],
        "runtime_key": runtime_key(observed),
    }
    plan = _input_plan(scope, case, directory / "pattern.cpx")
    record = {
        "contract": CONTRACT,
        "intent_id": intent_id,
        "runtime_root": str(root),
        "directory": str(directory),
        "pid": pid,
        "input_plan": plan,
        "input_plan_sha256": digest(plan),
        "fixture_request": case,
        "fixture_claim_scope": "requested_not_observed",
        "relation_phase": relation_phase,
        "unverified_fixture_request_ids": refs,
        "preparation_observation": observed,
        "scope": scope,
    }
    _write_new(directory / "prepared.json", record, secret=secret)
    return {
        "prepared_path": str(directory / "prepared.json"),
        "intent_id": intent_id,
        "claim_scope": "raw_capture_prepared",
        "production_qualified": False,
    }


def _prepared(path, root, secret):
    path = Path(path).absolute()
    record = _read_signed(path, secret)
    _require(
        record["contract"] == CONTRACT
        and Path(record["runtime_root"]).resolve() == root
        and path.name == "prepared.json"
        and Path(record["directory"]).resolve() == path.parent.resolve()
        and digest(record["input_plan"]) == record["input_plan_sha256"]
        and record["scope"] == record["input_plan"]["expected_document_scope"]
        and record["fixture_request"] == fixture_request(record["fixture_request"]["case_id"]),
        "SEAM_CAPTURE_PREPARATION_MISMATCH",
    )
    _uuid(record["intent_id"])
    return record


def submit_capture(
    engine, *, prepared_path, confirmation_token=None, confirmation_arguments=None, timeout=120.0
):
    """Submit once, or query the original intent. Unknown submission is not replayed."""
    root, secret, client, store = _runtime(engine)
    prepared = _prepared(prepared_path, root, secret)
    old = store.find_intent(prepared["intent_id"])
    if old:
        _require(
            old["request"]["plan"].get("input_plan_sha256") == prepared["input_plan_sha256"],
            "SEAM_CAPTURE_INTENT_PAYLOAD_CONFLICT",
        )
        return engine._authoring_wait(old, client.root, timeout, True)
    directory = Path(prepared["directory"])
    marker = directory / "submission-entered.json"
    if marker.exists():
        # An absent durable row alone is not evidence that the broker never
        # received the old publication. Only explicit input_required is retried,
        # once, with the exact user confirmation; it proves no native entry.
        answer_path = directory / "submission-answer.json"
        if not answer_path.exists():
            return {
                "status": "unknown_outcome",
                "intent_id": prepared["intent_id"],
                "automatic_retry_allowed": False,
                "reason_code": "SEAM_CAPTURE_SUBMISSION_UNCERTAIN",
            }
        answer = _read_signed(answer_path, secret)["answer"]
        if not (
            answer.get("status") == "input_required"
            and answer.get("native_started") is False
            and confirmation_token is not None
        ):
            return {**answer, "automatic_retry_allowed": False}
        marker = directory / "confirmed-submission-entered.json"
        if marker.exists():
            return {
                "status": "unknown_outcome",
                "intent_id": prepared["intent_id"],
                "automatic_retry_allowed": False,
                "reason_code": "SEAM_CAPTURE_SUBMISSION_UNCERTAIN",
            }
        answer_path = directory / "confirmed-submission-answer.json"
    else:
        answer_path = directory / "submission-answer.json"
    _require(not (directory / "pattern.cpx").exists(), "SEAM_CAPTURE_OUTPUT_ALREADY_EXISTS")
    _write_new(
        marker,
        {"intent_id": prepared["intent_id"], "input_plan_sha256": prepared["input_plan_sha256"]},
        secret=secret,
    )
    answer = engine.authoring_submission(
        prepared["input_plan"],
        capability=CAPABILITY,
        intent_id=prepared["intent_id"],
        pid=prepared["pid"],
        confirmation_token=confirmation_token,
        confirmation_arguments=confirmation_arguments,
        timeout=timeout,
        checkpoint=None,
        as_job=True,
        kind="authoring.operation",
    )
    _write_new(answer_path, {"intent_id": prepared["intent_id"], "answer": answer}, secret=secret)
    return answer


class _OriginalReader:
    """Authenticate an original diagnostic event; never issue execution authority.

    This is a new internal reader, not OrdinaryArtifactAuthority. That existing
    class accepts specific export_api path-returning exporters; CPX is a
    pattern_api bool-returning call. No live grant is minted or renewed here.
    Later revocation does not rewrite a formerly admitted signed event.
    """

    def __init__(self, store, root):
        self.root, self.store = _trusted_root(root), store
        _require(
            Path(store.root).resolve() == authority_root().resolve(),
            "SEAM_CAPTURE_REGISTERED_BROKER_REQUIRED",
        )
        self.secret = _secret(self.root)

    def authenticate(self, request_id, *, prepared):
        _uuid(request_id)
        with self.store.connect() as db:
            row = db.execute(
                "SELECT * FROM authoring_dispatches WHERE request_id=?", (request_id,)
            ).fetchone()
            _require(row is not None, "SEAM_CAPTURE_DISPATCH_MISSING")
            dispatch = self.store._dispatch_dict(row)
            attempt = self.store.inspect_attempt(dispatch["attempt_id"])
            parent = self.store.status(attempt["parent_job_id"])
            grant_row = db.execute(
                "SELECT * FROM authoring_sessions WHERE grant_id=?",
                (parent["request"]["grant_id"],),
            ).fetchone()
        _require(grant_row is not None, "SEAM_CAPTURE_GRANT_RECORD_MISSING")
        request, plan = parent["request"], parent["request"]["plan"]
        grant, approval = (
            json.loads(grant_row["grant_json"]),
            json.loads(grant_row["approval_json"]),
        )
        envelope, receipt, saved = dispatch["envelope"], dispatch["receipt"], attempt["context"]
        _require(
            parent["kind"] == "authoring.operation"
            and request["intent_id"] == prepared["intent_id"]
            and plan.get("input_plan_sha256") == prepared["input_plan_sha256"]
            and dispatch["state"] == "settled"
            and dispatch["settlement"] is not None
            and dispatch["entered_at"] is not None
            and dispatch["publishing_at"] is not None,
            "SEAM_CAPTURE_ORIGINAL_NATIVE_RETURN_REQUIRED",
        )
        validate_legacy_request(envelope)
        _require(
            envelope.get("protocol_version") == 2
            and verify_mapping(envelope, self.secret)
            and verify_mapping(approval, self.secret)
            and type(receipt) is dict
            and verify_mapping(receipt, self.secret),
            "SEAM_CAPTURE_ORIGINAL_SIGNATURE_INVALID",
        )
        _require(
            set(grant) == GRANT_FIELDS
            and grant["policy_type"] == "authoring_v1"
            and grant["mutation"] is True
            and grant["policy_id"] == grant_row["policy_id"] == approval.get("policy_id")
            and approval.get("approval_basis")
            in {"installed_local_edit_policy", "consumed_exact_confirmation"}
            and approval == request["approval_receipt"]
            and approval.get("intent_id") == grant["intent_id"] == request["intent_id"]
            and approval.get("plan_sha256") == grant["plan_sha256"] == digest(plan)
            and grant["risk"] == approval.get("risk") == envelope["risk"]
            and grant["expires_at"] == approval.get("expires_at") > dispatch["entered_at"]
            and Path(grant["runtime_root"]).resolve()
            == Path(request["runtime_root"]).resolve()
            == self.root,
            "SEAM_CAPTURE_ORIGINAL_APPROVAL_MISMATCH",
        )
        scope = {key: grant[key] for key in ("instance", "document_id", "document_epoch")}
        scope["runtime_key"] = plan.get("capability_key")
        _require(
            scope == prepared["scope"]
            and scope["runtime_key"] == saved["capability_key"]
            and all(
                approval["scope"].get(key) == grant[key]
                for key in ("instance", "document_id", "document_epoch")
            )
            and approval["scope"].get("output_roots") == grant["allowed_output_roots"]
            and digest(grant["allowed_operations"]) == digest(plan["operations"]),
            "SEAM_CAPTURE_ORIGINAL_SCOPE_MISMATCH",
        )
        context = envelope["authoring_context"]
        _require(
            context["parent_job_id"] == attempt["parent_job_id"]
            and context["attempt_id"] == attempt["id"]
            and context["stage_id"] == attempt["stage_id"]
            and context["intent_id"] == grant["intent_id"]
            and context["grant_id"] == grant["grant_id"] == request["grant_id"]
            and context["grant_sha256"] == digest(grant)
            and context["compiled_plan_sha256"] == saved["compiled_plan_sha256"] == digest(plan)
            and context["document_id"] == grant["document_id"]
            and context["document_epoch"] == saved["document_epoch"] == grant["document_epoch"]
            and context["owner_generation"]
            == saved["owner_generation"]
            == grant["owner_generation"]
            and context["slice_start"] == saved["slice_start"]
            and context["confirmed_prefix_sha256"] == digest(saved["confirmed_prefix"])
            and saved["document_identity"]
            == {"instance": grant["instance"], "document_id": grant["document_id"]}
            and envelope.get("target_instance") == grant["instance"]
            and envelope.get("target_pid") == grant["instance"]["pid"]
            and dispatch["request_sha256"] == digest(envelope),
            "SEAM_CAPTURE_ORIGINAL_JOURNAL_MISMATCH",
        )
        validate_plan_refs(plan)
        index, local = _position(plan, saved["slice_start"])
        operation = resolve_operation(plan, index, saved["confirmed_prefix"])
        _require(
            local == 0 and operation == envelope["operation"],
            "SEAM_CAPTURE_ORIGINAL_OPERATION_MISMATCH",
        )
        raw_request, request_file = _stable_bytes(
            checked_path(self.root / "transport_requests" / (request_id + ".json"), (self.root,)),
            MAX_JSON,
        )
        raw_response, response_file = _stable_bytes(
            checked_path(self.root / "responses" / (request_id + ".json"), (self.root,)), MAX_JSON
        )
        _require(
            loads(raw_request) == envelope and loads(raw_response) == receipt,
            "SEAM_CAPTURE_ORIGINAL_RECORD_CHANGED",
        )
        settlement = authenticated_settlement(
            envelope, receipt, saved, secret=self.secret, plan=plan
        )
        _require(settlement == dispatch["settlement"], "SEAM_CAPTURE_SETTLEMENT_CHANGED")
        return {
            "request_id": request_id,
            "operation_index": index,
            "stage_id": plan["stage_ids"][index],
            "operation": operation,
            "result": receipt.get("result"),
            "status": receipt.get("status"),
            "api_outcome": receipt.get("api_outcome"),
            "native_started": receipt.get("native_started"),
            "evidence_origin": receipt.get("evidence_origin"),
            "native_execution": receipt.get("native_execution"),
            "effect_state": receipt.get("effect_state"),
            "postcondition_state": receipt.get("postcondition_state"),
            "native_call_budget": receipt.get("native_call_budget"),
            "plan_sha256": digest(plan),
            "request_file": request_file,
            "response_file": response_file,
            "request_sha256": digest(envelope),
            "response_sha256": digest(receipt),
            "grant_sha256": digest(grant),
        }


def _copy_original(file_record, destination):
    raw, current = _stable_bytes(file_record["path"], MAX_JSON)
    _require(current == file_record, "SEAM_CAPTURE_ORIGINAL_CHANGED_DURING_ARCHIVE")
    destination = Path(destination)
    if destination.exists():
        previous, _ = _stable_bytes(destination, MAX_JSON)
        _require(previous == raw, "SEAM_CAPTURE_ARCHIVE_FILE_COLLISION")
    else:
        with destination.open("xb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
    return {"name": destination.name, "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}


def _native_cpx_file_hash(source, file_record):
    """Compare bytes with the already-authenticated original signed response.

    A legacy response without an artifact remains host-file evidence. A present
    artifact must match exactly; it never qualifies a CPX schema or seam graph.
    """
    raw, response_file = _stable_bytes(source["response_file"]["path"], MAX_JSON)
    _require(response_file == source["response_file"], "SEAM_CAPTURE_ORIGINAL_RESPONSE_CHANGED")
    receipt = loads(raw)
    artifacts = receipt.get("artifacts")
    if artifacts is None or artifacts == []:
        return False
    operation = source["operation"]
    expected = {key: file_record[key] for key in ("path", "bytes", "sha256")}
    _require(
        operation.get("kind") == "api"
        and operation.get("module") == "pattern_api"
        and operation.get("function") == "ExportPatternCPX"
        and operation.get("args") == [file_record["path"]]
        and source["native_started"] is True
        and source["result"] is True
        and source["status"] == "ok"
        and source["api_outcome"] == "success"
        and source["effect_state"] == "applied"
        and source["postcondition_state"] == "passed"
        and source["evidence_origin"] == "md_native"
        and type(artifacts) is list
        and artifacts == [expected],
        "SEAM_CAPTURE_CPX_NATIVE_ARTIFACT_MISMATCH",
    )
    return True


def _observed_summary(records, prepared):
    rows = {
        row["stage_id"]: row
        for row in records
        if row["native_started"] is True
        and row["status"] == "ok"
        and row["effect_state"] in {"none", "applied", "partial"}
        and row["postcondition_state"] in {"passed", "not_applicable"}
    }
    fields = ["pattern_count", "seam_count"] + [
        f"pattern:{index}:{field}"
        for index in range(prepared["fixture_request"]["expected_pattern_count"])
        for field in ("name", "input", "membership")
    ]
    pairs = [(rows.get("before:" + field), rows.get("after:" + field)) for field in fields]
    stable = all(a is not None and b is not None and a["result"] == b["result"] for a, b in pairs)
    pattern_count = (rows.get("before:pattern_count") or {}).get("result")
    return {
        "catalog_readbacks_equal": stable,
        "expected_pattern_count_matches": type(pattern_count) is int
        and pattern_count == prepared["fixture_request"]["expected_pattern_count"],
        "stitch_properties_request_id": (rows.get("stitch_properties") or {}).get("request_id"),
        "decoded_relations": None,
        "production_qualified": False,
        "reason_code": "CURRENT_BUILD_SEAM_RELATION_DECODER_UNAVAILABLE",
    }


def archive_capture(*, store, runtime_root, prepared_path):
    """Archive original settled events and a returned CPX file, without an SDK call.

    Partial/unknown jobs retain their actual state. Unsettled dispatch IDs are
    recorded as unavailable; they are not fabricated into a completed prefix.
    CPX bytes remain host-file evidence unless the original native response
    contains the exact artifact hash/size/path. No decoded relation is inferred.
    """
    reader = _OriginalReader(store, runtime_root)
    prepared = _prepared(prepared_path, reader.root, reader.secret)
    directory = Path(prepared["directory"])
    if (directory / "capture.json").exists():
        return read_capture_archive(
            store=store, runtime_root=runtime_root, prepared_path=prepared_path
        )
    parent = store.find_intent(prepared["intent_id"])
    _require(parent is not None, "SEAM_CAPTURE_INTENT_NOT_FOUND_NO_REPLAY")
    _require(
        parent["request"]["plan"].get("input_plan_sha256") == prepared["input_plan_sha256"],
        "SEAM_CAPTURE_INTENT_PAYLOAD_CONFLICT",
    )
    if parent["state"] not in TERMINAL_STATES:
        return {
            "status": "pending",
            "job_id": parent["job_id"],
            "job_state": parent["state"],
            "automatic_retry_allowed": False,
            "production_qualified": False,
        }
    with store.connect() as connection:
        dispatches = connection.execute(
            "SELECT d.request_id,d.state,d.receipt_json,d.settlement_json,d.entered_at "
            "FROM authoring_dispatches d JOIN authoring_attempts a ON a.id=d.attempt_id "
            "WHERE a.parent_job_id=? ORDER BY d.prepared_at,d.id",
            (parent["job_id"],),
        ).fetchall()
    _require(
        len(dispatches) <= 2 * len(prepared["input_plan"]["operations"]),
        "SEAM_CAPTURE_DISPATCH_LIMIT",
    )
    records, unavailable = [], []
    for dispatch in dispatches:
        if (
            dispatch["state"] != "settled"
            or not dispatch["receipt_json"]
            or not dispatch["settlement_json"]
            or dispatch["entered_at"] is None
        ):
            unavailable.append(
                {
                    "request_id": dispatch["request_id"],
                    "state": dispatch["state"],
                    "reason_code": "ORIGINAL_NATIVE_SETTLEMENT_UNAVAILABLE",
                }
            )
            continue
        records.append(reader.authenticate(dispatch["request_id"], prepared=prepared))
    records.sort(key=lambda record: record["operation_index"])
    _require(
        len({record["operation_index"] for record in records}) == len(records),
        "SEAM_CAPTURE_DUPLICATE_OPERATION_RECORD",
    )
    originals = directory / "originals"
    originals.mkdir(exist_ok=True)
    for record in records:
        for kind in ("request", "response"):
            record["archived_" + kind] = _copy_original(
                record[kind + "_file"], originals / (record["request_id"] + "." + kind + ".json")
            )
    cpx_rows = [record for record in records if record["stage_id"] == "cpx"]
    cpx = {"state": "unavailable", "native_signed_file_hash": False}
    if len(cpx_rows) == 1:
        source = cpx_rows[0]
        _require(
            source["operation"]["kind"] == "api"
            and source["operation"]["module"] == "pattern_api"
            and source["operation"]["function"] == "ExportPatternCPX"
            and source["operation"]["args"] == [str(directory / "pattern.cpx")],
            "SEAM_CAPTURE_CPX_OPERATION_MISMATCH",
        )
        cpx.update(request_id=source["request_id"], returned_value=source["result"])
        if source["native_started"] is True and source["result"] is True:
            path = checked_path(directory / "pattern.cpx", (directory,), must_exist=False)
            if path.exists():
                _, file_record = _stable_bytes(path, MAX_CPX)
                _require(file_record["bytes"] > 0, "SEAM_CAPTURE_EMPTY_CPX")
                cpx.update(
                    state="raw_file_captured",
                    artifact=file_record,
                    native_signed_file_hash=_native_cpx_file_hash(source, file_record),
                    claim_scope="host_bytes_associated_with_original_bool_return",
                )
            else:
                cpx["reason_code"] = "CPX_TRUE_RETURN_WITHOUT_FILE"
        else:
            cpx["reason_code"] = "CPX_TRUE_NATIVE_RETURN_UNOBSERVED"
    manifest = {
        "contract": CONTRACT,
        "intent_id": prepared["intent_id"],
        "prepared_sha256": digest(prepared),
        "job_id": parent["job_id"],
        "job_state": parent["state"],
        "scope": prepared["scope"],
        "claim_scope": "diagnostic_originals_only",
        "fixture_claim_scope": "requested_not_observed",
        "relation_phase": prepared["relation_phase"],
        "records": records,
        "unavailable_dispatches": unavailable,
        "cpx": cpx,
        "observation": _observed_summary(records, prepared),
        "automatic_retry_allowed": False,
    }
    return _write_new(directory / "capture.json", manifest, secret=reader.secret)


def read_capture_archive(*, store, runtime_root, prepared_path):
    """Pure original reauthentication; no writer, native call or decoder registration.

    Runtime signing authority, original broker rows and original request/response
    files must remain available. A vendor can inspect the exported raw copies,
    but a detached JSON packet is deliberately not a new authority source.
    """
    reader = _OriginalReader(store, runtime_root)
    prepared = _prepared(prepared_path, reader.root, reader.secret)
    directory = Path(prepared["directory"])
    manifest = _read_signed(directory / "capture.json", reader.secret)
    _require(
        manifest["contract"] == CONTRACT
        and manifest["prepared_sha256"] == digest(prepared)
        and manifest["intent_id"] == prepared["intent_id"]
        and manifest["scope"] == prepared["scope"]
        and manifest["claim_scope"] == "diagnostic_originals_only"
        and manifest["observation"]["production_qualified"] is False,
        "SEAM_CAPTURE_MANIFEST_MISMATCH",
    )
    original_records = []
    for saved in manifest["records"]:
        actual = reader.authenticate(saved["request_id"], prepared=prepared)
        _require(
            actual == {k: v for k, v in saved.items() if not k.startswith("archived_")},
            "SEAM_CAPTURE_ARCHIVED_EVENT_CHANGED",
        )
        for kind in ("request", "response"):
            copy = saved["archived_" + kind]
            _require(
                copy["name"] == saved["request_id"] + "." + kind + ".json",
                "SEAM_CAPTURE_ARCHIVED_PATH_INVALID",
            )
            _, current = _stable_bytes(
                checked_path(directory / "originals" / copy["name"], (directory,)), MAX_JSON
            )
            _require(
                current["sha256"] == copy["sha256"] == actual[kind + "_file"]["sha256"]
                and current["bytes"] == copy["bytes"],
                "SEAM_CAPTURE_ARCHIVED_FILE_CHANGED",
            )
        original_records.append(actual)
    _require(
        _observed_summary(original_records, prepared) == manifest["observation"],
        "SEAM_CAPTURE_OBSERVATION_CHANGED",
    )
    if manifest["cpx"]["state"] == "raw_file_captured":
        artifact = manifest["cpx"]["artifact"]
        path = checked_path(Path(artifact["path"]), (directory,))
        _require(path == directory / "pattern.cpx", "SEAM_CAPTURE_CPX_PATH_CHANGED")
        _, current = _stable_bytes(path, MAX_CPX)
        _require(current == artifact, "SEAM_CAPTURE_CPX_BYTES_CHANGED")
        sources = [
            row
            for row in original_records
            if row["request_id"] == manifest["cpx"]["request_id"]
            and row["stage_id"] == "cpx"
            and row["result"] is True
            and row["native_started"] is True
        ]
        _require(len(sources) == 1, "SEAM_CAPTURE_CPX_ORIGINAL_RETURN_CHANGED")
        _require(
            manifest["cpx"]["native_signed_file_hash"]
            is _native_cpx_file_hash(sources[0], current),
            "SEAM_CAPTURE_CPX_PROVENANCE_CHANGED",
        )
    return manifest
