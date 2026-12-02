"""Durable bounded advances through the ordinary calibration path.

Internal one-turn coordinator, not a new MCP tool. The JSON file coordinates
stable identifiers only. Existing broker grants, native receipts and lease
tables remain the authorities. No loop polls or repeats native requests.
"""

from __future__ import annotations

import time
from pathlib import Path
from uuid import NAMESPACE_URL, UUID, uuid5

from .atomic import atomic_write_json
from .authoring_activation import (
    UNKNOWN_CONTEXT_ERRORS,
    AuthoringContextUnavailable,
    reconcile_authoring_activation,
    recover_authoring_context_once,
)
from .calibration import (
    _host,
    _runtime,
    acquire_calibration_lease,
    acquire_export_calibration_lease,
    install_disposable_calibration_host,
    observe_raw_obj_calibration,
    submit_raw_obj_calibration,
    submit_rectangle2d_calibration,
)
from .host_export_options_resume import (
    observe_ordinary_export_options_once,
    restore_ordinary_export_options,
)
from .ipc import DispatcherClient, DispatchPreparationError
from .lock import InterProcessLock
from .shared import calibration_cases as case
from .shared.calibration_scope import DEFAULT_EXPORT_JOB_CALLS
from .shared.codec import canonical_bytes, digest, loads, verify

UNSUBMITTED_MARKERS = (None, "input_required", "not_submitted")


def _load_run(path, spec):
    required = {"run_id", "launch_attempt_id", "output_root", "filename"}
    if not required <= set(spec) or set(spec) - required - {
        "specimen_probe",
        "reference_role_exports",
    }:
        raise ValueError("CALIBRATION_RUN_SPEC_FIELDS_INVALID")
    case.pattern_case(spec.get("specimen_probe", case.PROBE_ID))
    if type(spec.get("reference_role_exports", False)) is not bool:
        raise ValueError("CALIBRATION_REFERENCE_ROLE_APPROVAL_ARGUMENT_INVALID")
    if str(UUID(spec["run_id"])) != spec["run_id"]:
        raise ValueError("CALIBRATION_RUN_ID_INVALID")
    output = Path(spec["output_root"]).expanduser().resolve()
    if path == output or output in path.parents:
        # Host installation requires its artifact root not to exist yet.
        raise ValueError("CALIBRATION_RUN_JOURNAL_MUST_BE_OUTSIDE_ARTIFACT_ROOT")
    frozen = loads(canonical_bytes(spec))
    intents = {
        name: str(uuid5(NAMESPACE_URL, "marvd:calibration-run:" + spec["run_id"] + ":" + name))
        for name in ("host", "rectangle", "export")
    }
    if path.is_file():
        state = loads(path.read_bytes())
        if (
            state["spec"] != frozen
            or state["spec_sha256"] != digest(frozen)
            or state.get("intents") != intents
        ):
            raise ValueError("CALIBRATION_RUN_INPUT_CHANGED")
        return state
    state = {
        "schema": "calibration_resume_v1",
        "spec": frozen,
        "spec_sha256": digest(frozen),
        "intents": intents,
        "host_id": None,
        "submissions": {},
        "submission_results": {},
        "options_request_id": None,
        "options_entering": False,
        "option_values": None,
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
        "job_id": job["job_id"],
        "job_state": job["state"],
        "native_resubmission_performed": False,
        "result": job.get("result"),
    }


def _unsubmitted_or_uncertain(state, name, lease_row):
    marker = state["submissions"].get(name)
    if lease_row is not None and lease_row["state"] != "acquired":
        return {
            "state": "observe_only",
            "intent_id": state["intents"][name],
            "lease_state": lease_row["state"],
            "reason_code": "CALIBRATION_LEASE_WITHOUT_LOCATED_PARENT",
        }
    if marker in UNSUBMITTED_MARKERS:
        return None
    answer = state.get("submission_results", {}).get(name, {})
    known_none = (
        answer.get("native_started") is False
        and answer.get("effect_state") == "none"
        and answer.get("status") in {"precondition_failed", "unavailable_dependency"}
    )
    return {
        "state": "blocked_not_submitted" if known_none else "observe_only",
        "intent_id": state["intents"][name],
        "reason_code": answer.get("reason_code") or "CALIBRATION_SUBMISSION_UNRESOLVED",
        "submission_result": answer,
        "native_resubmission_performed": False,
    }


def _reconcilable_rejection(state, name, lease_row):
    """A returned rejection may be inspected; this never proves non-submission."""
    answer = state.get("submission_results", {}).get(name, {})
    if (
        lease_row is None
        or lease_row["state"] != "acquired"
        or state["submissions"].get(name) != "returned"
        or answer.get("status") != "rejected"
        or answer.get("job_id") is not None
    ):
        return False
    if answer.get("submission_state") == "not_submitted":
        return (
            answer.get("reason_code") == "AUTHORING_ACTIVATION_UNCONFIRMED"
            and answer.get("admission_stage") == "before_grant"
            and answer.get("intent_id") == state["intents"][name]
            and answer.get("lease_id") == lease_row["lease_id"]
            and answer.get("native_started") is False
            and answer.get("effect_state") == "none"
        )
    # 849 persisted the rejection but discarded its detail. Recover the fact
    # of non-submission from authority, never infer the lost cause from this code.
    return (
        answer.get("reason_code") == "args_invalid"
        and answer.get("submission_state") is None
        and answer.get("native_started") in (None, False)
        and answer.get("effect_state") in (None, "none")
    )


def _reconcile_not_submitted(path, state, name, lease_row, *, store, activation):
    from .broker.authoring import calibration_not_submitted

    if not _reconcilable_rejection(state, name, lease_row):
        return None
    if activation is None or activation.get("state") != "ready":
        return {
            "state": "observe_only",
            "intent_id": state["intents"][name],
            "reason_code": "CALIBRATION_REJECTION_ACTIVATION_UNRESOLVED",
            "native_resubmission_performed": False,
        }
    try:
        with calibration_not_submitted(
            store,
            intent_id=state["intents"][name],
            lease_id=lease_row["lease_id"],
        ) as evidence:
            previous = dict(state["submission_results"][name])
            state.setdefault("submission_reconciliations", []).append(
                {
                    "stage": name,
                    "previous_result": previous,
                    "evidence": evidence,
                }
            )
            state["submissions"][name] = "not_submitted"
            atomic_write_json(path, state)
    except ValueError as error:
        return {
            "state": "observe_only",
            "intent_id": state["intents"][name],
            "reason_code": "CALIBRATION_NOT_SUBMITTED_UNPROVEN",
            "error": str(error),
            "native_resubmission_performed": False,
        }
    return None


def _pattern_evidence(root, store, row):
    if row is None or row["state"] != "settled" or not row["request_id"]:
        raise ValueError("CALIBRATION_RECTANGLE_SETTLEMENT_REQUIRED")
    lease = row["payload"]
    from .broker.authoring import _secret, authenticated_settlement
    from .shared.calibration_scope import require_settled_calibration_predecessor

    policy = lease["host_policy"]
    if (
        not verify(policy, _secret(root))
        or policy.get("document_scope")
        != {key: lease[key] for key in ("instance", "document_id", "document_epoch", "runtime_key")}
        or policy.get("source_case_sha256") != lease["source_case_sha256"]
        or policy.get("launch_attempt_id") != lease["launch_attempt_id"]
        or policy.get("output_root") != lease["output_root"]
    ):
        raise ValueError("CALIBRATION_HISTORICAL_HOST_POLICY_CHANGED")
    with store.connect() as connection:
        journal = connection.execute(
            "SELECT d.envelope_json,d.receipt_json,d.settlement_json,a.context_json,j.request_json "
            "FROM authoring_dispatches d JOIN authoring_attempts a ON a.id=d.attempt_id "
            "JOIN jobs j ON j.id=a.parent_job_id WHERE d.request_id=?",
            (row["request_id"],),
        ).fetchone()
        if journal is None or row["result_json"] is None:
            raise ValueError("CALIBRATION_RECTANGLE_JOURNAL_REQUIRED")
        request, receipt = (loads(journal[key]) for key in ("envelope_json", "receipt_json"))
        projection = authenticated_settlement(
            request,
            receipt,
            loads(journal["context_json"]),
            secret=_secret(root),
            plan=loads(journal["request_json"])["plan"],
        )
        if projection != loads(journal["settlement_json"]) or projection != loads(
            row["result_json"]
        ):
            raise ValueError("CALIBRATION_RECTANGLE_SETTLEMENT_CHANGED")
        # This historical check uses the recorded scope and does not claim a
        # current/live document or renew an expired approval.
        successor = {
            **lease,
            "predecessor_request_id": row["request_id"],
            "predecessor_intent_id": row["intent_id"],
            "predecessor_plan_sha256": row["plan_sha256"],
            "predecessor_result_sha256": digest(projection),
        }
        admissions = [
            item.get("result")
            for item in projection.get("confirmed_prefix", [])
            if item.get("operation_index") == 0 and item.get("result_state") == "confirmed"
        ]
        if len(admissions) != 1 or type(admissions[0]) is not dict:
            raise ValueError("CALIBRATION_PATTERN_HISTORICAL_SCOPE_REQUIRED")
        require_settled_calibration_predecessor(
            connection, successor, admissions[0], runtime_root=root, historical=True
        )
    return {
        "contract": "ordinary_calibration_pattern_evidence_v1",
        "lease_id": row["lease_id"],
        "intent_id": row["intent_id"],
        "request_id": row["request_id"],
        "probe_id": row["probe_id"],
        "document_scope": {
            key: lease[key] for key in ("instance", "document_id", "document_epoch", "runtime_key")
        },
        "source_case_sha256": lease["source_case_sha256"],
        "host_policy": lease["host_policy"],
        "raw_result": receipt["result"],
        "request": request,
        "receipt": receipt,
        "settlement": projection,
        "source_receipts": [
            {
                "request_id": request["request_id"],
                "request_sha256": digest(request),
                "receipt_sha256": digest(receipt),
            }
        ],
        "physical_calibration_verified": False,
    }


def observe_pattern_calibration(engine, *, lease_id, intent_id):
    """Read authenticated historical pattern data without a native request.

    Expiry/revocation cannot authorize another action and does not erase genuine
    historical evidence. This return is data, never an approval or qualification.
    """
    root, _, _, store = _runtime(engine)
    with store.connect() as connection:
        row = connection.execute(
            "SELECT * FROM calibration_leases WHERE lease_id=?", (lease_id,)
        ).fetchone()
    if row is None or row["intent_id"] != intent_id or row["probe_id"] not in case.PATTERN_CASES:
        raise ValueError("CALIBRATION_LEASE_INTENT_CONFLICT")
    value = dict(row)
    value["payload"] = loads(value["payload_json"])
    return _pattern_evidence(root, store, value)


def _submit_once(path, state, name, callback):
    previous = state["submissions"].get(name)
    if previous not in UNSUBMITTED_MARKERS:
        return {
            "state": "observe_only",
            "intent_id": state["intents"][name],
            "reason_code": "CALIBRATION_SUBMISSION_UNRESOLVED",
            "native_resubmission_performed": False,
        }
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
        key: answer.get(key)
        for key in (
            "status",
            "reason_code",
            "error",
            "detail",
            "native_started",
            "effect_state",
            "job_id",
            "intent_id",
            "lease_id",
            "submission_state",
            "admission_stage",
        )
    }
    atomic_write_json(path, state)
    return answer


def resume_calibration(
    engine, *, run_path, spec, confirmation_tokens=None, option_values=None, refresh_registry=False
):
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
    with InterProcessLock(
        "calibration-run-" + digest(str(path)), timeout=0, directory=store.root / "locks"
    ):
        state = _load_run(path, spec)
        ids = state["intents"]
        specimen_probe = spec.get("specimen_probe", case.PROBE_ID)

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
                engine,
                lease_id=export_lease["lease_id"],
                intent_id=ids["export"],
            )
            return {
                "state": "raw_collected",
                "raw_obj": raw,
                "physical_calibration_verified": False,
                "production_qualification_verified": False,
            }
        export_lease = _lease(store, ids["export"], case.RAW_OBJ_PROBE_ID)
        uncertain = _unsubmitted_or_uncertain(state, "export", export_lease)
        if uncertain is not None and not _reconcilable_rejection(state, "export", export_lease):
            return uncertain

        rectangle_job = store.find_intent(ids["rectangle"])
        rectangle_lease, rectangle_receipt = None, None
        if rectangle_job is not None:
            waiting = _job_wait(rectangle_job)
            if waiting is not None:
                return waiting
            rectangle_lease = _lease(store, ids["rectangle"], specimen_probe)
            rectangle_receipt = _pattern_evidence(root, store, rectangle_lease)["receipt"]
        else:
            rectangle_lease = _lease(store, ids["rectangle"], specimen_probe)
            uncertain = _unsubmitted_or_uncertain(state, "rectangle", rectangle_lease)
            if uncertain is not None and not _reconcilable_rejection(
                state, "rectangle", rectangle_lease
            ):
                return uncertain

        if state["host_id"] is None:
            try:
                answer = install_disposable_calibration_host(
                    engine,
                    output_root=spec["output_root"],
                    launch_attempt_id=spec["launch_attempt_id"],
                    intent_id=ids["host"],
                    confirmation_token=confirmations.get("host"),
                    specimen_probe=specimen_probe,
                    reference_role_exports=spec.get("reference_role_exports", False),
                )
            except AuthoringContextUnavailable as error:
                if (
                    not error.authenticated
                    or not error.request_id
                    or error.native_error not in UNKNOWN_CONTEXT_ERRORS
                ):
                    raise
                observer = DispatcherClient.observer(root)
                failed = observer._read_request(error.request_id)
                recovered = recover_authoring_context_once(
                    engine,
                    store=store,
                    pid=failed["target_pid"],
                    failure_request_id=error.request_id,
                    refresh_registry=refresh_registry,
                )
                # Menu + signed read only. Host approval is a separate next advance.
                return {
                    "state": "dispatcher_ready_resume_host",
                    "recovery": recovered,
                    "host_intent_id": ids["host"],
                }
            if answer.get("status") != "installed":
                return answer  # input_required retains the same host intent.
            _persist(path, state, host_id=answer["host_id"])

        policy = _host(store, state["host_id"])
        if not verify(policy, secret):
            raise ValueError("CALIBRATION_HOST_POLICY_SIGNATURE_INVALID")
        if policy.get("expires_at", 0) <= time.time():
            return {
                "state": "approval_expired",
                "reason_code": "CALIBRATION_HOST_POLICY_CHANGED_OR_EXPIRED",
                "expires_at": policy.get("expires_at"),
                "host_id": state["host_id"],
                "rectangle_request_id": rectangle_lease["request_id"] if rectangle_lease else None,
                "historical_rectangle_receipt": rectangle_receipt,
                "export_submitted": False,
                "native_resubmission_performed": False,
                "note": (
                    'Existing host reinstall does not renew this policy; no new lease or intent '
                    'was created.'
                ),
            }

        # Successful authoring_context reads do not reconcile a failed activation
        # verification. Do that explicitly before any new lease/native submission.
        activation = reconcile_authoring_activation(
            engine,
            store=store,
            instance=policy["document_scope"]["instance"],
            refresh_registry=refresh_registry,
        )
        for name, lease_row in (("export", export_lease), ("rectangle", rectangle_lease)):
            unresolved = _reconcile_not_submitted(
                path,
                state,
                name,
                lease_row,
                store=store,
                activation=activation,
            )
            if unresolved is not None:
                return unresolved

        if rectangle_job is None:
            # If submission already entered, missing acknowledgement is observe-only.
            if state["submissions"].get("rectangle") not in UNSUBMITTED_MARKERS:
                return {
                    "state": "observe_only",
                    "intent_id": ids["rectangle"],
                    "reason_code": "CALIBRATION_SUBMISSION_UNRESOLVED",
                }
            leased = acquire_calibration_lease(
                engine,
                host_id=state["host_id"],
                intent_id=ids["rectangle"],
                native_call_limit=case.MAX_JOB_CALLS,
                probe_id=specimen_probe,
            )

            def submit_specimen():
                if specimen_probe == case.PROBE_ID:
                    return submit_rectangle2d_calibration(
                        engine,
                        lease_id=leased["lease_id"],
                        intent_id=ids["rectangle"],
                        timeout=120.0,
                        confirmation_token=confirmations.get("rectangle"),
                    )
                from .calibration import submit_pattern_calibration

                return submit_pattern_calibration(
                    engine,
                    lease_id=leased["lease_id"],
                    intent_id=ids["rectangle"],
                    probe_id=specimen_probe,
                    timeout=120.0,
                    confirmation_token=confirmations.get("rectangle"),
                )

            return _submit_once(path, state, "rectangle", submit_specimen)

        lease = rectangle_lease["payload"]
        scope = {
            key: lease[key] for key in ("instance", "document_id", "document_epoch", "runtime_key")
        }
        if state["options_request_id"] is not None:
            try:
                observation = restore_ordinary_export_options(
                    state["options_request_id"],
                    runtime_root=root,
                    expected_scope=scope,
                )
            except (FileNotFoundError, LookupError, ValueError) as error:
                return {
                    "state": "observe_only",
                    "options_request_id": state["options_request_id"],
                    "reason_code": "EXPORT_OPTIONS_ORIGINAL_OBSERVATION_UNAVAILABLE",
                    "error": str(error),
                    "native_resubmission_performed": False,
                }
        else:
            if state["options_entering"]:
                # The existing helper must durably record a locator before its
                # only submit_prepared call. No locator means no publication,
                # including a crash before/during prepare_request in 849.
                _persist(path, state, options_entering=False)
            _persist(path, state, options_entering=True)

            def record_prepared(request_id):
                _persist(path, state, options_request_id=request_id)

            try:
                observation = observe_ordinary_export_options_once(
                    engine,
                    pid=lease["instance"]["pid"],
                    expected_scope=scope,
                    record_prepared=record_prepared,
                    timeout=30.0,
                )
            except DispatchPreparationError as error:
                _persist(
                    path, state, options_entering=False, options_preparation_failure=error.result
                )
                return {
                    "state": "blocked_not_submitted",
                    "reason_code": "EXPORT_OPTIONS_PREPARATION_NOT_PUBLISHED",
                    "preparation_failure": error.result,
                    "native_resubmission_performed": False,
                }

        from .calibration import _validated_export_options
        from .host_export_options import authenticate_ordinary_export_options

        observed_options = authenticate_ordinary_export_options(
            observation, runtime_root=root, expected_scope=scope
        )

        def validated_options(values):
            return _validated_export_options(
                probe_id=case.RAW_OBJ_PROBE_ID,
                option_values=values,
                unavailable_option_fields=observed_options["unavailable_field_evidence"],
                observed_option_types=observed_options["observed_option_types"],
            )

        if state["option_values"] is None:
            if option_values is None:
                return {
                    "state": "explicit_export_options_required",
                    "options_request_id": observation.request_id,
                    "intent_id": ids["export"],
                }
            _persist(path, state, option_values=validated_options(option_values))
        elif option_values is not None and digest(option_values) != digest(state["option_values"]):
            # Older coordinators froze preparation before validating it. Only an
            # invalid, never-leased and never-submitted preparation may change.
            # Submitted/approved intents and valid frozen values remain immutable.
            if export_lease is not None or state["submissions"].get("export") is not None:
                raise ValueError("CALIBRATION_EXPORT_INTENT_CHANGED")
            replacement = validated_options(option_values)
            try:
                validated_options(state["option_values"])
            except ValueError as error:
                rejected = list(state.get("rejected_option_preparations", []))
                rejected.append({"values": state["option_values"], "reason_code": str(error)})
                _persist(
                    path, state, option_values=replacement, rejected_option_preparations=rejected
                )
            else:
                raise ValueError("CALIBRATION_EXPORT_INTENT_CHANGED")
        else:
            validated_options(state["option_values"])

        if state["submissions"].get("export") not in UNSUBMITTED_MARKERS:
            return {
                "state": "observe_only",
                "intent_id": ids["export"],
                "reason_code": "CALIBRATION_SUBMISSION_UNRESOLVED",
            }
        leased = acquire_export_calibration_lease(
            engine,
            host_id=state["host_id"],
            intent_id=ids["export"],
            predecessor_request_id=rectangle_lease["request_id"],
            option_observation=observation,
            option_values=state["option_values"],
            filename=spec["filename"],
            native_call_limit=DEFAULT_EXPORT_JOB_CALLS,
        )
        return _submit_once(
            path,
            state,
            "export",
            lambda: submit_raw_obj_calibration(
                engine,
                lease_id=leased["lease_id"],
                intent_id=ids["export"],
                timeout=120.0,
                confirmation_token=confirmations.get("export"),
            ),
        )
