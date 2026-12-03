"""Ordinary native garment approval, separate from qualification fixture grants."""

import time
from dataclasses import dataclass
from pathlib import Path

from ..security import sign_mapping, verify_mapping
from ..shared.codec import canonical_bytes, digest

KIND = "domain.garment"
POLICY_TYPE = "native_garment_v1"


@dataclass(frozen=True)
class NativeGarmentPolicy:
    grant: dict
    mutation: bool = True

    def as_dict(self):
        return dict(self.grant)


def native_scope(session, snapshot):
    """Use observed document generation; it is not a physical mesh epoch."""
    from ..contracts import runtime_fingerprint

    observation = snapshot.get("document_observation") or {}
    generation = observation.get("document_generation")
    if (
        snapshot.get("instance") != session.instance.to_dict()
        or type(snapshot.get("document_id")) is not str
        or type(generation) is not int
        or generation < 0
    ):
        raise ValueError("NATIVE_GARMENT_DOCUMENT_SCOPE_UNAVAILABLE")
    fingerprint = runtime_fingerprint(session._runtime_snapshot)
    if fingerprint is None:
        raise ValueError("NATIVE_GARMENT_RUNTIME_UNQUALIFIED")
    return {
        "scope_contract": "native_document_generation_v1",
        "instance": session.instance.to_dict(),
        "document_id": snapshot["document_id"],
        "document_generation": generation,
        "runtime_fingerprint": fingerprint,
        "config_sha256": session.bridge.config_sha256,
        "contracts_sha256": digest(session.bridge.bindings),
        "output_roots": [str(Path(path).resolve()) for path in session.bridge.output_roots],
    }


def validate_approval(
    receipt, *, bridge, plan, environment_sha256, profile_id, capability_ids, intent_id
):
    import hashlib

    from ..atomic import canonical_json_bytes

    secret = (Path(bridge.root) / "secret.bin").read_bytes()
    approved = {
        "plan_id": plan.plan_id,
        "plan_sha256": plan.plan_sha256,
        "environment_sha256": environment_sha256,
        "profile_id": profile_id,
        "capability_ids": list(capability_ids),
    }
    if (
        not verify_mapping(receipt, secret)
        or receipt.get("policy_id") != "local_authoring_v1"
        or receipt.get("intent_id") != intent_id
        or receipt.get("expires_at", 0) <= time.time()
        or receipt.get("plan_sha256") != hashlib.sha256(canonical_json_bytes(approved)).hexdigest()
        or receipt.get("capability_id") != "workflow.garment_authoring"
        or receipt.get("approval_basis")
        not in {"installed_local_edit_policy", "consumed_exact_confirmation"}
    ):
        raise ValueError("NATIVE_GARMENT_APPROVAL_REJECTED")
    scope = receipt.get("scope")
    if (
        type(scope) is not dict
        or scope.get("scope_contract") != "native_document_generation_v1"
        or scope.get("config_sha256") != bridge.config_sha256
        or scope.get("contracts_sha256") != digest(bridge.bindings)
        or scope.get("output_roots") != [str(Path(path).resolve()) for path in bridge.output_roots]
        or type(scope.get("document_generation")) is not int
        or type(scope.get("document_id")) is not str
        or type(scope.get("instance")) is not dict
    ):
        raise ValueError("NATIVE_GARMENT_APPROVAL_SCOPE_CHANGED")
    return scope


def issue_policy(job, *, bridge, plan, record, capability_ids):
    request = job["request"]
    scope = validate_approval(
        request["approval_receipt"],
        bridge=bridge,
        plan=plan,
        environment_sha256=digest(record["authoring"]),
        profile_id=request["profile_id"],
        capability_ids=capability_ids,
        intent_id=request["intent_id"],
    )
    if canonical_bytes(scope) != canonical_bytes(record["authoring"]["scope"]):
        raise ValueError("NATIVE_GARMENT_APPROVED_ENVIRONMENT_CHANGED")
    grant = {
        "policy_type": POLICY_TYPE,
        "policy_id": "local_authoring_v1",
        "job_kind": KIND,
        "mutation": True,
        "job_id": job["job_id"],
        "intent_id": request["intent_id"],
        "plan_id": plan.plan_id,
        "plan_sha256": plan.plan_sha256,
        "environment_sha256": digest(record["authoring"]),
        "scope": scope,
        "capability_ids": list(capability_ids),
        "native_limit": plan.spec.budget.native_calls,
        "expires_at": request["approval_receipt"]["expires_at"],
        "approval_sha256": digest(request["approval_receipt"]),
    }
    if plan.spec.execution_scope.mode in {"owned_project", "generated_candidate"}:
        from ..garment_execution_scope import compile_execution_scope

        owned, diagnostics = compile_execution_scope(plan.spec, record.get("capabilities", {}))
        if diagnostics or not owned or owned["observation"]["instance"] != scope["instance"]:
            raise ValueError("NATIVE_GARMENT_OWNED_LIFECYCLE_UNQUALIFIED")
        if owned["observation"]["document"] != {
            "document_id": scope["document_id"],
            "generation": scope["document_generation"],
        }:
            raise ValueError("NATIVE_GARMENT_OWNED_LIFECYCLE_SCOPE_CHANGED")
        if plan.spec.execution_scope.mode == "generated_candidate":
            from ..generated_worker_lifecycle import require_worker_not_fenced

            require_worker_not_fenced(
                bridge.authority_root,
                instance=scope["instance"],
                worker_id=owned["observation"]["worker_id"],
            )
            grant["generated_candidate"] = owned
        else:
            grant["owned_project"] = owned
    grant["signature"] = sign_mapping(grant, bridge.secret)
    return NativeGarmentPolicy(grant)


def _validated_session_grant(session):
    from ..contracts import runtime_fingerprint
    from ..native_runtime import NativeJobBudget

    binding = session.bridge.job_context or {}
    grant = binding.get("policy_grant") or {}
    if grant.get("policy_type") != POLICY_TYPE:
        return None
    if (
        session.bridge.profile_version not in (3, 4)
        or not verify_mapping(grant, session.bridge.secret)
        or grant.get("job_id") != binding.get("job_id")
        or grant.get("job_kind") != KIND
        or grant.get("mutation") is not True
        or grant.get("expires_at", 0) <= time.time()
        or grant["scope"].get("instance") != session.instance.to_dict()
        or grant["scope"].get("config_sha256") != session.bridge.config_sha256
        or grant["scope"].get("contracts_sha256") != digest(session.bridge.bindings)
        or grant["scope"].get("runtime_fingerprint")
        != runtime_fingerprint(session._runtime_snapshot)
    ):
        raise ValueError("NATIVE_GARMENT_GRANT_REJECTED")
    if grant.get("generated_candidate") is not None:
        from ..generated_worker_lifecycle import require_worker_not_fenced

        require_worker_not_fenced(
            session.bridge.authority_root,
            instance=session.instance.to_dict(),
            worker_id=grant["generated_candidate"]["observation"]["worker_id"],
        )
    NativeJobBudget.require_active(session, job_id=grant["job_id"], limit=grant["native_limit"])
    return grant


def admit_native_garment_scope(session, grant, snapshot):
    """Call after the first budgeted inspection and before checkpoint/mutation."""
    actual_grant = _validated_session_grant(session)
    if actual_grant is None or canonical_bytes(actual_grant) != canonical_bytes(grant):
        raise ValueError("NATIVE_GARMENT_GRANT_REQUIRED")
    expected = {key: grant["scope"][key] for key in native_scope(session, snapshot)}
    if canonical_bytes(native_scope(session, snapshot)) != canonical_bytes(expected):
        raise ValueError("NATIVE_GARMENT_DOCUMENT_CHANGED_BEFORE_ENTRY")
    if grant.get("generated_candidate") is not None:
        from ..generated_scope import admit_generated_scope

        admit_generated_scope(session, grant, snapshot)
    session._native_garment_admission = (
        digest(grant),
        session.document_id,
        session.document_generation,
    )


def authorize_native_garment_operation(session, operation, binding):
    grant = _validated_session_grant(session)
    if grant is None:
        return False
    if operation["capability_id"] not in grant["capability_ids"]:
        raise ValueError("NATIVE_GARMENT_CAPABILITY_NOT_APPROVED")
    effects = set(binding["effects"])
    if effects - {"scene_read"}:
        if session.__dict__.get("_native_garment_admission") != (
            digest(grant),
            session.document_id,
            session.document_generation,
        ):
            raise ValueError("NATIVE_GARMENT_DOCUMENT_ADMISSION_REQUIRED")
        if effects & {"external", "destructive"}:
            from ..generated_feature_import import admit_generated_feature_import
            from ..owned_project_restore import admit_owned_restore_operation

            if not (
                admit_generated_feature_import(session, operation, binding, grant)
                or admit_owned_restore_operation(session, operation, binding, grant)
            ):
                raise ValueError("NATIVE_GARMENT_DESTRUCTIVE_ROUTE_NOT_ADMITTED")
    return True


def accept_native_garment_checkpoint(session, before, result):
    """Advance only the same-document lineage of the actual owned checkpoint."""
    grant = _validated_session_grant(session)
    if grant is None:
        return
    previous = session.__dict__.get("_native_garment_admission")
    if (
        previous
        != (
            digest(grant),
            before["document_id"],
            before["document_observation"]["document_generation"],
        )
        or session.document_id != before["document_id"]
        or result.get("api_outcome") != "success"
        or result.get("postcondition_state") != "passed"
        or result.get("effect_state") != "applied"
    ):
        raise ValueError("NATIVE_GARMENT_CHECKPOINT_LINEAGE_UNVERIFIED")
    session._native_garment_admission = (
        digest(grant),
        session.document_id,
        session.document_generation,
    )
