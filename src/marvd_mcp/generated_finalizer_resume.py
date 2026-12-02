"""Recover only a stopped finalizer's fully recorded, SDK-free last writes.

No native stage, exporter or consumer is entered here. Missing or uncertain
originals leave the broker child unknown. Parent and broker use separate stores;
the signed recovery locator makes a parent-first commit repeatable after a crash.
"""

import sqlite3
from copy import deepcopy
from pathlib import Path

from .generated_candidates import EvidenceRejected
from .security import sign_mapping, verify_mapping
from .shared.codec import canonical_bytes, digest, loads


def _require(value):
    if not value:
        raise EvidenceRejected("GENERATED_FINALIZER_LAST_WRITE_UNCONFIRMED")


def _same(left, right):
    return canonical_bytes(left) == canonical_bytes(right)


def _settled_stages(bridge, job_id, selection, terminal):
    """Authenticate each settled stage against the same original counter chain."""
    from .generated_delivery_completion import _require_native_projection
    from .native_garment_stages import _settled
    from .shared.call_binding import normalize_call
    from .shared.protocol import InstanceIdentity, validate_receipt, validate_request
    from .state.coordinator import InstanceCoordinator

    with bridge.database.connection() as db:
        owner = db.execute(
            "SELECT scope_json FROM native_garment_stage_owners WHERE job_id=?", (job_id,)
        ).fetchone()
        stages = db.execute(
            "SELECT * FROM native_garment_stages WHERE job_id=?", (job_id,)
        ).fetchall()
        requests = db.execute(
            "SELECT * FROM native_garment_stage_requests WHERE job_id=? ORDER BY stage_id,ordinal",
            (job_id,),
        ).fetchall()
    _require(
        owner is not None
        and _same(
            loads(bytes(owner[0])),
            {
                "instance": selection["worker_instance"],
                "config_sha256": bridge.config_sha256,
                "plan_sha256": digest(selection),
            },
        )
    )
    _require(
        stages
        and len(requests) == len(terminal["request_ids"])
        and {row["request_id"] for row in requests} == set(terminal["request_ids"])
    )
    coordinator = InstanceCoordinator(bridge.database)
    identity = InstanceIdentity.from_mapping(selection["worker_instance"])
    grouped = {}
    for row in requests:
        grouped.setdefault(row["stage_id"], []).append(row)
    _require(set(grouped) == {row["stage_id"] for row in stages})
    for stage in stages:
        _require(
            stage["state"] == "settled"
            and stage["result_json"] is not None
            and stage["error_json"] is None
        )
        call, document = loads(bytes(stage["call_json"])), loads(bytes(stage["document_json"]))
        _require(stage["stage_id"] == digest(call["key"]))
        primary = loads(bytes(stage["result_json"]))
        _require(_settled(primary))
        matched = False
        for ordinal, row in enumerate(grouped[stage["stage_id"]]):
            _require(row["ordinal"] == ordinal and row["receipt_json"] is not None)
            request = validate_request(
                loads(bytes(row["request_json"])), bridge.secret, instance=identity
            )
            journal = coordinator.get_request(row["request_id"])
            receipt = validate_receipt(loads(bytes(row["receipt_json"])), request, bridge.secret)
            _require(
                journal["state"] == "responded"
                and _same(journal["payload"], request)
                and _same(journal["receipt"], receipt)
                and request["config_sha256"] == bridge.config_sha256
                and request["document_id"] == document["document_id"]
                and _settled(receipt["operation_result"])
            )
            if row["request_id"] == primary.get("request_id"):
                actual = deepcopy(request["operation"])
                actual["kwargs"].pop("__marvd_guard_v3", None)
                binding = bridge.bindings[call["operation"]["capability_id"]]
                _require(_same(actual, normalize_call(call["operation"], binding)))
                _require_native_projection(primary, receipt["operation_result"])
                matched = True
        _require(matched)


def _recorded_delivery(payload, plan):
    retained = payload.get("delivery")
    _require(
        type(retained) is dict
        and type(retained.get("collected")) is dict
        and retained.get("external_outcome") == "settled"
        and retained.get("output_plan_sha256") == digest(plan)
        and type(retained.get("outputs")) is dict
        and set(retained["outputs"]) == set(plan["exports"])
    )
    exports = {}
    for format, entry in plan["exports"].items():
        output = retained["outputs"][format]
        _require(
            type(output) is dict
            and output.get("state") == "settled"
            and output.get("export_id") == entry["export_id"]
            and output.get("operation_sha256") == digest(entry["operation"])
            and output.get("profile_sha256") == entry["profile_sha256"]
            and type(output.get("result")) is dict
            and output["result"].get("effect_state") != "unknown"
        )
        consumer = output.get("consumer")
        _require(
            (consumer is None and not plan["require_consumer"])
            or (type(consumer) is dict and consumer.get("state") == "settled")
        )
        exports[format] = deepcopy(output["result"])
    observed = retained["collected"]
    return {
        "output_plan_sha256": digest(plan),
        "exports": exports,
        "semantics": deepcopy(observed["semantics"]),
        "garment_quality": deepcopy(observed["garment_quality"]),
        "external_outcome": "settled",
    }


def _recorded_reopen(bridge, row, selection, grant, terminal):
    from .adapters.project import compile_open_project
    from .broker.documents import normalize_path
    from .generated_delivery_completion import _read_native_receipt, _require_native_projection
    from .shared.call_binding import normalize_call
    from .shared.codec import NativeCodec

    _require(
        row is not None
        and row["state"] == "reopened_pending_semantics"
        and row["grant_sha256"] == digest(grant)
        and row["result_json"] is not None
    )
    payload, reopened = loads(bytes(row["payload_json"])), loads(bytes(row["result_json"]))
    previous = selection["initial_document"]
    operation = compile_open_project(selection["verifier_local_path"])
    _require(
        _same(payload["selection"], selection)
        and payload["initial_document"] == previous
        and _same(payload["operation"], operation)
        and reopened["finalize_action_id"] == selection["finalize_action_id"]
        and reopened["selection_sha256"] == digest(selection)
        and reopened["previous_document"] == previous
        and reopened["current_document"]
        == {"document_id": previous["document_id"], "generation": previous["generation"] + 1}
    )
    request, receipt = _read_native_receipt(
        bridge, reopened["reopen_receipt"]["request_id"], selection["worker_instance"]
    )
    _require_native_projection(reopened["reopen_receipt"], receipt["operation_result"])
    actual = deepcopy(request["operation"])
    actual["kwargs"].pop("__marvd_guard_v3", None)
    binding = bridge.bindings[operation["capability_id"]]
    decoded = NativeCodec().decode(receipt["operation_result"]["result"])
    path = decoded.get("postcondition", {}).get("active_path") if type(decoded) is dict else None
    _require(
        request["request_id"] in terminal["request_ids"]
        and request["document_id"] == previous["document_id"]
        and request["contract_sha256"] == binding["contract_sha256"]
        and request["native_call_budget"]["parent_job_id"] == grant["job_id"]
        and request["native_call_budget"]["parent_limit"] == selection["native_reservation"]
        and _same(actual, normalize_call(operation, binding))
        and type(path) is str
        and normalize_path(path) == normalize_path(selection["verifier_local_path"])
    )
    return reopened


def _recover(store, action, child):
    from .bootstrap import create_v3_runtime
    from .broker.generated_finalizer import FIELDS
    from .generated_delivery_completion import validate_output_plan
    from .generated_project_reopen import selected_reopen_binding
    from .native_generated_candidates import _native_terminal
    from .shared.native_call_budget import CONTRACT
    from .workorder.generated_finalizer_policy import KIND, POLICY_TYPE

    store._same_action(action)
    current = store.child_job(action.action_id)
    _require(
        current is not None
        and _same(current, child)
        and child["state"] == "unknown"
        and child["kind"] == KIND
        and child.get("cancel_requested") is False
    )
    request, job_id = child["request"], child["job_id"]
    _require(
        type(request) is dict
        and set(request) == FIELDS
        and request["run_id"] == action.run_id
        and request["finalize_action_id"] == action.action_id
    )
    selection = selected_reopen_binding(store, action)
    _require(
        all(
            request[key] == selection["native_runtime"][key]
            for key in ("deployment", "runtime_root", "native_contract_request_id")
        )
    )
    runtime = create_v3_runtime(Path(request["deployment"]), allow_local_edits=False)
    try:
        bridge = runtime.bridge
        _require(
            bridge.profile_version == 3
            and Path(bridge.root).resolve() == Path(request["runtime_root"]).resolve()
            and Path(bridge.authority_root).resolve() == store.jobs.root.resolve()
        )
        with bridge.database.connection() as db:
            row = db.execute(
                "SELECT * FROM generated_finalizer_parents WHERE job_id=?", (job_id,)
            ).fetchone()
            reopened_row = db.execute(
                "SELECT * FROM generated_selected_reopens WHERE job_id=? AND action_id=?",
                (job_id, action.action_id),
            ).fetchone()
        _require(row is not None and row["state"] in {"running", "settled"})
        payload = loads(bytes(row["payload_json"]))
        _require(
            verify_mapping({**payload, "signature": row["signature"]}, bridge.secret)
            and payload.get("contract") == "generated_finalizer_parent_v1"
            and payload.get("job_id") == job_id
            and payload.get("state") == row["state"]
            and _same(payload.get("selection"), selection)
            and row["scope_sha256"] == digest(selection)
        )
        grant = payload["policy_grant"]
        _require(
            verify_mapping(grant, bridge.secret)
            and payload["grant_sha256"] == digest(grant)
            and grant["policy_type"] == POLICY_TYPE
            and grant["job_kind"] == KIND
            and grant["job_id"] == job_id
            and grant["request_sha256"] == digest(request)
            and grant["approval_sha256"] == digest(store.approval_receipt(action.run_id))
            and _same(grant["generated_selected_reopen"], selection)
            and grant["native_limit"]
            == action.native_reservation
            == selection["native_reservation"]
            and grant["scope"]["instance"] == selection["worker_instance"]
            and grant["scope"]["config_sha256"] == bridge.config_sha256
            and grant["scope"]["contracts_sha256"] == digest(bridge.bindings)
        )
        plan = validate_output_plan(
            request["generated_output_plan"],
            request["generated_output_plan_sha256"],
            selection,
            native_bindings=bridge.bindings,
            runtime_fingerprint=grant["scope"]["runtime_fingerprint"],
        )
        _require(
            plan["status"] == "ready"
            and _same(grant["generated_output_plan"], plan)
            and grant["generated_output_plan_sha256"]
            == digest(plan)
            == payload["output_plan_sha256"]
        )
        terminal = _native_terminal(
            bridge, job_id, selection["worker_instance"], action.native_reservation
        )
        _settled_stages(bridge, job_id, selection, terminal)
        expected = child.get("result")
        locator = {
            "contract": "generated_finalizer_last_write_v1",
            "expected_child_result_sha256": digest(expected),
            "native_terminal_sha256": digest(terminal),
        }
        original_completion = row["state"] == "settled" and "last_write_recovery" not in payload
        if row["state"] == "settled":
            _require(type(payload.get("result")) is dict)
            if not original_completion:
                _require(payload.get("last_write_recovery") == locator)
        else:
            _require("result" not in payload and "last_write_recovery" not in payload)
        reopened = _recorded_reopen(bridge, reopened_row, selection, grant, terminal)
        delivery = _recorded_delivery(payload, plan)
        source = {
            "producer": "run_generated_finalizer_job",
            "job_id": job_id,
            "native_runtime": selection["native_runtime"],
            "generated_scope": selection["worker_scope"],
            "native_terminal": terminal,
            "terminal_ref": "native-parent:" + job_id + ":" + digest(terminal),
            "selection_sha256": digest(selection),
            "parent_record": deepcopy(payload),
            "reopened_project_receipt_ref": "generated-selected-reopen:"
            + action.action_id
            + ":"
            + digest(reopened),
            "result": (
                deepcopy(payload["result"])
                if original_completion
                else {"reopen": reopened, "generated_delivery": delivery}
            ),
        }
        # The installed original-record reader reauthenticates semantics,
        # observers, consumers and export artifacts before pure file completion.
        from .generated_delivery_completion import authenticate_delivery

        finished = authenticate_delivery(store, action, source, read_only=original_completion)
        if original_completion:
            # The normal producer already committed its signed result and files.
            # Authenticate those exact bytes and update only the stopped child.
            # No recovery marker or replacement parent result is fabricated.
            recorded = payload["result"]
            expected_status = "completed" if finished["outcome"] == "verified" else "blocked"
            expected_reason = (
                None
                if finished["outcome"] == "verified"
                else "GENERATED_FINAL_QUALITY_FAILED"
                if finished["outcome"] == "quality_failed"
                else "GENERATED_FINALIZER_FULL_SEMANTIC_READBACK_REQUIRED"
            )
            _require(
                recorded.get("status") == expected_status
                and recorded.get("reason_code") == expected_reason
                and recorded.get("effect_state") == "applied"
                and recorded.get("postcondition_state") == "passed"
                and recorded.get("native_started") is True
                and recorded.get("semantic_source_sha256")
                == digest(payload["delivery"]["collected"])
                and _same(recorded.get("reopen"), reopened)
                and _same(recorded.get("generated_delivery"), finished)
                and _same(
                    recorded.get("native_call_budget"),
                    {
                        "contract": CONTRACT,
                        "parent_job_id": job_id,
                        "limit": action.native_reservation,
                        "used_confirmed": terminal["used"],
                        "remaining_confirmed": action.native_reservation - terminal["used"],
                        "state": "ready",
                        "pending_request_id": None,
                    },
                )
            )
            return store.jobs.reconcile_generated_finalizer(job_id, expected, deepcopy(recorded))
        result = {
            "status": "completed" if finished["outcome"] == "verified" else "blocked",
            "effect_state": "applied",
            "postcondition_state": "passed",
            "native_started": True,
            "reason_code": None
            if finished["outcome"] == "verified"
            else "GENERATED_FINAL_QUALITY_FAILED"
            if finished["outcome"] == "quality_failed"
            else "GENERATED_FINALIZER_FULL_SEMANTIC_READBACK_REQUIRED",
            "semantic_source_sha256": digest(payload["delivery"]["collected"]),
            "reopen": reopened,
            "generated_delivery": finished,
            "native_call_budget": {
                "contract": CONTRACT,
                "parent_job_id": job_id,
                "limit": action.native_reservation,
                "used_confirmed": terminal["used"],
                "remaining_confirmed": action.native_reservation - terminal["used"],
                "state": "ready",
                "pending_request_id": None,
            },
        }
        if row["state"] == "settled":
            # Only our own signed parent-first commit may complete the second CAS.
            _require(_same(payload["result"], result))
        else:
            settled = {
                **payload,
                "state": "settled",
                "result": result,
                "last_write_recovery": locator,
            }
            with bridge.database.transaction() as db:
                changed = db.execute(
                    'UPDATE generated_finalizer_parents SET '
                    "state='settled',payload_json=?,signature=? WHERE job_id=? AND "
                    "state='running' AND signature=? AND payload_json=?",
                    (
                        canonical_bytes(settled),
                        sign_mapping(settled, bridge.secret),
                        job_id,
                        row["signature"],
                        row["payload_json"],
                    ),
                )
                _require(changed.rowcount == 1)
        return store.jobs.reconcile_generated_finalizer(job_id, expected, result)
    finally:
        runtime.close()


def recover_known_finalizer(store, action, child) -> bool:
    """Try one original-record last-write recovery; uncertainty stays unknown."""
    if type(child) is not dict or child.get("state") != "unknown":
        return False
    try:
        return _recover(store, action, child)
    except (EvidenceRejected, ValueError, KeyError, TypeError, LookupError, OSError, sqlite3.Error):
        return False
