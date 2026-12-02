"""Authenticated ordinary landmark metadata prerequisites, without 3D claims."""

from .models import Risk
from .shared.codec import canonical_bytes, digest
from .shared.native_semantic_arrangement import CONTRACT, project_placement


def acquire_arrangement(engine, scope, contract, *, plugin_generation, pid):
    response = engine.workflow(
        "observe_semantic_arrangement", pid=pid, risk=Risk.READ_ONLY, checkpoint=False, timeout=30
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
        or payload.get("success_scope") != "avatar_landmark_arrangement_metadata_readback"
    ):
        raise ValueError("GARMENT_LANDMARK_OBSERVATION_UNAVAILABLE")
    observation = payload.get("observation")
    source = {key: scope[key] for key in ("instance", "document_id", "document_epoch")}
    source["plugin_generation"] = plugin_generation
    if (
        type(observation) is not dict
        or observation.get("contract") != CONTRACT
        or canonical_bytes(observation.get("source")) != canonical_bytes(source)
        or contract.get("scope_sha256") != digest(source)
        or contract.get("evidence_id") != observation.get("evidence_id")
        or observation.get("avatar_ref") != contract.get("avatar_ref")
        or observation.get("placement_verified") is not False
        or observation.get("realized_3d_state") != "unverified"
        or type(observation.get("landmarks_mm")) is not dict
        or type(observation.get("landmark_frames")) is not dict
        or sorted(observation["landmarks_mm"]) != contract.get("landmarks")
    ):
        raise ValueError("GARMENT_LANDMARK_OBSERVATION_SCOPE_CHANGED")
    for name, row in observation["landmark_frames"].items():
        if observation["landmarks_mm"].get(name) != row.get("position_mm"):
            raise ValueError("GARMENT_LANDMARK_POSITION_READBACK_INVALID")
        project_placement(
            {
                "avatar_ref": observation["avatar_ref"],
                "avatar_landmark": name,
                "offset_mm": [0, 0, 0],
                "rotation_degrees": [0, 0, 0],
                "layer": 0,
            },
            observation,
        )
    return {
        "availability": "observed",
        "observation": observation,
        "observation_sha256": digest(observation),
        "source_receipt": {"request_id": response["request_id"], "sha256": digest(response)},
    }


def arrangement_diagnostics(spec, observation):
    diagnostics = []
    for row in spec.arrangement:
        if not observation or observation.get("availability") != "observed":
            reason = (observation or {}).get(
                "reason_code"
            ) or "GARMENT_AVATAR_LANDMARK_FRAME_ADAPTER_UNAVAILABLE"
        else:
            try:
                project_placement(
                    {
                        "avatar_ref": spec.avatar_ref,
                        "avatar_landmark": row.avatar_landmark,
                        "offset_mm": list(row.offset_mm),
                        "rotation_degrees": list(row.rotation_degrees),
                        "layer": row.layer,
                    },
                    observation["observation"],
                )
                reason = None
            except (ValueError, TypeError) as error:
                reason = str(error)
        if reason:
            diagnostics.append(
                {"feature": "authoring.arrange", "target": row.panel_id, "reason_code": reason}
            )
        diagnostics.append(
            {
                "feature": "authoring.arrange",
                "target": row.panel_id,
                "reason_code": "GARMENT_REALIZED_3D_PLACEMENT_READBACK_UNAVAILABLE",
            }
        )
        if row.strengthen:
            diagnostics.append(
                {
                    "feature": "authoring.arrange",
                    "target": row.panel_id,
                    "reason_code": "GARMENT_STRENGTHEN_STATE_READBACK_UNAVAILABLE",
                }
            )
    return diagnostics
