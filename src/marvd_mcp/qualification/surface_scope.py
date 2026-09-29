"""F06 surface denominator and conservative, typed observation evaluation.

Pure functions here do not grant native authority. Observation checks are separate
from receipt authenticity/candidate qualification performed by the evidence layer.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Mapping
from copy import deepcopy

DOMAIN_ROUTES = {
    "inspection": ("md_scene_inspect", "md_mesh_counts_inspect"),
    "planning": ("md_recipe_compile", "md_plan_apply"),
    "pattern": ("md_pattern", "md_domain_run:recipe"),
    "sewing": ("md_sewing",),
    "fabric": ("md_fabric",),
    "arrangement": ("md_avatar", "md_api_invoke:SetArrangement"),
    "simulation": ("md_domain_run:simulation",),
    "animation": ("md_domain_run:animation",),
    "export": ("md_domain_run:export",),
    "trim": ("md_trim", "md_domain_run:advanced"),
    "graphic": ("md_api_invoke:ImportAsGraphicW", "md_domain_run:advanced"),
    "stitch": ("md_sewing", "md_domain_run:advanced"),
    "retopology": ("md_retopology", "md_domain_run:advanced"),
    "image_pattern": ("md_pattern_from_image",),
    "recovery": ("md_recovery_inspect", "md_plan_restore"),
    "installation": ("marvd-mcp-install-v3",),
    "external_integrations": ("md_connect_ai", "md_goz"),
}

# Fixed adapters, not executable commands supplied by an evidence manifest.
SCENARIOS = (
    {"id": "outline", "domains": ["pattern", "planning"], "script": "live_outline_recipe_v3.py"},
    {"id": "sewing", "domains": ["sewing", "pattern"], "script": "live_sewing_probe_v3.py"},
    {
        "id": "garment",
        "domains": ["inspection", "sewing"],
        "script": "live_garment_schema_v3.py",
        "fixture": "garment",
    },
    {
        "id": "arrangement",
        "domains": ["arrangement"],
        "script": "live_arrangement_v3.py",
        "fixture": "arrangement",
    },
    {
        "id": "recording",
        "domains": ["animation", "simulation"],
        "script": "live_recording_lifecycle_v3.py",
        "fixture": "garment",
    },
    {
        "id": "project",
        "domains": ["export", "recovery"],
        "script": "live_project_bundle_v3.py",
        "fixture": "garment",
    },
    {"id": "advanced_panel", "domains": ["animation"], "script": "live_advanced_profile_v3.py"},
    {"id": "fabric", "domains": ["fabric"], "domain": "qualification"},
    {"id": "simulation", "domains": ["simulation"], "domain": "simulation"},
    {"id": "animation", "domains": ["animation"], "domain": "animation"},
    *(
        {"id": name, "domains": [name], "domain": "advanced"}
        for name in ("trim", "graphic", "stitch", "retopology")
    ),
    *(
        {"id": "export_" + fmt, "domains": ["export"], "domain": "export"}
        for fmt in ("obj", "fbx", "usd")
    ),
    {"id": "image_pattern", "domains": ["image_pattern"], "tool": "md_pattern_from_image"},
)

SURFACE_CASE_STAGES = {
    "FC-049": {"garment": {"panels", "seams", "avatar_count"}},
    "FC-050": {
        "simulation": {
            "simulation_states",
            "completed_steps",
            "relations_before",
            "relations_after",
        },
        "recording": {"samples", "record_states"},
    },
    "FC-051": {name: {name} for name in ("trim", "graphic", "stitch", "retopology")},
    "FC-052": {**{fmt: {fmt} for fmt in ("obj", "fbx", "usd")}, "cache": {"cache_frames"}},
}
CASE_DOMAINS = {
    "FC-049": {"pattern", "sewing", "fabric", "arrangement"},
    "FC-050": {"simulation", "animation"},
    "FC-051": {"trim", "graphic", "stitch", "retopology"},
    "FC-052": {"export"},
}


def qualify_surface_proof(proof, *, context, stage_bindings, read_evidence):
    """Authenticate unchanged v4 wire, then derive FC observations from signed data.

    context is the existing NativeValidationContext from the original host. The
    stage_bindings are a separately pinned original-command mapping, never read from
    proof: case -> stage -> [{command_sha256, capability_id, config_sha256,
    job_id, projections:[{target, source, path, artifact_path?}]}]. A projection's
    target is a top-level semantic field; source is result or a receipt-hashed JSON
    artifact. Its path is a list of object keys/list indices. No supplied actual or
    passed value is accepted. read_evidence resolves an export-root relative path;
    the bytes' hash/size and every signed artifact are checked here.
    """
    from ..shared.codec import NativeCodec
    from ..shared.command_v4 import parse_command, parse_strict_json, validate_receipt_v4

    def require(condition, reason):
        if not condition:
            raise ValueError(reason)

    def reference(ref):
        require(
            isinstance(ref, dict) and type(ref.get("size")) is int, "SURFACE_EVIDENCE_REF_INVALID"
        )
        raw = read_evidence(ref["path"])
        require(
            len(raw) == ref["size"] and hashlib.sha256(raw).hexdigest() == ref.get("sha256"),
            "SURFACE_EVIDENCE_HASH_SIZE_MISMATCH",
        )
        return raw

    if not isinstance(proof, dict) or not context.secret:
        raise ValueError("SURFACE_ORIGINAL_HOST_CONTEXT_REQUIRED")
    for key in (
        "run_id",
        "candidate_id",
        "source_commit",
        "runtime_fingerprint",
        "source_content_manifest_sha256",
        "execution_inputs_sha256",
    ):
        expected = getattr(context, key)
        require(
            type(expected) is str and bool(expected) and proof.get(key) == expected,
            "SURFACE_BINDING_MISMATCH:" + key,
        )
    for key in ("source_content_manifest_sha256", "execution_inputs_sha256"):
        require(
            re.fullmatch(r"[0-9a-f]{64}", getattr(context, key)) is not None,
            "SURFACE_SOURCE_HASH_INVALID",
        )
    require(
        re.fullmatch(r"[0-9a-f]{40,64}", context.source_commit) is not None,
        "SURFACE_SOURCE_COMMIT_INVALID",
    )
    require(proof.get("execution_origin") == "live", "SURFACE_PROOF_NOT_LIVE_ORIGIN")
    require(type(proof.get("cases")) is list, "SURFACE_CASES_REQUIRED")
    rows = {row["case_id"]: row for row in proof["cases"]}
    require(
        len(rows) == len(proof["cases"]) and set(rows) <= set(SURFACE_CASE_STAGES),
        "SURFACE_CASE_UNKNOWN_OR_DUPLICATE",
    )
    results = {}
    for case, required_stages in SURFACE_CASE_STAGES.items():
        base = {
            "status": "UNQUALIFIED",
            "authenticity_verified": False,
            "observations_passed": False,
            "evidence": [],
            "capabilities": [],
        }
        try:
            row = rows.get(case)
            require(row is not None, "SURFACE_CASE_PROOF_MISSING")
            require(set(row["stages"]) == set(required_stages), "SURFACE_STAGE_CLOSURE_MISSING")
            require(
                set(stage_bindings.get(case, {})) == set(required_stages),
                "SURFACE_TRUSTED_STAGES_MISSING",
            )
            actual, commands_seen, capabilities, evidence, request_ids = {}, set(), set(), [], []
            expected_all = context.command_sha256_by_case.get(case)
            require(
                isinstance(expected_all, (tuple, list)) and bool(expected_all),
                "SURFACE_TRUSTED_COMMANDS_MISSING",
            )
            for stage, fields in required_stages.items():
                record = row["stages"][stage]
                pins = stage_bindings[case][stage]
                require(type(pins) is list and bool(pins), "SURFACE_STAGE_COMMANDS_MISSING")
                pin_by_hash = {p["command_sha256"]: p for p in pins}
                require(len(pin_by_hash) == len(pins), "SURFACE_DUPLICATE_COMMAND_PIN")
                pairs = record["commands"]
                require(
                    type(pairs) is list and len(pairs) == len(pins),
                    "SURFACE_COMMAND_CLOSURE_MISSING",
                )
                stage_seen, projected, stage_request_ids, stage_artifact_hashes = (
                    set(),
                    set(),
                    set(),
                    set(),
                )
                artifacts = record.get("artifacts", [])
                artifact_index = {a["original_path"]: a for a in artifacts}
                require(len(artifact_index) == len(artifacts), "SURFACE_DUPLICATE_ARTIFACT")
                for pair in pairs:
                    command = parse_command(
                        parse_strict_json(reference(pair["command"])),
                        context.secret,
                        instance=context.instance,
                        authority_root=context.authority_root,
                        authorize_entry=False,
                    )
                    digest = command.command_sha256
                    require(
                        digest in pin_by_hash and digest not in stage_seen,
                        "SURFACE_EXACT_COMMAND_MISMATCH",
                    )
                    pin = pin_by_hash[digest]
                    operation = command.request_view["operation"]
                    require(
                        operation["capability_id"] == pin["capability_id"]
                        and command.request_view["config_sha256"] == pin["config_sha256"]
                        and command.fence.job_id == pin["job_id"],
                        "SURFACE_COMMAND_SCOPE_MISMATCH",
                    )
                    receipt = validate_receipt_v4(
                        parse_strict_json(reference(pair["receipt"])),
                        command,
                        secret=context.secret,
                        physical_instance_key=context.instance.key,
                        plugin_nonce=context.instance.plugin_session_nonce,
                    )
                    outcome = receipt["operation_result"]
                    require(
                        receipt["native_entry_state"] == "returned"
                        and outcome["native_started"] is True
                        and outcome["evidence_origin"] == "md_native"
                        and outcome["api_outcome"] == "success"
                        and outcome["postcondition_state"] != "failed"
                        and outcome["effect_state"] not in {"unknown", "partial"},
                        "SURFACE_NATIVE_OUTCOME_UNQUALIFIED",
                    )
                    signed_artifacts = {}
                    for artifact in receipt["artifacts"]:
                        ref = artifact_index.get(artifact["path"])
                        require(
                            ref is not None and ref["sha256"] == artifact["sha256"],
                            "SURFACE_SIGNED_ARTIFACT_MISSING",
                        )
                        signed_artifacts[artifact["path"]] = reference(ref)
                        stage_artifact_hashes.add(artifact["sha256"])
                        evidence.append(
                            {**ref, "case_id": case, "stage": stage, "role": "native_artifact"}
                        )
                    decoded = NativeCodec().decode(outcome["result"])
                    for projection in pin["projections"]:
                        target = projection["target"]
                        require(
                            target in fields and target not in actual,
                            "SURFACE_PROJECTION_TARGET_INVALID",
                        )
                        if projection["source"] == "result":
                            value = decoded
                        elif projection["source"] == "native_primitive":
                            required_capability = {
                                "graphic": "api.utility_api.AddGraphicStyleToPattern",
                                "stitch": "api.pattern_api.AddSegmentTopstitch",
                                "trim": "api.import_api.ImportTrim",
                            }
                            post = decoded.get("postcondition", {})
                            require(
                                target in required_capability
                                and operation["capability_id"] == required_capability[target]
                                and post.get("domain") == target,
                                "SURFACE_PRIMITIVE_COMMAND_MISMATCH",
                            )
                            value = {
                                **post,
                                "kind": "native_primitive",
                                "native_request_id": command.request_id,
                            }
                        elif projection["source"] == "artifact":
                            require(
                                projection["artifact_path"] in signed_artifacts,
                                "SURFACE_UNSIGNED_OBSERVATION",
                            )
                            value = parse_strict_json(signed_artifacts[projection["artifact_path"]])
                        elif projection["source"] == "host_consumer":
                            # Consumer observations are host evidence, not MD-signed
                            # claims. The current-run collector pins both original
                            # consumer files to the native-signed exported artifact.
                            name = projection["artifact_path"]
                            require(
                                name in signed_artifacts, "SURFACE_CONSUMER_NATIVE_ARTIFACT_MISSING"
                            )
                            report = parse_strict_json(reference(projection["consumer"]))
                            response_bytes = reference(projection["response"])
                            response = parse_strict_json(response_bytes)
                            asset_hash = hashlib.sha256(signed_artifacts[name]).hexdigest()
                            require(
                                report.get("artifact_sha256") == asset_hash
                                and response.get("source_sha256") == asset_hash
                                and report.get("response_sha256")
                                == hashlib.sha256(response_bytes).hexdigest()
                                and report.get("state") == "passed"
                                and report.get("evidence_origin")
                                in {"installed_blender_process", "installed_openusd_library"},
                                "SURFACE_CONSUMER_BINDING_MISMATCH",
                            )
                            measured = report["measurements"]
                            require(
                                measured.get("format")
                                == response.get("format", measured.get("format")),
                                "SURFACE_CONSUMER_FORMAT_MISMATCH",
                            )
                            if target in {"obj", "fbx", "usd"}:
                                require(
                                    measured.get("format") == target,
                                    "SURFACE_CONSUMER_FORMAT_MISMATCH",
                                )
                                value = {
                                    "consumer": report["consumer_id"],
                                    "artifact_sha256": asset_hash,
                                    "meters_per_unit": measured["scene_meters_per_unit"],
                                    "up_axis": report["up_axis"],
                                    "meshes": measured["meshes"],
                                }
                            elif target == "samples":
                                value = report["time_samples"]
                            elif target == "cache_frames":
                                value = [sample["frame"] for sample in report["time_samples"]]
                            else:
                                raise ValueError("SURFACE_CONSUMER_TARGET_INVALID")
                            evidence.extend(
                                {
                                    **projection[k],
                                    "case_id": case,
                                    "stage": stage,
                                    "role": "host_" + k,
                                }
                                for k in ("consumer", "response")
                            )
                        elif projection["source"] == "final_scenario":
                            from ..workflows.final_scenarios import derive_surface_fields

                            report = parse_strict_json(reference(projection["report"]))
                            stage_commands, stage_receipts = {}, {}
                            for dependency in pairs:
                                parsed = parse_command(
                                    parse_strict_json(reference(dependency["command"])),
                                    context.secret,
                                    instance=context.instance,
                                    authority_root=context.authority_root,
                                    authorize_entry=False,
                                )
                                require(
                                    parsed.command_sha256 in pin_by_hash,
                                    "SURFACE_EXACT_COMMAND_MISMATCH",
                                )
                                verified = validate_receipt_v4(
                                    parse_strict_json(reference(dependency["receipt"])),
                                    parsed,
                                    secret=context.secret,
                                    physical_instance_key=context.instance.key,
                                    plugin_nonce=context.instance.plugin_session_nonce,
                                )
                                stage_commands[parsed.request_id] = parsed
                                stage_receipts[parsed.request_id] = verified

                            def artifact_bytes(artifact, *, artifact_index=artifact_index):
                                ref = artifact_index.get(artifact["path"])
                                require(
                                    ref is not None and ref["sha256"] == artifact["sha256"],
                                    "SURFACE_SIGNED_ARTIFACT_MISSING",
                                )
                                return reference(ref)

                            value = derive_surface_fields(
                                report, stage_commands, stage_receipts, artifact_bytes
                            )
                            evidence.append(
                                {
                                    **projection["report"],
                                    "case_id": case,
                                    "stage": stage,
                                    "role": "host_scenario",
                                }
                            )
                        else:
                            raise ValueError("SURFACE_OBSERVATION_SOURCE_INVALID")
                        require(type(projection["path"]) is list, "SURFACE_PROJECTION_PATH_INVALID")
                        for part in projection["path"]:
                            require(
                                (isinstance(value, dict) and type(part) is str and part in value)
                                or (
                                    isinstance(value, list)
                                    and type(part) is int
                                    and 0 <= part < len(value)
                                ),
                                "SURFACE_OBSERVATION_FIELD_MISSING",
                            )
                            value = value[part]
                        actual[target] = deepcopy(value)
                        projected.add(target)
                    evidence.extend(
                        {**pair[k], "case_id": case, "stage": stage, "role": k}
                        for k in ("command", "receipt")
                    )
                    commands_seen.add(digest)
                    request_ids.append(command.request_id)
                    stage_request_ids.add(command.request_id)
                    stage_seen.add(digest)
                    capabilities.add(operation["capability_id"])
                require(
                    stage_seen == set(pin_by_hash) and projected == fields,
                    "SURFACE_STAGE_OBSERVATIONS_INCOMPLETE",
                )
                if case == "FC-051":
                    require(
                        isinstance(actual[stage], dict)
                        and actual[stage].get("native_request_id") in stage_request_ids,
                        "SURFACE_OBJECT_REQUEST_MISMATCH",
                    )
                if case == "FC-052" and stage in {"obj", "fbx", "usd"}:
                    require(
                        isinstance(actual[stage], dict)
                        and actual[stage].get("artifact_sha256") in stage_artifact_hashes,
                        "SURFACE_CONSUMER_ARTIFACT_NOT_NATIVE_BOUND",
                    )
            require(
                commands_seen == set(expected_all) and len(expected_all) == len(commands_seen),
                "SURFACE_EXACT_COMMAND_CLOSURE_MISMATCH",
            )
            semantic = evaluate_observations(case, actual)
            base.update(
                semantic,
                authenticity_verified=True,
                actual=actual,
                evidence=evidence,
                capabilities=sorted(capabilities),
                source_content_manifest_sha256=context.source_content_manifest_sha256,
                candidate_id=context.candidate_id,
                observed_run_id=context.run_id,
                request_ids=request_ids,
                command_sha256=sorted(commands_seen),
            )
            base["status"] = "PASS" if semantic["observations_passed"] else "FAIL"
        except (ValueError, TypeError, KeyError, IndexError, AttributeError, OSError) as error:
            base["reason"] = str(error)
        results[case] = base
    return results


def update_surface_evidence(matrix, cases):
    """Project only authenticated case/command coverage; never certify whole profiles."""
    result = deepcopy(matrix)
    for row in result["rows"]:
        matching = [
            case
            for case, data in cases.items()
            if data.get("status") == "PASS"
            and data.get("authenticity_verified") is True
            and data.get("observations_passed") is True
            and (
                (row["kind"] == "domain" and row["domain"] in CASE_DOMAINS.get(case, set()))
                or (
                    row["kind"] == "capability"
                    and row["id"].removeprefix("capability:") in data.get("capabilities", [])
                )
            )
        ]
        if matching:
            row["evidence"] = [ref for case in matching for ref in cases[case]["evidence"]]
            row["verification"] = "CASE_VERIFIED"
            row["verified_cases"] = matching
            row["verified_source_manifest_sha256"] = cases[matching[0]][
                "source_content_manifest_sha256"
            ]
            row["limitations"] = [
                "Coverage limited to listed authenticated cases, not every domain operation"
            ]
            if row["kind"] == "capability":
                row["implemented"] = True
    result["qualified_surface_cases"] = {case: row["status"] for case, row in cases.items()}
    return result


def surface_exit_code(matrix, cases, *, native_requested):
    if not matrix["scope_delta"]["accepted"]:
        return 1
    return (
        0
        if not native_requested
        or all(
            cases.get(c, {}).get("status") == "PASS"
            and cases[c].get("authenticity_verified") is True
            and cases[c].get("observations_passed") is True
            for c in SURFACE_CASE_STAGES
        )
        else 1
    )


def _unique(values, label):
    values = list(values)
    if any(type(v) is not str or not v for v in values) or len(set(values)) != len(values):
        raise ValueError("INVALID_OR_DUPLICATE_SCOPE:" + label)
    return set(values)


def build_matrix(
    *,
    locked,
    tools,
    profiles,
    acceptance,
    remaining,
    surface,
    official,
    source_manifest_sha256,
    original_catalog_sha256,
):
    """Union never erases baseline rows; delta records removed or changed obligations."""
    if type(source_manifest_sha256) is not str or len(source_manifest_sha256) != 64:
        raise ValueError("SOURCE_MANIFEST_REQUIRED")
    tool_names = _unique(tools, "tools")
    baseline_tools = _unique(locked["tools"], "locked_tools")
    problems = ["tool_removed:" + name for name in sorted(baseline_tools - tool_names)]
    rows = []

    def add(kind, name, required, origin, routes=(), present="unknown", domain=None, **extra):
        rows.append(
            dict(
                id=kind + ":" + name,
                kind=kind,
                domain=domain,
                tool=name if kind == "tool" else None,
                profile=name if kind == "profile" else None,
                requirement_origin=origin,
                required=required,
                route=list(routes),
                runtime_presence=present,
                implemented=None,
                source_manifest_sha256=source_manifest_sha256,
                last_source=locked["baseline_sha"],
                evidence=[],
                verification="NOT_RUN",
                limitations=["Callable presence is not native verification"],
                **extra,
            )
        )

    for tool in sorted(tool_names | baseline_tools):
        add(
            "tool",
            tool,
            True,
            ["F00", "create_server/tools/list"],
            [tool],
            "present" if tool in tool_names else "missing",
        )
    for profile in sorted(set(profiles) | set(locked["profiles"])):
        old = set(locked["profiles"].get(profile, []))
        new = set(profiles.get(profile, []))
        if profile not in profiles:
            problems.append("profile_removed:" + profile)
        problems.extend(
            "profile_case_removed:" + profile + ":" + case for case in sorted(old - new)
        )
        add(
            "profile",
            profile,
            True,
            ["F00", "evidence.PROFILE_CASES"],
            ["md_profile_status"],
            "present" if profile in profiles else "missing",
            case_ids=sorted(old | new),
        )
    original_ids = _unique((c["id"] for c in acceptance["cases"]), "AC")
    inherited_ids = set().union(*(set(cases) for cases in locked["profiles"].values()))
    for case in sorted(original_ids | inherited_ids):
        add("acceptance", case, True, ["original_acceptance", "F00_profiles"])
    expected_catalog_hash = locked["sources"]["src/marvd_mcp/data/work_order_acceptance_cases.json"]
    if original_catalog_sha256 != expected_catalog_hash:
        problems.append("original_acceptance_catalog_changed")
    old_rw = {c["id"]: c for c in locked["rw"]["cases"]}
    new_rw = {c["id"]: c for c in remaining["cases"]}
    _unique((c["id"] for c in remaining["cases"]), "RW")
    for case in sorted(old_rw.keys() | new_rw.keys()):
        old, new = old_rw.get(case), new_rw.get(case)
        if old is not None and old != new:
            problems.append("remaining_requirement_changed_or_removed:" + case)
        add("remaining", case, True, ["F00_RW", "remaining_work"], specification=old or new)
    for category, required in (("required_domains", True), ("conditional_domains", False)):
        old = {r["id"]: r for r in locked["surface"][category]}
        new = {r["id"]: r for r in surface[category]}
        _unique((r["id"] for r in surface[category]), category)
        for name in sorted(old.keys() | new.keys()):
            if name in old and old[name] != new.get(name):
                problems.append("domain_changed_removed_or_downgraded:" + name)
            mandatory = {
                r["id"] for r in locked["surface"]["required_domains"] + surface["required_domains"]
            }
            if not required and name in mandatory:
                problems.append("mandatory_domain_marked_conditional:" + name)
                continue
            add(
                "domain",
                name,
                required,
                ["F00_surface", "SURFACE_SCOPE"],
                DOMAIN_ROUTES.get(name, ()),
                domain=name,
                specification=old.get(name, new.get(name)),
            )
    explicit_required = set(locked.get("required_capabilities", ()))
    for requirement in acceptance["cases"] + locked["rw"]["cases"]:
        explicit_required.update(requirement.get("required_capabilities", ()))
    mandatory_domains = {r["id"] for r in locked["surface"]["required_domains"]}
    for module, contents in sorted(official["modules"].items()):
        for function in contents["functions"]:
            name = f"api.{module}.{function['name']}"
            lower = name.lower()
            conditional = module == "rest_api" or any(
                token in lower
                for token in ("connect", "goz", "cloud", "hardware", "aigenerat", "aistudio")
            )
            domain = (
                "external_integrations"
                if conditional
                else {"pattern_api": "pattern", "fabric_api": "fabric", "export_api": "export"}.get(
                    module
                )
            )
            # Required domain coverage does NOT mean every overload in the reference
            # API is independently mandatory. Preserve explicit obligations only.
            add(
                "capability",
                name,
                name in explicit_required,
                ["official_manifest", "inherited_requirement_levels"],
                ["md_api_invoke", name],
                domain=domain,
                domain_required=domain in mandatory_domains,
                requirement_level=(
                    "explicit_required"
                    if name in explicit_required
                    else "conditional"
                    if conditional
                    else "catalogued_route"
                ),
            )
    return {
        "schema_version": 1,
        "rows": rows,
        "scope_delta": {"accepted": not problems, "violations": problems},
        "product_ready": False,
        "native_executed_now": False,
    }


def validate_matrix(candidate, reference):
    """Reject missing entries, required->optional, and altered obligation/route fields."""
    reference_rows = {r["id"]: r for r in reference["rows"]}
    _unique((r["id"] for r in candidate["rows"]), "matrix")
    actual = {r["id"]: r for r in candidate["rows"]}
    errors = []
    for key, row in reference_rows.items():
        other = actual.get(key)
        if other is None:
            errors.append("removed:" + key)
            continue
        for field in ("required", "route", "requirement_origin", "specification", "case_ids"):
            if other.get(field) != row.get(field) or (
                field == "required" and type(other.get(field)) is not bool
            ):
                errors.append("changed:" + key + ":" + field)
    return {"accepted": not errors, "violations": errors}


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _points(value):
    return (
        type(value) is list
        and len(value) >= 3
        and all(
            type(p) is list and len(p) == 3 and all(_number(v) and abs(v) < 1e6 for v in p)
            for p in value
        )
    )


def evaluate_observations(case_id, observed):
    """Evaluate raw typed measurements, never a caller's passed/complete boolean.

    This is a semantic check only. A successful result is not authenticated native
    evidence until the caller binds the original observations to verified receipts.
    """
    checks = {}
    if not isinstance(observed, Mapping):
        return {"observations_passed": False, "missing_or_invalid": ["observation_object"]}
    if case_id == "FC-049":
        panels = observed.get("panels")
        checks["two_panels"] = type(panels) is list and len(panels) == 2
        panels = panels if checks["two_panels"] else []
        checks["dimensions_mm"] = (
            bool(panels)
            and all(
                _number(p.get("width_mm"))
                and _number(p.get("height_mm"))
                and abs(p["width_mm"] - 100) <= 0.1
                and abs(p["height_mm"] - 150) <= 0.1
                for p in panels
                if isinstance(p, dict)
            )
            and all(isinstance(p, dict) for p in panels)
        )
        checks["edit_readback"] = bool(panels) and all(
            isinstance(p, dict)
            and _number(p.get("before_width_mm"))
            and _number(p.get("before_height_mm"))
            and (p["before_width_mm"], p["before_height_mm"])
            != (p.get("width_mm"), p.get("height_mm"))
            for p in panels
        )
        ids = [p.get("id") for p in panels if isinstance(p, dict)]
        checks["panel_identity"] = (
            len(ids) == 2 and all(type(v) is str and v for v in ids) and len(set(ids)) == 2
        )
        seams = observed.get("seams")
        checks["seam_relationship"] = (
            type(seams) is list
            and bool(seams)
            and checks["panel_identity"]
            and all(
                isinstance(s, dict)
                and s.get("first") in ids
                and s.get("second") in ids
                and s["first"] != s["second"]
                and type(s.get("group")) is int
                and s["group"] >= 0
                for s in seams
            )
        )
        checks["fabric_assignment"] = bool(panels) and all(
            isinstance(p, dict) and type(p.get("fabric_index")) is int and p["fabric_index"] >= 0
            for p in panels
        )
        checks["avatar_arrangement"] = (
            type(observed.get("avatar_count")) is int
            and observed["avatar_count"] >= 1
            and bool(panels)
            and all(
                isinstance(p, dict) and type(p.get("arrangement")) is str and p["arrangement"]
                for p in panels
            )
        )
    elif case_id == "FC-050":
        samples = observed.get("samples")
        checks["frame_samples"] = (
            type(samples) is list
            and len(samples) >= 2
            and all(isinstance(s, dict) for s in samples)
        )
        samples = samples if checks["frame_samples"] else []
        checks["finite_geometry"] = bool(samples) and all(
            _points(s.get("vertices")) for s in samples
        )
        checks["frame_order"] = (
            bool(samples)
            and all(_number(s.get("frame")) for s in samples)
            and all(a["frame"] < b["frame"] for a, b in zip(samples, samples[1:], strict=False))
        )
        checks["geometry_changed"] = bool(samples) and samples[0].get("vertices") != samples[
            -1
        ].get("vertices")
        checks["record_start_stop"] = observed.get("record_states") == ["started", "stopped"]
        checks["simulation_lifecycle"] = observed.get("simulation_states") == [
            "started",
            "settled",
            "stopped",
        ]
        checks["steps"] = (
            type(observed.get("completed_steps")) is int and observed["completed_steps"] > 0
        )
        checks["relationships_preserved"] = (
            type(observed.get("relations_before")) is list
            and bool(observed["relations_before"])
            and observed["relations_before"] == observed.get("relations_after")
        )
    elif case_id == "FC-051":
        for domain in ("trim", "graphic", "stitch", "retopology"):
            item = observed.get(domain, {})
            if (
                isinstance(item, dict)
                and item.get("kind") == "native_primitive"
                and domain != "retopology"
            ):
                valid = (
                    type(item.get("before_count")) is int
                    and type(item.get("after_count")) is int
                    and 0 <= item["before_count"] < 16383
                    and item["after_count"] == item["before_count"] + 1
                    and type(item.get("style_index")) is int
                    and item["style_index"] >= 0
                    and type(item.get("style_index_readback")) is int
                    and item["style_index_readback"] == item["style_index"]
                    and type(item.get("style_name")) is str
                    and bool(item["style_name"])
                    and type(item.get("native_request_id")) is str
                    and bool(item["native_request_id"])
                )
                if domain == "trim":
                    valid = valid and item["style_index"] == item["before_count"]
                if domain in {"graphic", "stitch"}:
                    valid = (
                        valid
                        and type(item.get("pattern_index")) is int
                        and item["pattern_index"] >= 0
                    )
                if domain == "stitch":
                    valid = (
                        valid
                        and type(item.get("line_index")) is int
                        and item["line_index"] >= 0
                        and item.get("assigned_index") == item["before_count"]
                    )
                checks[domain + "_object_readback"] = bool(valid)
                continue
            checks[domain + "_object_readback"] = (
                isinstance(item, dict)
                and type(item.get("before_ids")) is list
                and type(item.get("after_ids")) is list
                and all(type(v) is str and v for v in item["before_ids"] + item["after_ids"])
                and len(item["after_ids"]) == len(set(item["after_ids"]))
                and bool(set(item["after_ids"]) - set(item["before_ids"]))
                and type(item.get("native_request_id")) is str
                and bool(item["native_request_id"])
            )
    elif case_id == "FC-052":
        for fmt in ("obj", "fbx", "usd"):
            item = observed.get(fmt, {})
            meshes = item.get("meshes") if isinstance(item, dict) else None
            checks[fmt + "_consumer"] = (
                isinstance(item, dict)
                and type(item.get("consumer")) is str
                and bool(item["consumer"])
                and type(item.get("artifact_sha256")) is str
                and len(item["artifact_sha256"]) == 64
                and type(meshes) is list
                and bool(meshes)
            )
            checks[fmt + "_units_axes"] = (
                isinstance(item, dict)
                and _number(item.get("meters_per_unit"))
                and item["meters_per_unit"] > 0
                and item.get("up_axis") == "Y"
            )
            checks[fmt + "_geometry_uv_material"] = (
                type(meshes) is list
                and bool(meshes)
                and all(
                    isinstance(m, dict)
                    and type(m.get("vertices")) is int
                    and m["vertices"] >= 3
                    and type(m.get("dimensions")) is list
                    and len(m["dimensions"]) == 3
                    and all(_number(v) and 0 <= v < 1e3 for v in m["dimensions"])
                    and abs(sorted(m["dimensions"])[-2] - 0.1) <= 0.001
                    and abs(sorted(m["dimensions"])[-1] - 0.15) <= 0.001
                    and type(m.get("uv_layers")) is int
                    and m["uv_layers"] > 0
                    and type(m.get("materials")) is list
                    and bool(m["materials"])
                    for m in meshes
                )
            )
        checks["animation_frames"] = (
            type(observed.get("cache_frames")) is list
            and len(observed["cache_frames"]) >= 2
            and all(_number(v) for v in observed["cache_frames"])
            and all(
                a < b
                for a, b in zip(
                    observed["cache_frames"], observed["cache_frames"][1:], strict=False
                )
            )
        )
    else:
        raise ValueError("UNKNOWN_NATIVE_SURFACE_CASE:" + case_id)
    return {
        "observations_passed": all(checks.values()),
        "checks": checks,
        "missing_or_invalid": [key for key, value in checks.items() if not value],
        "authenticity_verified": False,
    }


def observations_from_runs(runs):
    """Project actual runner output, never input-manifest claims, into FC measurements.

    Absent legacy measurements stay absent. No object count is synthesized from a
    successful call, no frame is synthesized from a requested range, and observations
    from different scenarios are not spliced into one two-panel garment journey.
    """
    observed = {case: {} for case in ("FC-049", "FC-050", "FC-051", "FC-052")}
    for run in runs:
        if run.get("status") != "OBSERVED_UNQUALIFIED":
            continue
        name = run["scenario"]["id"]
        raw = run.get("raw", {})
        result = raw.get("result") or {}
        if not isinstance(result, dict):
            continue
        if name == "fabric":
            # Geometry collected in the same live session; no cross-fixture merge.
            panels = []
            snapshot = raw.get("after", {}).get("snapshot", {})
            for geometry in raw.get("geometry", []):
                shape = geometry.get("geometry", {})
                edges = (shape.get("outline") or {}).get("edges", [])
                points = [edge.get("start_mm") for edge in edges]
                if not points or any(
                    type(p) is not list or len(p) != 2 or not all(_number(v) for v in p)
                    for p in points
                ):
                    continue
                matching = [
                    p
                    for p in snapshot.get("patterns", [])
                    if p.get("ref") == geometry.get("pattern_ref")
                ]
                if len(matching) != 1 or geometry.get("unit_binding", {}).get("unit") != "mm":
                    continue
                p = matching[0]
                panels.append(
                    {
                        "id": p["ref"],
                        "width_mm": max(v[0] for v in points) - min(v[0] for v in points),
                        "height_mm": max(v[1] for v in points) - min(v[1] for v in points),
                        "fabric_index": p.get("fabric_index"),
                    }
                )
            observed["FC-049"]["panels"] = panels
        elif name in {"trim", "graphic", "stitch", "retopology"}:
            post = result.get("postcondition_observation") or {}
            if isinstance(post, dict):
                observed["FC-051"][name] = {
                    "before_ids": post.get("before_ids"),
                    "after_ids": post.get("after_ids"),
                    "native_request_id": result.get("request_id"),
                }
        elif name == "simulation":
            observed["FC-050"]["completed_steps"] = result.get("completed_steps")
        elif name == "animation":
            recorded = result.get("recording", {})
            observed["FC-050"]["completed_steps"] = recorded.get("completed_steps")
            # Cache vertices/time samples must come from the actual exported USD consumer.
            samples = raw.get("consumer", {}).get("time_samples", [])
            observed["FC-050"]["samples"] = samples
            observed["FC-052"]["cache_frames"] = [s["frame"] for s in samples if "frame" in s]
        if name.startswith("export_"):
            consumer = raw.get("consumer", {})
            measurements = consumer.get("measurements", {})
            observed["FC-052"][name.removeprefix("export_")] = {
                "consumer": consumer.get("consumer_id"),
                "artifact_sha256": consumer.get("artifact_sha256"),
                "meters_per_unit": measurements.get("scene_meters_per_unit"),
                "up_axis": consumer.get("up_axis"),
                "meshes": measurements.get("meshes"),
            }
        for journey in run.get("journeys", []):
            data = journey["raw"]
            if name == "recording":
                armed = (data.get("record_state_armed") or {}).get("toggle_state")
                disarmed = (data.get("record_state_disarmed") or {}).get("toggle_state")
                if type(armed) is int and armed == 1 and type(disarmed) is int and disarmed == 0:
                    observed["FC-050"]["record_states"] = ["started", "stopped"]
    return observed
