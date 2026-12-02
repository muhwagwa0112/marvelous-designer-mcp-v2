"""Signed, single-purpose authority for a queued selected-project verifier."""

import time
from dataclasses import dataclass

from ..security import sign_mapping, verify_mapping
from ..shared.codec import digest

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
    from datetime import datetime

    from ..contracts import runtime_fingerprint

    deadline = datetime.fromisoformat(selection["deadline_utc"].replace("Z", "+00:00")).timestamp()
    if (
        session.instance.to_dict() != selection["worker_instance"]
        or min(approval.get("expires_at", 0), deadline) <= time.time()
    ):
        raise ValueError("GENERATED_FINALIZER_APPROVED_INSTANCE_CHANGED")
    from ..generated_delivery_completion import validate_output_plan

    output_plan = validate_output_plan(
        job["request"].get("generated_output_plan"),
        job["request"].get("generated_output_plan_sha256"),
        selection,
        native_bindings=session.bridge.bindings,
        runtime_fingerprint=runtime_fingerprint(session._runtime_snapshot),
    )
    grant = {
        "policy_type": POLICY_TYPE,
        "policy_id": "local_authoring_v1",
        "job_kind": KIND,
        "mutation": True,
        "job_id": job["job_id"],
        "request_sha256": digest(job["request"]),
        "approval_sha256": digest(approval),
        "generated_selected_reopen": selection,
        "native_limit": selection["native_reservation"],
        "generated_output_plan": output_plan,
        "generated_output_plan_sha256": digest(output_plan),
        "scope": {
            "instance": session.instance.to_dict(),
            "config_sha256": session.bridge.config_sha256,
            "contracts_sha256": digest(session.bridge.bindings),
            "runtime_fingerprint": runtime_fingerprint(session._runtime_snapshot),
        },
        "expires_at": min(approval["expires_at"], deadline),
    }
    if not grant["scope"]["runtime_fingerprint"]:
        raise ValueError("GENERATED_FINALIZER_RUNTIME_CONTRACT_REQUIRED")
    grant["signature"] = sign_mapping(grant, session.bridge.secret)
    return GeneratedFinalizerPolicy(grant)


def validated_grant(session):
    from ..contracts import runtime_fingerprint
    from ..native_runtime import NativeJobBudget

    context = session.bridge.job_context or {}
    grant = context.get("policy_grant") or {}
    if grant.get("policy_type") != POLICY_TYPE:
        return None
    if (
        not verify_mapping(grant, session.bridge.secret)
        or session.bridge.profile_version != 3
        or grant.get("job_kind") != KIND
        or grant.get("job_id") != context.get("job_id")
        or grant.get("mutation") is not True
        or grant.get("expires_at", 0) <= time.time()
        or grant.get("scope")
        != {
            "instance": session.instance.to_dict(),
            "config_sha256": session.bridge.config_sha256,
            "contracts_sha256": digest(session.bridge.bindings),
            "runtime_fingerprint": runtime_fingerprint(session._runtime_snapshot),
        }
    ):
        raise ValueError("GENERATED_FINALIZER_SIGNED_GRANT_REQUIRED")
    selection = grant["generated_selected_reopen"]
    if grant["native_limit"] != selection["native_reservation"]:
        raise ValueError("GENERATED_FINALIZER_BUDGET_CHANGED")
    NativeJobBudget.require_active(session, job_id=grant["job_id"], limit=grant["native_limit"])
    from ..generated_scope import require_generated_worker
    from ..generated_worker_lifecycle import require_worker_not_fenced

    require_worker_not_fenced(
        session.bridge.authority_root,
        instance=session.instance.to_dict(),
        worker_id=selection["worker_scope"]["worker_id"],
    )
    require_generated_worker(session, {"observation": selection["worker_scope"]})
    return grant


def authorize_generated_finalizer_operation(session, operation, binding):
    grant = validated_grant(session)
    if grant is None:
        return False
    # Every accepted-parent read/mutation must be in its durable stage journal,
    # including hidden nested requests. SDK-free preparation cannot issue calls.
    from ..native_garment_stages import _ACTIVE, NativeGarmentStages

    active = _ACTIVE.get()
    if (
        active is None
        or type(active[0]) is not NativeGarmentStages
        or active[0].session is not session
        or active[0].job_id != grant["job_id"]
    ):
        raise ValueError("GENERATED_FINALIZER_JOURNALED_STAGE_REQUIRED")
    effects = set(binding["effects"])
    if operation["capability_id"] in READS and not effects - {"scene_read"}:
        return True
    from ..generated_delivery_completion import (
        approved_export_operation,
        approved_observation_operation,
        approved_semantic_operation,
    )

    if (
        approved_export_operation(session, operation, binding)
        or approved_semantic_operation(session, operation, binding)
        or approved_observation_operation(session, operation, binding)
    ):
        return True
    if grant["generated_output_plan"]["status"] != "ready":
        raise ValueError("GENERATED_FINALIZER_OUTPUT_SOURCE_UNAVAILABLE")
    if (
        operation["capability_id"] != "api.import_api.ImportZprjW"
        or "destructive" not in effects
        or "external" in effects
    ):
        raise ValueError("GENERATED_FINALIZER_CAPABILITY_NOT_APPROVED")
    selection = grant["generated_selected_reopen"]
    if selection["initial_document"] != {
        "document_id": session.document_id,
        "generation": session.document_generation,
    }:
        raise ValueError("GENERATED_FINALIZER_DOCUMENT_CHANGED_BEFORE_REOPEN")
    from ..generated_project_reopen import consume_reopen_intent, require_reopen_contract

    require_reopen_contract(session)
    consume_reopen_intent(
        session.bridge.database,
        action_id=selection["finalize_action_id"],
        job_id=grant["job_id"],
        grant_sha256=digest(grant),
        operation=operation,
    )
    return True
