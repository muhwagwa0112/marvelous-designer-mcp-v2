"""Installed disposable-host calibration through ordinary authoring authority.

These internal functions do not accept ownership flags or calibration evidence
JSON. Host installation requires an exact approval of newly observed launch and
document scope. Execution still uses the Engine's separate approved final plan.
"""

from __future__ import annotations

from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from .broker.client import BrokerClient
from .broker.store import JobStore
from .models import Capability, Risk, Route
from .shared import calibration_cases as case
from .shared.calibration_scope import (
    DEFAULT_EXPORT_JOB_CALLS,
    MAX_EXPORT_JOB_CALLS,
    document_scope,
    require_live_calibration_binding,
    require_settled_calibration_predecessor,
)
from .shared.codec import canonical_bytes, digest, loads, sign, verify


def _require(value, reason):
    if not value:
        raise ValueError(reason)


def _identity(value, reason):
    _require(type(value) is str and bool(value.strip()), reason)
    return value


def _runtime(engine):
    from .broker.authoring import _secret, _trusted_root

    _require(
        engine.context.mode == "windows_legacy" and engine.context.bridge is None,
        "CALIBRATION_ORDINARY_RUNTIME_REQUIRED",
    )
    root = _trusted_root(engine.context.state_root)
    secret = _secret(root)
    _require(engine.confirmations.secret == secret, "CALIBRATION_APPROVAL_AUTHORITY_MISMATCH")
    client = BrokerClient()
    return root, secret, client, JobStore(client.root)


def _host_id(intent_id):
    return str(uuid5(NAMESPACE_URL, "marvd:disposable-calibration-host:" + intent_id))


def _host(store, host_id):
    _identity(host_id, "CALIBRATION_HOST_ID_REQUIRED")
    with store.connect() as connection:
        row = connection.execute(
            "SELECT policy_json FROM calibration_hosts WHERE host_id=?", (host_id,)
        ).fetchone()
    _require(row is not None, "CALIBRATION_INSTALLED_HOST_REQUIRED")
    return loads(row["policy_json"])


def _fresh_host_observation(engine, launch_attempt_id):
    from .broker.authoring import observe_authoring
    from .broker.named_pipe import current_identity
    from .config import LOCAL_APP_DATA, MD_EXE
    from .process import find_md_instances
    from .shared.bootstrap import file_digest
    from .shared.pump_protocol import process_start_time
    from .windows_md_launch import _verify_process

    marker_path = LOCAL_APP_DATA / "MarvD" / "MCP" / "application-launch" / "md-wmi-launch.json"
    marker = loads(marker_path.read_bytes())
    _require(
        marker.get("state") == "created" and marker.get("attempt_id") == launch_attempt_id,
        "CALIBRATION_CREATED_LAUNCH_REQUIRED",
    )
    record = marker.get("record", {})
    caller = current_identity()
    _require(
        marker.get("sid") == caller.sid and marker.get("session_id") == caller.session_id,
        "CALIBRATION_LAUNCH_USER_SESSION_CHANGED",
    )
    process = _verify_process(
        record.get("pid"), caller, Path(MD_EXE).resolve(strict=True), file_digest(Path(MD_EXE))
    )
    _require(process == record.get("process_identity"), "CALIBRATION_LAUNCH_PROCESS_CHANGED")
    instances = find_md_instances()
    _require(
        len(instances) == 1 and instances[0]["pid"] == process["pid"],
        "CALIBRATION_DEDICATED_PROCESS_REQUIRED",
    )
    observed = observe_authoring(engine.context.state_root, process["pid"])
    _require(
        observed["instance"].get("pid") == process["pid"]
        and observed["instance"].get("process_start_time") == process_start_time(process["pid"]),
        "CALIBRATION_DISPATCHER_PROCESS_MISMATCH",
    )
    _require(loads(marker_path.read_bytes()) == marker, "CALIBRATION_LAUNCH_RECORD_CHANGED")
    descriptor = observed.get("calibration_case_contract", {})
    _require(
        descriptor.get("available") is True
        and descriptor.get("source_case_sha256") == case.source_case_sha256(),
        "CALIBRATION_INSTALLED_CASE_UNAVAILABLE",
    )
    scene = observed.get("scene", {})
    _require(type(scene.get("project_path")) is str, "CALIBRATION_PROJECT_PATH_UNOBSERVED")
    return marker_path.resolve(), marker, process, observed


def install_disposable_calibration_host(
    engine,
    *,
    output_root,
    launch_attempt_id,
    intent_id,
    confirmation_token=None,
    specimen_probe=case.PROBE_ID,
    reference_role_exports=False,
):
    """Approve one actually launched disposable document, without launching MD.

    A startup preset/empty path and zero panels are initial preconditions, not a claim
    that every hidden scene facet is absent. Approval is specific to disposal of
    this observed document and these two installed probes.
    """
    _identity(intent_id, "CALIBRATION_STABLE_INTENT_REQUIRED")
    _identity(launch_attempt_id, "CALIBRATION_LAUNCH_ATTEMPT_REQUIRED")
    case.pattern_case(specimen_probe)
    _require(type(reference_role_exports) is bool, "CALIBRATION_REFERENCE_EXPORT_INTENT_INVALID")
    allowed_probes = [specimen_probe, case.RAW_OBJ_PROBE_ID]
    if reference_role_exports:
        allowed_probes.extend(sorted(case.ROLE_EXPORT_PROBES))
    root, secret, client, store = _runtime(engine)
    host_id = _host_id(intent_id)
    with store.connect() as connection:
        previous = connection.execute(
            "SELECT policy_json FROM calibration_hosts WHERE host_id=?", (host_id,)
        ).fetchone()
    output = Path(output_root).expanduser().resolve()
    if previous is not None:
        policy = loads(previous["policy_json"])
        _require(
            verify(policy, secret)
            and policy.get("output_root") == str(output)
            and policy.get("launch_attempt_id") == launch_attempt_id
            and policy.get("allowed_probes") == allowed_probes,
            "CALIBRATION_HOST_INTENT_CONFLICT",
        )
        return {
            "status": "installed",
            "host_id": host_id,
            "observe_only": True,
            "expires_at": policy["expires_at"],
        }
    _require(not output.exists(), "CALIBRATION_FRESH_OUTPUT_ROOT_REQUIRED")
    roots = [Path(path).resolve() for path in (getattr(engine.context, "output_roots", ()) or ())]
    _require(
        any(parent in output.parents for parent in roots), "CALIBRATION_OUTPUT_ROOT_NOT_APPROVED"
    )
    _require(
        root != output and output not in root.parents,
        "CALIBRATION_RUNTIME_OUTPUT_ISOLATION_REQUIRED",
    )
    marker_path, marker, process, observed = _fresh_host_observation(engine, launch_attempt_id)
    project_path = observed["scene"]["project_path"]
    if project_path:
        from .config import MD_EXE

        preset = (
            Path(MD_EXE).resolve(strict=True).parent
            / "Preset"
            / "Project"
            / "MD"
            / "Untitled_MD.zprj"
        )
        _require(
            Path(project_path).resolve(strict=True) == preset.resolve(strict=True),
            "CALIBRATION_NEW_STARTUP_DOCUMENT_REQUIRED",
        )
    _require(
        type(observed["scene"].get("pattern_count")) is int
        and observed["scene"]["pattern_count"] == 0,
        "CALIBRATION_NEW_EMPTY_DOCUMENT_REQUIRED",
    )
    plan = {
        "contract": "disposable_calibration_host_install_v1",
        "host_id": host_id,
        "runtime_root": str(root),
        "launch_attempt_id": launch_attempt_id,
        "launch_marker": str(marker_path),
        "launch_record_sha256": digest(marker),
        "process_identity": process,
        "document_scope": document_scope(observed),
        "project_path": observed["scene"]["project_path"],
        "output_root": str(output),
        "source_case_sha256": case.source_case_sha256(),
        "allowed_probes": allowed_probes,
    }
    from .security import authorize_intent

    capability = Capability(
        id="internal.calibration.install_disposable_host",
        title="Approve disposable calibration host and document",
        domain="settings",
        route=Route.WORKFLOW,
        risk=Risk.EXTERNAL,
    )
    scope = {key: observed[key] for key in ("instance", "document_id", "document_epoch")}
    scope["output_roots"] = [str(output)]
    approval = authorize_intent(
        intent_id=intent_id,
        plan=plan,
        capability=capability,
        scope=scope,
        confirmations=engine.confirmations,
        confirmation_token=confirmation_token,
        local_edits_allowed=False,
    )
    if approval.get("status") == "input_required":
        return {
            **approval,
            "host_id": host_id,
            "intent_id": intent_id,
            "native_started": False,
            "effect_state": "none",
        }
    policy = {
        **plan,
        "contract": "disposable_calibration_host_v1",
        "approval_receipt": approval,
        "expires_at": approval["expires_at"],
    }
    policy["signature"] = sign(policy, secret)
    # The approval binds the exact plan. Check that scope/launch stayed stable
    # before publishing the installed policy; failure cannot authorize a probe.
    check_lease = {
        **document_scope(observed),
        "source_case_sha256": plan["source_case_sha256"],
        "output_root": str(output),
        "launch_attempt_id": launch_attempt_id,
        "expires_at": approval["expires_at"],
        "host_policy": policy,
    }
    from .broker.authoring import observe_authoring

    confirmed = observe_authoring(root, process["pid"])
    _require(
        type(confirmed.get("scene", {}).get("pattern_count")) is int
        and confirmed["scene"]["pattern_count"] == 0,
        "CALIBRATION_DOCUMENT_CHANGED_AFTER_APPROVAL",
    )
    require_live_calibration_binding(
        check_lease, instance=confirmed["instance"], observation=confirmed, runtime_root=root
    )
    with store.connect() as connection:
        connection.execute("BEGIN IMMEDIATE")
        try:
            output.mkdir(parents=True, exist_ok=False)
            connection.execute(
                "INSERT INTO calibration_hosts(host_id,policy_json) VALUES(?,?)",
                (host_id, canonical_bytes(policy).decode()),
            )
            connection.execute("COMMIT")
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
    return {"status": "installed", "host_id": host_id, "expires_at": policy["expires_at"]}


def _existing_lease(store, intent_id, *, host_id, probe_id, predecessor_request_id=None):
    with store.connect() as connection:
        row = connection.execute(
            "SELECT * FROM calibration_leases WHERE intent_id=?", (intent_id,)
        ).fetchone()
    if row is None:
        return None
    lease = loads(row["payload_json"])
    _require(
        lease["host_policy"]["host_id"] == host_id
        and lease["probe_id"] == probe_id
        and lease.get("predecessor_request_id") == predecessor_request_id,
        "CALIBRATION_INTENT_PAYLOAD_CONFLICT",
    )
    return {
        "lease_id": lease["lease_id"],
        "state": row["state"],
        "intent_id": intent_id,
        "observe_only": True,
    }


def _lease_observation(engine, store, host_id, probe_id, intent_id, native_call_limit):
    from .broker.authoring import observe_authoring

    policy = _host(store, host_id)
    _require(probe_id in policy.get("allowed_probes", ()), "CALIBRATION_CASE_NOT_APPROVED")
    minimum = (
        case.pattern_case(probe_id)["minimum_raw_calls"] if probe_id in case.PATTERN_CASES else 1
    )
    maximum = MAX_EXPORT_JOB_CALLS if probe_id in case.RAW_EXPORT_PROBES else case.MAX_JOB_CALLS
    _require(
        type(native_call_limit) is int and minimum <= native_call_limit <= maximum,
        "CALIBRATION_JOB_BUDGET_INVALID",
    )
    observed = observe_authoring(
        engine.context.state_root, policy["document_scope"]["instance"]["pid"]
    )
    lease = {
        "lease_id": str(uuid5(NAMESPACE_URL, "marvd:calibration-lease:" + intent_id)),
        **document_scope(observed),
        "launch_attempt_id": policy["launch_attempt_id"],
        "probe_id": probe_id,
        "source_case_sha256": policy["source_case_sha256"],
        "output_root": policy["output_root"],
        "native_call_limit": native_call_limit,
        "expires_at": policy["expires_at"],
        "host_policy": policy,
    }
    require_live_calibration_binding(
        lease,
        instance=observed["instance"],
        observation=observed,
        runtime_root=engine.context.state_root,
    )
    return lease, observed


def _insert_lease(connection, lease, intent_id):
    connection.execute(
        'INSERT INTO '
        'calibration_leases(lease_id,state,payload_json,intent_id,predecessor_request_id,probe_id)'
        ' '
        "VALUES(?,'acquired',?,?,?,?)",
        (
            lease["lease_id"],
            canonical_bytes(lease).decode(),
            intent_id,
            lease.get("predecessor_request_id"),
            lease["probe_id"],
        ),
    )
    return {
        "lease_id": lease["lease_id"],
        "state": "acquired",
        "intent_id": intent_id,
        "observe_only": False,
    }


def acquire_calibration_lease(
    engine, *, host_id, intent_id, native_call_limit=case.MAX_JOB_CALLS, probe_id=case.PROBE_ID
):
    case.pattern_case(probe_id)
    _identity(intent_id, "CALIBRATION_STABLE_INTENT_REQUIRED")
    root, secret, client, store = _runtime(engine)
    existing = _existing_lease(store, intent_id, host_id=host_id, probe_id=probe_id)
    if existing is not None:
        return existing
    lease, observed = _lease_observation(
        engine, store, host_id, probe_id, intent_id, native_call_limit
    )
    _require(
        observed["scene"].get("pattern_count") == 0, "CALIBRATION_EMPTY_PATTERN_DOCUMENT_REQUIRED"
    )
    with store.connect() as connection:
        connection.execute("BEGIN IMMEDIATE")
        try:
            # A host/document is a single rectangle specimen. A different stable
            # intent is not permission to repeat an unresolved earlier specimen.
            rows = connection.execute("SELECT payload_json FROM calibration_leases").fetchall()
            _require(
                not any(
                    loads(row["payload_json"])["launch_attempt_id"] == lease["launch_attempt_id"]
                    and loads(row["payload_json"])["probe_id"] in case.PATTERN_CASES
                    for row in rows
                ),
                "CALIBRATION_HOST_SPECIMEN_ALREADY_ISSUED",
            )
            answer = _insert_lease(connection, lease, intent_id)
            connection.execute("COMMIT")
            return answer
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise


def acquire_export_calibration_lease(
    engine,
    *,
    host_id,
    intent_id,
    predecessor_request_id,
    option_observation,
    option_values,
    filename="rectangle-raw.obj",
    native_call_limit=DEFAULT_EXPORT_JOB_CALLS,
    probe_id=case.RAW_OBJ_PROBE_ID,
    reference_targets_request_id=None,
):
    """Issue exactly one export lease from a settled authenticated rectangle.

    The option observer's sealed object is authenticated against its original
    signed read response. Caller values are export intent, never field evidence.
    """
    _identity(intent_id, "CALIBRATION_STABLE_INTENT_REQUIRED")
    _identity(predecessor_request_id, "CALIBRATION_PREDECESSOR_REQUEST_REQUIRED")
    _require(probe_id in case.RAW_EXPORT_PROBES, "CALIBRATION_EXPORT_CASE_REQUIRED")
    root, secret, client, store = _runtime(engine)
    existing = _existing_lease(
        store,
        intent_id,
        host_id=host_id,
        probe_id=probe_id,
        predecessor_request_id=predecessor_request_id,
    )
    if existing is not None:
        return existing
    lease, observed = _lease_observation(
        engine, store, host_id, probe_id, intent_id, native_call_limit
    )
    from .host_export_options import authenticate_ordinary_export_options

    options = authenticate_ordinary_export_options(
        option_observation, runtime_root=root, expected_scope=document_scope(observed)
    )
    _require(
        options.get("contract") == "raw_export_option_observation_v1",
        "CALIBRATION_EXPORT_OPTION_SOURCE_INVALID",
    )
    from .shared.calibration_options import require_obj_return_contract

    require_obj_return_contract(options)
    _require(
        type(filename) is str
        and bool(filename)
        and Path(filename).name == filename
        and Path(filename).suffix.lower() == ".obj",
        "CALIBRATION_OBJ_FILENAME_INVALID",
    )
    path = (Path(lease["output_root"]) / filename).resolve()
    _require(path.parent == Path(lease["output_root"]), "CALIBRATION_OUTPUT_PATH_OUTSIDE_ROOT")
    lease.update(
        raw_obj_path=str(path),
        raw_obj_options=loads(canonical_bytes(option_values)),
        unavailable_option_fields=sorted(options["unavailable_field_evidence"]),
        unavailable_field_evidence=options["unavailable_field_evidence"],
        observed_option_types=options["observed_option_types"],
        option_source_receipts=options["source_receipts"],
        option_observation_sha256=digest(options),
    )
    if probe_id in case.ROLE_EXPORT_PROBES:
        from .shared.calibration_scope import require_reference_target_source
        from .shared.protocol import strict_uuid

        request_id = strict_uuid(reference_targets_request_id)
        request = loads((root / "transport_requests" / (request_id + ".json")).read_bytes())
        receipt = loads((root / "responses" / (request_id + ".json")).read_bytes())
        lease["reference_target_source"] = {
            "request_id": request_id,
            "request_sha256": digest(request),
            "receipt_sha256": digest(receipt),
        }
        lease["reference_targets"] = receipt.get("result", {}).get("targets")
        require_reference_target_source(lease, runtime_root=root)
    with store.connect() as connection:
        connection.execute("BEGIN IMMEDIATE")
        try:
            previous = connection.execute(
                "SELECT * FROM calibration_leases WHERE request_id=?", (predecessor_request_id,)
            ).fetchone()
            _require(
                previous is not None
                and previous["state"] == "settled"
                and previous["result_json"] is not None,
                "CALIBRATION_PREDECESSOR_UNCONFIRMED",
            )
            predecessor = loads(previous["payload_json"])
            _require(
                predecessor["host_policy"]["host_id"] == host_id,
                "CALIBRATION_PREDECESSOR_HOST_CHANGED",
            )
            lease.update(
                predecessor_request_id=predecessor_request_id,
                predecessor_intent_id=previous["intent_id"],
                predecessor_plan_sha256=previous["plan_sha256"],
                predecessor_result_sha256=digest(loads(previous["result_json"])),
            )
            require_settled_calibration_predecessor(connection, lease, observed, runtime_root=root)
            # Reuse the existing server validator, including its current budget
            # and workflow projection rules; shared admission also checks these
            # signed originals at the later native boundary.
            from .broker.authoring import authenticated_settlement

            journal = connection.execute(
                'SELECT '
                'd.envelope_json,d.receipt_json,d.settlement_json,a.context_json,j.request_json'
                ' '
                "FROM authoring_dispatches d JOIN authoring_attempts a ON a.id=d.attempt_id "
                "JOIN jobs j ON j.id=a.parent_job_id WHERE d.request_id=?",
                (predecessor_request_id,),
            ).fetchone()
            _require(journal is not None, "CALIBRATION_PREDECESSOR_JOURNAL_MISSING")
            projection = authenticated_settlement(
                loads(journal["envelope_json"]),
                loads(journal["receipt_json"]),
                loads(journal["context_json"]),
                secret=secret,
                plan=loads(journal["request_json"])["plan"],
            )
            _require(
                projection == loads(journal["settlement_json"])
                and projection == loads(previous["result_json"]),
                "CALIBRATION_PREDECESSOR_SETTLEMENT_CHANGED",
            )
            lease["predecessor_result_sha256"] = digest(projection)
            _raw_obj_plan(lease)  # exact typed values and fresh path before issuance
            issued = connection.execute(
                'SELECT lease_id FROM calibration_leases WHERE predecessor_request_id=? AND '
                'probe_id=?',
                (predecessor_request_id, probe_id),
            ).fetchone()
            _require(issued is None, "CALIBRATION_EXPORT_PREDECESSOR_ALREADY_ISSUED")
            answer = _insert_lease(connection, lease, intent_id)
            connection.execute("COMMIT")
            return answer
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise


def _rectangle_plan(lease):
    _require(lease["probe_id"] == case.PROBE_ID, "CALIBRATION_CASE_MISMATCH")
    return _pattern_plan(lease)


def _pattern_plan(lease):
    case.require_paired_source(lease["source_case_sha256"])
    specification = case.pattern_case(lease["probe_id"])
    limit = lease["native_call_limit"]
    _require(
        type(limit) is int and specification["minimum_raw_calls"] <= limit <= case.MAX_JOB_CALLS,
        "CALIBRATION_JOB_BUDGET_INVALID",
    )
    workflow = specification["workflow"]
    return _plan(
        lease,
        {
            "kind": "workflow",
            "capability_id": "workflow." + workflow,
            "workflow": workflow,
            "module": None,
            "function": None,
            "args": [],
            "kwargs": {
                "lease_id": lease["lease_id"],
                "output_root": lease["output_root"],
                "source_case_sha256": lease["source_case_sha256"],
                "_native_call_budget": limit,
            },
        },
        "disposable_raw_calibration",
    )


def _plan(lease, operation, phase):
    metadata = {
        "contract": "disposable_calibration_v1",
        "lease_id": lease["lease_id"],
        "probe_id": lease["probe_id"],
        "source_case_sha256": lease["source_case_sha256"],
    }
    if lease["probe_id"] in case.RAW_EXPORT_PROBES:
        metadata.update(
            {
                key: lease[key]
                for key in (
                    "predecessor_request_id",
                    "predecessor_intent_id",
                    "predecessor_plan_sha256",
                )
            }
        )
    return {
        "calibration": metadata,
        "expected_document_scope": {
            key: lease[key] for key in ("instance", "document_id", "document_epoch", "runtime_key")
        },
        "stage_ids": [lease["probe_id"]],
        "stage_phases": [phase],
        "native_call_budget": {
            "contract": "actual_native_calls_v1",
            "limit": lease["native_call_limit"],
            "scope": "authoring_job_native_calls",
            "prepare_discovery_included": False,
        },
        "operations": [operation],
    }


def _validated_export_options(
    *, probe_id, option_values, unavailable_option_fields, observed_option_types
):
    """Validate an explicit preparation before freezing or issuing its lease."""
    from .adapters.export import _typed_fields
    from .presets.export_profiles import EXPORT_FIELD_TYPES

    _require(probe_id in case.RAW_EXPORT_PROBES, "CALIBRATION_EXPORT_CASE_REQUIRED")
    fields = set(EXPORT_FIELD_TYPES) - set(unavailable_option_fields)
    values = loads(canonical_bytes(option_values))
    _require(
        type(values) is dict
        and set(values) == fields
        and all(observed_option_types.get(name) == EXPORT_FIELD_TYPES[name] for name in fields),
        "CALIBRATION_EXPLICIT_EXPORT_OPTIONS_REQUIRED",
    )
    _typed_fields(values, {name: EXPORT_FIELD_TYPES[name] for name in fields})
    role = case.ROLE_EXPORT_PROBES.get(probe_id, "garment")
    _require(
        values.get("bExportGarment") is (role in {"garment", "joint"})
        and values.get("bExportAvatar") is (role in {"avatar", "joint"}),
        "CALIBRATION_FIXED_EXPORT_TARGET_REQUIRED",
    )
    _require(
        not any(
            values.get(name, False)
            for name in (
                "bExportAnimation",
                "bSaveInZip",
                "bSaveColorWays",
                "bSaveColorWaysSingleFile",
            )
        ),
        "CALIBRATION_STATIC_SINGLE_EXPORT_REQUIRED",
    )
    return values


def _raw_obj_plan(lease):
    case.require_paired_source(lease["source_case_sha256"])
    limit = lease["native_call_limit"]
    _require(
        type(limit) is int and 1 <= limit <= MAX_EXPORT_JOB_CALLS, "CALIBRATION_JOB_BUDGET_INVALID"
    )
    values = _validated_export_options(
        probe_id=lease["probe_id"],
        option_values=lease["raw_obj_options"],
        unavailable_option_fields=lease["unavailable_option_fields"],
        observed_option_types=lease["observed_option_types"],
    )
    if lease["probe_id"] in case.ROLE_EXPORT_PROBES:
        from .shared.calibration_scope import require_reference_target_source

        require_reference_target_source(lease, runtime_root=lease["host_policy"]["runtime_root"])
    root, path = Path(lease["output_root"]).resolve(), Path(lease["raw_obj_path"]).resolve()
    _require(
        path.parent == root and path.suffix.lower() == ".obj" and not path.exists(),
        "CALIBRATION_FRESH_OBJ_PATH_REQUIRED",
    )
    return _plan(
        lease,
        {
            "kind": "api",
            "capability_id": "api.export_api.ExportOBJW",
            "module": "export_api",
            "function": "ExportOBJW",
            "workflow": None,
            "args": [
                str(path),
                {"$codec": "native", "type": "ImportExportOption", "fields": values},
            ],
            "kwargs": {"_native_call_budget": limit},
        },
        "disposable_raw_export",
    )


def _submit(engine, *, lease_id, intent_id, probe_id, timeout, confirmation_token):
    _identity(lease_id, "CALIBRATION_LEASE_ID_REQUIRED")
    _identity(intent_id, "CALIBRATION_STABLE_INTENT_REQUIRED")
    root, secret, client, store = _runtime(engine)
    existing = store.find_intent(intent_id)
    if existing:
        previous = existing["request"]["plan"].get("calibration", {})
        _require(
            previous.get("lease_id") == lease_id and previous.get("probe_id") == probe_id,
            "CALIBRATION_INTENT_PAYLOAD_CONFLICT",
        )
        return engine._authoring_wait(existing, client.root, timeout, True)
    with store.connect() as connection:
        row = connection.execute(
            "SELECT * FROM calibration_leases WHERE lease_id=?", (lease_id,)
        ).fetchone()
    _require(row is not None, "CALIBRATION_TRUSTED_LEASE_REQUIRED")
    lease = loads(row["payload_json"])
    _require(
        lease["lease_id"] == lease_id
        and lease["probe_id"] == probe_id
        and row["intent_id"] == intent_id,
        "CALIBRATION_LEASE_INTENT_CONFLICT",
    )
    _require(row["state"] == "acquired", "CALIBRATION_LEASE_OBSERVE_ONLY")
    pattern = probe_id in case.PATTERN_CASES
    plan = _pattern_plan(lease) if pattern else _raw_obj_plan(lease)
    capability = Capability(
        id="workflow." + case.pattern_case(probe_id)["workflow"]
        if pattern
        else "api.export_api.ExportOBJW",
        title="Collect disposable pattern raw readback"
        if pattern
        else "Export disposable calibration OBJ",
        domain="settings",
        route=Route.WORKFLOW if pattern else Route.PYTHON_API,
        risk=Risk.MUTATING if pattern else Risk.EXTERNAL,
    )
    return engine.authoring_submission(
        plan,
        capability=capability,
        intent_id=intent_id,
        pid=lease["instance"]["pid"],
        confirmation_token=confirmation_token,
        timeout=timeout,
        checkpoint=None,
        as_job=True,
        kind="authoring.operation",
    )


def submit_rectangle2d_calibration(
    engine, *, lease_id, intent_id, timeout=120.0, confirmation_token=None
):
    return _submit(
        engine,
        lease_id=lease_id,
        intent_id=intent_id,
        probe_id=case.PROBE_ID,
        timeout=timeout,
        confirmation_token=confirmation_token,
    )


def submit_raw_obj_calibration(
    engine, *, lease_id, intent_id, timeout=120.0, confirmation_token=None
):
    return _submit(
        engine,
        lease_id=lease_id,
        intent_id=intent_id,
        probe_id=case.RAW_OBJ_PROBE_ID,
        timeout=timeout,
        confirmation_token=confirmation_token,
    )


def submit_reference_obj_calibration(
    engine, *, lease_id, intent_id, probe_id, timeout=120.0, confirmation_token=None
):
    _require(probe_id in case.ROLE_EXPORT_PROBES, "CALIBRATION_REFERENCE_EXPORT_CASE_REQUIRED")
    return _submit(
        engine,
        lease_id=lease_id,
        intent_id=intent_id,
        probe_id=probe_id,
        timeout=timeout,
        confirmation_token=confirmation_token,
    )


def submit_asymmetric2d_calibration(
    engine, *, lease_id, intent_id, timeout=120.0, confirmation_token=None
):
    return _submit(
        engine,
        lease_id=lease_id,
        intent_id=intent_id,
        probe_id=case.ASYMMETRIC_PROBE_ID,
        timeout=timeout,
        confirmation_token=confirmation_token,
    )


def submit_pattern_calibration(
    engine, *, lease_id, intent_id, probe_id=case.PROBE_ID, timeout=120.0, confirmation_token=None
):
    case.pattern_case(probe_id)
    return _submit(
        engine,
        lease_id=lease_id,
        intent_id=intent_id,
        probe_id=probe_id,
        timeout=timeout,
        confirmation_token=confirmation_token,
    )


def observe_raw_obj_calibration(engine, *, lease_id, intent_id):
    """Read the already settled direct export through existing receipt authority."""
    _identity(lease_id, "CALIBRATION_LEASE_ID_REQUIRED")
    _identity(intent_id, "CALIBRATION_STABLE_INTENT_REQUIRED")
    root, secret, client, store = _runtime(engine)
    with store.connect() as connection:
        row = connection.execute(
            "SELECT l.*,d.envelope_json FROM calibration_leases l "
            "LEFT JOIN authoring_dispatches d ON d.request_id=l.request_id WHERE l.lease_id=?",
            (lease_id,),
        ).fetchone()
    _require(
        row is not None
        and row["intent_id"] == intent_id
        and row["probe_id"] in case.RAW_EXPORT_PROBES,
        "CALIBRATION_LEASE_INTENT_CONFLICT",
    )
    _require(
        row["state"] == "settled" and row["request_id"] and row["envelope_json"],
        "CALIBRATION_EXPORT_UNCONFIRMED_OBSERVE_ONLY",
    )
    lease, envelope = loads(row["payload_json"]), loads(row["envelope_json"])
    from .host_measurement_capture import collect_ordinary_obj_raw
    from .ordinary_artifacts import OrdinaryArtifactAuthority

    return collect_ordinary_obj_raw(
        OrdinaryArtifactAuthority(store, root),
        row["request_id"],
        approved_operation=envelope["operation"],
        approved_scope={
            key: lease[key] for key in ("instance", "document_id", "document_epoch", "runtime_key")
        },
    )
