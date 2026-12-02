"""Frozen generated outputs over the existing signed parent, writer and receipts.

Installed source code supplies observations. No public JSON-to-qualification
entry point exists; completion is rebuilt from original native and host journals.
"""

from __future__ import annotations

import hashlib
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from .adapters.export import compile_export_options, export_operation
from .artifacts.paths import InspectionLimits, checked_path, file_record
from .generated_candidates import EvidenceRejected, FinalEvidence
from .presets.export_profiles import ExportProfile, ReviewedExportBinding
from .scene.snapshots import ObservedSnapshot
from .shared.codec import canonical_bytes, digest, loads
from .workflows.export import ExportRunner, _json_value


def _require(condition, reason):
    if not condition:
        raise EvidenceRejected(reason)


@dataclass(frozen=True)
class PreparedOutputs:
    plan_json: str
    profiles: dict
    bindings: dict

    def plan(self):
        return loads(self.plan_json)


class GeneratedDeliveryUnknown(EvidenceRejected):
    native_outcome_unknown = True


def unavailable_outputs(selection, reason):
    """Freeze missing installation prerequisites, never an executable empty plan."""
    plan = {
        "contract": "generated_final_output_plan_v1",
        "status": "source_unavailable",
        "reason_code": reason,
        "finalize_action_id": selection["finalize_action_id"],
        "selected_project_sha256": selection["selected_project_sha256"],
        "worker_scope_sha256": selection["worker_scope_sha256"],
        "output_profile_sha256": selection["output_profile_sha256"],
        "quality_profile_sha256": selection["quality_profile_sha256"],
        "requested_formats": list(selection["requested_formats"]),
        "require_consumer": selection["require_consumer"],
        "consumer_id": selection["consumer_id"],
        "exports": {},
        "semantic_reads": [],
    }
    return PreparedOutputs(canonical_bytes(plan).decode("utf-8"), {}, {})


def bind_semantic_reads(prepared, operations, native_bindings):
    """Only installed finite read operations enter the signed child plan."""
    from .shared.call_binding import normalize_call

    plan = prepared.plan()
    _require(
        type(operations) in {list, tuple} and len(operations) <= 1024,
        "GENERATED_FINALIZER_SEMANTIC_OPERATIONS_UNAVAILABLE",
    )
    rows = []
    for operation in operations:
        _require(type(operation) is dict, "GENERATED_FINALIZER_SEMANTIC_OPERATION_INVALID")
        binding = native_bindings.get(operation.get("capability_id"))
        _require(
            type(binding) is dict
            and set(binding.get("effects", [])) == {"scene_read"}
            and binding.get("runtime_fingerprint") == plan["runtime_fingerprint"],
            "GENERATED_FINALIZER_SEMANTIC_READ_BINDING_UNAVAILABLE",
        )
        rows.append(
            {
                "operation": normalize_call(operation, binding),
                "native_binding_sha256": digest(binding),
            }
        )
    _require(
        len({digest(row) for row in rows}) == len(rows),
        "GENERATED_FINALIZER_DUPLICATE_SEMANTIC_READ",
    )
    plan["semantic_reads"] = rows
    return PreparedOutputs(
        canonical_bytes(plan).decode("utf-8"), prepared.profiles, prepared.bindings
    )


def validate_output_plan(
    serialized, checksum, selection, *, native_bindings=None, runtime_fingerprint=None
):
    _require(type(serialized) is str, "GENERATED_FINAL_OUTPUT_PLAN_REQUIRED")
    plan = loads(serialized)
    _require(
        type(plan) is dict
        and canonical_bytes(plan).decode("utf-8") == serialized
        and digest(plan) == checksum
        and plan.get("contract") == "generated_final_output_plan_v1"
        and plan.get("status") in {"ready", "source_unavailable"},
        "GENERATED_FINAL_OUTPUT_PLAN_CHANGED",
    )
    for field in (
        "finalize_action_id",
        "selected_project_sha256",
        "worker_scope_sha256",
        "output_profile_sha256",
        "quality_profile_sha256",
        "requested_formats",
        "require_consumer",
        "consumer_id",
    ):
        _require(
            canonical_bytes(plan.get(field)) == canonical_bytes(selection[field]),
            "GENERATED_FINAL_OUTPUT_PLAN_SELECTION_CHANGED:" + field,
        )
    if plan["status"] == "source_unavailable":
        _require(
            plan.get("exports") == {}
            and plan.get("semantic_reads") == []
            and type(plan.get("reason_code")) is str
            and plan["reason_code"],
            "GENERATED_FINAL_BLOCKED_OUTPUT_PLAN_INVALID",
        )
        return plan
    _require(
        set(plan["exports"]) == set(selection["requested_formats"])
        and plan.get("runtime_fingerprint") == runtime_fingerprint,
        "GENERATED_FINAL_OUTPUT_PLAN_RUNTIME_CHANGED",
    )
    roots = tuple(Path(path) for path in selection["worker_scope"]["output_roots"])
    root = checked_path(Path(plan["output_root"]), roots)
    for format, row in plan["exports"].items():
        expected_id = str(
            uuid5(
                NAMESPACE_URL,
                "marvd:generated-final-export:" + selection["finalize_action_id"] + ":" + format,
            )
        )
        from .artifacts.paths import relative_name

        _require(
            row["export_id"] == expected_id
            and relative_name(row["filename"]) == row["filename"]
            and _entry_path(row) == str(root / ("export-" + expected_id) / row["filename"]),
            "GENERATED_FINAL_EXPORT_PATH_CHANGED",
        )
        if row.get("delivery_kind") == "derived_mesh_v1":
            from .generated_derived_delivery import validate_derived_entry

            validate_derived_entry(row, plan, selection, root=root)
    native_rows = [
        row for row in plan["exports"].values() if row.get("delivery_kind") != "derived_mesh_v1"
    ]
    for row in [
        *native_rows,
        *plan["semantic_reads"],
        *plan.get("observation_operations", []),
        *([plan["derived_seed"]] if "derived_seed" in plan else []),
    ]:
        binding = (native_bindings or {}).get(row["operation"]["capability_id"])
        _require(
            type(binding) is dict
            and digest(binding) == row["native_binding_sha256"]
            and binding.get("runtime_fingerprint") == runtime_fingerprint,
            "GENERATED_FINAL_EXPORT_BINDING_CHANGED",
        )
    return plan


def _entry_path(entry):
    return (
        entry["artifact_path"]
        if entry.get("delivery_kind") == "derived_mesh_v1"
        else entry["operation"]["args"][0]
    )


def _entry_intent(entry):
    return entry if entry.get("delivery_kind") == "derived_mesh_v1" else entry["operation"]


def bind_observation_operations(prepared, operations, native_bindings):
    """Freeze exact file-writing observations separately from scene_read."""
    from .shared.call_binding import normalize_call

    plan = prepared.plan()
    _require(
        type(operations) in {list, tuple} and len(operations) <= 1024,
        "GENERATED_FINITE_OBSERVATION_WRITES_REQUIRED",
    )
    rows = []
    for operation in operations:
        _require(
            operation.get("kind") == "api"
            and (operation.get("module"), operation.get("function"))
            in {("pattern_api", "ExportPatternJSON"), ("export_api", "ExportOBJW")},
            "GENERATED_EXACT_OBSERVATION_EXPORT_REQUIRED",
        )
        binding = native_bindings.get(operation.get("capability_id"))
        _require(
            type(binding) is dict
            and not set(binding["effects"]) & {"destructive", "external"}
            and binding["runtime_fingerprint"] == plan["runtime_fingerprint"],
            "GENERATED_OBSERVATION_BINDING_REQUIRED",
        )
        path = checked_path(
            Path(operation["args"][0]), (Path(plan["output_root"]),), must_exist=False
        )
        _require(path.is_absolute(), "GENERATED_OBSERVATION_PATH_REQUIRED")
        rows.append(
            {
                "operation": normalize_call(operation, binding),
                "native_binding_sha256": digest(binding),
            }
        )
    _require(
        len({digest(row) for row in rows}) == len(rows), "GENERATED_DUPLICATE_OBSERVATION_OPERATION"
    )
    plan["observation_operations"] = rows
    if "derived_seed" in plan:
        _require(plan["derived_seed"] in rows, "GENERATED_DERIVED_SEED_NOT_APPROVED")
    return PreparedOutputs(
        canonical_bytes(plan).decode("utf-8"), prepared.profiles, prepared.bindings
    )


def prepare_outputs(
    selection,
    output_profile,
    *,
    profiles,
    bindings,
    native_bindings,
    runtime_fingerprint,
    output_root,
):
    """SDK-free lowering from the authenticated selection and installed profiles.

    Persist the returned plan and its digest in the finalizer child request
    BEFORE issuing its policy. Profiles/bindings are installed Python objects.
    """
    output = output_profile.model_dump(mode="json")
    _require(
        digest(output) == selection["output_profile_sha256"], "GENERATED_OUTPUT_PROFILE_CHANGED"
    )
    formats = tuple(output_profile.formats)
    _require(
        list(formats) == selection["requested_formats"]
        and output_profile.editable_project is True
        and output_profile.require_consumer == selection["require_consumer"]
        and output_profile.consumer_id == selection["consumer_id"],
        "GENERATED_REQUESTED_OUTPUTS_CHANGED",
    )
    root = checked_path(
        Path(output_root), tuple(Path(p) for p in selection["worker_scope"]["output_roots"])
    )
    _require(root.is_dir() and bool(runtime_fingerprint), "GENERATED_DELIVERY_OUTPUT_ROOT_REQUIRED")
    _require(
        not formats or output_profile.mesh_quality is not None,
        "GENERATED_OUTPUT_QUALITY_PROFILE_REQUIRED",
    )
    quality = output_profile.mesh_quality.to_runtime_profile() if formats else None
    effective, entries = {}, {}
    for format in formats:
        profile, binding = profiles.get(format), bindings.get(format)
        _require(
            isinstance(profile, ExportProfile)
            and isinstance(binding, ReviewedExportBinding)
            and profile.format == format
            and profile.animation_scope == "none"
            and profile.options.get("bExportGarment") is True
            and profile.options.get("bExportAvatar") is False,
            "GENERATED_INSTALLED_EXPORT_PROFILE_REQUIRED:" + format,
        )
        if output_profile.require_consumer:
            _require(
                profile.required_level == "consumer"
                and profile.consumer_id == output_profile.consumer_id,
                "GENERATED_REQUESTED_CONSUMER_PROFILE_REQUIRED",
            )
            profile = replace(profile, quality=quality)
        else:
            profile = replace(
                profile,
                quality=quality,
                required_level="dependency_closure",
                consumer_id=None,
                consumer_expectation=None,
            )
        options = compile_export_options(profile, binding, runtime_fingerprint=runtime_fingerprint)
        export_id = str(
            uuid5(
                NAMESPACE_URL,
                "marvd:generated-final-export:" + selection["finalize_action_id"] + ":" + format,
            )
        )
        # Exact layout of artifacts.staging.create_staging_dir at the base SHA.
        filename = profile.expected_files[0]
        destination = root / ("export-" + export_id) / filename
        operation = export_operation(profile, destination, options)
        native = native_bindings.get(operation["capability_id"])
        _require(
            type(native) is dict and not set(native["effects"]) & {"destructive", "external"},
            "GENERATED_EXPORT_NATIVE_BINDING_REQUIRED",
        )
        entries[format] = {
            "export_id": export_id,
            "filename": filename,
            "operation": operation,
            "native_binding_sha256": digest(native),
            "profile_sha256": digest(_json_value(asdict(profile))),
            "consumer_id": profile.consumer_id,
            "required_level": profile.required_level,
        }
        effective[format] = profile
    plan = {
        "contract": "generated_final_output_plan_v1",
        "status": "ready",
        "finalize_action_id": selection["finalize_action_id"],
        "selected_project_sha256": selection["selected_project_sha256"],
        "worker_scope_sha256": selection["worker_scope_sha256"],
        "output_profile_sha256": selection["output_profile_sha256"],
        "runtime_fingerprint": runtime_fingerprint,
        "output_root": str(root),
        "exports": entries,
        "require_consumer": selection["require_consumer"],
        "consumer_id": selection["consumer_id"],
        "semantic_reads": [],
        "quality_profile_sha256": selection["quality_profile_sha256"],
        "requested_formats": list(selection["requested_formats"]),
    }
    return PreparedOutputs(
        canonical_bytes(plan).decode("utf-8"),
        effective,
        {format: bindings[format] for format in formats},
    )


def _read_native_receipt(bridge, request_id, instance, *, effect="applied"):
    """New private reader of the original signed InstanceCoordinator records."""
    from .shared.protocol import InstanceIdentity, validate_receipt, validate_request
    from .state.coordinator import InstanceCoordinator

    journal = InstanceCoordinator(bridge.database).get_request(request_id)
    request = validate_request(
        journal["payload"], bridge.secret, instance=InstanceIdentity.from_mapping(instance)
    )
    _require(
        journal["state"] == "responded"
        and journal["receipt"] is not None
        and request["request_id"] == request_id
        and request["config_sha256"] == bridge.config_sha256,
        "GENERATED_FINAL_NATIVE_JOURNAL_REQUIRED",
    )
    receipt = validate_receipt(journal["receipt"], request, bridge.secret)
    native = receipt["operation_result"]
    _require(
        native["transport_state"] == "responded"
        and native["api_outcome"] == "success"
        and native["postcondition_state"] == "passed"
        and native["effect_state"] == effect
        and native["native_started"] is True
        and native["evidence_origin"] == "md_native",
        "GENERATED_FINAL_NATIVE_RESULT_UNCONFIRMED",
    )
    return request, receipt


def _require_native_projection(projected, native):
    """Compare native fields, allowing the existing transport metadata projection."""
    _require(
        type(projected) is dict
        and all(
            canonical_bytes(projected.get(field)) == canonical_bytes(native.get(field))
            for field in (
                "request_id",
                "transport_state",
                "api_outcome",
                "postcondition_state",
                "effect_state",
                "native_started",
                "evidence_origin",
                "result",
                "artifacts",
                "native_call_budget",
            )
        ),
        "GENERATED_FINAL_NATIVE_PROJECTION_CHANGED",
    )


def _require_selected_reopen(session, grant, *, catalogue=None):
    """New export-admission check of the recorded real reopen and current epoch.

    Called only with validated_grant(session); no generation is fabricated or
    changed here. NativeSession.call still observes and guards the actual path.
    """
    from .adapters.project import compile_open_project
    from .broker.documents import normalize_path
    from .native_runtime import NativeSession
    from .shared.call_binding import normalize_call
    from .shared.codec import NativeCodec

    _require(
        type(session) is NativeSession
        and canonical_bytes((session.bridge.job_context or {}).get("policy_grant"))
        == canonical_bytes(grant),
        "GENERATED_FINALIZER_REAL_SESSION_REQUIRED",
    )
    selection = grant["generated_selected_reopen"]
    with session.bridge.database.connection() as db:
        row = db.execute(
            "SELECT * FROM generated_selected_reopens WHERE action_id=? AND job_id=?",
            (selection["finalize_action_id"], grant["job_id"]),
        ).fetchone()
    _require(
        row is not None
        and row["state"] == "reopened_pending_semantics"
        and row["grant_sha256"] == digest(grant)
        and row["result_json"] is not None,
        "GENERATED_FINALIZER_REOPEN_RECORD_REQUIRED",
    )
    payload, reopened = loads(bytes(row["payload_json"])), loads(bytes(row["result_json"]))
    current = {"document_id": session.document_id, "generation": session.document_generation}
    previous = selection["initial_document"]
    _require(
        payload["selection"] == selection
        and payload["initial_document"] == previous
        and reopened["finalize_action_id"] == selection["finalize_action_id"]
        and reopened["selection_sha256"] == digest(selection)
        and reopened["previous_document"] == previous
        and reopened["current_document"] == current
        and current["document_id"] == previous["document_id"]
        and current["generation"] == previous["generation"] + 1,
        "GENERATED_FINALIZER_REOPEN_DOCUMENT_CHANGED",
    )
    request, receipt = _read_native_receipt(
        session.bridge, reopened["reopen_receipt"]["request_id"], selection["worker_instance"]
    )
    _require_native_projection(reopened["reopen_receipt"], receipt["operation_result"])
    actual = loads(canonical_bytes(request["operation"]))
    actual["kwargs"].pop("__marvd_guard_v3", None)
    operation = compile_open_project(selection["verifier_local_path"])
    _require(
        canonical_bytes(payload["operation"]) == canonical_bytes(operation),
        "GENERATED_FINALIZER_REOPEN_OPERATION_CHANGED",
    )
    expected = normalize_call(operation, session.binding(operation))
    _require(
        canonical_bytes(actual) == canonical_bytes(expected)
        and request["document_id"] == previous["document_id"]
        and request["native_call_budget"]["parent_job_id"] == grant["job_id"]
        and request["native_call_budget"]["parent_limit"] == selection["native_reservation"],
        "GENERATED_FINALIZER_REOPEN_RECEIPT_SCOPE_CHANGED",
    )
    decoded = NativeCodec().decode(receipt["operation_result"]["result"])
    observed_path = (
        decoded.get("postcondition", {}).get("active_path") if type(decoded) is dict else None
    )
    _require(
        type(observed_path) is str
        and session._path_observed
        and type(session._active_path) is str
        and normalize_path(observed_path)
        == normalize_path(session._active_path)
        == normalize_path(selection["verifier_local_path"]),
        "GENERATED_FINALIZER_REOPEN_PATH_CHANGED",
    )
    if catalogue is not None:
        _require(
            type(catalogue) is ObservedSnapshot and catalogue.source is session,
            "GENERATED_FINALIZER_CURRENT_CATALOGUE_REQUIRED",
        )
        value = catalogue.value
        document = value.get("document_observation") or {}
        _require(
            value.get("document_id") == current["document_id"]
            and document.get("document_id") == current["document_id"]
            and document.get("document_generation") == current["generation"]
            and value.get("instance") == session.instance.to_dict()
            and value.get("runtime_fingerprint") == grant["scope"]["runtime_fingerprint"]
            and type(document.get("active_path")) is str
            and normalize_path(document["active_path"]) == normalize_path(observed_path),
            "GENERATED_FINALIZER_CATALOGUE_EPOCH_CHANGED",
        )
    return reopened


def approved_export_operation(session, operation, binding):
    """New exact export branch for the existing generated finalizer policy.

    The caller supplies the real NativeSession, not a caller-authored grant.
    """
    from .shared.call_binding import normalize_call
    from .workorder.generated_finalizer_policy import validated_grant

    grant = validated_grant(session)
    if grant is None:
        return False
    plan = grant.get("generated_output_plan")
    if type(plan) is not dict:
        return False
    _require(
        digest(plan) == grant.get("generated_output_plan_sha256"),
        "GENERATED_FINAL_OUTPUT_PLAN_CHANGED",
    )
    matches = [
        row
        for row in plan["exports"].values()
        if row.get("delivery_kind") != "derived_mesh_v1"
        and row["operation"]["capability_id"] == operation["capability_id"]
        and canonical_bytes(normalize_call(row["operation"], binding)) == canonical_bytes(operation)
    ]
    if len(matches) != 1:
        return False
    _require(
        digest(binding) == matches[0]["native_binding_sha256"],
        "GENERATED_FINAL_EXPORT_BINDING_CHANGED",
    )
    _require_selected_reopen(session, grant)
    return True


def approved_semantic_operation(session, operation, binding):
    from .shared.call_binding import normalize_call
    from .workorder.generated_finalizer_policy import validated_grant

    grant = validated_grant(session)
    if grant is None:
        return False
    plan = grant.get("generated_output_plan", {})
    matches = [
        row
        for row in plan.get("semantic_reads", [])
        if row["operation"]["capability_id"] == operation["capability_id"]
        and canonical_bytes(normalize_call(row["operation"], binding)) == canonical_bytes(operation)
    ]
    if not matches:
        return False
    _require(
        len(matches) == 1
        and set(binding["effects"]) == {"scene_read"}
        and digest(binding) == matches[0]["native_binding_sha256"],
        "GENERATED_FINALIZER_SEMANTIC_READ_CHANGED",
    )
    _require_selected_reopen(session, grant)
    return True


def approved_observation_operation(session, operation, binding):
    from .shared.call_binding import normalize_call
    from .workorder.generated_finalizer_policy import validated_grant

    grant = validated_grant(session)
    if grant is None:
        return False
    plan = grant["generated_output_plan"]
    rows = [
        row
        for row in plan.get("observation_operations", [])
        if row["operation"]["capability_id"] == operation["capability_id"]
        and canonical_bytes(normalize_call(row["operation"], binding)) == canonical_bytes(operation)
    ]
    if not rows:
        return False
    _require(
        len(rows) == 1
        and digest(binding) == rows[0]["native_binding_sha256"]
        and (operation.get("module"), operation.get("function"))
        in {("pattern_api", "ExportPatternJSON"), ("export_api", "ExportOBJW")},
        "GENERATED_OBSERVATION_OPERATION_CHANGED",
    )
    _require_selected_reopen(session, grant)
    return True


def update_parent(session, grant, change):
    """Merge one code-owned change into the CURRENT signed parent atomically."""
    from .security import sign_mapping, verify_mapping

    with session.bridge.database.transaction() as db:
        row = db.execute(
            "SELECT * FROM generated_finalizer_parents WHERE job_id=?", (grant["job_id"],)
        ).fetchone()
        _require(row is not None and row["state"] == "running", "GENERATED_DELIVERY_PARENT_CHANGED")
        payload = loads(bytes(row["payload_json"]))
        _require(
            verify_mapping({**payload, "signature": row["signature"]}, session.bridge.secret)
            and payload["grant_sha256"] == digest(grant)
            and digest(payload["selection"]) == row["scope_sha256"],
            "GENERATED_DELIVERY_PARENT_CHANGED",
        )
        change(payload)
        signature = sign_mapping(payload, session.bridge.secret)
        changed = db.execute(
            'UPDATE generated_finalizer_parents SET state=?,payload_json=?,signature=? '
            "WHERE job_id=? AND state='running' AND signature=?",
            (
                payload["state"],
                canonical_bytes(payload),
                signature,
                grant["job_id"],
                row["signature"],
            ),
        )
        _require(changed.rowcount == 1, "GENERATED_DELIVERY_PARENT_CHANGED")
    return payload


def _delivery(payload):
    return payload.setdefault("delivery", {"outputs": {}, "observers": {}})


def _observer(session, grant, format, kind, callback):
    def observe(*args):
        # Retain actual artifact-bound adapter results, not a passed-only flag.
        mesh = args[0]
        inputs = {"mesh": _mesh_input(mesh), "context": deepcopy(args[-1])}
        if len(args) == 3:
            inputs["output_observation_sha256"] = _stream_digest(args[1])
        result = callback(*args)
        canonical_bytes(result)

        def record(payload):
            rows = _delivery(payload).setdefault("observers", {}).setdefault(format, {})
            _require(kind not in rows, "GENERATED_DELIVERY_OBSERVER_ALREADY_RECORDED")
            rows[kind] = {"inputs": inputs, "result": deepcopy(result)}

        update_parent(session, grant, record)
        return result

    return observe


def _stream_digest(value):
    import json

    checksum = hashlib.sha256()
    for part in json.JSONEncoder(
        sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).iterencode(value):
        checksum.update(part.encode("utf-8"))
    return checksum.hexdigest()


def _mesh_input(mesh):
    if mesh is None:
        return None
    _require(
        type(mesh) is dict and type(mesh.get("artifact")) is dict,
        "GENERATED_FINAL_QUALITY_MESH_INPUT_UNBOUND",
    )
    # The immutable primary and installed parser/profile reconstruct the large
    # arrays. Retain their exact digest rather than duplicating mesh-sized JSON.
    return {
        "artifact": deepcopy(mesh["artifact"]),
        "coordinate_space": mesh.get("coordinate_space"),
        "geometry_sha256": _stream_digest(mesh),
        "vertex_count": len(mesh.get("vertices", [])),
        "face_count": len(mesh.get("faces", mesh.get("triangles", []))),
    }


def _consumer(session, grant, format, callback, borrowed):
    """External entry is durable before callback, unknown stays sticky."""

    def consume(path, context):
        borrowed._require_active()
        entry = grant["generated_output_plan"]["exports"][format]
        primary = file_record(
            checked_path(Path(path), (Path(grant["generated_output_plan"]["output_root"]),)),
            InspectionLimits(),
        )
        intent = {
            "state": "entering",
            "consumer_id": entry["consumer_id"],
            "input": primary,
            "context": deepcopy(context),
            "expectation_sha256": digest(context.get("consumer_expectation")),
        }

        def enter(payload):
            output = _delivery(payload)["outputs"][format]
            _require(
                output["state"] == "entering" and "consumer" not in output,
                "GENERATED_FINAL_CONSUMER_OBSERVE_ONLY",
            )
            output["consumer"] = intent

        update_parent(session, grant, enter)
        try:
            observation = callback(path, context)
            canonical_bytes(observation)
            borrowed._require_active()
            _require(
                type(observation) is dict
                and observation.get("consumer_id") == entry["consumer_id"]
                and observation.get("state") in {"passed", "failed", "unavailable", "not_tested"},
                "GENERATED_FINAL_CONSUMER_RECEIPT_INVALID",
            )
            current = file_record(Path(path), InspectionLimits())
            _require(
                all(current[key] == primary[key] for key in ("bytes", "mtime_ns", "sha256")),
                "GENERATED_FINAL_CONSUMER_INPUT_CHANGED",
            )

            def settle(payload):
                pending = _delivery(payload)["outputs"][format]["consumer"]
                _require(pending == intent, "GENERATED_FINAL_CONSUMER_INTENT_CHANGED")
                pending.update(state="settled", observation=deepcopy(observation))

            update_parent(session, grant, settle)
            return observation
        except BaseException as error:
            error_type = type(error).__name__

            def unknown(payload):
                pending = _delivery(payload)["outputs"][format]["consumer"]
                pending.update(state="unknown", error_type=error_type)

            update_parent(session, grant, unknown)
            if isinstance(error, Exception):
                raise GeneratedDeliveryUnknown(
                    "GENERATED_FINAL_CONSUMER_UNKNOWN_OBSERVE_ONLY"
                ) from error
            raise

    return consume


def execute_delivery(
    session, stages, lease, selection, prepared, collected, *, source, grant, timeout
):
    """Actual parent export pipeline; no nested job, checkpoint or writer."""
    plan = prepared.plan()
    _require(
        plan["status"] == "ready",
        plan.get("reason_code", "GENERATED_FINAL_OUTPUT_PLAN_UNAVAILABLE"),
    )
    _require(
        type(collected) is ObservedSnapshot and collected.source is session,
        "GENERATED_FINALIZER_FULL_SEMANTIC_READBACK_REQUIRED",
    )
    observed = collected.value
    catalogue = ObservedSnapshot(observed.get("catalogue", {}), session)
    _require_selected_reopen(session, grant, catalogue=catalogue)
    semantics, garment = observed.get("semantics", {}), observed.get("garment_quality", {})
    _require(
        semantics.get("state") == "passed"
        and semantics.get("receipt_ref")
        and semantics.get("expected_features_sha256") == observed.get("expected_features_sha256"),
        "GENERATED_FINAL_EDITABLE_SEMANTICS_UNVERIFIED",
    )
    _require(
        garment.get("quality_state") in {"pass", "fail", "unknown"},
        "GENERATED_FINAL_GARMENT_QUALITY_SOURCE_REQUIRED",
    )
    adapters = source.delivery_adapters(session, selection, collected)
    _require(
        type(adapters) is dict
        and callable(adapters.get("quality_observer"))
        and callable(adapters.get("garment_quality_observer"))
        and (not plan["require_consumer"] or callable(adapters.get("consumer"))),
        "GENERATED_FINAL_QUALITY_OBSERVERS_REQUIRED",
    )
    exports = {}

    def retain(payload):
        _delivery(payload).update(
            output_plan_sha256=digest(plan),
            collected=deepcopy(observed),
            external_outcome="settled",
        )

    update_parent(session, grant, retain)
    if garment["quality_state"] != "pass":
        return {
            "output_plan_sha256": digest(plan),
            "exports": {},
            "semantics": semantics,
            "garment_quality": garment,
            "external_outcome": "settled",
            "quality_state": garment["quality_state"],
        }
    for format, entry in plan["exports"].items():
        borrowed = _BorrowedFinalizerSession(
            session, stages, lease, selection, prepared, format, catalogue
        )

        def enter(payload, format=format, entry=entry):
            rows = _delivery(payload)["outputs"]
            if format in rows:
                raise GeneratedDeliveryUnknown("GENERATED_DELIVERY_OBSERVE_EXISTING_OUTPUT")
            rows[format] = {
                "state": "entering",
                "export_id": entry["export_id"],
                "operation_sha256": digest(_entry_intent(entry)),
                "profile_sha256": entry["profile_sha256"],
            }

        update_parent(session, grant, enter)
        options = {
            "inspectors": adapters.get("inspectors", {}),
            "quality_observer": _observer(
                session, grant, format, "output", adapters["quality_observer"]
            ),
            "garment_quality_observer": _observer(
                session, grant, format, "garment", adapters["garment_quality_observer"]
            ),
            "consumer": _consumer(session, grant, format, adapters["consumer"], borrowed)
            if plan["require_consumer"]
            else None,
            "approved_source_roots": adapters.get("approved_source_roots", ()),
            "protected_paths": adapters.get("protected_paths", ()),
            "timeout": timeout,
        }
        if entry.get("delivery_kind") == "derived_mesh_v1":
            from .generated_derived_delivery import run_derived_export

            raw = run_derived_export(session, selection, prepared, format, observed, **options)
        else:
            raw = run_frozen_export(
                session, stages, lease, selection, prepared, format, catalogue, **options
            )
        exports[format] = raw
        unknown = raw.get("effect_state") == "unknown"

        def settle(payload, format=format, unknown=unknown, raw=raw):
            output = _delivery(payload)["outputs"][format]
            consumer = output.get("consumer", {})
            external_unknown = consumer.get("state") in {"entering", "unknown"}
            output.update(
                state="unknown" if unknown or external_unknown else "settled", result=deepcopy(raw)
            )
            if external_unknown:
                _delivery(payload)["external_outcome"] = "unknown"

        payload = update_parent(session, grant, settle)
        if unknown or payload["delivery"]["external_outcome"] == "unknown":
            raise GeneratedDeliveryUnknown(
                "GENERATED_FINAL_EXPORT_OR_CONSUMER_UNKNOWN_OBSERVE_ONLY"
            )
        if raw.get("complete") is not True:
            break  # A known failed output is never retried or silently omitted.
    return {
        "output_plan_sha256": digest(plan),
        "exports": exports,
        "semantics": semantics,
        "garment_quality": garment,
        "external_outcome": "settled",
    }


def _exclusive_manifest(path, value, *, read_only=False):
    import os

    expected = canonical_bytes(value)
    if path.exists():
        checked_path(path, (path.parent,))
        _require(
            path.stat().st_size == len(expected) and path.read_bytes() == expected,
            "GENERATED_FINAL_MANIFEST_BYTES_CHANGED",
        )
        return str(path)
    _require(not read_only, "GENERATED_FINAL_MANIFEST_REQUIRED")
    path.parent.mkdir(parents=True, exist_ok=True)
    checked_path(path.parent, (path.parent,))
    with path.open("xb") as output:
        output.write(expected)
        output.flush()
        os.fsync(output.fileno())
    return str(path)


def finish_delivery_files(selection, prepared, delivery, reopened, *, read_only=False):
    """Exclusive last-write manifests, binding sealed ZPRJ and measured outputs."""
    plan = prepared.plan()
    formats = set(selection["requested_formats"])
    exports = delivery["exports"]
    quality_failed = delivery["garment_quality"].get("quality_state") == "fail" or any(
        (row.get("quality") or {}).get("state") == "fail"
        or (row.get("garment_quality") or {}).get("quality_state") == "fail"
        or row.get("consumer_state") == "failed"
        for row in exports.values()
    )
    if quality_failed:
        return {
            **delivery,
            "outcome": "quality_failed",
            "delivery_manifests": {},
            "consumer_comparison_refs": {},
            "final_quality_manifest_ref": "",
        }
    passed = (
        delivery["garment_quality"].get("quality_state") == "pass"
        and set(exports) == formats
        and all(
            row.get("complete") is True
            and row.get("artifact_complete") is True
            and row.get("quality_complete") is True
            and row.get("quality", {}).get("state") == "pass"
            and row.get("garment_quality", {}).get("quality_state") == "pass"
            for row in exports.values()
        )
        and (
            not selection["require_consumer"]
            or all(row.get("consumer_state") == "passed" for row in exports.values())
        )
    )
    if not passed:
        return {
            **delivery,
            "outcome": "source_unavailable",
            "delivery_manifests": {},
            "consumer_comparison_refs": {},
            "final_quality_manifest_ref": "",
        }
    limits = InspectionLimits()
    sealed = file_record(
        checked_path(Path(selection["source_path"]), (Path(selection["source_path"]).parent,)),
        limits,
    )
    copied = file_record(
        checked_path(
            Path(selection["verifier_local_path"]),
            (Path(selection["worker_scope"]["project_root"]),),
        ),
        limits,
    )
    _require(
        sealed["sha256"] == copied["sha256"] == selection["selected_project_sha256"],
        "GENERATED_FINAL_DELIVERED_PROJECT_CHANGED",
    )
    owned = tuple(Path(p) for p in selection["worker_scope"]["output_roots"])
    root = checked_path(Path(plan["output_root"]), owned)
    directory = checked_path(
        root / ("finalize-" + selection["finalize_action_id"]), owned, must_exist=False
    )
    if not directory.exists():
        _require(not read_only, "GENERATED_FINAL_MANIFEST_REQUIRED")
        directory.mkdir(exist_ok=False)
    checked_path(directory, owned)
    project = {
        "contract": "generated_selected_project_delivery_v1",
        "complete": True,
        "finalize_action_id": selection["finalize_action_id"],
        "selection_sha256": digest(selection),
        "output_plan_sha256": digest(plan),
        "sealed_project": sealed,
        "project_manifest_ref": selection["project_manifest_ref"],
        "project_manifest_sha256": selection["project_manifest_sha256"],
        "verifier_copy_sha256": copied["sha256"],
        "reopen_receipt_sha256": digest(reopened),
        "semantics": deepcopy(delivery["semantics"]),
    }
    manifests = {format: row["completion_manifest"] for format, row in exports.items()}
    manifests["zprj"] = _exclusive_manifest(
        directory / "selected-project.json", project, read_only=read_only
    )
    comparisons = {}
    for format, row in exports.items():
        if selection["require_consumer"]:
            comparison = row["verification"]["consumer"]
            comparisons[format] = _exclusive_manifest(
                directory / (format + "-consumer.json"), comparison, read_only=read_only
            )
    quality = {
        "contract": "generated_final_quality_manifest_v1",
        "complete": True,
        "selection_sha256": digest(selection),
        "output_plan_sha256": digest(plan),
        "semantics": deepcopy(delivery["semantics"]),
        "garment_quality": deepcopy(delivery["garment_quality"]),
        "outputs": {
            format: {
                "files": deepcopy(row["verification"]["files"]),
                "quality": deepcopy(row["quality"]),
                "garment_quality": deepcopy(row["garment_quality"]),
                **(
                    {
                        "external_receipt": deepcopy(row["external_receipt"]),
                        "source_slice_sha256": row["source_slice_sha256"],
                        "evidence_origin": row["evidence_origin"],
                    }
                    if row.get("delivery_kind") == "derived_mesh_v1"
                    else {"native_request_id": row["native_result"]["request_id"]}
                ),
            }
            for format, row in exports.items()
        },
        "delivery_manifests": manifests,
        "consumer_comparison_refs": comparisons,
    }
    return {
        **delivery,
        "outcome": "verified",
        "delivery_manifests": manifests,
        "consumer_comparison_refs": comparisons,
        "final_quality_manifest_ref": _exclusive_manifest(
            directory / "final-quality.json", quality, read_only=read_only
        ),
    }


class _BorrowedFinalizerSession:
    """Reuse the finalizer's actual writer and stable NativeGarmentStages key."""

    def __init__(self, session, stages, lease, selection, prepared, format, catalogue):
        from .native_garment_stages import NativeGarmentStages
        from .native_runtime import NativeSession

        _require(
            type(session) is NativeSession
            and type(stages) is NativeGarmentStages
            and lease is not None
            and stages.session is session,
            "GENERATED_FINALIZER_PARENT_WRITER_REQUIRED",
        )
        _require(
            type(catalogue) is ObservedSnapshot and catalogue.source is session,
            "GENERATED_FINALIZER_CURRENT_CATALOGUE_REQUIRED",
        )
        self.original, self.stages, self.lease = session, stages, lease
        self.selection, self.plan, self.format = selection, prepared.plan(), format
        self.catalogue, self.row = catalogue, self.plan["exports"][format]
        self._require_active()

    def __getattr__(self, name):
        return getattr(self.original, name)

    def _require_active(self):
        from .workorder.generated_finalizer_policy import validated_grant

        grant = validated_grant(self.original)
        _require(
            grant is not None
            and canonical_bytes(grant["generated_output_plan"]) == canonical_bytes(self.plan),
            "GENERATED_FINALIZER_OUTPUT_GRANT_REQUIRED",
        )
        _require(
            grant["generated_selected_reopen"] == self.selection,
            "GENERATED_FINALIZER_SELECTION_CHANGED",
        )
        _require(
            self.stages.session is self.original
            and self.stages.job_id == grant["job_id"]
            and self.stages.budget is self.original.current_native_budget
            and self.original.bridge._owner.get() == (self.original.instance, self.lease),
            "GENERATED_FINALIZER_PARENT_WRITER_CHANGED",
        )
        _require_selected_reopen(self.original, grant, catalogue=self.catalogue)

    def new_id(self):
        return self.row["export_id"]

    @contextmanager
    def writer(self):
        self._require_active()
        yield self.lease
        self._require_active()

    def inspect(self):
        self._require_active()
        return ObservedSnapshot(deepcopy(self.catalogue.value), self)

    def call(self, operation, **options):
        self._require_active()
        _require(
            canonical_bytes(operation) == canonical_bytes(self.row["operation"]),
            "GENERATED_FINAL_EXPORT_OPERATION_CHANGED",
        )
        return self.stages.call(
            ("generated_finalizer", "export", self.format), operation, **options
        )


def run_frozen_export(
    session,
    stages,
    lease,
    selection,
    prepared,
    format,
    catalogue,
    *,
    inspectors,
    quality_observer,
    garment_quality_observer,
    consumer,
    approved_source_roots,
    protected_paths,
    timeout,
):
    """Call only after this format's durable entering record was committed.

    An existing entering/unknown export is observed from its original request;
    it must never call this function again. The parent wraps consumer with the
    durable consumer entry described in FINAL_DELIVERY_COMPLETION.md.
    """
    plan = prepared.plan()
    _require(
        format in plan["exports"]
        and callable(quality_observer)
        and callable(garment_quality_observer),
        "GENERATED_FINAL_QUALITY_OBSERVERS_REQUIRED",
    )
    _require(
        not plan["require_consumer"] or callable(consumer),
        "GENERATED_FINAL_CONSUMER_SOURCE_REQUIRED",
    )
    profile = prepared.profiles[format]
    _require(
        digest(_json_value(asdict(profile))) == plan["exports"][format]["profile_sha256"],
        "GENERATED_FINAL_EXPORT_PROFILE_CHANGED",
    )
    borrowed = _BorrowedFinalizerSession(
        session, stages, lease, selection, prepared, format, catalogue
    )
    runner = ExportRunner(
        borrowed,
        output_root=Path(plan["output_root"]),
        binding=prepared.bindings[format],
        runtime_fingerprint=plan["runtime_fingerprint"],
        approved_source_roots=tuple(Path(p) for p in approved_source_roots),
        protected_paths=tuple(Path(p) for p in protected_paths),
        inspectors=inspectors,
        consumer=consumer if plan["require_consumer"] else None,
        quality_observer=quality_observer,
        garment_quality_observer=garment_quality_observer,
    )
    return runner.run(profile, filename=plan["exports"][format]["filename"], timeout=timeout)


def _read_authenticated_export(store, action, *, format, _source=None):
    """New private reader: existing terminal parent -> native receipt -> bytes.

    No export/manifest/qualification dictionary is accepted from the caller.
    The new parent integration stores generated_delivery in its already signed
    result and freezes canonical output-plan JSON in the durable child request.
    This verifies provenance and bytes, not the semantic/consumer journals.
    """
    from .bootstrap import create_v3_runtime
    from .broker.generated_finalizer import authenticate_finalizer_terminal
    from .generated_project_reopen import selected_reopen_binding
    from .generated_store import GeneratedCandidateStore
    from .shared.call_binding import normalize_call

    _require(type(store) is GeneratedCandidateStore, "GENERATED_BROKER_STORE_REQUIRED")
    child = store.child_job(action.action_id)
    source = _source or authenticate_finalizer_terminal(store, action, child)
    selection = selected_reopen_binding(store, action)
    serialized = child["request"].get("generated_output_plan")
    _require(type(serialized) is str, "GENERATED_FINAL_OUTPUT_PLAN_REQUIRED")
    plan = loads(serialized)
    delivery = source["result"].get("generated_delivery")
    _require(
        type(plan) is dict
        and type(delivery) is dict
        and canonical_bytes(plan).decode("utf-8") == serialized
        and digest(plan)
        == child["request"].get("generated_output_plan_sha256")
        == delivery.get("output_plan_sha256"),
        "GENERATED_FINAL_OUTPUT_PLAN_SOURCE_CHANGED",
    )
    _require(
        plan.get("contract") == "generated_final_output_plan_v1"
        and plan.get("finalize_action_id") == action.action_id
        and plan.get("selected_project_sha256") == selection["selected_project_sha256"]
        and plan.get("worker_scope_sha256") == selection["worker_scope_sha256"]
        and plan.get("output_profile_sha256") == selection["output_profile_sha256"]
        and plan.get("consumer_id") == selection["consumer_id"]
        and plan.get("require_consumer") == selection["require_consumer"]
        and set(plan["exports"]) == set(selection["requested_formats"])
        and format in plan["exports"],
        "GENERATED_FINAL_OUTPUT_PLAN_SELECTION_CHANGED",
    )
    exported = deepcopy(delivery["exports"][format])
    entry = plan["exports"][format]
    _require(
        type(exported) is dict
        and exported.get("complete") is True
        and exported.get("artifact_complete") is True
        and exported.get("export_id") == entry["export_id"],
        "GENERATED_FINAL_EXPORT_PARENT_RECORD_REQUIRED",
    )
    runtime = create_v3_runtime(Path(child["request"]["deployment"]), allow_local_edits=False)
    try:
        bridge = runtime.bridge
        _require(
            bridge.profile_version == 3
            and Path(bridge.root).resolve()
            == Path(selection["native_runtime"]["runtime_root"]).resolve()
            and Path(bridge.authority_root).resolve() == store.jobs.root.resolve(),
            "GENERATED_FINAL_EXPORT_RUNTIME_CHANGED",
        )
        operation = entry["operation"]
        binding = bridge.bindings.get(operation["capability_id"])
        _require(
            type(binding) is dict
            and digest(binding) == entry["native_binding_sha256"]
            and binding.get("runtime_fingerprint") == plan["runtime_fingerprint"],
            "GENERATED_FINAL_EXPORT_BINDING_CHANGED",
        )
        native_result = exported["native_result"]
        request, receipt = _read_native_receipt(
            bridge, native_result["request_id"], selection["worker_instance"]
        )
        native = receipt["operation_result"]
        _require_native_projection(native_result, native)
        _require(
            request["request_id"] in source["native_terminal"]["request_ids"]
            and request["native_call_budget"]["parent_job_id"] == source["job_id"]
            and request["native_call_budget"]["parent_limit"] == action.native_reservation
            and request["contract_sha256"] == binding["contract_sha256"]
            and request["document_id"]
            == source["result"]["reopen"]["current_document"]["document_id"],
            "GENERATED_FINAL_EXPORT_NATIVE_SCOPE_CHANGED",
        )
        actual = loads(canonical_bytes(request["operation"]))
        guard = actual["kwargs"].pop("__marvd_guard_v3", None)
        _require(
            guard == {"project_path": selection["verifier_local_path"]}
            and canonical_bytes(actual) == canonical_bytes(normalize_call(operation, binding)),
            "GENERATED_FINAL_EXPORT_NATIVE_OPERATION_CHANGED",
        )

        limits = InspectionLimits()
        owned = tuple(Path(path).resolve() for path in selection["worker_scope"]["output_roots"])
        root = checked_path(Path(plan["output_root"]), owned)
        staging = checked_path(root / ("export-" + entry["export_id"]), (root,))
        manifest_path = checked_path(staging / "completion.json", (staging,))
        _require(
            exported.get("staging_path") == str(staging)
            and exported.get("completion_manifest") == str(manifest_path)
            and operation["args"][0] == str(staging / entry["filename"]),
            "GENERATED_FINAL_EXPORT_MANIFEST_PATH_CHANGED",
        )
        manifest_file = file_record(manifest_path, limits)
        _require(
            manifest_file["bytes"] <= limits.max_text_bytes,
            "GENERATED_FINAL_EXPORT_MANIFEST_TOO_LARGE",
        )
        with manifest_path.open("rb") as stream:
            raw = stream.read(limits.max_text_bytes + 1)
        _require(
            len(raw) == manifest_file["bytes"]
            and hashlib.sha256(raw).hexdigest() == manifest_file["sha256"],
            "GENERATED_FINAL_EXPORT_MANIFEST_CHANGED_DURING_READ",
        )
        manifest = loads(raw)
        _require(
            manifest.get("complete") is True
            and manifest.get("export_id") == entry["export_id"]
            and manifest.get("verification") == exported.get("verification"),
            "GENERATED_FINAL_EXPORT_MANIFEST_SOURCE_CHANGED",
        )
        metadata, verification = manifest["metadata"], manifest["verification"]
        _require(
            metadata.get("native_request_id") == request["request_id"]
            and metadata.get("evidence_origin") == "md_native"
            and metadata.get("runtime_fingerprint") == plan["runtime_fingerprint"]
            and digest(metadata.get("profile")) == entry["profile_sha256"]
            and verification.get("complete") is True
            and verification.get("artifact_complete") is True
            and verification.get("export_id") == entry["export_id"]
            and verification.get("staging") == str(staging)
            and verification.get("required_level") == entry["required_level"],
            "GENERATED_FINAL_EXPORT_VERIFICATION_SOURCE_CHANGED",
        )
        # These source roots and measurements come from the signed parent result,
        # matched above to the actual completion manifest, never caller input.
        roots = (staging, *(Path(path).resolve() for path in verification["approved_source_roots"]))
        files = verification["files"]
        _require(
            type(files) is list
            and 0 < len(files) <= limits.max_files
            and sum(row["bytes"] for row in files) <= limits.max_total_bytes,
            "GENERATED_FINAL_EXPORT_FILE_LIMIT",
        )
        measured = {}
        for row in files:
            path = checked_path(Path(row["path"]), roots)
            current = file_record(path, limits)
            _require(
                str(path) not in measured
                and all(current[key] == row[key] for key in ("bytes", "sha256", "mtime_ns")),
                "GENERATED_FINAL_EXPORT_ARTIFACT_BYTES_CHANGED",
            )
            measured[str(path)] = current
        primary = str(checked_path(staging / entry["filename"], (staging,)))
        _require(
            primary in measured
            and any(
                artifact["path"] == primary and artifact["sha256"] == measured[primary]["sha256"]
                for artifact in native["artifacts"]
            ),
            "GENERATED_FINAL_EXPORT_SIGNED_PRIMARY_REQUIRED",
        )
        return {
            "export": exported,
            "output_plan": plan,
            "terminal_source": source,
            "native_request": request,
            "native_receipt": receipt,
            "completion_manifest": manifest,
            "manifest_file": manifest_file,
            "artifact_files": list(measured.values()),
        }
    finally:
        runtime.close()


def _original_stage_receipts(bridge, source, selection):
    """Only the real journal may supply collector input; getter effects are none."""
    from .shared.protocol import InstanceIdentity, validate_receipt, validate_request
    from .state.coordinator import InstanceCoordinator

    with bridge.database.connection() as db:
        stages = db.execute(
            "SELECT * FROM native_garment_stages WHERE job_id=?", (source["job_id"],)
        ).fetchall()
        rows = db.execute(
            "SELECT * FROM native_garment_stage_requests WHERE job_id=? ORDER BY stage_id,ordinal",
            (source["job_id"],),
        ).fetchall()
    _require(
        stages and all(row["state"] == "settled" for row in stages),
        "GENERATED_FINAL_STAGE_UNSETTLED_OBSERVE_ONLY",
    )
    _require(
        len(rows) == len(source["native_terminal"]["request_ids"])
        and {row["request_id"] for row in rows} == set(source["native_terminal"]["request_ids"]),
        "GENERATED_FINAL_STAGE_COUNTER_SCOPE_CHANGED",
    )
    coordinator, pairs = InstanceCoordinator(bridge.database), []
    for row in rows:
        journal = coordinator.get_request(row["request_id"])
        request = validate_request(
            journal["payload"],
            bridge.secret,
            instance=InstanceIdentity.from_mapping(selection["worker_instance"]),
        )
        receipt = validate_receipt(journal["receipt"], request, bridge.secret)
        _require(
            journal["state"] == "responded"
            and canonical_bytes(loads(bytes(row["request_json"]))) == canonical_bytes(request)
            and row["receipt_json"] is not None
            and canonical_bytes(loads(bytes(row["receipt_json"]))) == canonical_bytes(receipt)
            and request["native_call_budget"]["parent_job_id"] == source["job_id"]
            and request["config_sha256"] == bridge.config_sha256,
            "GENERATED_FINAL_STAGE_RECEIPT_CHANGED",
        )
        result = receipt["operation_result"]
        _require(
            result["api_outcome"] == "success"
            and result["effect_state"] in {"none", "applied"}
            and result["postcondition_state"] == "passed",
            "GENERATED_FINAL_STAGE_RESULT_UNCONFIRMED",
        )
        # These original pairs include the read-only scene/getter chain. They
        # are not passed through the mutating-export reader or promoted to applied.
        pairs.append({"request": request, "receipt": receipt, "stage_id": row["stage_id"]})
    from .shared.call_binding import normalize_call

    for stage in stages:
        _require(
            stage["result_json"] is not None and stage["error_json"] is None,
            "GENERATED_FINAL_STAGE_UNSETTLED_OBSERVE_ONLY",
        )
        call, document = loads(bytes(stage["call_json"])), loads(bytes(stage["document_json"]))
        primary = loads(bytes(stage["result_json"]))
        _require(stage["stage_id"] == digest(call["key"]), "GENERATED_FINAL_STAGE_ID_CHANGED")
        primary_pairs = [
            pair
            for pair in pairs
            if pair["stage_id"] == stage["stage_id"]
            and pair["request"]["request_id"] == primary.get("request_id")
        ]
        _require(len(primary_pairs) == 1, "GENERATED_FINAL_STAGE_PRIMARY_REQUIRED")
        pair = primary_pairs[0]
        actual = deepcopy(pair["request"]["operation"])
        actual["kwargs"].pop("__marvd_guard_v3", None)
        binding = bridge.bindings[call["operation"]["capability_id"]]
        _require(
            canonical_bytes(actual) == canonical_bytes(normalize_call(call["operation"], binding))
            and pair["request"]["document_id"] == document["document_id"],
            "GENERATED_FINAL_STAGE_OPERATION_CHANGED",
        )
        _require_native_projection(primary, pair["receipt"]["operation_result"])
    return pairs


def _authenticate_consumers(plan, progress, exports):
    from .artifacts.consumer import compare_consumer_measurements

    for format, exported in exports.items():
        output = progress["outputs"][format]
        consumer = output.get("consumer")
        if not plan["require_consumer"]:
            _require(consumer is None, "GENERATED_UNREQUESTED_CONSUMER_EVIDENCE")
            continue
        _require(
            type(consumer) is dict and consumer.get("state") == "settled",
            "GENERATED_FINAL_CONSUMER_UNKNOWN_OBSERVE_ONLY",
        )
        entry = plan["exports"][format]
        observation, context = consumer["observation"], consumer["context"]
        _require(
            consumer["consumer_id"] == entry["consumer_id"] == plan["consumer_id"]
            and observation.get("consumer_id") == plan["consumer_id"]
            and consumer["expectation_sha256"] == digest(context.get("consumer_expectation")),
            "GENERATED_FINAL_CONSUMER_SOURCE_CHANGED",
        )
        primary = file_record(
            checked_path(Path(_entry_path(entry)), (Path(plan["output_root"]),)), InspectionLimits()
        )
        _require(
            canonical_bytes(primary) == canonical_bytes(consumer["input"]),
            "GENERATED_FINAL_CONSUMER_INPUT_CHANGED",
        )
        measured = deepcopy(observation)
        if observation["state"] == "passed":
            _require(
                observation.get("evidence_id") and observation.get("measurements"),
                "GENERATED_FINAL_CONSUMER_MEASUREMENTS_REQUIRED",
            )
            comparison = compare_consumer_measurements(
                observation,
                context["consumer_expectation"],
                require_materials=bool(context.get("profile", {}).get("require_materials", False)),
            )
            measured.update(
                comparison=comparison, state="passed" if comparison["passed"] else "failed"
            )
        _require(
            canonical_bytes(measured) == canonical_bytes(exported["verification"]["consumer"]),
            "GENERATED_FINAL_CONSUMER_COMPARISON_CHANGED",
        )


def authenticate_delivery(store, action, source, *, read_only=True):
    """Pure original-record authentication, also used before known last-write CAS.

    The installed reader receives the original collector value, artifact-bound
    observer inputs/results and signed getter pairs. No active budget exists in
    this reconstructed session, so it cannot issue a new native request.
    """
    from .bootstrap import create_v3_runtime
    from .broker.generated_finalizer import GeneratedFinalizerSource
    from .generated_project_reopen import selected_reopen_binding
    from .native_runtime import NativeSession
    from .shared.protocol import InstanceIdentity

    selection = selected_reopen_binding(store, action)
    child = store.child_job(action.action_id)
    parent = source["parent_record"]
    result = source["result"]
    retained, delivery = parent.get("delivery", {}), result["generated_delivery"]
    _require(
        source["job_id"] == child["job_id"]
        and parent["job_id"] == child["job_id"]
        and canonical_bytes(parent["selection"]) == canonical_bytes(selection)
        and digest(parent["policy_grant"]) == parent["grant_sha256"]
        and retained.get("external_outcome") == delivery.get("external_outcome") == "settled",
        "GENERATED_FINAL_DELIVERY_PARENT_CHANGED",
    )
    runtime = create_v3_runtime(Path(child["request"]["deployment"]), allow_local_edits=False)
    try:
        bridge = runtime.bridge
        _require(
            Path(bridge.root).resolve()
            == Path(selection["native_runtime"]["runtime_root"]).resolve()
            and Path(bridge.authority_root).resolve() == store.jobs.root.resolve(),
            "GENERATED_FINAL_DELIVERY_RUNTIME_CHANGED",
        )
        from .security import verify_mapping

        with bridge.database.connection() as db:
            recorded = db.execute(
                "SELECT * FROM generated_finalizer_parents WHERE job_id=?", (source["job_id"],)
            ).fetchone()
        _require(
            recorded is not None
            and canonical_bytes(loads(bytes(recorded["payload_json"]))) == canonical_bytes(parent)
            and verify_mapping({**parent, "signature": recorded["signature"]}, bridge.secret),
            "GENERATED_FINAL_DELIVERY_PARENT_CHANGED",
        )
        session = NativeSession(
            bridge, InstanceIdentity.from_mapping(selection["worker_instance"]), parent["bootstrap"]
        )
        session.authenticate_native_budget_contract(
            selection["native_runtime"]["native_contract_request_id"]
        )
        plan = validate_output_plan(
            child["request"]["generated_output_plan"],
            child["request"]["generated_output_plan_sha256"],
            selection,
            native_bindings=bridge.bindings,
            runtime_fingerprint=parent["policy_grant"]["scope"]["runtime_fingerprint"],
        )
        _require(
            plan["status"] == "ready"
            and retained["output_plan_sha256"] == digest(plan) == delivery["output_plan_sha256"],
            "GENERATED_FINAL_OUTPUT_PLAN_SOURCE_CHANGED",
        )
        reopened = result["reopen"]
        session.document_id = reopened["current_document"]["document_id"]
        session.document_generation = reopened["current_document"]["generation"]
        session.document_bound, session._path_observed = True, True
        session._active_path = selection["verifier_local_path"]
        sources = bridge.observation_adapters.get("generated_finalizer_sources_v1", {})
        collector = sources.get(child["request"]["profile_id"]) if type(sources) is dict else None
        _require(
            isinstance(collector, GeneratedFinalizerSource),
            "GENERATED_FINALIZER_SEMANTIC_SOURCE_UNAVAILABLE",
        )
        with bridge.job({"job_id": source["job_id"], "policy_grant": parent["policy_grant"]}):
            prepared = bind_semantic_reads(
                collector.prepare_outputs(session, selection),
                collector.semantic_operations(session, selection),
                bridge.bindings,
            )
            prepared = bind_observation_operations(
                prepared, collector.observation_operations(session, selection), bridge.bindings
            )
        _require(
            prepared.plan_json == child["request"]["generated_output_plan"],
            "GENERATED_FINAL_OUTPUT_PLAN_INSTALLED_SOURCE_CHANGED",
        )
        pairs = _original_stage_receipts(bridge, source, selection)
        collected = retained["collected"]
        if "semantic_source_sha256" in result:
            _require(
                result["semantic_source_sha256"] == digest(collected),
                "GENERATED_FINAL_ORIGINAL_OBSERVATION_CHANGED",
            )
        supplied = deepcopy(collected)
        _require("_generated_delivery" not in supplied, "GENERATED_FINAL_RESERVED_OBSERVATION_KEY")
        supplied["_generated_delivery"] = deepcopy(retained)
        # Retain the genuine parent grant but deliberately enter no budget.
        # NativeSession validates this policy before every read, so an original
        # reader accidentally requesting SDK work refuses before dispatch.
        with bridge.job({"job_id": source["job_id"], "policy_grant": parent["policy_grant"]}):
            observed = collector.authenticate_collected(session, selection, supplied, pairs)
        _require(
            type(observed) is ObservedSnapshot
            and observed.source is session
            and canonical_bytes(observed.value) == canonical_bytes(collected),
            "GENERATED_FINAL_ORIGINAL_OBSERVATION_UNCONFIRMED",
        )
        _require(
            canonical_bytes(delivery["semantics"]) == canonical_bytes(collected["semantics"])
            and canonical_bytes(delivery["garment_quality"])
            == canonical_bytes(collected["garment_quality"]),
            "GENERATED_FINAL_QUALITY_SOURCE_CHANGED",
        )
        exports = delivery["exports"]
        _require(
            set(exports) <= set(plan["exports"]) and set(exports) == set(retained["outputs"]),
            "GENERATED_FINAL_EXPORT_JOURNAL_CHANGED",
        )
        for format, exported in exports.items():
            output = retained["outputs"][format]
            entry = plan["exports"][format]
            _require(
                output["state"] == "settled"
                and canonical_bytes(output["result"]) == canonical_bytes(exported)
                and output["export_id"] == entry["export_id"]
                and output["operation_sha256"] == digest(_entry_intent(entry))
                and output["profile_sha256"] == entry["profile_sha256"],
                "GENERATED_FINAL_EXPORT_UNKNOWN_OBSERVE_ONLY",
            )
            if entry.get("delivery_kind") == "derived_mesh_v1":
                from .generated_derived_delivery import authenticate_derived_export

                with bridge.job(
                    {"job_id": source["job_id"], "policy_grant": parent["policy_grant"]}
                ):
                    authenticate_derived_export(
                        session, selection, plan, format, exported, retained, collected
                    )
            elif exported.get("complete") is True:
                _read_authenticated_export(store, action, format=format, _source=source)
            else:
                # A known measured failure still needs its original SDK result;
                # it is never a completed artifact or a successful delivery.
                native = exported["native_result"]
                request, receipt = _read_native_receipt(
                    bridge, native["request_id"], selection["worker_instance"]
                )
                _require_native_projection(native, receipt["operation_result"])
                _require(
                    request["request_id"] in source["native_terminal"]["request_ids"],
                    "GENERATED_FINAL_EXPORT_NATIVE_SCOPE_CHANGED",
                )
            observers = retained.get("observers", {}).get(format, {})
            _require(
                set(observers) == {"output", "garment"},
                "GENERATED_FINAL_QUALITY_OBSERVERS_REQUIRED",
            )
            _require(
                observers["garment"]["inputs"]["output_observation_sha256"]
                == _stream_digest(observers["output"]["result"])
                and canonical_bytes(observers["garment"]["result"])
                == canonical_bytes(exported["garment_quality"]),
                "GENERATED_FINAL_OBSERVER_INPUT_CHANGED",
            )
            primary = str(Path(_entry_path(plan["exports"][format])).resolve())
            output_observer = observers["output"]
            profile = prepared.profiles[format]
            _require(
                digest(output_observer["inputs"]["context"]["profile"])
                == plan["exports"][format]["profile_sha256"],
                "GENERATED_FINAL_OBSERVER_PROFILE_CHANGED",
            )
            if format == "obj":
                from .artifacts.mesh_observation import read_obj_geometry

                mesh = read_obj_geometry(primary, limits=InspectionLimits())
                scale = profile.coordinates.meters_per_unit
                mesh["vertices"] = [[x * scale * 1000 for x in point] for point in mesh["vertices"]]
                mesh["coordinate_space"] = "canonical_mm"
                _require(
                    canonical_bytes(_mesh_input(mesh))
                    == canonical_bytes(output_observer["inputs"]["mesh"]),
                    "GENERATED_FINAL_OBSERVER_GEOMETRY_CHANGED",
                )
                decoded = output_observer["result"].get("geometry")
                if decoded is not None:
                    _require(
                        decoded.get("artifact", {}).get("sha256") == mesh["artifact"]["sha256"],
                        "GENERATED_FINAL_OBSERVER_DECODED_ARTIFACT_CHANGED",
                    )
                    mesh = decoded
            else:
                mesh = output_observer["result"].get("geometry", {})
                _require(
                    output_observer["inputs"]["mesh"] is None,
                    "GENERATED_FINAL_OBSERVER_INPUT_CHANGED",
                )
            _require(
                canonical_bytes(_mesh_input(mesh))
                == canonical_bytes(observers["garment"]["inputs"]["mesh"]),
                "GENERATED_FINAL_OBSERVER_GEOMETRY_CHANGED",
            )
            from .output_quality import evaluate_output

            evaluated = evaluate_output(
                mesh,
                profile.quality,
                observation=output_observer["result"],
                verification=output_observer["inputs"]["context"]["verification"],
            )
            _require(
                canonical_bytes(evaluated) == canonical_bytes(exported["quality"]),
                "GENERATED_FINAL_OUTPUT_QUALITY_CHANGED",
            )
            for observer in observers.values():
                mesh = observer["inputs"].get("mesh")
                if mesh is not None:
                    artifact = mesh["artifact"]
                    actual = file_record(
                        checked_path(Path(artifact["path"]), (Path(plan["output_root"]),)),
                        InspectionLimits(),
                    )
                    _require(
                        str(Path(artifact["path"]).resolve()) == primary
                        and artifact["sha256"] == actual["sha256"],
                        "GENERATED_FINAL_OBSERVER_ARTIFACT_CHANGED",
                    )
        _authenticate_consumers(plan, retained, exports)
        rebuilt = finish_delivery_files(
            selection,
            PreparedOutputs(child["request"]["generated_output_plan"], {}, {}),
            delivery,
            reopened,
            read_only=read_only,
        )
        if read_only:
            _require(
                canonical_bytes(rebuilt) == canonical_bytes(delivery),
                "GENERATED_FINAL_DELIVERY_MANIFEST_CHANGED",
            )
        return rebuilt
    finally:
        runtime.close()


def failed_delivery_evidence(action, selection, source, delivery):
    _require(
        delivery["outcome"] in {"quality_failed", "source_unavailable"}
        and delivery["external_outcome"] == "settled"
        and source["result"].get("effect_state") == "applied",
        "GENERATED_FINAL_FAILURE_UNCONFIRMED",
    )
    return FinalEvidence(
        worker_id=selection["worker_scope"]["worker_id"],
        selected_candidate_id=selection["candidate_id"],
        selected_project_sha256=selection["selected_project_sha256"],
        reopened_project_receipt_ref=source["reopened_project_receipt_ref"],
        generated_semantics_receipt_ref="",
        final_garment_quality_passed=False,
        final_output_quality_passed=False,
        final_quality_manifest_ref="",
        delivery_manifests={},
        consumer_comparison_refs={},
        terminal_settlement_ref=source["terminal_ref"],
        outcome=delivery["outcome"],
    )


def project_verified_delivery(action, selection, source, *, authenticated_delivery):
    """Internal final projection AFTER authenticate_finalizer_terminal and the
    per-export journal/manifest/semantic checks in the integration document.

    authenticated_delivery is produced by that installed reader from original
    records. This function alone is not an authority for arbitrary dictionaries.
    No final_evidence is embedded in the parent before its terminal ref exists.
    """
    value = authenticated_delivery
    _require(
        value["selection_sha256"] == digest(selection)
        and value["finalize_action_id"] == action.action_id
        and value["parent_job_id"] == source["job_id"]
        and value["terminal_ref"] == source["terminal_ref"],
        "GENERATED_FINAL_DELIVERY_SOURCE_CHANGED",
    )
    _require(
        value["selected_project_sha256"] == selection["selected_project_sha256"]
        and value["reopened_project_receipt_ref"] == source["reopened_project_receipt_ref"],
        "GENERATED_FINAL_DELIVERED_PROJECT_CHANGED",
    )
    _require(
        value["semantics"]["state"] == "passed"
        and value["semantics"]["expected_features_sha256"] == value["expected_features_sha256"]
        and bool(value["semantics"]["receipt_ref"]),
        "GENERATED_FINAL_EDITABLE_SEMANTICS_UNVERIFIED",
    )
    exports = value["exports"]
    formats = set(selection["requested_formats"])
    _require(
        set(exports) == formats and set(value["delivery_manifests"]) == {"zprj", *formats},
        "GENERATED_FINAL_REQUESTED_FORMATS_MISSING",
    )
    garment_passed = value["garment_quality"]["quality_state"] == "pass"
    output_passed = all(
        row["quality"]["state"] == "pass" and row["quality_complete"] is True
        for row in exports.values()
    )
    _require(
        garment_passed and output_passed and value["external_outcome"] == "settled",
        "GENERATED_FINAL_REQUIRED_QUALITY_OR_CONSUMER_UNVERIFIED",
    )
    _require(
        all(
            row["complete"] is True
            and row["artifact_complete"] is True
            and row["native_result"]["request_id"] in source["native_terminal"]["request_ids"]
            for row in exports.values()
        ),
        "GENERATED_FINAL_EXPORT_JOURNALS_REQUIRED",
    )
    comparisons = value["consumer_comparison_refs"]
    if selection["require_consumer"]:
        _require(
            set(comparisons) == formats
            and all(comparisons.values())
            and all(
                row["consumer_state"] == "passed"
                and row["verification"]["consumer"]["consumer_id"] == selection["consumer_id"]
                and row["verification"]["consumer"]["comparison"]["passed"] is True
                for row in exports.values()
            ),
            "GENERATED_FINAL_CONSUMER_UNVERIFIED",
        )
    else:
        _require(not comparisons, "GENERATED_UNREQUESTED_CONSUMER_EVIDENCE")
    _require(bool(value["final_quality_manifest_ref"]), "GENERATED_FINAL_QUALITY_MANIFEST_REQUIRED")
    return FinalEvidence(
        worker_id=selection["worker_scope"]["worker_id"],
        selected_candidate_id=selection["candidate_id"],
        selected_project_sha256=selection["selected_project_sha256"],
        reopened_project_receipt_ref=source["reopened_project_receipt_ref"],
        generated_semantics_receipt_ref=value["semantics"]["receipt_ref"],
        final_garment_quality_passed=garment_passed,
        final_output_quality_passed=output_passed,
        final_quality_manifest_ref=value["final_quality_manifest_ref"],
        delivery_manifests=dict(value["delivery_manifests"]),
        consumer_comparison_refs=dict(comparisons),
        terminal_settlement_ref=source["terminal_ref"],
        outcome="verified",
    )
