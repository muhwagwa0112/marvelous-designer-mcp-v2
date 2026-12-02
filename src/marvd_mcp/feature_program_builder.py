"""turn original host experiments into a reviewable static program.

The output remains candidate-only. It never installs data, changes a build
registry, imports a provider or treats experiment JSON as a permission grant.
"""

from copy import deepcopy

from marvd_mcp.generated_observation_provider import _authenticate_request_ids
from marvd_mcp.qualified_phase_program import at, replace_fields, require
from marvd_mcp.semantic_calibration import record_candidate
from marvd_mcp.shared.codec import digest


def build_feature_program_candidate(
    session,
    *,
    feature,
    trials,
    substitutions,
    data_steps,
    input_domains,
    checked_capabilities,
    projection_features,
    independent_sources,
):
    """Finite typed descriptor compilation, not Python code generation.

    trials: actual controlled trials, each {job_id, request_ids, inputs}. Reuse
      existing sufficient source evidence; only a newly inferred numeric rule
      requires the independent points needed to identify and check that rule.
    substitutions: {request_ordinal, path:[args|kwargs,...], input_path:[...]}.
    data_steps: insertion schedule {after_request_ordinal, steps:[native_json,
      edit_json, write_json, assert, project]}; paths/types are observed native
      descriptors, not guessed schema names. At least one assertion must compare
      requested inputs to a native getter/actual exported JSON projection.
    independent_sources: actual UI/export evidence retained for installer review.
    """
    require(
        trials and independent_sources and checked_capabilities,
        "FEATURE_NATIVE_AND_INDEPENDENT_SOURCES_REQUIRED",
    )
    program_steps, source_rows, signature_keys = None, [], set()
    for trial_index, trial in enumerate(trials):
        require(
            trial["request_ids"] and type(trial["inputs"]) is dict, "FEATURE_ACTUAL_TRIAL_REQUIRED"
        )
        pairs = _authenticate_request_ids(session, trial["request_ids"], job_id=trial["job_id"])
        steps = []
        for ordinal, request_id in enumerate(trial["request_ids"]):
            pair = pairs[request_id]
            operation = deepcopy(pair["request"]["operation"])
            operation["kwargs"].pop("__marvd_guard_v3", None)
            require(operation["kind"] == "api", "FEATURE_TRIAL_EXACT_NATIVE_API_REQUIRED")
            binding = session.binding(operation)
            signature_keys.add((operation["module"], operation["function"]))
            for substitution in substitutions:
                if substitution["request_ordinal"] != ordinal:
                    continue
                path = substitution["path"]
                require(
                    path and path[0] in {"args", "kwargs"},
                    "FEATURE_AUTHORITY_SUBSTITUTION_FORBIDDEN",
                )
                actual, expected = (
                    at(operation, path),
                    at(trial["inputs"], substitution["input_path"]),
                )
                require(actual == expected, "FEATURE_PARAMETER_NOT_OBSERVED_IN_ACTUAL_CALL")
                operation = replace_fields(
                    operation,
                    [
                        {
                            "path": path,
                            "before": actual,
                            "after": {"$value": ["input", *substitution["input_path"]]},
                        }
                    ],
                )
            steps.append(
                {
                    "kind": "api",
                    "as": "native_" + str(ordinal),
                    "operation": operation,
                    "binding_sha256": binding["contract_sha256"],
                }
            )
            for insertion in data_steps:
                if insertion["after_request_ordinal"] == ordinal:
                    require(
                        all(
                            step["kind"]
                            in {"native_json", "edit_json", "write_json", "assert", "project"}
                            for step in insertion["steps"]
                        ),
                        "FEATURE_UNMEASURED_NATIVE_STEP_FORBIDDEN",
                    )
                    steps.extend(deepcopy(insertion["steps"]))
            source_rows.append(
                {
                    "trial": trial_index,
                    "job_id": trial["job_id"],
                    "request_id": request_id,
                    "request_sha256": digest(pair["request"]),
                    "receipt_sha256": digest(pair["receipt"]),
                    "input_sha256": digest(trial["inputs"]),
                }
            )
        require(
            program_steps is None or digest(steps) == digest(program_steps),
            "FEATURE_TRIALS_DO_NOT_SHARE_ONE_PARAMETERIZED_PROGRAM",
        )
        program_steps = steps
    require(
        any(step["kind"] == "assert" for step in program_steps)
        and sum(step["kind"] == "project" for step in program_steps) == 1,
        "FEATURE_READBACK_PROGRAM_INCOMPLETE",
    )
    replacement = any(
        step["kind"] == "api" and step["operation"]["function"] == "ImportPatternJSON"
        for step in program_steps
    )
    program = {
        "contract": "native_feature_program_v1",
        "feature": feature,
        "steps": program_steps,
        "input_domains": deepcopy(input_domains),
        "covered_features": list(projection_features),
        "validation_receipts": source_rows,
        "independent_sources": deepcopy(independent_sources),
    }
    calibration = {
        "program_sha256": digest(program),
        "validation_receipts": source_rows,
        "checked_capabilities": list(checked_capabilities),
        "candidate_only": True,
    }
    if replacement:
        calibration.update(
            generated_document_only=True, scene_replacement_source_receipts=source_rows
        )
    record = record_candidate(
        feature,
        calibration,
        runtime_manifest=session._runtime_snapshot,
        executable_sha256=session.instance.to_dict()["executable_identity"],
        signature_keys=sorted(signature_keys),
        source_receipts=source_rows,
    )
    return {
        "program": program,
        "record_fields_candidate": record,
        "candidate_only": True,
        "registry_write_performed": False,
        "required_review": "original_independent_sources_and_pure_readback_tail",
    }


def validate_input_domains(program, inputs):
    """Measured numeric/enum domains; no silent coercion or extrapolation."""
    for domain in program["input_domains"]:
        value = at(inputs, domain["path"])
        if domain["kind"] == "enum":
            require(value in domain["values"], "FEATURE_INPUT_OUTSIDE_MEASURED_DOMAIN")
        elif domain["kind"] in {"integer", "real"}:
            expected = (int,) if domain["kind"] == "integer" else (int, float)
            require(
                type(value) in expected and domain["min"] <= value <= domain["max"],
                "FEATURE_INPUT_OUTSIDE_MEASURED_DOMAIN",
            )
        else:
            raise ValueError("FEATURE_INPUT_DOMAIN_UNSUPPORTED")
