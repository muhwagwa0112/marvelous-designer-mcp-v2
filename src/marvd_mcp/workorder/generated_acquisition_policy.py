"""Native admission policy for the installed generated acquisition source.

This issuer derives one concrete worker's preparation scope from the retained
exact batch approval. It is not an ordinary garment grant or a fixture policy.
The caller supplies an installed source object, never an arbitrary wire factory.
"""

import time
from copy import deepcopy
from pathlib import Path

from ..generated_candidates import ActionKind, EvidenceRejected
from ..generated_store import _deadline
from ..security import sign_mapping, verify_mapping
from ..shared.call_binding import normalize_call
from ..shared.codec import canonical_bytes, digest, loads

POLICY_TYPE = "generated_worker_acquisition_v1"


def _require(value, reason):
    if not value:
        raise EvidenceRejected(reason)


def issue_acquisition_policy(source, action, session, operations):
    from ..generated_acquisition import InstalledGeneratedAcquisitionSource

    _require(
        type(source) is InstalledGeneratedAcquisitionSource,
        "GENERATED_ACQUISITION_INSTALLED_SOURCE_REQUIRED",
    )
    source.store._same_action(action)
    plan = source.store.load_approved_batch(action.run_id)
    record = source.record(action)
    manifest = source.store.approval_manifest(action.run_id)
    _require(
        action.kind is ActionKind.ACQUIRE
        and record["state"] == "native_entering"
        and record["instance"] == session.instance.to_dict()
        and manifest["acquisition_policy"]["source_id"] == source.source_id
        and manifest["acquisition_policy"]["source_sha256"] == source.source_sha256
        and session.bridge.profile_version == 3,
        "GENERATED_ACQUISITION_SCOPE_CHANGED",
    )
    _require(_deadline(plan) > time.time(), "GENERATED_ACQUISITION_APPROVAL_EXPIRED")
    source.require_live_process(record)
    expected = source.operations_for(action, record)
    _require(
        canonical_bytes(expected) == canonical_bytes(operations),
        "GENERATED_ACQUISITION_OPERATION_PLAN_CHANGED",
    )
    normalized = []
    for operation in operations:
        binding = session.binding(operation)
        value = normalize_call(operation, binding)
        _require(
            value["capability_id"]
            in {
                "api.import_api.ImportOBJW",
                "api.export_api.ExportOBJW",
            },
            "GENERATED_ACQUISITION_FIXED_API_REQUIRED",
        )
        normalized.append(value)
    grant = {
        "policy_type": POLICY_TYPE,
        "job_id": action.action_id,
        "action_id": action.action_id,
        "run_id": action.run_id,
        "action_arguments_sha256": digest(loads(action.arguments_json)),
        "approval_sha256": digest(source.store.approval_receipt(action.run_id)),
        "source_id": source.source_id,
        "source_sha256": source.source_sha256,
        "acquisition_record_sha256": digest(record),
        "instance": session.instance.to_dict(),
        "config_sha256": session.bridge.config_sha256,
        "contracts_sha256": digest(session.bridge.bindings),
        "native_limit": action.native_reservation,
        "expires_at": _deadline(plan),
        "operations": normalized,
        "avatar_asset": deepcopy(record.get("avatar_asset")),
        "output_root": record["output_root"],
    }
    grant["signature"] = sign_mapping(grant, session.bridge.secret)
    return grant


def authorize_generated_acquisition_operation(session, operation, binding):
    context = session.bridge.job_context or {}
    grant = context.get("policy_grant") or {}
    if grant.get("policy_type") != POLICY_TYPE:
        return False
    from ..broker.store import JobStore
    from ..generated_acquisition import InstalledGeneratedAcquisitionSource
    from ..generated_store import GeneratedCandidateStore
    from ..native_job_budget import NativeJobBudget

    store = GeneratedCandidateStore(
        JobStore(session.bridge.authority_root), approval_root=session.bridge.root
    )
    action = store.action(grant["action_id"])
    source = session.bridge.observation_adapters.get("generated_acquisition_source_v1")
    _require(
        type(source) is InstalledGeneratedAcquisitionSource
        and verify_mapping(grant, session.bridge.secret)
        and context.get("job_id") == action.action_id == grant["job_id"]
        and grant["run_id"] == action.run_id
        and grant["approval_sha256"] == digest(store.approval_receipt(action.run_id))
        and grant["source_id"] == source.source_id
        and grant["source_sha256"] == source.source_sha256
        and grant["instance"] == session.instance.to_dict()
        and grant["config_sha256"] == session.bridge.config_sha256
        and grant["contracts_sha256"] == digest(session.bridge.bindings)
        and grant["expires_at"] > time.time(),
        "GENERATED_ACQUISITION_GRANT_REJECTED",
    )
    NativeJobBudget.require_active(session, job_id=action.action_id, limit=grant["native_limit"])
    source.require_live_process(source.record(action))
    if not set(binding["effects"]) - {"scene_read"}:
        return True
    from ..native_garment_stages import _ACTIVE, NativeGarmentStages

    active = _ACTIVE.get()
    _require(
        active is not None
        and type(active[0]) is NativeGarmentStages
        and active[0].session is session
        and active[0].job_id == action.action_id,
        "GENERATED_ACQUISITION_JOURNALED_OPERATION_REQUIRED",
    )
    _require(
        any(canonical_bytes(operation) == canonical_bytes(item) for item in grant["operations"]),
        "GENERATED_ACQUISITION_OPERATION_OUTSIDE_APPROVAL",
    )
    asset = grant.get("avatar_asset")
    if asset is not None:
        from ..shared.bootstrap import file_digest

        _require(
            file_digest(Path(asset["path"])) == asset["sha256"], "GENERATED_AVATAR_ASSET_CHANGED"
        )
    return True
