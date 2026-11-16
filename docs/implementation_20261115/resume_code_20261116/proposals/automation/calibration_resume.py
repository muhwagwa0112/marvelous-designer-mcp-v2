"""UNAPPLIED proposal: src/marvd_mcp/calibration_resume.py.

Internal one-turn coordinator, not a new MCP tool. The JSON file coordinates
stable identifiers only. Existing broker grants, native receipts and lease
tables remain the authorities. No loop polls or repeats native requests.
"""
from __future__ import annotations

from pathlib import Path
import time
from uuid import UUID, NAMESPACE_URL, uuid5

from .atomic import atomic_write_json
from .authoring_activation import (
    AuthoringContextUnavailable, UNKNOWN_CONTEXT_ERRORS,
    recover_authoring_context_once,
)
from .calibration import (
    _runtime, _host,
    install_disposable_calibration_host, acquire_calibration_lease,
    submit_rectangle2d_calibration, acquire_export_calibration_lease,
    submit_raw_obj_calibration, observe_raw_obj_calibration,
)
from .host_export_options_resume import (
    observe_ordinary_export_options_once, restore_ordinary_export_options,
)
from .ipc import DispatcherClient
from .lock import InterProcessLock
from .shared import calibration_cases as case
from .shared.codec import canonical_bytes, digest, loads, verify


def _load_run(path, spec):
    # spec contains only run_id, launch_attempt_id, output_root and filename.
    if set(spec) != {"run_id", "launch_attempt_id", "output_root", "filename"}:
        raise ValueError("CALIBRATION_RUN_SPEC_FIELDS_INVALID")
    if str(UUID(spec["run_id"])) != spec["run_id"]:
        raise ValueError("CALIBRATION_RUN_ID_INVALID")
    output = Path(spec["output_root"]).expanduser().resolve()
    if path == output or output in path.parents:
        # Host installation requires its artifact root not to exist yet.
        raise ValueError("CALIBRATION_RUN_JOURNAL_MUST_BE_OUTSIDE_ARTIFACT_ROOT")
    frozen = loads(canonical_bytes(spec))
    if path.is_file():
        state = loads(path.read_bytes())
        if state["spec"] != frozen or state["spec_sha256"] != digest(frozen):
            raise ValueError("CALIBRATION_RUN_INPUT_CHANGED")
        return state
    state = {
        "schema": "calibration_resume_v1", "spec": frozen,
        "spec_sha256": digest(frozen),
        "intents": {name: str(uuid5(NAMESPACE_URL,
            "marvd:calibration-run:" + spec["run_id"] + ":" + name))
            for name in ("host", "rectangle", "export")},
        "host_id": None, "submissions": {}, "submission_results": {}, "options_request_id": None,
        "options_entering": False, "option_values": None,
    }
    atomic_write_json(path, state)
    return state


def _persist(path, state, **changes):
    state.update(changes)
    atomic_write_json(path, state)


def _lease(store, intent_id, probe_id):
    with store.connect() as connection:
        row = connection.execute(
            "SELECT * FROM calibration_leases WHERE intent_id=?", (intent_id,)
        ).fetchone()
    if row is None:
        return None
    row = dict(row)
    row["payload"] = loads(row["payload_json"])
    if row["probe_id"] != probe_id or row["payload"]["probe_id"] != probe_id:
        raise ValueError("CALIBRATION_RUN_LEASE_CONFLICT")
    return row


def _job_wait(job):
    # _authoring_wait(..., as_job=True) returns 'submitted' even for an existing
    # completed job. The durable JobStore state decides the resume branch.
    if job["state"] == "completed":
        return None
    observe_only = job["state"] in {"unknown", "failed", "cancelled", "blocked"}
    return {
        "state": "observe_only" if observe_only else "waiting_job",
        "job_id": job["job_id"], "job_state": job["state"],
        "native_resubmission_performed": False,
        "result": job.get("result"),
    }


def _unsubmitted_or_uncertain(state, name, lease_row):
    marker = state["submissions"].get(name)
    if lease_row is not None and lease_row["state"] != "acquired":
        return {"state": "observe_only", "intent_id": state["intents"][name],
                "lease_state": lease_row["state"],
                "reason_code": "CALIBRATION_LEASE_WITHOUT_LOCATED_PARENT"}
    if marker in (None, "input_required"):
        return None
    answer = state.get("submission_results", {}).get(name, {})
    known_none = (answer.get("native_started") is False
                  and answer.get("effect_state") == "none"
                  and answer.get("status") in {"precondition_failed", "unavailable_dependency"})
    return {"state": "blocked_not_submitted" if known_none else "observe_only",
            "intent_id": state["intents"][name],
            "reason_code": answer.get("reason_code") or "CALIBRATION_SUBMISSION_UNRESOLVED",
            "submission_result": answer, "native_resubmission_performed": False}


def _rectangle_receipt(root, row):
    if row is None or row["state"] != "settled" or not row["request_id"]:
        raise ValueError("CALIBRATION_RECTANGLE_SETTLEMENT_REQUIRED")
    lease = row["payload"]
    observer = DispatcherClient.observer(root, pid=lease["instance"]["pid"])
    request = observer._read_request(row["request_id"])
    receipt = observer._read_response(request)
    operation = request.get("operation", {})
    context = request.get("authoring_context", {})
    if (operation.get("workflow") != case.WORKFLOW
            or operation.get("kwargs", {}).get("lease_id") != row["lease_id"]
            or request.get("target_instance") != lease["instance"]
            or context.get("document_id") != lease["document_id"]
            or context.get("document_epoch") != lease["document_epoch"]
            or receipt is None or receipt.get("authenticated_response") is not True
            or receipt.get("status") != "ok" or receipt.get("effect_state") != "applied"
            or receipt.get("postcondition_state") != "passed"):
        raise ValueError("CALIBRATION_RECTANGLE_RETURN_UNCONFIRMED")
    return receipt


def _submit_once(path, state, name, callback):
    previous = state["submissions"].get(name)
    if previous not in (None, "input_required"):
        return {"state": "observe_only", "intent_id": state["intents"][name],
                "reason_code": "CALIBRATION_SUBMISSION_UNRESOLVED",
                "native_resubmission_performed": False}
    state["submissions"][name] = "entering"
    atomic_write_json(path, state)
    try:
        answer = callback()
    except Exception:
        # Keep entering: inspect this exact intent even if the acknowledgement was lost.
        raise
    state["submissions"][name] = (
        "input_required" if answer.get("status") == "input_required" else "returned"
    )
    state.setdefault("submission_results", {})[name] = {
        key: answer.get(key) for key in
        ("status", "reason_code", "error", "native_started", "effect_state", "job_id")
    }
    atomic_write_json(path, state)
    return answer


def resume_calibration(engine, *, run_path, spec, confirmation_tokens=None,
                       option_values=None, refresh_registry=False):
    """New internal entry. One bounded advance; call again to observe accepted work.

    confirmation_tokens has host/rectangle/export keys and is never persisted.
    option_values must explicitly name all observed supported export fields.
    No expiration, unknown result, source change or failure generates a new ID.
    """
    root, secret, client, store = _runtime(engine)
    path = Path(run_path).expanduser().resolve()
    confirmations = confirmation_tokens or {}
    if set(confirmations) - {"host", "rectangle", "export"}:
        raise ValueError("CALIBRATION_CONFIRMATION_STAGE_INVALID")
    with InterProcessLock("calibration-run-" + digest(str(path)), timeout=0,
                          directory=store.root / "locks"):
        state = _load_run(path, spec)
        ids = state["intents"]

        # Existing exports can be observed after policy expiry. This branch does
        # not renew authority or issue another export.
        export_job = store.find_intent(ids["export"])
        if export_job is not None:
            waiting = _job_wait(export_job)
            if waiting is not None:
                return waiting
            export_lease = _lease(store, ids["export"], case.RAW_OBJ_PROBE_ID)
            if export_lease is None:
                raise ValueError("CALIBRATION_COMPLETED_EXPORT_LEASE_MISSING")
            raw = observe_raw_obj_calibration(
                engine, lease_id=export_lease["lease_id"], intent_id=ids["export"],
            )
            return {"state": "raw_collected", "raw_obj": raw,
                    "physical_calibration_verified": False,
                    "production_qualification_verified": False}
        export_lease = _lease(store, ids["export"], case.RAW_OBJ_PROBE_ID)
        uncertain = _unsubmitted_or_uncertain(state, "export", export_lease)
        if uncertain is not None:
            return uncertain

        rectangle_job = store.find_intent(ids["rectangle"])
        rectangle_lease, rectangle_receipt = None, None
        if rectangle_job is not None:
            waiting = _job_wait(rectangle_job)
            if waiting is not None:
                return waiting
            rectangle_lease = _lease(store, ids["rectangle"], case.PROBE_ID)
            rectangle_receipt = _rectangle_receipt(root, rectangle_lease)
        else:
            rectangle_lease = _lease(store, ids["rectangle"], case.PROBE_ID)
            uncertain = _unsubmitted_or_uncertain(state, "rectangle", rectangle_lease)
            if uncertain is not None:
                return uncertain

        if state["host_id"] is None:
            try:
                answer = install_disposable_calibration_host(
                    engine, output_root=spec["output_root"],
                    launch_attempt_id=spec["launch_attempt_id"], intent_id=ids["host"],
                    confirmation_token=confirmations.get("host"),
                )
            except AuthoringContextUnavailable as error:
                if (not error.authenticated or not error.request_id
                        or error.native_error not in UNKNOWN_CONTEXT_ERRORS):
                    raise
                observer = DispatcherClient.observer(root)
                failed = observer._read_request(error.request_id)
                recovered = recover_authoring_context_once(
                    engine, store=store, pid=failed["target_pid"],
                    failure_request_id=error.request_id, refresh_registry=refresh_registry,
                )
                # Menu + signed read only. Host approval is a separate next advance.
                return {"state": "dispatcher_ready_resume_host", "recovery": recovered,
                        "host_intent_id": ids["host"]}
            if answer.get("status") != "installed":
                return answer  # input_required retains the same host intent.
            _persist(path, state, host_id=answer["host_id"])

        policy = _host(store, state["host_id"])
        if not verify(policy, secret):
            raise ValueError("CALIBRATION_HOST_POLICY_SIGNATURE_INVALID")
        if policy.get("expires_at", 0) <= time.time():
            return {
                "state": "approval_expired", "reason_code": "CALIBRATION_HOST_POLICY_CHANGED_OR_EXPIRED",
                "expires_at": policy.get("expires_at"), "host_id": state["host_id"],
                "rectangle_request_id": rectangle_lease["request_id"] if rectangle_lease else None,
                "historical_rectangle_receipt": rectangle_receipt,
                "export_submitted": False, "native_resubmission_performed": False,
                "note": "Existing host reinstall does not renew this policy; no new lease or intent was created.",
            }

        if rectangle_job is None:
            # If submission already entered, missing acknowledgement is observe-only.
            if state["submissions"].get("rectangle") not in (None, "input_required"):
                return {"state": "observe_only", "intent_id": ids["rectangle"],
                        "reason_code": "CALIBRATION_SUBMISSION_UNRESOLVED"}
            leased = acquire_calibration_lease(
                engine, host_id=state["host_id"], intent_id=ids["rectangle"],
                native_call_limit=case.MAX_JOB_CALLS,
            )
            return _submit_once(path, state, "rectangle", lambda: submit_rectangle2d_calibration(
                engine, lease_id=leased["lease_id"], intent_id=ids["rectangle"],
                timeout=120.0, confirmation_token=confirmations.get("rectangle"),
            ))

        lease = rectangle_lease["payload"]
        scope = {key: lease[key] for key in
                 ("instance", "document_id", "document_epoch", "runtime_key")}
        if state["options_request_id"] is not None:
            try:
                observation = restore_ordinary_export_options(
                    state["options_request_id"], runtime_root=root, expected_scope=scope,
                )
            except (FileNotFoundError, LookupError, ValueError) as error:
                return {"state": "observe_only", "options_request_id": state["options_request_id"],
                        "reason_code": "EXPORT_OPTIONS_ORIGINAL_OBSERVATION_UNAVAILABLE",
                        "error": str(error), "native_resubmission_performed": False}
        else:
            if state["options_entering"]:
                return {"state": "blocked_not_submitted",
                        "reason_code": "EXPORT_OPTIONS_PREPARATION_NOT_PUBLISHED"}
            _persist(path, state, options_entering=True)

            def record_prepared(request_id):
                _persist(path, state, options_request_id=request_id)

            observation = observe_ordinary_export_options_once(
                engine, pid=lease["instance"]["pid"], expected_scope=scope,
                record_prepared=record_prepared, timeout=30.0,
            )

        if state["option_values"] is None:
            if option_values is None:
                return {"state": "explicit_export_options_required",
                        "options_request_id": observation.request_id,
                        "intent_id": ids["export"]}
            _persist(path, state, option_values=loads(canonical_bytes(option_values)))
        elif option_values is not None and digest(option_values) != digest(state["option_values"]):
            raise ValueError("CALIBRATION_EXPORT_INTENT_CHANGED")

        if state["submissions"].get("export") not in (None, "input_required"):
            return {"state": "observe_only", "intent_id": ids["export"],
                    "reason_code": "CALIBRATION_SUBMISSION_UNRESOLVED"}
        leased = acquire_export_calibration_lease(
            engine, host_id=state["host_id"], intent_id=ids["export"],
            predecessor_request_id=rectangle_lease["request_id"],
            option_observation=observation, option_values=state["option_values"],
            filename=spec["filename"], native_call_limit=case.MAX_JOB_CALLS,
        )
        return _submit_once(path, state, "export", lambda: submit_raw_obj_calibration(
            engine, lease_id=leased["lease_id"], intent_id=ids["export"],
            timeout=120.0, confirmation_token=confirmations.get("export"),
        ))
