"""Ordinary read-only material prerequisites; no inferred assignment authority."""

from __future__ import annotations

from .models import Risk
from .shared.codec import canonical_bytes, digest
from .shared.native_material_inventory import CONTRACT, REMAINING


def acquire_inventory(engine, scope, *, pid):
    """Read through the authenticated ordinary dispatcher, without a writer/job."""
    response = engine.workflow(
        "observe_material_inventory", pid=pid, risk=Risk.READ_ONLY, checkpoint=False, timeout=30
    )
    payload = response.get("result")
    if (
        response.get("status") != "ok"
        or response.get("authenticated_response") is not True
        or canonical_bytes(response.get("target_instance")) != canonical_bytes(scope["instance"])
        or type(payload) is not dict
        or payload.get("status") != "ok"
        or payload.get("effect_state") != "none"
        or payload.get("changed") is not False
        or payload.get("postcondition_state") != "passed"
    ):
        raise ValueError("GARMENT_MATERIAL_INVENTORY_OBSERVATION_UNAVAILABLE")
    inventory = payload.get("inventory")
    if type(inventory) is not dict or inventory.get("contract") != CONTRACT:
        raise ValueError("GARMENT_MATERIAL_INVENTORY_CONTRACT_CHANGED")
    source = inventory.get("source", {})
    if any(
        canonical_bytes(source.get(key)) != canonical_bytes(scope[key])
        for key in ("instance", "document_id", "document_epoch", "runtime_key")
    ):
        raise ValueError("GARMENT_MATERIAL_INVENTORY_DOCUMENT_CHANGED")
    fabrics, panels = inventory.get("fabrics"), inventory.get("panels")
    if (
        type(fabrics) is not list
        or type(panels) is not list
        or inventory.get("fabric_count_global") != len(fabrics)
        or any(
            type(row) is not dict or type(row.get("index")) is not int or row["index"] != index
            for index, row in enumerate(fabrics)
        )
        or any(
            type(row) is not dict or type(row.get("index")) is not int or row["index"] != index
            for index, row in enumerate(panels)
        )
        or inventory.get("catalog_sha256")
        != digest([{k: row[k] for k in ("index", "name")} for row in fabrics])
        or inventory.get("projection_sha256") != digest(fabrics)
        or inventory.get("assignments_sha256") != digest(panels)
        or any(
            inventory.get(key) is not False
            for key in (
                "source_material_equivalence_verified",
                "hidden_physics_verified",
                "texture_identity_verified",
                "current_colorway_verified",
                "face_assignment_verified",
                "full_preservation_verified",
            )
        )
    ):
        raise ValueError("GARMENT_MATERIAL_INVENTORY_PROJECTION_INVALID")
    # Only stable native state enters plan/cache fingerprints. The fresh signed
    # acquisition receipt is retained separately and is never a comparison key.
    return {
        "availability": "observed",
        "inventory": inventory,
        "inventory_sha256": digest(inventory),
        "source_receipt": {"request_id": response["request_id"], "sha256": digest(response)},
    }


def material_diagnostics(spec, observation):
    """Report the specific requested meanings the native projection cannot prove."""
    result = []
    for material in spec.materials:
        if not observation or observation.get("availability") != "observed":
            result.append(
                {
                    "feature": "authoring.materials",
                    "target": material.id,
                    "reason_code": (observation or {}).get("reason_code")
                    or "GARMENT_MATERIAL_INVENTORY_UNAVAILABLE",
                }
            )
        for reason in REMAINING:
            result.append(
                {"feature": "authoring.materials", "target": material.id, "reason_code": reason}
            )
        for name in material.required_physics:
            result.append(
                {
                    "feature": "authoring.material.physics." + name,
                    "target": material.id,
                    "reason_code": "MATERIAL_SOURCE_BOUND_NATIVE_PHYSICS_UNOBSERVED",
                }
            )
        for name in material.required_appearance:
            result.append(
                {
                    "feature": "authoring.material.appearance." + name,
                    "target": material.id,
                    "reason_code": "MATERIAL_SOURCE_BOUND_NATIVE_APPEARANCE_UNOBSERVED",
                }
            )
        for texture in material.textures:
            result.append(
                {
                    "feature": "authoring.texture." + texture.semantic,
                    "target": material.id,
                    "reason_code": "MATERIAL_NATIVE_TEXTURE_SLOT_IDENTITY_UNOBSERVED",
                }
            )
    return result


def require_inventory_unchanged(engine, scope, expected, *, pid):
    if not expected or expected.get("availability") != "observed":
        return
    current = acquire_inventory(engine, scope, pid=pid)
    if current["inventory_sha256"] != expected["inventory_sha256"]:
        raise ValueError("GARMENT_NATIVE_MATERIAL_STATE_CHANGED_REPREPARE_REQUIRED")
