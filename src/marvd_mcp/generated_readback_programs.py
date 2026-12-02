"""compile/replay the read-only dependency tail of feature programs.

The same measured, installed native_feature_program_v1 is used by generation
and by this reader. A mutation's return value is not a readback. An unsupported
dependency is rejected while preparing the frozen plan, before project reopen.
"""

from __future__ import annotations

import json
import math
from copy import deepcopy
from pathlib import Path

from marvd_mcp.artifacts.paths import InspectionLimits, checked_path, file_record
from marvd_mcp.qualified_phase_program import qualify_program, references, resolve
from marvd_mcp.shared.codec import NativeCodec, canonical_bytes, digest


def require(value, reason):
    if not value:
        raise ValueError(reason)


def compile_read_tail(session, bundle, state):
    """Return actual api/native_json/assert/project instructions, never setters."""
    program, qualification = qualify_program(session, bundle, state["program_id"])
    require(
        state["state"] == "verified"
        and state["program_sha256"] == digest(program)
        and state["input_sha256"] == digest(state["inputs"]),
        "FINALIZER_FEATURE_PROGRAM_ORIGINAL_CHANGED",
    )
    definitions = {step["as"]: i for i, step in enumerate(program["steps"]) if step.get("as")}
    projects = [i for i, step in enumerate(program["steps"]) if step["kind"] == "project"]
    require(len(projects) == 1, "FINALIZER_FEATURE_SINGLE_PROJECTION_REQUIRED")
    needed, visiting = set(), set()

    def include(index):
        require(index not in visiting, "FINALIZER_FEATURE_DEPENDENCY_CYCLE")
        if index in needed:
            return
        visiting.add(index)
        step = program["steps"][index]
        require(
            step["kind"] in {"api", "native_json", "project"},
            "FINALIZER_READBACK_DEPENDS_ON_EDIT_OR_WRITE",
        )
        if step["kind"] == "api":
            op = step["operation"]
            binding = session.bridge.bindings.get(op["capability_id"])
            require(type(binding) is dict, "FINALIZER_FEATURE_READ_BINDING_MISSING")
            read = (
                set(binding["effects"]) == {"scene_read"}
                and binding["return_rule"] == "GetterValue"
            )
            file_read = (op["module"], op["function"]) == ("pattern_api", "ExportPatternJSON")
            require(read or file_read, "FINALIZER_FEATURE_PROJECTION_DEPENDS_ON_MUTATION")
        if step["kind"] == "native_json" and step["encoding"] == "native_file":
            path = resolve(step["value"], {"input": state["inputs"]})
            producers = [
                j
                for j, candidate in enumerate(program["steps"][:index])
                if candidate["kind"] == "api"
                and candidate["operation"].get("module") == "pattern_api"
                and candidate["operation"].get("function") == "ExportPatternJSON"
                and references(candidate["operation"]) <= {"input"}
                and resolve(candidate["operation"], {"input": state["inputs"]})["args"][0] == path
            ]
            require(len(producers) == 1, "FINALIZER_FEATURE_FILE_PRODUCER_AMBIGUOUS")
            include(producers[0])
        for symbol in references(step) - {"input"}:
            require(
                symbol in definitions and definitions[symbol] < index,
                "FINALIZER_FEATURE_READBACK_NOT_CLOSED",
            )
            include(definitions[symbol])
        visiting.remove(index)
        needed.add(index)

    include(projects[0])
    # Assertions whose actual dependencies are all in the retained read tail are
    # re-evaluated. An initial pre-mutation assertion is not rerun after reopen.
    for i, step in enumerate(program["steps"]):
        if step["kind"] == "assert" and all(
            name == "input" or definitions.get(name) in needed for name in references(step)
        ):
            needed.add(i)
    require(
        any(program["steps"][i]["kind"] == "api" for i in needed),
        "FINALIZER_FEATURE_NATIVE_READBACK_REQUIRED",
    )
    return {
        "program_id": state["program_id"],
        "program_sha256": digest(program),
        "qualification": qualification,
        "steps": [(i, deepcopy(program["steps"][i])) for i in sorted(needed)],
    }


def rebound_inputs(state, *, indices, catalogue, output_root):
    """Only the parent phase's explicit native-index/ref locators are rebound."""
    value = deepcopy(state["inputs"])
    require(set(value["native_indices"]) == set(indices), "FINALIZER_FEATURE_TARGET_SET_CHANGED")
    value["native_indices"] = deepcopy(indices)
    rows = {row["index"]: row for row in catalogue["patterns"]}
    value["native_refs"] = {name: rows[index]["ref"] for name, index in indices.items()}
    value["output_root"] = str(output_root)
    return value


def plan_read_tail(tail, inputs, *, root, key):
    """Lower finite exact operations before authorization; getter-dependent API
    addresses need explicit finite producer lowering, never a wildcard grant.
    """
    symbols, operations = {"input": inputs}, []
    for index, step in tail["steps"]:
        if step["kind"] != "api":
            continue
        require(
            references(step["operation"]) <= {"input"},
            "FINALIZER_FEATURE_OPERATION_ADDRESS_NOT_STATIC",
        )
        op = resolve(step["operation"], symbols)
        original_path = None
        if (op["module"], op["function"]) == ("pattern_api", "ExportPatternJSON"):
            original_path = op["args"][0]
            path = Path(root) / "feature-readback" / key / (str(index) + ".json")
            op["args"] = [str(path)]
        operations.append({"ordinal": index, "operation": op, "original_path": original_path})
    return operations


def read_tail(port, tail, inputs, planned, *, read_original=False):
    """Live: journaled calls. Reauthentication: authenticated tape reader only."""
    symbols, provenance, projection = {"input": inputs}, {"input": set()}, None
    operations = {row["ordinal"]: row["operation"] for row in planned}
    original_paths = {row["ordinal"]: row.get("original_path") for row in planned}
    files_by_original_path = {}
    artifacts, receipts = [], []
    for index, step in tail["steps"]:
        kind = step["kind"]
        deps = references(step)
        actual = set().union(*(provenance.get(name, set()) for name in deps))
        if kind == "api":
            op = operations[index]
            if (
                op["function"] == "ExportPatternJSON"
                and not read_original
                and not getattr(port, "has_original", lambda op: False)(op)
            ):
                path = checked_path(
                    Path(op["args"][0]), tuple(port.bridge.output_roots), must_exist=False
                )
                path.parent.mkdir(parents=True, exist_ok=True)
                require(not path.exists(), "FINALIZER_FEATURE_FILE_ALREADY_EXISTS_OBSERVE_ONLY")
            result = port.call(op, timeout=min(120, step.get("timeout_seconds", 30)))
            require(
                result["transport_state"] == "responded"
                and result["api_outcome"] == "success"
                and result["native_started"] is True
                and result["effect_state"] in {"none", "applied"}
                and result["postcondition_state"] in {"passed", "not_applicable"},
                "FINALIZER_FEATURE_READ_UNSETTLED_OBSERVE_ONLY",
            )
            value = NativeCodec().decode(result["result"])
            if type(value) is dict and "native_return" in value:
                value = value["native_return"]
            actual.add(result["request_id"])
            receipts.append(result["request_id"])
            if op["function"] == "ExportPatternJSON":
                path = checked_path(Path(op["args"][0]), tuple(port.bridge.output_roots))
                artifact = file_record(path, InspectionLimits())
                # The patch installs an artifact authority for this exact export;
                # the signed receipt, not file presence, establishes its origin.
                require(
                    any(
                        a.get("path") == str(path) and a.get("sha256") == artifact["sha256"]
                        for a in result["artifacts"]
                    ),
                    "FINALIZER_FEATURE_SIGNED_JSON_ARTIFACT_REQUIRED",
                )
                artifacts.append(artifact)
                files_by_original_path[original_paths[index]] = (artifact, result["request_id"])
                # ExportPatternJSON's native bool is retained as the API result.
                # A later native_file instruction uses this separately typed path.
                symbols["native_file_" + str(index)] = str(path)
                provenance["native_file_" + str(index)] = {result["request_id"]}
        elif kind == "native_json":
            value = resolve(step["value"], symbols)
            if step["encoding"] == "json_string":
                value = json.loads(value)
            elif step["encoding"] == "native_file":
                # File source is the one exact export in this dependency tail;
                # no arbitrary path from the generating worker is reopened.
                require(value in files_by_original_path, "FINALIZER_FEATURE_JSON_SOURCE_AMBIGUOUS")
                source, request_id = files_by_original_path[value]
                actual.add(request_id)
                value = json.loads(Path(source["path"]).read_bytes())
            else:
                require(
                    step["encoding"] == "native_mapping" and type(value) is dict,
                    "FINALIZER_FEATURE_JSON_ENCODING_UNQUALIFIED",
                )
            require(actual, "FINALIZER_FEATURE_NATIVE_JSON_ORIGIN_REQUIRED")
        elif kind == "assert":
            require(actual, "FINALIZER_FEATURE_ASSERTION_NATIVE_SOURCE_REQUIRED")
            value = resolve(step["actual"], symbols)
            expected = resolve(step["expected"], symbols)
            tolerance = step.get("absolute_tolerance")
            if tolerance is None:
                require(
                    canonical_bytes(value) == canonical_bytes(expected),
                    "FINALIZER_FEATURE_READBACK_MISMATCH",
                )
            else:
                require(
                    type(value) in (int, float)
                    and type(expected) in (int, float)
                    and math.isfinite(value)
                    and math.isfinite(expected)
                    and abs(value - expected) <= tolerance,
                    "FINALIZER_FEATURE_READBACK_MISMATCH",
                )
        elif kind == "project":
            require(actual, "FINALIZER_FEATURE_PROJECTION_NATIVE_SOURCE_REQUIRED")
            projection = value = resolve(step["value"], symbols)
        else:
            raise ValueError("FINALIZER_READ_TAIL_OPCODE_CHANGED")
        if step.get("as"):
            symbols[step["as"]], provenance[step["as"]] = deepcopy(value), actual
    require(projection is not None and receipts, "FINALIZER_FEATURE_PROJECTION_MISSING")
    return {
        "program_id": tail["program_id"],
        "program_sha256": tail["program_sha256"],
        "observed_projection": projection,
        "source_request_ids": receipts,
        "artifacts": artifacts,
    }
