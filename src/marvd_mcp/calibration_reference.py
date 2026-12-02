"""Durable one-panel/one-avatar reference exports through ordinary authority.

This runner observes an already installed host and settled pattern specimen.
It never imports an avatar, creates another specimen, renews approval or
relabels separate raw exports as an atomic capture or physical calibration.
"""

import time
from pathlib import Path
from uuid import NAMESPACE_URL, UUID, uuid5

from .atomic import atomic_write_json
from .calibration import (
    _host,
    _runtime,
    acquire_export_calibration_lease,
    observe_raw_obj_calibration,
    submit_reference_obj_calibration,
)
from .calibration_resume import (
    _job_wait,
    _lease,
    _persist,
    _submit_once,
    _unsubmitted_or_uncertain,
    observe_pattern_calibration,
)
from .host_export_options_resume import (
    observe_ordinary_export_options_once,
    restore_ordinary_export_options,
)
from .ipc import DispatcherClient
from .lock import InterProcessLock
from .models import DispatchOperation, Risk
from .shared import calibration_cases as cases
from .shared import calibration_targets as targets
from .shared.calibration_scope import require_reference_target_source
from .shared.codec import canonical_bytes, digest, loads, verify
from .shared.native_call_budget import ARGUMENT
from .shared.protocol import strict_uuid

ROLES = ("garment", "avatar", "joint")
PROBES = {role: probe for probe, role in cases.ROLE_EXPORT_PROBES.items()}


def restore_reference_targets(request_id, *, runtime_root, expected_scope):
    """Authenticate original signed catalogue bytes without another native call."""
    from .broker.authoring import _trusted_root

    root = _trusted_root(runtime_root)
    strict_uuid(request_id)
    request = loads((root / "transport_requests" / (request_id + ".json")).read_bytes())
    receipt = loads((root / "responses" / (request_id + ".json")).read_bytes())
    source = {
        "request_id": request_id,
        "request_sha256": digest(request),
        "receipt_sha256": digest(receipt),
    }
    lease = {
        **expected_scope,
        "reference_target_source": source,
        "reference_targets": receipt.get("result", {}).get("targets"),
    }
    catalogue = require_reference_target_source(lease, runtime_root=root)
    return {
        "request_id": request_id,
        "document_scope": expected_scope,
        "targets": catalogue,
        "source": source,
    }


def observe_reference_targets_once(engine, *, pid, expected_scope, record_prepared, timeout=30.0):
    """Publish the fixed target read only after its locator was persisted."""
    if engine.context.mode != "windows_legacy" or engine.context.bridge is not None:
        raise ValueError("CALIBRATION_REFERENCE_ORDINARY_RUNTIME_REQUIRED")
    client = engine.context.dispatcher_factory(pid)
    operation = DispatchOperation(
        kind="workflow",
        capability_id="workflow." + targets.WORKFLOW,
        workflow=targets.WORKFLOW,
        module=None,
        function=None,
        args=[],
        kwargs={ARGUMENT: targets.CALL_LIMIT},
    )
    prepared = client.prepare_request(operation, Risk.READ_ONLY, timeout=timeout)
    record_prepared(prepared.request_id)
    client.submit_prepared(prepared)
    return restore_reference_targets(
        prepared.request_id, runtime_root=engine.context.state_root, expected_scope=expected_scope
    )


def _load_run(path, spec, output_root):
    required = {"run_id", "host_id", "predecessor_request_id", "filenames", "option_values_by_role"}
    if type(spec) is not dict or set(spec) != required:
        raise ValueError("CALIBRATION_REFERENCE_RUN_SPEC_INVALID")
    if str(UUID(spec["run_id"])) != spec["run_id"]:
        raise ValueError("CALIBRATION_REFERENCE_RUN_ID_INVALID")
    strict_uuid(spec["predecessor_request_id"])
    if (
        type(spec["filenames"]) is not dict
        or set(spec["filenames"]) != set(ROLES)
        or type(spec["option_values_by_role"]) is not dict
        or set(spec["option_values_by_role"]) != set(ROLES)
    ):
        raise ValueError("CALIBRATION_REFERENCE_ROLE_INPUTS_REQUIRED")
    filenames = list(spec["filenames"].values())
    if not all(
        type(name) is str
        and name
        and Path(name).name == name
        and Path(name).suffix.lower() == ".obj"
        for name in filenames
    ) or len({name.casefold() for name in filenames}) != len(ROLES):
        raise ValueError("CALIBRATION_REFERENCE_DISTINCT_FILENAMES_REQUIRED")
    for role, values in spec["option_values_by_role"].items():
        if (
            type(values) is not dict
            or values.get("bExportGarment") is not (role != "avatar")
            or values.get("bExportAvatar") is not (role != "garment")
        ):
            raise ValueError("CALIBRATION_REFERENCE_ROLE_OPTIONS_CHANGED")
    output = Path(output_root).resolve()
    if path == output or output in path.parents:
        raise ValueError("CALIBRATION_RUN_JOURNAL_MUST_BE_OUTSIDE_ARTIFACT_ROOT")
    frozen = loads(canonical_bytes(spec))
    intents = {
        role: str(
            uuid5(NAMESPACE_URL, "marvd:calibration-reference:" + spec["run_id"] + ":" + role)
        )
        for role in ROLES
    }
    if path.is_file():
        state = loads(path.read_bytes())
        if (
            state.get("spec") != frozen
            or state.get("spec_sha256") != digest(frozen)
            or state.get("intents") != intents
        ):
            raise ValueError("CALIBRATION_REFERENCE_RUN_INPUT_CHANGED")
        return state
    state = {
        "schema": "calibration_reference_resume_v1",
        "spec": frozen,
        "spec_sha256": digest(frozen),
        "intents": intents,
        "submissions": {},
        "submission_results": {},
        "targets_entering": False,
        "targets_request_id": None,
        "options_entering": False,
        "options_request_id": None,
    }
    atomic_write_json(path, state)
    return state


def _read_unavailable(root, request_id, error):
    """Preserve a known native read refusal separately from missing/unknown data."""
    answer = {
        "state": "observe_only",
        "request_id": request_id,
        "reason_code": "CALIBRATION_REFERENCE_ORIGINAL_UNAVAILABLE",
        "error": str(error),
        "native_resubmission_performed": False,
    }
    if request_id is None:
        return {**answer, "state": "blocked_not_submitted"}
    try:
        observer = DispatcherClient.observer(root)
        receipt = observer._read_response(observer._read_request(request_id))
    except (LookupError, OSError, ValueError, TypeError):
        return answer
    if (
        receipt is not None
        and receipt.get("authenticated_response") is True
        and receipt.get("status") != "ok"
    ):
        return {**answer, "state": "source_unavailable", "native_result": receipt}
    return answer


def _require_export_pairing(row, job, *, role, pattern, predecessor, catalogue, spec):
    """Pair the authenticated export plan with this exact reference experiment."""
    from .shared.calibration_scope import _operation_shape

    lease = row["payload"]
    plan = job["request"]["plan"]
    _operation_shape(plan, lease)  # Reauthenticates option and target originals.
    expected_scope = pattern["document_scope"]
    expected_path = str(
        (Path(pattern["host_policy"]["output_root"]) / spec["filenames"][role]).resolve()
    )
    if (
        row["probe_id"] != PROBES[role]
        or lease["probe_id"] != PROBES[role]
        or row["lease_id"] != lease["lease_id"]
        or row["intent_id"] != job["request"]["intent_id"]
        or row["plan_sha256"] != digest(plan)
        or {key: lease[key] for key in expected_scope} != expected_scope
        or lease["host_policy"] != pattern["host_policy"]
        or lease["source_case_sha256"] != pattern["source_case_sha256"]
        or lease["predecessor_request_id"] != pattern["request_id"]
        or lease["predecessor_intent_id"] != pattern["intent_id"]
        or lease["predecessor_plan_sha256"] != predecessor["plan_sha256"]
        or lease["predecessor_result_sha256"] != digest(pattern["settlement"])
        or lease["reference_target_source"] != catalogue["source"]
        or lease["reference_targets"] != catalogue["targets"]
        or lease["raw_obj_path"] != expected_path
        or lease["raw_obj_options"] != spec["option_values_by_role"][role]
    ):
        raise ValueError("CALIBRATION_REFERENCE_EXPORT_PAIRING_CHANGED")


def resume_reference_calibration(engine, *, run_path, spec, confirmation_tokens=None):
    """Advance fixed garment/avatar/joint exports with three separate stable intents.

    spec freezes run_id, host_id, the settled pattern predecessor request ID,
    three filenames and three explicit typed option dictionaries. Confirmation
    tokens use garment/avatar/joint keys and are never persisted. Existing
    exports and unresolved work are observed before approval expiry is applied
    to the next unsubmitted action.
    """
    root, secret, _, store = _runtime(engine)
    path = Path(run_path).expanduser().resolve()
    confirmations = confirmation_tokens or {}
    if type(confirmations) is not dict or set(confirmations) - set(ROLES):
        raise ValueError("CALIBRATION_REFERENCE_CONFIRMATION_STAGE_INVALID")
    with InterProcessLock(
        "calibration-reference-" + digest(str(path)), timeout=0, directory=store.root / "locks"
    ):
        policy = _host(store, spec["host_id"])
        if not verify(policy, secret):
            raise ValueError("CALIBRATION_HOST_POLICY_SIGNATURE_INVALID")
        state = _load_run(path, spec, policy["output_root"])
        if not set(PROBES.values()) <= set(policy.get("allowed_probes", ())):
            return {
                "state": "source_unavailable",
                "reason_code": "CALIBRATION_REFERENCE_CASES_NOT_APPROVED",
            }
        with store.connect() as connection:
            predecessor = connection.execute(
                "SELECT * FROM calibration_leases WHERE request_id=?",
                (spec["predecessor_request_id"],),
            ).fetchone()
        if predecessor is None:
            raise ValueError("CALIBRATION_REFERENCE_PATTERN_PREDECESSOR_REQUIRED")
        pattern = observe_pattern_calibration(
            engine, lease_id=predecessor["lease_id"], intent_id=predecessor["intent_id"]
        )
        if pattern["host_policy"]["host_id"] != spec["host_id"] or pattern["host_policy"] != policy:
            raise ValueError("CALIBRATION_REFERENCE_PREDECESSOR_HOST_CHANGED")
        scope = pattern["document_scope"]
        raw = {}
        completed = {}
        next_role = None
        for role in ROLES:
            identifier = state["intents"][role]
            job = store.find_intent(identifier)
            lease = _lease(store, identifier, PROBES[role])
            if job is not None:
                waiting = _job_wait(job)
                if waiting is not None:
                    return {**waiting, "role": role, "collected_roles": list(raw)}
                if lease is None:
                    raise ValueError("CALIBRATION_COMPLETED_REFERENCE_LEASE_MISSING")
                raw[role] = observe_raw_obj_calibration(
                    engine, lease_id=lease["lease_id"], intent_id=identifier
                )
                completed[role] = (lease, job)
                continue
            uncertain = _unsubmitted_or_uncertain(state, role, lease)
            if uncertain is not None:
                return {**uncertain, "role": role, "collected_roles": list(raw)}
            next_role = role
            break
        if next_role is None:
            catalogue = restore_reference_targets(
                state["targets_request_id"], runtime_root=root, expected_scope=scope
            )
            for role, (lease, job) in completed.items():
                _require_export_pairing(
                    lease,
                    job,
                    role=role,
                    pattern=pattern,
                    predecessor=predecessor,
                    catalogue=catalogue,
                    spec=spec,
                )
            return {
                "state": "reference_raw_collected",
                "raw_by_role": raw,
                "targets_request_id": state["targets_request_id"],
                "physical_calibration_verified": False,
                "atomic_capture_verified": False,
            }
        if policy.get("expires_at", 0) <= time.time():
            return {
                "state": "approval_expired",
                "reason_code": "CALIBRATION_HOST_POLICY_CHANGED_OR_EXPIRED",
                "next_role": next_role,
                "collected_roles": list(raw),
                "native_resubmission_performed": False,
            }
        try:
            if state["targets_request_id"] is None:
                if state["targets_entering"]:
                    return {
                        "state": "blocked_not_submitted",
                        "reason_code": "CALIBRATION_REFERENCE_READ_NOT_PUBLISHED",
                    }
                _persist(path, state, targets_entering=True)
                observe_reference_targets_once(
                    engine,
                    pid=scope["instance"]["pid"],
                    expected_scope=scope,
                    record_prepared=lambda value: _persist(path, state, targets_request_id=value),
                )
            else:
                restore_reference_targets(
                    state["targets_request_id"], runtime_root=root, expected_scope=scope
                )
        except (LookupError, OSError, ValueError, TypeError) as error:
            return _read_unavailable(root, state["targets_request_id"], error)
        try:
            if state["options_request_id"] is None:
                if state["options_entering"]:
                    return {
                        "state": "blocked_not_submitted",
                        "reason_code": "EXPORT_OPTIONS_PREPARATION_NOT_PUBLISHED",
                    }
                _persist(path, state, options_entering=True)
                options = observe_ordinary_export_options_once(
                    engine,
                    pid=scope["instance"]["pid"],
                    expected_scope=scope,
                    record_prepared=lambda value: _persist(path, state, options_request_id=value),
                )
            else:
                options = restore_ordinary_export_options(
                    state["options_request_id"], runtime_root=root, expected_scope=scope
                )
        except (LookupError, OSError, ValueError, TypeError) as error:
            return _read_unavailable(root, state["options_request_id"], error)
        identifier = state["intents"][next_role]
        leased = acquire_export_calibration_lease(
            engine,
            host_id=spec["host_id"],
            intent_id=identifier,
            predecessor_request_id=spec["predecessor_request_id"],
            option_observation=options,
            option_values=spec["option_values_by_role"][next_role],
            filename=spec["filenames"][next_role],
            probe_id=PROBES[next_role],
            reference_targets_request_id=state["targets_request_id"],
        )
        return _submit_once(
            path,
            state,
            next_role,
            lambda: submit_reference_obj_calibration(
                engine,
                lease_id=leased["lease_id"],
                intent_id=identifier,
                probe_id=PROBES[next_role],
                confirmation_token=confirmations.get(next_role),
            ),
        )
