"""Explicit workflow result adapters, usable in MD's dependency-free Python.

Only registered workflows own a status field. Arbitrary dictionaries returned by
native getters are payloads, never result envelopes.
"""

AUTHORING_RESULTS = frozenset(
    {
        "import_obj_trim",
        "arrangement_context",
        "arrange_pattern",
        "list_graphic_styles",
        "place_graphic",
        "morph_patterns",
        "delete_patterns",
        "pattern_bounds_3d",
        "new_project",
        "open_project",
        "commit_pattern_draft",
        "create_semantic_pattern",
        "semantic_sew",
        "set_semantic_grainline",
        "arrange_semantic_pattern",
        "calibration_rectangle_2d_v1",
        "calibration_asymmetric_2d_v1",
    }
)
REGISTERED_WORKFLOWS = AUTHORING_RESULTS | {
    "api_batch",
    "simulate_for",
    "authoring_context",
    "observe_export_options_readonly_v1",
    "observe_calibration_targets_v1",
}
OBSERVATION_RESULTS = frozenset(
    {"observe_pattern_binding", "observe_semantic_arrangement", "observe_material_inventory"}
)
REGISTERED_WORKFLOWS |= OBSERVATION_RESULTS
_STATUS = {
    "ok",
    "error",
    "unknown_outcome",
    "precondition_failed",
    "unavailable_dependency",
    "input_required",
    "cancel_requested",
}
_EFFECT = {"none", "partial", "applied", "unknown"}
_POST = {"passed", "failed", "not_checked", "not_applicable", "unavailable"}


def normalize_workflow_result(workflow, payload, *, native_started):
    out = {
        "status": "ok",
        "reason_code": None,
        "error": None,
        "native_started": bool(native_started),
        "effect_state": "none",
        "postcondition_state": "not_checked",
        "success_scope": "call_returned",
        "changed": False,
        "result": payload,
    }
    if workflow not in REGISTERED_WORKFLOWS:
        # A returned call does not establish mutation effects or garment quality.
        out["effect_state"] = "unknown" if native_started else "none"
        return out
    if not isinstance(payload, dict):
        out.update(
            status="unknown_outcome",
            effect_state="unknown",
            reason_code="WORKFLOW_RESULT_INVALID",
            error="Expected workflow result object",
        )
        return out
    if workflow == "observe_calibration_targets_v1":
        from .codec import digest

        targets = payload.get("targets")
        valid = (
            payload.get("status") == "ok"
            and payload.get("changed") is False
            and payload.get("effect_state") == "none"
            and payload.get("postcondition_state") == "passed"
            and payload.get("contract") == "raw_calibration_reference_targets_v1"
            and type(payload.get("document_scope")) is dict
            and type(targets) is dict
            and set(targets) == {"garment", "avatar"}
            and all(type(rows) is list and len(rows) == 1 for rows in targets.values())
            and payload.get("targets_sha256") == digest(targets)
        )
        out.update(
            status="ok" if valid else "precondition_failed",
            effect_state="none",
            changed=False,
            postcondition_state="passed" if valid else "unavailable",
            success_scope="raw_reference_target_catalogue" if valid else "not_executed",
            reason_code=None if valid else "CALIBRATION_REFERENCE_TARGETS_UNCONFIRMED",
        )
    elif workflow == "observe_export_options_readonly_v1":
        valid = (
            payload.get("status") == "ok"
            and payload.get("changed") is False
            and payload.get("effect_state") == "none"
            and payload.get("postcondition_state") == "passed"
            and payload.get("contract") == "raw_export_option_observation_v1"
            and type(payload.get("document_scope")) is dict
            and type(payload.get("observed_option_types")) is dict
            and type(payload.get("descriptor_fields")) is list
        )
        out.update(
            status="ok" if valid else "precondition_failed",
            effect_state="none",
            changed=False,
            postcondition_state="passed" if valid else "unavailable",
            success_scope="raw_export_option_fields_readback" if valid else "not_executed",
            reason_code=None if valid else "EXPORT_OPTION_OBSERVATION_UNCONFIRMED",
        )
    elif workflow == "authoring_context":
        # Native readback, not an arbitrary dictionary's claimed status. Missing
        # scene fields (including a budget interrupted read) cannot admit a writer.
        scene = payload.get("scene")
        valid = (
            payload.get("mutation_ownership_contract") == "authoring_v1"
            and type(payload.get("document_id")) is str
            and bool(payload["document_id"])
            and type(payload.get("document_epoch")) is int
            and payload["document_epoch"] >= 0
            and type(payload.get("instance")) is dict
            and bool(payload["instance"])
            and type(payload.get("plugin_generation")) is str
            and bool(payload["plugin_generation"])
            and type(scene) is dict
            and type(scene.get("version")) is str
            and bool(scene["version"])
            and all(
                type(scene.get(key)) is int and scene[key] >= 0
                for key in ("pattern_count", "fabric_count")
            )
            and all(type(scene.get(key)) is str for key in ("project_name", "project_path"))
        )
        out.update(
            status="ok" if valid else "precondition_failed",
            effect_state="none",
            changed=False,
            postcondition_state="passed" if valid else "unavailable",
            success_scope="document_instance_epoch_readback" if valid else "not_executed",
            reason_code=None if valid else "AUTHORING_CONTEXT_READBACK_UNCONFIRMED",
        )
    elif workflow in {"observe_semantic_arrangement", "observe_material_inventory"}:
        for key in ("status", "reason_code", "error", "native_started"):
            if key in payload:
                out[key] = payload[key]
        material = workflow == "observe_material_inventory"
        value = payload.get("inventory" if material else "observation")
        contract = (
            "native_material_inventory_v1" if material else "semantic_arrangement_metadata_v1"
        )
        scope = (
            "material_inventory_projection_readback"
            if material
            else "avatar_landmark_arrangement_metadata_readback"
        )
        valid = (
            payload.get("status") == "ok"
            and payload.get("effect_state") == "none"
            and payload.get("changed") is False
            and payload.get("postcondition_state") == "passed"
            and payload.get("success_scope") == scope
            and type(value) is dict
            and value.get("contract") == contract
            and type(value.get("source")) is dict
            and bool(value["source"])
        )
        out.update(
            effect_state="none",
            changed=False,
            postcondition_state="passed" if valid else "unavailable",
            success_scope=scope,
        )
        if out["status"] == "ok" and not valid:
            out.update(
                status="unknown_outcome", reason_code="NATIVE_OBSERVATION_READBACK_UNCONFIRMED"
            )
    elif workflow in OBSERVATION_RESULTS:
        # This workflow only reads native getters. A returned dictionary is a
        # consumable binding only after its own explicit postcondition receipt.
        for key in ("status", "reason_code", "error", "native_started"):
            if key in payload:
                out[key] = payload[key]
        out.update(
            effect_state="none",
            changed=False,
            postcondition_state=payload.get("postcondition_state", "not_checked"),
            success_scope="semantic_edge_readback",
        )
        binding = payload.get("binding")
        if out["status"] == "ok" and (
            payload.get("status") != "ok"
            or payload.get("effect_state") != "none"
            or out["postcondition_state"] != "passed"
            or type(binding) is not dict
            or type(binding.get("schema_version")) is not int
            or binding["schema_version"] != 1
            or type(binding.get("paths")) is not dict
            or not binding["paths"]
        ):
            out.update(
                status="unknown_outcome",
                postcondition_state="unavailable",
                reason_code="PATTERN_BINDING_READBACK_UNCONFIRMED",
            )
    elif workflow in AUTHORING_RESULTS:
        for key in (
            "status",
            "reason_code",
            "error",
            "native_started",
            "effect_state",
            "postcondition_state",
            "success_scope",
            "changed",
        ):
            if key in payload:
                out[key] = payload[key]
        if out["status"] == "failed":
            out["status"] = "error"
        if out["status"] == "interrupted":
            out["status"] = "unknown_outcome" if out["effect_state"] == "unknown" else "error"
        if (
            workflow in {"calibration_rectangle_2d_v1", "calibration_asymmetric_2d_v1"}
            and out["status"] == "ok"
        ):
            import math

            from .calibration_cases import PATTERN_CASES, pattern_case
            from .codec import digest

            probe = next(key for key, value in PATTERN_CASES.items() if value[0] == workflow)
            specification = pattern_case(probe)
            lengths = payload.get("raw_segment_lengths")
            valid = (
                payload.get("native_started") is True
                and payload.get("effect_state") == "applied"
                and payload.get("changed") is True
                and payload.get("postcondition_state") == "passed"
                and payload.get("success_scope") == specification["success_scope"]
                and payload.get("probe_id") == probe
                and payload.get("requested_points_native")
                == [list(point) for point in specification["points"]]
                and payload.get("physical_unit_qualified") is False
                and payload.get("coordinate_unit") == "native_unqualified"
                and type(payload.get("pattern_index")) is int
                and payload["pattern_index"] == 0
                and type(payload.get("raw_pattern_input")) is str
                and bool(payload["raw_pattern_input"])
                and payload.get("raw_pattern_input_sha256") == digest(payload["raw_pattern_input"])
                and type(lengths) is list
                and len(lengths) == len(specification["points"])
                and all(
                    type(value) in (int, float) and math.isfinite(value) and value > 0
                    for value in lengths
                )
            )
            if not valid:
                out.update(
                    status="unknown_outcome",
                    effect_state="unknown",
                    postcondition_state="unavailable",
                    reason_code="CALIBRATION_READBACK_UNCONFIRMED",
                )
        if out["status"] == "ok" and payload.get("evidence") in {
            "outline_point_readback",
            "catalog_readback",
            "trim_style_catalog_creation",
        }:
            out["postcondition_state"] = "passed"
        if (
            workflow == "create_semantic_pattern"
            and out["status"] == "ok"
            and (
                payload.get("status") != "ok"
                or payload.get("effect_state") != "applied"
                or payload.get("native_started") is not True
                or payload.get("postcondition_state") != "passed"
                or type(payload.get("pattern_index")) is not int
                or payload["pattern_index"] < 0
                or type(payload.get("binding")) is not dict
                or not payload["binding"].get("paths")
            )
        ):
            out.update(
                status="unknown_outcome",
                effect_state="unknown",
                postcondition_state="unavailable",
                reason_code="PATTERN_CREATION_READBACK_UNCONFIRMED",
            )
        if workflow == "set_semantic_grainline" and out["status"] == "ok":
            grain = payload.get("grainline")
            if (
                payload.get("native_started") is not True
                or payload.get("effect_state") != "applied"
                or payload.get("changed") is not True
                or payload.get("postcondition_state") != "passed"
                or payload.get("success_scope") != "semantic_grainline_readback"
                or type(grain) is not dict
                or type(grain.get("angle_basis")) is not dict
                or not grain["angle_basis"].get("evidence_id")
                or type(payload.get("binding")) is not dict
                or not payload["binding"].get("paths")
            ):
                out.update(
                    status="unknown_outcome",
                    effect_state="unknown",
                    postcondition_state="unavailable",
                    reason_code="GRAINLINE_READBACK_UNCONFIRMED",
                )
        if (
            workflow == "arrange_semantic_pattern"
            and out["status"] == "ok"
            and (
                payload.get("native_started") is not True
                or payload.get("effect_state") != "applied"
                or payload.get("changed") is not True
                or payload.get("postcondition_state") != "passed"
                or payload.get("success_scope") != "arrangement_metadata_readback"
                or payload.get("metadata_postcondition") != "passed"
                or payload.get("placement_verified") is not False
                or payload.get("realized_3d_state") != "unverified"
                or payload.get("full_placement_postcondition") != "unavailable"
                or type(payload.get("arrangement_after")) is not dict
                or type(payload.get("binding")) is not dict
                or not payload["binding"].get("paths")
            )
        ):
            out.update(
                status="unknown_outcome",
                effect_state="unknown",
                postcondition_state="unavailable",
                reason_code="ARRANGEMENT_METADATA_READBACK_UNCONFIRMED",
            )
        if workflow == "semantic_sew" and out["status"] == "ok":
            reused = payload.get("reused")
            if (
                payload.get("status") != "ok"
                or type(reused) is not bool
                or payload.get("postcondition_state") != "passed"
                or payload.get("effect_state") != ("none" if reused else "applied")
                or payload.get("changed") is not (not reused)
                or type(payload.get("seam_id")) is not str
                or not payload["seam_id"]
                or payload.get("native_started") is not True
            ):
                out.update(
                    status="unknown_outcome",
                    effect_state="unknown",
                    postcondition_state="unavailable",
                    reason_code="SEMANTIC_SEAM_READBACK_UNCONFIRMED",
                )
    elif workflow == "api_batch":
        entered = payload.get("native_started") is True
        failed = payload.get("failed_at") is not None or payload.get("status") == "failed"
        phase = "partial" if payload.get("status") == "partial" else "completed_calls"
        out.update(
            native_started=entered,
            changed=entered,
            effect_state=payload.get("effect_state", "unknown" if entered else "none"),
            postcondition_state=payload.get("postcondition_state", "not_checked"),
            success_scope="native_calls_returned",
            phase=phase,
        )
        if payload.get("status") == "unknown_outcome":
            out.update(status="unknown_outcome", reason_code="BATCH_CALL_UNCONFIRMED")
        elif failed and phase != "partial":
            out.update(
                status="error",
                reason_code="BATCH_CALL_FAILED",
                error="One or more batch calls failed; applied prefix is preserved",
            )
        elif payload.get("status") not in {"ok", "partial"}:
            out.update(status="unknown_outcome", reason_code="BATCH_RESULT_INVALID")
    else:
        done, requested = payload.get("steps_done"), payload.get("requested_steps")
        valid = type(done) is int and done >= 0
        if requested is not None:
            valid = valid and type(requested) is int and requested > 0 and done <= requested
        out.update(
            changed=True, effect_state="unknown", success_scope="native_solver_steps_returned"
        )
        if not valid or type(payload.get("ok")) is not bool:
            out.update(status="unknown_outcome", reason_code="SIMULATION_PROGRESS_INVALID")
        elif payload["ok"] is False:
            out.update(
                status="error",
                effect_state="partial" if done else "unknown",
                reason_code="SIMULATION_NATIVE_FAILED",
            )
        elif done == 0:
            out.update(status="error", reason_code="SIMULATION_NO_PROGRESS")
        else:
            out.update(
                effect_state="applied",
                postcondition_state="passed",
                phase="completed_steps" if done == requested else "partial_progress",
            )
    # A helper's local preflight may have made no calls even though dispatcher
    # admission already read native state. Preserve that entry without promoting
    # those reads into a mutation effect or a successful helper postcondition.
    out["native_started"] = bool(native_started) or out.get("native_started") is True
    if (
        out["status"] not in _STATUS
        or out["effect_state"] not in _EFFECT
        or out["postcondition_state"] not in _POST
    ):
        out.update(
            status="unknown_outcome",
            effect_state="unknown",
            postcondition_state="unavailable",
            reason_code="WORKFLOW_RESULT_INVALID",
        )
    return out


def project_workflow_result(workflow, envelope):
    """Conservatively project old dispatchers too, without erasing transport failures."""
    if workflow not in REGISTERED_WORKFLOWS or "result" not in envelope:
        return envelope
    if (
        envelope.get("status") == "precondition_failed"
        and envelope.get("effect_state") == "none"
        and envelope.get("result") is None
    ):
        return envelope
    normalized = normalize_workflow_result(
        workflow, envelope["result"], native_started=envelope.get("native_started", False)
    )
    projected = dict(envelope)
    if envelope.get("status") == "ok":
        projected.update(normalized)
    elif normalized["status"] != "ok":
        projected["workflow_result"] = normalized
        if normalized["status"] == "unknown_outcome":
            projected.update(status="unknown_outcome", effect_state="unknown")
    return projected


def aggregate_stage_result(receipts, *, cancelled):
    """Aggregate verified stages; a call-return or partial slice is not a finished stage."""
    status, effect = "ok", "none"
    for receipt in receipts:
        current = receipt.get("status")
        observed = receipt.get("effect_state", "unknown")
        if observed == "unknown" or current == "unknown_outcome":
            status, effect = "unknown_outcome", "unknown"
            break
        if observed in {"applied", "partial"}:
            effect = "partial"
        if (
            current != "ok"
            or receipt.get("postcondition_state") != "passed"
            or receipt.get("phase") in {"partial", "partial_progress"}
        ):
            status = "error"
    if not receipts:
        status = "precondition_failed"
    if status == "ok" and effect == "partial":
        effect = "applied"
    return {
        "status": "ok" if cancelled and status != "unknown_outcome" else status,
        "job_state": "cancelled"
        if cancelled and status != "unknown_outcome"
        else "completed"
        if status == "ok"
        else status,
        "effect_state": effect,
        "result": receipts,
    }
