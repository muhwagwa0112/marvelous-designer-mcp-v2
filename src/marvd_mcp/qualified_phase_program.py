"""Finite native/JSON feature programs, with actual readback.

Programs are paired installation data produced from signed build experiments.
Tool arguments cannot install a program, a callback, a Python import or a grant.
The interpreter contains the execution code for material slots, JSON-only
notches/details/folds and their exact readback; no feature-specific callback is
left to the caller. See PHASES_AND_CAPABILITIES.md for the descriptor producer.
"""

from __future__ import annotations

import json
import math
from copy import deepcopy
from pathlib import Path

from marvd_mcp.artifacts.paths import InspectionLimits, checked_path, file_record
from marvd_mcp.shared import build_qualification as builds
from marvd_mcp.shared.codec import NativeCodec, canonical_bytes, digest


def require(value, reason):
    if not value:
        raise ValueError(reason)


def at(value, path):
    """Typed path, never eval/JSONPath or a positional nearest-match lookup."""
    for key in path:
        require(
            (type(value) is dict and type(key) is str and key in value)
            or (type(value) is list and type(key) is int and 0 <= key < len(value)),
            "FEATURE_READBACK_PATH_UNAVAILABLE",
        )
        value = value[key]
    return deepcopy(value)


def resolve(value, symbols):
    if type(value) is dict and set(value) == {"$value"}:
        name, *path = value["$value"]
        require(type(name) is str and name in symbols, "FEATURE_SYMBOL_UNBOUND")
        return at(symbols[name], path)
    if type(value) is dict:
        return {key: resolve(child, symbols) for key, child in value.items()}
    if type(value) is list:
        return [resolve(child, symbols) for child in value]
    require(value is None or type(value) in (str, int, float, bool), "FEATURE_VALUE_INVALID")
    if type(value) is float:
        require(math.isfinite(value), "FEATURE_VALUE_NONFINITE")
    return deepcopy(value)


def references(value):
    if type(value) is dict and set(value) == {"$value"}:
        return {value["$value"][0]}
    if type(value) is dict:
        return set().union(*(references(child) for child in value.values()))
    if type(value) is list:
        return set().union(*(references(child) for child in value))
    return set()


def _readback_sources(value, provenance):
    """A value is observed only when every referenced symbol is actual readback."""
    names = references(value)
    if not names or not all(provenance.get(name) for name in names):
        return set()
    return set().union(*(provenance[name] for name in names))


def replace_fields(document, edits):
    """Exact existing leaf replacement; additions use a captured native template.

    Each edit includes the original value, so a different schema/target refuses.
    Unknown native JSON fields survive unchanged. List order/IDs are preserved.
    A caller cannot delete a shape, a fabric, a seam or an unknown field.
    """
    result, seen = deepcopy(document), set()
    for edit in edits:
        require(
            set(edit) == {"path", "before", "after"} and edit["path"], "FEATURE_JSON_EDIT_INVALID"
        )
        token = canonical_bytes(edit["path"])
        require(
            token not in seen and at(result, edit["path"]) == edit["before"],
            "FEATURE_JSON_TARGET_CHANGED",
        )
        seen.add(token)
        parent = result
        for key in edit["path"][:-1]:
            parent = parent[key]
        parent[edit["path"][-1]] = deepcopy(edit["after"])
    return result


def qualify_program(session, bundle, program_id):
    """Select immutable source-paired data, not flags from an execution plan."""
    program = deepcopy(bundle.PHASE_PROGRAMS[program_id])
    require(
        program.get("contract") == "native_feature_program_v1"
        and program.get("validation_receipts")
        and type(program.get("steps")) is list
        and 0 < len(program["steps"]) <= 1024,
        "FEATURE_PROGRAM_SOURCE_INCOMPLETE",
    )
    required = [
        (step["operation"]["module"], step["operation"]["function"])
        for step in program["steps"]
        if step["kind"] == "api"
    ]
    runtime = session._runtime_snapshot
    signatures = builds.runtime_signatures(runtime, required)
    record = builds.select_build_contract(
        program["feature"],
        executable_sha256=session.instance.to_dict()["executable_identity"],
        md_build=runtime["md_build"],
        python_abi=runtime["python_abi"],
        signatures=signatures,
        source=builds.source_contract(),
    )
    require(
        record["calibration"].get("candidate_only") is not True
        and record["calibration"].get("program_sha256") == digest(program)
        and not record["evidence_id"].startswith("candidate:"),
        "FEATURE_PROGRAM_NOT_INSTALLED_FOR_EXACT_BUILD",
    )
    return program, record


def execute_program(parent, plan, context, *, installed_bundle, program_id, inputs, ordinal):
    """Execute once under the existing writer, native budget and stage journal.

    Program operations: api, native_json, edit_json, write_json, assert, project.
    Assertions must read real native symbols. A projection containing only input
    values can never be used as evidence of execution.
    """
    context.require(context.session)
    program, installed = qualify_program(context.session, installed_bundle, program_id)
    from marvd_mcp.feature_program_builder import validate_input_domains

    validate_input_domains(program, inputs)
    key = f"{program_id}:{ordinal}"
    states = context.record.setdefault("generated_feature_programs", {})
    require(key not in states, "FEATURE_PROGRAM_STARTED_OBSERVE_ONLY")
    state = states[key] = {
        "state": "entering",
        "program_sha256": digest(program),
        "input_sha256": digest(inputs),
        "inputs": deepcopy(inputs),
        "program_id": program_id,
        "steps": [],
        "request_ids": [],
    }
    parent.record_phase("feature_program_intent", {"key": key, **state}, plan)
    symbols, provenance = {"input": deepcopy(inputs)}, {"input": set()}
    readback_provenance = {"input": set()}
    native_files = {}
    limits = InspectionLimits()
    roots = tuple(Path(path).resolve() for path in context.session.bridge.output_roots)
    projection, assertions = None, 0
    try:
        for index, step in enumerate(program["steps"]):
            context.require(context.session)
            kind, name = step["kind"], step.get("as")
            require(
                name is None or (type(name) is str and name not in symbols),
                "FEATURE_SYMBOL_REDEFINED",
            )
            deps = references(step)
            require(deps <= set(symbols), "FEATURE_PROGRAM_FORWARD_REFERENCE")
            actual_sources = set().union(*(provenance[item] for item in deps))
            actual_readback = _readback_sources(step, readback_provenance)
            if kind == "api":
                operation = resolve(step["operation"], symbols)
                require(
                    operation["kind"] == "api" and operation["workflow"] is None,
                    "FEATURE_NATIVE_API_OPERATION_REQUIRED",
                )
                binding = context.session.binding(operation)
                require(
                    binding.get("contract_sha256") == step["binding_sha256"]
                    and digest({k: v for k, v in binding.items() if k != "contract_sha256"})
                    == binding.get("contract_sha256"),
                    "FEATURE_BINDING_CHANGED",
                )
                from marvd_mcp.installed_measurement_provider import native_observed_options

                options = native_observed_options(
                    context, operation, (plan.plan_id, "feature", key, index)
                )
                proven = set(options["observed_preconditions"])
                outputs = []
                for path_spec in binding.get("paths", []):
                    if path_spec["direction"] != "output":
                        continue
                    position = path_spec.get("position")
                    path_value = (
                        operation["args"][position]
                        if position is not None and position < len(operation["args"])
                        else operation["kwargs"][path_spec["name"]]
                    )
                    path = checked_path(Path(path_value), roots, must_exist=False)
                    require(not path.exists(), "FEATURE_OUTPUT_ALREADY_EXISTS")
                    outputs.append(path)
                if outputs:
                    proven.add("fresh_output_approved")
                require(
                    not set(binding.get("preconditions", ())) - proven,
                    "FEATURE_PRECONDITION_REQUIRES_ACTUAL_SOURCE",
                )
                options["observed_preconditions"] = tuple(sorted(proven))
                if (
                    operation["module"] == "pattern_api"
                    and operation["function"] == "ImportPatternJSON"
                ):
                    from marvd_mcp.generated_feature_import import exact_import_scope, finish_import

                    with exact_import_scope(
                        context, plan, program, installed, operation
                    ) as admission:
                        result = context.stages.call(
                            (plan.plan_id, "feature", key, index),
                            operation,
                            timeout=min(120, step.get("timeout_seconds", 30)),
                            **options,
                        )
                        finish_import(context, plan, admission, result)
                else:
                    result = context.stages.call(
                        (plan.plan_id, "feature", key, index),
                        operation,
                        timeout=min(120, step.get("timeout_seconds", 30)),
                        **options,
                    )
                require(
                    result.get("transport_state") == "responded"
                    and result.get("api_outcome") == "success"
                    and result.get("effect_state") in {"none", "applied", "partial"}
                    and result.get("postcondition_state") not in {"failed", "unavailable"}
                    and result.get("request_id"),
                    "FEATURE_NATIVE_UNCONFIRMED_OBSERVE_ONLY",
                )
                value = result.get("result")
                if type(value) is dict and "$codec" in value:
                    value = NativeCodec().decode(value)
                if type(value) is dict and "native_return" in value:
                    value = value["native_return"]
                actual_sources.add(result["request_id"])
                actual_readback = (
                    {result["request_id"]}
                    if set(binding.get("effects", ())) == {"scene_read"}
                    and binding.get("return_rule") == "GetterValue"
                    else set()
                )
                state["request_ids"].append(result["request_id"])
                for artifact in result.get("artifacts", []):
                    native_files[str(Path(artifact["path"]).resolve())] = {
                        "artifact": deepcopy(artifact),
                        "request_id": result["request_id"],
                        "readback": (operation["module"], operation["function"])
                        == ("pattern_api", "ExportPatternJSON"),
                    }
                state["steps"].append(
                    {
                        "ordinal": index,
                        "request_id": result["request_id"],
                        "operation_sha256": digest(operation),
                        "result_sha256": digest(result),
                    }
                )
            elif kind == "native_json":
                value = resolve(step["value"], symbols)
                if step["encoding"] == "json_string":
                    require(
                        actual_sources
                        and type(value) is str
                        and len(value.encode()) <= limits.max_file_bytes,
                        "FEATURE_JSON_SIZE_INVALID",
                    )
                    value = json.loads(value)
                elif step["encoding"] == "native_file":
                    path = checked_path(Path(value), roots)
                    file = file_record(path, limits)
                    original = native_files.get(str(path), {})
                    require(
                        original.get("artifact", {}).get("sha256") == file["sha256"],
                        "FEATURE_JSON_ORIGINAL_ARTIFACT_CHANGED",
                    )
                    actual_sources.add(original["request_id"])
                    actual_readback = {original["request_id"]} if original["readback"] else set()
                    value = json.loads(path.read_bytes())
                else:
                    require(
                        actual_sources
                        and step["encoding"] == "native_mapping"
                        and type(value) is dict,
                        "FEATURE_JSON_ENCODING_UNQUALIFIED",
                    )
            elif kind == "edit_json":
                require(actual_sources, "FEATURE_JSON_NATIVE_BASE_REQUIRED")
                value = replace_fields(
                    resolve(step["base"], symbols), resolve(step["edits"], symbols)
                )
                actual_readback = set()
            elif kind == "write_json":
                require(actual_sources, "FEATURE_JSON_NATIVE_BASE_REQUIRED")
                value = resolve(step["value"], symbols)
                directory = checked_path(Path(plan.spec.execution_scope.output_root), roots)
                path = directory / (
                    "feature-"
                    + digest(
                        {"plan": plan.plan_sha256, "program": key, "step": index, "value": value}
                    )
                    + ".json"
                )
                checked_path(path, roots, must_exist=False)
                with path.open("xb") as stream:
                    stream.write(canonical_bytes(value))
                state["steps"].append({"ordinal": index, "edited_file": file_record(path, limits)})
                value = str(path)
                actual_readback = set()
            elif kind == "assert":
                actual_readback = _readback_sources(step["actual"], readback_provenance)
                require(actual_readback, "FEATURE_ASSERTION_MUST_USE_NATIVE_READBACK")
                value, expected = (
                    resolve(step["actual"], symbols),
                    resolve(step["expected"], symbols),
                )
                tolerance = step.get("absolute_tolerance")
                if tolerance is None:
                    require(
                        canonical_bytes(value) == canonical_bytes(expected),
                        "FEATURE_READBACK_MISMATCH",
                    )
                else:
                    require(
                        type(tolerance) in (int, float)
                        and math.isfinite(tolerance)
                        and tolerance >= 0
                        and type(value) in (int, float)
                        and type(expected) in (int, float)
                        and math.isfinite(value)
                        and math.isfinite(expected)
                        and abs(value - expected) <= tolerance,
                        "FEATURE_NUMERIC_READBACK_MISMATCH",
                    )
                assertions += 1
            elif kind == "project":
                actual_readback = _readback_sources(step["value"], readback_provenance)
                require(
                    projection is None and actual_readback,
                    "FEATURE_PROJECTION_REQUIRES_NATIVE_VALUES",
                )
                projection = value = resolve(step["value"], symbols)
            else:
                raise ValueError("FEATURE_PROGRAM_OPCODE_UNSUPPORTED:" + str(kind))
            if name is not None:
                symbols[name], provenance[name] = deepcopy(value), actual_sources
                readback_provenance[name] = actual_readback
            parent.record_phase(
                "feature_program_progress",
                {"key": key, "completed_step": index, "request_ids": list(state["request_ids"])},
                plan,
            )
        require(
            assertions > 0 and projection is not None and state["request_ids"],
            "FEATURE_READBACK_ASSERTION_AND_PROJECTION_REQUIRED",
        )
        state.update(state="verified", observed_projection=deepcopy(projection))
        return {
            "program_id": program_id,
            "program_sha256": digest(program),
            "installed_binding": installed["binding"],
            "observed_projection": projection,
            "source_request_ids": list(state["request_ids"]),
            "state": "verified",
        }
    except BaseException as error:
        state["state"] = (
            "unknown" if getattr(error, "native_outcome_unknown", False) else "interrupted"
        )
        raise
