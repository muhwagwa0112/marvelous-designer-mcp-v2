"""Identity of acquired artifact geometry, independent of live mesh continuity.

These projections are provenance, not native authority or a new mesh epoch. Their
caller must authenticate the acquisition first. No v1 evidence or caller flag is
upgraded to an atomic capture, physical correspondence or repair authorization.
"""

import re
from copy import deepcopy
from uuid import UUID, uuid4

from .shared.codec import digest

DOCUMENT_CONTRACT = "document_instance_v1"
CORRESPONDENCE_CONTRACT = "correspondence_generation_v1"
SAMPLE_CONTRACT = "garment_artifact_sample_v2"


def document_identity(session):
    instance = (
        session.instance.to_dict() if hasattr(session.instance, "to_dict") else session.instance
    )
    value = {
        "contract": DOCUMENT_CONTRACT,
        "physical_instance": deepcopy(instance),
        "document_id": session.document_id,
        "managed_document_generation": session.document_generation,
        "lifetime_scope": "managed_document_binding",
        "document_binding_observed": getattr(session, "document_bound", False) is True,
        "native_document_lifetime_verified": False,
        "limitation": "same-path native reopen and unobserved manual reset are not detected",
    }
    value["id"] = digest(value)
    return value


def correspondence_identity(session, *, topology_epoch=None):
    generation = (
        getattr(session, "topology_epoch", None) if topology_epoch is None else topology_epoch
    )
    available = type(generation) is int and generation >= 0
    return {
        "contract": CORRESPONDENCE_CONTRACT,
        "document_instance_id": document_identity(session)["id"],
        "generation": generation if available else None,
        "availability": "observed_managed_counter" if available else "unavailable",
        "scope": "managed_correspondence_invalidation",
        "complete_remesh_detection": False,
        "physical_mesh_epoch_verified": False,
    }


def _sha(value):
    return type(value) is str and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def new_artifact_sample(
    *,
    document_instance,
    correspondence_generation,
    export_request,
    operation_sha256,
    artifact,
    profile_sha256,
    target_binding,
):
    """Birth one sample only after the actual signed export/file is authenticated.

    A fresh UUID belongs to this acquisition even when another export produces
    identical bytes. One file may later be partitioned into roles using this same
    sample; two acquisitions must never become one capture by matching hashes.
    """
    if (
        document_instance.get("contract") != DOCUMENT_CONTRACT
        or correspondence_generation.get("contract") != CORRESPONDENCE_CONTRACT
        or correspondence_generation.get("document_instance_id") != document_instance.get("id")
        or any(
            not _sha(value)
            for value in (
                document_instance.get("id"),
                operation_sha256,
                artifact.get("sha256"),
                profile_sha256,
                export_request.get("command_sha256"),
                export_request.get("receipt_hash"),
            )
        )
        or not export_request.get("request_id")
        or type(target_binding) is not dict
    ):
        raise ValueError("ARTIFACT_SAMPLE_ACQUISITION_PROVENANCE_REQUIRED")
    value = {
        "contract": SAMPLE_CONTRACT,
        "schema_version": 2,
        "acquisition_id": str(uuid4()),
        "document_instance": deepcopy(document_instance),
        "correspondence_generation": deepcopy(correspondence_generation),
        "export_request": {
            "request_id": export_request["request_id"],
            "command_sha256": export_request["command_sha256"],
            "receipt_sha256": export_request["receipt_hash"],
        },
        "approved_operation_sha256": operation_sha256,
        "artifact": deepcopy(artifact),
        "export_profile_sha256": profile_sha256,
        "target_binding": deepcopy(target_binding),
        "claim_scope": "serialized_artifact_geometry",
        "capture_consistency": "unqualified",
        "native_atomic_capture_verified": False,
        "native_revision": None,
        "live_repair_authority": False,
        "reason_code": "NATIVE_ATOMIC_CAPTURE_SOURCE_UNQUALIFIED",
    }
    value["sample_id"] = digest(value)
    return value


def validate_artifact_sample(value):
    """Validate only the v2 projection; this is not an authenticity admission."""
    if (
        type(value) is not dict
        or value.get("contract") != SAMPLE_CONTRACT
        or value.get("schema_version") != 2
        or not _sha(value.get("sample_id"))
    ):
        raise ValueError("ARTIFACT_SAMPLE_V2_REQUIRED")
    try:
        UUID(value["acquisition_id"])
    except (ValueError, TypeError, KeyError, AttributeError) as error:
        raise ValueError("ARTIFACT_SAMPLE_ACQUISITION_ID_INVALID") from error
    if (
        value.get("sample_id")
        != digest({key: child for key, child in value.items() if key != "sample_id"})
        or value.get("claim_scope") != "serialized_artifact_geometry"
        or value.get("capture_consistency") != "unqualified"
        or value.get("native_atomic_capture_verified") is not False
        or value.get("native_revision") is not None
        or value.get("live_repair_authority") is not False
    ):
        raise ValueError("ARTIFACT_SAMPLE_CLAIM_INVALID")
    return value


def same_artifact_sample(first, second):
    """True only for the exact same acquisition; not proof of atomic native state."""
    first, second = validate_artifact_sample(first), validate_artifact_sample(second)
    return first["sample_id"] == second["sample_id"] and first == second


def require_same_artifact_sample(first, second):
    if not same_artifact_sample(first, second):
        raise ValueError("SEPARATE_EXPORTS_ARE_NOT_ONE_ARTIFACT_SAMPLE")
