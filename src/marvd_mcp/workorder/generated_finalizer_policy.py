"""Signed, single-purpose authority for a queued selected-project verifier."""
from dataclasses import dataclass
import time

from ..security import sign_mapping, verify_mapping
from ..shared.codec import canonical_bytes, digest

KIND = "domain.garment.generated_finalize"
POLICY_TYPE = "generated_selected_finalize_v1"
READS = {"workflow.scene_info", "workflow.list_patterns", "workflow.list_fabrics"}


@dataclass(frozen=True)
class GeneratedFinalizerPolicy:
    grant: dict
    mutation: bool = True

    def as_dict(self):
        return dict(self.grant)


def issue_policy(job, *, session, selection, approval):
    from ..contracts import runtime_fingerprint
    from datetime import datetime
    deadline = datetime.fromisoformat(selection["deadline_utc"].replace("Z", "+00:00")).timestamp()
    if (session.instance.to_dict() != selection["worker_instance"]
            or min(approval.get("expires_at", 0), deadline) <= time.time()):
        raise ValueError("GENERATED_FINALIZER_APPROVED_INSTANCE_CHANGED")
    grant = {"policy_type": POLICY_TYPE, "policy_id": "local_authoring_v1",
        "job_kind": KIND, "mutation": True, "job_id": job["job_id"],
        "request_sha256": digest(job["request"]), "approval_sha256": digest(approval),
        "generated_selected_reopen": selection, "native_limit": selection["native_reservation"],
        "scope": {"instance": session.instance.to_dict(),
            "config_sha256": session.bridge.config_sha256, "contracts_sha256": digest(session.bridge.bindings),
            "runtime_fingerprint": runtime_fingerprint(session._runtime_snapshot)},
        "expires_at": min(approval["expires_at"], deadline)}
    if not grant["scope"]["runtime_fingerprint"]:
        raise ValueError("GENERATED_FINALIZER_RUNTIME_CONTRACT_REQUIRED")
    grant["signature"] = sign_mapping(grant, session.bridge.secret)
    return GeneratedFinalizerPolicy(grant)


def validated_grant(session):
    from ..native_runtime import NativeJobBudget
    from ..contracts import runtime_fingerprint
    context = session.bridge.job_context or {}
    grant = context.get("policy_grant") or {}
    if grant.get("policy_type") != POLICY_TYPE:
        return None
    if (not verify_mapping(grant, session.bridge.secret) or session.bridge.profile_version != 3
            or grant.get("job_kind") != KIND or grant.get("job_id") != context.get("job_id")
            or grant.get("mutation") is not True or grant.get("expires_at", 0) <= time.time()
            or grant.get("scope") != {"instance": session.instance.to_dict(),
                "config_sha256": session.bridge.config_sha256, "contracts_sha256": digest(session.bridge.bindings),
                "runtime_fingerprint": runtime_fingerprint(session._runtime_snapshot)}):
        raise ValueError("GENERATED_FINALIZER_SIGNED_GRANT_REQUIRED")
    selection = grant["generated_selected_reopen"]
    if grant["native_limit"] != selection["native_reservation"]:
        raise ValueError("GENERATED_FINALIZER_BUDGET_CHANGED")
    NativeJobBudget.require_active(session, job_id=grant["job_id"], limit=grant["native_limit"])
    from ..generated_scope import require_generated_worker
    from ..generated_worker_lifecycle import require_worker_not_fenced
    require_worker_not_fenced(session.bridge.authority_root, instance=session.instance.to_dict(),
                              worker_id=selection["worker_scope"]["worker_id"])
    require_generated_worker(session, {"observation": selection["worker_scope"]})
    return grant


def authorize_generated_finalizer_operation(session, operation, binding):
    grant = validated_grant(session)
    if grant is None:
        return False
    effects = set(binding["effects"])
    if operation["capability_id"] in READS and not effects - {"scene_read"}:
        return True
    if (operation["capability_id"] != "api.import_api.ImportZprjW"
            or "destructive" not in effects or "external" in effects):
        raise ValueError("GENERATED_FINALIZER_CAPABILITY_NOT_APPROVED")
    selection = grant["generated_selected_reopen"]
    if selection["initial_document"] != {"document_id": session.document_id,
                                         "generation": session.document_generation}:
        raise ValueError("GENERATED_FINALIZER_DOCUMENT_CHANGED_BEFORE_REOPEN")
    from ..generated_project_reopen import consume_reopen_intent, require_reopen_contract
    require_reopen_contract(session)
    consume_reopen_intent(session.bridge.database, action_id=selection["finalize_action_id"],
        job_id=grant["job_id"], grant_sha256=digest(grant), operation=operation)
    return True
