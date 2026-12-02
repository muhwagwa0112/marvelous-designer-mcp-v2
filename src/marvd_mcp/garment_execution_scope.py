"""Scope selection over installed source observations, never user ownership flags.

This compiler contract does not acquire a dedicated MD process or implement a
restore. Missing native suppliers stay blockers. Its observations belong in the
trusted environment capability row and therefore in the immutable plan hash.
"""

from copy import deepcopy
from pathlib import Path

from .reimport_preservation import PRESERVATION_SCOPES
from .scene.snapshots import ObservedSnapshot
from .shared.codec import canonical_bytes, digest
from .shared.protocol import InstanceIdentity, strict_uuid

SCOPE_CONTRACT = "garment_execution_scope_v1"
OWNED_PRESERVATION = "full_owned_document_roundtrip"
OWNED_PRESERVE_CAPABILITY = "authoring.preserve.owned_project"
REQUIRED_OWNED_STATES = PRESERVATION_SCOPES | {"grainline"}


def canonical_spec(spec):
    """Keep legacy semantic plan bytes stable when no new scope was requested."""
    value = spec.model_dump(mode="json")
    if value.get("execution_scope") == {"mode": "existing_document", "output_root": None}:
        value.pop("execution_scope")
    return value


def preserve_capability(spec):
    if spec.execution_scope.mode == "generated_candidate":
        from .generated_scope import CAPABILITY

        return CAPABILITY
    return (
        OWNED_PRESERVE_CAPABILITY
        if spec.execution_scope.mode == "owned_project"
        else "authoring.preserve"
    )


def _receipts(value):
    return type(value) is list and bool(value) and all(type(row) is dict and row for row in value)


def _root(value):
    if type(value) is not str or not value or not Path(value).is_absolute():
        raise ValueError("GARMENT_EXECUTION_ROOT_UNOBSERVED")
    return Path(value).resolve()


def _overlap(first, second):
    return first == second or first in second.parents or second in first.parents


def _document(value):
    if (
        type(value) is not dict
        or set(value) != {"document_id", "generation"}
        or type(value["document_id"]) is not str
        or not value["document_id"]
        or type(value["generation"]) is not int
        or value["generation"] < 0
    ):
        raise ValueError("GARMENT_EXECUTION_DOCUMENT_UNOBSERVED")
    return value


def preservation_state_diagnostics(states, *, required=()):
    """Product absence needs product evidence; missing observations remain unknown."""
    rows = []
    if type(states) is not dict:
        states = {}
    for name in sorted(set(required) | states.keys()):
        row = states.get(name)
        reason = None
        if type(row) is not dict or row.get("state") == "unobserved":
            reason = "GARMENT_PRESERVATION_STATE_UNOBSERVED"
        elif row.get("state") not in {
            "present",
            "verified_absent",
            "not_applicable",
        } or not _receipts(row.get("source_receipts")):
            reason = "GARMENT_PRESERVATION_STATE_EVIDENCE_REQUIRED"
        elif row["state"] == "not_applicable":
            product = row.get("product_contract")
            if (
                name != "colorway"
                or type(product) is not dict
                or product.get("feature") != "colorway"
                or product.get("supported") is not False
                or not product.get("evidence_id")
                or not _receipts(product.get("source_receipts"))
            ):
                reason = "GARMENT_PRESERVATION_PRODUCT_CONTRACT_REQUIRED"
        if reason:
            rows.append({"feature": "authoring.preserve", "target": name, "reason_code": reason})
    return rows


def _owned_observation(spec, capability):
    if type(capability) is not dict or capability.get("contract") != SCOPE_CONTRACT:
        raise ValueError("GARMENT_OWNED_PROJECT_OBSERVATION_UNAVAILABLE")
    value = capability.get("observation")
    if type(value) is not dict or value.get("mode") != "owned_project":
        raise ValueError("GARMENT_OWNED_PROJECT_OBSERVATION_UNAVAILABLE")
    strict_uuid(value.get("lifecycle_id"))
    instance = InstanceIdentity.from_mapping(value.get("instance"))
    current = _document(value.get("document"))
    original = value.get("original")
    if type(original) is not dict:
        raise ValueError("GARMENT_ORIGINAL_DOCUMENT_PROTECTION_UNOBSERVED")
    prior_instance = InstanceIdentity.from_mapping(original.get("instance"))
    prior = _document(original.get("document"))
    # A second document in the same process is not independent isolation.
    if instance.pid == prior_instance.pid or current["document_id"] == prior["document_id"]:
        raise ValueError("GARMENT_OWNED_PROJECT_DEDICATED_PROCESS_REQUIRED")
    roots = value.get("output_roots")
    protected = original.get("protected_roots")
    if type(roots) is not list or not roots or type(protected) is not list or not protected:
        raise ValueError("GARMENT_EXECUTION_ROOT_UNOBSERVED")
    roots, protected = [_root(root) for root in roots], [_root(root) for root in protected]
    if len(set(roots)) != len(roots) or len(set(protected)) != len(protected):
        raise ValueError("GARMENT_EXECUTION_ROOT_DUPLICATED")
    project_root = _root(value.get("project_root"))
    if not any(project_root == root or root in project_root.parents for root in roots):
        raise ValueError("GARMENT_OWNED_PROJECT_ROOT_OUTSIDE_OUTPUT_SCOPE")
    if any(_overlap(root, previous) for root in roots for previous in protected):
        raise ValueError("GARMENT_OWNED_OUTPUT_OVERLAPS_PROTECTED_ROOT")
    requested = spec.execution_scope.output_root
    if requested is not None and _root(requested) not in roots:
        raise ValueError("GARMENT_REQUESTED_OUTPUT_ROOT_NOT_OWNED")
    for field, reason in (
        ("dedicated_process_receipts", "GARMENT_OWNED_PROCESS_OBSERVATION_REQUIRED"),
        ("document_ownership_receipts", "GARMENT_OWNED_DOCUMENT_OBSERVATION_REQUIRED"),
        ("original_protection_receipts", "GARMENT_ORIGINAL_DOCUMENT_PROTECTION_UNOBSERVED"),
        ("output_ownership_receipts", "GARMENT_OWNED_OUTPUT_OBSERVATION_REQUIRED"),
    ):
        if not _receipts(value.get(field)):
            raise ValueError(reason)
    canonical_bytes(value)
    return deepcopy(value)


def compile_execution_scope(spec, capabilities):
    """Return immutable source binding and all pre-mutation scope diagnostics."""
    mode = spec.execution_scope.mode
    if mode == "generated_candidate":
        from .generated_scope import compile_generated_scope

        return compile_generated_scope(spec, capabilities)
    preservation = capabilities.get(preserve_capability(spec), {})
    diagnostics = []
    if mode == "existing_document":
        if isinstance(preservation, dict) and "states" in preservation:
            diagnostics.extend(preservation_state_diagnostics(preservation["states"]))
        # Legacy input retains its exact prior selective preservation contract.
        if spec.execution_scope.output_root is None:
            return None, diagnostics
        row = capabilities.get("authoring.execution_scope", {})
        value = row.get("observation") if type(row) is dict else None
        try:
            if (
                row.get("contract") != SCOPE_CONTRACT
                or type(value) is not dict
                or value.get("mode") != "existing_document"
            ):
                raise ValueError("GARMENT_EXISTING_OUTPUT_SCOPE_OBSERVATION_UNAVAILABLE")
            InstanceIdentity.from_mapping(value.get("instance"))
            _document(value.get("document"))
            roots = value.get("output_roots")
            if (
                type(roots) is not list
                or _root(spec.execution_scope.output_root) not in [_root(root) for root in roots]
                or not _receipts(value.get("output_ownership_receipts"))
            ):
                raise ValueError("GARMENT_REQUESTED_OUTPUT_ROOT_NOT_OWNED")
            canonical_bytes(value)
        except (ValueError, TypeError, KeyError, AttributeError) as error:
            reason = (
                str(error)
                if str(error).startswith("GARMENT_")
                else "GARMENT_EXISTING_OUTPUT_SCOPE_OBSERVATION_INVALID"
            )
            diagnostics.append(
                {
                    "feature": "authoring.execution_scope",
                    "target": spec.garment_id,
                    "reason_code": reason,
                }
            )
            value = None
        return {
            "requested": spec.execution_scope.model_dump(mode="json"),
            "observation": deepcopy(value),
            "observation_sha256": digest(value),
            "preservation_scope": "selective_existing_document",
        }, diagnostics
    binding = None
    try:
        binding = _owned_observation(spec, capabilities.get("authoring.execution_scope"))
    except (ValueError, TypeError, KeyError) as error:
        reason = str(error)
        if not reason.startswith("GARMENT_"):
            reason = "GARMENT_OWNED_PROJECT_OBSERVATION_INVALID"
        diagnostics.append(
            {
                "feature": "authoring.execution_scope",
                "target": spec.garment_id,
                "reason_code": reason,
            }
        )
    if (
        type(preservation) is not dict
        or preservation.get("preservation_scope") != OWNED_PRESERVATION
        or not _receipts(preservation.get("roundtrip_receipts"))
    ):
        diagnostics.append(
            {
                "feature": OWNED_PRESERVE_CAPABILITY,
                "target": spec.garment_id,
                "reason_code": "GARMENT_OWNED_PROJECT_ROUNDTRIP_SOURCE_REQUIRED",
            }
        )
    diagnostics.extend(
        preservation_state_diagnostics(
            preservation.get("states") if type(preservation) is dict else None,
            required=REQUIRED_OWNED_STATES,
        )
    )
    return {
        "requested": spec.execution_scope.model_dump(mode="json"),
        "observation": binding,
        "observation_sha256": digest(binding),
        "preservation_scope": OWNED_PRESERVATION,
    }, diagnostics


def require_runtime_execution_scope(plan, job_context, session):
    if (
        plan.spec.execution_scope.mode != "owned_project"
        and plan.spec.execution_scope.output_root is None
    ):
        return None
    if digest(job_context.capabilities) != plan.capability_sha256:
        raise ValueError("GARMENT_EXECUTION_SCOPE_CAPABILITY_CHANGED")
    expected, diagnostics = compile_execution_scope(plan.spec, job_context.capabilities)
    if diagnostics:
        raise ValueError(diagnostics[0]["reason_code"])
    observed = getattr(job_context, "execution_scope_observation", None)
    prefix = (
        "GENERATED_CANDIDATE"
        if plan.spec.execution_scope.mode == "generated_candidate"
        else "GARMENT_OWNED_PROJECT"
        if plan.spec.execution_scope.mode == "owned_project"
        else "GARMENT_EXISTING_DOCUMENT"
    )
    if not isinstance(observed, ObservedSnapshot) or observed.source is not session:
        raise ValueError(prefix + "_CURRENT_SOURCE_REQUIRED")
    if canonical_bytes(observed.value) != canonical_bytes(expected["observation"]):
        raise ValueError(prefix + "_CURRENT_SCOPE_CHANGED")
    actual = expected["observation"]
    if session.instance.to_dict() != actual["instance"]:
        raise ValueError(prefix + "_SESSION_SCOPE_CHANGED")
    current = {"document_id": session.document_id, "generation": session.document_generation}
    if current != actual["document"]:
        from .native_runtime import NativeSession

        if (
            plan.spec.execution_scope.mode == "generated_candidate"
            and type(session) is NativeSession
        ):
            from .generated_scope import validate_generated_transition

            validate_generated_transition(session, expected["observation_sha256"])
            return expected
        if plan.spec.execution_scope.mode != "owned_project" or type(session) is not NativeSession:
            raise ValueError(prefix + "_SESSION_SCOPE_CHANGED")
        # Only the concrete adapter's signed-grant + verified durable restoration
        # journal may relate a new generation to the original approved lifecycle.
        # The approved capability/source observation is never overwritten.
        from .owned_project_restore import validated_owned_restore_transition

        transition = validated_owned_restore_transition(session, expected["observation_sha256"])
        if (
            transition.get("lifecycle_id") != actual["lifecycle_id"]
            or transition.get("initial_observation_sha256") != expected["observation_sha256"]
            or transition.get("current_document") != current
            or not all(
                transition.get(key)
                for key in ("restore_attempt_id", "readback_sha256", "rebind_sha256")
            )
        ):
            raise ValueError("GARMENT_OWNED_PROJECT_RESTORE_TRANSITION_UNVERIFIED")
    return expected


def validate_owned_preserve_receipt(receipt, binding):
    if binding is None or binding["preservation_scope"] != OWNED_PRESERVATION:
        return
    if (
        receipt.get("preservation_scope") != OWNED_PRESERVATION
        or receipt.get("execution_scope_sha256") != binding["observation_sha256"]
        or not _receipts(receipt.get("capture_receipts"))
        or not _receipts(receipt.get("roundtrip_receipts"))
    ):
        raise ValueError("GARMENT_OWNED_PROJECT_PRESERVATION_READBACK_REQUIRED")
    diagnostics = preservation_state_diagnostics(
        receipt.get("states"), required=REQUIRED_OWNED_STATES
    )
    if diagnostics:
        raise ValueError(diagnostics[0]["reason_code"])
